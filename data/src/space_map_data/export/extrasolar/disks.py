"""The accretion disk of the black hole of an X-ray binary: the System `disk`
record that a client draws.

A black hole has a disk when it is the compact object of an X-ray binary
with an orbital period, and has a mass. A dormant black hole has none. The
record is in the state that the binary is drawn in, by its X-ray binary row:

- `state`: `quiescent` for a transient, `bright` for a persistent source.
  With no `variability` it is `quiescent`, assumed: most black-hole binaries
  are transients.
- `outer_radius` (km): from the orbit's separation, by Kepler's third law
  from the period and the two masses. A bright disk ends at the tidal
  radius, TIDAL_REACH of the hole's Roche lobe (Eggleton 1983, ApJ 268, 368).
  A quiescent disk ends at QUIESCENT_REACH of the distance from the hole to
  L1. It is assumed for a high-mass binary, whose disk is fed by a wind and
  is smaller than its lobe allows, and with an assumed period, donor mass or
  hole mass. A low-mass donor with no mass is the main-sequence star that
  fills its lobe at that period, M = 0.11 M☉ per hour (Frank, King & Raine
  2002, Accretion Power in Astrophysics, eq. 4.11), at most LOW_MASS_DONOR. A
  high-mass donor with no mass gives no disk.
- `inner_radius` (km): 6 GM/c², the innermost stable orbit of a hole with no
  spin, for a bright disk. A quiescent disk is cut at TRUNCATION_RS
  Schwarzschild radii, assumed: the inner end of the 10³ to 10⁴ where a hot,
  transparent flow replaces the disk (Narayan, Barret & McClintock 1997,
  ApJ 482, 448). It is assumed with an assumed hole mass too. With the inner
  edge outside the outer edge, as a cut quiescent disk of a close orbit can
  have, there is no disk.
- `inclination` (deg): the orbit's, from `inclination_source`: a paper, which
  `references` cites, else WATCHDOG or BlackCAT. A range gives its middle.
  With none, or a limit, it is ISOTROPIC_MEDIAN, held inside the limit,
  assumed. The sources give 0 to 90°: the sense of the rotation is not known.
- `position_angle` (deg east of north), with its 1σ error: the node of the
  disk where the gas recedes from the Sun. It is 90° less than the position
  angle of the disk's axis, the row's `disk_axis`, whose papers `references`
  cites. `position_angle_source` is `orbit` for the axis of the orbit, or
  `jet` for the approaching jet: the jet follows the spin of the hole and the
  outer disk the orbit, so that angle is assumed. Null, and assumed, for
  every other disk.
- `abs_mag`: the absolute magnitude of the disk alone, as G. The first that
  the binary has:
  1. BlackCAT's magnitude of the state in an optical band (EXTINCTION),
     less the dust of BlackCAT's E(B−V) and the distance modulus of the
     hole's System `distance`, where a client places the hole. The band
     stands for G, with no colour term, and the 0.1 mag between the AB zero
     point of BlackCAT and G's Vega one is ignored. A bright disk has all of
     the light (`abs_mag_source` `blackcat`). A quiescent disk has
     QUIESCENT_SHARE of the binary's, assumed (`blackcat-system`). A
     magnitude with no E(B−V) keeps its dust, assumed. The rule does not
     apply with no System distance (also when a catalogue of the binary has
     one), with only a limit on E(B−V), or where the light may be the
     donor's: a donor hotter than a K star or off the main sequence
     (`hot_or_evolved`), or a quiescent magnitude outside those of the disk
     at the two ends of QUIESCENT_BAND: a donor's light, or too little for
     a disk.
  2. bright: a steady thin disk (Shakura & Sunyaev 1973, A&A 24, 337) that
     radiates WATCHDOG's mean bolometric luminosity, assumed (`watchdog`). It
     has no heating by the X-rays, so it is a lower bound of the light.
  3. quiescent: a disk at QUIESCENT_KELVIN all over, assumed (null).
  A bright disk with none of these gives no disk. Rules 2 and 3 sum the light
  as `model_magnitude` does.
- `assumed`: the fields above that a rule fills, not a measurement.
"""

import math
import re
from collections.abc import Callable, Mapping
from enum import StrEnum

import numpy as np
import pyarrow as pa

from space_map_data.constants.planets.families import SOLAR_RADIUS_KM, SUN_TEFF
from space_map_data.constants.stars.disk_axes import Kind
from space_map_data.constants.stars.families import SUN_ABSOLUTE_G
from space_map_data.export.extrasolar import citations
from space_map_data.extrasolar.sources.xray_binaries import KIND
from space_map_data.extrasolar.systems.orbits import LITERATURE
from space_map_data.extrasolar.tables import (
    BLACKCAT,
    FORTIN_HMXB,
    FORTIN_LMXB,
    WATCHDOG,
)

QUIESCENT, BRIGHT = "quiescent", "bright"
PERSISTENT = "persistent"
# `abs_mag_source` of a quiescent disk: the catalogue's magnitude is the
# binary's.
BLACKCAT_SYSTEM = f"{BLACKCAT}-system"
DISK = pa.struct(
    [
        pa.field("state", pa.string()),
        pa.field("inner_radius", pa.float64()),
        pa.field("outer_radius", pa.float64()),
        pa.field("inclination", pa.float32()),
        pa.field("position_angle", pa.float32()),
        pa.field("position_angle_error", pa.float32()),
        pa.field("abs_mag", pa.float32()),
        pa.field("inclination_source", pa.string()),
        pa.field("position_angle_source", pa.string()),
        pa.field("abs_mag_source", pa.string()),
        pa.field("assumed", pa.list_(pa.string())),
        pa.field("references", pa.list_(citations.CITATION)),
    ]
)
# The container has no struct type: a list of at most one item.
FIELD = pa.field("disk", pa.list_(DISK))
# The X-ray binary columns that `disk` reads.
COLUMNS = (
    "kind",
    "donor_spectral_type",
    "variability",
    "orbital_period",
    "orbital_period_assumed",
    "donor_mass",
    "donor_mass_assumed",
    "inclination",
    "inclination_lower",
    "inclination_upper",
    "inclination_source",
    "inclination_reference",
    "mean_luminosity",
    "outburst_mag",
    "outburst_band",
    "quiescent_mag",
    "quiescent_band",
    "reddening",
    "reddening_lower",
    "reddening_upper",
    "disk_axis",
    "disk_axis_error",
    "disk_axis_kind",
    "disk_axis_references",
)


class NoDisk(StrEnum):
    """Why a black hole has no disk."""

    MASS = "no mass"
    PERIOD = "no orbital period"
    DONOR = "no donor mass, not low-mass"
    WIDTH = "inner edge outside the outer edge"
    LIGHT = "bright, no magnitude and no luminosity"


# km³/s², km/s, and 2GM☉/c² in km.
GM_SUN = 1.32712440018e11
LIGHT_SPEED = 299792.458
RS_KM = 2 * GM_SUN / LIGHT_SPEED**2
SECONDS_PER_DAY = 86400.0
HOURS_PER_DAY = 24.0
# W m⁻² K⁻⁴.
STEFAN_BOLTZMANN = 5.670374419e-8
WATTS_PER_ERG_S = 1e-7
METRES_PER_KM = 1e3
# The share of its rest energy that the gas of `thin_disk` radiates down to
# 3 r_s: with this value the profile adds up to the luminosity.
EFFICIENCY = 1 / 12
ISCO_RS = 3.0
TRUNCATION_RS = 1e3
TIDAL_REACH = 0.9
# Between 0.55 and 0.75, the two places that Calvelo et al. 2009
# (arXiv:0905.1491) find for the hot spot at the edge of the quiescent disk
# of XTE J1118+480, by its Hα line.
QUIESCENT_REACH = 0.65
# M☉ per hour of period, and the most that a low-mass donor has.
MAIN_SEQUENCE_DONOR = 0.11
LOW_MASS_DONOR = 1.0
# The median inclination of orbits with no preferred direction.
ISOTROPIC_MEDIAN = 60.0
# The disk's share of the light of A0620-00 in quiescence: 35.8 ± 6.6 % in V
# (Zheng et al., arXiv:2112.07842) and 37 ± 13 % at 550 nm (Shahbaz et al.
# 2004, arXiv:astro-ph/0408057). No catalogue gives the share of a binary.
QUIESCENT_SHARE = 0.4
# K. In the disc instability model a quiescent disk is cold all over, under
# a critical effective temperature of about 5,800 K, and its temperature is
# flat with radius (Lasota 2001, New Astron. Rev. 45, 449, sect. 5.5). The
# upper end of QUIESCENT_BAND rounds that limit; the lower end is assumed.
# QUIESCENT_KELVIN is assumed: a round value among the temperatures that the
# catalogue magnitudes in the band give their disks.
QUIESCENT_BAND = (3000.0, 6000.0)
QUIESCENT_KELVIN = 3700.0
# Spectral classes hotter than K, and a luminosity class (I to V).
HOT_CLASSES = frozenset("OBAFG")
LUMINOSITY_CLASS = re.compile(r"[IV]+")
# A_band / E(B−V) of the optical bands (Schlegel, Finkbeiner & Davis 1998,
# ApJ 500, 525, table 6: Landolt B, V, R, I and SDSS g, r, i).
EXTINCTION = {
    "B": 4.315,
    "V": 3.315,
    "R": 2.673,
    "I": 1.940,
    "g": 3.793,
    "r": 2.751,
    "i": 2.086,
}
# hc/λk at the pivot of Gaia's G band, 621.8 nm, in K.
BAND_KELVIN = 14387.77 / 0.6218
# The least share of its face that a disk shows: its gas has a height.
EDGE_ON_SHARE = 0.1
RINGS = 256
LOW_MASS, HIGH_MASS = KIND[FORTIN_LMXB], KIND[FORTIN_HMXB]


def roche_lobe(ratio: float) -> float:
    """The radius of the sphere with the volume of the Roche lobe of a star,
    over the separation, for `ratio`, the star's mass over its companion's
    (Eggleton 1983)."""
    cube_root = ratio ** (1 / 3)
    return 0.49 * cube_root**2 / (0.6 * cube_root**2 + math.log1p(cube_root))


def l1_distance(mass: float, companion: float) -> float:
    """The distance from a star to the inner Lagrangian point, over the
    separation: where gravity and the orbit's rotation balance on the line
    to the companion."""
    total = mass + companion
    low, high = 0.0, 1.0
    for _ in range(60):
        x = (low + high) / 2
        pull = -mass / x**2 + companion / (1 - x) ** 2 + total * x - companion
        low, high = (x, high) if pull < 0 else (low, x)
    return (low + high) / 2


def _band_light(kelvin: np.ndarray | float) -> np.ndarray:
    """The G-band light of a black body, in units of 2hc²/λ⁵."""
    with np.errstate(over="ignore"):
        return 1 / np.expm1(BAND_KELVIN / np.asarray(kelvin, np.float64))


def model_magnitude(
    inner: float,
    outer: float,
    kelvin: Callable[[np.ndarray], np.ndarray],
    inclination: float,
) -> float:
    """The absolute G of a flat black-body disk from `inner` to `outer` (km)
    whose surface is at `kelvin(radius)`, seen at `inclination` (deg): the
    light of one face against the Sun's disc at the Sun's magnitude. The
    disk shows at least EDGE_ON_SHARE of its face."""
    edges = np.geomspace(inner, outer, RINGS + 1)
    middles = np.sqrt(edges[1:] * edges[:-1])
    light = float(np.sum(_band_light(kelvin(middles)) * np.diff(edges**2)))
    share = max(abs(math.cos(math.radians(inclination))), EDGE_ON_SHARE)
    sun = SOLAR_RADIUS_KM**2 * float(_band_light(SUN_TEFF))
    return SUN_ABSOLUTE_G - 2.5 * math.log10(light * share / sun)


def thin_disk(luminosity: float, rs: float) -> Callable[[np.ndarray], np.ndarray]:
    """The surface temperature (K) at a radius (km) of a steady thin disk
    that radiates `luminosity` (erg/s) about a hole with no spin of
    Schwarzschild radius `rs` (km): T⁴ = 3L / (16π σ η r_s²) ·
    (1 − √(3 r_s / r)) · (r_s / r)³."""
    scale = (
        3
        * luminosity
        * WATTS_PER_ERG_S
        / (16 * math.pi * STEFAN_BOLTZMANN * EFFICIENCY * (rs * METRES_PER_KM) ** 2)
    )

    def kelvin(radius: np.ndarray) -> np.ndarray:
        x = radius / rs
        return (scale * (1 - np.sqrt(ISCO_RS / x)) / x**3) ** 0.25

    return kelvin


def _middle(binary: Mapping, name: str) -> float | None:
    """The value of a bounded column, else the middle of its range. None for
    a limit and with no value."""
    value, lower, upper = (binary[f"{name}{end}"] for end in ("", "_lower", "_upper"))
    if value is None and lower is not None and upper is not None:
        return (lower + upper) / 2
    return value


def hot_or_evolved(spectral_type: str | None) -> bool:
    """Whether a donor of `spectral_type` is hotter than a K star or off the
    main sequence: a class of HOT_CLASSES, or a luminosity class other than
    V. A range counts every class that it names ("KV-IV" is off)."""
    # With no type, or none that reads, the QUIESCENT_BAND guard alone holds.
    text = spectral_type or ""
    return bool(set(text) & HOT_CLASSES) or any(
        found != "V" for found in LUMINOSITY_CLASS.findall(text)
    )


def _seen_magnitude(
    binary: Mapping, state: str, distance: float | None
) -> tuple[float, bool] | None:
    """Rule 1 of `abs_mag`: the absolute magnitude of the binary's light in
    `state`, and whether it keeps its dust. None with no optical magnitude
    of the state, no distance, only a limit on E(B−V), or a donor that
    `hot_or_evolved`."""
    prefix = "outburst" if state == BRIGHT else QUIESCENT
    seen, band = binary[f"{prefix}_mag"], binary[f"{prefix}_band"]
    extinction = EXTINCTION.get((band or "").rstrip("'"))
    if (
        seen is None
        or extinction is None
        or not distance
        or hot_or_evolved(binary["donor_spectral_type"])
    ):
        return None
    reddening = _middle(binary, "reddening")
    limits = binary["reddening_lower"], binary["reddening_upper"]
    if reddening is None and limits != (None, None):
        return None
    dust = extinction * (reddening or 0.0)
    return seen - dust - 5 * math.log10(distance / 10), reddening is None


def disk(
    binary: Mapping,
    mass: float | None,
    distance: float | None,
    mass_assumed: bool = False,
) -> dict | NoDisk:
    """The DISK of the black hole of `binary`, an X-ray binary row with
    COLUMNS, by the rules of the module docstring, or why it has none.
    `mass` is the hole's, in M☉, `mass_assumed` when it is the middle of a
    range, and `distance` its System distance, in pc."""
    period, donor, kind = (binary[n] for n in ("orbital_period", "donor_mass", "kind"))
    if mass is None or mass <= 0:
        return NoDisk.MASS
    if period is None or period <= 0:
        return NoDisk.PERIOD
    axis, axis_kind = binary["disk_axis"], binary["disk_axis_kind"]
    assumed = set() if axis_kind == Kind.ORBIT else {"position_angle"}
    if mass_assumed:
        assumed |= {"inner_radius", "outer_radius"}
    if donor is None or donor <= 0:
        if kind != LOW_MASS:
            return NoDisk.DONOR
        donor = min(MAIN_SEQUENCE_DONOR * period * HOURS_PER_DAY, LOW_MASS_DONOR)
        assumed.add("outer_radius")
    elif kind == HIGH_MASS or binary["donor_mass_assumed"]:
        assumed.add("outer_radius")
    if binary["orbital_period_assumed"]:
        assumed.add("outer_radius")
    state = BRIGHT if binary["variability"] == PERSISTENT else QUIESCENT
    if binary["variability"] is None:
        assumed.add("state")
    separation = (
        GM_SUN * (mass + donor) * (period * SECONDS_PER_DAY / (2 * math.pi)) ** 2
    ) ** (1 / 3)
    rs = RS_KM * mass
    if state == BRIGHT:
        inner = ISCO_RS * rs
        outer = TIDAL_REACH * roche_lobe(mass / donor) * separation
    else:
        inner = TRUNCATION_RS * rs
        outer = QUIESCENT_REACH * l1_distance(mass, donor) * separation
        assumed.add("inner_radius")
    if outer <= inner:
        return NoDisk.WIDTH

    inclination = _middle(binary, "inclination")
    measured = inclination is not None
    if not measured:
        lower, upper = binary["inclination_lower"], binary["inclination_upper"]
        inclination = min(
            max(ISOTROPIC_MEDIAN, lower or 0.0), 90.0 if upper is None else upper
        )
        assumed.add("inclination")

    def flat(kelvin: float) -> float:
        return model_magnitude(
            inner, outer, lambda r: np.full(r.shape, kelvin), inclination
        )

    seen = _seen_magnitude(binary, state, distance)
    if seen is not None and state == QUIESCENT:
        seen = (seen[0] - 2.5 * math.log10(QUIESCENT_SHARE), seen[1])
        faintest, brightest = (flat(kelvin) for kelvin in QUIESCENT_BAND)
        if not brightest <= seen[0] <= faintest:
            seen = None
    luminosity = binary["mean_luminosity"]
    if seen is not None:
        abs_mag, dusty = seen
        source = BLACKCAT if state == BRIGHT else BLACKCAT_SYSTEM
        if dusty or state == QUIESCENT:
            assumed.add("abs_mag")
    elif state == QUIESCENT:
        abs_mag = flat(QUIESCENT_KELVIN)
        source = None
        assumed.add("abs_mag")
    elif luminosity:
        abs_mag = model_magnitude(inner, outer, thin_disk(luminosity, rs), inclination)
        source = WATCHDOG
        assumed.add("abs_mag")
    else:
        return NoDisk.LIGHT
    papers = [
        binary["inclination_reference"] if measured else None,
        *(binary["disk_axis_references"] or ()),
    ]
    return {
        "state": state,
        "inner_radius": inner,
        "outer_radius": outer,
        "inclination": inclination,
        "position_angle": None if axis is None else (axis - 90) % 360,
        "position_angle_error": binary["disk_axis_error"],
        "abs_mag": abs_mag,
        "inclination_source": binary["inclination_source"] if measured else None,
        "position_angle_source": axis_kind,
        "abs_mag_source": source,
        "assumed": [f.name for f in DISK if f.name in assumed],
        "references": [
            citations.cite({"source": LITERATURE, "reference": paper})
            for paper in dict.fromkeys(papers)
            if paper
        ],
    }
