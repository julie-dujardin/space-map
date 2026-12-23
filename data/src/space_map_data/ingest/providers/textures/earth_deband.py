"""Even out the seams of Sentinel-2's quarterly mosaics.

A mosaic pixel is the quarter's first quartile over the clear looks of every
L2A granule and pass that saw it. Where a granule (a 109.8 km square of the
MGRS grid) or a pass's swath ends, that set changes, and so does the colour:
by a few thousandths of reflectance, enough to draw straight lines and boxes
over water and smooth land, in the same places every quarter.

``measure`` cuts a mosaic tile into pieces along those places: the granule
edges of the grid, and the swath edges where the ``observations`` count steps
along a straight line near the orbit's track. It measures the colour step
across each, in 3 km bins, apart over land and water, and how far each can be
trusted. ``solve`` gives every piece of a quarter an offset and a slope per
band and surface, by least squares over all the steps together: one wrong
step is outvoted by the piece's other edges, and edges without a trusted step
hold their pieces together. What the pieces leave of a step, smoothed along
its line, fades out over a few kilometres on the line's inner side. Over
water, the swath edges' staircase of a kilometre or two, where neither pass
is whole, is flattened to the ramp between its sides. ``Deband`` adds the
result to the reflectance the build reads.

A step is not trusted where the ground itself changes at the line: relief or
a seafloor drop-off along it (ETOPO steps there), a different share of snow,
ice or other bright ground, or a different texture (the passes either side
can be weeks apart), or a step too large to be a seam.
"""

import hashlib
import json
import logging
import multiprocessing
import os
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, fields
from functools import lru_cache
from math import floor
from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.linalg import lsqr

from .earth_ocean import Bathymetry, LandMask
from .earth_rasters import Raster, SentinelIndex, projection, raster_pixels

log = logging.getLogger(__name__)

# Bump with any change that alters a quarter's corrections.
RECIPE = 3
_NODATA = -32768
# L2A granules are 109.8 km squares on the 100 km MGRS grid.
_GRANULE_M = 109800.0
_GRID_M = 100000.0
# Steps are measured on every _COARSE-th pixel of a tile's 40 m grid, with
# the neighbours' pixels past its west and north edges, whose seams it owns.
_COARSE = 4
_MARGIN_M = 4000.0
_BIN_M = 3000.0
# Granule seams are sharp but sit up to 150 m off the grid: an inner one moves
# to its steepest step within _SNAP_M. The correction ramps over
# _GRANULE_SOFT_M either side.
_SNAP_M = 400.0
_GRANULE_SOFT_M = 60.0
# The strips either side that a step is measured from start this far out.
_GRANULE_NEAR_M = 200.0
_STRIP_M = 2400.0
# A swath edge spreads over a kilometre or so, as the passes' edges vary from
# date to date. Its profile across, from the observation count, spans
# +-_PROFILE_M.
_PROFILE_M = 2000.0
_PROFILE_T = np.arange(-_PROFILE_M, _PROFILE_M + 1, 80.0)
# Sentinel-2's orbit, for the angle of its descending tracks.
_INCLINATION = np.radians(98.62)
_EARTH_RATE = 7.2921e-5
_MEAN_MOTION = 2 * np.pi / (100.6 * 60)
# Swath edges are found on a grid of _SWATH_COARSE pixels: the log
# observation count steps by _SWATH_JUMP along _SWATH_LENGTH_M at least,
# within _SWATH_TURN of the track.
_SWATH_COARSE = 8
_SWATH_JUMP = 0.25
_SWATH_LENGTH_M = 25000.0
_SWATH_TURN = np.radians(np.arange(-3.0, 3.01, 0.1))
_SWATH_PIECE_M = 15000.0
# Parallel lines past the strips, where no seam is, give each bin's noise.
_CONTROLS_M = (500.0, 2000.0, 3500.0)
# A bin's uncertainty: the controls' spread (their median absolute step is
# 0.67 sigma), the ground's gradient across the strips (_DRIFT of it) and a
# floor. Its weight is (_SIGMA_REF / sigma)^2, at most 1.
_MAD_SIGMA = 1.48
_DRIFT = 0.5
_SIGMA_FLOOR = 1e-3
_SIGMA_REF = 2e-3
# Guards. A step this large is the ground, not a seam.
_STEP_CAP = (0.025, 0.04)
# The share of bright ground (snow, ice: darkest band above _BRIGHT) differs.
_BRIGHT = 0.25
_BRIGHT_CHANGE = (0.08, 0.2)
# The texture differs: log of the ratio of interquartile ranges.
_TEXTURE_CHANGE = (np.log(1.5), np.log(2.5))
# ETOPO steps across the line, in metres: an escarpment or drop-off.
_RELIEF_M = (20.0, 60.0)
# Least squares, in reflectance x 10 000: a bin's pull toward no step,
# overlapping tiles' agreement, and the pull of offsets and slopes toward
# none, about one trusted bin's: seams fix only differences, so without it
# whole tiles drift along chains of them. Residuals past _OUTLIER sigmas
# lose weight, so a step the network disagrees with is outvoted.
_HOLD_WEIGHT = 0.02
_OVERLAP_WEIGHT = 0.5
_OFFSET_PRIOR = 1.0
_SLOPE_PRIOR = 1.0
_OUTLIER = 2.5
_ROUNDS = 4
# Shares of a piece below this are left out of the equations.
_SPARSE = 1e-3
# What the pieces leave of the steps: smoothed along each line over
# _ALONG_M (land, water; land's own texture leaves its bins noisier), kept
# as far as it stands out of its standard error by _SIGNIFICANT (a trust of
# 1 is a sigma of _SIGMA_REF), and faded out over _FADE_M into the tile.
_ALONG_M = (9000.0, 4500.0)
_SIGNIFICANT = (1.0, 3.0)
_FADE_M = 8000.0
# A swath edge's staircase over water: its profile across, per segment of
# _BAND_SEGMENT_M along the line, from bins of _PROFILE_T with at least
# _BAND_POINTS points, less the ramp between the sides' medians over
# _BAND_SIDE_M past the transition. Capped at _BAND_CAP.
_BAND_SEGMENT_M = 12000.0
_BAND_POINTS = 20
_BAND_SIDE_M = 600.0
_BAND_CAP = 0.02
# Pieces of fewer coarse points get no unknowns: their pixels take the
# pieces nearest in bits.
_MIN_PIECE = 16
_EPS = 1e-4
# Deband works out lines' weights only in squares of _BLOCK pixels that come
# within reach of them; _ROUNDING_M covers the rounding of that test.
_BLOCK = 16
_ROUNDING_M = 1.0
_NONE = np.empty(0, dtype=np.intp)
_SURFACES = ("land", "water")
_SCALARS = {
    "name": str,
    "epsg": int,
    "west": float,
    "north": float,
    "dx": float,
    "dy": float,
    "width": int,
    "height": int,
}


def _smoothstep(value, bounds: tuple[float, float]) -> np.ndarray:
    low, high = bounds
    t = np.clip((np.asarray(value, dtype=np.float64) - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


@dataclass
class Geometry:
    """A mosaic tile's frame, seam lines and pieces.

    Line ``i`` lies at ``normal[i] . (x, y) = offset[i] + bend[i](s)``, ``s``
    the position along it in 100 km, with a weight across it from 0 to 1: a
    ramp for granule edges, the observation count's profile (``profile[i]``
    over _PROFILE_T) for swath edges. A bit is a product of up to four such
    weights (``bit_lines``, ``bit_signs`` choosing the side): inside a
    granule, or past a swath edge. A piece is a combination of bits."""

    name: str
    epsg: int
    west: float
    north: float
    dx: float
    dy: float
    width: int
    height: int
    normal: np.ndarray
    offset: np.ndarray
    bend: np.ndarray
    swath: np.ndarray
    profile: np.ndarray
    bit_lines: np.ndarray
    bit_signs: np.ndarray
    pieces: np.ndarray

    @property
    def centre(self) -> tuple[float, float]:
        return (
            self.west + self.width * self.dx / 2,
            self.north - self.height * self.dy / 2,
        )

    def contains(self, x, y, inset: float = 0.0) -> np.ndarray:
        return (
            (x >= self.west + inset)
            & (x < self.west + self.width * self.dx - inset)
            & (y <= self.north - inset)
            & (y > self.north - self.height * self.dy + inset)
        )

    def frame(
        self, rows: np.ndarray, cols: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        return self.west + (cols + 0.5) * self.dx, self.north - (rows + 0.5) * self.dy

    def across(
        self, line: int, x: np.ndarray, y: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Signed distance from line ``line``, and position along it from
        the tile's centre, metres."""
        nx, ny = self.normal[line]
        cx, cy = self.centre
        s = -ny * (x - cx) + nx * (y - cy)
        t = nx * x + ny * y - self.offset[line]
        # A straight line's polyval is +0, which leaves t as it is.
        if self.bend[line].any():
            t -= np.polyval(self.bend[line], s / 1e5)
        return t, s

    def on(self, line: int, s: float) -> np.ndarray:
        """The point of line ``line`` at ``s`` along it."""
        n = self.normal[line]
        along = np.array([-n[1], n[0]])
        base = self.offset[line] + np.polyval(self.bend[line], s / 1e5)
        return base * n + (s + along @ np.array(self.centre)) * along

    def side(self, line: int, t: np.ndarray) -> np.ndarray:
        if self.swath[line]:
            return np.interp(t, _PROFILE_T, self.profile[line])
        return _smoothstep(t, (-_GRANULE_SOFT_M, _GRANULE_SOFT_M))

    def weights(self, x: np.ndarray, y: np.ndarray) -> dict[int, np.ndarray]:
        """Each bit line's ``side`` at each point."""
        return {
            int(line): self.side(int(line), self.across(int(line), x, y)[0])
            for line in np.unique(self.bit_lines[self.bit_lines >= 0])
        }

    def bits(self, weights: dict[int, np.ndarray], n: int) -> np.ndarray:
        """The bits of ``n`` points from their ``weights``."""
        out = np.ones((n, len(self.bit_lines)))
        # Line order fixes the products' rounding.
        for line in sorted(weights):
            weight = weights[line]
            for bit, slot in zip(*np.nonzero(self.bit_lines == line)):
                out[:, bit] *= weight if self.bit_signs[bit, slot] > 0 else 1 - weight
        return out

    def terms(
        self,
        x: np.ndarray,
        y: np.ndarray,
        at: tuple[np.ndarray, np.ndarray] | None = None,
    ) -> np.ndarray:
        """Each point's factors of the unknowns, (points, pieces, 3): its share
        in each piece (summing to 1), times 1 and the slopes' distances east
        and north from the centre (in 100 km) of ``at`` (the point itself by
        default)."""
        x, y = np.ravel(x), np.ravel(y)
        share = self.shares(self.weights(x, y), x.size)
        ax, ay = (x, y) if at is None else (np.ravel(at[0]), np.ravel(at[1]))
        cx, cy = self.centre
        factors = np.stack((np.ones(ax.size), (ax - cx) / 1e5, (ay - cy) / 1e5), -1)
        return share[:, :, None] * factors[:, None, :]

    def shares(self, weights: dict[int, np.ndarray], n: int) -> np.ndarray:
        """The share of ``n`` points in each piece, (points, pieces), summing
        to 1, from their ``weights``."""
        if not len(self.bit_lines):
            return np.ones((n, 1))
        bits = np.ascontiguousarray(self.bits(weights, n).clip(_EPS, 1 - _EPS).T)
        sides = (1 - bits, bits)
        share = np.empty((len(self.pieces), n))

        # A piece's share multiplies its sides of the bits in bit order;
        # pieces that start alike share those products. No recursive closure:
        # it is a reference cycle that keeps these arrays until the cyclic
        # collector runs, gigabytes across a block's calls.
        stack = [(np.ones(n), np.arange(len(self.pieces)), 0)]
        while stack:
            product, pieces, b = stack.pop()
            if b == len(bits):
                share[pieces] = product
                continue
            for on in (False, True):
                part = pieces[self.pieces[pieces, b] == on]
                if part.size:
                    stack.append((product * sides[on][b], part, b + 1))
        share = np.ascontiguousarray(share.T)
        return share / share.sum(axis=1, keepdims=True)


def _geometry(get: Callable[[str], np.ndarray]) -> Geometry:
    """A Geometry from its saved fields."""
    values: dict[str, Any] = {
        f.name: _SCALARS[f.name](get(f.name)) if f.name in _SCALARS else get(f.name)
        for f in fields(Geometry)
    }
    return Geometry(**values)


@dataclass
class Seams:
    """A tile's geometry and measured seams. Equation ``i`` asks the
    correction, from ``minus[i]`` to ``plus[i]`` and evaluated at
    ``point[i]``, to change by ``-step[i]``, give or take ``sigma[i]``, with
    a weight from 0 to 1 of ``trust[i]``, per surface (land, water), across
    the geometry's line ``line[i]``. ``plus`` lies in the tile; ``minus``
    outside it takes another tile's pieces. Other tiles also cover the points
    ``overlap``, where both corrections should agree. ``band[j]`` is the
    staircase over water across swath line ``band_line[j]`` at ``band_s[j]``
    along it, over _PROFILE_T, x 10 000."""

    geometry: Geometry
    point: np.ndarray
    plus: np.ndarray
    minus: np.ndarray
    step: np.ndarray
    trust: np.ndarray
    sigma: np.ndarray
    overlap: np.ndarray
    line: np.ndarray
    band_line: np.ndarray
    band_s: np.ndarray
    band: np.ndarray

    def save(self, path: Path) -> None:
        arrays = {
            f"g_{f.name}": getattr(self.geometry, f.name) for f in fields(Geometry)
        }
        for f in fields(self):
            if f.name != "geometry":
                arrays[f.name] = getattr(self, f.name)
        partial = path.with_name(f".{path.stem}.{os.getpid()}.npz")
        np.savez_compressed(partial, **arrays)
        partial.replace(path)

    @classmethod
    def load(cls, path: Path) -> Seams:
        with np.load(path, allow_pickle=False) as data:
            geometry = _geometry(lambda name: data[f"g_{name}"])
            return cls(
                geometry,
                *(data[f.name] for f in fields(cls) if f.name != "geometry"),
            )


def _line(normal, point) -> tuple[np.ndarray, float]:
    n = np.asarray(normal, dtype=np.float64)
    n = n / np.hypot(*n)
    return n, float(n @ np.asarray(point, dtype=np.float64))


def _granule_lines(
    raster: Raster, others: Iterable[Raster]
) -> tuple[list[tuple[np.ndarray, float]], list[tuple[tuple[int, int], ...]]]:
    """Lines and granule bits of a tile: its own edges (west, north: its
    granule starts there), the edges of the granules west, north and
    north-west of its own that reach into it, and the edges of the granules
    of other UTM zones' tiles over it. Line 0 and 1 have the tile on their
    positive side."""
    west, north = raster.west, raster.north
    reach = _GRANULE_M - _GRID_M
    lines = [
        _line((1, 0), (west, north)),
        _line((0, -1), (west, north)),
        _line((1, 0), (west + reach, north)),
        _line((0, -1), (west, north - reach)),
    ]
    bits: list[tuple[tuple[int, int], ...]] = [
        ((2, -1),),
        ((3, -1),),
        ((2, -1), (3, -1)),
    ]
    box = raster.bounds()
    for other in others:
        if other.epsg == raster.epsg or not _overlaps(other.bounds(), box):
            continue
        cx = other.west + np.array([0, _GRANULE_M, _GRANULE_M, 0])
        cy = other.north - np.array([0, 0, _GRANULE_M, _GRANULE_M])
        lon, lat = projection(other.epsg, 4326).transform(cx, cy)
        x, y = projection(4326, raster.epsg).transform(lon, lat)
        bit = []
        for a in range(4):
            b = (a + 1) % 4
            # Clockwise corners: the inside is right of each edge.
            lines.append(_line((y[b] - y[a], x[a] - x[b]), (x[a], y[a])))
            bit.append((len(lines) - 1, 1))
        bits.append(tuple(bit))
    return lines, bits


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _track(lat: float) -> tuple[float, float]:
    """East and north of the descending ground track's direction at ``lat``."""
    phi = np.radians(np.clip(lat, -81.3, 81.3))
    sin_b = np.clip(np.cos(_INCLINATION) / np.cos(phi), -1, 1)
    east = sin_b - _EARTH_RATE / _MEAN_MOTION * np.cos(phi)
    return float(east), -float(np.sqrt(1 - sin_b**2))


def _median_profile(
    t: np.ndarray, values: np.ndarray, step: float, half: float, least: int
) -> np.ndarray | None:
    """Median of ``values`` in bins of ``step`` over ``t`` in +-``half``,
    gaps filled linearly; None if under 60 % of bins have ``least``."""
    n = round(2 * half / step) + 1
    tb = np.rint((t + half) / step).astype(np.int64)
    keep = (tb >= 0) & (tb < n)
    tb, values = tb[keep], values[keep]
    order = np.argsort(tb, kind="stable")
    tb, values = tb[order], values[order]
    starts = np.searchsorted(tb, np.arange(n))
    ends = np.searchsorted(tb, np.arange(n), side="right")
    out = np.array(
        [
            np.median(values[a:e]) if e - a >= least else np.nan
            for a, e in zip(starts, ends)
        ]
    )
    good = ~np.isnan(out)
    if good.mean() < 0.6:
        return None
    centres = np.arange(n) * step - half
    return np.interp(centres, centres[good], out[good])


def _swath_lines(
    raster: Raster, obs: np.ndarray
) -> list[tuple[np.ndarray, float, np.ndarray, np.ndarray]]:
    """Swath edges: lines near the track along which the log observation
    count steps the same way all along. Cloud masking leaves count edges
    everywhere, but of either sign, so they cancel in a signed sum. Each
    comes as normal, offset, bend and profile, oriented to more looks."""
    step = _SWATH_COARSE * raster.dx
    half = _SWATH_COARSE // 2
    counts = obs[half::_SWATH_COARSE, half::_SWATH_COARSE].astype(np.float32)
    valid = counts > 0
    if valid.mean() < 0.2:
        return []
    level = np.log(np.maximum(counts, 1))
    weight = ndimage.gaussian_filter(valid.astype(np.float32), 1.5)
    smooth = ndimage.gaussian_filter(np.where(valid, level, 0), 1.5) / np.maximum(
        weight, 1e-3
    )
    gy, gx = np.gradient(smooth)
    # Rows run south; per metre east and north.
    gx, gy = gx / step, -gy / step
    usable = ndimage.binary_erosion(valid, iterations=2) & (weight > 0.9)
    rows, cols = np.nonzero(usable)
    x = raster.west + (cols * _SWATH_COARSE + half + 0.5) * raster.dx
    y = raster.north - (rows * _SWATH_COARSE + half + 0.5) * raster.dy
    gx, gy = gx[rows, cols], gy[rows, cols]
    centre = (
        raster.west + raster.width * raster.dx / 2,
        raster.north - raster.height * raster.dy / 2,
    )
    lon, lat = projection(raster.epsg, 4326).transform(*centre)
    east, north = _track(lat)
    ahead = projection(4326, raster.epsg).transform(
        lon + 0.05 * east / max(np.cos(np.radians(lat)), 0.05), lat + 0.05 * north
    )
    heading = np.arctan2(ahead[1] - centre[1], ahead[0] - centre[0])
    best = None
    for turn in _SWATH_TURN:
        along = heading + turn
        nx, ny = np.sin(along), -np.cos(along)
        g = (gx * nx + gy * ny) * 1000.0
        u = x * nx + y * ny
        edges = np.arange(u.min() - 600, u.max() + 900, 300.0)
        h, _ = np.histogram(u, bins=edges, weights=g)
        h = np.abs(ndimage.uniform_filter1d(h, 3))
        if best is None or h.max() > best[0].max():
            best = (h, edges, np.array([nx, ny]))
    if best is None:
        return []
    h, edges, normal = best
    # Log count per kilometre over the transition, summed along the line.
    need = _SWATH_JUMP * (_SWATH_LENGTH_M / step) * (300.0 / step)
    peaks = np.flatnonzero(
        (h > max(need, 6 * np.median(h))) & (h == ndimage.maximum_filter(h, 11))
    )
    out = []
    for p in peaks:
        found = _swath_shape(
            raster, level, valid, normal, (edges[p] + edges[p + 1]) / 2
        )
        if found is not None:
            out.append(found)
    return out


def _swath_shape(
    raster: Raster,
    level: np.ndarray,
    valid: np.ndarray,
    normal: np.ndarray,
    offset: float,
) -> tuple[np.ndarray, float, np.ndarray, np.ndarray] | None:
    """The swath edge near ``offset``: where the count steps in each 15 km
    along it, fitted with a parabola, and its profile across, from 0 on the
    side of fewer looks to 1."""
    half = _SWATH_COARSE // 2
    rows, cols = np.nonzero(valid)
    x = raster.west + (cols * _SWATH_COARSE + half + 0.5) * raster.dx
    y = raster.north - (rows * _SWATH_COARSE + half + 0.5) * raster.dy
    values = level[rows, cols]
    cx = raster.west + raster.width * raster.dx / 2
    cy = raster.north - raster.height * raster.dy / 2
    s = -normal[1] * (x - cx) + normal[0] * (y - cy)
    t = normal[0] * x + normal[1] * y - offset
    near = np.abs(t) < _PROFILE_M + 1000
    if near.sum() < 200:
        return None
    t, s, values = t[near], s[near], values[near]
    step = 160.0

    def crossing(p: np.ndarray) -> tuple[float, float] | None:
        grid = np.arange(p.size) * step - _PROFILE_M
        low, high = np.median(p[grid < -1200]), np.median(p[grid > 1200])
        jump = high - low
        if abs(jump) < _SWATH_JUMP / 2:
            return None
        above = (p - low) / jump > 0.5
        flips = np.flatnonzero(above[1:] != above[:-1])
        if not flips.size:
            return None
        k = flips[np.argmin(np.abs(grid[flips]))]
        a, b = (p[k] - low) / jump, (p[k + 1] - low) / jump
        return float(grid[k] + step * (0.5 - a) / (b - a)), float(abs(jump))

    at, where, strength = [], [], []
    piece = np.floor(s / _SWATH_PIECE_M).astype(np.int64)
    for k in np.unique(piece):
        sel = piece == k
        p = _median_profile(t[sel], values[sel], step, _PROFILE_M, 3)
        found = None if p is None else crossing(p)
        if found is not None:
            at.append(float(s[sel].mean()))
            where.append(found[0])
            strength.append(found[1])
    if len(at) < 2:
        return None
    sa, pa, w = np.array(at) / 1e5, np.array(where), np.array(strength)
    degree = 2 if len(at) >= 4 else 0
    coef = np.polyfit(sa, pa, degree, w=w / w.max())
    resid = np.abs(np.polyval(coef, sa) - pa)
    good = resid < max(60.0, 2 * np.median(resid))
    if good.sum() >= degree + 2:
        coef = np.polyfit(sa[good], pa[good], degree, w=w[good] / w.max())
    bend = np.zeros(3)
    bend[3 - coef.size :] = coef
    whole = _median_profile(t - np.polyval(bend, s / 1e5), values, step, _PROFILE_M, 3)
    if whole is None:
        return None
    grid = np.arange(whole.size) * step - _PROFILE_M
    low, high = np.median(whole[grid < -1200]), np.median(whole[grid > 1200])
    if abs(high - low) < _SWATH_JUMP / 2:
        return None
    if high < low:
        # Flipped, s runs the other way: c2 s^2 + c1 s + c0 becomes
        # -(c2 s^2 - c1 s + c0).
        normal, offset = -normal, -offset
        bend = np.array([-bend[0], bend[1], -bend[2]])
        whole, (low, high) = whole[::-1], (high, low)
    rise = np.maximum.accumulate(((whole - low) / (high - low)).clip(0, 1))
    rise = np.interp(_PROFILE_T, grid, rise)
    # Held at 0 and 1 at the ends, so the pieces either side cover the rest.
    rise *= _smoothstep(_PROFILE_T, (-_PROFILE_M, -_PROFILE_M + 400))
    rise = 1 - (1 - rise) * (
        1 - _smoothstep(_PROFILE_T, (_PROFILE_M - 400, _PROFILE_M))
    )
    return normal, float(offset), bend, rise.astype(np.float32)


def _snap(pixels: np.ndarray, geometry: Geometry, line: int) -> float:
    """How far the tile's steepest brightness step across line ``line``
    lies from it, within _SNAP_M; 0 if there is no clear one."""
    rows = np.arange(0, geometry.height, 2)
    cols = np.arange(geometry.width)
    x, y = geometry.frame(rows[:, None], cols[None, :])
    t, _ = geometry.across(line, x, y)
    near = np.abs(t) < 1500
    rr, cc = np.nonzero(near)
    values = pixels[rows[rr], cc]
    ok = (values != _NODATA).all(axis=-1)
    if ok.sum() < 5000:
        return 0.0
    profile = _median_profile(
        t[near][ok], values[ok].mean(axis=-1) / 1e4, 40.0, 1480, 20
    )
    if profile is None:
        return 0.0
    centres = np.arange(profile.size) * 40.0 - 1480
    steep = np.abs(np.convolve(profile, [1, 1, 0, -1, -1], mode="same"))
    steep[:3] = steep[-3:] = 0
    usual = np.median(steep[3:-3])
    steep[np.abs(centres) > _SNAP_M] = 0
    k = int(np.argmax(steep))
    if steep[k] < 4 * usual or steep[k] < 2e-3:
        return 0.0
    return float(centres[k])


def _block_means(pixels: np.ndarray) -> np.ndarray:
    """Means of _COARSE x _COARSE blocks over their valid pixels."""
    rows, cols = (n // _COARSE for n in pixels.shape[:2])
    blocks = pixels[: rows * _COARSE, : cols * _COARSE].reshape(
        rows, _COARSE, cols, _COARSE, 3
    )
    valid = (blocks != _NODATA).all(axis=-1, keepdims=True)
    total = np.where(valid, blocks, 0).sum(axis=(1, 3), dtype=np.int64)
    count = valid.sum(axis=(1, 3))
    return np.where(
        count >= _COARSE * _COARSE // 2,
        np.rint(total / np.maximum(count, 1)),
        _NODATA,
    ).astype(np.int16)


class _Grid:
    """A tile's coarse points with a margin past its west and north edges,
    and what is known at each."""

    def __init__(
        self,
        raster: Raster,
        pixels: np.ndarray,
        index: SentinelIndex,
        land: LandMask,
        bathymetry: Bathymetry,
    ) -> None:
        self.step = _COARSE * raster.dx
        pad = round(_MARGIN_M / self.step)
        half = _COARSE // 2
        own = _block_means(pixels)
        cols = np.arange(-pad, own.shape[1])
        rows = np.arange(-pad, own.shape[0])
        self.x = raster.west + (cols * _COARSE + half) * raster.dx
        self.y = raster.north - (rows * _COARSE + half) * raster.dy
        self.xx, self.yy = np.meshgrid(self.x, self.y)
        values = np.full((*self.xx.shape, 3), _NODATA, dtype=np.int16)
        values[pad:, pad:] = own
        lon, lat = projection(raster.epsg, 4326).transform(self.xx, self.yy)
        outside = np.ones(self.xx.shape, dtype=bool)
        outside[pad:, pad:] = False
        values[outside] = index.reflectance(lon[outside], lat[outside], skip=raster)
        self.valid = (values != _NODATA).all(axis=-1)
        self.reflectance = np.where(self.valid[..., None], values / 1e4, np.nan)
        lon, lat = lon.ravel(), lat.ravel()
        share = land.share(lon, lat).reshape(self.xx.shape)
        reach = bathymetry.water(lon, lat)[0].reshape(self.xx.shape)
        self.elevation = bathymetry.elevation(lon, lat).reshape(self.xx.shape)[
            ..., None
        ]
        self.surface = {
            "land": ndimage.binary_erosion(self.valid & (share > 0.95), iterations=2),
            "water": ndimage.binary_erosion(
                self.valid & (share < 0.05) & (reach > 0), iterations=2
            ),
        }
        self.bright = np.nan_to_num(self.reflectance.min(axis=-1)) > _BRIGHT
        self.luminance = self.reflectance.mean(axis=-1)

    def index(self, x: np.ndarray, y: np.ndarray) -> list[np.ndarray]:
        return [(self.y[0] - y) / self.step, (x - self.x[0]) / self.step]


def _bins(s: np.ndarray) -> np.ndarray:
    return np.floor(s / _BIN_M).astype(np.int64)


def _strip_steps(
    grid: _Grid, mask: np.ndarray, t: np.ndarray, s: np.ndarray, near: float
) -> dict[int, tuple[np.ndarray, float]]:
    """Water: per bin, the step across from medians of an inner and an outer
    strip each side, less the water's own gradient across the line."""
    far = near + _STRIP_M
    mid = (near + far) / 2
    inside = mask & (np.abs(t) >= near) & (np.abs(t) <= far)
    if not inside.any():
        return {}
    ti, values, b = t[inside], grid.reflectance[inside], _bins(s[inside])
    strip = np.where(ti > 0, np.where(ti < mid, 2, 3), np.where(ti > -mid, 1, 0))
    keys = b * 4 + strip
    order = np.argsort(keys, kind="stable")
    keys, values = keys[order], values[order]
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    ends = np.r_[starts[1:], keys.size]
    medians: dict[int, dict[int, np.ndarray]] = {}
    for a, e in zip(starts, ends):
        if e - a >= 5:
            k, j = divmod(int(keys[a]), 4)
            medians.setdefault(k, {})[j] = np.median(values[a:e], axis=0)
    gain = (near + far) / (mid - near)
    out = {}
    for k, m in medians.items():
        if len(m) == 4:
            slope = ((m[3] - m[2]) + (m[1] - m[0])) / 2
            out[k] = ((m[2] + m[3]) / 2 - (m[0] + m[1]) / 2 - slope * gain, 0.0)
    return out


def _mirrored(
    grid: _Grid,
    field: np.ndarray,
    mask: np.ndarray,
    normal: np.ndarray,
    t: np.ndarray,
    s: np.ndarray,
    near: float,
) -> dict[int, tuple[np.ndarray, float]]:
    """Per bin, the step across from pairs of points mirrored over the line,
    and how much the ground's own gradient across it carries over the strips.
    A pair's difference is the step plus the gradient times its distance, so
    near and far pairs give both."""
    far = near + _STRIP_M
    mid = (near + far) / 2
    inside = mask & (t >= near) & (t <= far)
    if inside.sum() < 20:
        return {}
    rr, cc = np.nonzero(inside)
    ti = t[inside]
    at = grid.index(
        grid.xx[inside] - 2 * ti * normal[0], grid.yy[inside] - 2 * ti * normal[1]
    )
    ok = ndimage.map_coordinates(mask.astype(np.float32), at, order=0) > 0
    if ok.sum() < 20:
        return {}
    at = [a[ok] for a in at]
    pair = np.stack(
        [
            ndimage.map_coordinates(
                np.nan_to_num(field[..., i]), at, order=1, mode="nearest"
            )
            for i in range(field.shape[-1])
        ],
        axis=-1,
    )
    d = field[rr[ok], cc[ok]] - pair
    ti, b = ti[ok], _bins(s[inside][ok])
    out = {}
    for k in np.unique(b):
        sel = b == k
        inner, outer = sel & (ti < mid), sel & (ti >= mid)
        if inner.sum() < 5 or outer.sum() < 5:
            continue
        d_in, d_out = np.median(d[inner], axis=0), np.median(d[outer], axis=0)
        t_in, t_out = np.median(ti[inner]), np.median(ti[outer])
        slope = (d_out - d_in) / max(t_out - t_in, 1.0)
        out[int(k)] = (d_in - slope * t_in, float(np.abs(slope).mean() * far))
    return out


def _same_ground(
    grid: _Grid, mask: np.ndarray, t: np.ndarray, s: np.ndarray, near: float
) -> dict[int, float]:
    """Per bin, how far the ground of the inner strips is the same kind on
    both sides: as much snow and ice, as much texture."""
    inside = mask & (np.abs(t) >= near) & (np.abs(t) <= near + _STRIP_M / 2)
    if not inside.any():
        return {}
    b = _bins(s[inside])
    plus = t[inside] > 0
    bright, lum = grid.bright[inside], grid.luminance[inside]
    out = {}
    for k in np.unique(b):
        p, m = (b == k) & plus, (b == k) & ~plus
        if p.sum() < 5 or m.sum() < 5:
            continue
        change = abs(bright[p].mean() - bright[m].mean())
        p25, p75 = np.percentile(lum[p], [25, 75])
        m25, m75 = np.percentile(lum[m], [25, 75])
        ratio = abs(np.log((p75 - p25 + 5e-4) / (m75 - m25 + 5e-4)))
        out[int(k)] = float(
            (1 - _smoothstep(change, _BRIGHT_CHANGE))
            * (1 - _smoothstep(ratio, _TEXTURE_CHANGE))
        )
    return out


def _steps(
    grid: _Grid,
    surface: str,
    normal: np.ndarray,
    t: np.ndarray,
    s: np.ndarray,
    near: float,
) -> dict[int, tuple[np.ndarray, float]]:
    """Per bin, the step across the line at ``t`` = 0 over ``surface``, and
    the ground's drift (land only)."""
    mask = grid.surface[surface]
    if surface == "water":
        return _strip_steps(grid, mask, t, s, near)
    return _mirrored(grid, grid.reflectance, mask, normal, t, s, near)


def _measure_line(
    grid: _Grid, geometry: Geometry, line: int, near: float
) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Per bin, the step (land, water; 3 bands each), its trust and its
    sigma (land, water)."""
    normal = geometry.normal[line]
    t, s = geometry.across(line, grid.xx, grid.yy)
    relief = _mirrored(
        grid, grid.elevation, np.isfinite(grid.elevation[..., 0]), normal, t, s, near
    )
    far = near + _STRIP_M
    out: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for index, surface in enumerate(_SURFACES):
        mask = grid.surface[surface]
        main = _steps(grid, surface, normal, t, s, near)
        if not main:
            continue
        controls = [
            _steps(grid, surface, normal, t - sign * (far + gap), s, near)
            for gap in _CONTROLS_M
            for sign in (1, -1)
        ]
        same = _same_ground(grid, mask, t, s, near)
        for k, (step, drift) in main.items():
            spread = [abs(float(np.mean(c[k][0]))) for c in controls if k in c]
            noise = _MAD_SIGMA * float(np.median(spread)) if len(spread) >= 2 else 0.01
            sigma = float(np.sqrt(noise**2 + (_DRIFT * drift) ** 2 + _SIGMA_FLOOR**2))
            trust = min(1.0, (_SIGMA_REF / sigma) ** 2)
            trust *= 1 - _smoothstep(np.abs(step).max(), _STEP_CAP)
            trust *= same.get(k, 0.0)
            if k in relief:
                trust *= 1 - _smoothstep(abs(float(relief[k][0][0])), _RELIEF_M)
            entry = out.setdefault(k, (np.zeros((2, 3)), np.zeros(2), np.ones(2)))
            entry[0][index] = np.nan_to_num(step)
            entry[1][index] = float(np.nan_to_num(trust))
            entry[2][index] = sigma
    return out


def _staircase(
    grid: _Grid,
    geometry: Geometry,
    line: int,
    near: float,
    t: np.ndarray,
    s: np.ndarray,
) -> list[tuple[float, np.ndarray]]:
    """Per segment along a swath line, how far the water's median colour
    across it departs from the ramp between its sides."""
    water = grid.surface["water"]
    close = water & (np.abs(t) < near + _BAND_SIDE_M)
    if close.sum() < _BAND_POINTS * 4:
        return []
    tc, sc, values = t[close], s[close], grid.reflectance[close]
    step = _PROFILE_T[1] - _PROFILE_T[0]
    slot = np.rint((tc - _PROFILE_T[0]) / step).astype(np.int64)
    segment = np.floor(sc / _BAND_SEGMENT_M).astype(np.int64)
    out = []
    for k in np.unique(segment):
        here = segment == k
        lo = here & (tc <= -near)
        hi = here & (tc >= near)
        if lo.sum() < _BAND_POINTS or hi.sum() < _BAND_POINTS:
            continue
        sides = np.median(values[lo], axis=0), np.median(values[hi], axis=0)
        ramp = geometry.side(line, _PROFILE_T)[:, None]
        expected = sides[0] + (sides[1] - sides[0]) * ramp
        profile = np.zeros((_PROFILE_T.size, 3))
        inside = here & (np.abs(tc) < near) & (slot >= 0) & (slot < _PROFILE_T.size)
        for j in np.unique(slot[inside]):
            sel = inside & (slot == j)
            if sel.sum() >= _BAND_POINTS:
                profile[j] = np.median(values[sel], axis=0) - expected[j]
        out.append(
            ((k + 0.5) * _BAND_SEGMENT_M, np.clip(profile, -_BAND_CAP, _BAND_CAP))
        )
    return out


def _near(geometry: Geometry, line: int) -> float:
    """How far either side of line ``line`` its transition has ended."""
    if not geometry.swath[line]:
        return _GRANULE_NEAR_M
    rise = geometry.profile[line]
    inside = _PROFILE_T[(rise > 0.03) & (rise < 0.97)]
    return float((np.abs(inside).max() if inside.size else 0.0) + 200.0)


def measure(
    raster: Raster,
    index: SentinelIndex,
    neighbours: Sequence[Raster],
    observations: Path,
    land: LandMask,
    bathymetry: Bathymetry,
) -> Seams:
    """Find and measure the seams of one mosaic tile (see the module).
    ``neighbours`` are the tiles that overlap it."""
    pixels = raster_pixels(raster.path)
    obs = raster_pixels(observations)
    if obs.ndim == 3:
        obs = obs[..., 0]
    lines, bits = _granule_lines(raster, neighbours)
    granules = len(lines)
    swaths = _swath_lines(raster, obs)
    lines += [(normal, offset) for normal, offset, _, _ in swaths]
    bits += [((granules + i, 1),) for i in range(len(swaths))]
    bit_lines = np.full((len(bits), 4), -1, dtype=np.int32)
    bit_signs = np.zeros((len(bits), 4), dtype=np.int8)
    for i, bit in enumerate(bits):
        for j, (line, sign) in enumerate(bit):
            bit_lines[i, j], bit_signs[i, j] = line, sign
    bend = np.zeros((len(lines), 3))
    profile = np.zeros((len(lines), _PROFILE_T.size), dtype=np.float32)
    for i, (_, _, shape, rise) in enumerate(swaths):
        bend[granules + i], profile[granules + i] = shape, rise
    geometry = Geometry(
        raster.path.stem,
        raster.epsg,
        raster.west,
        raster.north,
        raster.dx,
        raster.dy,
        raster.width,
        raster.height,
        np.array([n for n, _ in lines]),
        np.array([o for _, o in lines]),
        bend,
        np.arange(len(lines)) >= granules,
        profile,
        bit_lines,
        bit_signs,
        np.ones((1, len(bits)), dtype=bool),
    )
    # The tile's own edges stay: the pixels past them are another tile's.
    for line in range(2, granules):
        geometry.offset[line] += _snap(pixels, geometry, line)
    grid = _Grid(raster, pixels, index, land, bathymetry)
    inner = geometry.contains(grid.xx, grid.yy)
    xs, ys = grid.xx[inner], grid.yy[inner]
    hard = geometry.bits(geometry.weights(xs, ys), xs.size) > 0.5
    signatures, counts = np.unique(hard, axis=0, return_counts=True)
    big = counts >= _MIN_PIECE
    geometry.pieces = signatures[big] if big.any() else signatures[[counts.argmax()]]
    point, plus, minus, steps, trusts, sigmas, which = [], [], [], [], [], [], []
    band_line, band_s, band = [], [], []
    for line in range(len(lines)):
        near = _near(geometry, line)
        t, s = geometry.across(line, grid.xx, grid.yy)
        close = grid.valid & (np.abs(t) < near + _STRIP_M)
        if not close.any():
            continue
        measured = _measure_line(grid, geometry, line, near)
        if geometry.swath[line]:
            for along, profile in _staircase(grid, geometry, line, near, t, s):
                band_line.append(line)
                band_s.append(along)
                band.append(profile * 1e4)
        n = geometry.normal[line]
        b = _bins(s[close])
        for k in range(int(b.min()), int(b.max()) + 1):
            p = geometry.on(line, (k + 0.5) * _BIN_M)
            # The near side must be this tile's.
            if not geometry.contains(*(p + near * n), inset=1.0):
                continue
            step, trust, sigma = measured.get(
                k, (np.zeros((2, 3)), np.zeros(2), np.ones(2))
            )
            point.append(p)
            plus.append(p + near * n)
            minus.append(p - near * n)
            steps.append(step * 1e4)
            trusts.append(trust)
            sigmas.append(sigma * 1e4)
            which.append(line)
    # Other zones' tiles over this one, every 5 km.
    probe = np.arange(2500.0, raster.width * raster.dx, 5000.0)
    px, py = np.meshgrid(raster.west + probe, raster.north - probe)
    px, py = px.ravel(), py.ravel()
    lon, lat = projection(raster.epsg, 4326).transform(px, py)
    shared = np.zeros(px.size, dtype=bool)
    for other in neighbours:
        if other.epsg != raster.epsg:
            shared |= other.coordinates(
                *projection(4326, other.epsg).transform(lon, lat)
            )[2]
    return Seams(
        geometry,
        np.array(point).reshape(-1, 2),
        np.array(plus).reshape(-1, 2),
        np.array(minus).reshape(-1, 2),
        np.array(steps, dtype=np.float32).reshape(-1, 2, 3),
        np.array(trusts, dtype=np.float32).reshape(-1, 2),
        np.array(sigmas, dtype=np.float32).reshape(-1, 2),
        np.column_stack((px, py))[shared],
        np.array(which, dtype=np.int16),
        np.array(band_line, dtype=np.int16),
        np.array(band_s, dtype=np.float64),
        np.array(band, dtype=np.float32).reshape(-1, _PROFILE_T.size, 3),
    )


@dataclass
class Correction:
    """A tile's correction, in reflectance x 10 000. ``coefficients`` are
    (pieces, surface, term, band): per piece, surface (land, water), term
    (offset, slopes east and north per 100 km) and band. ``local`` is what
    remains of the step at each seam bin (bin, surface, band), to take off
    the line's inner side."""

    coefficients: np.ndarray
    local: np.ndarray


def solve(seams: dict[str, Seams], index: SentinelIndex) -> dict[str, Correction]:
    """Each tile's correction."""
    names = sorted(seams)
    base, total = {}, 0
    for name in names:
        base[name] = total
        total += len(seams[name].geometry.pieces) * 3
    rows: list[np.ndarray] = []
    cols: list[np.ndarray] = []
    vals: list[np.ndarray] = []
    targets: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    seam_rows: list[np.ndarray] = []
    sigmas: list[np.ndarray] = []
    first_seam: dict[str, int] = {}
    count = 0

    def add(terms: np.ndarray, first: int, which: np.ndarray, sign: float) -> None:
        pieces = terms.shape[1]
        r = np.repeat(count + which, pieces * 3)
        c = first + np.tile(np.arange(pieces * 3), which.size)
        v = terms.reshape(which.size, -1).ravel()
        keep = np.repeat(terms[..., 0] >= _SPARSE, 3, axis=1).ravel()
        rows.append(r[keep])
        cols.append(c[keep])
        vals.append(sign * v[keep])

    for name in names:
        tile = seams[name]
        g = tile.geometry
        to_lon = projection(g.epsg, 4326)
        first_seam[name] = count
        for here, there, at, is_seam in (
            (tile.plus, tile.minus, tile.point, True),
            (tile.overlap, tile.overlap, tile.overlap, False),
        ):
            n = len(here)
            if not n:
                continue
            add(
                g.terms(here[:, 0], here[:, 1], (at[:, 0], at[:, 1])),
                base[name],
                np.arange(n),
                1.0,
            )
            local = (
                g.contains(there[:, 0], there[:, 1]) if is_seam else np.zeros(n, bool)
            )
            if local.any():
                which = np.flatnonzero(local)
                add(
                    g.terms(
                        there[which, 0], there[which, 1], (at[which, 0], at[which, 1])
                    ),
                    base[name],
                    which,
                    -1.0,
                )
            found = local.copy()
            outside = np.flatnonzero(~local)
            if outside.size:
                lon, lat = to_lon.transform(there[outside, 0], there[outside, 1])
                alon, alat = to_lon.transform(at[outside, 0], at[outside, 1])
                pending = np.ones(outside.size, dtype=bool)
                for raster, points, _, _ in index.owners(
                    lon,
                    lat,
                    lambda r, skip=name: r.path.stem != skip and r.path.stem in seams,
                    pending,
                ):
                    pending[points] = False
                    other = seams[raster.path.stem].geometry
                    project = projection(4326, other.epsg)
                    x, y = project.transform(lon[points], lat[points])
                    ax, ay = project.transform(alon[points], alat[points])
                    add(
                        other.terms(x, y, (ax, ay)),
                        base[other.name],
                        outside[points],
                        -1.0,
                    )
                    found[outside[points]] = True
            if is_seam:
                weight = tile.trust + _HOLD_WEIGHT
                target = -tile.step * (tile.trust / weight)[..., None]
                sigmas.append(tile.sigma)
            else:
                weight = np.full((n, 2), _OVERLAP_WEIGHT)
                target = np.zeros((n, 2, 3))
                sigmas.append(np.ones((n, 2)))
            weights.append(np.where(found[:, None], weight, 0.0))
            targets.append(target)
            seam_rows.append(np.full(n, is_seam))
            count += n
    out = np.zeros((total, 2, 3))
    jump = np.zeros((count, 2, 3))
    weight = np.concatenate(weights) if count else np.zeros((0, 2))
    if count:
        a = sparse.csr_matrix(
            (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
            shape=(count, total),
        )
        target = np.concatenate(targets)
        is_seam = np.concatenate(seam_rows)
        sigma = np.concatenate(sigmas)
        ridge = sparse.diags(
            np.tile([_OFFSET_PRIOR, _SLOPE_PRIOR, _SLOPE_PRIOR], total // 3)
        )
        for surface in range(2):
            used = np.flatnonzero(weight[:, surface] > 0)
            if not used.size:
                continue
            part = a[used]
            robust = np.ones(used.size)
            for _ in range(_ROUNDS):
                w = np.sqrt(weight[used, surface] * robust)
                system = sparse.vstack((sparse.diags(w) @ part, ridge)).tocsr()
                for band in range(3):
                    rhs = np.concatenate(
                        (w * target[used, surface, band], np.zeros(total))
                    )
                    out[:, surface, band] = lsqr(
                        system,
                        rhs,
                        atol=1e-8,
                        btol=1e-8,
                        iter_lim=5000,
                        x0=out[:, surface, band],
                    )[0]
                residual = np.abs(part @ out[:, surface] - target[used, surface])
                scaled = residual.mean(axis=1) / (_OUTLIER * sigma[used, surface])
                robust = np.where(is_seam[used], 1 / (1 + scaled**2), 1.0)
            jump[used, surface] = part @ out[:, surface]
    corrections = {}
    for name in names:
        tile = seams[name]
        pieces = len(tile.geometry.pieces)
        rows_of = slice(first_seam[name], first_seam[name] + len(tile.point))
        corrections[name] = Correction(
            out[base[name] : base[name] + pieces * 3]
            .reshape(-1, 3, 2, 3)
            .transpose(0, 2, 1, 3)
            .astype(np.float32),
            _local(tile, tile.step + jump[rows_of], weight[rows_of] > 0),
        )
    return corrections


def _local(tile: Seams, left: np.ndarray, solved: np.ndarray) -> np.ndarray:
    """What remains of each bin's step, ``left``, smoothed along its line by
    trust, with one round of outvoting, and shrunk where it is not clear.
    Bins whose far side no tile solved (not ``solved``) count for nothing."""
    out = np.zeros(left.shape, dtype=np.float32)
    g = tile.geometry
    cap = _STEP_CAP[1] * 1e4
    for line in np.unique(tile.line):
        on = np.flatnonzero(tile.line == line)
        s = g.across(int(line), *tile.point[on].T)[1]
        for surface in range(2):
            trust = np.where(solved[on, surface], tile.trust[on, surface], 0.0)
            if trust.max() <= 0:
                continue
            kernel = np.exp(-0.5 * ((s[:, None] - s[None]) / _ALONG_M[surface]) ** 2)
            values = left[on, surface]
            weight = trust
            for _ in range(2):
                support = kernel @ weight
                smooth = (kernel @ (weight[:, None] * values)) / np.maximum(
                    support, 1e-9
                )[:, None]
                scale = _OUTLIER * tile.sigma[on, surface]
                off = np.abs(values - smooth).mean(axis=1) / scale
                weight = trust / (1 + off**2)
            error = _SIGMA_REF * 1e4 / np.sqrt(np.maximum(support, 1e-9))
            shrink = _smoothstep(np.abs(smooth).mean(axis=1) / error, _SIGNIFICANT)
            out[on, surface] = np.clip(smooth * shrink[:, None], -cap, cap)
    return out


class _Blocks:
    """The squares of _BLOCK pixels some pixels of a tile fall in, and how
    far across each line each square's pixels can lie."""

    def __init__(self, g: Geometry, rows: np.ndarray, cols: np.ndarray) -> None:
        self.g = g
        top, left = (int(a.min()) // _BLOCK if a.size else 0 for a in (rows, cols))
        bottom, right = (int(a.max()) // _BLOCK if a.size else 0 for a in (rows, cols))
        height, width = bottom - top + 1, right - left + 1
        self.count = height * width
        self.index = (rows // _BLOCK - top) * width + (cols // _BLOCK - left)
        first = np.repeat(np.arange(top, bottom + 1) * _BLOCK, width)
        start = np.tile(np.arange(left, right + 1) * _BLOCK, height)
        corners = [
            g.frame(first + down, start + across)
            for down in (0, _BLOCK - 1)
            for across in (0, _BLOCK - 1)
        ]
        self.x = np.stack([x for x, _ in corners], axis=-1)
        self.y = np.stack([y for _, y in corners], axis=-1)

    def spans(self, lines: list[int]) -> tuple[np.ndarray, np.ndarray]:
        """Bounds of ``across`` from each of ``lines`` over each square's
        pixels, (lines, squares), with room for rounding."""
        g = self.g
        nx, ny = (g.normal[lines].T)[..., None, None]
        cx, cy = g.centre
        # Both are linear in x and y: their extremes are at the corners.
        u = nx * self.x + ny * self.y
        s = (-ny * (self.x - cx) + nx * (self.y - cy)) / 1e5
        a, b, c = (g.bend[lines].T)[..., None]
        ends = [s.min(axis=-1), s.max(axis=-1)]
        vertex = -b / np.where(a == 0, 1.0, 2 * a)
        ends.append(np.clip(vertex, ends[0], ends[1]))
        bent = np.stack([(a * e + b) * e + c for e in ends])
        offset = g.offset[lines][:, None]
        return (
            u.min(axis=-1) - offset - bent.max(axis=0) - _ROUNDING_M,
            u.max(axis=-1) - offset - bent.min(axis=0) + _ROUNDING_M,
        )


class Deband:
    """A quarter's corrections, for the reflectance the build reads. Each
    field of every tile is kept flat and concatenated, with the tiles' shapes
    of it; a tile is put together when first read."""

    def __init__(self, arrays: dict[str, np.ndarray]) -> None:
        self.arrays = arrays
        self.names = {str(n): i for i, n in enumerate(arrays["names"])}
        self.starts = {
            key.removesuffix("_shape"): np.r_[
                0, np.cumsum(shape[:, 0] * np.maximum(shape[:, 1], 1))
            ]
            for key, shape in arrays.items()
            if key.endswith("_shape")
        }
        self.tile = lru_cache(maxsize=256)(self._tile)

    @classmethod
    def pack(
        cls, seams: dict[str, Seams], corrections: dict[str, Correction]
    ) -> Deband:
        names = sorted(seams)
        per_field: dict[str, list[np.ndarray]] = {}
        scalars: dict[str, list] = {}
        for name in names:
            tile, correction = seams[name], corrections[name]
            g = tile.geometry
            for f in fields(Geometry):
                value = getattr(g, f.name)
                if f.name in _SCALARS:
                    scalars.setdefault(f.name, []).append(value)
                else:
                    per_field.setdefault(f.name, []).append(np.asarray(value))
            along = np.zeros(len(tile.line))
            for line in np.unique(tile.line):
                on = tile.line == line
                along[on] = g.across(int(line), *tile.point[on].T)[1]
            order = np.lexsort((along, tile.line))
            per_field.setdefault("coefficients", []).append(
                correction.coefficients.reshape(-1, 18)
            )
            per_field.setdefault("local", []).append(
                correction.local[order].reshape(-1, 6)
            )
            per_field.setdefault("local_line", []).append(tile.line[order])
            per_field.setdefault("local_s", []).append(along[order])
            per_field.setdefault("band_line", []).append(tile.band_line)
            per_field.setdefault("band_s", []).append(tile.band_s)
            per_field.setdefault("band", []).append(
                (tile.band * _band_trust(tile, along)[:, None, None]).reshape(
                    -1, _PROFILE_T.size * 3
                )
            )
        arrays: dict[str, np.ndarray] = {"names": np.array(names)}
        arrays.update({k: np.array(v) for k, v in scalars.items()})
        for key, values in per_field.items():
            arrays[key] = np.concatenate([v.ravel() for v in values])
            arrays[f"{key}_shape"] = np.array(
                [(len(v), v.shape[1] if v.ndim == 2 else -1) for v in values]
            ).reshape(-1, 2)
        return cls(arrays)

    def save(self, path: Path, key: str) -> None:
        partial = path.with_name(f".{path.stem}.{os.getpid()}.npz")
        arrays: dict[str, Any] = {"key": np.array(key), **self.arrays}
        np.savez(partial, **arrays)
        partial.replace(path)

    @classmethod
    def load(cls, path: Path, key: str) -> Deband | None:
        """The corrections saved for ``key``; None if there are none."""
        if not saved(path, key):
            return None
        with np.load(path, allow_pickle=False) as data:
            return cls({k: data[k] for k in data.files if k != "key"})

    def _field(self, name: str, i: int) -> np.ndarray:
        rows, cols = self.arrays[f"{name}_shape"][i]
        a, b = self.starts[name][i], self.starts[name][i + 1]
        flat = self.arrays[name][a:b]
        return flat.reshape(rows, cols) if cols >= 0 else flat

    def _tile(self, name: str) -> tuple[Geometry, Correction, dict] | None:
        i = self.names.get(name)
        if i is None:
            return None
        geometry = _geometry(
            lambda name: (
                self.arrays[name][i] if name in _SCALARS else self._field(name, i)
            )
        )
        correction = Correction(
            self._field("coefficients", i).reshape(-1, 2, 3, 3),
            self._field("local", i).reshape(-1, 2, 3),
        )
        lines = {
            key: self._field(key, i)
            for key in ("local_line", "local_s", "band_line", "band_s")
        }
        lines["band"] = self._field("band", i).reshape(-1, _PROFILE_T.size, 3)
        return geometry, correction, lines

    def offsets(
        self, raster: Raster, rows: np.ndarray, cols: np.ndarray, land: np.ndarray
    ) -> np.ndarray | None:
        """Reflectance x 10 000 to add to the pixels of ``raster``, from the
        land and water corrections by ``land`` (0 to 1); None if it has
        none."""
        found = self.tile(raster.path.stem)
        if found is None:
            return None
        g, correction, lines = found
        x, y = g.frame(rows, cols)
        blocks = _Blocks(g, rows, cols)
        # How far across each line its points can matter: past ``bounds`` a
        # bit's side is 0 or 1, past ``reach`` the seams' corrections are nil.
        bounds = {
            int(line): (
                (float(_PROFILE_T[0]), float(_PROFILE_T[-1]))
                if g.swath[line]
                else (-_GRANULE_SOFT_M, _GRANULE_SOFT_M)
            )
            for line in np.unique(g.bit_lines[g.bit_lines >= 0])
        }
        reach = dict(bounds)
        for key, low, high in (
            ("local_line", -_PROFILE_M, _FADE_M),
            ("band_line", -_PROFILE_M, _PROFILE_M),
        ):
            for line in np.unique(lines[key]):
                a, b = reach.get(int(line), (low, high))
                reach[int(line)] = (min(a, low), max(b, high))
        order = list(reach)
        below, above = blocks.spans(order)
        low, high = np.array(list(reach.values())).reshape(-1, 2).T[..., None]
        near = (above > low) & (below < high)
        across = {}
        for i, line in enumerate(order):
            idx = np.flatnonzero(near[i][blocks.index]) if near[i].any() else _NONE
            across[line] = (idx, *g.across(line, x[idx], y[idx]))
        # Bits are worked out per square where every bit line is far, per
        # point elsewhere.
        bit = slice(len(bounds))
        low, high = np.array(list(bounds.values())).reshape(-1, 2).T[..., None]
        soft = np.logical_or.reduce((above[bit] > low) & (below[bit] < high), axis=0)
        sides = np.where(below[bit] >= high, 1e9, -1e9)
        far = {line: g.side(line, sides[i]) for i, line in enumerate(bounds)}
        share = g.shares(far, blocks.count)[blocks.index]
        some = np.flatnonzero(soft[blocks.index]) if soft.any() else _NONE
        if some.size:
            weights = {}
            for line in bounds:
                weight = far[line][blocks.index[some]]
                idx, t, _ = across[line]
                at = np.minimum(np.searchsorted(some, idx), some.size - 1)
                hit = some[at] == idx
                weight[at[hit]] = g.side(line, t[hit])
                weights[line] = weight
            share[some] = g.shares(weights, some.size)
        cx, cy = g.centre
        c = correction.coefficients.transpose(2, 0, 1, 3).reshape(3, -1, 6)
        both = share @ c[0]
        for k, (v, centre) in enumerate(((x, cx), (y, cy)), 1):
            slope = share @ c[k]
            slope *= ((v - centre) / 1e5)[:, None]
            both += slope
        both = both.reshape(-1, 2, 3)
        along = lines["local_s"]
        for line in np.unique(lines["local_line"]):
            on = lines["local_line"] == line
            idx, t, s = across[int(line)]
            inside = (t > -_PROFILE_M) & (t < _FADE_M)
            if not inside.any():
                continue
            near, t, s = idx[inside], t[inside], s[inside]
            fade = g.side(int(line), t) * (1 - _smoothstep(t, (0.0, _FADE_M)))
            left = correction.local[on]
            part = both[near]
            for surface in range(2):
                for band in range(3):
                    part[:, surface, band] -= fade * np.interp(
                        s, along[on], left[:, surface, band]
                    )
            both[near] = part
        for line in np.unique(lines["band_line"]):
            on = np.flatnonzero(lines["band_line"] == line)
            idx, t, s = across[int(line)]
            inside = np.abs(t) < _PROFILE_M
            if not inside.any():
                continue
            near, t, s = idx[inside], t[inside], s[inside]
            at = lines["band_s"][on]
            # Each point's two nearest segments along the line, linearly.
            j = np.clip(np.searchsorted(at, s) - 1, 0, len(at) - 1)
            k = np.minimum(j + 1, len(at) - 1)
            span = np.maximum(at[k] - at[j], 1.0)
            share = np.clip((s - at[j]) / span, 0, 1)[:, None]
            profiles = lines["band"][on]
            ends = np.empty((2, 3, near.size))
            for segment, profile in enumerate(profiles):
                uses = np.flatnonzero((j == segment) | (k == segment))
                if not uses.size:
                    continue
                first, second = j[uses] == segment, k[uses] == segment
                for band in range(3):
                    value = np.interp(t[uses], _PROFILE_T, profile[:, band])
                    ends[0, band, uses[first]] = value[first]
                    ends[1, band, uses[second]] = value[second]
            for band in range(3):
                both[near, 1, band] -= (
                    ends[0, band] * (1 - share[:, 0]) + ends[1, band] * share[:, 0]
                )
        share = np.asarray(land, dtype=np.float64)[:, None]
        return np.rint(both[:, 0] * share + both[:, 1] * (1 - share)).astype(np.int32)


def _band_trust(tile: Seams, along: np.ndarray) -> np.ndarray:
    """How far each staircase segment's water bins were trusted: ground that
    changes at the line (ice, a drop-off) leaves them untrusted."""
    out = np.zeros(len(tile.band_s))
    for i, (line, s) in enumerate(zip(tile.band_line, tile.band_s)):
        on = (tile.line == line) & (np.abs(along - s) <= _BAND_SEGMENT_M / 2)
        if on.any():
            out[i] = _smoothstep(tile.trust[on, 1].max(), (0.0, 0.3))
    return out


def saved(path: Path, key: str) -> bool:
    """Whether ``path`` holds corrections made for ``key``."""
    if not path.is_file():
        return False
    with np.load(path, allow_pickle=False) as data:
        return str(data["key"]) == key


def cache_key(metadata: dict) -> str:
    """A digest of everything a quarter's corrections depend on."""
    blob = json.dumps({"recipe": RECIPE, "sources": metadata}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


def neighbours(index: SentinelIndex, raster: Raster) -> list[Raster]:
    """The other tiles that overlap ``raster``."""
    west, south, east, north = box = raster.bounds()
    if east < west:
        east += 360
    stride = 360 // 2
    found: dict[str, Raster] = {}
    for y in range(floor(south / 2), floor(north / 2) + 1):
        for x in range(floor(west / 2), floor(east / 2) + 1):
            for member in index.buckets.get((y, x % stride), ()):
                found[member.path.stem] = member
    return [r for r in found.values() if r is not raster and _overlaps(r.bounds(), box)]


_WORK: dict = {}


def _measure_one(task: tuple[str, Path]) -> None:
    name, out = task
    raster = _WORK["by_name"][name]
    index = _WORK["index"]
    measure(
        raster,
        index,
        neighbours(index, raster),
        _WORK["observations"] / f"{name}.tif",
        _WORK["land"],
        _WORK["bathymetry"],
    ).save(out)


def prepare(
    quarter: str,
    rasters: Sequence[Raster],
    observations: Path,
    land: LandMask,
    bathymetry: Bathymetry,
    folder: Path,
    key: str,
    workers: int,
    names: Iterable[str] | None = None,
) -> Path:
    """Measure the tiles of ``quarter`` (all, or ``names``) and solve; return
    the file of the corrections. Each tile's seams are kept under ``folder``
    until then, so an interrupted run resumes."""
    out = folder / f"{quarter}.npz"
    if saved(out, key):
        return out
    tiles = folder / key / quarter
    tiles.mkdir(parents=True, exist_ok=True)
    index = SentinelIndex(list(rasters))
    by_name = {r.path.stem: r for r in rasters}
    wanted = sorted(by_name) if names is None else sorted(names)
    todo = [n for n in wanted if not (tiles / f"{n}.npz").is_file()]
    log.info("%s: %d of %d tiles to measure", quarter, len(todo), len(wanted))
    _WORK.update(
        index=index,
        by_name=by_name,
        observations=observations,
        land=land,
        bathymetry=bathymetry,
    )
    if todo:
        with ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("fork")
        ) as pool:
            tasks = [(n, tiles / f"{n}.npz") for n in todo]
            for i, _ in enumerate(pool.map(_measure_one, tasks, chunksize=4), 1):
                if i % 500 == 0 or i == len(todo):
                    log.info("%s: measured %d of %d tiles", quarter, i, len(todo))
    seams = {n: Seams.load(tiles / f"{n}.npz") for n in wanted}
    log.info("%s: solving %d tiles", quarter, len(seams))
    Deband.pack(seams, solve(seams, index)).save(out, key)
    return out
