"""Global deep-ocean classification for Earth colour."""

import logging
from pathlib import Path

import numpy as np
from scipy import ndimage

from space_map_data.download.providers.images.earth_etopo import (
    TILE_DEGREES,
    TILE_PIXELS,
    tile_names,
)

from .earth_rasters import Raster, raster_pixels
from .image_io import ChunkedTiff

log = logging.getLogger(__name__)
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


class Bathymetry:
    def __init__(self, folder: Path, cache: Path) -> None:
        self.folder = folder
        self.depth: dict[tuple[int, int], Raster] = {}
        for name in tile_names():
            raster = Raster.open(folder / name)
            self.depth[
                (
                    round((raster.west + 180) / TILE_DEGREES),
                    round((90 - raster.north) / TILE_DEGREES),
                )
            ] = raster
        self.ocean, self.deep = self._baseline(cache)

    def _baseline(self, cache: Path) -> np.ndarray:
        if (
            cache.is_file()
            and cache.stat().st_mtime_ns
            >= (self.folder / "metadata.json").stat().st_mtime_ns
        ):
            return np.load(cache, allow_pickle=False)
        log.info("Classifying connected oceans from ETOPO")
        deep = np.empty((12 * _COARSE_TILE, 24 * _COARSE_TILE), dtype=bool)
        uniform = np.empty_like(deep)
        for (x, y), raster in self.depth.items():
            values = raster_pixels(raster.path)
            samples = values[
                _COARSE_STEP // 2 :: _COARSE_STEP, _COARSE_STEP // 2 :: _COARSE_STEP
            ]
            region = (
                slice(y * _COARSE_TILE, (y + 1) * _COARSE_TILE),
                slice(x * _COARSE_TILE, (x + 1) * _COARSE_TILE),
            )
            deep[region] = (samples < -_KEEP_DEPTH_M) & (samples >= _ELEVATION_MIN)
            cells = values.reshape(
                _COARSE_TILE, _COARSE_STEP, _COARSE_TILE, _COARSE_STEP
            )
            uniform[region] = (
                (cells <= -_DROP_DEPTH_M) & (cells >= _ELEVATION_MIN)
            ).all(axis=(1, 3))
        ocean = _connected_ocean(deep)
        uniform &= ocean
        uniform = ndimage.binary_erosion(
            np.pad(uniform, ((0, 0), (1, 1)), mode="wrap")
        )[:, 1:-1]
        masks = np.stack((ocean, uniform))
        cache.parent.mkdir(parents=True, exist_ok=True)
        partial = cache.with_suffix(".partial.npy")
        np.save(partial, masks, allow_pickle=False)
        partial.replace(cache)
        return masks

    def _centres(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        width, height = 24 * TILE_PIXELS, 12 * TILE_PIXELS
        x = x % width
        y = y.clip(0, height - 1)
        buckets = (y // TILE_PIXELS) * 24 + x // TILE_PIXELS
        out = np.empty(x.shape, dtype=np.float32)
        for bucket in np.unique(buckets):
            where = buckets == bucket
            raster = self.depth[(int(bucket % 24), int(bucket // 24))]
            values = raster_pixels(raster.path)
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
