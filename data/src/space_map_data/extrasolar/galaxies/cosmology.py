"""Distances and times of flat ΛCDM (`constants/galaxies/cosmology.py`).

Comoving distances are in Mpc and times in years. Each function reads one
table on a grid in ln(1 + z), so it takes millions of rows at once. Linear
interpolation on that grid is good to 1e-7.
"""

from functools import cache
from typing import NamedTuple

import numpy as np
from scipy.integrate import cumulative_simpson

from space_map_data.constants.galaxies.cosmology import (
    CMB_DIPOLE_B,
    CMB_DIPOLE_L,
    CMB_DIPOLE_SPEED,
    H0,
    KM_PER_MPC,
    OMEGA_LAMBDA,
    OMEGA_M,
    C,
)
from space_map_data.dust.nest import galactic_to_icrs

# The table reaches past the farthest quasar.
Z_MAX = 20.0
GRID = 8193
SECONDS_PER_YEAR = 365.25 * 86_400.0
# 1/H0 in years.
HUBBLE_TIME = KM_PER_MPC / H0 / SECONDS_PER_YEAR


def hubble(z: np.ndarray | float) -> np.ndarray:
    """H(z) in km/s/Mpc."""
    zp = 1.0 + np.asarray(z, float)
    return H0 * np.sqrt(OMEGA_M * zp**3 + OMEGA_LAMBDA)


class _Table(NamedTuple):
    """The grid in x = ln(1 + z), the comoving and luminosity distances on it,
    and the ratios that the functions read. Each ratio tends to a constant at
    z = 0, so linear interpolation keeps its relative precision there."""

    x: np.ndarray
    comoving: np.ndarray
    luminosity: np.ndarray
    comoving_per_z: np.ndarray
    time_per_z: np.ndarray
    z_per_comoving: np.ndarray
    z_per_luminosity: np.ndarray


@cache
def _table() -> _Table:
    x = np.linspace(0.0, np.log1p(Z_MAX), GRID)
    z = np.expm1(x)
    # dz = (1 + z) dx and dt = dz / ((1 + z) H).
    comoving = cumulative_simpson(C * (1.0 + z) / hubble(z), x=x, initial=0.0)
    time = cumulative_simpson(H0 / hubble(z), x=x, initial=0.0) * HUBBLE_TIME
    luminosity = (1.0 + z) * comoving
    with np.errstate(invalid="ignore", divide="ignore"):
        ratios = [comoving / z, time / z, z / comoving, z / luminosity]
    for ratio, limit in zip(ratios, (C / H0, HUBBLE_TIME, H0 / C, H0 / C)):
        ratio[0] = limit
    return _Table(x, comoving, luminosity, *ratios)


def comoving(z: np.ndarray | float) -> np.ndarray:
    """The comoving distance of a cosmological redshift."""
    t = _table()
    z = np.asarray(z, float)
    return z * np.interp(np.log1p(z), t.x, t.comoving_per_z)


def redshift_of_comoving(distance: np.ndarray | float) -> np.ndarray:
    """The cosmological redshift of a comoving distance."""
    t = _table()
    distance = np.asarray(distance, float)
    return distance * np.interp(distance, t.comoving, t.z_per_comoving)


def light_travel_time(z: np.ndarray | float) -> np.ndarray:
    """The time the light took to reach us from a cosmological redshift."""
    t = _table()
    z = np.asarray(z, float)
    return z * np.interp(np.log1p(z), t.x, t.time_per_z)


def luminosity_to_comoving(distance: np.ndarray | float) -> np.ndarray:
    """The comoving distance of a luminosity distance: d_L / (1 + z) at the z
    where they agree."""
    t = _table()
    distance = np.asarray(distance, float)
    return distance / (
        1.0 + distance * np.interp(distance, t.luminosity, t.z_per_luminosity)
    )


def unit_vectors(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    """ICRS unit vectors, shape (n, 3), from ra and dec in deg."""
    ra, dec = np.radians(ra), np.radians(dec)
    return np.stack(
        (np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)), axis=-1
    )


@cache
def _apex() -> np.ndarray:
    """The ICRS unit vector of the CMB dipole."""
    lon, lat = np.radians(CMB_DIPOLE_L), np.radians(CMB_DIPOLE_B)
    galactic = np.array(
        [np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)]
    )
    return galactic_to_icrs() @ galactic


def cmb_redshift(z: np.ndarray, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    """The CMB-frame redshift of a heliocentric one. The Sun moves toward the
    apex, which blueshifts that side of the sky."""
    toward = unit_vectors(ra, dec) @ _apex() * CMB_DIPOLE_SPEED / C
    return (1.0 + np.asarray(z, float)) / (1.0 - toward) - 1.0
