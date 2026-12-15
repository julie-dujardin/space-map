"""The g and r images of a galaxy's field, mosaicked from SDSS frames with
their sky put back and fitted again.

An SDSS frame (`sdss-dr17-*` in the galaxy-structure manifest) is one field
of one camcol of a drift scan, in nanomaggies (AB zero point 22.5). Its third
HDU holds the sky that the pipeline took off (Blanton et al. 2011) as a
coarse grid (`ALLSKY`) and the frame's positions on it (`XINTERP`,
`YINTERP`). That sky follows the light of a galaxy wider than a few
arcminutes and takes part of it away. `restored` puts it back, and `mosaic`
fits a sky of its own, as Tempel et al. (2011) did for M 31:

    sky(u, v) = P_s(v) + T_run(u) + A_s(u) + v B_s(u)

for each scanline s, one camcol of one run. u is the position along the
scans, v the frame column from -1 to 1. P_s is the scanline's level and its
profile across the columns: the pipeline's sky also took off the frames'
flat-field errors, which come back with it (run 8112's frames are up to 8 %
brighter at their edges). T_run is the change of the sky in time, which all
camcols of a run share. A_s and B_s are the scanline's own offset and
gradient across it, such as stray light. All are piecewise linear: P with
at most COLUMN_KNOTS knots, no closer than two blocks; T, A and B with a
knot every KNOT_ARCSEC. The fit reads the medians of blocks of
SAMPLE_ARCSEC. Outside the galaxy's `body` ellipse a block is sky. Where two
scanlines overlap, inside the body too, both see the same light, so their
skies differ by the difference of their blocks. A and B have a prior of
zero with a scale of STRAY times the sky's level, so that a scanline with
little sky takes the run's change in time, and the second differences of P,
T, A and B one of CURVE times that level. Both weigh against the blocks by the
blocks' robust σ, so they only decide what the blocks leave open. Each round
drops the blocks over CLIP σ from the model (stars, halos, satellites) and
fits again.
Then `_flattened` takes off each scanline's median residual sky in bins of
FLAT_PIXELS native columns. These are flat-field errors narrower than P's
knots, at the chips' edges (M 33 r: up to 0.03 nanomaggies per native pixel).

The mosaic is a gnomonic grid centred on the galaxy, with its y axis along
the scans and pixels of `bin` native pixels. Each native pixel goes to the
grid pixel that holds its centre. A grid pixel is the mean light of the
pixels it takes, over every frame that covers it, as the flux of the grid
pixel. A pixel that no frame covers is NaN. Each file's MOSAIC card is a hash
of the frames, the grid, the body and the module's constants. A mosaic of
other inputs is built again. Its SKYRMS and OVERRMS cards are the robust
residuals of the fit outside the body and in the overlaps, in nanomaggies
per native pixel. Each file is written whole or not at all.
"""

import hashlib
import json
import logging
import re
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import scipy.sparse
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales
from scipy import linalg
from scipy.interpolate import RectBivariateSpline

from space_map_data.extrasolar.galaxies import images

logger = logging.getLogger(__name__)

ZERO_POINT = 22.5
BANDS = ("g", "r")
# The body's semi-major axis in R26 (`image_set.fields`). The map reaches
# MAP_EDGE × R26, and the bake reads its own sky past SKY_FROM map radii.
BODY_R26 = images.MAP_EDGE * images.SKY_FROM
SAMPLE_ARCSEC = 24.0
KNOT_ARCSEC = 800.0
# At most; at least two sample blocks apart.
COLUMN_KNOTS = 17
STRAY = 0.1
# Native columns to a bin of `_flattened`, and the fewest sky pixels a bin needs.
FLAT_PIXELS = 8
FLAT_MIN = 200
# Inside the body only the overlaps fix the skies.
CURVE = 0.001
CLIP = 4.0
CLIP_ROUNDS = 4
# Native pixels between the exact grid positions of a frame's pixels.
COARSE = 64
_NAME = re.compile(r"frame-([ugriz])-(\d{6})-(\d)-(\d{4})\.fits(\.bz2)?$")


@dataclass(frozen=True)
class Frame:
    path: Path
    band: str
    run: int
    camcol: int
    field: int


def frames(root: Path) -> list[Frame]:
    """The frames under `root`, by their file names. A frame on disk twice
    (`.fits` and `.fits.bz2`) raises ValueError."""
    found: dict[tuple[str, int, int, int], Frame] = {}
    for path in sorted(root.rglob("frame-*")):
        m = _NAME.search(path.name)
        if not m:
            continue
        frame = Frame(path, m[1], int(m[2]), int(m[3]), int(m[4]))
        key = (frame.band, frame.run, frame.camcol, frame.field)
        if key in found:
            raise ValueError(f"SDSS frame twice: {found[key].path} and {path}")
        found[key] = frame
    return list(found.values())


def restored(path: Path) -> tuple[np.ndarray, fits.Header]:
    """A frame's light in nanomaggies with the pipeline's sky put back, and
    its header."""
    with fits.open(path) as hdus:
        light = np.asarray(hdus[0].data, np.float32)
        calib = np.asarray(hdus[1].data, np.float32)
        table = hdus[2].data
        sky = np.asarray(table["ALLSKY"][0], np.float32)
        x = np.asarray(table["XINTERP"][0], np.float64)
        y = np.asarray(table["YINTERP"][0], np.float64)
        header = hdus[0].header.copy()
    # Bilinear on the grid, clamped at its edges.
    x = np.clip(x, 0, sky.shape[1] - 1)
    y = np.clip(y, 0, sky.shape[0] - 1)
    x0 = np.minimum(x.astype(int), sky.shape[1] - 2)
    y0 = np.minimum(y.astype(int), sky.shape[0] - 2)
    fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)
    rows = sky[:, x0] * (1 - fx) + sky[:, x0 + 1] * fx
    counts = rows[y0] * (1 - fy)[:, None] + rows[y0 + 1] * fy[:, None]
    return light + counts * calib[None, :], header


def _scan_angle(header: fits.Header) -> float:
    """The position angle (deg) of a frame's rows, as its columns run."""
    m = WCS(header).pixel_scale_matrix
    return float(np.degrees(np.arctan2(m[0, 1], m[1, 1])))


def _corners(header: fits.Header) -> np.ndarray:
    nx, ny = header["NAXIS1"], header["NAXIS2"]
    pixels = np.array(
        [[-0.5, -0.5], [nx - 0.5, -0.5], [-0.5, ny - 0.5], [nx - 0.5, ny - 0.5]]
    )
    return WCS(header).all_pix2world(pixels, 0)


def grid(
    headers: Sequence[fits.Header], ra: float, dec: float, pixel_arcsec: float
) -> tuple[WCS, tuple[int, int]]:
    """The mosaic's grid over the frames: gnomonic about (ra, dec), its y axis
    along their scans. Its WCS and shape."""
    # Axial mean. A scan's rows can run either way.
    doubled = np.radians([2 * _scan_angle(h) for h in headers])
    pa = np.radians(
        np.degrees(np.arctan2(np.sin(doubled).sum(), np.cos(doubled).sum())) / 2
    )
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, dec]
    wcs.wcs.crpix = [1.0, 1.0]
    scale = pixel_arcsec / 3600
    wcs.wcs.cd = scale * np.array([[-np.cos(pa), np.sin(pa)], [np.sin(pa), np.cos(pa)]])
    wcs.wcs.set()
    corners = np.concatenate([_corners(h) for h in headers])
    x, y = wcs.all_world2pix(corners[:, 0], corners[:, 1], 0)
    x0, y0 = int(np.floor(x.min() + 0.5)), int(np.floor(y.min() + 0.5))
    wcs.wcs.crpix = [1.0 - x0, 1.0 - y0]
    wcs.wcs.set()
    shape = (
        int(np.floor(y.max() + 0.5)) - y0 + 1,
        int(np.floor(x.max() + 0.5)) - x0 + 1,
    )
    return wcs, shape


def _on_grid(
    frame_wcs: WCS, wcs: WCS, shape: tuple[int, int]
) -> tuple[np.ndarray, np.ndarray]:
    """The grid position of each pixel of a frame, exact every COARSE pixels
    and bilinear between."""
    ny, nx = shape
    xs = np.unique(np.append(np.arange(0, nx, COARSE), nx - 1)).astype(float)
    ys = np.unique(np.append(np.arange(0, ny, COARSE), ny - 1)).astype(float)
    xx, yy = np.meshgrid(xs, ys)
    world = frame_wcs.all_pix2world(xx.ravel(), yy.ravel(), 0)
    gx, gy = wcs.all_world2pix(world[0], world[1], 0)
    rows, cols = np.arange(ny, dtype=float), np.arange(nx, dtype=float)
    return tuple(
        RectBivariateSpline(ys, xs, g.reshape(xx.shape), kx=1, ky=1)(rows, cols).astype(
            np.float32
        )
        for g in (gx, gy)
    )


@dataclass
class _Strip:
    """One scanline on the grid: the mean light of each pixel and the mean
    frame column (-1 to 1) of the pixels it took, NaN where no frame covers
    it, in a box from (y0, x0)."""

    run: int
    camcol: int
    y0: int
    x0: int
    light: np.ndarray
    column: np.ndarray


def _strip(
    scan: Sequence[Frame], wcs: WCS, shape: tuple[int, int], block: int
) -> _Strip:
    """A scanline's frames on the grid, its box aligned to blocks of `block`."""
    headers = [fits.getheader(f.path) for f in scan]
    corners = np.concatenate([_corners(h) for h in headers])
    x, y = wcs.all_world2pix(corners[:, 0], corners[:, 1], 0)
    y0 = max(int(np.floor(y.min() + 0.5)), 0) // block * block
    x0 = max(int(np.floor(x.min() + 0.5)), 0) // block * block
    y1 = -(-min(int(np.floor(y.max() + 0.5)) + 1, shape[0]) // block) * block
    x1 = -(-min(int(np.floor(x.max() + 0.5)) + 1, shape[1]) // block) * block
    size = (y1 - y0) * (x1 - x0)
    total = np.zeros(size)
    count = np.zeros(size)
    column = np.zeros(size)
    for frame in scan:
        light, header = restored(frame.path)
        gx, gy = _on_grid(WCS(header), wcs, light.shape)
        ix = np.floor(gx + 0.5).astype(np.int64) - x0
        iy = np.floor(gy + 0.5).astype(np.int64) - y0
        ok = (
            (ix >= 0) & (ix < x1 - x0) & (iy >= 0) & (iy < y1 - y0) & np.isfinite(light)
        )
        index = (iy * (x1 - x0) + ix)[ok]
        nx = light.shape[1]
        v = np.broadcast_to((np.arange(nx) - (nx - 1) / 2) / (nx / 2), light.shape)
        total += np.bincount(index, light[ok], size)
        count += np.bincount(index, minlength=size)
        column += np.bincount(index, v[ok], size)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(count > 0, total / count, np.nan).reshape(y1 - y0, x1 - x0)
        across = np.where(count > 0, column / count, np.nan).reshape(mean.shape)
    return _Strip(
        scan[0].run,
        scan[0].camcol,
        y0,
        x0,
        mean.astype(np.float32),
        across.astype(np.float32),
    )


def _blocks(plane: np.ndarray, block: int, reduce=np.nanmedian) -> np.ndarray:
    """`reduce` over blocks of `block` of a plane whose sides are whole
    blocks, NaN for a block under half covered."""
    ny, nx = plane.shape
    cells = plane.reshape(ny // block, block, nx // block, block)
    covered = np.isfinite(cells).mean(axis=(1, 3))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out = reduce(cells, axis=(1, 3))
    return np.where(covered >= 0.5, out, np.nan)


@dataclass
class _Rows:
    """Rows of the fit: per side (one, or two for an overlap), the strip, u
    and v, and the value."""

    strips: list[np.ndarray]
    u: list[np.ndarray]
    v: list[np.ndarray]
    value: np.ndarray


def _sky_rows(
    strips: Sequence[_Strip],
    wcs: WCS,
    block: int,
    ra: float,
    dec: float,
    body: tuple[float, float, float],
) -> _Rows:
    """The blocks of each scanline outside the body ellipse."""
    s, u, v, z = [], [], [], []
    for k, strip in enumerate(strips):
        light = _blocks(strip.light, block)
        column = _blocks(strip.column, block, np.nanmean)
        by, bx = np.mgrid[0 : light.shape[0], 0 : light.shape[1]]
        gy = strip.y0 + (by + 0.5) * block - 0.5
        gx = strip.x0 + (bx + 0.5) * block - 0.5
        sra, sdec = wcs.all_pix2world(gx.ravel(), gy.ravel(), 0)
        east, north = images.standard(sra, sdec, ra, dec)
        outside = images.elliptical_radius(east, north, body[1], body[2]) > body[0]
        keep = outside & np.isfinite(light.ravel()) & np.isfinite(column.ravel())
        s.append(np.full(keep.sum(), k))
        u.append(gy.ravel()[keep])
        v.append(column.ravel()[keep])
        z.append(light.ravel()[keep])
    return _Rows(
        [np.concatenate(s)], [np.concatenate(u)], [np.concatenate(v)], np.concatenate(z)
    )


def _outside(
    wcs: WCS,
    shape: tuple[int, int],
    block: int,
    ra: float,
    dec: float,
    body: tuple[float, float, float],
) -> np.ndarray:
    """Whether each grid pixel is outside the body ellipse, by its block."""
    by, bx = np.mgrid[0 : -(-shape[0] // block), 0 : -(-shape[1] // block)]
    sra, sdec = wcs.all_pix2world(
        ((bx + 0.5) * block - 0.5).ravel(), ((by + 0.5) * block - 0.5).ravel(), 0
    )
    east, north = images.standard(sra, sdec, ra, dec)
    far = images.elliptical_radius(east, north, body[1], body[2]) > body[0]
    far = far.reshape(by.shape).repeat(block, 0).repeat(block, 1)
    # The pad of the last block makes a strip's box fit past the grid's edge.
    return np.pad(far, ((0, block), (0, block)))


def _flattened(
    light: np.ndarray, column: np.ndarray, outside: np.ndarray, bins: int
) -> np.ndarray:
    """`light` less the median left over the sky in each of `bins` column
    bins. These are flat-field errors narrower than P's knots, near the
    chip's edges."""
    edges = np.linspace(-1.0, 1.0, bins + 1)
    sky = outside[: light.shape[0], : light.shape[1]] & np.isfinite(light)
    which = np.clip(np.digitize(column[sky], edges) - 1, 0, bins - 1)
    order = np.argsort(which, kind="stable")
    groups = np.split(
        light[sky][order], np.searchsorted(which[order], np.arange(1, bins))
    )
    # A bin with fewer than FLAT_MIN sky pixels takes its neighbours' median.
    ok = np.array([len(g) >= FLAT_MIN for g in groups])
    if not ok.any():
        return light
    left = np.array([np.median(g) for g, k in zip(groups, ok, strict=True) if k])
    centres = 0.5 * (edges[:-1] + edges[1:])
    return light - np.interp(np.nan_to_num(column), centres[ok], left)


def _overlap_rows(strips: Sequence[_Strip], block: int) -> _Rows:
    """The blocks where two scanlines overlap: the difference of their light."""
    sides = [[], []]
    us, vs = [[], []], [[], []]
    z = []
    for i, a in enumerate(strips):
        for j in range(i + 1, len(strips)):
            b = strips[j]
            y0, x0 = max(a.y0, b.y0), max(a.x0, b.x0)
            y1 = min(a.y0 + a.light.shape[0], b.y0 + b.light.shape[0])
            x1 = min(a.x0 + a.light.shape[1], b.x0 + b.light.shape[1])
            if y1 <= y0 or x1 <= x0:
                continue
            cut = [
                (
                    s.light[y0 - s.y0 : y1 - s.y0, x0 - s.x0 : x1 - s.x0],
                    s.column[y0 - s.y0 : y1 - s.y0, x0 - s.x0 : x1 - s.x0],
                )
                for s in (a, b)
            ]
            both = np.isfinite(cut[0][0]) & np.isfinite(cut[1][0])
            if not both.any():
                continue
            diff = _blocks(np.where(both, cut[0][0] - cut[1][0], np.nan), block)
            columns = [
                _blocks(np.where(both, c[1], np.nan), block, np.nanmean) for c in cut
            ]
            by = np.arange(diff.shape[0])[:, None] + np.zeros(diff.shape[1])
            keep = np.isfinite(diff) & np.isfinite(columns[0]) & np.isfinite(columns[1])
            gy = (y0 + (by + 0.5) * block - 0.5)[keep]
            for side, k in enumerate((i, j)):
                sides[side].append(np.full(keep.sum(), k))
                us[side].append(gy)
                vs[side].append(columns[side][keep])
            z.append(diff[keep])
    if not z:
        empty = np.zeros(0)
        return _Rows([empty.astype(int)] * 2, [empty] * 2, [empty] * 2, empty)
    return _Rows(
        [np.concatenate(x) for x in sides],
        [np.concatenate(x) for x in us],
        [np.concatenate(x) for x in vs],
        np.concatenate(z),
    )


class _Model:
    """The sky model's unknowns: per scanline P at each column knot, A and B
    at each knot along the scan; per run T at each knot."""

    def __init__(
        self, strips: Sequence[_Strip], knots: np.ndarray, columns: int
    ) -> None:
        self.knots = knots
        self.columns = np.linspace(-1.0, 1.0, columns)
        n = len(knots)
        self.runs = sorted({s.run for s in strips})
        self.run_of = np.array([self.runs.index(s.run) for s in strips])
        self.per_strip = columns + 2 * n
        self.t0 = len(strips) * self.per_strip
        self.size = self.t0 + len(self.runs) * n

    @staticmethod
    def _hat(knots: np.ndarray, at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The knot left of each point and the point's share of the next one."""
        step = knots[1] - knots[0]
        t = np.clip((at - knots[0]) / step, 0, len(knots) - 1)
        j = np.minimum(t.astype(int), len(knots) - 2)
        return j, t - j

    def terms(
        self, strip: np.ndarray, u: np.ndarray, v: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The columns and weights of each row's model, (rows, 8)."""
        n = len(self.knots)
        j, f = self._hat(self.knots, u)
        i, g = self._hat(self.columns, v)
        base = strip * self.per_strip
        a = base + len(self.columns)
        t = self.t0 + self.run_of[strip] * n
        cols = np.stack(
            [
                base + i,
                base + i + 1,
                t + j,
                t + j + 1,
                a + j,
                a + j + 1,
                a + n + j,
                a + n + j + 1,
            ],
            -1,
        )
        weights = np.stack([1 - g, g, 1 - f, f, 1 - f, f, v * (1 - f), v * f], -1)
        return cols, weights

    def evaluate(
        self, x: np.ndarray, strip: int, rows: np.ndarray, v: np.ndarray
    ) -> np.ndarray:
        """The sky of scanline `strip` on grid rows `rows` (u) at frame
        columns `v` (rows × pixels)."""
        n, m = len(self.knots), len(self.columns)
        base = strip * self.per_strip
        a = x[base + m : base + m + n]
        b = x[base + m + n : base + m + 2 * n]
        t0 = self.t0 + self.run_of[strip] * n
        t = x[t0 : t0 + n]
        level = np.interp(rows, self.knots, t + a)
        slope = np.interp(rows, self.knots, b)
        return np.interp(v, self.columns, x[base : base + m]) + (
            level[:, None] + v * slope[:, None]
        )

    def penalties(
        self, n_strips: int, sigma: float, level: float
    ) -> scipy.sparse.csr_matrix:
        """The priors (module docstring) as rows against blocks of noise `sigma`
        and a sky of `level`. T's scale is the level itself. It only sets
        T's mean, because P holds the level."""
        n = len(self.knots)
        smooth = sigma / (CURVE * level)
        # (first unknown, count, prior weight): P holds the level, so no prior.
        m = len(self.columns)
        blocks = []
        for k in range(n_strips):
            blocks.append((k * self.per_strip, m, 0.0))
            for start in (k * self.per_strip + m, k * self.per_strip + m + n):
                blocks.append((start, n, sigma / (STRAY * level)))
        for r in range(len(self.runs)):
            blocks.append((self.t0 + r * n, n, sigma / level))
        rows, cols, vals = [], [], []
        row = 0
        for start, count, weight in blocks:
            for j in range(count if weight else 0):
                rows.append(row)
                cols.append(start + j)
                vals.append(weight)
                row += 1
            for j in range(1, count - 1):
                rows += [row] * 3
                cols += [start + j - 1, start + j, start + j + 1]
                vals += [smooth, -2 * smooth, smooth]
                row += 1
        return scipy.sparse.csr_matrix((vals, (rows, cols)), shape=(row, self.size))

    def design(self, rows: _Rows) -> scipy.sparse.csr_matrix:
        """One line per row: the first side's model minus the second's."""
        parts = []
        for side, sign in zip(range(len(rows.strips)), (1.0, -1.0), strict=False):
            cols, weights = self.terms(rows.strips[side], rows.u[side], rows.v[side])
            lines = np.repeat(np.arange(len(rows.value)), cols.shape[1])
            parts.append(
                scipy.sparse.csr_matrix(
                    (sign * weights.ravel(), (lines, cols.ravel())),
                    shape=(len(rows.value), self.size),
                )
            )
        return sum(parts[1:], parts[0])


@dataclass(frozen=True)
class Fit:
    """The fitted sky: the model's values, the robust residuals (σ) of the
    sky blocks and of the overlaps, in nanomaggies per native pixel, and the
    counts of the blocks that the last solve read."""

    x: np.ndarray
    sky_rms: float
    overlap_rms: float
    sky_rows: int
    overlap_rows: int


def _robust(r: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(r - np.median(r)))) if r.size else 0.0


def fit_sky(strips: Sequence[_Strip], model: _Model, sky: _Rows, overlap: _Rows) -> Fit:
    """Least squares over the sky and overlap blocks, clipped (module docstring)."""
    a_sky, a_over = model.design(sky), model.design(overlap)
    level = float(np.median(sky.value))
    # The first round's σ: the blocks about each scanline's median.
    first = sky.strips[0]
    medians = np.array(
        [
            np.median(sky.value[first == k]) if (first == k).any() else 0.0
            for k in range(len(strips))
        ]
    )
    s_sky = _robust(sky.value - medians[first])
    keep_sky = np.ones(len(sky.value), bool)
    keep_over = np.ones(len(overlap.value), bool)
    for _ in range(CLIP_ROUNDS + 1):
        penalty = model.penalties(len(strips), max(s_sky, 1e-9 * level), level)
        a = scipy.sparse.vstack([a_sky[keep_sky], a_over[keep_over], penalty]).tocsr()
        b = np.concatenate(
            [sky.value[keep_sky], overlap.value[keep_over], np.zeros(penalty.shape[0])]
        )
        normal = (a.T @ a).toarray()
        # A scanline with no rows leaves its P, A and B free.
        normal[np.diag_indices_from(normal)] += 1e-9
        x = linalg.solve(normal, a.T @ b, assume_a="pos")
        used = int(keep_sky.sum()), int(keep_over.sum())
        r_sky = sky.value - a_sky @ x
        r_over = overlap.value - a_over @ x
        s_sky, s_over = _robust(r_sky[keep_sky]), _robust(r_over[keep_over])
        keep_sky = np.abs(r_sky) <= CLIP * max(s_sky, 1e-12)
        keep_over = np.abs(r_over) <= CLIP * max(s_over, 1e-12)
    return Fit(x, s_sky, s_over, *used)


def mosaic(
    root: Path,
    ra: float,
    dec: float,
    bin_pixels: int,
    body: tuple[float, float, float],
    out: Path,
) -> dict[str, Path]:
    """The field's g and r FITS under `out`, by band, from the frames under
    `root`, unless `out` holds them for these inputs. `body` is the galaxy's
    ellipse (semi-major axis in arcsec, axis ratio, position angle), whose
    blocks are never sky."""
    found = frames(root)
    if not found:
        raise ValueError(f"no SDSS frames under {root}")
    names = sorted(str(f.path.relative_to(root)) for f in found)
    key = hashlib.sha256(
        json.dumps(
            [
                ra,
                dec,
                bin_pixels,
                list(body),
                names,
                SAMPLE_ARCSEC,
                KNOT_ARCSEC,
                COLUMN_KNOTS,
                STRAY,
                CURVE,
                CLIP,
                CLIP_ROUNDS,
                FLAT_PIXELS,
                FLAT_MIN,
                COARSE,
                ZERO_POINT,
                BANDS,
            ]
        ).encode()
    ).hexdigest()[:16]
    paths = {band: out / f"{band}.fits" for band in BANDS}
    if all(
        path.exists() and fits.getheader(path).get("MOSAIC") == key
        for path in paths.values()
    ):
        return paths
    headers = [fits.getheader(f.path) for f in found if f.band == "r"]
    native = float(np.mean(proj_plane_pixel_scales(WCS(headers[0])))) * 3600
    pixel = native * bin_pixels
    wcs, shape = grid(headers, ra, dec, pixel)
    block = max(1, round(SAMPLE_ARCSEC / pixel))
    step = KNOT_ARCSEC / pixel
    knots = np.arange(0.0, shape[0] - 1 + step, step)
    across = headers[0]["NAXIS1"] * native / (block * pixel)
    columns = int(np.clip(across // 2 + 1, 2, COLUMN_KNOTS))
    out.mkdir(parents=True, exist_ok=True)
    for band in BANDS:
        scans: dict[tuple[int, int], list[Frame]] = {}
        for f in found:
            if f.band == band:
                scans.setdefault((f.run, f.camcol), []).append(f)
        strips = []
        for scan_key in sorted(scans):
            strips.append(
                _strip(
                    sorted(scans[scan_key], key=lambda f: f.field), wcs, shape, block
                )
            )
            logger.info("%s %s: scanline %d-%d placed", out.name, band, *scan_key)
        model = _Model(strips, knots, columns)
        fit = fit_sky(
            strips,
            model,
            _sky_rows(strips, wcs, block, ra, dec, body),
            _overlap_rows(strips, block),
        )
        logger.info(
            "%s %s: sky σ %.5f over %d blocks, overlap σ %.5f over %d (nanomaggies per pixel)",
            out.name,
            band,
            fit.sky_rms,
            fit.sky_rows,
            fit.overlap_rms,
            fit.overlap_rows,
        )
        total = np.zeros(shape)
        count = np.zeros(shape, np.int32)
        outside = _outside(wcs, shape, block, ra, dec, body)
        for k, strip in enumerate(strips):
            ny, nx = strip.light.shape
            rows = np.arange(strip.y0, strip.y0 + ny, dtype=float)
            sky = model.evaluate(fit.x, k, rows, np.nan_to_num(strip.column))
            light = _flattened(
                strip.light - sky,
                strip.column,
                outside[strip.y0 : strip.y0 + ny, strip.x0 : strip.x0 + nx],
                round(headers[0]["NAXIS1"] / FLAT_PIXELS),
            )
            ok = np.isfinite(light)
            box = (slice(strip.y0, strip.y0 + ny), slice(strip.x0, strip.x0 + nx))
            # A strip's box may pass the grid's edge by part of a block.
            ok = ok[: shape[0] - strip.y0, : shape[1] - strip.x0]
            light = light[: shape[0] - strip.y0, : shape[1] - strip.x0]
            total[box][ok] += light[ok]
            count[box][ok] += 1
        with np.errstate(invalid="ignore", divide="ignore"):
            flux = np.where(count > 0, total / count * bin_pixels**2, np.nan).astype(
                np.float32
            )
        header = wcs.to_header()
        header["BUNIT"] = "nanomaggy"
        header["MAGZERO"] = ZERO_POINT
        header["MOSAIC"] = key
        header["SKYRMS"] = fit.sky_rms
        header["OVERRMS"] = fit.overlap_rms
        partial = paths[band].with_name(f"{band}.fits.part")
        fits.PrimaryHDU(flux, header).writeto(partial, overwrite=True)
        partial.replace(paths[band])
    return paths
