"""Pictures of walls, from the flights that saw them from the side."""

from dataclasses import dataclass
from functools import cached_property

import cv2
import numpy as np
from PIL import Image

from ..grid import Box
from .survey import Survey
from .terrain import Terrain

# Metres of wall for a pixel of its picture, and the least size of a wall.
_PIXEL_M, _LEAST_M = 0.42, 5
# How far a wall lies in a picture for each metre of its height, and the share
# of it that shows, for it to be used: of a tall building any view is better
# than none.
_LEAST_SEEN = {False: (0.13, 0.85), True: (0.08, 0.5)}


@dataclass(frozen=True)
class _Seen:
    """A wall in the picture of a flight."""

    # The index of the flight, and how sharp the wall is there.
    view: int
    sharp: float
    # Its pixels there, in cells of the survey.
    columns: np.ndarray
    rows: np.ndarray
    # Those that nothing hides.
    free: np.ndarray


@dataclass(frozen=True)
class WallPhotos:
    survey: Survey
    terrain: Terrain

    def picture(
        self, number: int, tall: bool, height: float, start: np.ndarray, end: np.ndarray
    ) -> Image.Image | None:
        """The wall from ``start`` to ``end`` of a building, anticlockwise, from
        the flight that sees it best."""
        length = float(np.hypot(*(end - start)))
        if min(length, height) < _LEAST_M:
            return None
        found = [
            seen
            for index in self._pictures
            if (seen := self._seen(index, number, tall, height, start, end))
        ]
        if not found:
            return None
        return self._drawn(max(found, key=lambda seen: seen.sharp))

    @cached_property
    def _pictures(self) -> dict[int, tuple[np.ndarray, np.ndarray]]:
        """The colours of the flights that show walls, and where they have
        data, by their index."""
        return {
            index: view.sources.read_photo(self.survey.area)
            for index, view in enumerate(self.survey.sights)
            if view.flight.walls_m
        }

    def _seen(
        self,
        index: int,
        number: int,
        tall: bool,
        height: float,
        start: np.ndarray,
        end: np.ndarray,
    ) -> _Seen | None:
        """The wall as a flight sees it, or None where it sees too little."""
        view = self.survey.sights[index]
        if view.found.gone[number]:
            return None
        lean = view.found.lean[number].astype(np.float64)
        length = float(np.hypot(*(end - start)))
        along = (end - start) / length
        out = np.array([along[1], -along[0]])
        facing = -float(lean @ out)
        least, share = _LEAST_SEEN[tall]
        if facing < least:
            return None
        across, down = (max(4, round(size / _PIXEL_M)) for size in (length, height))
        up = height * (1 - (np.arange(down) + 0.5) / down)[:, None, None]
        ground = start + (end - start) * ((np.arange(across) + 0.5) / across)[:, None]
        # Just before the wall: its own roof must not hide it.
        lon, lat = self.terrain.degrees(ground + lean * up + 0.3 * out)
        box = self.survey.box
        west, _, _, north = box.bounds
        columns, rows = (lon - west) / box.degrees, (north - lat) / box.degrees
        cell = tuple(
            np.clip(at.astype(np.int64), 0, side - 1)
            for at, side in zip((rows, columns), box.shape, strict=True)
        )
        hidden = view.cover[cell] > up[..., 0] + 2 + 0.8 / facing
        _, there = self._pictures[index]
        hidden |= ~there[2 * cell[0], 2 * cell[1]]
        brush = np.ones((min(9, down), min(9, across)))
        hidden = cv2.morphologyEx(hidden.astype(np.uint8), cv2.MORPH_OPEN, brush)
        # Cars and bushes hide the foot of many walls.
        if (hidden[: max(1, down * 2 // 3)] == 0).mean() < share:
            return None
        sharp = facing / view.flight.walls_m
        return _Seen(index, sharp, columns, rows, hidden == 0)

    def _drawn(self, seen: _Seen) -> Image.Image:
        picture = cv2.remap(
            self._pictures[seen.view][0],
            (2 * seen.columns - 0.5).astype(np.float32),
            (2 * seen.rows - 0.5).astype(np.float32),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        grade = self.survey.grade(self.survey.sights[seen.view], "colour")
        scale = 1 << (self.survey.box.level - grade.box.level)
        cell = tuple(
            min(max(int(at.mean() / scale), 0), side - 1)
            for at, side in zip((seen.rows, seen.columns), grade.box.shape, strict=True)
        )
        light = picture.astype(np.float32) / 255 * grade.gain[cell] + grade.offset[cell]
        if not seen.free.all():
            light = _uncovered(light, seen.free)
        return Image.fromarray((_unlit(light) * 255).astype(np.uint8))

    def colour(self, number: int, points: np.ndarray, up: np.ndarray) -> np.ndarray:
        """The middle colour in the photo of places on a building, ``up`` over its
        foot, sRGB 0..1."""
        view, area = self.survey.sights[0], self.survey.area
        lon, lat = self.terrain.degrees(points + view.found.lean[number] * up[:, None])
        box = Box.over(area.level, lon.min(), lat.min(), lon.max(), lat.max())
        colours, _ = view.sources.read_photo(box)
        west, _, _, north = box.bounds
        rows = ((north - lat) / box.degrees).astype(int)
        columns = ((lon - west) / box.degrees).astype(int)
        light = np.median(colours[rows, columns], 0) / 255
        return _unlit(light)


def _unlit(light: np.ndarray) -> np.ndarray:
    """``light`` without most of that of the photo: the renderer has its own."""
    grey = light.mean(-1, keepdims=True)
    light = grey + 0.4 * (light - grey)
    light *= (0.6 / max(float(light.mean()), 0.05)) ** 0.7
    return light.clip(0, 1)


def _uncovered(light: np.ndarray, free: np.ndarray) -> np.ndarray:
    """``light`` with what another building hides in the colour of its row."""
    sure = cv2.erode(free.astype(np.uint8), np.ones((5, 5)))
    sure = sure[..., None].astype(np.float32)
    every = (light * sure).sum((0, 1)) / max(float(sure.sum()), 1)
    row = ((light * sure).sum(1) + 8 * every) / (sure.sum(1) + 8)
    return light * sure + row[:, None] * (1 - sure)
