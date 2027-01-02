"""The outlines of buildings, moved to where the lidar has them.

The pictures that a map is drawn from are some metres off, and more on a
mountain. A roof is higher than the ground around it, and unlike a tree it hides the
ground below it from the lidar. So each outline goes to the nearest place that is
full of such cells and has few of them beside it. A dome that is known to be inside
of another outline, such as that of its offices, first makes a hole in it.
"""

import logging
from collections import defaultdict
from dataclasses import astuple, dataclass

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from shapely import Polygon
from shapely.affinity import translate

from ..grid import Box
from . import lidar, outlines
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
# Cells on a side of the ground whose outlines share their points.
_SHARED = 4096


@dataclass(frozen=True)
class _Search:
    """What the lidar has around an outline."""

    outline: Polygon
    box: Box
    # How sure it is that each cell is one, 0..1.
    roof: np.ndarray

    def best(self, taken: list[Polygon]) -> tuple[float, float, float]:
        """How well the outline fits at its best place, and the way to it on the chart,
        right and up: 0 where none is clearly better than that of the map. The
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
        shapes = np.array(taken, object)
        if (near := shapes[shapely.intersects(shapes, self._ground)]).size:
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
        way = right[column] * self.box.step, -down[row] * self.box.step
        return float(worth[row, column]), float(way[0]), float(way[1])

    @property
    def _ground(self) -> Polygon:
        return self.outline.buffer(2 * _REACH_M / self.box.unit[0])


def fitted(files: StructureFiles, rows: list[dict]) -> list[dict]:
    """``rows`` with the outlines where the lidar has their buildings."""
    rows = _holed(rows, files.structures.mapped.unit[1])
    structures = files.structures
    known = {name for name, *_ in (*structures.moved, *structures.traced)}
    searches = _searches(
        files,
        {
            number: row["geometry"]
            for number, row in enumerate(rows)
            if row["sources"] and row["id"] not in known
        },
    )
    # That with the most roof has the first choice: a small one can fit on the
    # roof of a large one.
    first = {
        number: search.best([])[0] * search.outline.area
        for number, search in searches.items()
    }
    out, far = list(rows), []
    taken = [row["geometry"] for at, row in enumerate(rows) if at not in searches]
    for number in sorted(first, key=lambda number: -first[number]):
        _, right, up = searches[number].best(taken)
        shape = translate(rows[number]["geometry"], right, up)
        taken.append(shape)
        out[number] = rows[number] | {"geometry": shape}
        if right or up:
            far.append(
                np.hypot(*np.multiply((right, up), files.structures.mapped.unit))
            )
    log.info(
        "%d of %d outlines moved to their buildings, half of them more than %.1f m",
        len(far),
        len(rows),
        np.median(far) if far else 0,
    )
    return out


def _holed(rows: list[dict], unit_m: float) -> list[dict]:
    """``rows`` with holes for the known domes inside of others. Any other outline in
    another can be the same roof again. A unit of the shapes is ``unit_m`` metres."""
    shapes = np.array([row["geometry"] for row in rows], object)
    areas, out = shapely.area(shapes), list(rows)
    pairs = shapely.STRtree(shapes).query(shapes, predicate="intersects")
    for small, large in pairs.T:
        if areas[small] >= areas[large] or not outlines.domed(rows[small]):
            continue
        shared = shapely.area(shapely.intersection(shapes[small], shapes[large]))
        if shared > _INSIDE * areas[small]:
            out[large] = outlines.around(out[large], rows[small], unit_m)
    return out


def _searches(files: StructureFiles, shapes: dict[int, Polygon]) -> dict[int, _Search]:
    """What says where the building of each outline is, for those where anything
    can."""
    boxes = {
        number: box
        for number, shape in shapes.items()
        if (box := _around(files.structures.mapped, shape))
    }
    # A file of points takes seconds to read.
    near = defaultdict(list)
    for number, box in boxes.items():
        near[box.x0 // _SHARED, box.y0 // _SHARED].append(number)
    out = {}
    for numbers in near.values():
        corners = np.array([astuple(boxes[number])[1:] for number in numbers])
        low, high = corners.min(0).tolist(), corners.max(0).tolist()
        whole = type(files.structures.mapped)(_LEVEL, *low[:2], *high[2:])
        cells = lidar.cells(files.lidar(whole)[0], whole)
        for number in numbers:
            box = boxes[number]
            part = cells[
                :,
                box.y0 - whole.y0 : box.y1 - whole.y0,
                box.x0 - whole.x0 : box.x1 - whole.x0,
            ]
            if search := _search(part, box, shapes[number]):
                out[number] = search
    return dict(sorted(out.items()))


def _around(chart: Box, outline: Polygon) -> Box | None:
    """The cells to look for its building on, or None for a small one."""
    box = chart.over(_LEVEL, *outline.bounds)
    if outline.area / box.step**2 * box.metres**2 * box.shrink < _LEAST_M2:
        return None
    # The places to move to go round, so there is as much room on each side.
    return box.grown(round((_REACH_M + 2 * _AROUND_M) / box.metres / box.shrink))


def _search(cells: np.ndarray, box: Box, outline: Polygon) -> _Search | None:
    top, low = cells
    heights = lidar.heights(top, lidar.ground(low))
    if not heights.any():
        return None
    open_to = cv2.blur(np.isfinite(low).astype(np.float32), (5, 5))
    roof = (heights > _LEAST_M) * (1 - open_to) ** 2
    return _Search(outline, box, roof)
