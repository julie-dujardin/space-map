"""The scenes of WPM, the finest camera of the satellite CBERS-4A, from INPE.

A scene has a panchromatic band of 2 m, and blue, green, red and near infrared of 8 m,
each in a file of its own with the counts of the sensor. Each band sees the ground at
another moment, so the colours lie up to 10 m off the panchromatic one, not everywhere
as far. The whole scene lies off the ground, by up to 50 m in L4 and 90 m in L2, so it
is moved onto Sentinel-2.
"""

import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from typing import IO

import cv2
import httpx
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from scipy import ndimage

from space_map_data.download.downloader import DownloadError

from .grid import Box, blur, enlarged, shrunk, to_srgb
from .photo import offset
from .sites import BLOCK_LEVEL, WORK_LEVEL, WPM, Photo
from .structures.fetch import fetched, remote

log = logging.getLogger(__name__)

_STAC = "https://data.inpe.br/bdc/stac/v1/collections/CB4A-WPM-{}-DN-1/items"
_BANDS = 5
# Bytes that are read at once: the host gives 0.3 MB/s, and its files are in rows.
_PART = 1 << 20
# Metres that a scene can lie off the ground, and those around a site that are kept.
_OFF_M, _AROUND_M = 150, 200

# The side of a window that says how far a colour is off, in its pixels, and the least
# likeness and the most metres that count.
_SIDE, _ALIKE, _FAR_M = 192, 0.15, 20
# Pixels over which the light is levelled for that.
_BROAD = 6
# The blur of the colours, in pixels of the panchromatic band.
SOFT = 1.8
# The air adds light to all: what is black is this part of the count that this share of
# the ground is under. Then how much brighter than the brightest count white is, as the
# panchromatic band makes the colour of a dome brighter.
_AIR, _DARKEST, _WHITE = 0.9, 1e-5, 1.3
_MOST = 1023
# The least and the most that the panchromatic band changes a colour.
_GAINS = 0.2, 4
# At a hard edge the bands disagree, as each sees what is tall from another side: that
# makes false hues. The pixels over which the panchromatic light changes there, the
# change that halves the trust in a hue (1 is white: a tile roof in a wood has less),
# and the pixels around from which the hue comes instead. A blur past 16 pixels would
# show the edges of blocks.
_EDGE, _HARD, _AROUND = 4, 0.055, 12
# The values of Sentinel-2 for a reflectance that is white here.
_REFLECTANCE = 5000
# Pixels along a side of the ground that is compared with it at once.
_PIECE = 5120
# Pixels along a side of ground without data: in shade a count can be 0 too.
_EMPTY = 25


def reader(
    photo: Photo,
    client: httpx.Client,
    folder: Path,
    blocks: list[tuple[int, int]],
    seasons: list[np.ndarray],
    wide: Box,
    *,
    force: bool,
) -> Callable[[Box], list[np.ndarray]]:
    """What gives each of ``blocks`` of ``photo``, as a tile. ``folder`` keeps their
    ground as the scene has it, and ``seasons`` has the reflectance of Sentinel-2 on
    ``wide``."""
    ground = _bounds(wide, blocks)
    paths = [folder / f"BAND{band}.tif" for band in range(_BANDS)]
    if force or not all(path.exists() and _covers(path, ground) for path in paths):
        _download(photo, client, paths, ground)
    scene = _Scene(*paths)
    moves = {
        block: move
        for group in _groups(blocks)
        for move in [
            off(scene.light, seasons, wide, _bounds(wide, group).at(WORK_LEVEL))
        ]
        for block in group
    }

    def read(tile: Box) -> list[np.ndarray]:
        box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
        colours, seen = scene.on(box, moves[tile.tiles()[:2]])
        red, green, blue, infrared = colours
        bands = [red * seen, green * seen, blue * seen, seen]
        step = box.shape[0] // coarse.shape[0]
        near = [shrunk(band * seen, coarse.shape) for band in (green, infrared)]
        return [
            np.rint(bands).astype(np.uint8),
            np.rint(near).astype(np.uint8) * seen[::step, ::step],
        ]

    return read


def _bounds(wide: Box, blocks: list[tuple[int, int]]) -> Box:
    columns, rows = zip(*blocks, strict=True)
    ends = min(columns), min(rows), max(columns), max(rows)
    return wide.of_tiles(BLOCK_LEVEL, *ends)


def _groups(blocks: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Those that touch, together: a scene lies off one mountain as it does not off
    the next."""
    columns, rows = np.transpose(blocks)
    there = np.zeros((np.ptp(columns) + 1, np.ptp(rows) + 1), bool)
    at = columns - columns.min(), rows - rows.min()
    there[at] = True
    group, count = ndimage.label(there, np.ones((3, 3)))
    return [
        [block for block, own in zip(blocks, group[at], strict=True) if own == number]
        for number in range(1, count + 1)
    ]


def _around(ground: Box, file: rasterio.DatasetReader, metres: float) -> Window:
    """The whole pixels of a file on ``ground`` and some ``metres`` around."""
    west, south, east, north = transform_bounds(ground.crs, file.crs, *ground.bounds)
    window = from_bounds(
        west - metres, south - metres, east + metres, north + metres, file.transform
    )
    return window.round_offsets().round_lengths()


def _covers(path: Path, ground: Box) -> bool:
    with rasterio.open(path) as file:
        window = _around(ground, file, _OFF_M)
        return (
            min(window.col_off, window.row_off) >= 0
            and window.col_off + window.width <= file.width
            and window.row_off + window.height <= file.height
        )


def _download(
    photo: Photo, client: httpx.Client, paths: list[Path], ground: Box
) -> None:
    """Fetch the rows of each band over ``ground``, and keep the site's part of them."""
    day, path, row, *other = photo.collection.removeprefix(f"{WPM}-").split("_")
    level = other[0] if other else "L4"
    name = f"CBERS_4A_WPM_{day}_{path}_{row}_{level}"
    item = fetched(client, f"{_STAC.format(level)}/{name}")
    paths[0].parent.mkdir(parents=True, exist_ok=True)
    (paths[0].parent / "item.json").write_bytes(item)
    assets = json.loads(item)["assets"]
    for path in paths:
        link = assets[path.stem]["href"]

        def opened(_path: str, link: str = link, **_how: str) -> IO[bytes]:
            return remote(client, link, _PART)

        with (
            # Strip after strip, in the order of the file.
            rasterio.Env(GDAL_CACHEMAX=256, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"),
            rasterio.open(link, opener=opened) as file,
        ):
            window = _around(ground, file, _AROUND_M).crop(file.height, file.width)
            values = file.read(1, window=window)
            profile = {
                "driver": "GTiff",
                "width": window.width,
                "height": window.height,
                "count": 1,
                "dtype": file.dtypes[0],
                "crs": file.crs,
                "transform": file.window_transform(window),
                "nodata": file.nodata,
            }
        if not values.any():
            raise DownloadError(f"{name} has nothing on {ground}")
        partial = path.with_suffix(".partial")
        with rasterio.open(
            partial, "w", compress="deflate", predictor=2, tiled=True, **profile
        ) as out:
            out.write(values, 1)
        partial.rename(path)
        log.info("%s %s: %d rows", name, path.stem, window.height)


def off(
    light: Callable[[Box], np.ndarray], seasons: list[np.ndarray], wide: Box, box: Box
) -> tuple[float, float]:
    """Metres east and north from where a satellite has ``box`` to where ``seasons``
    have it. ``light`` gives what it sees on a box: 1 is white, and 0 is no data."""
    moves = []
    for y0, x0 in product(
        *(range(*ends, _PIECE) for ends in ((box.y0, box.y1), (box.x0, box.x1)))
    ):
        x1, y1 = min(x0 + _PIECE, box.x1), min(y0 + _PIECE, box.y1)
        piece = replace(box, x0=x0, y0=y0, x1=x1, y1=y1)
        seen, part = light(piece), piece.at(wide.level)
        shown = np.dstack([to_srgb(seen)] * 3)
        for season in seasons:
            near = np.maximum(season[part.within(wide)], 0) / _REFLECTANCE
            base = enlarged(to_srgb(near), part, piece)
            if move := offset(shown, seen > 0, base, piece, _OFF_M):
                moves.append(move)
    if not moves:
        raise ValueError("the scene is like the ground of no quarter")
    east, south = np.median(moves, 0)
    east, north = east * box.metres * box.shrink, -south * box.metres
    log.info("the scene goes %.1f m east and %.1f m north", east, north)
    return round(float(east), 1), round(float(north), 1)


@dataclass(frozen=True)
class _Band:
    values: np.ndarray
    transform: Affine
    crs: object
    # The count that is black.
    black: float

    @classmethod
    def of(cls, path: Path) -> _Band:
        with rasterio.open(path) as file:
            values = file.read(1)
            there = np.sort(values[values > 0][::7])
            black = _AIR * float(there[int(_DARKEST * len(there))]) if len(there) else 0
            return cls(values, file.transform, file.crs, black)


class _Scene:
    """The ground of a site in a scene."""

    def __init__(self, sharp: Path, blue: Path, green: Path, red: Path, infrared: Path):
        self._sharp = _Band.of(sharp)
        # In the order of a photo.
        self._colours = [_Band.of(path) for path in (red, green, blue, infrared)]
        empty = (self._sharp.values == 0).astype(np.uint8)
        square = np.ones((_EMPTY, _EMPTY), np.uint8)
        # Where it has data.
        self._seen = cv2.morphologyEx(empty, cv2.MORPH_OPEN, square) == 0
        self._moves = [self._off(band) for band in self._colours]

    def light(self, box: Box) -> np.ndarray:
        """The panchromatic band on ``box``: 1 is white, and 0 is no data."""
        sharp = self._sharp
        light = np.zeros(box.shape, np.float32)
        reproject(
            np.maximum(sharp.values - sharp.black, 1)
            * self._seen
            / (_WHITE * _MOST - sharp.black),
            light,
            src_transform=sharp.transform,
            src_crs=sharp.crs,
            dst_transform=box.transform,
            dst_crs=box.crs,
            resampling=Resampling.average,
        )
        return light

    def _off(self, band: _Band) -> tuple[np.ndarray, np.ndarray]:
        """How far a colour lies off the panchromatic band, in its pixels to the right
        and down, at every half ``_SIDE`` of its pixels."""
        light = self._on(band)
        height, width = light.shape
        half = _SIDE // 2
        rows, columns = (max(size // half - 1, 1) for size in (height, width))
        window = cv2.createHanningWindow((_SIDE, _SIDE), cv2.CV_32F)
        ours, theirs = _levelled(light), _levelled(band.values.astype(np.float32))
        moves = np.zeros((rows, columns, 2), np.float32)
        known = np.zeros((rows, columns), bool)
        for row, column in np.ndindex(rows, columns):
            part = np.s_[
                row * half : row * half + _SIDE, column * half : column * half + _SIDE
            ]
            if ours[part].shape != window.shape:
                continue
            move, alike = cv2.phaseCorrelate(ours[part], theirs[part], window)
            moves[row, column] = move
            known[row, column] = (
                alike > _ALIKE and math.hypot(*move) * band.transform.a < _FAR_M
            )
        if not known.any():
            raise ValueError("a colour is nowhere like the panchromatic band")
        usual = np.median(moves[known], 0)
        moves[~known] = usual
        log.info("a colour lies %s m off", (usual * band.transform.a).round(1))
        right, down = (
            blur(cv2.medianBlur(moves[..., axis].copy(), 3), 0.7) for axis in (0, 1)
        )
        return right, down

    def _on(self, band: _Band) -> np.ndarray:
        """The panchromatic band on the pixels of a colour."""
        out = np.zeros(band.values.shape, np.float32)
        reproject(
            self._sharp.values.astype(np.float32),
            out,
            src_transform=self._sharp.transform,
            src_crs=self._sharp.crs,
            dst_transform=band.transform,
            dst_crs=band.crs,
            resampling=Resampling.average,
        )
        return out

    def on(
        self, box: Box, move: tuple[float, float] = (0, 0)
    ) -> tuple[np.ndarray, np.ndarray]:
        """Red, green, blue and near infrared on ``box``, 0..255, and where there is
        data. The scene goes ``move`` metres east and north."""
        sharp = self._sharp
        placed = Affine.translation(*move) @ sharp.transform
        west, south, east, north = transform_bounds(box.crs, sharp.crs, *box.bounds)
        pad = 64
        x0, y1 = (int(at) for at in ~placed @ (west, south))
        x1, y0 = (int(at) for at in ~placed @ (east, north))
        height, width = sharp.values.shape
        rows = np.arange(max(y0 - pad, 0), min(y1 + pad, height))
        columns = np.arange(max(x0 - pad, 0), min(x1 + pad, width))
        shape = 4, *box.shape
        if not len(rows) or not len(columns):
            return np.zeros(shape, np.float32), np.zeros(box.shape, np.uint8)
        part = np.s_[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
        light = np.maximum(sharp.values[part].astype(np.float32) - sharp.black, 1)
        gain = np.clip(light / blur(light, SOFT), *_GAINS)
        *colours, infrared = (
            self._coloured(band, *moves, rows, columns)
            for band, moves in zip(self._colours, self._moves, strict=True)
        )
        colours = _calmed(np.dstack(colours), light).transpose(2, 0, 1)
        planes = [*(colours * gain), infrared * gain, self._seen[part]]
        out = np.zeros((5, *box.shape), np.float32)
        reproject(
            np.stack(planes).astype(np.float32),
            out,
            src_transform=placed @ Affine.translation(int(columns[0]), int(rows[0])),
            src_crs=sharp.crs,
            dst_transform=box.transform,
            dst_crs=box.crs,
            resampling=Resampling.cubic,
        )
        return to_srgb(np.clip(out[:4], 0, 1)), (out[4] > 0.99).astype(np.uint8)

    def _coloured(
        self,
        band: _Band,
        right: np.ndarray,
        down: np.ndarray,
        rows: np.ndarray,
        columns: np.ndarray,
    ) -> np.ndarray:
        """A colour on some pixels of the panchromatic band, as light from 0 to 1."""
        # The same metres on both.
        x, y = np.meshgrid(columns + 0.5, rows + 0.5)
        x, y = ~band.transform @ self._sharp.transform @ (x, y)
        x, y = (at.astype(np.float32) - 0.5 for at in (x, y))
        # The middle of the first window is a whole half from the corner.
        half = _SIDE / 2
        across, along = (x - half) / half, (y - half) / half
        x, y = (
            value
            + cv2.remap(
                move,
                across,
                along,
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            for value, move in ((x, right), (y, down))
        )
        values = cv2.remap(
            band.values.astype(np.float32),
            x,
            y,
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )
        white = _WHITE * _MOST - band.black
        return np.maximum(values - band.black, 0) / white


def _calmed(colours: np.ndarray, light: np.ndarray) -> np.ndarray:
    """``colours`` with the hue of the ground around at the hard edges of the
    panchromatic ``light``."""
    light = light / (_WHITE * _MOST)
    middle = blur(light, _EDGE)
    change = np.maximum(blur(light**2, _EDGE) - middle**2, 0)
    trust = (1 / (1 + (change / _HARD**2) ** 2))[..., None]
    grey = colours.mean(-1, keepdims=True)
    # Over a whole building its false hues even out.
    near = blur(colours * np.maximum(trust, 0.1), _AROUND)
    steady = grey * near / np.maximum(near.mean(-1, keepdims=True), 1e-6)
    return trust * colours + (1 - trust) * steady


def _levelled(light: np.ndarray) -> np.ndarray:
    light = np.log(np.maximum(light, 1))
    return light - blur(light, _BROAD)
