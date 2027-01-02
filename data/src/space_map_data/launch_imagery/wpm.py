"""The scenes of WPM, the finest camera of the satellite CBERS-4A, from INPE.

A scene has a panchromatic band of 2 m, and blue, green, red and near infrared of 8 m,
each in a file of its own with the counts of the sensor. Each band sees the ground at
another moment, so the colours lie up to 10 m off the panchromatic one, not everywhere
as far. The whole scene lies off the ground, by up to 50 m in L4, so it is moved onto
Sentinel-2. L2 knows no heights: on a mountain of 3000 m its colours are 26 m off and
the scene 250 m, by other metres in each valley.
"""

import json
import logging
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial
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
from space_map_data.export.sidecar_io import write_atomic

from .grid import Box, blur, enlarged, shrunk, to_srgb
from .photo import edges, offset
from .sites import BLOCK_LEVEL, WORK_LEVEL, WPM, Photo
from .structures.fetch import fetched, remote

log = logging.getLogger(__name__)

_STAC = "https://data.inpe.br/bdc/stac/v1/collections/CB4A-WPM-{}-DN-1/items"
_BANDS = 5
# Bytes that are read at once: the host gives 0.3 MB/s, and its files are in rows.
_PART = 1 << 20
# Metres that a scene can lie off the ground, and how many more are kept around a site.
_OFF_M, _MORE_M = {"L4": 150, "L2": 300}, 50
# The side of a window that says how far the heights of a place move a scene, in pixels
# of `WORK_LEVEL`, the most metres, and those by which the quarters can differ.
_NEAR, _RELIEF_M, _AGREE_M = 256, 50, 3

# The side of a window that says how far a colour is off, in its pixels, and the least
# likeness and the most metres that count.
_SIDE, _ALIKE, _FAR_M = 192, 0.15, {"L4": 20, "L2": 40}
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
# The same for a colour, and how far its hue reaches from where it ends.
_EMPTY_COLOUR, _HUE = 7, 9
# The moves of the blocks that were made, beside the bands.
_MOVES = "moves.json"
# The end of the name of the folder with the blocks. A change here that alters them
# needs another one.
MARK = ""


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
    _, level = _named(photo)
    most = _OFF_M[level]
    if force or not all(
        path.exists() and _covers(path, ground, most) for path in paths
    ):
        _download(photo, client, paths, ground)
    scene = _Scene(*paths, far=_FAR_M[level])
    moves = {} if force else kept_moves(folder)
    reliefs = {}
    for group in _groups(blocks):
        part = _bounds(wide, group).at(WORK_LEVEL)
        # A block that comes later goes with those beside it.
        there = [moves[block] for block in group if block in moves]
        move = there[0] if there else off(scene.light, seasons, wide, part, most)
        moves |= {block: moves.get(block, move) for block in group}
        if level == "L2":
            for own in {moves[block] for block in group}:
                light = partial(scene.light, move=own)
                relief = _relief(light, seasons, wide, part)
                reliefs |= {block: relief for block in group if moves[block] == own}
    keep_moves(folder, moves)

    def read(tile: Box) -> list[np.ndarray]:
        box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
        block = tile.tiles()[:2]
        colours, seen = scene.on(box, moves[block], reliefs.get(block))
        red, green, blue, infrared = colours
        bands = [red * seen, green * seen, blue * seen, seen]
        step = box.shape[0] // coarse.shape[0]
        near = [shrunk(band * seen, coarse.shape) for band in (green, infrared)]
        return [
            np.rint(bands).astype(np.uint8),
            np.rint(near).astype(np.uint8) * seen[::step, ::step],
        ]

    return read


def kept_moves(folder: Path) -> dict[tuple[int, int], tuple[float, float]]:
    """Metres east and north that each block of a scene went."""
    if not (path := folder / _MOVES).exists():
        return {}
    return {
        (column, row): (east, north)
        for column, row, east, north in json.loads(path.read_text())
    }


def keep_moves(folder: Path, moves: dict[tuple[int, int], tuple[float, float]]) -> None:
    rows = [[*map(int, block), *move] for block, move in sorted(moves.items())]
    write_atomic(folder / _MOVES, json.dumps(rows).encode())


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


def _named(photo: Photo) -> tuple[str, str]:
    """The name of its scene, and its level."""
    day, path, row, *other = photo.collection.removeprefix(f"{WPM}-").split("_")
    level = other[0] if other else "L4"
    return f"CBERS_4A_WPM_{day}_{path}_{row}_{level}", level


def _covers(path: Path, ground: Box, metres: float) -> bool:
    with rasterio.open(path) as file:
        window = _around(ground, file, metres)
        return (
            min(window.col_off, window.row_off) >= 0
            and window.col_off + window.width <= file.width
            and window.row_off + window.height <= file.height
        )


def _download(
    photo: Photo, client: httpx.Client, paths: list[Path], ground: Box
) -> None:
    """Fetch the rows of each band over ``ground``, and keep the site's part of them."""
    name, level = _named(photo)
    around = _OFF_M[level] + _MORE_M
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
            window = _around(ground, file, around).crop(file.height, file.width)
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
    light: Callable[[Box], np.ndarray],
    seasons: list[np.ndarray],
    wide: Box,
    box: Box,
    most: float = _OFF_M["L4"],
) -> tuple[float, float]:
    """Metres east and north from where a satellite has ``box`` to where ``seasons``
    have it, ``most`` at most. ``light`` gives what it sees on a box: 1 is white, and 0
    is no data."""
    moves = []
    for y0, x0 in product(
        *(range(*ends, _PIECE) for ends in ((box.y0, box.y1), (box.x0, box.x1)))
    ):
        x1, y1 = min(x0 + _PIECE, box.x1), min(y0 + _PIECE, box.y1)
        piece = replace(box, x0=x0, y0=y0, x1=x1, y1=y1)
        seen = light(piece)
        shown = np.dstack([to_srgb(seen)] * 3)
        for base in _bases(seasons, wide, piece):
            if move := offset(shown, seen > 0, base, piece, most):
                moves.append(move)
    if not moves:
        raise ValueError("the scene is like the ground of no quarter")
    east, south = np.median(moves, 0)
    right, up = east * box.metres * box.shrink, -south * box.metres
    east, north = box.to_ground(np.array([right, up])).tolist()
    log.info("the scene goes %.1f m east and %.1f m north", east, north)
    return round(east, 1), round(north, 1)


def _bases(seasons: list[np.ndarray], wide: Box, box: Box) -> Iterator[np.ndarray]:
    """Each of ``seasons`` on ``box``."""
    part = box.at(wide.level)
    for season in seasons:
        near = np.maximum(season[part.within(wide)], 0) / _REFLECTANCE
        yield enlarged(to_srgb(near), part, box)


@dataclass(frozen=True)
class _Relief:
    """Pixels of ``box`` to the right and down that the heights still move a scene, in
    windows of ``_NEAR`` at every half of it."""

    box: Box
    moves: np.ndarray

    def laid(self, planes: np.ndarray, box: Box, pad: int) -> np.ndarray:
        """``planes``, which have ``pad`` pixels around ``box``, where they belong."""
        scale, half = 2 ** (box.level - self.box.level), _NEAR // 2
        x, y = (
            (np.arange(start, end, dtype=np.float32) + 0.5) / scale - own
            for start, end, own in (
                (box.x0, box.x1, self.box.x0),
                (box.y0, box.y1, self.box.y0),
            )
        )
        across, along = np.meshgrid(x / half - 1, y / half - 1)
        moves = scale * cv2.remap(
            self.moves, across, along, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )
        rows, columns = np.indices(box.shape, np.float32) + pad
        x, y = columns - moves[..., 0], rows - moves[..., 1]
        return np.stack([cv2.remap(plane, x, y, cv2.INTER_CUBIC) for plane in planes])


def _relief(
    light: Callable[[Box], np.ndarray], seasons: list[np.ndarray], wide: Box, box: Box
) -> _Relief:
    """What is left on ``box`` of a scene that `off` has moved. The sides of a block are
    whole windows, so blocks that come later do not shift those of the others."""
    half = _NEAR // 2
    rows, columns = (max(size // half - 1, 1) for size in box.shape)
    window = cv2.createHanningWindow((_NEAR, _NEAR), cv2.CV_32F)
    found = np.full((len(seasons), rows, columns, 2), np.nan, np.float32)
    for row in range(rows):
        top = box.y0 + row * half
        strip = replace(box, y0=top, y1=top + _NEAR)
        seen = light(strip)
        ours = edges(np.dstack([to_srgb(seen)] * 3), box)
        for season, base in enumerate(_bases(seasons, wide, strip)):
            theirs = edges(base, box)
            for column in range(columns):
                part = np.s_[:, column * half : column * half + _NEAR]
                if not seen[part].all():
                    continue
                left, alike = cv2.phaseCorrelate(ours[part], theirs[part], window)
                if alike > _ALIKE and math.hypot(*left) * box.metres < _RELIEF_M:
                    found[season, row, column] = left
    moves = np.zeros((rows, columns, 2), np.float32)
    some = np.isfinite(found[..., 0]).any(0)
    moves[some] = np.nanmedian(found[:, some], 0)
    # The waves of a sea are like those of one quarter by chance.
    spread = np.hypot(*np.moveaxis(found - moves, -1, 0)) * box.metres
    known = (spread < _AGREE_M).sum(0) >= min(2, len(seasons))
    if known.any():
        nearest = ndimage.distance_transform_edt(
            ~known, return_distances=False, return_indices=True
        )
        moves = moves[tuple(nearest)]
        right, down = (cv2.medianBlur(moves[..., axis].copy(), 3) for axis in (0, 1))
        moves = np.dstack([blur(right, 0.7), blur(down, 0.7)])
    else:
        moves[:] = 0
    metres = np.hypot(moves[..., 0], moves[..., 1]) * box.metres
    log.info("its heights move it by up to %.1f m more", metres.max())
    return _Relief(box, moves)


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

    def __init__(
        self,
        sharp: Path,
        blue: Path,
        green: Path,
        red: Path,
        infrared: Path,
        far: float,
    ):
        """A colour lies ``far`` metres off the panchromatic band at most."""
        self._far = far
        self._sharp = _Band.of(sharp)
        # In the order of a photo.
        self._colours = [_Band.of(path) for path in (red, green, blue, infrared)]
        empty = (self._sharp.values == 0).astype(np.uint8)
        square = np.ones((_EMPTY, _EMPTY), np.uint8)
        # Where it has data.
        self._seen = cv2.morphologyEx(empty, cv2.MORPH_OPEN, square) == 0
        self._shown = [_ends(band.values) for band in self._colours]
        self._moves = [self._off(band) for band in self._colours]

    def light(self, box: Box, move: tuple[float, float] = (0, 0)) -> np.ndarray:
        """The panchromatic band on ``box``: 1 is white, and 0 is no data. It goes
        ``move`` metres east and north."""
        sharp = self._sharp
        light = np.zeros(box.shape, np.float32)
        reproject(
            np.maximum(sharp.values - np.float32(sharp.black), 1)
            * self._seen
            / (_WHITE * _MOST - sharp.black),
            light,
            src_transform=Affine.translation(*move) @ sharp.transform,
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
                alike > _ALIKE and math.hypot(*move) * band.transform.a < self._far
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
        self,
        box: Box,
        move: tuple[float, float] = (0, 0),
        relief: _Relief | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Red, green, blue and near infrared on ``box``, 0..255, and where there is
        data. The scene goes ``move`` metres east and north, and then by ``relief``."""
        edge = math.ceil(_RELIEF_M / box.metres) + 2 if relief else 0
        planes = self._planes(box.grown(edge), move)
        if relief:
            planes = relief.laid(planes, box, edge)
        return to_srgb(np.clip(planes[:4], 0, 1)), (planes[4] > 0.99).astype(np.uint8)

    def _planes(self, box: Box, move: tuple[float, float]) -> np.ndarray:
        """Those of `on` as light, without relief."""
        sharp = self._sharp
        placed = Affine.translation(*move) @ sharp.transform
        west, south, east, north = transform_bounds(box.crs, sharp.crs, *box.bounds)
        pad = 64
        x0, y1 = (int(at) for at in ~placed @ (west, south))
        x1, y0 = (int(at) for at in ~placed @ (east, north))
        height, width = sharp.values.shape
        rows = np.arange(max(y0 - pad, 0), min(y1 + pad, height))
        columns = np.arange(max(x0 - pad, 0), min(x1 + pad, width))
        out = np.zeros((5, *box.shape), np.float32)
        if not len(rows) or not len(columns):
            return out
        part = np.s_[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
        light = np.maximum(sharp.values[part].astype(np.float32) - sharp.black, 1)
        gain = np.clip(light / blur(light, SOFT), *_GAINS)
        *colours, infrared = (
            self._coloured(band, *moves, rows, columns)
            for band, moves in zip(self._colours, self._moves, strict=True)
        )
        seen = self._seen[part]
        for band, shown in zip(self._colours, self._shown, strict=True):
            if not shown.all():
                seen = seen & self._within(band, shown, rows, columns)
        colours = _calmed(np.dstack(colours), light).transpose(2, 0, 1)
        planes = [*(colours * gain), infrared * gain, seen]
        reproject(
            np.stack(planes).astype(np.float32),
            out,
            src_transform=placed @ Affine.translation(int(columns[0]), int(rows[0])),
            src_crs=sharp.crs,
            dst_transform=box.transform,
            dst_crs=box.crs,
            resampling=Resampling.cubic,
        )
        return out

    def _within(
        self, band: _Band, shown: np.ndarray, rows: np.ndarray, columns: np.ndarray
    ) -> np.ndarray:
        """Where some pixels of the panchromatic band are on those ``shown`` of a
        colour."""
        x, y = (at.astype(np.float32) for at in self._places(band, rows, columns))
        near = cv2.remap(
            shown.astype(np.uint8),
            x,
            y,
            cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_REPLICATE,
        )
        return near > 0

    def _places(
        self, band: _Band, rows: np.ndarray, columns: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The same metres on a colour as pixels of the panchromatic band have."""
        x, y = np.meshgrid(columns + 0.5, rows + 0.5)
        x, y = ~band.transform @ self._sharp.transform @ (x, y)
        return x - 0.5, y - 0.5

    def _coloured(
        self,
        band: _Band,
        right: np.ndarray,
        down: np.ndarray,
        rows: np.ndarray,
        columns: np.ndarray,
    ) -> np.ndarray:
        """A colour on some pixels of the panchromatic band, as light from 0 to 1."""
        x, y = (at.astype(np.float32) for at in self._places(band, rows, columns))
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


def _ends(values: np.ndarray) -> np.ndarray:
    """Where a colour has data: the bands of a scene do not end at the same place. A
    dark lake inside has a count of 0 too."""
    empty = (values == 0).astype(np.uint8)
    square = np.ones((_EMPTY_COLOUR, _EMPTY_COLOUR), np.uint8)
    found, _ = ndimage.label(cv2.morphologyEx(empty, cv2.MORPH_OPEN, square))
    edges = np.concatenate([found[0], found[-1], found[:, 0], found[:, -1]])
    past = np.isin(found, np.setdiff1d(edges, 0)).astype(np.uint8)
    return cv2.dilate(past, np.ones((2 * _HUE + 1,) * 2, np.uint8)) == 0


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
