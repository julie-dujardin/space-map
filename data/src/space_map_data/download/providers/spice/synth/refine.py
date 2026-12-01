"""Cadence policy + Hill-sphere proximity → refinement windows."""

import csv
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import spiceypy

from space_map_data.probes.small_bodies import SMALL_BODY_TARGET_NAIF_IDS
from space_map_data.utils.naif import naif_id_from_spk
from space_map_data.utils.paths import DERIVED_POSITION_DIR, SOURCES_POSITION_DIR
from space_map_data.utils.time import et_to_jd

from .horizons_api import Sample, _jd_to_iso

logger = logging.getLogger(__name__)

REFINE_STEP_MIN = 60

# 1-minute samples whatever the orbit rule says: descents it cannot size (a
# periapsis under the surface is not an orbit to it) and low lunar orbiters.
TIGHT_REFINE_NAIF_IDS: frozenset[int] = frozenset(
    {
        -86,  # Chandrayaan-1
        -152,  # Chandrayaan-2 Orbiter
        -153,  # Chandrayaan-2 Lander (descent)
        -155,  # Danuri / KPLO
        -158,  # Chandrayaan-3 Lander (descent)
        -169,  # Chandrayaan-3 Propulsion Module
        -240,  # SLIM (lunar low orbit + landing)
        -530,  # Mars Pathfinder (entry, descent, landing)
    }
)

# Steps Horizons is asked for, coarsest first. At most a radian of sweep per
# step at periapsis keeps Hermite-7 between samples to a fraction of the orbit's
# size: LRO 0.05 km at 15 min (127 km at 1 h), Dawn at Ceres 0.4 km at 20 min
# (42 km at 1 h), Venus Express about 1 km.
_STEP_LADDER_MIN: tuple[int, ...] = (60, 30, 20, 15, 10, 5, 2, 1)

# Earth orbits keep the default step: decades of 10-minute samples for each
# LEO satellite cost far more than their error at Earth zoom is worth. Earth
# flybys and departures are still sized.
_BOUND_EXEMPT_BODIES: frozenset[int] = frozenset({399})

# A flyby bending the path by less than this leaves nothing for a finer step to
# resolve: an asteroid flyby is a straight line to Hermite at any step.
_FLYBY_MIN_BEND_KM = 1.0


def step_tag(step_min: int) -> str:
    """Horizons STEP_SIZE for a step in minutes."""
    return f"{step_min // 60} h" if step_min % 60 == 0 else f"{step_min} m"


def step_min_of_tag(tag: str) -> int:
    """Minutes in a cached cadence tag such as `1h`, `20m` or `7d`."""
    n, unit = int(tag[:-1]), tag[-1]
    return n * {"m": 1, "h": 60, "d": 1440}[unit]


def _orbit_steps(
    rel: np.ndarray, mu: float, min_radius_km: float, *, flybys_only: bool = False
) -> tuple[np.ndarray, np.ndarray]:
    """Per row of body-relative states, the largest ladder step that sweeps at
    most a radian at the periapsis of the craft's conic, an orbit or a flyby,
    and whether it is a flyby.

    Step 0 with a periapsis under the surface (landed, landing or impacting),
    for a flyby the body barely bends, and for an orbit when `flybys_only`.
    """
    r_vec, v_vec = rel[:, :3], rel[:, 3:]
    r = np.linalg.norm(r_vec, axis=1)
    energy = 0.5 * np.einsum("ij,ij->i", v_vec, v_vec) - mu / r
    h = np.linalg.norm(np.cross(r_vec, v_vec), axis=1)
    ecc = np.sqrt(np.maximum(0.0, 1 + 2 * energy * h * h / (mu * mu)))
    rp = h * h / (mu * (1 + ecc))
    flyby = ecc >= 1
    bend_km = rp * 2 * np.arcsin(1 / np.maximum(ecc, 1))
    ok = (
        (h > 0)
        & (rp >= min_radius_km)
        & np.where(flyby, bend_km >= _FLYBY_MIN_BEND_KM, not flybys_only)
    )
    sweep_min = np.where(ok, rp * rp / np.where(ok, h, 1) / 60, 0)  # rp / vp
    ladder = np.array(_STEP_LADDER_MIN)
    fits = ladder[None, :] <= sweep_min[:, None]
    steps = np.where(fits.any(axis=1), ladder[fits.argmax(axis=1)], ladder[-1])
    return np.where(ok, steps, 0), flyby


def _coarse_step_for(span_days: int) -> str:
    """Pick a coarse-pass cadence that yields ≥ degree+1=8 samples while
    keeping the response small for long-lived spacecraft. Voyager-class
    decades-long missions get 7d; ~year missions get 1d; sub-2-month
    missions go straight to 1h and refine only orbits that need finer."""
    if span_days <= 60:
        return "1 h"
    if span_days <= 365:
        return "1 d"
    return "7 d"


# Within this many Hill radii of a body → refine.
REFINE_HILL_FACTOR = 5.0
# Pad each refinement window so the approach and departure tails are
# resampled at the tight cadence too (avoids sharp 7d→1h transitions).
REFINE_PAD_DAYS = 7.0

# (secondary_naif, primary_naif) pairs for Hill-radius computation. Outer
# planets use barycenter IDs (4, 5, 6, 7, 8) because de440.bsp only contains
# barycenters past Mars; planet-only mass differs from barycenter by <1%, fine
# for proximity bucketing. Mercury/Venus have no moons so 199/299 == their
# barycenters. Earth and Moon get separate entries (separated by 384 000 km;
# we want to detect proximity to either body, not just to EMB).
_HILL_PAIRS: tuple[tuple[int, int], ...] = (
    (199, 10),
    (299, 10),
    (399, 10),
    (301, 399),
    (4, 10),
    (5, 10),
    (6, 10),
    (7, 10),
    (8, 10),
)

# Sun proximity-refine threshold isn't a Hill radius — the Sun's true Hill is
# the heliopause. We derive a synthetic "Hill" entry from the alias condition
# for a 7-day coarse cadence: at heliocentric distance r the circular-orbit
# velocity is sqrt(GM_sun/r), and one coarse step covers a chord v×dt. We want
# to refine wherever chord ≥ _SUN_REFINE_CHORD_TO_R × r — i.e., the spacecraft
# sweeps ~30°+ per coarse sample, beyond which Hermite-degree-7 between samples
# diverges from the true trajectory (PSP perihelion rendered at 3 R_sun vs the
# real 9.85 R_sun). Stored pre-divided by REFINE_HILL_FACTOR so the scaling in
# `_identify_refinement_windows` reproduces the trigger distance directly.
_SUN_REFINE_CHORD_TO_R = 0.5
_COARSE_STEP_S = 7 * 86400.0


def _gm_table_km3_s2() -> dict[int, float]:
    """Read gm.csv → {naif_id: GM (km³/s²)}. Path matches export.systems.load_gms."""
    out: dict[int, float] = {}
    with (DERIVED_POSITION_DIR / "tables" / "gm.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            out[int(row["naif_id"])] = float(row["gm_km3_s2"])
    return out


_HILL_CACHE: dict[int, float] | None = None


def compute_major_body_hill_km() -> dict[int, float]:
    """Compute Hill radii (km) for the proximity-refine check.

    Planet/Moon: r_hill = a × ∛(GM_s / 3 GM_p), `a` from a J2000 osculating
    snapshot via SPICE. Caller must furnish LSK + de440 first.

    Sun: synthetic "Hill" = r_trigger / REFINE_HILL_FACTOR, where r_trigger
    is the heliocentric distance at which the per-coarse-step chord equals
    `_SUN_REFINE_CHORD_TO_R × r` for a circular orbit — with the defaults
    this is ~12 Mkm (×5 = 58 Mkm trigger, catching PSP's perihelion passes).

    Cached on first call — values are stable across the pipeline run.
    """
    global _HILL_CACHE
    if _HILL_CACHE is not None:
        return _HILL_CACHE
    gm = _gm_table_km3_s2()
    et = spiceypy.utc2et("2000-01-01T12:00:00")
    out: dict[int, float] = {}
    for secondary, primary in _HILL_PAIRS:
        state, _ = spiceypy.spkezr(str(secondary), et, "J2000", "NONE", str(primary))
        elts = spiceypy.oscelt(state, et, gm[primary])
        rp, ecc = elts[0], elts[1]
        a = rp / (1 - ecc) if ecc < 1 else rp
        out[secondary] = a * (gm[secondary] / (3 * gm[primary])) ** (1 / 3)
    r_trigger = (
        gm[10] * _COARSE_STEP_S * _COARSE_STEP_S / _SUN_REFINE_CHORD_TO_R**2
    ) ** (1 / 3)
    out[10] = r_trigger / REFINE_HILL_FACTOR
    _HILL_CACHE = out
    logger.info(
        "computed hill radii (Mkm): %s",
        ", ".join(f"{b}={r / 1e6:.2f}" for b, r in sorted(out.items())),
    )
    return out


def _radius_table_km() -> dict[int, float]:
    """Smallest triaxial radius per body (km); a barycentre takes its planet's."""
    out: dict[int, float] = {}
    with (DERIVED_POSITION_DIR / "tables" / "radii.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            naif = int(row["naif_id"])
            r = min(
                float(row[k]) for k in ("radius_a_km", "radius_b_km", "radius_c_km")
            )
            out[naif] = r
            if 199 <= naif <= 999 and naif % 100 == 99:
                out.setdefault(naif // 100, r)
    return out


def small_body_coverage(kernel_paths: list[Path]) -> dict[int, tuple[float, float]]:
    """First ET interval of each probe-visited small body among `kernel_paths`."""
    targets = set(SMALL_BODY_TARGET_NAIF_IDS)
    coverage: dict[int, tuple[float, float]] = {}
    for path in kernel_paths:
        for obj in spiceypy.spkobj(str(path)):
            if obj in targets and obj not in coverage:
                window = spiceypy.spkcov(str(path), obj)
                coverage[obj] = spiceypy.wnfetd(window, 0)
    return coverage


def compute_small_body_tables(
    coverage: dict[int, tuple[float, float]],
) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """Hill radius, GM and smallest radius (km) of each small body with a GM and
    an ephemeris in `coverage`, keyed by ephemeris id.

    Each Hill radius is taken inside that body's own kernel coverage: a comet
    kernel may cover only its encounter years. The GM and radius tables key
    numbered asteroids by Horizons id (2_000_000 + n) where the targets use
    the SPK id (20_000_000 + n).
    """
    gm = _gm_table_km3_s2()
    radius = _radius_table_km()
    hill: dict[int, float] = {}
    gms: dict[int, float] = {}
    radii: dict[int, float] = {}
    for naif in SMALL_BODY_TARGET_NAIF_IDS:
        table_id = naif_id_from_spk(naif) or naif
        if table_id not in gm or naif not in coverage:
            continue
        et = sum(coverage[naif]) / 2
        state, _ = spiceypy.spkezr(str(naif), et, "J2000", "NONE", "10")
        elts = spiceypy.oscelt(state, et, gm[10])
        a = elts[0] / (1 - elts[1])
        hill[naif] = a * (gm[table_id] / (3 * gm[10])) ** (1 / 3)
        gms[naif] = gm[table_id]
        if table_id in radius:
            radii[naif] = radius[table_id]
    return hill, gms, radii


# Bodies are first placed once a day; the stretches between two of those that
# cannot come within reach are never sampled finer. Relative speed is bounded by
# 1.5 times the larger of its two ends plus the body's escape speed.
_SCREEN_S = 86400.0
_SCREEN_SPEED_MARGIN = 1.5


def _relative_states(
    craft: np.ndarray,
    ets: np.ndarray,
    body_states_at,
    reach_km: float,
    escape_km_s: float,
) -> np.ndarray:
    """Craft states relative to the body; NaN where it is surely beyond reach or
    the body has no ephemeris."""
    n = len(ets)
    marks = np.unique(
        np.append(np.searchsorted(ets, np.arange(ets[0], ets[-1], _SCREEN_S)), n - 1)
    )
    rel = np.full((n, 6), np.nan)
    rel[marks] = craft[marks] - body_states_at(ets[marks])
    d = np.linalg.norm(rel[marks, :3], axis=1)
    v = np.linalg.norm(rel[marks, 3:], axis=1)
    bound = _SCREEN_SPEED_MARGIN * np.maximum(v[:-1], v[1:]) + escape_km_s
    closest = (d[:-1] + d[1:] - bound * np.diff(ets[marks])) / 2
    # With no ephemeris at one end the stretch is not ruled out; at both, it is.
    reachable = ~(closest >= reach_km) & ~(np.isnan(d[:-1]) & np.isnan(d[1:]))
    todo = np.zeros(n, dtype=bool)
    for a, b in zip(marks[:-1][reachable], marks[1:][reachable], strict=True):
        todo[a + 1 : b] = True
    if todo.any():
        rel[todo] = craft[todo] - body_states_at(ets[todo])
    return rel


def _identify_refinement_windows(
    samples: list[Sample],
    get_body_states,
    *,
    coverage_start_iso: str,
    coverage_end_iso: str,
    hill_table: dict[int, float],
    gm_table: dict[int, float],
    radius_table: dict[int, float],
    exclude: list[tuple[float, float]] | None = None,
    fixed_step_min: int | None = None,
    orbits_only: bool = False,
) -> list[tuple[str, str, int]]:
    """Samples → `(start, end, step_min)` refinement windows.

    A sample within `REFINE_HILL_FACTOR` Hill radii of a body is refined. A
    stretch in orbit about, or flying by, the innermost body whose Hill sphere
    holds it gets its own window, at the finest step that conic needs anywhere
    in the stretch; the rest of the run around it keeps the default step.
    `fixed_step_min` instead sets one step for whole runs. `orbits_only` reads
    only Hill spheres of bodies that size a step, for a second look at samples
    already refined. `exclude` (agency-SPK coverage) is cut out, since the
    synth never serves it.

    `get_body_states(naif_id, ets)` returns the body's SSB-relative states (km,
    km/s), NaN rows where it has no ephemeris. Windows are clamped to the
    coverage minus a 1-day margin so Horizons doesn't reject the fetch as
    out-of-coverage.
    """
    if not samples:
        return []
    cov_start = datetime.fromisoformat(coverage_start_iso).date() + timedelta(days=1)
    cov_end = datetime.fromisoformat(coverage_end_iso).date() - timedelta(days=1)
    ets = np.array([s.et for s in samples])
    craft = np.array([s.state for s in samples], dtype=float)
    n = len(samples)
    near = np.zeros(n, dtype=bool)
    claimed = np.zeros(n, dtype=bool)
    # (body, flyby): an arrival is its own run, so its finer step does not
    # carry into the years of orbit after it.
    orbit_body: list[tuple[int, bool] | None] = [None] * n
    orbit_step: list[int] = [REFINE_STEP_MIN] * n
    factor = 1.0 if orbits_only else REFINE_HILL_FACTOR
    for body_id in sorted(hill_table, key=hill_table.__getitem__):
        # About the Sun the conic is the whole cruise, not a pass to size.
        sizes = body_id != 10 and body_id in gm_table
        if orbits_only and not sizes:
            continue
        hill = hill_table[body_id]
        radius = radius_table.get(body_id, 0.0)
        gm = gm_table.get(body_id)
        escape = np.sqrt(2 * gm / radius) if gm and radius else 0.0
        rel = _relative_states(
            craft,
            ets,
            lambda t, b=body_id: get_body_states(b, t),
            factor * hill,
            escape,
        )
        with np.errstate(invalid="ignore"):
            d = np.linalg.norm(rel[:, :3], axis=1)
            near |= d < factor * hill
            inside = (d < hill) & ~claimed
        if fixed_step_min is not None:
            continue
        claimed |= inside
        if not sizes or not inside.any():
            continue
        idx = np.flatnonzero(inside)
        steps, flyby = _orbit_steps(
            rel[idx],
            gm_table[body_id],
            radius,
            flybys_only=body_id in _BOUND_EXEMPT_BODIES,
        )
        sized = steps > 0
        for i, step, is_flyby in zip(
            idx[sized], steps[sized], flyby[sized], strict=True
        ):
            orbit_body[i] = (body_id, bool(is_flyby))
            orbit_step[i] = int(step)
    _close_orbit_gaps(orbit_body, near.tolist(), ets.tolist())

    windows: list[tuple[str, str, int]] = []
    i = 0
    while i < n:
        if not near[i]:
            i += 1
            continue
        j = i
        while j < n and near[j] and orbit_body[j] == orbit_body[i]:
            j += 1
        if fixed_step_min is not None:
            step = fixed_step_min
        else:
            step = (
                min(orbit_step[i:j]) if orbit_body[i] is not None else REFINE_STEP_MIN
            )
        a_jd = et_to_jd(samples[i].et) - REFINE_PAD_DAYS
        b_jd = et_to_jd(samples[j - 1].et) + REFINE_PAD_DAYS
        a = max(cov_start, datetime.fromisoformat(_jd_to_iso(a_jd)).date())
        b = datetime.fromisoformat(_jd_to_iso(b_jd)).date()
        if orbit_body[i] is not None:
            # Rounded up, so the orbit's last day is not left to a coarser step.
            b += timedelta(days=1)
        b = min(cov_end, b)
        windows.extend(
            (pa.isoformat(), pb.isoformat(), step)
            for pa, pb in _subtract_et(a, b, exclude or [])
        )
        i = j
    return _merge_windows(windows)


def _merge_windows(
    windows: list[tuple[str, str, int]],
) -> list[tuple[str, str, int]]:
    """Join windows of one step that overlap or touch, and drop any inside a
    finer one, so no stretch is fetched twice; two runs about different bodies
    can need the same step."""
    merged: list[tuple[str, str, int]] = []
    for a, b, step in sorted(windows, key=lambda w: (w[2], w[0])):
        if merged and merged[-1][2] == step and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]), step)
        else:
            merged.append((a, b, step))
    return sorted(
        (a, b, step)
        for a, b, step in merged
        if not any(fs < step and fa <= a and b <= fb for fa, fb, fs in merged)
    )


# A gap of up to this long between two samples on an orbit about the same
# body is part of that orbit: the apoapsis of a wide orbit (CAPSTONE's
# near-rectilinear halo) leaves the Hill sphere at every pass, and splitting
# there would make a window per revolution.
_ORBIT_GAP_S = 56 * 86400.0


def _close_orbit_gaps(
    orbit_body: list[tuple[int, bool] | None], near: list[bool], ets: list[float]
) -> None:
    """Give short orbit-less gaps between two samples about one body that body."""
    last: int | None = None
    for i, body in enumerate(orbit_body):
        if body is None:
            continue
        if (
            last is not None
            and orbit_body[last] == body
            and i - last > 1
            and ets[i] - ets[last] <= _ORBIT_GAP_S
            and all(near[last:i])
        ):
            for k in range(last + 1, i):
                orbit_body[k] = body
        last = i


def _subtract_et(
    a: date, b: date, exclude: list[tuple[float, float]]
) -> list[tuple[date, date]]:
    """`[a, b]` minus the ET intervals, rounded outward to whole days so the
    pieces still cover everything outside `exclude`."""
    pieces = [(a, b)]
    for ex_a, ex_b in exclude:
        lo = datetime.fromisoformat(_jd_to_iso(et_to_jd(ex_a))).date() + timedelta(
            days=1
        )
        hi = datetime.fromisoformat(_jd_to_iso(et_to_jd(ex_b))).date()
        if lo > hi:
            continue
        kept: list[tuple[date, date]] = []
        for pa, pb in pieces:
            if hi <= pa or lo >= pb:
                kept.append((pa, pb))
                continue
            if pa < lo:
                kept.append((pa, lo))
            if hi < pb:
                kept.append((hi, pb))
        pieces = kept
    return [(pa, pb) for pa, pb in pieces if pa < pb]


def small_body_kernels() -> list[Path]:
    """The generic small-body SPKs; some carry an upper-case `.BSP`."""
    kernels_root = SOURCES_POSITION_DIR / "spice-kernels" / "spk"
    return sorted(
        p
        for d in ("asteroids", "small-bodies")
        for p in (kernels_root / d).iterdir()
        if p.suffix.lower() == ".bsp"
    )


def _furnish_planets() -> list[Path]:
    """Furnish lsk, de440 and the generic small-body SPKs so spkezr can place
    every body a craft may orbit. Returns the paths so the caller can
    `spiceypy.unload` them when done."""
    kernels_root = SOURCES_POSITION_DIR / "spice-kernels"
    paths = [
        kernels_root / "lsk" / "naif0012.tls",
        kernels_root / "spk" / "planets" / "de440.bsp",
        *small_body_kernels(),
    ]
    for p in paths:
        spiceypy.furnsh(str(p))
    return paths
