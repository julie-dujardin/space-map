"""Whether a planet is tidally locked to its star.

The despinning time of Gladman et al. 1996 (Icarus 122, 166, eq. 9, after
Peale 1977), with the planet's moment of inertia I:

    t_lock = ω a⁶ I Q / (3 G M*² k₂ R⁵)

A rocky planet takes the initial spin, Q and I of the terrestrial planets of
Heller et al. 2011 (A&A 528, A27) and the k₂ fit of Tobie et al. 2019 (A&A
630, A70). Gladman et al. treat satellites and the other two papers planets
of 0.1 to 10 Earth masses; their use for every exoplanet is our
extrapolation. A despun planet on an eccentric orbit spins
pseudo-synchronously (Hut 1981, A&A 99, 126, eq. 42). It is locked when t_lock
is shorter than the age of its star and its spin is near its mean motion. The
catalogue values go in as they are, estimates too, and an assumed eccentricity
is 0.
"""

import math

from space_map_data.constants.physics import G
from space_map_data.constants.planets.families import (
    EARTH_MASSES_PER_JUPITER,
    EARTH_RADII_PER_JUPITER,
    JUPITER_MASS_G,
    JUPITER_RADIUS_CM,
)

AU_M = 1.495_978_707e11
SUN_KG = 1.988_47e30
JUPITER_KG = JUPITER_MASS_G / 1000
JUPITER_M = JUPITER_RADIUS_CM / 100
YEAR_S = 365.25 * 86_400

# Earth radii. Most planets above it hold an envelope of gas (Rogers 2015,
# ApJ 801, 41).
ROCKY_RADIUS = 1.6
# Heller et al.'s spin at formation, 1 d (Sect. 3.1), and Q and radius of
# gyration 0.5 (Sect. 2.1.2) of a terrestrial planet.
ROCKY_SPIN = 2 * math.pi / 86_400
ROCKY_Q = 100
ROCKY_INERTIA = 0.25
# Tobie et al.'s k₂ at the Earth's mass and its change with gravity, for the
# Earth's iron content (Table 4, δFe = 0).
ROCKY_K2_EARTH = 0.2997
ROCKY_K2_SPREAD = 0.1688
# Q and k₂ of a planet with an envelope: Jupiter's Q is 10⁵ to 10⁶
# (Goldreich & Soter 1966), and its k₂ is near 0.5.
GAS_Q = 1e5
GAS_K2 = 0.5
# A spin at formation of 12 h and I / (m R²) of a uniform sphere: our
# assumptions, as Heller et al. cover only terrestrial planets.
GAS_SPIN = 2 * math.pi / (12 * 3600)
GAS_INERTIA = 0.4
# Years. The age of a star that the catalogue gives no age for: a young field
# star, so only a fast lock counts.
DEFAULT_AGE = 1e9
# The largest |Ω_ps / n - 1| of a locked planet (about e < 0.09). Above it the
# star drifts across the sky of the planet.
SYNCHRONOUS_TOLERANCE = 0.05


def rocky_k2(mass: float, radius: float) -> float:
    """k₂ of a rocky planet of this many Earth masses and radii: Tobie et
    al.'s eq. 2, fitted over 0.1–10 M⊕ for an Earth-like planet with a liquid
    core. It runs from 0.13 at no gravity to 0.47 at infinite gravity."""
    g2 = (mass / radius**2) ** 2
    return ROCKY_K2_EARTH - (1 - g2) / (1 + g2) * ROCKY_K2_SPREAD


def lock_time(
    semi_major_axis: float, mass: float, radius: float, star_mass: float
) -> float:
    """The despinning time in years. Units of the planets table: AU, Jupiter
    masses and radii, solar masses."""
    earth_radii = radius * EARTH_RADII_PER_JUPITER
    if earth_radii < ROCKY_RADIUS:
        k2 = rocky_k2(mass * EARTH_MASSES_PER_JUPITER, earth_radii)
        spin, q, inertia_factor = ROCKY_SPIN, ROCKY_Q, ROCKY_INERTIA
    else:
        spin, q, k2, inertia_factor = GAS_SPIN, GAS_Q, GAS_K2, GAS_INERTIA
    m, r = mass * JUPITER_KG, radius * JUPITER_M
    a, star = semi_major_axis * AU_M, star_mass * SUN_KG
    inertia = inertia_factor * m * r**2
    seconds = spin * a**6 * inertia * q / (3 * G * star**2 * k2 * r**5)
    return seconds / YEAR_S


def pseudo_synchronous_ratio(eccentricity: float) -> float:
    """Ω_ps / n, the spin of a despun planet over its mean motion (Hut 1981,
    eq. 42)."""
    e2 = eccentricity**2
    spin = 1 + 15 / 2 * e2 + 45 / 8 * e2**2 + 5 / 16 * e2**3
    return spin / ((1 + 3 * e2 + 3 / 8 * e2**2) * (1 - e2) ** 1.5)


def tidally_locked(values: dict, host: dict) -> bool | None:
    """Whether the planet of a system file record is locked: `values` are the
    planet's, `host` is its host record. The star's mass is that of the
    planet's fit, else of the host. None when a value is missing or the
    eccentricity is outside [0, 1)."""
    star_mass = values.get("star_mass") or host["mass"]
    a, mass, radius = (values.get(n) for n in ("semi_major_axis", "mass", "radius"))
    eccentricity = values.get("eccentricity") or 0.0
    if not (a and mass and radius and star_mass) or not 0 <= eccentricity < 1:
        return None
    age = host["age"] * 1e9 if host["age"] else DEFAULT_AGE
    if lock_time(a, mass, radius, star_mass) >= age:
        return False
    return abs(pseudo_synchronous_ratio(eccentricity) - 1) <= SYNCHRONOUS_TOLERANCE
