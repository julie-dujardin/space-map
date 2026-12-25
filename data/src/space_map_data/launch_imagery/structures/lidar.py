"""Heights over the ground from the USGS's point clouds.

They are octrees of LAZ files in web Mercator (Entwine Point Tiles), with
heights in metres.
"""

import json
from collections.abc import Iterable
from pathlib import Path

import cv2
import httpx
import laspy
import numpy as np
from pyproj import Transformer
from rasterio.warp import transform_bounds
from scipy import ndimage

from ..grid import Box, blur
from .fetch import fetched

_BUCKET = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public"
_MERCATOR = "EPSG:3857"
# Classes of the points: the ground, and what is noise.
_GROUND, _NOISE = 2, (7, 18)
_CHUNK = 4_000_000
# Cells from a point past which the height is not known, as over water.
_REACH = 6


def node_url(dataset: str, node: str) -> str:
    return f"{_BUCKET}/{dataset}/ept-data/{node}.laz"


def nodes(client: httpx.Client, dataset: str, box: Box) -> list[str]:
    """The files of ``dataset`` with points over ``box``."""
    root = f"{_BUCKET}/{dataset}"
    left, bottom, _, right, _, _ = json.loads(fetched(client, f"{root}/ept.json"))[
        "bounds"
    ]
    west, south, east, north = transform_bounds(box.crs, _MERCATOR, *box.bounds)
    counts: dict[str, int] = {}
    found, todo = [], ["0-0-0-0"]
    while todo:
        node = todo.pop()
        depth, x, y, z = map(int, node.split("-"))
        side = (right - left) / 2**depth
        x0, y0 = left + x * side, bottom + y * side
        if x0 > east or x0 + side < west or y0 > north or y0 + side < south:
            continue
        # The hierarchy is in files too: -1 is a node that heads its own.
        if not counts or counts.get(node) == -1:
            page = fetched(client, f"{root}/ept-hierarchy/{node}.json")
            counts |= json.loads(page)
        if node not in counts:
            continue
        if counts[node] > 0:
            found.append(node)
        todo += [
            f"{depth + 1}-{2 * x + i}-{2 * y + j}-{2 * z + k}"
            for i in (0, 1)
            for j in (0, 1)
            for k in (0, 1)
        ]
    return sorted(found)


def heights(files: Iterable[Path], box: Box) -> np.ndarray:
    """Metres from the ground to the highest point in each cell of ``box``, 0
    where the lidar has none."""
    top = np.full(box.shape, -np.inf, np.float32)
    low = np.full(box.shape, np.inf, np.float32)
    to_degrees = Transformer.from_crs(_MERCATOR, box.crs, always_xy=True)
    west, _, _, north = box.bounds
    for path in files:
        with laspy.open(path) as file:
            for points in file.chunk_iterator(_CHUNK):
                lon, lat = to_degrees.transform(np.asarray(points.x), points.y)
                column = np.floor((lon - west) / box.degrees).astype(np.int64)
                row = np.floor((north - lat) / box.degrees).astype(np.int64)
                kind = np.asarray(points.classification)
                keep = (row >= 0) & (row < box.shape[0]) & ~np.isin(kind, _NOISE)
                keep &= (column >= 0) & (column < box.shape[1])
                cell = row[keep], column[keep]
                height = np.asarray(points.z, np.float32)[keep]
                np.maximum.at(top, cell, height)
                ground = kind[keep] == _GROUND
                np.minimum.at(low, tuple(at[ground] for at in cell), height[ground])
    if not np.isfinite(low).any():
        raise ValueError(f"no lidar of the ground on {box}")
    apart, nearest = ndimage.distance_transform_edt(
        ~np.isfinite(top), return_indices=True
    )
    top = top[tuple(nearest)]
    nearest = ndimage.distance_transform_edt(
        ~np.isfinite(low), return_distances=False, return_indices=True
    )
    ground = blur(cv2.medianBlur(low[tuple(nearest)], 5), 3)
    return np.where(apart < _REACH, top - ground, 0).astype(np.float32)
