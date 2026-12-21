"""Build one Earth cloud mask from geostationary infrared and polar passes.

Between the poles, the opacity comes from how much brighter (colder) the
infrared picture is than the same place and hour without cloud. Towards the
poles it comes from the cloud optical depth that the VIIRS passes measure.

The polar data lies on one azimuthal equidistant grid per pole, ``GRID`` cells
wide (1.5 km) and ``REACH_DEG`` from the pole to its edge. Column grows with
``sin(lon)``, row with ``cos(lon)``.

The mask comes out as a global map, and as one cap per pole on the stereographic
grid of the tile pyramids (docs/export-format/tiles.md), one level finer: the
cells of the polar grid are smaller than the pixels of the map.
"""

import logging
import math
import os
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache, partial
from pathlib import Path
from typing import Self

import numpy as np
import tifffile
from pyproj import Transformer
from scipy import ndimage

logger = logging.getLogger(__name__)

# Part of the cache token of the cloud tiles. When the mask changes, compose the
# stored slots again and raise it.
RECIPE = 1
WIDTH, HEIGHT = 16384, 8192
CAP_SIZE = 8192
GRID = 4608
REACH_DEG = 32.0
CELL_KM = 2 * REACH_DEG * 111.2 / GRID

# Values of a reduced granule: opacity in 1/OPAQUE, or one of these two.
OPAQUE = 200
NO_DEPTH = 254  # cloud without an optical depth
UNSEEN = 255

INFRARED_BLANK = 255
# Infrared levels over the clear sky: where cloud starts, and the opaque end.
_SEA_MARGIN = 3.0
# Ground temperature changes from day to day, so on land cloud starts at this
# many times the usual change, up to a limit that cloudy places reach.
_LAND_SPREAD = 1.5
_LAND_MARGIN_MAX = 16.0
_CLEAR_KNEE = 6.0
_CLEAR_SPAN = 105.0
_CLEAR_GAMMA = 0.7
CLEAR_PERCENTILE = 10

_POLAR_FADE_LAT = (60.0, 68.0)
_FEATHER_KM = 150.0
# The blank polar end of the infrared picture is measured on blocks of pixels.
_INFRARED_BLOCK = 4
_INFRARED_FEATHER_BLOCKS = 12
# The coldest cloud tops have the level of a blank too, in smaller areas.
_BLANK_BLOCKS = 2000
_ROWS = 256
_WORKERS = min(4, os.cpu_count() or 1)
# Coverage distances are measured on blocks this many cells wide.
_BLOCK = 8
_BLUR_BLOCK = 4
# Cells around a pass that its blurs reach.
_MARGIN = 96
# Passes are kept in 16 bits.
_OPACITY_STEPS = 60000
_CLOUD = 65534  # without a depth, apart from the specks that are filled in
_NOTHING = 65535
_DETAIL_STEPS = 30000
_NO_DETAIL = 32767
_PASS_GAP = timedelta(minutes=20)
_ICE = (0.15, 0.6)
_ICE_STEP = 4
_ICE_DETAIL_KM = 33.0
_ICE_SPAN = timedelta(hours=3)
_ICE_PASSES = 3
# Cloud without a depth takes the mean of the cloud around it, within this reach.
_DEPTH_FILL_CELLS = 25.0
# What is left of such cloud, as opaque as the mean of cloud with a depth.
_NO_DEPTH_OPACITY = 0.27
# The slanted view smears the infrared picture beyond these latitudes.
_INFRARED_FADE_LAT = (70.0, 76.0)
_FULL_COVERAGE = 0.99
# The optical depth has speckle of single cells.
_SOFTEN_CELLS = 0.7


def _smoothstep(value: np.ndarray, low: float, high: float) -> np.ndarray:
    t = ((value - low) / (high - low)).clip(0, 1)
    return (t * t * (3 - 2 * t)).astype(np.float32)


def day_opacity(depth: np.ndarray) -> np.ndarray:
    """Two-stream albedo of a cloud of optical ``depth``, with asymmetry 0.85."""
    return 0.15 * depth / (2 + 0.15 * depth)


def night_opacity(depth: np.ndarray) -> np.ndarray:
    """The night retrieval is thermal and saturates at a depth of a few units."""
    return 1 - np.exp(-0.35 * depth)


def match_infrared[T: (float, np.ndarray)](opacity: T) -> T:
    """Polar opacity on the brightness of the infrared one.

    Fitted by rank at 58 to 70° of latitude, where both saw the same place
    within 45 minutes, in June and December. Only the averages match: one
    measures how thick a cloud is and the other how cold its top is.
    """
    return 0.62 * opacity**1.5


def grid_position(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fractional row and column on the grid of the pole nearest to ``lat``."""
    radius = (90 - np.abs(lat)) / REACH_DEG
    angle = np.radians(lon)
    return (
        (radius * np.cos(angle) + 1) / 2 * GRID - 0.5,
        (radius * np.sin(angle) + 1) / 2 * GRID - 0.5,
    )


@dataclass(frozen=True)
class Granule:
    """Part of a polar pass, as a window of the pole's grid."""

    satellite: str
    start: datetime
    row: int
    col: int
    # The cells, read when the pass is first used.
    read: Callable[[], np.ndarray]


def reduce_granule(
    mask: np.ndarray,
    lat: np.ndarray,
    lon: np.ndarray,
    day_depth: np.ndarray | None,
    night_depth: np.ndarray | None,
) -> tuple[int, int, np.ndarray] | None:
    """Average a granule's pixels on the polar grid: row, column and cells.

    ``mask`` is the VIIRS cloud mask, 0 to 3 from clear to cloudy, negative
    where nothing was seen. None where the granule misses the grid.
    """
    seen = (mask >= 0) & (np.abs(lat) <= 90) & (np.abs(lon) <= 180)
    seen &= 90 - np.abs(lat) < REACH_DEG
    if not seen.any():
        return None
    cloudy = mask[seen] >= 2
    opacity = np.where(cloudy, np.nan, 0.0)
    for depth, curve in ((day_depth, day_opacity), (night_depth, night_opacity)):
        if depth is not None:
            values = depth[seen]
            use = np.isnan(opacity) & (values >= 0)
            opacity[use] = curve(values[use])
    rows, cols = (
        np.rint(p).astype(np.int32).clip(0, GRID - 1)
        for p in grid_position(lat[seen], lon[seen])
    )
    top, left = int(rows.min()), int(cols.min())
    shape = (int(rows.max()) - top + 1, int(cols.max()) - left + 1)
    index = (rows - top) * shape[1] + cols - left
    size = shape[0] * shape[1]
    known = np.isfinite(opacity)
    count = np.bincount(index, minlength=size)
    measured = np.bincount(index[known], minlength=size)
    total = np.bincount(index[known], opacity[known], minlength=size)
    cells = np.full(size, UNSEEN, dtype=np.uint8)
    cells[count > 0] = NO_DEPTH
    use = measured * 2 >= np.maximum(count, 1)
    cells[use] = np.rint(total[use] / measured[use] * OPAQUE)
    return top, left, cells.reshape(shape)


def _block_mean(layer: np.ndarray, size: int) -> np.ndarray:
    rows, cols = layer.shape
    blocks = layer.reshape(rows // size, size, cols // size, size)
    return blocks.mean(axis=(1, 3), dtype=np.float32)


def _between(count: int, factor: int, span: tuple[int, int]) -> tuple[np.ndarray, ...]:
    """Neighbours and share of the samples in ``span``, on an axis of ``count``
    values that is enlarged by ``factor``."""
    at = (np.arange(*span) + 0.5) / factor - 0.5
    low = np.floor(at).astype(np.intp)
    share = (at - low).astype(np.float32)
    return low.clip(0, count - 1), (low + 1).clip(0, count - 1), share


def _enlarge_window(
    small: np.ndarray,
    factor: int,
    rows: tuple[int, int] | None = None,
    cols: tuple[int, int] | None = None,
) -> np.ndarray:
    """``rows`` and ``cols`` of ``small`` enlarged by ``factor``, bilinear."""
    height, width = small.shape
    low, high, share = _between(width, factor, cols or (0, width * factor))
    wide = small[:, low] * (1 - share) + small[:, high] * share
    low, high, share = _between(height, factor, rows or (0, height * factor))
    share = share[:, None]
    return wide[low] * (1 - share) + wide[high] * share


def _enlarged_at(
    small: np.ndarray, factor: int, rows: np.ndarray, cols: np.ndarray
) -> np.ndarray:
    """Single cells of ``small`` enlarged by ``factor``."""
    height, width = small.shape
    top, below, down = (a[rows] for a in _between(height, factor, (0, height * factor)))
    left, after, right = (a[cols] for a in _between(width, factor, (0, width * factor)))
    return (small[top, left] * (1 - right) + small[top, after] * right) * (1 - down) + (
        small[below, left] * (1 - right) + small[below, after] * right
    ) * down


def _blurred_blocks(layer: np.ndarray, sigma: float) -> np.ndarray:
    """``layer`` blurred over ``sigma`` cells, on blocks of ``_BLUR_BLOCK``."""
    return ndimage.gaussian_filter(
        _block_mean(layer, _BLUR_BLOCK), sigma / _BLUR_BLOCK, truncate=3
    )


def _ratio(total: np.ndarray, weight: np.ndarray) -> np.ndarray:
    out = np.full(weight.shape, np.nan, dtype=np.float32)
    return np.divide(total, weight, out=out, where=weight > 1e-3)


@lru_cache(maxsize=1)
def _outside(size: int) -> np.ndarray:
    """The corners of the polar grid, which no pass fills."""
    axis = (np.arange(size) + 0.5) / size * 2 - 1
    return np.hypot(axis[:, None], axis[None, :]) >= 1


@dataclass
class _Pass:
    """One satellite's crossing of a pole, in a window of the grid."""

    start: datetime
    rows: tuple[int, int]
    cols: tuple[int, int]
    # In 1/_OPACITY_STEPS, or one of the codes _CLOUD and _NOTHING.
    opacity: np.ndarray
    # Opacity over its smooth surroundings in 1/_DETAIL_STEPS, or _NO_DETAIL.
    detail: np.ndarray
    # 0 at the edge to 1 at _FEATHER_KM inside it, on blocks of the whole grid,
    # for the cells with an opacity and for all the seen ones.
    fade: np.ndarray
    fade_seen: np.ndarray


def _edge_fade(
    known: np.ndarray, rows: tuple[int, int], cols: tuple[int, int]
) -> np.ndarray:
    outside = _outside(GRID)
    blocks = _block_mean(outside, _BLOCK)
    blocks[
        rows[0] // _BLOCK : rows[1] // _BLOCK, cols[0] // _BLOCK : cols[1] // _BLOCK
    ] = _block_mean(known | outside[slice(*rows), slice(*cols)], _BLOCK)
    inside = np.pad(blocks > 0.5, 1, constant_values=True)
    if inside.all():
        return np.ones(blocks.shape, dtype=np.float32)
    distance = ndimage.distance_transform_edt(inside)[1:-1, 1:-1]
    return _smoothstep(distance * _BLOCK * CELL_KM, 0, _FEATHER_KM)


def _fill_holes(values: np.ndarray, known: np.ndarray, no_depth: np.ndarray) -> None:
    """Scan lines spread apart at the swath edge and leave empty cells."""
    for _ in range(2):
        around = known.view(np.uint8)
        for axis in (0, 1):
            around = ndimage.correlate1d(around, np.ones(3, dtype=np.uint8), axis)
        rows, cols = np.nonzero(~known & ~no_depth & (around >= 3))
        total = np.zeros(len(rows), dtype=np.float32)
        for down in (-1, 0, 1):
            for right in (-1, 0, 1):
                total += values[
                    (rows + down).clip(0, values.shape[0] - 1),
                    (cols + right).clip(0, values.shape[1] - 1),
                ]
        values[rows, cols] = total / around[rows, cols]
        known[rows, cols] = True


def _prepare(granules: Sequence[Granule]) -> _Pass:
    """Merge a crossing's granules and do all the work no slot changes."""

    def bounds(first: int, last: int) -> tuple[int, int]:
        return (
            max(0, (first - _MARGIN) // _BLOCK * _BLOCK),
            min(GRID, -(-(last + _MARGIN) // _BLOCK) * _BLOCK),
        )

    windows = [(g.row, g.col, g.read()) for g in granules]
    rows = bounds(
        min(r for r, _, _ in windows), max(r + w.shape[0] for r, _, w in windows)
    )
    cols = bounds(
        min(c for _, c, _ in windows), max(c + w.shape[1] for _, c, w in windows)
    )
    cells = np.full((rows[1] - rows[0], cols[1] - cols[0]), UNSEEN, dtype=np.uint8)
    for row, col, window in windows:
        top, left = row - rows[0], col - cols[0]
        np.copyto(
            cells[top : top + window.shape[0], left : left + window.shape[1]],
            window,
            where=window != UNSEEN,
        )

    known, no_depth = cells <= OPAQUE, cells == NO_DEPTH
    # 0 where nothing is known.
    values = np.where(known, cells, 0) / np.float32(OPAQUE)
    down, right = np.nonzero(no_depth)
    if len(down):
        near = _enlarged_at(
            _blurred_blocks(values > 0, _DEPTH_FILL_CELLS), _BLUR_BLOCK, down, right
        )
        total = _enlarged_at(
            _blurred_blocks(values, _DEPTH_FILL_CELLS), _BLUR_BLOCK, down, right
        )
        speck = near > 0.05
        down, right = down[speck], right[speck]
        values[down, right] = total[speck] / near[speck]
        known[down, right], no_depth[down, right] = True, False
    _fill_holes(values, known, no_depth)

    sigma = _ICE_DETAIL_KM / CELL_KM
    weight, total = _blurred_blocks(known, sigma), _blurred_blocks(values, sigma)
    detail = np.full(values.shape, _NO_DETAIL, dtype=np.int16)
    opacity = np.full(values.shape, _NOTHING, dtype=np.uint16)
    for first in range(0, len(values), _ROWS):
        span = first, min(first + _ROWS, len(values))
        band = slice(*span)
        smooth = _ratio(
            _enlarge_window(total, _BLUR_BLOCK, span),
            _enlarge_window(weight, _BLUR_BLOCK, span),
        )
        np.copyto(
            detail[band],
            np.rint((values[band] - smooth) * _DETAIL_STEPS),
            where=known[band] & np.isfinite(smooth),
            casting="unsafe",
        )
        np.copyto(
            opacity[band],
            np.rint(values[band] * _OPACITY_STEPS),
            where=known[band],
            casting="unsafe",
        )
    opacity[no_depth] = _CLOUD
    return _Pass(
        granules[len(granules) // 2].start,
        rows,
        cols,
        opacity,
        detail,
        _edge_fade(known, rows, cols),
        _edge_fade(known | no_depth, rows, cols),
    )


def _passes(granules: Sequence[Granule]) -> list[list[Granule]]:
    """The granules of each crossing, in time order."""
    groups: list[list[Granule]] = []
    for granule in sorted(granules, key=lambda g: (g.satellite, g.start)):
        last = groups[-1][-1] if groups else None
        if (
            last is not None
            and last.satellite == granule.satellite
            and granule.start - last.start < _PASS_GAP
        ):
            groups[-1].append(granule)
        else:
            groups.append([granule])
    return groups


@lru_cache(maxsize=2)
def _ice_coordinates(epsg: int) -> tuple[np.ndarray, np.ndarray]:
    """Projected metres of every ``_ICE_STEP``-th cell of the pole's grid."""
    axis = ((np.arange(0, GRID, _ICE_STEP) + _ICE_STEP / 2) / GRID * 2 - 1) * REACH_DEG
    down, right = np.meshgrid(axis, axis, indexing="ij")
    lat = 90 - np.hypot(down, right)
    lon = np.degrees(np.arctan2(right, down))
    sign = 1 if epsg == 3413 else -1
    return Transformer.from_crs(4326, epsg, always_xy=True).transform(lon, sign * lat)


def ice_weight(path: Path) -> np.ndarray:
    """0 to 1 on the polar grid from a Bremen sea-ice concentration file."""
    with tifffile.TiffFile(path) as tif:
        page = tif.pages.first
        geo = page.geotiff_tags
        percent = page.asarray()
    if geo is None:
        raise ValueError(f"{path} lacks GeoTIFF coordinates")
    dx, dy, _ = geo["ModelPixelScale"]
    _, _, _, west, north, _ = geo["ModelTiepoint"]
    x, y = _ice_coordinates(int(geo["ProjectedCSTypeGeoKey"]))
    ice = np.where(percent <= 100, percent / np.float32(100), 0)
    # Floes drift, and an ice shelf ends a little beside the mapped coast.
    ice = ndimage.maximum_filter(ice, 5)
    coarse = ndimage.map_coordinates(
        ice, [(north - y) / dy - 0.5, (x - west) / dx - 0.5], order=1
    )
    return _smoothstep(_enlarge_window(coarse, _ICE_STEP), *_ICE)


def _still_detail(near: Sequence[_Pass], weight: np.ndarray) -> np.ndarray | None:
    """Over sea ice, the detail that stays in place between passes.

    The optical depth over floes and shelf edges includes their own
    brightness. They stand still for hours and clouds do not.
    """
    rows, cols = np.nonzero(weight > 0)
    if not len(rows) or len(near) < _ICE_PASSES:
        return None
    stack = np.full((len(rows), len(near)), _NO_DETAIL, dtype=np.int16)
    for number, item in enumerate(near):
        here = (rows >= item.rows[0]) & (rows < item.rows[1])
        here &= (cols >= item.cols[0]) & (cols < item.cols[1])
        stack[here, number] = item.detail[
            rows[here] - item.rows[0], cols[here] - item.cols[0]
        ]
    count = (stack != _NO_DETAIL).sum(axis=1)
    enough = count >= _ICE_PASSES
    rows, cols, count = rows[enough], cols[enough], count[enough]
    stack = np.sort(stack[enough], axis=1)  # _NO_DETAIL sorts last
    line = np.arange(len(rows))
    twice = stack[line, (count - 1) // 2].astype(np.float32) + stack[line, count // 2]
    still = np.zeros(weight.shape, dtype=np.float32)
    still[rows, cols] = twice / (2 * _DETAIL_STEPS) * weight[rows, cols]
    return still


@dataclass
class PolarMosaic:
    # Opacity times coverage, and coverage, so both can be resampled.
    opacity: np.ndarray
    coverage: np.ndarray
    # The same with cloud known only from the mask, at one opacity.
    any_opacity: np.ndarray
    any_coverage: np.ndarray


class PolarMosaics:
    """One pole's mosaics. Prepared passes are kept for the next slot, which
    shares most of them."""

    def __init__(self) -> None:
        self._ready: dict[tuple, _Pass] = {}

    def compose(
        self, granules: Sequence[Granule], moment: datetime, ice: np.ndarray | None
    ) -> PolarMosaic:
        """Lay the passes under each other, the nearest in time on top."""
        groups = {(g[0].satellite, *(i.start for i in g)): g for g in _passes(granules)}
        with ThreadPoolExecutor(_WORKERS) as pool:
            new = [key for key in groups if key not in self._ready]
            prepared = pool.map(_prepare, [groups[key] for key in new])
            self._ready = {k: v for k, v in self._ready.items() if k in groups}
            self._ready.update(zip(new, prepared, strict=True))
            return self._lay(moment, ice, pool)

    def _lay(
        self, moment: datetime, ice: np.ndarray | None, pool: ThreadPoolExecutor
    ) -> PolarMosaic:
        passes = sorted(self._ready.values(), key=lambda p: abs(p.start - moment))
        near = [p for p in passes if abs(p.start - moment) <= _ICE_SPAN]
        still = None if ice is None else _still_detail(near, ice)
        mosaic = PolarMosaic(
            *(np.zeros((GRID, GRID), dtype=np.float32) for _ in range(4))
        )

        def lay(item: _Pass, top: int) -> None:
            stored = item.opacity[top : top + _ROWS]
            span = item.rows[0] + top, item.rows[0] + top + len(stored)
            at = slice(*span), slice(*item.cols)
            known, cloud = stored <= _OPACITY_STEPS, stored == _CLOUD
            value = np.where(known, stored, 0) / np.float32(_OPACITY_STEPS)
            if still is not None:
                value = np.where(value > 0, (value - still[at]).clip(0, 1), 0)
            value = match_infrared(value)
            for opacity, coverage, fade, seen, layer in (
                (mosaic.opacity, mosaic.coverage, item.fade, known, value),
                (
                    mosaic.any_opacity,
                    mosaic.any_coverage,
                    item.fade_seen,
                    known | cloud,
                    np.where(cloud, np.float32(_NO_DEPTH_OPACITY), value),
                ),
            ):
                alpha = _enlarge_window(fade, _BLOCK, span, item.cols) * seen
                alpha *= 1 - coverage[at]
                opacity[at] += alpha * layer
                coverage[at] += alpha

        for item in passes:
            if ((mosaic.any_coverage > _FULL_COVERAGE) | _outside(GRID)).all():
                break
            for _ in pool.map(partial(lay, item), range(0, len(item.opacity), _ROWS)):
                pass
        return PolarMosaic(
            *pool.map(
                partial(ndimage.gaussian_filter, sigma=_SOFTEN_CELLS),
                (
                    mosaic.opacity,
                    mosaic.coverage,
                    mosaic.any_opacity,
                    mosaic.any_coverage,
                ),
            )
        )


@dataclass
class Infrared:
    """Opacity times validity, and validity, of the infrared picture."""

    opacity: np.ndarray
    valid: np.ndarray

    @property
    def blank(self) -> float:
        """The blank share of the map up to 60° of latitude."""
        return blank_share(self.valid)

    def fill(self, other: Self) -> None:
        """Show ``other`` where this picture is blank."""

        def work(rows: slice) -> None:
            share = 1 - self.valid[rows]
            self.opacity[rows] += share * other.opacity[rows]
            self.valid[rows] += share * other.valid[rows]

        _by_rows(HEIGHT, work)


def blank_share(valid: np.ndarray) -> float:
    """The blank share of a full-size validity map up to 60° of latitude."""
    return 1 - float(valid[HEIGHT // 6 : -HEIGHT // 6].mean())


def _by_rows(height: int, work: Callable[[slice], None]) -> None:
    with ThreadPoolExecutor(_WORKERS) as pool:
        bands = (slice(y, min(y + _ROWS, height)) for y in range(0, height, _ROWS))
        for _ in pool.map(work, bands):
            pass


def _enlarge(small: np.ndarray, rows: slice) -> np.ndarray:
    """``rows`` of a global map at full size, bilinear across the date line."""
    scale = HEIGHT / small.shape[0]
    down = ((np.arange(rows.start, rows.stop) + 0.5) / scale - 0.5).clip(
        0, small.shape[0] - 1
    )
    right = (np.arange(WIDTH) + 0.5) / scale - 0.5
    top, left = np.floor(down).astype(int), np.floor(right).astype(int)
    below = np.minimum(top + 1, small.shape[0] - 1)
    share = (down - top).astype(np.float32)[:, None]
    band = small[top] * (1 - share) + small[below] * share
    share = (right - left).astype(np.float32)
    wide = small.shape[1]
    return band[:, left % wide] * (1 - share) + band[:, (left + 1) % wide] * share


def infrared_reach(image: np.ndarray) -> np.ndarray:
    """0 to 1 on blocks of ``_INFRARED_BLOCK`` pixels: 0 in the blank areas of
    a full-size infrared ``image``."""
    size, feather = _INFRARED_BLOCK, _INFRARED_FEATHER_BLOCKS
    blocks = image.reshape(HEIGHT // size, size, WIDTH // size, size)
    areas, _ = ndimage.label(blocks.min(axis=(1, 3)) == INFRARED_BLANK)
    blank = np.bincount(areas.ravel()) >= _BLANK_BLOCKS
    blank[0] = False
    inside = np.pad(~blank[areas], feather, mode="wrap")
    inside[:feather] = inside[-feather:] = False
    distance = ndimage.distance_transform_edt(inside)[
        feather:-feather, feather:-feather
    ]
    # The blocks beside a blank area can be blank in part.
    return _smoothstep(distance, 1, feather)


def infrared_opacity(
    image: np.ndarray, clear: Sequence[np.ndarray], land: np.ndarray
) -> Infrared:
    """The opacity of a full-size infrared ``image``.

    ``clear`` holds the same hour of the days before, at any one smaller size.
    Its low percentile is the ground or sea without cloud. ``land`` is the
    share of land, 0 to 1, at that size.
    """
    ground, usual = np.percentile(np.stack(clear), (CLEAR_PERCENTILE, 50), axis=0)
    change = (_LAND_SPREAD * (usual - ground)).clip(_SEA_MARGIN, _LAND_MARGIN_MAX)
    margin = _SEA_MARGIN + land * (change - _SEA_MARGIN)
    floor = (ground + margin).astype(np.float32)
    reach = infrared_reach(image)

    result = Infrared(*(np.empty((HEIGHT, WIDTH), dtype=np.float32) for _ in range(2)))

    def work(rows: slice) -> None:
        level = image[rows]
        excess = (level - _enlarge(floor, rows)).clip(0)
        opacity = (excess / _CLEAR_SPAN).clip(0, 1) ** _CLEAR_GAMMA
        valid = _enlarge(reach, rows)
        result.opacity[rows] = opacity * _smoothstep(excess, 0, _CLEAR_KNEE) * valid
        result.valid[rows] = valid

    _by_rows(HEIGHT, work)
    return result


def _blend(
    infrared: np.ndarray,
    valid: np.ndarray,
    mosaic: PolarMosaic,
    lat: np.ndarray,
    lon: np.ndarray,
) -> np.ndarray:
    """Infrared and polar opacity at points of the mosaic's hemisphere.

    ``infrared`` is the opacity times ``valid``. Both are at the points.
    """
    height = np.abs(lat)
    result = infrared.copy()
    polar = height > _POLAR_FADE_LAT[0]
    if not polar.any():
        return result
    height, infrared, valid = height[polar], infrared[polar], valid[polar]
    where = grid_position(lat[polar], lon[polar])
    opacity, coverage, any_opacity, any_coverage = (
        ndimage.map_coordinates(layer, where, order=1, mode="nearest")
        for layer in (
            mosaic.opacity,
            mosaic.coverage,
            mosaic.any_opacity,
            mosaic.any_coverage,
        )
    )
    fade = _smoothstep(height, *_POLAR_FADE_LAT)
    keep = 1 - _smoothstep(height, *_INFRARED_FADE_LAT)
    # Where no pass reached, the infrared picture stays, smeared or not.
    share = np.maximum(valid * keep, valid * (1 - any_coverage))
    own = infrared / np.maximum(valid, 1e-3)
    under = share * own + (1 - share) * any_opacity
    result[polar] = opacity * fade + under * (1 - coverage * fade)
    return result


def _as_bytes(opacity: np.ndarray) -> np.ndarray:
    return np.rint(opacity.clip(0, 1) * 255).astype(np.uint8)


def compose_map(
    infrared: Infrared, north: PolarMosaic, south: PolarMosaic
) -> np.ndarray:
    """The global mask, ``HEIGHT`` × ``WIDTH`` opacities as uint8."""
    result = np.empty((HEIGHT, WIDTH), dtype=np.uint8)
    lats = (90 - (np.arange(HEIGHT) + 0.5) * 180 / HEIGHT).astype(np.float32)
    lons = ((np.arange(WIDTH) + 0.5) * 360 / WIDTH - 180).astype(np.float32)

    def work(rows: slice) -> None:
        # A band is on one side of the equator.
        lat, lon = np.meshgrid(lats[rows], lons, indexing="ij")
        mosaic = north if lat[0, 0] > 0 else south
        result[rows] = _as_bytes(
            _blend(infrared.opacity[rows], infrared.valid[rows], mosaic, lat, lon)
        )

    _by_rows(HEIGHT, work)
    return result


def cap_points(
    rows: slice, north: bool, size: int | None = None
) -> tuple[np.ndarray, np.ndarray, tuple[np.ndarray, np.ndarray]]:
    """Latitude, longitude and fractional place on the global map of ``rows``
    of a pole's cap, ``size`` square, by default ``CAP_SIZE``: the pole in the
    middle and the prime meridian to the right."""
    size = size or CAP_SIZE
    axis = (np.arange(size) + 0.5) / size * 2 - 1
    sign = 1 if north else -1
    down, right = np.meshgrid(axis[rows], axis, indexing="ij")
    reach = np.hypot(down, right) * math.tan(math.pi / 8)
    lat = sign * (90 - np.degrees(2 * np.arctan(reach)))
    lon = np.degrees(np.arctan2(-sign * down, right))
    where = (
        (90 - lat) / 180 * HEIGHT - 0.5,
        ((lon + 180) / 360 * WIDTH - 0.5) % WIDTH,
    )
    return lat, lon, where


def compose_cap(infrared: Infrared, mosaic: PolarMosaic, north: bool) -> np.ndarray:
    """The mask on one pole's cap (see ``cap_points``)."""
    result = np.empty((CAP_SIZE, CAP_SIZE), dtype=np.uint8)

    def work(rows: slice) -> None:
        lat, lon, where = cap_points(rows, north)
        # Past the last column the nearest one stands in for the first.
        opacity, valid = (
            ndimage.map_coordinates(layer, where, order=1, mode="nearest")
            for layer in (infrared.opacity, infrared.valid)
        )
        result[rows] = _as_bytes(_blend(opacity, valid, mosaic, lat, lon))

    _by_rows(CAP_SIZE, work)
    return result
