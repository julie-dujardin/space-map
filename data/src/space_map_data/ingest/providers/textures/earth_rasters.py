"""Georeferenced raster windows used by the quarterly Earth compositor."""

from __future__ import annotations

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass
from functools import lru_cache
from math import floor
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import tifffile
from pyproj import Transformer

log = logging.getLogger(__name__)
_BUCKET = 2


@lru_cache(maxsize=256)
def projection(source: int, target: int) -> Transformer:
    return Transformer.from_crs(source, target, always_xy=True)


@dataclass(frozen=True)
class Raster:
    path: Path
    epsg: int
    west: float
    north: float
    dx: float
    dy: float
    width: int
    height: int

    @classmethod
    def open(cls, path: Path) -> Raster:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages.first
            geo = page.geotiff_tags
            if geo is None:
                raise ValueError(f"{path} lacks GeoTIFF coordinates")
            dx, dy, _ = geo["ModelPixelScale"]
            _, _, _, west, north, _ = geo["ModelTiepoint"]
            epsg = int(geo.get("ProjectedCSTypeGeoKey", 4326))
            return cls(
                path, epsg, west, north, dx, dy, page.imagewidth, page.imagelength
            )

    def coordinates(
        self, x: np.ndarray, y: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        cols = np.floor((x - self.west) / self.dx).astype(np.int32)
        rows = np.floor((self.north - y) / self.dy).astype(np.int32)
        inside = (rows >= 0) & (rows < self.height) & (cols >= 0) & (cols < self.width)
        return rows, cols, inside

    def bounds(self) -> tuple[float, float, float, float]:
        return projection(self.epsg, 4326).transform_bounds(
            self.west,
            self.north - self.height * self.dy,
            self.west + self.width * self.dx,
            self.north,
        )


@lru_cache(maxsize=20)
def raster_pixels(path: Path) -> np.ndarray:
    with tifffile.TiffFile(path) as tif:
        page = tif.pages.first
        data = page.asarray(maxworkers=1)
        if page.planarconfig == 2:
            data = np.moveaxis(data, 0, -1)
        return data


@dataclass
class _SentinelTile:
    file: tifffile.TiffFile
    page: tifffile.TiffPage

    def __del__(self) -> None:
        self.file.close()


@lru_cache(maxsize=48)
def _open_sentinel(path: Path) -> _SentinelTile:
    file = tifffile.TiffFile(path)
    return _SentinelTile(file, file.pages.first)


@lru_cache(maxsize=384)
def _sentinel_block(path: Path, tile: int) -> np.ndarray:
    reader = _open_sentinel(path)
    page = reader.page
    _, across_y, across_x = page.chunked
    pixels = []
    for band in range(3):
        index = tile + band * across_y * across_x
        size = page.databytecounts[index]
        if size == 0:
            pixels.append(np.full(page.chunks, -32768, dtype=np.int16))
            continue
        data = os.pread(reader.file.filehandle.fileno(), size, page.dataoffsets[index])
        image = page.decode(data, index)[0]
        if image is None:
            raise ValueError(f"{path} has an unreadable block {index}")
        pixels.append(image[0, :, :, 0])
    return np.stack(pixels, axis=-1)


def _sentinel_samples(path: Path, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    reader = _open_sentinel(path)
    page = reader.page
    if not page.is_tiled or page.planarconfig != 2:
        return raster_pixels(path)[rows, cols]
    height, width = page.chunks
    across = page.chunked[-1]
    chunks = (rows // height) * across + cols // width
    out = np.empty((rows.size, 3), dtype=np.int16)
    for tile in np.unique(chunks):
        use = chunks == tile
        pixels = _sentinel_block(path, int(tile))
        out[use] = pixels[rows[use] % height, cols[use] % width]
    return out


def release_rasters() -> None:
    raster_pixels.cache_clear()
    _sentinel_block.cache_clear()
    _open_sentinel.cache_clear()


def indexed_rasters(folder: Path, cache: Path) -> list[Raster]:
    metadata = (folder.parent / "metadata.json").read_bytes()
    folders = json.loads(metadata)["quarters"]
    cache.parent.mkdir(parents=True, exist_ok=True)
    state = folder.stat().st_mtime_ns
    if cache.exists():
        saved = json.loads(cache.read_bytes())
        if saved["metadata"] == metadata.decode() and saved["mtime_ns"] == state:
            return [Raster(folder / name, *row) for name, *row in saved["rasters"]]
    paths = sorted(folder.glob("*.tif"))
    if len(paths) != folders[folder.name]:
        raise ValueError(
            f"{folder} has {len(paths)} TIFFs, expected {folders[folder.name]}"
        )
    log.info("Indexing %s: %d Sentinel-2 rasters", folder.name, len(paths))
    with ThreadPoolExecutor(max_workers=12) as pool:
        rasters = list(pool.map(Raster.open, paths, buffersize=48))
    with NamedTemporaryFile(
        dir=cache.parent, encoding="utf-8", mode="w", delete=False
    ) as file:
        partial = Path(file.name)
        try:
            json.dump(
                {
                    "metadata": metadata.decode(),
                    "mtime_ns": state,
                    "rasters": [[r.path.name, *astuple(r)[1:]] for r in rasters],
                },
                file,
            )
            file.flush()
            partial.replace(cache)
        finally:
            partial.unlink(missing_ok=True)
    return rasters


class SentinelIndex:
    def __init__(self, rasters: list[Raster]) -> None:
        self.buckets: dict[tuple[int, int], list[Raster]] = {}
        for raster in rasters:
            west, south, east, north = raster.bounds()
            if east < west:
                east += 360
            for y in range(floor(south / _BUCKET), floor(north / _BUCKET) + 1):
                for x in range(floor(west / _BUCKET), floor(east / _BUCKET) + 1):
                    self.buckets.setdefault((y, x % (360 // _BUCKET)), []).append(
                        raster
                    )

    def fill(
        self,
        lon: np.ndarray,
        lat: np.ndarray,
        eligible: np.ndarray,
        rgba: np.ndarray,
    ) -> None:
        pending = np.flatnonzero(eligible & (rgba[:, 3] == 0))
        if not pending.size:
            return
        y = np.floor(lat[pending] / _BUCKET).astype(np.int32)
        x = np.floor(lon[pending] / _BUCKET).astype(np.int32) % (360 // _BUCKET)
        stride = 360 // _BUCKET
        keys = y * stride + x
        groups, inverse = np.unique(keys, return_inverse=True)
        for group, key in enumerate(groups):
            indices = pending if groups.size == 1 else pending[inverse == group]
            bucket = divmod(int(key), stride)
            projected: dict[int, tuple[np.ndarray, np.ndarray]] = {}
            for raster in self.buckets.get(bucket, ()):
                if raster.epsg not in projected:
                    projected[raster.epsg] = projection(4326, raster.epsg).transform(
                        lon[indices], lat[indices]
                    )
                rows, cols, inside = raster.coordinates(*projected[raster.epsg])
                inside &= rgba[indices, 3] == 0
                if not inside.any():
                    continue
                pixels = _sentinel_samples(raster.path, rows[inside], cols[inside])
                valid = (pixels != -32768).all(axis=1)
                destination = indices[inside][valid]
                rgba[destination, :3] = _REFLECTANCE_SRGB[pixels[valid].clip(0, 10000)]
                rgba[destination, 3] = 255
                if rgba[indices, 3].all():
                    break


def _srgb() -> np.ndarray:
    linear = np.arange(10001) / 10000
    srgb = np.where(
        linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055
    )
    return np.rint(srgb * 255).astype(np.uint8)


_REFLECTANCE_SRGB = _srgb()
