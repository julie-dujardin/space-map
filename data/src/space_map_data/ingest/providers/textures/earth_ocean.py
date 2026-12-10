"""Global deep-ocean classification for Earth colour."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import tifffile
from scipy import ndimage

from space_map_data.download.providers.images.earth_etopo import (
    TILE_DEGREES,
    TILE_PIXELS,
    tile_names,
)

from .earth_rasters import raster_pixels
from .image_io import ChunkedTiff

log = logging.getLogger(__name__)
_TILE_ROWS = 180 // TILE_DEGREES
_TILE_COLUMNS = 360 // TILE_DEGREES
_COARSE_STEP = 12
_COARSE_TILE = TILE_PIXELS // _COARSE_STEP
_ELEVATION_MIN = -12000
_KEEP_DEPTH_M = 30
_DROP_DEPTH_M = 60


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


def _coarse_masks(path: Path) -> tuple[np.ndarray, np.ndarray]:
    values = tifffile.imread(path, maxworkers=1)
    samples = values[
        _COARSE_STEP // 2 :: _COARSE_STEP, _COARSE_STEP // 2 :: _COARSE_STEP
    ]
    deep = (samples < -_KEEP_DEPTH_M) & (samples >= _ELEVATION_MIN)
    cells = values.reshape(_COARSE_TILE, _COARSE_STEP, _COARSE_TILE, _COARSE_STEP)
    uniform = ((cells <= -_DROP_DEPTH_M) & (cells >= _ELEVATION_MIN)).all(axis=(1, 3))
    return deep, np.asarray(uniform)


class Bathymetry:
    def __init__(self, folder: Path, cache: Path) -> None:
        self.folder = folder
        # NOAA names the 15° tiles by their northwest corner.
        self.depth = {
            (index % _TILE_COLUMNS, _TILE_ROWS - 1 - index // _TILE_COLUMNS): folder
            / name
            for index, name in enumerate(tile_names())
        }
        self.ocean, self.deep = self._baseline(cache)

    def _baseline(self, cache: Path) -> np.ndarray:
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

    def _centres(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        width, height = _TILE_COLUMNS * TILE_PIXELS, _TILE_ROWS * TILE_PIXELS
        x = x % width
        y = y.clip(0, height - 1)
        buckets = (y // TILE_PIXELS) * _TILE_COLUMNS + x // TILE_PIXELS
        out = np.empty(x.shape, dtype=np.float32)
        for bucket in np.unique(buckets):
            where = buckets == bucket
            path = self.depth[
                (int(bucket % _TILE_COLUMNS), int(bucket // _TILE_COLUMNS))
            ]
            values = raster_pixels(path)
            out[where] = values[y[where] % TILE_PIXELS, x[where] % TILE_PIXELS]
        out[out < _ELEVATION_MIN] = np.nan
        return out

    def keep(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        height, width = self.ocean.shape
        y = ((90 - lat) * height / 180).astype(np.int32).clip(0, height - 1)
        x = ((lon + 180) * width / 360).astype(np.int32) % width
        # The coarse grid supplies connectivity; native elevations set the fade.
        deep = self.deep[y, x]
        eligible = self.ocean[y, x] & ~deep
        out = (~deep).astype(np.float32)
        if not eligible.any():
            return out
        col = (lon[eligible] + 180) * 240 - 0.5
        row = (90 - lat[eligible]) * 240 - 0.5
        c, r = np.floor(col).astype(np.int32), np.floor(row).astype(np.int32)
        a, b = col - c, row - r
        elevation = (self._centres(c, r) * (1 - a) + self._centres(c + 1, r) * a) * (
            1 - b
        ) + (self._centres(c, r + 1) * (1 - a) + self._centres(c + 1, r + 1) * a) * b
        weight = np.nan_to_num(
            (elevation + _DROP_DEPTH_M) / (_DROP_DEPTH_M - _KEEP_DEPTH_M), nan=1
        ).clip(0, 1)
        out[eligible] = weight * weight * (3 - 2 * weight)
        return out


class LandMask:
    def __init__(self, path: Path) -> None:
        self.raster = ChunkedTiff(path)

    def land(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        height, width = self.raster.shape[:2]
        x = ((lon + 180) * width / 360).astype(np.int32) % width
        y = ((90 - lat) * height / 180).astype(np.int32).clip(0, height - 1)
        out = np.empty(x.shape, dtype=bool)
        # Keep polar requests bounded when nearby pixels cross many longitudes.
        size = 480
        buckets = (y // size) * ((width + size - 1) // size) + x // size
        for bucket in np.unique(buckets):
            where = buckets == bucket
            cx, cy = x[where], y[where]
            left, top = int(cx.min()), int(cy.min())
            rows = self.raster[top : int(cy.max()) + 1, left : int(cx.max()) + 1]
            out[where] = rows[cy - top, cx - left] < 128
        return out
