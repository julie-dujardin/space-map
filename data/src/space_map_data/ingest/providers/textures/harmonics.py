"""Draws the magnetic field or the gravity of a planet from a spherical harmonic
model."""

import gzip
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike

# From km/s² to Gal.
_GAL = 1e5

# Rows drawn at a time: their numbers fit in the cache of a processor.
_BAND_ROWS = 64

# The Legendre functions are computed without their cos(lat)^order, which is
# below the smallest double at a high order, and times this against the overflow
# that this brings near the poles. Good to degree 2700 (Holmes and Featherstone
# 2002, doi:10.1007/s00190-002-0216-2).
_TINY = 1e-280


@dataclass(frozen=True)
class _Ellipsoid:
    """The reference ellipsoid of a planet: its equator, its flattening and its
    J2."""

    radius_km: float
    flattening: float
    j2: float

    def rows(self, count: int) -> tuple[np.ndarray, np.ndarray]:
        """The latitude from the centre, in radians, and the distance to it, in
        km, of each row of a grid by geodetic latitude."""
        lats = _latitudes(count)
        polar = self.radius_km * (1 - self.flattening)
        parametric = np.arctan((1 - self.flattening) * np.tan(lats))
        x, z = self.radius_km * np.cos(parametric), polar * np.sin(parametric)
        return np.arctan2(z, x), np.hypot(x, z)

    def zonals(self) -> dict[int, float]:
        """The normalised C of degree 2 to 10 of its own gravity (Heiskanen and
        Moritz 1967, 2-92)."""
        e2 = self.flattening * (2 - self.flattening)
        return {
            2 * n: (-1) ** n
            * 3
            * e2**n
            / ((2 * n + 1) * (2 * n + 3))
            * (1 - n + 5 * n * self.j2 / e2)
            / np.sqrt(4 * n + 1)
            for n in range(1, 6)
        }


_ELLIPSOIDS = {"GRS80": _Ellipsoid(6378.137, 1 / 298.257222101, 1.08263e-3)}


def _by_degree(
    degree: ArrayLike, order: ArrayLike, values: np.ndarray, name: str
) -> np.ndarray:
    """The terms of a model as a square of degree by order, without the one of
    degree 0."""
    degree, order = np.asarray(degree, int), np.asarray(order, int)
    size = int(degree.max()) + 1
    if len(degree) != size * (size + 1) // 2 - 1:
        raise ValueError(f"{name}: {len(degree)} terms do not fill {size - 1}")
    coefficients = np.zeros((size, size), complex)
    coefficients[degree, order] = values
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
    degrees, orders, terms = zip(*rows, strict=True)
    return _by_degree(degrees, orders, np.array(terms), path.name)


def _read_igrf(path: Path, epoch: float) -> np.ndarray:
    """The Gauss coefficients of the text of the International Geomagnetic
    Reference Field at one of its epochs, as g - ih by degree and order. Each
    line is `g n m` or `h n m` and a value for each epoch of the header."""
    column, terms = None, {}
    for line in path.read_text().splitlines():
        kind, *fields = line.split() or [""]
        if kind == "g/h":
            if f"{epoch:.1f}" not in fields:
                raise ValueError(f"{path.name}: the model has no epoch {epoch}")
            column = fields.index(f"{epoch:.1f}")
        elif kind in ("g", "h") and column is not None:
            term = int(fields[0]), int(fields[1])
            part = float(fields[column]) * (1 if kind == "g" else -1j)
            terms[term] = terms.get(term, 0) + part
    degrees, orders = zip(*terms, strict=True)
    return _by_degree(degrees, orders, np.array(list(terms.values())), path.name)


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
    degrees, orders, terms = zip(*rows, strict=True)
    return header[0], header[1], _by_degree(degrees, orders, np.array(terms), path.name)


def _read_icgem_model(path: Path) -> tuple[float, float, np.ndarray]:
    """The same of a `.gfc` text of the ICGEM: a header in metres, and a line
    `gfc n m C S` with two uncertainties for each term. Its coefficients are
    fully normalised unless a `norm` says otherwise."""
    header: dict[str, str] = {}
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            key, *fields = line.split() or [""]
            if key == "end_of_head":
                break
            if fields:
                header[key] = fields[0]
        if header.get("norm", "fully_normalized") != "fully_normalized":
            raise ValueError(f"{path.name}: not a model with normalised coefficients")
        table = np.loadtxt(lines, usecols=(1, 2, 3, 4))
    degree, order, c, s = table[table[:, 0] > 0].T
    return (
        float(header["radius"]) / 1e3,
        float(header["earth_gravity_constant"]) / 1e9,
        _by_degree(degree, order, c - 1j * s, path.name),
    )


def _latitudes(rows: int) -> np.ndarray:
    """The latitude of each row of a grid of the whole globe, in radians."""
    return np.radians(90 - (np.arange(rows) + 0.5) * 180 / rows)


def _synthesise(
    weights: np.ndarray,
    columns: int,
    lats: np.ndarray,
    nearness: np.ndarray | None = None,
    northward: bool = False,
) -> np.ndarray:
    """The sum of the terms of ``weights``, by degree and order for Legendre
    functions with a mean square of 1/2, on rows at ``lats`` in radians and
    columns of the whole turn from 180° W. ``nearness`` has a factor for each
    row, that a term takes to the power of its degree. With ``northward``, the
    derivative by latitude."""
    size = len(weights)
    order = np.arange(size)
    lons = np.radians((np.arange(columns) + 0.5) * 360 / columns - 180)
    waves = np.exp(1j * order[:, None] * lons)
    # The functions of degree = order, without their cos(lat)^order.
    steps = np.sqrt((2 * order[1:] + 1) / (2 * order[1:]))
    first = _TINY * np.sqrt(0.5) * np.cumprod(np.r_[1, steps])
    out = np.empty((len(lats), columns), np.float32)
    for top in range(0, len(lats), _BAND_ROWS):
        band = lats[top : top + _BAND_ROWS]
        sine, cosine = np.sin(band), np.cos(band)
        near = 1.0 if nearness is None else nearness[top : top + _BAND_ROWS]
        power = np.ones(len(band))
        real, imaginary, older, old = np.zeros((4, size, len(band)))
        for n in range(size):
            m = order[:n, None]
            root = np.sqrt((4 * n**2 - 1) / (n**2 - m**2))
            back = np.sqrt(((n - 1) ** 2 - m**2) / (4 * (n - 1) ** 2 - 1))
            new = np.zeros_like(old)
            new[:n] = root * (sine * old[:n] - back * older[:n])
            new[n] = first[n]
            terms = new[: n + 1] * power
            if northward:
                terms *= -n * sine
                fall = np.sqrt((n**2 - m**2) * (2 * n + 1) / (2 * n - 1))
                terms[:n] += fall * old[:n] * power
                terms /= cosine
            real[: n + 1] += weights[n, : n + 1, None].real * terms
            imaginary[: n + 1] += weights[n, : n + 1, None].imag * terms
            older, old = old, new
            power = power * near
        shrink = np.exp(order[:, None] * np.log(cosine) - np.log(_TINY))
        by_order = (real + 1j * imaginary) * shrink
        out[top : top + _BAND_ROWS] = (by_order.T @ waves).real
    return out


def magnetic_field(
    path: Path,
    shape: tuple[int, int],
    radius_km: float,
    altitude_km: float,
    strength: bool = False,
    epoch: float | None = None,
) -> np.ndarray:
    """The radial field, positive outwards, or the ``strength`` of the whole
    field, in the unit of the coefficients, at an altitude over the model's
    reference sphere of ``radius_km``. ``epoch`` is the year to draw of the
    International Geomagnetic Reference Field."""
    coefficients = (
        _read_magnetic_model(path) if epoch is None else _read_igrf(path, epoch)
    )
    size = len(coefficients)
    degree, order = np.arange(size)[:, None], np.arange(size)
    schmidt = np.sqrt(np.where(order, 4, 2) / (2 * degree + 1))
    weights = coefficients * schmidt * (1 + altitude_km / radius_km) ** -(degree + 2.0)
    rows, columns = shape
    lats = _latitudes(rows)
    up = _synthesise(weights * (degree + 1), columns, lats)
    if not strength:
        return up
    north = _synthesise(weights, columns, lats, northward=True)
    east = _synthesise(1j * order * weights, columns, lats)
    east /= np.cos(lats)[:, None]
    return np.sqrt(up**2 + north**2 + east**2)


def gravity_anomaly(
    path: Path, shape: tuple[int, int], max_degree: int, ellipsoid: str | None = None
) -> np.ndarray:
    """The free-air gravity anomaly in Gal, on the reference sphere of the model
    and against the pull of that sphere: J2 stays in. With ``ellipsoid``, on that
    one and against its pull. The terms above ``max_degree`` are left out."""
    read = _read_icgem_model if path.suffix == ".gfc" else _read_gravity_model
    radius_km, gm, coefficients = read(path)
    if not 2 <= max_degree < len(coefficients):
        raise ValueError(f"{path.name}: the model has no degree {max_degree}")
    rows, columns = shape
    lats, nearness = _latitudes(rows), None
    pull = np.full(rows, gm / radius_km**2 * _GAL)
    if ellipsoid is not None:
        figure = _ELLIPSOIDS[ellipsoid]
        lats, distance = figure.rows(rows)
        nearness = radius_km / distance
        pull *= nearness**2
        for degree, zonal in figure.zonals().items():
            if degree <= max_degree:
                coefficients[degree, 0] -= zonal
    size = max_degree + 1
    degree, order = np.arange(size)[:, None], np.arange(size)
    # The weight of degree 1 is 0. Degree 0 is the pull of the sphere.
    full = np.sqrt(np.where(order, 4, 2)) * np.maximum(degree - 1, 0)
    anomaly = _synthesise(coefficients[:size, :size] * full, columns, lats, nearness)
    return anomaly * pull[:, None].astype(np.float32)
