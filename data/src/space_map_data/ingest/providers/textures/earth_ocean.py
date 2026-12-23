"""Global deep-ocean classification for Earth colour."""

import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image
from scipy import ndimage

from space_map_data.download.providers.images.earth_etopo import (
    TILE_DEGREES,
    TILE_PIXELS,
    tile_names,
)

from .image_io import ChunkedTiff

log = logging.getLogger(__name__)
_TILE_ROWS = 180 // TILE_DEGREES
_TILE_COLUMNS = 360 // TILE_DEGREES
_COARSE_STEP = 12
_COARSE_TILE = TILE_PIXELS // _COARSE_STEP
_ELEVATION_MIN = -12000
# Every sea cell joined to the open ocean takes the sea rule, up to the coast.
# Lakes and basins below sea level stay out.
_CONNECT_DEPTH_M = 0
_DROP_DEPTH_M = 60
# Clear water can show the seafloor down to here.
_VISIBLE_DEPTH_M = 40
# ETOPO tiles in use per process, each 52 MB.
_TILE_CACHE = 8
# ETOPO keeps ice shelves and glacier tongues that have since broken up, so its
# ocean stops short of today's fronts. Past these latitudes, water that joins
# it counts as sea, the rule fading in over _POLAR_FADE degrees. Nearer the
# equator, rivers would join it too.
_POLAR_SEA = (-60.0, 76.0)
_POLAR_FADE = 2.0


def _connected_ocean(deep: np.ndarray) -> np.ndarray:
    seed = np.zeros_like(deep)
    height, width = deep.shape
    for lon, lat in ((-150, 0), (-35, 0), (80, -20)):
        y = int(height * (90 - lat) / 180)
        x = int(width * (lon + 180) / 360)
        seed[y, x] = deep[y, x]
    while True:
        ocean = ndimage.binary_propagation(seed, mask=deep)
        across = np.stack((ocean[:, -1], ocean[:, 0]), axis=1)
        if not (across & deep[:, [0, -1]] & ~ocean[:, [0, -1]]).any():
            return ocean
        seed = ocean
        seed[:, [0, -1]] |= across & deep[:, [0, -1]]


def _joined(water: np.ndarray, seeds: np.ndarray) -> np.ndarray:
    """``water`` joined through water to ``seeds``, columns wrapping."""
    labels, count = ndimage.label(water)
    joined = np.zeros(count + 1, dtype=bool)
    joined[labels[seeds]] = True
    joined[0] = False
    across = np.stack((labels[:, 0], labels[:, -1]), axis=1)
    across = across[(across > 0).all(axis=1)]
    while True:
        grow = joined[across[:, 0]] != joined[across[:, 1]]
        if not grow.any():
            return joined[labels]
        joined[across[grow]] = True


def _polar_sea(
    path: Path, ocean: np.ndarray
) -> tuple[tuple[int, int], list[tuple[int, np.ndarray]]]:
    """The shape of the water mask at ``path``, and its rows past _POLAR_SEA:
    a band toward each pole with its first row, 1 on water joined to
    ``ocean`` and on the cells around it, so that sampling fades the rule out
    on the shore."""
    with Image.open(path) as image:
        water = np.asarray(image.convert("L")) >= 128
    height, width = water.shape
    rows = np.arange(height) * ocean.shape[0] // height
    columns = np.arange(width) * ocean.shape[1] // width
    south, north = _POLAR_SEA
    bands = []
    for top, bottom in (
        (0, math.ceil((90 - north + _POLAR_FADE) * height / 180)),
        (math.floor((90 - south - _POLAR_FADE) * height / 180), height),
    ):
        part = water[top:bottom]
        joined = _joined(part, part & ocean[np.ix_(rows[top:bottom], columns)])
        near = ndimage.binary_dilation(
            np.pad(joined, ((0, 0), (1, 1)), mode="wrap"),
            structure=np.ones((3, 3), dtype=bool),
        )[:, 1:-1]
        bands.append((top, near.astype(np.uint8)))
    return water.shape, bands


def _fill_pits(values: np.ndarray, deep: np.ndarray) -> np.ndarray:
    """``values``, an ETOPO tile, with water too deep to show the seafloor
    raised to _VISIBLE_DEPTH_M unless it joins, through such water, a ``deep``
    coarse cell or the tile's edge. ETOPO has pits of hundreds of metres in
    banks a few metres deep, such as the Great Bahama Bank's, that would
    otherwise show as the painted ocean. Pits crossing a tile's edge stay."""
    hidden = (values < -_VISIBLE_DEPTH_M) & (values >= _ELEVATION_MIN)
    labels, count = ndimage.label(hidden, structure=np.ones((3, 3), dtype=bool))
    joined = np.zeros(count + 1, dtype=bool)
    centres = labels[
        _COARSE_STEP // 2 :: _COARSE_STEP, _COARSE_STEP // 2 :: _COARSE_STEP
    ]
    for part in (centres[deep], labels[0], labels[-1], labels[:, 0], labels[:, -1]):
        joined[part] = True
    joined[0] = True
    pits = ~joined[labels]
    values[pits] = -_VISIBLE_DEPTH_M
    return values


def _coarse_masks(path: Path) -> tuple[np.ndarray, np.ndarray]:
    values = tifffile.imread(path, maxworkers=1)
    samples = values[
        _COARSE_STEP // 2 :: _COARSE_STEP, _COARSE_STEP // 2 :: _COARSE_STEP
    ]
    deep = (samples < -_CONNECT_DEPTH_M) & (samples >= _ELEVATION_MIN)
    cells = values.reshape(_COARSE_TILE, _COARSE_STEP, _COARSE_TILE, _COARSE_STEP)
    uniform = ((cells <= -_DROP_DEPTH_M) & (cells >= _ELEVATION_MIN)).all(axis=(1, 3))
    return deep, np.asarray(uniform)


class Bathymetry:
    def __init__(self, folder: Path, cache: Path, sea: Path | None = None) -> None:
        """``sea`` is the year's water mask (``earth_water.MASK_FILE``): with
        it, the sea rule reaches polar water that joins the ocean."""
        self.folder = folder
        # NOAA names the 15° tiles by their northwest corner.
        self.depth = {
            (index % _TILE_COLUMNS, _TILE_ROWS - 1 - index // _TILE_COLUMNS): folder
            / name
            for index, name in enumerate(tile_names())
        }
        ocean, self.deep = self._baseline(cache)
        self._tile = lru_cache(maxsize=_TILE_CACHE)(self._load_tile)
        # A cell whose centre sample lies on land can still hold sea. One cell
        # of reach covers it, and sampling bilinearly fades the rule out
        # inland without cell-shaped steps.
        self.near = ndimage.binary_dilation(
            np.pad(ocean, ((0, 0), (1, 1)), mode="wrap"),
            structure=np.ones((3, 3), dtype=bool),
        )[:, 1:-1].astype(np.float32)
        self.polar_shape, self.polar = (
            ((0, 0), []) if sea is None else _polar_sea(sea, ocean)
        )

    def _baseline(self, cache: Path) -> np.ndarray:
        cache = cache.with_stem(f"{cache.stem}-{_CONNECT_DEPTH_M}-{_DROP_DEPTH_M}m")
        if (
            cache.is_file()
            and cache.stat().st_mtime_ns
            >= (self.folder / "metadata.json").stat().st_mtime_ns
        ):
            return np.load(cache, allow_pickle=False)
        log.info("Classifying connected oceans from ETOPO")
        deep = np.empty(
            (_TILE_ROWS * _COARSE_TILE, _TILE_COLUMNS * _COARSE_TILE), dtype=bool
        )
        uniform = np.empty_like(deep)
        with ThreadPoolExecutor(max_workers=4) as pool:
            masks = pool.map(_coarse_masks, self.depth.values(), buffersize=8)
            for index, ((x, y), (tile_deep, tile_uniform)) in enumerate(
                zip(self.depth, masks, strict=True), start=1
            ):
                region = (
                    slice(y * _COARSE_TILE, (y + 1) * _COARSE_TILE),
                    slice(x * _COARSE_TILE, (x + 1) * _COARSE_TILE),
                )
                deep[region] = tile_deep
                uniform[region] = tile_uniform
                if index % 48 == 0:
                    log.info("Classified %d of %d ETOPO tiles", index, len(self.depth))
        ocean = _connected_ocean(deep)
        uniform &= ocean
        uniform = ndimage.binary_erosion(
            np.pad(uniform, ((0, 0), (1, 1)), mode="wrap"),
            structure=np.ones((3, 3), dtype=bool),
        )[:, 1:-1]
        masks = np.stack((ocean, uniform))
        cache.parent.mkdir(parents=True, exist_ok=True)
        partial = cache.with_name(f".{cache.stem}.{os.getpid()}.npy")
        np.save(partial, masks, allow_pickle=False)
        partial.replace(cache)
        return masks

    def _load_tile(self, key: tuple[int, int]) -> np.ndarray:
        x, y = key
        return _fill_pits(
            tifffile.imread(self.depth[key], maxworkers=1),
            self.deep[
                y * _COARSE_TILE : (y + 1) * _COARSE_TILE,
                x * _COARSE_TILE : (x + 1) * _COARSE_TILE,
            ],
        )

    def _centres(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        width, height = _TILE_COLUMNS * TILE_PIXELS, _TILE_ROWS * TILE_PIXELS
        x = x % width
        y = y.clip(0, height - 1)
        buckets = (y // TILE_PIXELS) * _TILE_COLUMNS + x // TILE_PIXELS
        out = np.empty(x.shape, dtype=np.float32)
        # Most calls stay in one tile.
        single = buckets.size > 0 and bool((buckets == buckets.flat[0]).all())
        for bucket in buckets.flat[:1] if single else np.unique(buckets):
            values = self._tile(
                (int(bucket % _TILE_COLUMNS), int(bucket // _TILE_COLUMNS))
            )
            if single:
                out[...] = values[y % TILE_PIXELS, x % TILE_PIXELS]
            else:
                where = buckets == bucket
                out[where] = values[y[where] % TILE_PIXELS, x[where] % TILE_PIXELS]
        out[out < _ELEVATION_MIN] = np.nan
        return out

    def elevation(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """ETOPO's elevation at each point, bilinear, with shallow pits in
        banks raised (see ``_fill_pits``)."""
        col = (lon + 180) * 240 - 0.5
        row = (90 - lat) * 240 - 0.5
        c, r = np.floor(col).astype(np.int32), np.floor(row).astype(np.int32)
        a, b = col - c, row - r
        return (self._centres(c, r) * (1 - a) + self._centres(c + 1, r) * a) * (
            1 - b
        ) + (self._centres(c, r + 1) * (1 - a) + self._centres(c + 1, r + 1) * a) * b

    def water(self, lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """How much the sea rule applies at each point, and how much of the
        seafloor depth lets it show. Lakes away from the sea get no reach."""
        height, width = self.near.shape
        fy = ((90 - lat) * height / 180 - 0.5).clip(0, height - 1)
        fx = (lon + 180) * width / 360 - 0.5
        y, x = np.floor(fy).astype(np.int32), np.floor(fx).astype(np.int32)
        b, a = fy - y, fx - x
        y1 = np.minimum(y + 1, height - 1)
        x, x1 = x % width, (x + 1) % width
        reach = (self.near[y, x] * (1 - a) + self.near[y, x1] * a) * (1 - b) + (
            self.near[y1, x] * (1 - a) + self.near[y1, x1] * a
        ) * b
        deep = self.deep[
            ((90 - lat) * height / 180).astype(np.int32).clip(0, height - 1),
            ((lon + 180) * width / 360).astype(np.int32) % width,
        ]
        reach[deep] = 1
        shallow = np.zeros(lon.shape, dtype=np.float32)
        near = (reach > 0) & ~deep
        if near.any():
            elevation = self.elevation(lon[near], lat[near])
            weight = np.nan_to_num(
                (elevation + _DROP_DEPTH_M) / (_DROP_DEPTH_M - _VISIBLE_DEPTH_M),
                nan=1,
            ).clip(0, 1)
            shallow[near] = weight * weight * (3 - 2 * weight)
        # ETOPO's depth there is the ice it keeps: the polar sea is deep.
        return np.maximum(reach, self._polar(lon, lat)), shallow

    def _polar(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """How much the polar sea (``_polar_sea``) holds each point, bilinear."""
        out = np.zeros(lon.shape, dtype=np.float32)
        south, north = _POLAR_SEA
        fade = (
            ((lat - north) / _POLAR_FADE + 1).clip(0, 1)
            + ((south - lat) / _POLAR_FADE + 1).clip(0, 1)
        ).astype(np.float32)
        height, width = self.polar_shape
        for top, cells in self.polar:
            fy = (90 - lat) * height / 180 - 0.5 - top
            inside = (fade > 0) & (fy >= -0.5) & (fy <= cells.shape[0] - 0.5)
            if not inside.any():
                continue
            fy = fy[inside].clip(0, cells.shape[0] - 1)
            fx = (lon[inside] + 180) * width / 360 - 0.5
            y, x = np.floor(fy).astype(np.int32), np.floor(fx).astype(np.int32)
            b, a = fy - y, fx - x
            y1 = np.minimum(y + 1, cells.shape[0] - 1)
            x, x1 = x % width, (x + 1) % width
            out[inside] = fade[inside] * (
                (cells[y, x] * (1 - a) + cells[y, x1] * a) * (1 - b)
                + (cells[y1, x] * (1 - a) + cells[y1, x1] * a) * b
            )
        return out


class LandMask:
    def __init__(self, path: Path) -> None:
        self.raster = ChunkedTiff(path)

    def share(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """The share of land at each point, bilinear so that its 0.5 contour
        is a smooth coastline."""
        height, width = self.raster.shape[:2]
        fx = (lon + 180) * width / 360 - 0.5
        fy = ((90 - lat) * height / 180 - 0.5).clip(0, height - 1)
        x, y = np.floor(fx).astype(np.int32), np.floor(fy).astype(np.int32)
        a, b = fx - x, fy - y
        corners = self._values(
            np.concatenate((x, x + 1, x, x + 1)) % width,
            np.concatenate((y, y, y + 1, y + 1)).clip(0, height - 1),
        ).reshape(4, *x.shape)
        water = (corners[0] * (1 - a) + corners[1] * a) * (1 - b) + (
            corners[2] * (1 - a) + corners[3] * a
        ) * b
        return 1 - water / 255

    def _values(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        width = self.raster.shape[1]
        out = np.empty(x.shape, dtype=np.float32)
        # Keep polar requests bounded when nearby pixels cross many longitudes.
        size = 480
        if not x.size:
            return out
        left, right = int(x.min()), int(x.max())
        top, bottom = int(y.min()), int(y.max())
        if (right - left + 1) * (bottom - top + 1) <= 4 * size * size:
            out[:] = self.raster[top : bottom + 1, left : right + 1][y - top, x - left]
            return out
        buckets = (y // size) * ((width + size - 1) // size) + x // size
        for bucket in np.unique(buckets):
            where = buckets == bucket
            cx, cy = x[where], y[where]
            left, top = int(cx.min()), int(cy.min())
            rows = self.raster[top : int(cy.max()) + 1, left : int(cx.max()) + 1]
            out[where] = rows[cy - top, cx - left]
        return out
