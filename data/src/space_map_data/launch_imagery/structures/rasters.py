"""Point clouds made from height models, where a site can get no points."""

import io

import laspy
import numpy as np
import rasterio
from pyproj import CRS
from rasterio.transform import xy
from rasterio.windows import from_bounds

from ..aerial import GDAL

# The classes of the points: of the surface, and of the ground.
_SURFACE, _GROUND = 1, 2
_SIDE = 1000


def cloud(agent: str, link: str) -> bytes:
    """The LAZ file of a square kilometre of a ``link`` of `squares`: a point of the
    surface and one of the ground for each metre."""
    models, _, square = link.partition("#")
    west, south = (int(edge) * _SIDE for edge in square.split("_"))
    parts = []
    with rasterio.Env(GDAL_HTTP_USERAGENT=agent, **GDAL):
        for model, kind in (("dsm", _SURFACE), ("dtm", _GROUND)):
            with rasterio.open(f"/vsicurl/{models.format(model)}") as source:
                crs = source.crs
                window = from_bounds(
                    west, south, west + _SIDE, south + _SIDE, source.transform
                )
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
