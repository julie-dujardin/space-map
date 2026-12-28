"""Point clouds made from height models, where a site can get no points."""

import io
import math

import laspy
import numpy as np
import rasterio
from pyproj import CRS
from rasterio.transform import xy
from rasterio.windows import Window

from ..aerial import GDAL

# The classes of the points: of the surface, and of the ground.
_KINDS = 1, 2
_SIDE = 1000


def cloud(agent: str, link: str, models: tuple[str, ...]) -> bytes:
    """The LAZ file of a square kilometre of a ``link`` of `squares`: a point for each
    pixel of its ``models``, that of the surface and that of the ground."""
    url, _, square = link.partition("#")
    west, south = (int(edge) * _SIDE for edge in square.split("_"))
    parts = []
    with rasterio.Env(GDAL_HTTP_USERAGENT=agent, **GDAL):
        for model, kind in zip(models, _KINDS, strict=True):
            with rasterio.open(f"/vsicurl/{url.format(model)}") as source:
                crs = source.crs
                window = _window(source, west, south)
                heights = source.read(1, window=window, masked=True)
                placed = source.window_transform(window)
            row, column = np.nonzero(~np.ma.getmaskarray(heights))
            height = heights.data[row, column]
            parts.append((*xy(placed, row, column), height, np.full(row.size, kind)))
    x, y, z, kinds = map(np.concatenate, zip(*parts, strict=True))
    header = laspy.LasHeader(version="1.4", point_format=6)
    header.offsets, header.scales = np.array([west, south, 0]), np.full(3, 0.01)
    header.add_crs(CRS(crs))
    points = laspy.LasData(header)
    points.x, points.y, points.z = x, y, z
    points.classification = kinds
    out = io.BytesIO()
    points.write(out, do_compress=True)
    return out.getvalue()


def _window(source: rasterio.DatasetReader, west: int, south: int) -> Window:
    """The pixels with their middle in a square, which can be on its edge."""
    left, top = ~source.transform @ (west, south + _SIDE)
    side = round(_SIDE / source.res[0])
    column, row = math.ceil(left - 0.5), math.floor(top + 0.5)
    return Window.from_slices((row, row + side), (column, column + side))
