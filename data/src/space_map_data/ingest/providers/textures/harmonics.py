"""Draws the magnetic field or the gravity of a planet from a spherical harmonic
model."""

import gzip
from pathlib import Path

import numpy as np
from scipy.special import assoc_legendre_p_all

# From km/s² to Gal.
_GAL = 1e5

# Rows drawn at a time. The Legendre functions of a model of degree 449 take
# 6 MB a row.
_BAND_ROWS = 32


def _by_degree(rows: list[tuple[int, int, complex]], name: str) -> np.ndarray:
    """The terms (degree, order, value) of a model as a square of degree by
    order, without the one of degree 0."""
    size = max(degree for degree, _, _ in rows) + 1
    if len(rows) != size * (size + 1) // 2 - 1:
        raise ValueError(f"{name}: {len(rows)} terms do not fill {size - 1}")
    coefficients = np.zeros((size, size), complex)
    for degree, order, value in rows:
        coefficients[degree, order] = value
    return coefficients


def _read_magnetic_model(path: Path) -> np.ndarray:
    """The Gauss coefficients of a gzipped text with a line `n m g h` for each,
    as g - ih by degree and order. The lines of order 0 can have no h, and the
    header lines do not start with a degree and an order. A line of degree 0 is
    a filler: no magnet has one pole."""
    rows = []
    with gzip.open(path, "rt") as lines:
        for line in lines:
            degree, order, *values = line.split() or ["", ""]
            if degree.isdigit() and order.isdigit() and int(degree) and values:
                g, h = (*map(float, values), 0.0)[:2]
                rows.append((int(degree), int(order), complex(g, -h)))
    return _by_degree(rows, path.name)


def _read_gravity_model(path: Path) -> tuple[float, float, np.ndarray]:
    """The radius in km, the GM in km³/s² and the coefficients C - iS of a PDS
    SHADR text: a label, a line of 8 numbers, and a line `n, m, C, S` with two
    uncertainties for each term."""
    header, rows = None, []
    with path.open(encoding="latin-1") as lines:
        for line in lines:
            try:
                # A marker with no line of its own stands before the first number.
                numbers = [float(field.split()[-1]) for field in line.split(",")]
            except ValueError, IndexError:
                continue
            if len(numbers) == 8:
                header = numbers
            elif len(numbers) == 6:
                degree, order, c, s = numbers[:4]
                rows.append((int(degree), int(order), complex(c, -s)))
    if header is None or header[5] != 1:
        raise ValueError(f"{path.name}: not a model with normalised coefficients")
    return header[0], header[1], _by_degree(rows, path.name)


def _latitudes(rows: int) -> np.ndarray:
    """The latitude of each row of a grid of the whole globe, in radians."""
    return np.radians(90 - (np.arange(rows) + 0.5) * 180 / rows)


def _synthesise(
    weights: np.ndarray, shape: tuple[int, int], northward: bool = False
) -> np.ndarray:
    """The sum of the terms of ``weights``, by degree and order in SciPy's
    normalisation without its (-1)^m, on a grid of the whole globe from the
    north pole and 180° W. With ``northward``, its derivative by latitude."""
    size = len(weights)
    rows, columns = shape
    order = np.arange(size)
    lats = _latitudes(rows)
    lons = np.radians((np.arange(columns) + 0.5) * 360 / columns - 180)
    waves = np.exp(1j * order[:, None] * lons)
    signed = weights * (-1.0) ** order
    out = np.empty(shape, np.float32)
    for top in range(0, rows, _BAND_ROWS):
        band = lats[top : top + _BAND_ROWS]
        legendre = assoc_legendre_p_all(
            size - 1, size - 1, np.sin(band), norm=True, diff_n=int(northward)
        )[-1, :, :size]
        if northward:
            legendre = legendre * np.cos(band)
        by_order = np.einsum("nm,nmy->ym", signed, legendre)
        out[top : top + _BAND_ROWS] = (by_order @ waves).real
    return out


def magnetic_field(
    path: Path,
    shape: tuple[int, int],
    radius_km: float,
    altitude_km: float,
    strength: bool = False,
) -> np.ndarray:
    """The radial field, positive outwards, or the ``strength`` of the whole
    field, in the unit of the coefficients, at an altitude over the model's
    reference sphere of ``radius_km``."""
    coefficients = _read_magnetic_model(path)
    size = len(coefficients)
    degree, order = np.arange(size)[:, None], np.arange(size)
    schmidt = np.sqrt(np.where(order, 4, 2) / (2 * degree + 1))
    weights = coefficients * schmidt * (1 + altitude_km / radius_km) ** -(degree + 2.0)
    up = _synthesise(weights * (degree + 1), shape)
    if not strength:
        return up
    north = _synthesise(weights, shape, northward=True)
    east = _synthesise(1j * order * weights, shape)
    east /= np.cos(_latitudes(shape[0]))[:, None]
    return np.sqrt(up**2 + north**2 + east**2)


def gravity_anomaly(path: Path, shape: tuple[int, int], max_degree: int) -> np.ndarray:
    """The free-air gravity anomaly in Gal, on the reference sphere of the model
    and against the pull of that sphere: J2 stays in. The terms above
    ``max_degree`` are left out."""
    radius_km, gm, coefficients = _read_gravity_model(path)
    if not 2 <= max_degree < len(coefficients):
        raise ValueError(f"{path.name}: the model has no degree {max_degree}")
    size = max_degree + 1
    degree, order = np.arange(size)[:, None], np.arange(size)
    # The weight of degree 1 is 0. Degree 0 is the pull of the sphere.
    full = np.sqrt(np.where(order, 4, 2)) * np.maximum(degree - 1, 0)
    pull = gm / radius_km**2 * _GAL
    return _synthesise(coefficients[:size, :size] * full * pull, shape)
