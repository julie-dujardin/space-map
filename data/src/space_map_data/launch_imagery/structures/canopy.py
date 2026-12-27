"""Heights of trees where no open lidar is: a model of Meta and the WRI read them
from satellite images, in cells of a metre.

It knows no buildings: near trees it gives some of them a height.
"""

from collections.abc import Iterable
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds

from ..grid import Box

DATASET = "dinov3_global_chm_v2_ml3"
_URL = (
    "https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/global/"
    f"{DATASET}/chm/{{}}.tif"
)
_MERCATOR, _EDGE_M = "EPSG:3857", 20_037_508.342789244
# The zoom of the web map whose tiles its files are, and cells around the ground.
_ZOOM, _AROUND = 10, 8


def files_over(box: Box) -> list[str]:
    """The quadkeys of the files that ``box`` touches."""
    west, south, east, north = transform_bounds(box.crs, _MERCATOR, *box.bounds)
    side = 2 * _EDGE_M / (1 << _ZOOM)
    return [
        "".join(
            str((x >> bit & 1) + 2 * (y >> bit & 1)) for bit in reversed(range(_ZOOM))
        )
        for y in range(
            int((_EDGE_M - north) // side), int((_EDGE_M - south) // side) + 1
        )
        for x in range(int((west + _EDGE_M) // side), int((east + _EDGE_M) // side) + 1)
    ]


def fetch(agent: str, key: str, box: Box) -> bytes:
    """The part of a file on ``box``, as a GeoTIFF."""
    with (
        rasterio.Env(
            GDAL_HTTP_USERAGENT=agent,
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            GDAL_HTTP_MAX_RETRY=5,
            GDAL_HTTP_RETRY_DELAY=5,
        ),
        rasterio.open(f"/vsicurl/{_URL.format(key)}") as source,
    ):
        bounds = transform_bounds(box.crs, source.crs, *box.bounds)
        top, left = source.index(bounds[0], bounds[3])
        bottom, right = source.index(bounds[2], bounds[1])
        rows, columns = (
            (max(first - _AROUND, 0), min(last + _AROUND, size))
            for first, last, size in (
                (top, bottom, source.height),
                (left, right, source.width),
            )
        )
        moved = Affine.translation(columns[0], rows[0])
        profile = source.profile | {
            "width": columns[1] - columns[0],
            "height": rows[1] - rows[0],
            "transform": source.transform @ moved,
        }
        with MemoryFile() as memory:
            with memory.open(**profile) as out:
                out.write(source.read(window=(rows, columns)))
            return memory.read()


def cells(files: Iterable[Path], box: Box, off: tuple[float, float]) -> np.ndarray:
    """As `lidar.cells`: the metres of the trees, over ground at 0. The files
    have them ``off`` metres east and north of their place."""
    east, north = off
    moved = Affine.translation(east / (box.metres * box.shrink), -north / box.metres)
    height, width = box.shape
    top = np.zeros(box.shape, np.float32)
    for path in files:
        with (
            rasterio.open(path) as source,
            WarpedVRT(
                source,
                crs=box.crs,
                transform=box.transform @ moved,
                width=width,
                height=height,
                resampling=Resampling.bilinear,
                dtype="float32",
            ) as view,
        ):
            np.maximum(top, view.read(1), out=top)
    return np.stack([top, np.zeros_like(top)])
