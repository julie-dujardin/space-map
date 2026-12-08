"""Per-chunk sizing for probe trajectories.

Each sub-chunk gets one of two formats. Method-C Kepler is a set of orbital
elements with linear rates: it is small and has a fixed size. Chebyshev is a
set of polynomial segments with the packing of
`download/providers/objects/chebyshev.py`: its cost grows as its segments get
shorter. Kepler is used where it meets the zone threshold, so a probe changes
format over time: Kepler in cruise and in steady orbit, Chebyshev across
flybys, landings and maneuvers.

A short-period orbiter stays on Kepler over its threshold, because Chebyshev
needs many segments per orbit. Each Kepler sub-chunk meets its threshold at
both ends unless SPICE has a gap in it, so the step between adjacent
sub-chunks stays within two thresholds.

Those thresholds are hundreds of km, more than a low periapsis altitude, so a
fit that meets them can still pass under the surface. A periapsis gate moves
such a sub-chunk to finer Chebyshev segments.
"""

import dataclasses
import itertools
import logging
import math
from dataclasses import dataclass, field

import numpy as np
import spiceypy
from scipy.optimize import least_squares

from space_map_data.probes.zones import Zone, threshold_for
from space_map_data.utils.time import S_PER_DAY

logger = logging.getLogger(__name__)

_AU_KM = 149_597_870.7

# Sub-interval sweep, coarsest first; pick the largest intlen under the
# zone threshold. The finest entries exist for high-velocity flybys —
# Voyager 2 at Neptune periapsis (27 km/s @ 4,950 km) needs short segments
# because the deflection is too sharp for a degree-11 polynomial otherwise.
INTLEN_SWEEP_DAYS: tuple[float, ...] = (
    30.0,
    10.0,
    3.0,
    1.0,
    0.3,
    0.1,
    0.03,
    0.01,
    0.003,
)
CHEBYSHEV_DEGREE = 11

# Method tags. Pure: elements at one epoch, mean motion from `mu`. Drift:
# elements with linear rates for Ω, ω and M. Each has its own payload size.
METHOD_KEPLER_PURE = "kepler_pure"
METHOD_KEPLER_DRIFT = "kepler_drift"
METHOD_CHEBYSHEV = "chebyshev"
METHOD_UNCOVERABLE = "uncoverable"


def _chebyshev_bytes_per_segment(float64_coeffs: bool) -> int:
    """3 axes × (degree+1) coefficients per Chebyshev segment. Segment time
    bounds are *not* stored per-segment for probes — they're implicit from
    the sub-chunk start + uniform `intlen_s`."""
    coeff_bytes = 8 if float64_coeffs else 4
    return 3 * (CHEBYSHEV_DEGREE + 1) * coeff_bytes


def _kepler_bytes(method: str, float64_coeffs: bool) -> int:
    """Per-sub-chunk Kepler payload size. Pure = 6 elements + 1 anchor
    offset = 7 floats; drift adds Ω̇/ω̇/Ṁ → 10 total. The anchor offset is
    needed because without it `conics` propagates from the wrong epoch,
    costing millions of km on heliocentric cruise probes. Mean motion `n`
    isn't stored: pure mode propagates M via mu in `conics`; drift mode
    bakes any J2 correction into the fitted Ṁ.
    """
    coeff_bytes = 8 if float64_coeffs else 4
    n_elements = 10 if method == METHOD_KEPLER_DRIFT else 7
    return n_elements * coeff_bytes


# Method-C fit samples per chunk for both the fit and the accuracy check.
SAMPLES_PER_CHUNK = 50
# How wide a window to draw Method-C samples from. Wider window captures
# long-period secular trends but assumes the orbit is well-approximated by
# linear drift over the window. ±0.5y is a reasonable middle ground for
# spacecraft (vs ±5y for natural moons whose perturbations are tiny).
METHOD_C_HALF_WINDOW_S = 0.5 * 365.25 * S_PER_DAY


def truth_reach_s(sub_s: float) -> float:
    """Half-width of the period-estimate window around a sub-chunk's midpoint,
    the widest span `size_chunk` reads SPICE over. The fit signature keys a
    chunk on the kernels covering it."""
    return max(2.0 * sub_s, 2 * S_PER_DAY, 15 * S_PER_DAY)


@dataclass(frozen=True)
class SubChunkFit:
    """One sub-chunk's fit — either Method-C Kepler (snapshot + optional
    drift) or refit Chebyshev. Carries the actual numeric payload so the
    export writer can pack it directly; downstream callers wanting just
    byte counts read `.bytes`.
    """

    method: str  # METHOD_KEPLER_PURE | _DRIFT | _CHEBYSHEV | _UNCOVERABLE
    t_start_et: float
    t_end_et: float
    bytes: int
    max_err_km: float
    detail: str  # extra context (intlen for chebyshev, fit-residual for kepler)
    # Method-specific payload data (one set per method).
    kepler_elts: dict | None = None  # for kepler_pure / kepler_drift
    chebyshev_intlen_s: float | None = None  # uniform sub-segment length
    chebyshev_coeffs: np.ndarray | None = None  # (n_seg, 3, degree+1)


@dataclass(frozen=True)
class ChunkSizing:
    """Aggregate of all sub-chunks inside one streaming chunk."""

    total_bytes: int
    n_kepler: int
    n_chebyshev: int
    n_uncoverable: int
    max_err_km: float
    sub_chunks: list[SubChunkFit] = field(default_factory=list)


def _safe_spkezr(
    target: int, et: float, frame: str, center: int
) -> tuple[np.ndarray, float] | None:
    """`spkezr` wrapped to return None on SPICE failure instead of raising."""
    try:
        state, lt = spiceypy.spkezr(str(target), et, frame, "NONE", str(center))
    except spiceypy.exceptions.SpiceyError:
        return None
    return np.asarray(state), float(lt)


_MIN_VALID_SAMPLE_FRACTION = 0.5


def _fit_method_c(
    naif_id: int,
    fit_center_naif_id: int,
    mu: float,
    sample_ets: np.ndarray,
) -> list[dict] | None:
    """Fit Method-C: snapshot elements at the fit-window midpoint + linear
    drift rates from the rest of the samples.

    Snapshot (rather than average) the osculating elements at the midpoint
    sample: averaging biases cruise probes whose `a` drifts across
    mid-cruise TCMs (one TCM shifting `a` by ~0.1% is 180,000 km of error
    at 1 AU if averaged). Then linear-fit (om, w, M) across all valid
    samples for secular drift rates Ω̇, ω̇, n.

    Hyperbolic samples (e ≥ 1, e.g. at flyby periapsis) are skipped and
    fit on the rest. Returns None when fewer than half the samples are
    usable or none exists near the midpoint.
    """
    valid_ts: list[float] = []
    a_list: list[float] = []
    e_list: list[float] = []
    i_list: list[float] = []
    om_list: list[float] = []
    w_list: list[float] = []
    m_list: list[float] = []

    for et in sample_ets:
        s = _safe_spkezr(naif_id, float(et), "ECLIPJ2000", fit_center_naif_id)
        if s is None:
            continue
        state, _ = s
        try:
            elts = spiceypy.oscelt(state, float(et), mu)
        except spiceypy.exceptions.SpiceyError:
            continue
        rp, ecc, inc, lnode, argp, m0_at_t, _t0, _mu = elts
        if ecc >= 1.0 or rp <= 0:
            continue  # hyperbolic outlier — skip, fit the bound rest
        valid_ts.append(float(et))
        a_list.append(rp / (1 - ecc))
        e_list.append(ecc)
        i_list.append(inc)
        om_list.append(lnode)
        w_list.append(argp)
        m_list.append(m0_at_t)

    if len(valid_ts) < max(10, int(_MIN_VALID_SAMPLE_FRACTION * len(sample_ets))):
        return None

    t_mid = 0.5 * (float(sample_ets[0]) + float(sample_ets[-1]))
    valid_ts_arr = np.asarray(valid_ts)

    snap_idx = int(np.argmin(np.abs(valid_ts_arr - t_mid)))
    t_snap = valid_ts[snap_idx]
    if a_list[snap_idx] <= 0:
        return None

    base = {
        "a_km": a_list[snap_idx],
        "e": e_list[snap_idx],
        "i_rad": i_list[snap_idx],
        "om0": om_list[snap_idx],
        "w0": w_list[snap_idx],
        "m0": m_list[snap_idx],
        "mu": mu,
        "t_mid": t_snap,
    }

    # "Pure" variant: snapshot only, conics propagates M via mu. Best for
    # clean cruise / heliocentric orbits with no J2 source.
    pure = {**base, "om_dot": 0.0, "w_dot": 0.0, "n_mean_rad_s": 0.0, "mode": "pure"}

    # "Drift" variant: linear-fit Ω̇, ω̇, n_mean over the sample window. Best
    # for J2-perturbed orbits (MAVEN-class: 159 km → 21 km worst-day error).
    # Falls back to the analytic Kepler rate when the fitted mean motion is
    # implausible — for short-period orbits (LEO, lunar orbiters) the M-list
    # wraps several times and `np.unwrap` can miss wraps near Nyquist,
    # returning a meaningless (sometimes negative) polyfit slope. The
    # fallback preserves the Keplerian rate; the polyfit-derived Ω̇/ω̇ still
    # capture the dominant J2 nodal/apsidal precession.
    times_rel = valid_ts_arr - t_snap
    om_un = np.unwrap(np.asarray(om_list))
    w_un = np.unwrap(np.asarray(w_list))
    m_un = np.unwrap(np.asarray(m_list))
    om_dot, _ = np.polyfit(times_rel, om_un, 1)
    w_dot, _ = np.polyfit(times_rel, w_un, 1)
    n_mean_fit, _ = np.polyfit(times_rel, m_un, 1)
    a_snap = a_list[snap_idx]
    n_kepler = math.sqrt(mu / a_snap**3) if a_snap > 0 else 0.0
    if 0.5 * n_kepler < n_mean_fit < 1.5 * n_kepler:
        n_mean = float(n_mean_fit)
    elif n_kepler > 0:
        n_mean = float(n_kepler)
    else:
        return [pure]
    drift = {
        **base,
        "om_dot": float(om_dot),
        "w_dot": float(w_dot),
        "n_mean_rad_s": n_mean,
        "mode": "drift",
    }
    return [pure, drift]


def _kepler_state_at(elts: dict, et: float) -> np.ndarray | None:
    """Evaluate a Method-C variant at `et`, returning position (km).

    Two modes:
      * `pure`: snapshot at t_snap, conics propagates M via `mu` (no drift).
      * `drift`: snapshot + linear-fit drift in (Ω, ω, M). M is computed
        manually so we honor the J2 Ṁ correction baked into the fitted
        mean motion; we pass `t0=et` to conics so it doesn't re-propagate.
    """
    dt = et - elts["t_mid"]
    om_t = elts["om0"] + elts["om_dot"] * dt
    w_t = elts["w0"] + elts["w_dot"] * dt
    a = elts["a_km"]
    e = elts["e"]
    rp = a * (1 - e)
    if elts.get("mode") == "drift":
        m_t = elts["m0"] + elts["n_mean_rad_s"] * dt
        t0_for_conics = et  # no further propagation; we've already drifted M
    else:
        m_t = elts["m0"]  # at t_snap
        t0_for_conics = elts["t_mid"]
    elts_array = np.array(
        [rp, e, elts["i_rad"], om_t, w_t, m_t, t0_for_conics, elts["mu"]],
        dtype=np.float64,
    )
    try:
        state = spiceypy.conics(elts_array, et)
    except spiceypy.exceptions.SpiceyError:
        return None
    return state[:3]


def _kepler_max_err_km(
    elts: dict[str, float],
    naif_id: int,
    fit_center_naif_id: int,
    eval_ets: np.ndarray,
) -> float:
    """Compare fit against SPICE truth at `eval_ets`, return max km error.

    An end that SPICE cannot serve fails the check: the end error bounds the
    step to the next sub-chunk.
    """
    max_err = 0.0
    last = len(eval_ets) - 1
    for idx, et in enumerate(eval_ets):
        truth = _safe_spkezr(naif_id, float(et), "ECLIPJ2000", fit_center_naif_id)
        if truth is None:
            if idx in (0, last):
                return float("inf")
            continue
        fitted = _kepler_state_at(elts, float(et))
        if fitted is None:
            return float("inf")
        err = float(np.linalg.norm(fitted - truth[0][:3]))
        max_err = max(max_err, err)
    return max_err


def _conic_positions(
    a: float,
    e: float,
    i: float,
    om: np.ndarray,
    w: np.ndarray,
    m: np.ndarray,
) -> np.ndarray:
    """Elliptic Kepler positions (km), shape (N, 3). Same math as the
    frontend's `keplerOrbitalPositionKm`."""
    big_e = np.asarray(m, dtype=np.float64).copy()
    for _ in range(50):
        d_e = (big_e - e * np.sin(big_e) - m) / (1 - e * np.cos(big_e))
        big_e -= np.clip(d_e, -1.0, 1.0)
        if float(np.max(np.abs(d_e))) < 1e-12:
            break
    cos_e = np.cos(big_e)
    x_orb = a * (cos_e - e)
    y_orb = a * math.sqrt(1 - e * e) * np.sin(big_e)
    cw, sw = np.cos(w), np.sin(w)
    co, so = np.cos(om), np.sin(om)
    ci, si = math.cos(i), math.sin(i)
    x = (co * cw - so * sw * ci) * x_orb + (-co * sw - so * cw * ci) * y_orb
    y = (so * cw + co * sw * ci) * x_orb + (-so * sw + co * cw * ci) * y_orb
    z = sw * si * x_orb + cw * si * y_orb
    return np.stack([x, y, z], axis=-1)


def _kepler_positions(elts: dict, ets: np.ndarray) -> np.ndarray:
    """Positions (km) of a Method-C variant at `ets`, as the frontend
    evaluates the shipped record."""
    dt = np.asarray(ets, dtype=np.float64) - elts["t_mid"]
    a = elts["a_km"]
    if elts.get("mode") == "drift":
        m = elts["m0"] + elts["n_mean_rad_s"] * dt
    else:
        m = elts["m0"] + math.sqrt(elts["mu"] / a**3) * dt
    return _conic_positions(
        a,
        elts["e"],
        elts["i_rad"],
        elts["om0"] + elts["om_dot"] * dt,
        elts["w0"] + elts["w_dot"] * dt,
        m,
    )


# Least-squares fit samples: per orbit, and bounds per sub-chunk. The cap
# keeps 32 per orbit for a 1.5 h orbit over a 7-day sub-chunk.
_LSQ_SAMPLES_PER_ORBIT = 32
_LSQ_MIN_SAMPLES = 64
_LSQ_MAX_SAMPLES = 4096
# A forced Kepler record may exceed its threshold inside the sub-chunk by at
# most this factor. Past it, a maneuver or a bad fit is likely.
_FORCED_MAX_ERR_FACTOR = 2.0
# Weak prior on the two precession rates, as a fraction of `a`. It holds a
# rate near zero only where the data cannot see it (e → 0 or i → 0).
_LSQ_RATE_PRIOR = 1e-3


def _equinoctial_to_drift(x: np.ndarray, mu: float, t_anchor: float) -> dict | None:
    """Map the solver vector to a `kepler_drift` variant, or None if not elliptic.

    `x` = (a, h, k, p, q, λ0, λ̇, ϖ̇, Ω̇): h, k = e·(sin, cos)ϖ;
    p, q = tan(i/2)·(sin, cos)Ω; λ = M + ω + Ω.
    """
    a, h, k, p, q, lam0, lam_dot, varpi_dot, om_dot = (float(v) for v in x)
    e = math.hypot(h, k)
    if not (a > 0 and e < 1):
        return None
    om0 = math.atan2(p, q)
    varpi0 = math.atan2(h, k)
    return {
        "a_km": a,
        "e": e,
        "i_rad": 2.0 * math.atan(math.hypot(p, q)),
        "om0": om0 % (2 * math.pi),
        "w0": (varpi0 - om0) % (2 * math.pi),
        "m0": (lam0 - varpi0) % (2 * math.pi),
        "om_dot": om_dot,
        "w_dot": varpi_dot - om_dot,
        "n_mean_rad_s": lam_dot - varpi_dot,
        "mu": mu,
        "t_mid": t_anchor,
        "mode": "drift",
    }


def _fit_lsq_kepler(
    ets: np.ndarray, states: np.ndarray, mu: float, t_anchor: float
) -> dict | None:
    """Fit a `kepler_drift` variant to SPICE positions by least squares.

    The solver works in equinoctial elements with linear rates for the mean
    longitude, the periapsis longitude and the node. These stay regular at
    e → 0 and i → 0, where ω and M are not defined one by one. The mean
    motion is free of `a`, so it absorbs the J2 change of the mean motion.
    Returns None when the seed or the result is not an ellipse.
    """
    lams: list[float] = []
    lam_ts: list[float] = []
    seed: tuple | None = None
    seed_dt = float("inf")
    for et, st in zip(ets, states, strict=True):
        try:
            rp, ecc, inc, lnode, argp, m0, _, _ = spiceypy.oscelt(st, float(et), mu)
        except spiceypy.exceptions.SpiceyError:
            continue
        if ecc >= 1.0 or rp <= 0:
            continue
        lams.append(lnode + argp + m0)
        lam_ts.append(float(et) - t_anchor)
        if abs(float(et) - t_anchor) < seed_dt:
            seed_dt = abs(float(et) - t_anchor)
            seed = (rp / (1 - ecc), ecc, inc, lnode, argp)
    if seed is None or len(lams) < 0.5 * len(ets):
        return None
    lam_dot0, lam0 = np.polyfit(np.asarray(lam_ts), np.unwrap(np.asarray(lams)), 1)
    a0, e0, i0, om0, w0 = seed
    tan_half_i = math.tan(0.5 * i0)
    x0 = np.array(
        [
            a0,
            e0 * math.sin(om0 + w0),
            e0 * math.cos(om0 + w0),
            tan_half_i * math.sin(om0),
            tan_half_i * math.cos(om0),
            lam0,
            lam_dot0,
            0.0,
            0.0,
        ]
    )
    truth = states[:, :3]
    dt = ets - t_anchor
    prior_scale = _LSQ_RATE_PRIOR * a0 * 0.5 * float(ets[-1] - ets[0])

    def residuals(x: np.ndarray) -> np.ndarray:
        a, h, k, p, q, lam, lam_dot, varpi_dot, om_dot = x
        e = min(math.hypot(h, k), 0.999999)
        om = math.atan2(p, q) + om_dot * dt
        varpi = math.atan2(h, k) + varpi_dot * dt
        pos = _conic_positions(
            abs(a),
            e,
            2.0 * math.atan(math.hypot(p, q)),
            om,
            varpi - om,
            lam + lam_dot * dt - varpi,
        )
        prior = prior_scale * np.array([varpi_dot, om_dot])
        return np.concatenate([(pos - truth).ravel(), prior])

    try:
        sol = least_squares(residuals, x0, method="lm", x_scale="jac")
    except ValueError, FloatingPointError:
        return None
    return _equinoctial_to_drift(sol.x, mu, t_anchor)


def _sample_truth(
    naif_id: int, fit_center_naif_id: int, ets: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """SPICE states at `ets`, dropping the epochs SPICE cannot serve."""
    kept_ets: list[float] = []
    kept: list[np.ndarray] = []
    for et in ets:
        s = _safe_spkezr(naif_id, float(et), "ECLIPJ2000", fit_center_naif_id)
        if s is not None:
            kept_ets.append(float(et))
            kept.append(s[0])
    return np.asarray(kept_ets), np.asarray(kept).reshape(-1, 6)


@dataclass(frozen=True)
class _DenseCheck:
    """Error of one Kepler record on a dense grid over its sub-chunk."""

    max_err_km: float
    edge_err_km: float  # worst of the two outermost served epochs


def _dense_check(elts: dict, ets: np.ndarray, truth: np.ndarray) -> _DenseCheck:
    err = np.linalg.norm(_kepler_positions(elts, ets) - truth[:, :3], axis=1)
    if not np.all(np.isfinite(err)):
        return _DenseCheck(float("inf"), float("inf"))
    return _DenseCheck(float(err.max()), max(float(err[0]), float(err[-1])))


def _short_period_candidates(
    naif_id: int,
    fit_center_naif_id: int,
    mu: float,
    sub_t_start: float,
    sub_t_end: float,
    period_s: float,
    variants: list[dict],
) -> list[tuple[dict, _DenseCheck]]:
    """The Method-C variants and a least-squares fit, each with its dense check.

    The check grid sits between the fit epochs and adds both sub-chunk ends,
    so the fit does not grade itself on its own samples. Where SPICE cannot
    serve an end, the nearest served epoch stands in for it: the next
    sub-chunk has no data there either. Empty when SPICE serves too little.
    """
    n = int(
        np.clip(
            math.ceil(_LSQ_SAMPLES_PER_ORBIT * (sub_t_end - sub_t_start) / period_s),
            _LSQ_MIN_SAMPLES,
            _LSQ_MAX_SAMPLES,
        )
    )
    grid = np.linspace(sub_t_start, sub_t_end, n)
    fit_ets, fit_states = _sample_truth(naif_id, fit_center_naif_id, grid)
    check_grid = np.concatenate(
        [[sub_t_start], 0.5 * (grid[:-1] + grid[1:]), [sub_t_end]]
    )
    check_ets, check_states = _sample_truth(naif_id, fit_center_naif_id, check_grid)
    if len(fit_ets) < max(10, n // 2) or len(check_ets) < 2:
        return []
    candidates = list(variants)
    lsq = _fit_lsq_kepler(fit_ets, fit_states, mu, 0.5 * (sub_t_start + sub_t_end))
    if lsq is not None:
        candidates.append(lsq)
    return [(c, _dense_check(c, check_ets, check_states)) for c in candidates]


def _fit_positions(fit: SubChunkFit, ets: np.ndarray) -> np.ndarray:
    """Positions (km) of one sub-chunk fit at `ets`, as the frontend
    evaluates it; NaN for a sub-chunk with no trajectory."""
    ets = np.asarray(ets, dtype=np.float64)
    if fit.method in (METHOD_KEPLER_PURE, METHOD_KEPLER_DRIFT):
        assert fit.kepler_elts is not None
        return _kepler_positions(fit.kepler_elts, ets)
    if fit.method != METHOD_CHEBYSHEV:
        return np.full((len(ets), 3), np.nan)
    assert fit.chebyshev_coeffs is not None
    coeffs = fit.chebyshev_coeffs
    n_seg = coeffs.shape[0]
    seg_dt = (fit.t_end_et - fit.t_start_et) / n_seg
    seg = np.clip(np.floor((ets - fit.t_start_et) / seg_dt), 0, n_seg - 1).astype(int)
    tau = 2.0 * (ets - (fit.t_start_et + seg * seg_dt)) / seg_dt - 1.0
    out = np.empty((len(ets), 3))
    for s in np.unique(seg):
        in_seg = seg == s
        for ax in range(3):
            out[in_seg, ax] = np.polynomial.chebyshev.chebval(
                tau[in_seg], coeffs[s, ax]
            )
    return out


def sub_chunk_position_km(fit: SubChunkFit, et: float) -> np.ndarray | None:
    """Position (km) of one sub-chunk fit at `et`, as the frontend evaluates it."""
    pos = _fit_positions(fit, np.array([et]))[0]
    return pos if np.all(np.isfinite(pos)) else None


def boundary_jump_bound_km(zone: Zone) -> float:
    """Largest step the sizing allows between adjacent sub-chunks in `zone`.

    Each Kepler sub-chunk meets its threshold at both ends and Chebyshev
    interpolates its ends, so a step is at most the sum of two thresholds.
    """
    return 2.0 * max(zone.accuracy_threshold_km, zone.short_orbit_threshold_km)


def max_boundary_jump_km(sub_chunks: list[SubChunkFit]) -> float:
    """Largest position step between adjacent sub-chunks at their shared edge."""
    worst = 0.0
    for left, right in itertools.pairwise(sub_chunks):
        if abs(left.t_end_et - right.t_start_et) > 1e-3:
            continue
        p_left = sub_chunk_position_km(left, left.t_end_et)
        p_right = sub_chunk_position_km(right, right.t_start_et)
        if p_left is not None and p_right is not None:
            worst = max(worst, float(np.linalg.norm(p_left - p_right)))
    return worst


_fit_center_radius_cache: dict[int, float | None] = {}


def _fit_center_max_radius_km(naif_id: int) -> float | None:
    """Largest ellipsoid radius of the fit-center body from the furnished
    pool, or None when it defines no RADII."""
    if naif_id not in _fit_center_radius_cache:
        try:
            _, radii = spiceypy.bodvrd(str(naif_id), "RADII", 3)
            _fit_center_radius_cache[naif_id] = float(max(radii))
        except spiceypy.exceptions.SpiceyError:
            _fit_center_radius_cache[naif_id] = None
    return _fit_center_radius_cache[naif_id]


def _chebyshev_sub_interval_count(intlen_s: float, chunk_s: float) -> int:
    return max(1, math.ceil(chunk_s / intlen_s))


def _fit_chebyshev_subchunk(
    naif_id: int,
    fit_center_naif_id: int,
    t_start: float,
    t_end: float,
    intlen_s: float,
    n_eval_samples: int = 40,
) -> tuple[np.ndarray, float] | None:
    """Refit Chebyshev for one sub-chunk at `intlen_s` and return coefficients
    + max km residual against SPICE truth.

    Returns `(coeffs, max_err_km)` with `coeffs` shape
    `(n_segments, 3, CHEBYSHEV_DEGREE + 1)`, or None on any SPICE sampling
    failure (caller treats as uncoverable). Mirrors
    `download/providers/objects/chebyshev._sample_body`'s fit, but fits
    every segment (not lazily) so the array can be packed into the binary.

    TODO(discontinuity-aware fitting): old (1970s-era) SPKs have small
    step discontinuities at their internal intlen boundaries — e.g.
    p10-a.bsp at jd=2442040.5 has an 11 km position step. If a segment
    straddles such a step, the polynomial interpolates exactly at the 12
    Gauss-Lobatto nodes but oscillates ~step-size between them (Pioneer 10
    Jupiter shows a 9.7 km tip at one sample out of 1295). `n_eval_samples`
    is too coarse to detect this; finer intlen doesn't help because the
    step is at a fixed time. Real fix: sub-second-cadence scan to detect
    discontinuities, then choose an intlen + grid offset that aligns
    segment boundaries to the step location. See
    `scripts/probe_diagnose_pioneer10.py` for the worked-out case.
    """
    n_nodes = CHEBYSHEV_DEGREE + 1
    k = np.arange(n_nodes)
    nodes_tau = (
        np.cos(np.pi * k / CHEBYSHEV_DEGREE) if CHEBYSHEV_DEGREE > 0 else np.zeros(1)
    )

    # Uniformly divide the sub-chunk so segments are equal-width. The binary
    # format doesn't store per-segment bounds — frontend recovers them via
    # `seg_dt = sub_chunk_duration / n_segments`. If we kept variable-width
    # segments (last one clipped to `t_end`), the implicit reconstruction
    # would land on the wrong window and τ evaluates the wrong polynomial.
    n_segments = _chebyshev_sub_interval_count(intlen_s, t_end - t_start)
    seg_dt = (t_end - t_start) / n_segments
    seg_starts = t_start + np.arange(n_segments) * seg_dt
    seg_ends = seg_starts + seg_dt

    coeffs = np.zeros((n_segments, 3, n_nodes), dtype=np.float64)
    for seg_idx in range(n_segments):
        seg_start = seg_starts[seg_idx]
        seg_end = seg_ends[seg_idx]
        mid = 0.5 * (seg_start + seg_end)
        half = 0.5 * (seg_end - seg_start)
        sample_ets = mid + half * nodes_tau
        positions = np.empty((n_nodes, 3))
        for ii, samp_et in enumerate(sample_ets):
            s = _safe_spkezr(naif_id, float(samp_et), "ECLIPJ2000", fit_center_naif_id)
            if s is None:
                return None
            positions[ii] = s[0][:3]
        for axis in range(3):
            coeffs[seg_idx, axis] = np.polynomial.chebyshev.chebfit(
                nodes_tau, positions[:, axis], CHEBYSHEV_DEGREE
            )

    # Residual evaluation.
    eval_ets = np.linspace(t_start, t_end, n_eval_samples)
    max_err = 0.0
    for et in eval_ets:
        s = _safe_spkezr(naif_id, float(et), "ECLIPJ2000", fit_center_naif_id)
        if s is None:
            return None
        truth = s[0][:3]
        seg_idx = int(
            np.clip(np.searchsorted(seg_ends, et, side="left"), 0, n_segments - 1)
        )
        seg_start = seg_starts[seg_idx]
        seg_end = seg_ends[seg_idx]
        mid = 0.5 * (seg_start + seg_end)
        half = 0.5 * (seg_end - seg_start)
        tau = (et - mid) / half
        fitted = np.array(
            [
                np.polynomial.chebyshev.chebval(tau, coeffs[seg_idx, axis])
                for axis in range(3)
            ]
        )
        err = float(np.linalg.norm(fitted - truth))
        max_err = max(max_err, err)
    return coeffs, max_err


def _fit_sub_chunk(
    naif_id: int,
    zone: Zone,
    fit_center_naif_id: int,
    mu: float,
    sub_t_start: float,
    sub_t_end: float,
    base_threshold_km: float,
) -> SubChunkFit:
    """Pick Kepler or Chebyshev for one sub-chunk and capture the fit data.

    The Method-C variant with the lower error is kept when it meets the
    threshold. A short-period orbiter gets the looser
    `zone.short_orbit_threshold_km`: its phase error shows only at deep zoom.
    Where the zone forces Kepler for such an orbiter, a record that fails the
    threshold can still ship if its ends meet it. Else the sub-chunk goes to
    Chebyshev. The periapsis gate then catches a fit that cuts far under a
    low pass, or under the surface on any pass.
    """
    fit, threshold_km, period_s = _fit_sub_chunk_to_threshold(
        naif_id,
        zone,
        fit_center_naif_id,
        mu,
        sub_t_start,
        sub_t_end,
        base_threshold_km,
    )
    return _periapsis_gate(
        naif_id, zone, fit_center_naif_id, mu, fit, threshold_km, period_s
    )


def _fit_sub_chunk_to_threshold(
    naif_id: int,
    zone: Zone,
    fit_center_naif_id: int,
    mu: float,
    sub_t_start: float,
    sub_t_end: float,
    base_threshold_km: float,
) -> tuple[SubChunkFit, float, float | None]:
    """The fit, the threshold it was held to, and the period that bounds its
    Chebyshev segments (None for the plain sweep)."""
    sub_s = sub_t_end - sub_t_start
    sub_mid = 0.5 * (sub_t_start + sub_t_end)
    cheb_bytes_per_seg = _chebyshev_bytes_per_segment(zone.float64_coeffs)

    if zone.kepler_max_center_dist_km is not None:
        mid_state = _safe_spkezr(naif_id, sub_mid, "ECLIPJ2000", fit_center_naif_id)
        if (
            mid_state is not None
            and float(np.linalg.norm(mid_state[0][:3])) > zone.kepler_max_center_dist_km
        ):
            fit = _fit_chebyshev_only(
                naif_id,
                fit_center_naif_id,
                sub_t_start,
                sub_t_end,
                base_threshold_km,
                cheb_bytes_per_seg,
                kepler_err=float("inf"),
            )
            return fit, base_threshold_km, None

    # Fit window: default ±2 days, narrowed for short-period orbits — for a
    # 2-hour lunar orbiter, a wide window averages over dozens of
    # mascon-perturbed orbits and the linear-drift assumption collapses
    # (~2500 km median error, dipping below the surface). Scaling the
    # half-window to ~2 orbital periods keeps ~150 km median error instead.
    default_half_s = max(2.0 * sub_s, 2 * S_PER_DAY)
    # Estimate the orbital period from multi-sample oscelt over a wide
    # window — a single oscelt at sub_mid is unreliable for high-e orbits
    # (INTEGRAL's instantaneous period collapses to ~3h near perigee for a
    # real multi-day orbit due to lunar third-body perturbations). Taking
    # the max period across a broad sample set biases toward the stable
    # apogee-side samples; for genuinely short-period orbits every sample
    # agrees anyway.
    prelim_window_s = truth_reach_s(sub_s)
    prelim_ets = np.linspace(sub_mid - prelim_window_s, sub_mid + prelim_window_s, 21)
    max_period_s = 0.0
    for et in prelim_ets:
        state = _safe_spkezr(naif_id, float(et), "ECLIPJ2000", fit_center_naif_id)
        if state is None:
            continue
        try:
            rp_p, ecc_p, _, _, _, _, _, _ = spiceypy.oscelt(state[0], float(et), mu)
        except spiceypy.exceptions.SpiceyError:
            continue
        if not (0 < ecc_p < 1.0 and rp_p > 0):
            continue
        period_s = 2.0 * math.pi * math.sqrt((rp_p / (1 - ecc_p)) ** 3 / mu)
        max_period_s = max(max_period_s, period_s)
    # Scale the fit window to ~2 orbital periods: too wide collapses the
    # linear-drift fit for short-period orbits (mascon/J2 perturbation, plus
    # np.unwrap unreliability past 4+ wraps near Nyquist); too narrow misses
    # the meaningful arc for long-period orbits (INTEGRAL, halo).
    if max_period_s > 0:
        fit_half_s = min(default_half_s, 2.0 * max_period_s)
    else:
        fit_half_s = default_half_s
    # 200 fit samples gives Nyquist-clean coverage at any reasonable window.
    fit_ets = np.linspace(sub_mid - fit_half_s, sub_mid + fit_half_s, 200)
    variants = _fit_method_c(naif_id, fit_center_naif_id, mu, fit_ets)
    if zone.reject_subsurface_kepler and variants:
        radius_km = _fit_center_max_radius_km(fit_center_naif_id)
        if radius_km is not None:
            variants = [v for v in variants if v["a_km"] * (1.0 - v["e"]) > radius_km]

    kepler_err = float("inf")
    if variants:
        eval_ets = np.linspace(sub_t_start, sub_t_end, 20)
        best_v: tuple[dict, float] | None = None
        for v in variants:
            err = _kepler_max_err_km(v, naif_id, fit_center_naif_id, eval_ets)
            if best_v is None or err < best_v[1]:
                best_v = (v, err)
        if best_v is not None:
            kepler_err = best_v[1]
            # Prefer the prelim multi-sample max period over the fitted
            # snapshot's a_km: for high-e orbits the snapshot near perigee
            # collapses to nonsense (INTEGRAL: a=17000 km, fitted period
            # ~6h vs real ~3-day), wrongly forcing Kepler as short-period.
            period_s = (
                max_period_s
                if max_period_s > 0
                else 2 * math.pi * math.sqrt(best_v[0]["a_km"] ** 3 / mu)
            )
            is_short_period = period_s < zone.short_orbit_period_s
            threshold_km = (
                max(base_threshold_km, zone.short_orbit_threshold_km)
                if is_short_period
                else base_threshold_km
            )
            forced = is_short_period and zone.short_orbit_forces_kepler
            if kepler_err <= threshold_km:
                fit = _kepler_sub_chunk(
                    best_v[0],
                    zone,
                    sub_t_start,
                    sub_t_end,
                    kepler_err,
                    f"{best_v[0]['mode']} thresh={threshold_km:.0f}km",
                )
                return fit, threshold_km, period_s if forced else None
            if forced:
                fit = _forced_short_period(
                    naif_id,
                    zone,
                    fit_center_naif_id,
                    mu,
                    sub_t_start,
                    sub_t_end,
                    period_s,
                    variants,
                    best_v,
                    threshold_km,
                    cheb_bytes_per_seg,
                )
                return fit, threshold_km, period_s
        else:
            threshold_km = base_threshold_km
    else:
        threshold_km = base_threshold_km

    fit = _fit_chebyshev_only(
        naif_id,
        fit_center_naif_id,
        sub_t_start,
        sub_t_end,
        threshold_km,
        cheb_bytes_per_seg,
        kepler_err,
    )
    return fit, threshold_km, None


def _kepler_sub_chunk(
    elts: dict,
    zone: Zone,
    sub_t_start: float,
    sub_t_end: float,
    max_err_km: float,
    detail: str,
) -> SubChunkFit:
    method = METHOD_KEPLER_DRIFT if elts.get("mode") == "drift" else METHOD_KEPLER_PURE
    return SubChunkFit(
        method=method,
        t_start_et=sub_t_start,
        t_end_et=sub_t_end,
        bytes=_kepler_bytes(method, zone.float64_coeffs),
        max_err_km=max_err_km,
        detail=detail,
        kepler_elts=elts,
    )


def _forced_short_period(
    naif_id: int,
    zone: Zone,
    fit_center_naif_id: int,
    mu: float,
    sub_t_start: float,
    sub_t_end: float,
    period_s: float,
    variants: list[dict],
    best_v: tuple[dict, float],
    threshold_km: float,
    cheb_bytes_per_seg: int,
) -> SubChunkFit:
    """Fit for a short-period sub-chunk whose Method-C error is over threshold.

    A Kepler record ships when its ends meet the threshold, which bounds the
    step at each boundary, and its interior error stays within
    `_FORCED_MAX_ERR_FACTOR` thresholds. Else Chebyshev takes the sub-chunk.
    Where Chebyshev cannot cover it, the best Kepler record ships, so the
    probe stays visible.
    """
    checked = _short_period_candidates(
        naif_id, fit_center_naif_id, mu, sub_t_start, sub_t_end, period_s, variants
    )
    passing = [
        (elts, check)
        for elts, check in checked
        if check.edge_err_km <= threshold_km
        and check.max_err_km <= _FORCED_MAX_ERR_FACTOR * threshold_km
    ]
    if passing:
        elts, check = min(passing, key=lambda pair: pair[1].max_err_km)
        kind = "snapshot" if any(elts is v for v in variants) else "lsq"
        return _kepler_sub_chunk(
            elts,
            zone,
            sub_t_start,
            sub_t_end,
            check.max_err_km,
            f"{elts['mode']} {kind} short-period-forced "
            f"(err {check.max_err_km:.0f}km, edge {check.edge_err_km:.0f}km)",
        )

    cheb = _fit_chebyshev_only(
        naif_id,
        fit_center_naif_id,
        sub_t_start,
        sub_t_end,
        threshold_km,
        cheb_bytes_per_seg,
        best_v[1],
        period_s=period_s,
    )
    best = min(checked, key=lambda pair: pair[1].max_err_km, default=None)
    logger.info(
        "naif=%d et=%.0f: short-period Kepler fails its gate (%s, threshold %.0f km)"
        " -> %s %s",
        naif_id,
        sub_t_start,
        f"err {best[1].max_err_km:.0f} km, edge {best[1].edge_err_km:.0f} km"
        if best is not None
        else "SPICE serves too few epochs",
        threshold_km,
        cheb.method,
        cheb.detail,
    )
    if cheb.method != METHOD_UNCOVERABLE:
        return cheb
    if best is not None:
        elts, err = best[0], best[1].max_err_km
    else:
        elts, err = best_v
    return _kepler_sub_chunk(
        elts,
        zone,
        sub_t_start,
        sub_t_end,
        err,
        f"{elts['mode']} short-period-forced fallback (err {err:.0f}km)",
    )


# Residual samples per orbit for an escalated short-period sub-chunk, and
# their maximum per sub-chunk.
_CHEB_EVAL_PER_ORBIT = 16
_CHEB_MAX_EVAL = 4096


def _chebyshev_sweep(
    sub_s: float, period_s: float | None
) -> tuple[tuple[float, ...], int]:
    """Intlens to try (days, coarsest first) and residual samples per fit."""
    if period_s is None or 2.0 * period_s < INTLEN_SWEEP_DAYS[-1] * S_PER_DAY:
        return INTLEN_SWEEP_DAYS, 40
    sweep = tuple(d for d in INTLEN_SWEEP_DAYS if d * S_PER_DAY <= 2.0 * period_s)
    n_eval = min(
        _CHEB_MAX_EVAL,
        max(40, math.ceil(_CHEB_EVAL_PER_ORBIT * sub_s / period_s) + 1),
    )
    return sweep, n_eval


def _fit_chebyshev_only(
    naif_id: int,
    fit_center_naif_id: int,
    sub_t_start: float,
    sub_t_end: float,
    threshold_km: float,
    cheb_bytes_per_seg: int,
    kepler_err: float,
    period_s: float | None = None,
) -> SubChunkFit:
    """Chebyshev fit of one sub-chunk at the coarsest segment length that
    meets `threshold_km`, else the most accurate one: bytes grow with the
    segment count.

    With `period_s`, segments span at most two orbits, all a degree-11
    polynomial can follow, and the residual check samples every orbit. A
    period under half the finest segment comes from broken elements, not an
    orbit, so it gets the plain sweep.
    """
    sub_s = sub_t_end - sub_t_start
    sweep, n_eval = _chebyshev_sweep(sub_s, period_s)
    best_under: tuple[float, float, np.ndarray] | None = None
    best_over: tuple[float, float, np.ndarray] | None = None
    prev_n_segments = 0
    for intlen_d in sweep:
        seg_s = min(intlen_d * S_PER_DAY, sub_s)
        n_segments = _chebyshev_sub_interval_count(seg_s, sub_s)
        if n_segments == prev_n_segments:
            continue
        prev_n_segments = n_segments
        result = _fit_chebyshev_subchunk(
            naif_id, fit_center_naif_id, sub_t_start, sub_t_end, seg_s, n_eval
        )
        if result is None:
            return SubChunkFit(
                method=METHOD_UNCOVERABLE,
                t_start_et=sub_t_start,
                t_end_et=sub_t_end,
                bytes=0,
                max_err_km=float("nan"),
                detail="spkezr failed mid-sub-chunk",
            )
        coeffs, err = result
        if err <= threshold_km:
            best_under = (intlen_d, err, coeffs)
            break
        if best_over is None or err < best_over[1]:
            best_over = (intlen_d, err, coeffs)

    chosen = best_under if best_under is not None else best_over
    if chosen is None:
        return SubChunkFit(
            method=METHOD_UNCOVERABLE,
            t_start_et=sub_t_start,
            t_end_et=sub_t_end,
            bytes=0,
            max_err_km=float("nan"),
            detail="no fits possible",
        )
    intlen_d, err, coeffs = chosen
    detail = (
        f"intlen={intlen_d}d kepler_err={kepler_err:.1g}km"
        if best_under is not None
        else f"intlen={intlen_d}d OVER_THRESH"
    )
    return SubChunkFit(
        method=METHOD_CHEBYSHEV,
        t_start_et=sub_t_start,
        t_end_et=sub_t_end,
        bytes=coeffs.shape[0] * cheb_bytes_per_seg,
        max_err_km=err,
        detail=detail,
        chebyshev_intlen_s=intlen_d * S_PER_DAY,
        chebyshev_coeffs=coeffs,
    )


# Periapsis gate. A truth pass under this altitude is held to a fraction of
# it; any higher pass only has to stay above the surface.
_PERI_LOW_PASS_KM = 500.0
# The fraction, and a floor: a few km on a grazing pass is the source's own
# noise.
_PERI_GATE_ALT_FRACTION = 0.5
_PERI_GATE_FLOOR_KM = 5.0
# A fit can sit this much farther off between its check samples than its
# measured error, so passes that high are checked too.
_PERI_ERR_MARGIN_KM = 500.0
# Osculating periapses wander with perturbations, and the scan samples a pass
# a quarter of its timescale apart; this margin keeps a pass near the band.
_PERI_SCAN_SLACK_KM = 500.0
_PERI_COARSE_SAMPLES = 33
_PERI_SCAN_MAX_SAMPLES = 2048
_PERI_REFINE_STEP_S = 10.0
# Each pass is checked this far either side of its lowest scan sample, so a
# fit whose own periapsis lags still shows its lowest point.
_PERI_HALF_WINDOW_S = 1200.0


@dataclass(frozen=True)
class _Surface:
    """The fit centre's RADII ellipsoid, which the gate measures altitude
    from: on Mars or Earth a polar pass reads ~20 km low against the largest
    radius, and on Jupiter or Saturn ~5,000 km."""

    radii_km: tuple[float, float, float]
    frame: str | None  # body-fixed frame; None for a sphere

    @property
    def max_km(self) -> float:
        return max(self.radii_km)

    def rotations(self, ets: np.ndarray) -> np.ndarray | None:
        if self.frame is None:
            return None
        return np.array(
            [spiceypy.pxform("ECLIPJ2000", self.frame, float(et)) for et in ets]
        )

    def altitudes_km(self, pos: np.ndarray, rot: np.ndarray | None) -> np.ndarray:
        """Height of each position over the surface point below it."""
        r = np.linalg.norm(pos, axis=1)
        if rot is None:
            return r - self.radii_km[0]
        u = np.einsum("nij,nj->ni", rot, pos) / r[:, None]
        return r - 1.0 / np.sqrt(((u / np.asarray(self.radii_km)) ** 2).sum(axis=1))


_gate_surface_cache: dict[int, _Surface | None] = {}


def _gate_surface(center_naif_id: int) -> _Surface | None:
    """Surface of a planet or moon fit centre, None for any other.

    Small bodies hold a 0.5 km threshold, and the Sun has no low passes. The
    Moon and Venus have spherical RADII. A body whose orientation the pool
    lacks falls back to its smallest radius: no surface point is lower, so a
    real pass is never taken for a source fault.
    """
    if center_naif_id in _gate_surface_cache:
        return _gate_surface_cache[center_naif_id]
    surface = None
    if 100 < center_naif_id < 1000:
        try:
            a, b, c = spiceypy.bodvrd(str(center_naif_id), "RADII", 3)[1]
            radii = (float(a), float(b), float(c))
        except spiceypy.exceptions.SpiceyError:
            radii = None
        if radii is not None:
            surface = _Surface(radii, None)
            if max(radii) > min(radii):
                try:
                    frame = spiceypy.cidfrm(center_naif_id)[1]
                    spiceypy.pxform("ECLIPJ2000", frame, 0.0)
                    surface = _Surface(radii, frame)
                except spiceypy.exceptions.SpiceyError:
                    r_min = min(radii)
                    surface = _Surface((r_min, r_min, r_min), None)
    _gate_surface_cache[center_naif_id] = surface
    return surface


def _periapsis_band_km(zone: Zone, fit: SubChunkFit) -> float:
    """Truth altitude under which this fit's error could take it below the
    surface. It takes the zone's widest threshold, not the one the fit held,
    so a recheck of a cached fit gets the same band."""
    err = math.inf if math.isnan(fit.max_err_km) else fit.max_err_km
    return (
        max(
            _PERI_LOW_PASS_KM,
            zone.accuracy_threshold_km,
            zone.short_orbit_threshold_km,
            err,
        )
        + _PERI_ERR_MARGIN_KM
    )


@dataclass(frozen=True)
class _PeriWindow:
    """One pass: the epochs it is checked on, the truth's lowest altitude
    among them, and the body's orientation there (None for a sphere)."""

    ets: np.ndarray
    alt_true_km: float
    rot: np.ndarray | None


def _pass_centres(
    ets: np.ndarray,
    r: np.ndarray,
    below_r: float,
    half_s: float,
    taken: list[float],
) -> list[float]:
    """Epochs of the local minima of `r` under `below_r`, lowest first, each
    more than `half_s` from the others and from `taken`.

    On a noisy near-circular orbit nearly every sample is a minimum, so this
    leaves one every `half_s`: ~36 windows per half-day sub-chunk, most of
    the gate's CPU.
    """
    left = np.r_[True, r[1:] <= r[:-1]]
    right = np.r_[r[:-1] <= r[1:], True]
    minima = np.flatnonzero(left & right & (r < below_r))
    centres: list[float] = []
    for i in minima[np.argsort(r[minima], kind="stable")]:
        et = float(ets[i])
        if all(abs(et - c) > half_s for c in [*taken, *centres]):
            centres.append(et)
    return centres


@dataclass(frozen=True)
class _PeriScan:
    """Truth over one sub-chunk near a body, shared by every candidate fit."""

    t0: float
    t1: float
    scan_ets: np.ndarray
    step_s: float
    refine_s: float
    truth_centres: list[float]
    truth_windows: list[_PeriWindow]


def _periapsis_scan(
    naif_id: int,
    fit_center_naif_id: int,
    mu: float,
    surface: _Surface,
    band_km: float,
    t0: float,
    t1: float,
) -> _PeriScan | None:
    """The truth's passes under `band_km`, or None, after a coarse look,
    when the truth stays far above it."""
    coarse_ets, coarse = _sample_truth(
        naif_id, fit_center_naif_id, np.linspace(t0, t1, _PERI_COARSE_SAMPLES)
    )
    reach_r = surface.max_km + band_km + _PERI_SCAN_SLACK_KM
    lowest = math.inf
    tau = math.inf  # periapsis passage timescale, rp / v_p
    for et, st in zip(coarse_ets, coarse, strict=True):
        r = float(np.linalg.norm(st[:3]))
        rp, tau_here = r, r / max(float(np.linalg.norm(st[3:])), 1e-9)
        try:
            elts = spiceypy.oscelt(st, float(et), mu)
        except spiceypy.exceptions.SpiceyError:
            elts = None
        if elts is not None and elts[0] > 0:
            rp = float(elts[0])
            tau_here = rp / math.sqrt(mu * (1.0 + float(elts[1])) / rp)
        lowest = min(lowest, r, rp)
        tau = min(tau, tau_here)
    if lowest > reach_r:
        return None

    sub_s = t1 - t0
    step = min(
        max(0.25 * tau, _PERI_REFINE_STEP_S, sub_s / _PERI_SCAN_MAX_SAMPLES),
        sub_s / (_PERI_COARSE_SAMPLES - 1),
    )
    scan_ets, scan = _sample_truth(
        naif_id, fit_center_naif_id, np.append(np.arange(t0, t1, step), t1)
    )
    if len(scan_ets) == 0:
        return None
    centres = _pass_centres(
        scan_ets,
        np.linalg.norm(scan[:, :3], axis=1),
        reach_r,
        max(_PERI_HALF_WINDOW_S, 2.0 * step),
        [],
    )
    found = _PeriScan(
        t0, t1, scan_ets, step, max(_PERI_REFINE_STEP_S, 0.01 * tau), centres, []
    )
    windows = [
        _truth_window(naif_id, fit_center_naif_id, surface, found, c) for c in centres
    ]
    return dataclasses.replace(
        found, truth_windows=[w for w in windows if w is not None]
    )


def _truth_window(
    naif_id: int,
    fit_center_naif_id: int,
    surface: _Surface,
    scan: _PeriScan,
    centre: float,
) -> _PeriWindow | None:
    """The pass around `centre`, or None when the truth there goes under the
    surface: a source fault no fit can mend. Truth and fit are compared on
    the same epochs, so a fit that follows the truth passes."""
    half_s = max(_PERI_HALF_WINDOW_S, 2.0 * scan.step_s)
    lo, hi = max(scan.t0, centre - half_s), min(scan.t1, centre + half_s)
    ets, truth = _sample_truth(
        naif_id, fit_center_naif_id, np.append(np.arange(lo, hi, scan.refine_s), hi)
    )
    if len(truth) == 0:
        return None
    rot = surface.rotations(ets)
    alt_true = float(surface.altitudes_km(truth[:, :3], rot).min())
    if alt_true < 0.0:
        return None
    return _PeriWindow(ets, alt_true, rot)


def _periapsis_windows(
    naif_id: int,
    fit_center_naif_id: int,
    surface: _Surface,
    scan: _PeriScan,
    fit: SubChunkFit,
) -> list[_PeriWindow]:
    """The truth's passes, plus the fit's own low points away from them: a
    fit can dip where the truth does not."""
    centres = _pass_centres(
        scan.scan_ets,
        np.nan_to_num(
            np.linalg.norm(_fit_positions(fit, scan.scan_ets), axis=1), nan=np.inf
        ),
        surface.max_km + _PERI_LOW_PASS_KM + _PERI_SCAN_SLACK_KM,
        max(_PERI_HALF_WINDOW_S, 2.0 * scan.step_s),
        scan.truth_centres,
    )
    windows = list(scan.truth_windows)
    for centre in centres:
        w = _truth_window(naif_id, fit_center_naif_id, surface, scan, centre)
        if w is not None:
            windows.append(w)
    return windows


def _periapsis_need_km(alt_true_km: float) -> float:
    """Lowest altitude a fit may reach on a pass whose truth is this high."""
    if alt_true_km > _PERI_LOW_PASS_KM:
        return 0.0
    return min(_PERI_GATE_ALT_FRACTION * alt_true_km, alt_true_km - _PERI_GATE_FLOOR_KM)


def _periapsis_shortfall_km(
    fit: SubChunkFit, windows: list[_PeriWindow], surface: _Surface
) -> float:
    """How far the fit's lowest altitude sits under what the gate needs, at
    the worst pass; 0 when it passes everywhere."""
    worst = 0.0
    for w in windows:
        alt_fit = float(
            np.nanmin(surface.altitudes_km(_fit_positions(fit, w.ets), w.rot))
        )
        worst = max(worst, _periapsis_need_km(w.alt_true_km) - alt_fit)
    return worst


@dataclass(frozen=True)
class _PeriCheck:
    """The gate's verdict on one fit, with the truth it was judged on."""

    scan: _PeriScan
    surface: _Surface
    windows: list[_PeriWindow]
    shortfall_km: float


def _periapsis_check(
    naif_id: int,
    zone: Zone,
    fit_center_naif_id: int,
    mu: float,
    fit: SubChunkFit,
) -> _PeriCheck | None:
    """The gate's check of one fit; None when it has no pass to check."""
    surface = _gate_surface(fit_center_naif_id)
    if surface is None:
        return None
    scan = _periapsis_scan(
        naif_id,
        fit_center_naif_id,
        mu,
        surface,
        _periapsis_band_km(zone, fit),
        fit.t_start_et,
        fit.t_end_et,
    )
    if scan is None:
        return None
    windows = _periapsis_windows(naif_id, fit_center_naif_id, surface, scan, fit)
    return _PeriCheck(
        scan, surface, windows, _periapsis_shortfall_km(fit, windows, surface)
    )


def _periapsis_gate(
    naif_id: int,
    zone: Zone,
    fit_center_naif_id: int,
    mu: float,
    fit: SubChunkFit,
    threshold_km: float,
    period_s: float | None,
) -> SubChunkFit:
    """Move a fit that passes far under the truth, or under the surface
    while the truth is above it, to finer Chebyshev until it passes.

    The thresholds allow hundreds of km, more than a low periapsis altitude.
    A candidate also keeps the fit's own error bound. When no finer length
    passes, the candidate closest to passing ships, so the probe stays
    visible, and a warning names why.
    """
    if fit.method == METHOD_UNCOVERABLE:
        return fit
    check = _periapsis_check(naif_id, zone, fit_center_naif_id, mu, fit)
    if check is None or check.shortfall_km <= 0.0:
        return fit

    sub_s = fit.t_end_et - fit.t_start_et
    sweep, n_eval = _chebyshev_sweep(sub_s, period_s)
    limit_km = (
        max(threshold_km, fit.max_err_km)
        if math.isfinite(fit.max_err_km)
        else threshold_km
    )
    prev_n_segments = (
        fit.chebyshev_coeffs.shape[0] if fit.chebyshev_coeffs is not None else 0
    )
    best, best_shortfall = fit, check.shortfall_km
    misses: dict[str, int] = {
        "still low (source step or spike)": 0,
        "over the error bound": 0,
        "not served by SPICE": 0,
    }
    for intlen_d in sweep:
        seg_s = min(intlen_d * S_PER_DAY, sub_s)
        n_segments = _chebyshev_sub_interval_count(seg_s, sub_s)
        if n_segments <= prev_n_segments:
            continue
        prev_n_segments = n_segments
        result = _fit_chebyshev_subchunk(
            naif_id, fit_center_naif_id, fit.t_start_et, fit.t_end_et, seg_s, n_eval
        )
        if result is None:
            misses["not served by SPICE"] += 1
            continue
        coeffs, err = result
        if err > limit_km:
            misses["over the error bound"] += 1
            continue
        candidate = SubChunkFit(
            method=METHOD_CHEBYSHEV,
            t_start_et=fit.t_start_et,
            t_end_et=fit.t_end_et,
            bytes=coeffs.shape[0] * _chebyshev_bytes_per_segment(zone.float64_coeffs),
            max_err_km=err,
            detail=f"intlen={intlen_d}d peri-gate (was {fit.detail})",
            chebyshev_intlen_s=intlen_d * S_PER_DAY,
            chebyshev_coeffs=coeffs,
        )
        cand_shortfall = _periapsis_shortfall_km(
            candidate,
            _periapsis_windows(
                naif_id, fit_center_naif_id, check.surface, check.scan, candidate
            ),
            check.surface,
        )
        if cand_shortfall <= 0.0:
            logger.info(
                "naif=%d et=%.0f: periapsis %.0f km too low -> chebyshev intlen=%sd",
                naif_id,
                fit.t_start_et,
                check.shortfall_km,
                intlen_d,
            )
            return candidate
        misses["still low (source step or spike)"] += 1
        if cand_shortfall < best_shortfall:
            best, best_shortfall = candidate, cand_shortfall
    logger.warning(
        "naif=%d et=%.0f: periapsis still %.0f km too low, no finer fit passes"
        " (%s); shipping %s",
        naif_id,
        fit.t_start_et,
        best_shortfall,
        ", ".join(f"{n} {why}" for why, n in misses.items() if n)
        or "no finer segment length",
        best.detail,
    )
    return dataclasses.replace(
        best, detail=f"{best.detail} peri-gate failed ({best_shortfall:.0f}km low)"
    )


def size_chunk(
    naif_id: int,
    zone: Zone,
    t_start: float,
    t_end: float,
    fit_center_naif_id: int | None = None,
) -> ChunkSizing:
    """Slice the streaming chunk into Kepler-width sub-chunks, fit each
    independently, and sum their byte cost.

    `fit_center_naif_id` overrides the zone's default fit center — e.g. a
    lunar orbiter in `earth-moon` fits around the Moon (301) instead of
    Earth (399). Falls back to `zone.fit_center_naif_id` when None; the
    caller decides whether the probe sits inside an alternate primary's
    Hill sphere, this function just routes mu + spkezr accordingly.
    """
    center = (
        fit_center_naif_id
        if fit_center_naif_id is not None
        else zone.fit_center_naif_id
    )
    try:
        mu = spiceypy.bodvrd(str(center), "GM", 1)[1][0]
    except spiceypy.exceptions.SpiceyError:
        return ChunkSizing(0, 0, 0, 1, float("inf"), [])

    base_threshold_km = threshold_for(zone, naif_id)
    sub_s = zone.kepler_subchunk_days * S_PER_DAY

    sub_chunks: list[SubChunkFit] = []
    cur = t_start
    while cur < t_end:
        nxt = min(cur + sub_s, t_end)
        sub_chunks.append(
            _fit_sub_chunk(naif_id, zone, center, mu, cur, nxt, base_threshold_km)
        )
        cur = nxt

    n_kepler = sum(
        1 for s in sub_chunks if s.method in (METHOD_KEPLER_PURE, METHOD_KEPLER_DRIFT)
    )
    n_chebyshev = sum(1 for s in sub_chunks if s.method == METHOD_CHEBYSHEV)
    n_uncoverable = sum(1 for s in sub_chunks if s.method == METHOD_UNCOVERABLE)
    finite_errs = [s.max_err_km for s in sub_chunks if math.isfinite(s.max_err_km)]
    return ChunkSizing(
        total_bytes=sum(s.bytes for s in sub_chunks),
        n_kepler=n_kepler,
        n_chebyshev=n_chebyshev,
        n_uncoverable=n_uncoverable,
        max_err_km=max(finite_errs, default=0.0),
        sub_chunks=sub_chunks,
    )
