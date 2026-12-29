"""The lean of each building in the picture of a flight.

``frames`` says how far a building at its place leans. The edges of its roof
then say it better, where they are long and clear enough.
"""

from dataclasses import dataclass
from typing import Self

import numpy as np
from scipy import ndimage

from ..grid import Box, blur

# Metres that a roof falls at its edge.
_FALL_M = 2.5
# How far around the expected lean to look, and the leans that say how well the
# edges of a building fit by chance.
_NEAR = np.arange(-8, 9) * 0.02
_ANY = np.linspace(-0.9, 0.9, 19)
# Metres that an outline can be off, to each side.
_OFF_M = (-1, 0, 1)
# What a building needs to be sure of its own lean: cells of edge, metres of
# height, and how much better than by chance its edges fit.
_CELLS, _LEAST_M, _CLEAR = 40, 4, 1.35
# The share of the usual steepness of an edge under which it leaves no trace.
_FAINT = 0.25
# What it costs to be this far from the expected lean, up to so many cells of
# edge; more of them make it less, up to a limit.
_COST, _COST_AT, _COST_CELLS, _COST_LEAST = 0.25, 0.05, 400, 0.1


@dataclass(frozen=True)
class Edges:
    """The edges of the roofs of a survey, cell by cell."""

    box: Box
    rows: np.ndarray
    columns: np.ndarray
    # The building of each, its height, and the way that the roof rises there.
    owner: np.ndarray
    height: np.ndarray
    east: np.ndarray
    south: np.ndarray
    # Those of each building, and their mean height.
    count: np.ndarray
    tall: np.ndarray

    @classmethod
    def of(cls, solid: np.ndarray, owner: np.ndarray, buildings: int, box: Box) -> Self:
        """``solid`` has the heights of the buildings on ``box``, and ``owner``
        the number of the one on each cell, or -1."""
        smoothed = blur(np.array(solid), 1.2)
        east, south = ndimage.sobel(smoothed, 1), ndimage.sobel(smoothed, 0)
        rim = (solid - ndimage.minimum_filter(solid, 3) > _FALL_M) & (owner >= 0)
        rows, columns = np.nonzero(rim)
        east, south = east[rim], south[rim]
        steep = np.hypot(east, south) + 1e-6
        count = np.bincount(owner[rim], minlength=buildings)
        tall = np.bincount(owner[rim], solid[rim], buildings)
        return cls(
            box,
            rows.astype(np.float32),
            columns.astype(np.float32),
            owner[rim],
            solid[rim],
            east / steep,
            south / steep,
            count,
            tall / np.maximum(count, 1),
        )

    def fitted(
        self,
        light: np.ndarray,
        there: np.ndarray,
        expected: np.ndarray,
        *,
        both: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The lean, metres east and north for a metre of height, of each
        building in the picture ``light``, which has data ``there``:
        ``expected`` where its edges are not clear. Then whether they are, and
        how steep the picture is there: 0 for a building with few edges. Only
        the lean to the east can be off, or ``both``."""
        picture = blur(np.log1p(light), 0.7)
        # The edge of the data is none of a roof.
        sure = ndimage.binary_erosion(there, iterations=5, border_value=1)
        slopes = ndimage.sobel(picture, 1) * sure, ndimage.sobel(picture, 0) * sure
        count = np.maximum(self.count, 1)
        many = (self.count >= _CELLS) & (self.tall > _LEAST_M)
        out = expected.copy()
        for axis in (0, 1, 0) if both else (0,):

            def fit(along: np.ndarray, axis: int = axis) -> np.ndarray:
                """How well the edges fit when the buildings lean so."""
                across = out[:, 1 - axis]
                lean = np.column_stack([across, along] if axis else [along, across])
                moved = lean[self.owner] * self.height[:, None]
                fits = [
                    self._fit(slopes, moved + (x, y)) for x in _OFF_M for y in _OFF_M
                ]
                return np.max(fits, 0) / count

            chance = np.median([fit(np.full(len(count), lean)) for lean in _ANY], 0)
            fits = np.array([fit(out[:, axis] + off) for off in _NEAR])
            steep = np.where(many, np.maximum(fits.max(0), 1e-6), 0)
            fits /= np.maximum(chance, 1e-6)
            cost = _COST * np.clip(_COST_CELLS / count, _COST_LEAST, 1)
            worth = fits - cost * (_NEAR[:, None] / _COST_AT) ** 2
            clear = np.take_along_axis(fits, worth.argmax(0)[None], 0)[0] > _CLEAR
            clear &= many
            out[clear, axis] += _peak(worth)[clear]
        return np.where(clear[:, None], out, expected), clear, steep

    def _fit(
        self, slopes: tuple[np.ndarray, np.ndarray], moved: np.ndarray
    ) -> np.ndarray:
        """The sum for each building of how steep the picture is across its
        edges, with each cell ``moved`` metres east and north."""
        moved = self.box.to_chart(moved)
        place = (
            self.rows - moved[:, 1] / self.box.metres,
            self.columns + moved[:, 0] / (self.box.metres * self.box.shrink),
        )
        across, down = (
            ndimage.map_coordinates(slope, place, order=1) for slope in slopes
        )
        steep = np.abs(across * self.east + down * self.south)
        return np.bincount(self.owner, np.minimum(steep, 1.5), len(self.count))


def sure_leans(
    expected: np.ndarray, lean: np.ndarray, clear: np.ndarray, steep: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The lean of each building, from what `Edges.fitted` gave for all of a
    site. Then its trace: 1 for clear edges, -1 for none near the expected lean
    though they are many, and 0 where nothing is sure."""
    many = steep > 0
    faint = many & (steep < _FAINT * np.median(steep[many])) if many.any() else many
    sure = clear & ~faint
    return np.where(sure[:, None], lean, expected), sure.astype(np.float32) - faint


def _peak(fits: np.ndarray) -> np.ndarray:
    """Where on ``_NEAR`` each column is highest, between its steps too."""
    best = np.clip(fits.argmax(0), 1, len(fits) - 2)
    before, there, after = (
        np.take_along_axis(fits, (best + step)[None], 0)[0] for step in (-1, 0, 1)
    )
    bend = np.maximum(2 * there - before - after, 1e-6)
    step = np.clip((after - before) / (2 * bend), -1, 1)
    return _NEAR[best] + step * (_NEAR[1] - _NEAR[0])
