"""The trees of a block: one surface over their crowns."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from scipy import ndimage

from ..grid import DEGREE_M, TILE, blur
from .files import block_box
from .frames import Frames, Overhead
from .shapes import Draped
from .survey import Survey
from .terrain import Terrain
from .unseamed import Unseamed

# The least height of a tree, and the least area of a group of them.
_LEAST_M, _LEAST_M2 = 1.8, 25
# Metres around an outline where what stands is part of the building.
_BUILT_M = 3e-5 * DEGREE_M
# Squares of the surface along the side of a tile, at every level.
_SQUARES = 256
# A tile with fewer squares of trees has none.
_FEWEST = 20
# The rim goes this far under the ground.
_RIM_M = -0.8


@dataclass(frozen=True)
class Trees:
    survey: Survey
    terrain: Terrain

    @cached_property
    def _heights(self) -> np.ndarray:
        """Metres of the trees on the cells of the survey, 0 for no tree."""
        box = self.survey.box
        heights = np.array(self.survey.heights)
        tall = heights > self.survey.most_tree_m
        heights = np.where(tall, 0, cv2.medianBlur(heights, 3))
        near = shapely.box(*box.bounds)
        outlines = [
            shape.buffer(_BUILT_M / box.unit[1])
            for building in self.survey.site.buildings
            if (shape := building["geometry"]).intersects(near)
        ]
        built = np.zeros(box.shape, np.uint8)
        if outlines:
            built = rasterize(outlines, box.shape, transform=box.transform)
        trees = (heights > _LEAST_M) & (built == 0) & ~self.survey.dishes
        if not trees.any():
            return np.zeros(box.shape, np.float32)
        trees &= self.survey.plants(self.survey.sources)
        middles = box.spots(
            np.arange(box.x0, box.x1) + 0.5, np.arange(box.y0, box.y1) + 0.5
        )
        trees &= self.survey.site.pictured(*middles)
        trees = ndimage.binary_closing(ndimage.binary_opening(trees), iterations=2)
        groups, _ = ndimage.label(trees)
        area = np.bincount(groups.ravel()) * box.metres**2 * box.shrink
        trees &= area[groups] > _LEAST_M2
        return np.where(trees, np.maximum(blur(heights, 0.6), 1), 0).astype(np.float32)

    @cached_property
    def _frames(self) -> Frames | Overhead | Unseamed:
        """Those of the photo."""
        site = self.survey.site
        return site.frames(site.structures.flights[0])

    def _leans(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        if known := self.survey.site.structures.flights[0].crowns:
            east = np.interp(lon, *np.transpose(known))
            return np.stack([east, np.zeros_like(east)], -1)
        return self._frames.lean(lon, lat)

    def tiles(self, level: int) -> Iterator[tuple[tuple[int, int], Draped]]:
        """The surface of each tile of ``level`` on the block with trees."""
        box = self.survey.box
        # Cells along the side of a tile, and of a square.
        side = round(TILE * 2.0 ** (box.level - level))
        step = side // _SQUARES
        heights = self._heights
        if not heights.any():
            return
        if level < self.survey.area.level:
            around = (step // 2 + 1, step // 2 + 1)
            share = cv2.blur((heights > 0).astype(np.float32), around)
            mean = cv2.blur(heights, around) / np.maximum(share, 0.01)
            heights = np.where(share > 0.45, mean, 0)
        heights = heights[::step, ::step]
        down, right = np.gradient(blur(heights, 1))
        width = step * box.metres
        east, north = np.moveaxis(
            box.to_ground(np.stack([-right / box.shrink, down], -1)), -1, 0
        )
        normals = np.stack([east, np.full_like(down, 1.6 * width), -north], -1)
        normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
        x0, y0, x1, y1 = block_box(box, self.survey.block, level).tiles()
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                rows, columns = (
                    slice(first, first + _SQUARES + 1)
                    for first in (
                        (y * side - box.y0) // step,
                        (x * side - box.x0) // step,
                    )
                )
                if found := self._surface(
                    heights[rows, columns],
                    normals[rows, columns],
                    box.y0 + step * np.arange(rows.start, rows.stop),
                    box.x0 + step * np.arange(columns.start, columns.stop),
                    min(3 * width * box.shrink, 12),
                ):
                    yield (x, y), found

    def _surface(
        self,
        heights: np.ndarray,
        normals: np.ndarray,
        rows: np.ndarray,
        columns: np.ndarray,
        curtain: float,
    ) -> Draped | None:
        """The surface through ``heights`` at the corners of some cells, with a
        curtain of that many metres around it: the tile beside it can be of
        another level."""
        on = heights > 0
        squares = on[:-1, :-1] | on[1:, :-1] | on[:-1, 1:] | on[1:, 1:]
        if squares.sum() < _FEWEST:
            return None
        box = self.survey.box
        x, y = np.meshgrid(*box.spots(columns, rows), indexing="xy")
        points = self.terrain.plane(x, y).reshape(-1, 2)
        tall = heights.ravel()
        ground = self.terrain.ground(points)
        placed = self.terrain.placed(points, ground + np.where(tall > 0, tall, _RIM_M))
        shown = points
        # The photo shows a crown to the side of its foot, but `canopy` has it
        # where a picture does.
        if self.survey.site.structures.lidar:
            lon, lat = box.lonlat(x.ravel(), y.ravel())
            shown = points + self._leans(lon, lat) * tall[:, None]
        triangles = _triangles(squares, heights)
        edges = _edges(squares)
        under = edges + len(points)
        triangles = np.concatenate(
            [
                triangles,
                np.column_stack([edges[:, 0], under]),
                np.column_stack([edges[:, 0], under[:, 1], edges[:, 1]]),
            ]
        )
        used, triangles = np.unique(triangles, return_inverse=True)
        return Draped(
            np.concatenate([placed, placed - (0, curtain, 0)])[used],
            np.tile(normals.reshape(-1, 3), (2, 1))[used],
            *(np.tile(at, 2)[used] for at in self.terrain.shown(shown)),
            triangles.reshape(-1, 3),
        )


def _triangles(squares: np.ndarray, heights: np.ndarray) -> np.ndarray:
    """Two for each square, split along the diagonal that bends less."""
    side = squares.shape[1] + 1
    rows, columns = np.nonzero(squares)
    first = rows * side + columns
    a, b, c, d = first, first + 1, first + side, first + side + 1
    tall = heights.ravel()
    falls = np.abs(tall[a] - tall[d]) < np.abs(tall[b] - tall[c])
    return np.where(
        falls[:, None],
        np.column_stack([a, c, d, a, d, b]),
        np.column_stack([a, c, b, b, c, d]),
    ).reshape(-1, 3)


def _edges(squares: np.ndarray) -> np.ndarray:
    """The sides of the squares on the rim of a tile: the two corners of each,
    with the tile to their left."""
    height, width = squares.shape
    side = width + 1
    north, east, south, west = (
        np.flatnonzero(rim)
        for rim in (squares[0], squares[:, -1], squares[-1], squares[:, 0])
    )
    return np.concatenate(
        [
            np.column_stack([north + 1, north]),
            np.column_stack([west, west + 1]) * side,
            np.column_stack([south, south + 1]) + height * side,
            np.column_stack([east + 1, east]) * side + width,
        ]
    )
