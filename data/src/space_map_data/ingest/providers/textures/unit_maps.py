"""Geologic maps from the package of their publication, as a flat colour for
each unit over the whole globe.

The package is a zip. Its map is a picture, or a shapefile of the units on an
equirectangular grid.
"""

import io
import logging
import math
import zipfile
from pathlib import Path

import numpy as np
import shapefile
from PIL import Image, ImageColor
from rasterio.features import rasterize
from rasterio.transform import from_bounds

from . import config

log = logging.getLogger(__name__)

# Bump when the drawing changes, so that every map is drawn again.
RECIPE = 1
# The widest map with a 2:1 shape that the widest tier takes as it is.
_WIDTH = config.WEBP_MAX - 1
# Cells drawn for each pixel of the map, along each axis.
_SAMPLES = 2
_BAND_ROWS = 512
# Widest gap between two polygons, and between the last one and a pole, that is
# a fault of their outlines and not ground without a unit, in degrees.
_SEAM_DEG = 0.5
_POLE_DEG = 1.0


def open_units(path: Path, units: dict) -> Image.Image:
    """The map in the zip at ``path``. ``units`` is the block of the manifest
    entry: the `member` of the zip, and for a shapefile the `column` with the
    unit of a shape, the `colours` of the units, and the `bounds` of the globe
    (west, south, east, north) if they are not in degrees."""
    with zipfile.ZipFile(path) as package:
        if "column" not in units:
            picture = Image.open(io.BytesIO(package.read(units["member"])))
            size = (_WIDTH, _WIDTH // 2)
            return picture.convert("RGB").resize(size, Image.Resampling.BOX)
        stem = units["member"].removesuffix(".shp")
        shp, shx, dbf = (
            io.BytesIO(package.read(f"{stem}.{part}")) for part in ("shp", "shx", "dbf")
        )
    return draw_units(shapefile.Reader(shp=shp, shx=shx, dbf=dbf), units)


def _close_along_rows(cells: np.ndarray, reach: int) -> None:
    """Give each run of up to ``reach`` empty cells the unit beside it on its
    row. The rows wrap around."""
    rows, columns = cells.shape
    at = np.arange(columns + 2 * reach, dtype=np.int32)
    for first in range(0, rows, _BAND_ROWS):
        band = np.pad(
            cells[first : first + _BAND_ROWS], ((0, 0), (reach, reach)), "wrap"
        )
        known = band > 0
        west = np.maximum.accumulate(np.where(known, at, -len(at)), axis=1)
        east = np.where(known, at, 2 * len(at))[:, ::-1]
        east = np.minimum.accumulate(east, axis=1)[:, ::-1]
        row, column = np.nonzero(~known & (east - west <= reach))
        left, right = west[row, column], east[row, column]
        band[row, column] = band[
            row, np.where(column - left <= right - column, left, right)
        ]
        cells[first : first + _BAND_ROWS] = band[:, reach:-reach]


def _close_seams(cells: np.ndarray) -> None:
    """Give the thin gaps in ``cells``, where 0 is no unit, the unit beside
    them, and a thin cap with no unit at a pole the row beside it."""
    rows, columns = cells.shape
    reach = math.ceil(columns * _SEAM_DEG / 360)
    _close_along_rows(cells, reach)
    # Empty rows past the poles, as the columns do not wrap.
    beyond = np.pad(cells, ((reach, 0), (0, 0)))
    _close_along_rows(beyond.T, reach)
    cells[:] = beyond[reach:]
    del beyond
    cap = math.ceil(rows * _POLE_DEG / 180) + 1
    for half in (cells, cells[::-1]):
        edge = int(np.argmax(half.any(axis=1)))
        if edge <= cap:
            half[:edge] = half[edge]


def draw_units(
    shapes: shapefile.Reader, units: dict, width: int = _WIDTH
) -> Image.Image:
    """The polygons of a shapefile filled with the colours of their units, and
    grey where there is none. A thin gap between them is closed. Raises on a
    unit with no colour."""
    columns, rows = width * _SAMPLES, width // 2 * _SAMPLES
    transform = from_bounds(*units.get("bounds", (-180, -90, 180, 90)), columns, rows)
    names = list(units["colours"])
    colours = [ImageColor.getrgb(colour) for colour in units["colours"].values()]
    palette = np.array([config.NO_DATA_RGB, *colours], np.float32)
    cells = np.zeros((rows, columns), np.uint8)
    for index in range(len(shapes)):
        try:
            shape, record = shapes.shape(index), shapes.record(index)
        except shapefile.ShapefileException:
            shape = record = None
        if shape is None or record is None or not shape.points:
            log.warning("shape %d has no outline", index)
            continue
        unit = record[units["column"]]
        if unit not in units["colours"]:
            raise ValueError(f"unit {unit!r} has no colour")
        points = np.asarray(shape.points)[:, :2]
        x, y = ~transform @ (points[:, 0], points[:, 1])
        left, right = np.clip((x.min(), np.ceil(x.max())), 0, columns).astype(int)
        top, bottom = np.clip((y.min(), np.ceil(y.max())), 0, rows).astype(int)
        if left == right or top == bottom:
            continue
        # GDAL fills between the first ring and the second, and so on inwards,
        # so the rings need no sorting into outlines and holes.
        pixels = np.column_stack((x - left, y - top)).tolist()
        ends = [*shape.parts[1:], len(pixels)]
        rings = [
            pixels[start:end] for start, end in zip(shape.parts, ends, strict=True)
        ]
        inside = rasterize(
            [{"type": "Polygon", "coordinates": rings}],
            out_shape=(bottom - top, right - left),
            dtype=np.uint8,
        )
        cells[top:bottom, left:right][inside == 1] = names.index(unit) + 1
    log.info("drew %d polygons of %d units", len(shapes), len(names))
    _close_seams(cells)
    out = np.empty((width // 2, width, 3), np.uint8)
    for first in range(0, len(out), _BAND_ROWS):
        band = out[first : first + _BAND_ROWS]
        block = palette[cells[first * _SAMPLES : (first + len(band)) * _SAMPLES]]
        block = block.reshape(len(band), _SAMPLES, width, _SAMPLES, 3)
        band[:] = np.rint(block.mean(axis=(1, 3)))
    return Image.fromarray(out)
