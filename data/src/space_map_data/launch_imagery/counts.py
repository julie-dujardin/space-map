"""Photos whose files have the counts of a sensor in 16 bits: red, green, blue and near
infrared.

- Satellogic's EarthView has what its satellites saw on a pass, in squares of 384 m.
- The MACS of the DLR flew over the Bayelva at Ny-Ålesund: one file of 15 GB, packed in
  rows.
"""

import io
import logging
from collections.abc import Callable
from itertools import product
from pathlib import Path
from typing import IO

import httpx
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine, from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from space_map_data.download.downloader import DownloadError

from .grid import Box, shrunk, to_srgb
from .sites import EARTHVIEW, WORK_LEVEL, Photo
from .structures.fetch import fetched, remote
from .wpm import off

log = logging.getLogger(__name__)

_EARTHVIEW = "https://satellogic-earthview.s3.us-west-2.amazonaws.com/data/tif"
# Metres along a square, and how far its corners are off the multiples of that, east and
# north in each zone.
_SQUARE = 384
_CORNERS = {"10N": (12, 13), "50S": (19, 158)}

_MACS = (
    "https://download.pangaea.de/dataset/972779/files/"
    "20200913_122623_6_NyAlesund-Bayelva_2600ft_epsg_32633_10cm_RGB.tif"
)
# Its pixels along one of those kept, which are finer than the tiles.
_MERGED = 3
# Bytes and rows that are read at once.
_PART, _ROWS = 1 << 20, 600

_BANDS = 4
# Metres that a pass can lie off the ground, and those around a site that are kept.
_OFF_M, _AROUND_M = 40, 60
# The air adds light to all: what is black is this part of the count that this share of
# the ground is under, in each band. What is white is over that of as small a share.
_AIR, _DARKEST, _BRIGHTEST = 0.9, 1e-4, 2e-5
# Each of the pixels along a side that tells them.
_STEP = 3


def reader(
    photo: Photo,
    client: httpx.Client,
    folder: Path,
    ground: Box,
    seasons: list[np.ndarray],
    wide: Box,
    *,
    force: bool,
) -> Callable[[Box], list[np.ndarray]]:
    """What gives a block of ``photo`` on ``ground``. ``folder`` keeps the counts
    there. A pass of a satellite goes onto ``seasons``, the reflectance of Sentinel-2
    on ``wide``."""
    path = folder / "counts.tif"
    orbit = photo.collection.startswith(EARTHVIEW)
    if force or not path.exists() or not _covers(path, ground):
        fetch = _squares if orbit else _rows
        folder.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        fetch(photo, client, ground, partial)
        partial.rename(path)
    black, white = _ends(path)

    def light(box: Box) -> np.ndarray:
        with rasterio.open(path) as file:
            window = _around(box, file, 8 * file.res[0]).crop(file.height, file.width)
            counts = file.read(1, window=window)
            place, crs = file.window_transform(window), file.crs
        out = np.zeros(box.shape, np.float32)
        # Dark is not without data.
        shown = np.maximum((counts - black[0]) / (white - black[0]), 1e-4)
        reproject(
            (shown * (counts > 0)).astype(np.float32),
            out,
            src_transform=place,
            src_crs=crs,
            dst_transform=box.transform,
            dst_crs=box.crs,
            resampling=Resampling.average,
        )
        return out

    move = off(light, seasons, wide, ground.at(WORK_LEVEL)) if orbit else (0, 0)

    def read(tile: Box) -> list[np.ndarray]:
        box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
        with rasterio.open(path) as file:
            window = _around(tile, file, _OFF_M)
            window = window.crop(file.height, file.width)
            counts = file.read(window=window)
            place = Affine.translation(*move) @ file.window_transform(window)
            crs = file.crs
        shown = (counts - black) / (white - black)
        planes = np.concatenate([shown.clip(0, 1), counts.any(0, keepdims=True)])
        out = np.zeros((_BANDS + 1, *box.shape), np.float32)
        reproject(
            planes.astype(np.float32),
            out,
            src_transform=place,
            src_crs=crs,
            dst_transform=box.transform,
            dst_crs=box.crs,
            resampling=Resampling.cubic,
        )
        seen = (out[_BANDS] > 0.99).astype(np.uint8)
        bands = np.rint(to_srgb(out[:_BANDS])).astype(np.uint8) * seen
        near = [shrunk(bands[band], coarse.shape) for band in (1, 3)]
        return [np.stack([*bands[:3], seen]), np.rint(near).astype(np.uint8)]

    return read


def _around(ground: Box, file: rasterio.DatasetReader, metres: float) -> Window:
    """The whole pixels of ``file`` on ``ground`` and some ``metres`` around."""
    west, south, east, north = transform_bounds(ground.crs, file.crs, *ground.bounds)
    window = from_bounds(
        west - metres, south - metres, east + metres, north + metres, file.transform
    )
    return window.round_offsets().round_lengths()


def _covers(path: Path, ground: Box) -> bool:
    with rasterio.open(path) as file:
        window = _around(ground, file, 0)
        return (
            min(window.col_off, window.row_off) >= 0
            and window.col_off + window.width <= file.width
            and window.row_off + window.height <= file.height
        )


def _ends(path: Path) -> tuple[np.ndarray, float]:
    """The counts that are black in each band, and the one that is white in all."""
    with rasterio.open(path) as file:
        shape = _BANDS, file.height // _STEP, file.width // _STEP
        counts = file.read(out_shape=shape)
    counts = counts[:, counts.any(0)]
    black = _AIR * np.quantile(counts, _DARKEST, axis=1)
    white = float(np.quantile(counts[:3], 1 - _BRIGHTEST))
    return black.astype(np.float32)[:, None, None], white


def _kept(path: Path, crs: str, place: Affine, width: int, height: int):
    return rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=_BANDS,
        dtype="uint16",
        crs=crs,
        transform=place,
        tiled=True,
        compress="deflate",
        predictor=2,
        bigtiff="if_safer",
    )


def _squares(photo: Photo, client: httpx.Client, ground: Box, path: Path) -> None:
    """Fetch the squares of a pass of EarthView on ``ground``."""
    scene = photo.collection.removeprefix(f"{EARTHVIEW}-")
    day, zone = f"{scene[:4]}-{scene[4:6]}-{scene[6:8]}", scene.rpartition("_")[2]
    off_east, off_north = _CORNERS[zone]
    crs = f"EPSG:32{6 if zone[-1] == 'N' else 7}{zone[:-1]}"
    west, south, east, north = transform_bounds(ground.crs, crs, *ground.bounds)
    columns = range(
        int((west - _AROUND_M - off_east) // _SQUARE),
        int((east + _AROUND_M - off_east) // _SQUARE) + 1,
    )
    # A square has its corner to the north-west.
    rows = range(
        int((north + _AROUND_M - off_north) // _SQUARE) + 1,
        int((south - _AROUND_M - off_north) // _SQUARE),
        -1,
    )
    place = from_origin(
        columns[0] * _SQUARE + off_east, rows[0] * _SQUARE + off_north, 1, 1
    )
    found = 0
    with _kept(path, crs, place, len(columns) * _SQUARE, len(rows) * _SQUARE) as out:
        for (y, row), (x, column) in product(enumerate(rows), enumerate(columns)):
            corner = f"{column * _SQUARE + off_east}_{row * _SQUARE + off_north}"
            url = (
                f"{_EARTHVIEW}/zone={zone}/region={corner}/date={day}/"
                f"{scene}_{corner}_TOA.tif"
            )
            try:
                content = fetched(client, url)
            except httpx.HTTPStatusError as error:
                # The pass ends there.
                if error.response.status_code == httpx.codes.NOT_FOUND:
                    continue
                raise
            with rasterio.open(io.BytesIO(content)) as file:
                window = Window.from_slices(
                    (y * _SQUARE, (y + 1) * _SQUARE), (x * _SQUARE, (x + 1) * _SQUARE)
                )
                out.write(file.read(), window=window)
            found += 1
    if not found:
        raise DownloadError(f"{scene} has nothing on {ground}")
    log.info("%s: %d squares of %d", scene, found, len(columns) * len(rows))


def _rows(photo: Photo, client: httpx.Client, ground: Box, path: Path) -> None:
    """Fetch the rows of the photo of the MACS on ``ground``."""

    def opened(_path: str, **_how: str) -> IO[bytes]:
        return remote(client, _MACS, _PART)

    with (
        # Strip after strip, in the order of the file.
        rasterio.Env(GDAL_CACHEMAX=256, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"),
        rasterio.open(_MACS, opener=opened) as file,
    ):
        window = _around(ground, file, _AROUND_M).crop(file.height, file.width)
        width, height = window.width // _MERGED, window.height // _MERGED
        place = file.window_transform(window) @ Affine.scale(_MERGED)
        seen = False
        with _kept(path, file.crs, place, width, height) as out:
            for top in range(0, height, _ROWS):
                rows = min(_ROWS, height - top)
                first, left = window.row_off + top * _MERGED, window.col_off
                part = Window.from_slices(
                    (first, first + rows * _MERGED), (left, left + width * _MERGED)
                )
                counts = file.read(window=part)
                fine = counts.reshape(_BANDS, rows, _MERGED, width, _MERGED)
                # No mean of some data and none.
                whole = fine.any(0).all((1, 3))
                merged = np.rint(fine.mean((2, 4))).astype(np.uint16) * whole
                there = Window.from_slices((top, top + rows), (0, width))
                out.write(merged, window=there)
                seen |= bool(whole.any())
                log.info("%s: %d of %d rows", photo.collection, top + rows, height)
    if not seen:
        raise DownloadError(f"{photo.collection} has nothing on {ground}")
