"""The outlines of buildings, moved to where the lidar has them.

The pictures that a map is drawn from are some metres off, and more on a
mountain. A roof is higher than the ground around it, and unlike a tree it hides the
ground below it from the lidar. So each outline goes to the nearest place that is
full of such cells and has few of them beside it. Where the map has a building
inside of another, such as a dome in its offices, the other has a hole for it.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from shapely import Polygon
from shapely.affinity import translate

from ..grid import DEGREE_M, Box
from . import lidar
from .files import StructureFiles

log = logging.getLogger(__name__)

# The level of the cells that a roof is looked for on: 0.3 m.
_LEVEL = 16
# How far an outline can be off, and what a metre costs.
_REACH_M, _COST = 20, 0.015
# Metres of the least roof, and those around an outline that must be no roof.
_LEAST_M, _AROUND_M = 2, 2.4
# How much of an outline must be a roof, less that around it, to move it, and how
# much more than where it is.
_CLEAR, _BETTER = 0.25, 0.05
# The share of an outline from which it is inside of another.
_INSIDE = 0.7
# Square metres of the smallest outline to move.
_LEAST_M2 = 20


@dataclass(frozen=True)
class _Search:
    """What the lidar has around an outline."""

    outline: Polygon
    box: Box
    # How sure it is that each cell is one, 0..1.
    roof: np.ndarray

    def best(self, taken: list[Polygon]) -> tuple[float, float, float]:
        """How well the outline fits at its best place, and the degrees east and
        north to it: 0 where none is clearly better than that of the map. The
        ground of the outlines ``taken`` is not free."""
        transform = self.box.transform
        own = rasterize(
            [self.outline], self.box.shape, transform=transform, dtype=np.uint8
        )
        cells = round(_AROUND_M / self.box.metres)
        brush = np.ones((2 * cells + 1, 2 * cells + 1), np.uint8)
        around = cv2.dilate(own, brush) - own
        if not own.any():
            return 0, 0, 0
        free = self.roof
        if near := [shape for shape in taken if shape.intersects(self._ground)]:
            there = rasterize(near, self.box.shape, transform=transform) > 0
            free = np.where(there, 0, free)
        light = np.fft.rfft2(free)

        def share(mask: np.ndarray, of: np.ndarray) -> np.ndarray:
            """That of ``mask`` that is a roof, for each way to move it."""
            sums = np.fft.irfft2(of * np.conj(np.fft.rfft2(mask)), mask.shape)
            return sums / mask.sum()

        # Beside a building can stand one that is taken.
        fits = share(own, light) - share(around, np.fft.rfft2(self.roof))
        down, right = (np.fft.fftfreq(side, 1 / side) for side in self.box.shape)
        metres = np.hypot(down[:, None], right * self.box.shrink) * self.box.metres
        worth = np.where(metres <= _REACH_M, fits - _COST * metres, -np.inf)
        row, column = np.unravel_index(worth.argmax(), worth.shape)
        better = worth[row, column] - fits[0, 0] >= _BETTER
        if fits[row, column] < _CLEAR or not better:
            return float(fits[0, 0]), 0, 0
        east, north = right[column] * self.box.degrees, -down[row] * self.box.degrees
        return float(worth[row, column]), float(east), float(north)

    @property
    def _ground(self) -> Polygon:
        return self.outline.buffer(2 * _REACH_M / (DEGREE_M * self.box.shrink))


def fitted(files: StructureFiles, rows: list[dict]) -> list[dict]:
    """``rows`` with the outlines where the lidar has their buildings."""
    rows = _holed(rows, files.structures.bare)
    known = {name for name, *_ in files.structures.moved}
    searches = {
        number: search
        for number, row in enumerate(rows)
        if row["sources"] and row["id"] not in known
        if (search := _search(files, row["geometry"]))
    }
    # That with the most roof has the first choice: a small one can fit on the
    # roof of a large one.
    first = {
        number: search.best([])[0] * search.outline.area
        for number, search in searches.items()
    }
    out, far = list(rows), []
    taken = [row["geometry"] for at, row in enumerate(rows) if at not in searches]
    for number in sorted(first, key=lambda number: -first[number]):
        _, east, north = searches[number].best(taken)
        shape = translate(rows[number]["geometry"], east, north)
        taken.append(shape)
        out[number] = rows[number] | {"geometry": shape}
        if east or north:
            shrink = searches[number].box.shrink
            far.append(np.hypot(east * shrink, north) * DEGREE_M)
    log.info(
        "%d of %d outlines moved to their buildings, half of them more than %.1f m",
        len(far),
        len(rows),
        np.median(far) if far else 0,
    )
    return out


def _holed(rows: list[dict], bare: Collection[str]) -> list[dict]:
    """``rows`` with holes for the buildings inside of others. What is ``bare``
    makes none."""
    shapes = np.array([row["geometry"] for row in rows], object)
    areas, out = shapely.area(shapes), list(rows)
    pairs = shapely.STRtree(shapes).query(shapes, predicate="intersects")
    for small, large in pairs.T:
        if areas[small] >= areas[large] or rows[small]["id"] in bare:
            continue
        shared = shapely.area(shapely.intersection(shapes[small], shapes[large]))
        if shared > _INSIDE * areas[small]:
            hole = out[large]["geometry"].difference(shapes[small])
            out[large] = out[large] | {"geometry": hole}
    return out


def _search(files: StructureFiles, outline: Polygon) -> _Search | None:
    """What says where the building of an outline is, if anything can."""
    box = Box.over(_LEVEL, *outline.bounds)
    if outline.area / box.degrees**2 * box.metres**2 * box.shrink < _LEAST_M2:
        return None
    # The places to move to go round, so there is as much room on each side.
    box = box.grown(round((_REACH_M + 2 * _AROUND_M) / box.metres / box.shrink))
    top, low = lidar.cells(files.lidar(box)[0], box)
    heights = lidar.heights(top, lidar.ground(low))
    if not heights.any():
        return None
    open_to = cv2.blur(np.isfinite(low).astype(np.float32), (5, 5))
    roof = (heights > _LEAST_M) * (1 - open_to) ** 2
    return _Search(outline, box, roof)
