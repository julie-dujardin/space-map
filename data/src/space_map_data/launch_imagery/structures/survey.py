"""The heights and the buildings of a site, and what each flight sees of them.

All arrays are on ``Survey.box``, whose cells are two pixels of the photo wide.
A flight sees a point ``h`` metres up as far from its place as the lean of its
building says, so a building covers ground on one side of it.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from scipy import ndimage

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS

from ..grid import Box, blur, enlarged, grey, shrunk
from ..store import Store
from . import lidar
from .config import Flight, Structures
from .frames import Frames
from .leans import Edges

if TYPE_CHECKING:
    from ..sources import Sources

log = logging.getLogger(__name__)

# Degrees around an outline that are still the building: many are a metre off.
_LOOSE_DEG = 1.5e-5
# Metres from which something on an outline is a building.
_LEAST_M = 2
# Metres over the ground of a tree or a car, and metres that say how light the
# ground around a shadow is.
_GROWN_M, _SUN_M = 1, 40
# The cells of shadow that say how dark one is, and how dark most are.
_DARK_CELLS, _USUAL_DARK = 2000, 0.7
# Light added to all, so that black is not noise.
_FLOOR = 0.02
# The cells, and the log of light, that say which way a frame was flown.
_HEADING_CELLS, _HEADING_LIGHT = 500, 0.1
# Levels from the cells to those of the frames on them.
_FRAME_LEVELS = 5
# Levels from the cells to those of a grade, and the metres that set one.
_GRADE_LEVELS, _GRADE_M = 3, 70
# The share of the whole area in a grade, for places that nothing sets.
_GRADE_ALL = 0.08


@dataclass(frozen=True)
class View:
    """What a flight sees."""

    flight: Flight
    # Its pictures, with every roof where the flight saw it.
    sources: Sources
    frames: Frames
    # Metres east and north that each building leans for a metre of height, and
    # that its shadow falls.
    lean: np.ndarray
    shadow: np.ndarray
    # The greatest height that shows at each cell in place of the ground.
    cover: np.ndarray
    # Where it has data, where that is the ground or the roof itself, and where
    # the sun reached it.
    there: np.ndarray
    seen: np.ndarray
    lit: np.ndarray
    # How much darker a shadow is at each cell, as a log of light.
    dark: np.ndarray


@dataclass(frozen=True)
class Grade:
    """What gives a flight the colours of the photo: ``colour * gain +
    offset``, in sRGB 0..1."""

    box: Box
    gain: np.ndarray
    offset: np.ndarray

    def of(self, colours: np.ndarray, box: Box) -> np.ndarray:
        """``colours``, 0..1 on ``box``, as the photo would have them."""
        gain = enlarged(self.gain, self.box, box)[..., None]
        return colours * gain + enlarged(self.offset, self.box, box)


@dataclass(frozen=True)
class Survey:
    sources: Sources
    # Keeps the arrays as long as the build runs.
    store: Store

    @property
    def structures(self) -> Structures:
        return self.sources.structures.structures

    @property
    def area(self) -> Box:
        """The ground with lidar, in pixels of the photo."""
        return self.structures.area

    @property
    def box(self) -> Box:
        return self.area.at(self.area.level - 1)

    @cached_property
    def buildings(self) -> list[dict]:
        """Overture's buildings, past ``area`` too."""
        return self.sources.structures.outlines("building")

    @cached_property
    def heights(self) -> np.ndarray:
        """Metres over the ground of all that stands, trees too."""
        files = self.sources.structures.lidar
        return self.store.made("heights", lambda: lidar.heights(files(), self.box))

    @cached_property
    def owner(self) -> np.ndarray:
        """The index in ``buildings`` of the one on each cell, or -1."""

        def make() -> np.ndarray:
            shapes = [
                (building["geometry"].buffer(_LOOSE_DEG), number)
                for number, building in enumerate(self.buildings)
            ]
            return rasterize(
                shapes,
                self.box.shape,
                fill=-1,
                transform=self.box.transform,
                dtype="int32",
            )

        return self.store.made("owner", make)

    @cached_property
    def solid(self) -> np.ndarray:
        """Metres over the ground of the buildings alone."""

        def make() -> np.ndarray:
            stands = (self.owner >= 0) & (self.heights > _LEAST_M)
            heights = cv2.medianBlur(np.array(self.heights), 5)
            return np.where(stands, heights, 0).astype(np.float32)

        return self.store.made("solid", make)

    @cached_property
    def views(self) -> tuple[View, ...]:
        """Each flight, that of the photo first."""
        return tuple(self._view(flight) for flight in self.structures.flights)

    def upright(self, view: View, kind: str) -> np.ndarray:
        """The picture of ``view`` with its roofs on their buildings, 0..255:
        its colours on ``area``, or its near infrared on ``box``."""

        def make() -> np.ndarray:
            lying = _lying(self.solid, self.owner, view.lean, self.box)
            if kind == "infrared":
                level = min(self.box.level, view.sources.photo.edge_level)
                coarse = self.box.at(level)
                values, _ = view.sources.read_infrared(coarse)
                values = _righted(enlarged(values, coarse, self.box), lying)
                return np.rint(values).clip(0, 255).astype(np.uint8)
            colours, _ = view.sources.read_photo(self.area)
            return _righted(colours, 2 * np.repeat(np.repeat(lying, 2, 0), 2, 1))

        return self.store.made(f"{kind}-{view.flight.year}", make)

    def light(self, view: View, kind: str) -> np.ndarray:
        """``upright`` on ``box``, 0..1, its channels last."""
        values = shrunk(self.upright(view, kind), self.box.shape) / 255
        return values.reshape(*self.box.shape, -1)

    def on_map(self, lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the served photo shows a place. The whole photo is moved onto
        Sentinel-2, and what stands on it must move too."""
        east, south = self.store.get("shift")
        return lon + east * self.area.degrees, lat - south * self.area.degrees

    def colour(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """The middle colour that the map has over the year on the box around
        some of its places, sRGB 0..1."""
        photo = self.sources.blocks.box
        box = Box.over(photo.level, lon.min(), lat.min(), lon.max(), lat.max())
        part = box.within(photo)
        seasons = [self.store.get(f"joined-{quarter}")[part] for quarter in QUARTERS]
        colours = np.concatenate(seasons).reshape(-1, 3).astype(np.float32)
        return np.median(colours, 0) / 255

    @cached_property
    def _edges(self) -> Edges:
        return Edges.of(self.solid, self.owner, len(self.buildings), self.box)

    def _view(self, flight: Flight) -> View:
        sources = self.sources.flight(flight.year)
        frames = Frames.read(self.sources.structures.seams(flight), flight)
        middles = shapely.centroid([row["geometry"] for row in self.buildings])
        places = shapely.get_coordinates(middles).T

        def light() -> np.ndarray:
            return grey(shrunk(sources.read_photo(self.area)[0], self.box.shape))

        def leans() -> np.ndarray:
            expected = frames.lean(*places).astype(np.float32)
            return self._edges.refined(light(), expected)

        lean = self.store.made(f"lean-{flight.year}", leans)

        def shadows() -> np.ndarray:
            north, south = (
                frames.shadow(*places, np.full(len(frames.days), heading))
                for heading in (1, -1)
            )
            if np.array_equal(north, south):
                return north.astype(np.float32)
            free, _ = _clear(self.solid, self.owner, lean, self.box, 5)
            _, there = sources.read_photo(self.box)
            ground = there & free & (self.heights < _GROWN_M)
            heading = self._heading(frames, light(), ground, north, south)
            return frames.shadow(*places, heading).astype(np.float32)

        shadow = self.store.made(f"shadow-{flight.year}", shadows)

        def make() -> np.ndarray:
            free, cover = _clear(self.solid, self.owner, lean, self.box, 5)
            _, there = sources.read_photo(self.box)
            lying = _lying(self.solid, self.owner, lean, self.box)
            # A roof past the edge of the area has no data either.
            there = _righted(there.astype(np.float32), lying, cv2.BORDER_CONSTANT)
            there = there > 0.99
            lit, _ = _clear(self.solid, self.owner, shadow, self.box, 7)
            ground = there & free & (self.heights < _GROWN_M)
            dark = self._dark(frames, light(), ground, lit)
            return np.stack([cover, there, there & free, lit, dark]).astype(np.float32)

        cover, there, seen, lit, dark = self.store.made(f"view-{flight.year}", make)
        return View(
            flight,
            sources,
            frames,
            lean,
            shadow,
            cover,
            there > 0,
            seen > 0,
            lit > 0,
            dark,
        )

    def _frame(self, frames: Frames) -> np.ndarray:
        """The frame that shows each cell."""
        coarse = self.box.at(self.box.level - _FRAME_LEVELS)
        west, _, _, north = coarse.bounds
        down, right = np.indices(coarse.shape) + 0.5
        frame = frames.number(
            west + right * coarse.degrees, north - down * coarse.degrees
        )
        side = 1 << _FRAME_LEVELS
        return np.repeat(np.repeat(frame, side, 0), side, 1)

    def _heading(
        self,
        frames: Frames,
        light: np.ndarray,
        ground: np.ndarray,
        north: np.ndarray,
        south: np.ndarray,
    ) -> np.ndarray:
        """Which way each frame was flown, as ``Frames.shadow`` takes it: the
        way whose shadows, ``north`` or ``south`` for each building, are dark
        where those of the other are not."""
        light = np.log(light / 255 + _FLOOR)
        frame = self._frame(frames)
        fallen = [
            _cover(self.solid, self.owner, shadow, self.box) > 0
            for shadow in (north, south)
        ]
        heading = np.zeros(len(frames.days))
        for number in np.unique(frame):
            here = ground & (frame == number)
            alone = [
                light[here & one & ~other] for one, other in (fallen, fallen[::-1])
            ]
            if min(map(len, alone)) < _HEADING_CELLS:
                continue
            darker = float(np.median(alone[1]) - np.median(alone[0]))
            if abs(darker) > _HEADING_LIGHT:
                heading[number] = np.sign(darker)
        log.info(
            "%d: frames flown north (1) or south (-1): %s",
            frames.flight.year,
            heading[np.unique(frame)],
        )
        return heading

    def _dark(
        self, frames: Frames, light: np.ndarray, ground: np.ndarray, lit: np.ndarray
    ) -> np.ndarray:
        """How much darker its shadows make the ``light`` of each cell: that of
        its frame, or of the whole flight where the frame has too few."""
        light = np.log(light / 255 + _FLOOR)
        sigma = _SUN_M / self.box.metres
        sunny = (ground & lit).astype(np.float32)
        share = blur(sunny, sigma)
        sun = blur(light * sunny, sigma) / np.maximum(share, 1e-3)
        # ``lit`` is some cells short, and the rim of a shadow is not all dark.
        deep = cv2.erode((~lit).astype(np.uint8), np.ones((11, 11))) > 0
        deep &= ground & (share > 0.02)
        found = (sun - light)[deep]
        if found.size < _DARK_CELLS:
            return np.full(self.box.shape, _USUAL_DARK, np.float32)
        frame = self._frame(frames)
        dark = np.full(len(frames.days), np.median(found))
        for number, cells in enumerate(np.bincount(frame[deep])):
            if cells >= _DARK_CELLS:
                dark[number] = np.median(found[frame[deep] == number])
        log.info(
            "%d: shadows are %s darker",
            frames.flight.year,
            ", ".join(f"{dark[number]:.2f}" for number in np.unique(frame)),
        )
        return np.maximum(dark, 0)[frame]

    def grade(self, view: View, kind: str) -> Grade:
        """What gives ``upright`` the colours of the photo."""
        coarse = self.box.at(self.box.level - _GRADE_LEVELS)
        first = self.views[0]
        if view is first:
            channels = self.light(view, kind).shape[-1]
            return Grade(
                coarse,
                np.ones(coarse.shape, np.float32),
                np.zeros((*coarse.shape, channels), np.float32),
            )

        def make() -> np.ndarray:
            both = (view.seen & view.lit & first.seen & first.lit)[..., None]
            both = both.astype(np.float32)
            share = both.mean()
            if not share:
                raise ValueError(f"{view.flight.year} shares no ground with the photo")

            def mean(values: np.ndarray) -> np.ndarray:
                values = values * both
                near = blur(shrunk(values, coarse.shape), _GRADE_M / coarse.metres)
                every = values.mean((0, 1)) / share
                return near.reshape(*coarse.shape, -1) + _GRADE_ALL * every

            weight = mean(np.ones((*self.box.shape, 1), np.float32))

            def of(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
                middle = mean(values) / weight
                spread = mean(values * values) / weight - middle * middle
                return middle, np.sqrt(np.maximum(spread, 1e-6)).mean(-1)

            middle, spread = of(self.light(view, kind))
            wanted, spread_there = of(self.light(first, kind))
            gain = np.clip(spread_there / spread, 0.5, 1)[..., None]
            return np.dstack([gain, wanted - middle * gain]).astype(np.float32)

        kept = self.store.made(f"grade-{kind}-{view.flight.year}", make)
        return Grade(coarse, kept[..., 0], kept[..., 1:])


def _lying(
    solid: np.ndarray, owner: np.ndarray, lean: np.ndarray, box: Box
) -> np.ndarray:
    """Cells to the east and to the south that each roof lies from its place."""
    cells = lean / (box.metres * box.shrink, -box.metres)
    return (cells[np.maximum(owner, 0)] * solid[..., None]).astype(np.float32)


def _righted(
    picture: np.ndarray, lying: np.ndarray, border: int = cv2.BORDER_REPLICATE
) -> np.ndarray:
    """``picture`` with what lies ``lying`` pixels away put back."""
    rows, columns = np.indices(lying.shape[:2], np.float32)
    return cv2.remap(
        picture,
        columns + lying[..., 0],
        rows + lying[..., 1],
        cv2.INTER_LINEAR,
        borderMode=border,
    )


def _parts(
    solid: np.ndarray, owner: np.ndarray
) -> Iterator[tuple[int, tuple[slice, slice], np.ndarray]]:
    """Each building with a height: its index, its window and its heights."""
    for number, window in enumerate(ndimage.find_objects(owner + 1)):
        if window is None:
            continue
        heights = np.where(owner[window] == number, solid[window], 0)
        if heights.any():
            yield number, window, heights


def _cover(
    solid: np.ndarray, owner: np.ndarray, lean: np.ndarray, box: Box
) -> np.ndarray:
    """The greatest height that lies on each cell, where each building lies
    ``lean`` metres east and north for each metre of its height."""
    rows, columns = solid.shape
    out = np.zeros(solid.shape, np.float32)
    for number, (down, across), heights in _parts(solid, owner):
        x, y = lean[number] / (box.metres * box.shrink, -box.metres)
        # Less than a cell of ground for each step, so that nothing is left out.
        step = min(1, 0.75 / max(np.hypot(x, y), 0.01))
        for height in np.arange(step, heights.max() + step, step):
            top, left = down.start + round(y * height), across.start + round(x * height)
            y0, x0 = max(top, 0), max(left, 0)
            y1 = min(top + heights.shape[0], rows)
            x1 = min(left + heights.shape[1], columns)
            if y0 >= y1 or x0 >= x1:
                continue
            there = heights[y0 - top : y1 - top, x0 - left : x1 - left] >= height
            part = out[y0:y1, x0:x1]
            part[there] = np.maximum(part[there], height)
    return cv2.morphologyEx(out, cv2.MORPH_CLOSE, np.ones((3, 3)))


def _clear(
    solid: np.ndarray, owner: np.ndarray, lean: np.ndarray, box: Box, margin: int
) -> tuple[np.ndarray, np.ndarray]:
    """Whether the way from each cell, ground or roof, is free; and what
    `_cover` says. Ground must be ``margin`` cells wide around it."""
    cover = _cover(solid, owner, lean, box)
    rows, columns = np.indices(solid.shape, np.float32)
    east, south = np.moveaxis(_lying(solid, owner, lean, box), -1, 0)

    def at(values: np.ndarray) -> np.ndarray:
        return cv2.remap(values, columns + east, rows + south, cv2.INTER_NEAREST)

    near = cv2.dilate(cover, np.ones((margin, margin)))
    free = np.where(solid > _LEAST_M, at(cover) <= solid + 2, at(near) < 1.5)
    return free, cover
