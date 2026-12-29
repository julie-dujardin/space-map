"""Point clouds made from height models, where a site can get no points."""

import io
import math

import httpx
import laspy
import numpy as np
import rasterio
from pyproj import CRS
from rasterio.transform import Affine, from_origin, xy
from rasterio.windows import Window
from scipy.interpolate import LinearNDInterpolator

from space_map_data.download.downloader import DownloadError

from ..aerial import GDAL
from ..squares import Product
from .fetch import fetched, unzipped

# The classes of the points: of the surface, and of the ground.
_KINDS = 1, 2
_SIDE = 1000
# Metres over the sea: less is no height, also in files that do not say so.
_LEAST = -500
# Rows of a model that are written at once.
_ROWS = 500
_TIFF, _LAS = b"II*\0", b"LASF"


def cloud(client: httpx.Client, link: str, product: Product) -> bytes:
    """The LAZ file of a square of a ``link`` of `squares`: a point for each pixel of
    its models, that of the surface and that of the ground."""
    west, south = product.corner(link)
    header = laspy.LasHeader(version="1.4", point_format=6)
    header.offsets, header.scales = np.array([west, south, 0]), np.full(3, 0.01)
    header.add_crs(CRS(product.crs))
    surface, _, ground = link.partition("#")[0].partition("|")
    files = surface, ground or surface
    placed = from_origin(west, south + product.side, 1, 1)
    out = io.BytesIO()
    with laspy.open(out, "w", header=header, do_compress=True, closefd=False) as target:
        for file, model, kind in zip(files, product.models, _KINDS, strict=True):
            # A link can have the model twice, and the day stays open.
            url = file.format(model, model, day="{day}")
            heights, placed = _heights(client, url, west, south, placed)
            for first in range(0, len(heights), _ROWS):
                part = heights[first : first + _ROWS]
                row, column = np.nonzero(part.filled(-np.inf) > _LEAST)
                points = laspy.ScaleAwarePointRecord.zeros(row.size, header=header)
                points.x, points.y = xy(placed, first + row, column)
                points.z = part.data[row, column]
                points.classification[:] = kind
                target.write_points(points)
    return out.getvalue()


def _heights(
    client: httpx.Client, url: str, west: int, south: int, over: Affine
) -> tuple[np.ma.MaskedArray, Affine]:
    """The heights of a square, and where they are. ``over`` is where those of the
    surface are, for a ground that has only points."""
    agent = client.headers["User-Agent"]
    with rasterio.Env(GDAL_HTTP_USERAGENT=agent, **GDAL):
        # A picture or a file in an archive has the square alone.
        if "?" in url or ".zip" in url:
            with unzipped(fetched(client, url), ".tif", ".laz") as file:
                content = file.read()
            if content.startswith(_LAS):
                return _between(content, over, south)
            if not content.startswith(_TIFF):
                raise DownloadError(f"{url}: {content[:200]!r}")
            with rasterio.open(io.BytesIO(content)) as source:
                return source.read(1, masked=True), source.transform
        with rasterio.open(f"/vsicurl/{url}") as source:
            window = _window(source, west, south)
            heights = source.read(1, window=window, masked=True)
            return heights, source.window_transform(window)


def _between(
    content: bytes, over: Affine, south: int
) -> tuple[np.ma.MaskedArray, Affine]:
    """The heights between the points of a cloud, for each metre. They are in the middle
    of pixels of ``over``: a cell with a point of the ground alone would be a hole in a
    roof."""
    known, west, north = laspy.read(io.BytesIO(content)), over.c, over.f
    place = np.stack([np.asarray(known.x) - west, north - np.asarray(known.y)], 1)
    first = over.a / 2 % 1
    side = np.arange(first, north - south)
    heights = LinearNDInterpolator(place, np.asarray(known.z))(*np.meshgrid(side, side))
    placed = from_origin(west + first - 0.5, north - first + 0.5, 1, 1)
    return np.ma.masked_invalid(heights), placed


def _window(source: rasterio.DatasetReader, west: int, south: int) -> Window:
    """The pixels with their middle in a square, which can be on its edge. A file at a
    border can have only some of them."""
    left, top = ~source.transform @ (west, south + _SIDE)
    side = round(_SIDE / source.res[0])
    column, row = math.ceil(left - 0.5), math.floor(top + 0.5)
    rows, columns = (row, row + side), (column, column + side)
    window = Window.from_slices(rows, columns, boundless=True)
    return window.crop(source.height, source.width)
