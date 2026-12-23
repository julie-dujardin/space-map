"""Georeferenced raster windows used by the quarterly Earth compositor."""

import json
import logging
import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass
from functools import lru_cache
from math import floor
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

import numpy as np
import tifffile
from pyproj import Transformer

if TYPE_CHECKING:
    from .earth_deband import Deband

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
    """The mosaic tiles of a quarter by 2° buckets. At each point the first
    tile of its bucket that covers it with data supplies it. ``deband``
    corrects what it supplies, see earth_deband."""

    def __init__(self, rasters: list[Raster], deband: Deband | None = None) -> None:
        self.deband = deband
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

    def owners(
        self,
        lon: np.ndarray,
        lat: np.ndarray,
        accept: Callable[[Raster], bool] = lambda raster: True,
        pending: np.ndarray | None = None,
    ) -> Iterator[tuple[Raster, np.ndarray, np.ndarray, np.ndarray]]:
        """Each tile ``accept`` takes, with the points inside it (indices,
        rows, columns), in the order the tiles have the points' buckets. Only
        points still ``pending`` count, if given: the caller clears them as
        it goes."""
        stride = 360 // _BUCKET
        # Points done before the call are left out from the start: the later
        # quarters of a frame fill only the gaps of the first.
        points = np.arange(lon.size) if pending is None else np.flatnonzero(pending)
        if not points.size:
            return
        keys = (
            np.floor(lat[points] / _BUCKET).astype(np.int32) * stride
            + np.floor(lon[points] / _BUCKET).astype(np.int32) % stride
        )
        first = keys[0]
        if (keys == first).all():
            buckets = [(first, points)]
        else:
            order = np.argsort(keys, kind="stable")
            sorted_keys = keys[order]
            starts = np.flatnonzero(np.diff(sorted_keys)) + 1
            buckets = zip(
                sorted_keys[np.r_[0, starts]], np.split(points[order], starts)
            )
        for key, indices in buckets:
            projected: dict[int, tuple[np.ndarray, np.ndarray]] = {}
            for raster in self.buckets.get(divmod(int(key), stride), ()):
                live = (
                    np.arange(indices.size)
                    if pending is None
                    else np.flatnonzero(pending[indices])
                )
                if not live.size:
                    break
                if not accept(raster):
                    continue
                if raster.epsg not in projected:
                    projected[raster.epsg] = projection(4326, raster.epsg).transform(
                        lon[indices], lat[indices]
                    )
                x, y = projected[raster.epsg]
                rows, cols, inside = raster.coordinates(x[live], y[live])
                if inside.any():
                    yield raster, indices[live[inside]], rows[inside], cols[inside]

    def _read(
        self, lon: np.ndarray, lat: np.ndarray, pending: np.ndarray, skip: Raster | None
    ) -> Iterator[tuple[Raster, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
        """Per tile, the ``pending`` points it supplies first, their rows and
        columns in it, and its reflectance there; ``pending`` is updated."""
        for raster, indices, rows, cols in self.owners(
            lon, lat, lambda raster: raster is not skip, pending
        ):
            pixels = _sentinel_samples(raster.path, rows, cols)
            valid = (pixels != -32768).all(axis=1)
            pending[indices[valid]] = False
            yield raster, indices[valid], rows[valid], cols[valid], pixels[valid]

    def reflectance(
        self, lon: np.ndarray, lat: np.ndarray, skip: Raster | None = None
    ) -> np.ndarray:
        """Red, green and blue reflectance x 10 000 at each point, -32768
        where no tile but ``skip`` has data."""
        out = np.full((lon.size, 3), -32768, dtype=np.int16)
        pending = np.ones(lon.size, dtype=bool)
        for _, destination, _, _, pixels in self._read(lon, lat, pending, skip):
            out[destination] = pixels
        return out

    def fill(
        self,
        lon: np.ndarray,
        lat: np.ndarray,
        eligible: np.ndarray,
        rgba: np.ndarray,
        debanded: np.ndarray | None = None,
        land: np.ndarray | None = None,
    ) -> None:
        """sRGB of the ``eligible`` points ``rgba`` has none for yet. With
        ``debanded``, its colour corrected too, from the land and water
        corrections by ``land``."""
        pending = eligible & (rgba[:, 3] == 0)
        for raster, destination, rows, cols, pixels in self._read(
            lon, lat, pending, None
        ):
            rgba[destination, :3] = REFLECTANCE_SRGB[pixels.clip(0, 10000)]
            rgba[destination, 3] = 255
            if debanded is None:
                continue
            offsets = (
                self.deband.offsets(raster, rows, cols, land[destination])
                if self.deband is not None and land is not None
                else None
            )
            debanded[destination] = (
                rgba[destination, :3]
                if offsets is None
                else REFLECTANCE_SRGB[(pixels + offsets).clip(0, 10000)]
            )


def _srgb() -> np.ndarray:
    linear = np.arange(10001) / 10000
    srgb = np.where(
        linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055
    )
    return np.rint(srgb * 255).astype(np.uint8)


REFLECTANCE_SRGB = _srgb()
