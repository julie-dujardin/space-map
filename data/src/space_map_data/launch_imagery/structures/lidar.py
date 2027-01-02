"""Heights over the ground from point clouds, in metres.

Those of the USGS are octrees of LAZ files in web Mercator (Entwine Point
Tiles). OpenTopography has those of New Zealand, a LAZ file for each sheet of
its map, `squares` those with a file for each square kilometre, and `..sheets` those
of Poland.
"""

import io
import json
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

import cv2
import httpx
import laspy
import numpy as np
import shapely
from laspy.header import Version
from pyproj import CRS, Transformer
from pyproj.enums import TransformDirection
from scipy import ndimage
from shapely import Polygon

from space_map_data.download.downloader import DownloadError

from .. import sheets
from ..aerial import nz_sheets
from ..grid import Box, blur
from ..squares import Product, cloud
from . import act, rasters
from .fetch import ZIP, fetched, unzipped

_BUCKET = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public"
_MERCATOR = "EPSG:3857"
# A cloud that `squares` does not have: only those of the USGS name no projection.
_OTHER = Product(_MERCATOR, "", lambda _client, _bounds: iter(()))
# The one of Washington has the ground where strips overlap in 18.
_OVERLAPPING = {
    "USGS_LPC_MD_VA_Sandy_NCR_2014_LAS_2015": replace(
        _OTHER, ground=(2, 18), noise=(7, 23)
    )
}
_SHEETS_BUCKET = "https://opentopography.s3.sdsc.edu/pc-bulk"
# The clouds in sheets, with the scale of those and the names of their files.
_SHEETS = {
    "NZ23_Hawkes": (1000, "CL2_{0}_2023_{1}_{2}"),
    "NZ16_Canterbury": (2000, "CL2_{0}_2016_{1}_{2}"),
    "NZ24_Auckland2": (1000, "CL2_{0}_2024_{1}_{2}"),
    "NZ21_South": (1000, "CL2_{0}_2020_{1}_{2}"),
}
_CHUNK = 4_000_000
# The share of the side of a box that is read around it: its edges are not straight in
# the projection of a file.
_ROOM = 0.05
# The least side of the nodes that all ground has, in metres of web Mercator:
# with them it has some four points for each square metre. And the degrees
# around a building that have the smaller ones too.
_LEAST_NODE_M, _BESIDE_DEG = 100, 3e-4
# Cells from a point past which the height is not known, as over water.
_REACH = 6
# Cells from a point past which a survey ends.
_GAP = 25
# Metres from the last point of the ground to where that of a site ends.
_REACH_M = 100


def fetch(client: httpx.Client, dataset: str, listed: dict, node: str) -> bytes:
    """The LAZ file of a node of a `listing`."""
    if dataset == act.DATASET:
        return act.fetch(client, node)
    if "places" in listed:
        link, _, crs = listed["links"][node].partition("#")
        return _placed(fetched(client, link), crs, bare=True)
    if product := cloud(dataset):
        link = listed["links"][node]
        if product.models:
            return rasters.cloud(client, link, product)
        content = fetched(client, link)
        if product.bare or content.startswith(ZIP):
            return _placed(content, product.crs, bare=product.bare)
        return content
    if dataset in _SHEETS:
        return fetched(client, f"{_SHEETS_BUCKET}/{dataset}/{node}.laz")
    return fetched(client, f"{_BUCKET}/{dataset}/ept-data/{node}.laz")


def _placed(content: bytes, crs: str, *, bare: bool) -> bytes:
    """A point cloud, maybe in a zip archive, as LAZ that says its projection. One that
    is ``bare`` does not say it, or not well."""
    out = io.BytesIO()
    with (
        unzipped(content, ".las", ".laz") as file,
        laspy.open(file, closefd=False) as source,
    ):
        header = source.header
        if header.are_points_compressed and not bare:
            file.seek(0)
            return file.read()
        header.add_crs(CRS(crs))
        if header.version.minor < 2:
            # laspy reads the older ones, and writes none.
            header.version = Version(1, 2)
        with laspy.open(
            out, "w", header=header, do_compress=True, closefd=False
        ) as target:
            for part in source.chunk_iterator(_CHUNK):
                target.write_points(part)
    return out.getvalue()


def has_small_nodes(dataset: str) -> bool:
    """Whether a `listing` of it depends on what is built: the others have whole files
    of squares or sheets."""
    sheet = dataset in _SHEETS or dataset.partition("-")[0] == sheets.DATASET
    return not (cloud(dataset) or sheet)


def listing(
    client: httpx.Client, dataset: str, ground: list[Box], built: np.ndarray
) -> dict:
    """The ``nodes`` of ``dataset`` with points over ``ground``, and the
    ``bounds`` of the first of them, or the ``dataset`` for one in sheets or
    squares, and the ``links`` of the latter, with their ``places`` in degrees where
    the names do not say them. Only what is ``built``, some shapes in degrees, has the
    smallest nodes: they hold two of three points."""
    if product := cloud(dataset):
        return _squares(client, dataset, product, ground)
    if dataset.partition("-")[0] == sheets.DATASET:
        return _indexed(client, dataset, ground)
    if dataset in _SHEETS:
        return {"dataset": dataset, "nodes": _sheets(client, dataset, ground)}
    root = f"{_BUCKET}/{dataset}"
    bounds = json.loads(fetched(client, f"{root}/ept.json"))["bounds"]
    wide = _tree([shapely.box(*box.edges) for box in ground])
    fine = _tree(shapely.buffer(built, _BESIDE_DEG))
    counts: dict[str, int] = {}
    found, todo = [], ["0-0-0-0"]
    while todo:
        node = todo.pop()
        square = _square(bounds, node)
        west, _, east, _ = square.bounds
        near = wide if east - west >= _LEAST_NODE_M else fine
        if not len(near.query(square)):
            continue
        # The hierarchy is in files too: -1 is a node that heads its own.
        if not counts or counts.get(node) == -1:
            page = fetched(client, f"{root}/ept-hierarchy/{node}.json")
            counts |= json.loads(page)
        if node not in counts:
            continue
        if counts[node] > 0:
            found.append(node)
        depth, x, y, z = map(int, node.split("-"))
        todo += [
            f"{depth + 1}-{2 * x + i}-{2 * y + j}-{2 * z + k}"
            for i in (0, 1)
            for j in (0, 1)
            for k in (0, 1)
        ]
    if not found:
        raise DownloadError(f"{dataset} has no points there")
    return {"bounds": bounds, "nodes": sorted(found)}


def _squares(
    client: httpx.Client, dataset: str, product: Product, ground: list[Box]
) -> dict:
    """The files of ``dataset`` over ``ground``, which its name can have the year of."""
    year = dataset.partition("-")[2]
    links = {
        file.name: file.url
        for file in product.files(client, *ground)
        if file.year == int(year or 0)
    }
    if not links:
        raise DownloadError(f"{dataset} has no points there")
    return {"dataset": dataset, "nodes": sorted(links), "links": links}


def _indexed(client: httpx.Client, dataset: str, ground: list[Box]) -> dict:
    """The files of Poland over ``ground``. Their projections follow the links."""
    year = int(dataset.rpartition("-")[2])
    found = sheets.sheets(client, sheets.CLOUDS, year, ground)
    listed = {
        "dataset": dataset,
        "nodes": [sheet.name for sheet in found],
        "links": {sheet.name: f"{sheet.url}#{sheet.crs}" for sheet in found},
        "places": {sheet.name: sheet.bounds for sheet in found},
    }
    nodes = {node for box in ground for node in nodes_over(listed, box)}
    if not nodes:
        raise DownloadError(f"{dataset} has no points there")
    return listed | {"nodes": sorted(nodes)}


def _sheets(client: httpx.Client, dataset: str, ground: list[Box]) -> list[str]:
    """The files of ``dataset`` over ``ground``: the sea has none."""
    wanted = {name for box in ground for name in _named(dataset, box)}
    there: set[str] = set()
    # Without the column of a name: a row has fewer files than an answer holds.
    for row in sorted({name[:-2] for name in wanted}):
        query = f"{_SHEETS_BUCKET}?list-type=2&prefix={dataset}/{row}"
        there.update(re.findall(r"/(\w+)\.laz</Key>", fetched(client, query).decode()))
    if not wanted & there:
        raise DownloadError(f"{dataset} has no points there")
    return sorted(wanted & there)


def _named(dataset: str, box: Box) -> list[str]:
    """The names of the files of ``dataset`` for the sheets on ``box``."""
    scale, name = _SHEETS[dataset]
    return [name.format(*sheet.split("_")) for sheet in nz_sheets(box, scale)]


def nodes_over(listed: dict, box: Box) -> list[str]:
    """Those of a `listing` that can have points on ``box``."""
    if "places" in listed:
        here, places = shapely.box(*box.edges), listed["places"]
        return [
            node
            for node in listed["nodes"]
            if here.intersects(shapely.box(*places[node]))
        ]
    if product := cloud(listed.get("dataset", "")):
        return product.over(listed["nodes"], box)
    if "dataset" in listed:
        return sorted({*listed["nodes"]}.intersection(_named(listed["dataset"], box)))
    ground = _tree([shapely.box(*box.edges)])
    squares = [_square(listed["bounds"], node) for node in listed["nodes"]]
    return [listed["nodes"][index] for index in np.unique(ground.query(squares)[0])]


def _square(bounds: list[float], node: str) -> Polygon:
    """The ground of a node, in web Mercator."""
    left, bottom, _, right, _, _ = bounds
    depth, x, y, _ = map(int, node.split("-"))
    side = (right - left) / 2**depth
    x0, y0 = left + x * side, bottom + y * side
    return shapely.box(x0, y0, x0 + side, y0 + side)


def _tree(shapes: Sequence[shapely.Geometry] | np.ndarray) -> shapely.STRtree:
    """The bounds of some shapes in degrees, in web Mercator."""
    bounds = shapely.bounds(shapes).reshape(-1, 4)
    to_metres = Transformer.from_crs("EPSG:4326", _MERCATOR, always_xy=True)
    west, south = to_metres.transform(*bounds[:, :2].T)
    east, north = to_metres.transform(*bounds[:, 2:].T)
    return shapely.STRtree(shapely.box(west, south, east, north))


def points(
    files: Iterable[Path], box: Box
) -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """The points on ``box`` that are no noise, some at a time: their places on its
    chart, the metres over the sea, and whether each is of the ground."""
    west, south, east, north = box.bounds
    for path in files:
        # The folder has the name of the cloud.
        dataset = path.parent.name.removeprefix("lidar-")
        product = cloud(dataset) or _OVERLAPPING.get(dataset, _OTHER)
        with laspy.open(path) as file:
            said = None if product.bare else file.header.parse_crs()
            crs = said or product.crs
            to_chart = Transformer.from_crs(crs, box.crs, always_xy=True)
            # To bring all of a file to the chart takes ten times as long as to read it.
            left, bottom, right, top = to_chart.transform_bounds(
                *box.bounds, direction=TransformDirection.INVERSE
            )
            room = _ROOM * max(right - left, top - bottom)
            for part in file.chunk_iterator(_CHUNK):
                x, y = np.asarray(part.x), np.asarray(part.y)
                near = (x > left - room) & (x < right + room)
                part = part[near & (y > bottom - room) & (y < top + room)]
                x, y = to_chart.transform(np.asarray(part.x), part.y)
                kind = np.asarray(part.classification)
                keep = (y > south) & (y <= north) & ~np.isin(kind, product.noise)
                keep &= (x >= west) & (x < east)
                height = np.asarray(part.z, np.float32)
                yield (
                    x[keep],
                    y[keep],
                    height[keep],
                    np.isin(kind[keep], product.ground),
                )


class Cloud:
    """The points on the ``parts`` of a box that are asked for, kept in memory: a file
    can take seconds to read, and all of its points gigabytes."""

    # Cells on a side of the box that its points are found by.
    _SIDE = 128

    def __init__(self, box: Box, parts: Iterable[Box]) -> None:
        self._box = box
        self._kept = np.zeros((self._SIDE, self._SIDE), bool)
        for part in parts:
            self._kept[self._cells(part)] = True
        self._files: dict[Path, tuple[np.ndarray, ...]] = {}

    def points(
        self, files: Iterable[Path], part: Box
    ) -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """The places and heights that `points` has on ``part``, a box of the same
        level, in the same order."""
        box, (rows, columns) = self._box, self._cells(part)
        inside = part.overlap(box) == part
        if not inside or not self._kept[rows, columns].all():
            yield from (found[:3] for found in points(files, part))
            return
        west, south, east, north = part.bounds
        for path in files:
            if path not in self._files:
                self._files[path] = self._read(path)
            x, y, height, order, starts = self._files[path]
            near = np.sort(
                np.concatenate(
                    [
                        order[starts[row + columns.start] : starts[row + columns.stop]]
                        for row in range(
                            rows.start * self._SIDE, rows.stop * self._SIDE, self._SIDE
                        )
                    ]
                )
            )
            x, y, height = x[near], y[near], height[near]
            keep = (y > south) & (y <= north) & (x >= west) & (x < east)
            yield x[keep], y[keep], height[keep]

    def _cells(self, part: Box) -> tuple[slice, slice]:
        """The rows and the columns of the cells that a part touches."""
        west, south, east, north = part.bounds
        (left, right), (bottom, top) = self._cell(
            np.array([west, east]), np.array([south, north])
        )
        return slice(top, bottom + 1), slice(left, right + 1)

    def _cell(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The column and the row of the cells of some places."""
        west, south, east, north = self._box.bounds
        column = (x - west) / (east - west) * self._SIDE
        row = (north - y) / (north - south) * self._SIDE
        last = self._SIDE - 1
        return column.astype(np.int32).clip(0, last), row.astype(np.int32).clip(0, last)

    def _read(self, path: Path) -> tuple[np.ndarray, ...]:
        """The places and heights in the order of the file, that order sorted by
        cell, and where each cell starts in it."""
        none = np.zeros(0), np.zeros(0), np.zeros(0, np.float32)
        found = [none]
        for *part, _ in points([path], self._box):
            column, row = self._cell(*part[:2])
            kept = self._kept[row, column]
            found.append(tuple(values[kept] for values in part))
        x, y, height = (np.concatenate(values) for values in zip(*found, strict=True))
        column, row = self._cell(x, y)
        cell = (row * self._SIDE + column).astype(np.uint16)
        counts = np.bincount(cell, minlength=self._SIDE**2)
        order = np.argsort(cell, kind="stable").astype(np.uint32)
        return x, y, height, order, np.concatenate([[0], np.cumsum(counts)])


def cells(files: Iterable[Path], box: Box) -> np.ndarray:
    """The highest point and the lowest one of the ground in each cell of
    ``box``, in metres: -inf and inf where there is none."""
    top = np.full(box.shape, -np.inf, np.float32)
    low = np.full(box.shape, np.inf, np.float32)
    west, _, _, north = box.bounds
    for x, y, height, ground in points(files, box):
        # The rounding of a place on the edge can take it past the last cell.
        column, row = (
            np.floor(off / box.step).astype(np.int64).clip(0, side - 1)
            for off, side in zip((x - west, north - y), box.shape[::-1], strict=True)
        )
        np.maximum.at(top, (row, column), height)
        np.minimum.at(low, (row[ground], column[ground]), height[ground])
    return np.stack([top, low])


def patched(cells: np.ndarray, older: np.ndarray) -> np.ndarray:
    """``cells`` with those of an ``older`` cloud where they have no point near:
    past the edge of the survey, or over water."""
    there = np.isfinite(cells[0])
    if not there.any():
        return older
    gap = ndimage.distance_transform_edt(~there) > _GAP
    return np.where(gap, older, cells)


def ground(low: np.ndarray) -> np.ndarray:
    """Metres over the sea of the ground on some `cells`, infinite where the lidar
    has none at all."""
    if not np.isfinite(low).any():
        return low
    nearest = ndimage.distance_transform_edt(
        ~np.isfinite(low), return_distances=False, return_indices=True
    )
    return blur(cv2.medianBlur(low[tuple(nearest)], 5), 3)


def reached(there: np.ndarray, metres: float) -> np.ndarray:
    """The cells, of ``metres`` each, that a survey with ground ``there`` covers."""
    if not there.any():
        return there
    away = ndimage.distance_transform_edt(~there)
    # A roof or a lake can be wider, and has the survey all around it.
    return ndimage.binary_fill_holes(away * metres <= _REACH_M)


def heights(top: np.ndarray, ground: np.ndarray) -> np.ndarray:
    """Metres from the ``ground`` to the highest point in each of some `cells`, 0
    where the lidar has none."""
    if not np.isfinite(ground).any():
        return np.zeros(top.shape, np.float32)
    apart, nearest = ndimage.distance_transform_edt(
        ~np.isfinite(top), return_indices=True
    )
    top = top[tuple(nearest)]
    return np.where(apart < _REACH, top - ground, 0).astype(np.float32)
