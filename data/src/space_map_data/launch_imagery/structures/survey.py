"""The heights and the buildings of a block, and what each flight sees of them.

All arrays are on ``Survey.box``, whose cells are two pixels of the photo wide.
A flight sees a point ``h`` metres up as far from its place as the lean of its
building says, so a building covers ground on one side of it.
"""

import logging
import math
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from scipy import ndimage

from ..grid import DEGREE_M, Box, blur, enlarged, grey, shrunk
from ..sites import BLOCK_LEVEL
from ..store import Store, name_of
from . import lidar
from .config import Flight, Stood
from .files import MARGIN_M, Block, block_box
from .findings import Finding
from .forest import Forest, Tone
from .frames import Frames, Overhead
from .shade import LEAST_M, covered, is_free, log_light, lying, righted
from .shapes import solar_tower
from .unseamed import Unseamed

if TYPE_CHECKING:
    from ..sources import Sources
    from .site import Site

log = logging.getLogger(__name__)

# Pixels that the margin of a window is a multiple of, for its coarsest arrays.
_MARGIN_STEP = 256
# Metres around an outline that are still the building: many are one off.
_LOOSE_M = 1.5e-5 * DEGREE_M
# The share of an outline that a building fills: on less stand a mast or the
# rims of a deck.
_FILLED = 0.5
# Metres of the tallest tree in the lidar, if the site does not say it.
_TREE_M = 25
# Levels from the cells to those of the frames on them.
_FRAME_LEVELS = 5
# Levels from the cells to those of a grade, and the metres that set one.
_GRADE_LEVELS, _GRADE_M = 3, 70
# The share of the whole window in a grade, for places that nothing sets.
_GRADE_ALL = 0.08


@dataclass(frozen=True)
class Sight:
    """How a flight shows the buildings."""

    flight: Flight
    # Its pictures, with every roof where the flight saw it.
    sources: Sources
    frames: Frames | Overhead | Unseamed
    found: Finding
    # Metres over the ground of the buildings of the lidar that it shows.
    solid: np.ndarray
    # The greatest height that shows at each cell in place of the ground.
    cover: np.ndarray


@dataclass(frozen=True)
class View(Sight):
    """What a flight sees."""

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
    offset``, in sRGB 0..1, channels last."""

    box: Box
    # One for all the channels, or one for each.
    gain: np.ndarray
    offset: np.ndarray

    def of(self, colours: np.ndarray, box: Box) -> np.ndarray:
        """``colours``, 0..1 on ``box``, as the photo would have them."""
        gain = enlarged(self.gain, self.box, box)
        return colours * gain + enlarged(self.offset, self.box, box)


@dataclass(frozen=True)
class Survey:
    """The window of one block."""

    site: Site
    block: Block
    # Keeps the arrays as long as the work on the window runs.
    store: Store

    @property
    def sources(self) -> Sources:
        return self.site.sources

    @cached_property
    def area(self) -> Box:
        """The ground of the window, in pixels of the photo."""
        ground = block_box(
            self.site.structures.mapped, self.block, self.sources.photo.level
        )
        margin = MARGIN_M / (ground.metres * ground.shrink)
        return ground.grown(math.ceil(margin / _MARGIN_STEP) * _MARGIN_STEP)

    @cached_property
    def box(self) -> Box:
        return self.area.at(self.area.level - 1)

    @property
    def inner(self) -> tuple[slice, slice]:
        """Where the block is on ``box``."""
        return block_box(self.box, self.block, self.box.level).within(self.box)

    def holds(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Whether places on the chart are on the block. A building belongs to the block of
        its middle."""
        box = block_box(self.box, self.block, BLOCK_LEVEL)
        column, row = map(np.floor, box.pixels(x, y))
        return (column >= box.x0) & (column < box.x1) & (row >= box.y0) & (row < box.y1)

    @cached_property
    def own(self) -> np.ndarray:
        """Which of the site's buildings belong to the block."""
        return self.holds(*self.site.middles)

    @property
    def heights(self) -> np.ndarray:
        """Metres over the ground of all that stands, trees too."""
        return self._land[0]

    @property
    def ground(self) -> np.ndarray:
        """Metres over the sea of the ground. On a hilly site it is level under each
        building."""
        return self._land[1]

    @property
    def relief(self) -> np.ndarray | None:
        """``ground`` where shadows and leans follow it: not past the lidar."""
        hilly = self.site.structures.hilly and np.isfinite(self.ground).all()
        return self.ground if hilly else None

    @cached_property
    def _land(self) -> np.ndarray:
        """`heights`, and the ground under them."""

        def make() -> np.ndarray:
            cells = np.stack(
                [np.full(self.box.shape, at, np.float32) for at in (-np.inf, np.inf)]
            )
            for block, part in self._surveyed():
                here = part.within(self.box)
                there = part.within(block_box(part, block, part.level))
                cells[:, *here] = self.site.cells(block)[:, *there]
            if not self.site.structures.lidar:
                # Trees that hang over a building, or a fault of the model.
                cells[0][self.owner >= 0] = 0
            top, low = cells
            for name in self.site.structures.mistaken:
                number = [row["id"] for row in self.site.buildings].index(name)
                low[self.owner == number] = np.inf
            ground = lidar.ground(low)
            if self.site.structures.hilly:
                ground = _levelled(ground, self.owner)
            return np.stack([lidar.heights(top, ground), ground])

        return self.store.made("land", make)

    def _surveyed(self) -> list[tuple[Block, Box]]:
        """The blocks with lidar in the window, and the cells of each there."""
        x0, y0, x1, y1 = self.box.at(BLOCK_LEVEL).tiles()
        return [
            (block, block_box(self.box, block, self.box.level).overlap(self.box))
            for y in range(y0, y1 + 1)
            for x in range(x0, x1 + 1)
            if (block := (x, y)) in self.site.surveyed
        ]

    @cached_property
    def known(self) -> np.ndarray:
        """The cells that the lidar covers: it can end inside a block."""
        there = np.zeros(self.box.shape, bool)
        for block, part in self._surveyed():
            _, low = self.site.cells(block)
            own = part.within(block_box(part, block, part.level))
            there[part.within(self.box)] = np.isfinite(low[own])
        return lidar.reached(there, self.box.metres)

    @property
    def _loose(self) -> float:
        return _LOOSE_M / self.box.unit[1]

    @cached_property
    def owner(self) -> np.ndarray:
        """The index in ``site.buildings`` of the one on each cell, or -1."""

        def make() -> np.ndarray:
            shapes = [
                (building["geometry"].buffer(self._loose), number)
                for number, building in enumerate(self.site.buildings)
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
    def repainted(self) -> np.ndarray:
        """The ground that takes the colour of that around it: under the tubes of
        solar telescopes, where the photo shows what a model stands for, and under
        a dish that hides it from all flights. No roof that is drawn takes those
        from the photo."""
        site, shapes = self.site, []
        for telescope in site.structures.solar_telescopes:
            (row,) = (row for row in site.buildings if row["id"] == telescope.building)
            loose = site.terrain.flat(row["geometry"].buffer(self._loose))
            shapes.append(loose.difference(solar_tower(site.terrain, telescope)))
        for model in site.structures.models:
            if model.pictured:
                lon, lat, across = model.pictured
                middle = site.terrain.at(np.array(lon), np.array(lat))
                shapes.append(shapely.Point(middle).buffer(across / 2))
        out = np.zeros(self.box.shape, bool)
        if shapes:
            out = self._cells(shapes) > 0
        if site.structures.stood:
            sight = self.sights[0]
            under = self._dishes(sight.flight, sight.found, shadow=False) > 0
            seen = np.any([view.seen for view in self.views], 0)
            out |= under & ~seen & (self.solid == 0)
        return out

    def _cells(self, shapes: list[shapely.Geometry]) -> np.ndarray:
        """The number of the shape on each cell, from 1, for ``shapes`` on the
        plane."""
        on_chart = self.site.terrain.on_chart
        placed = shapely.transform(
            shapes, lambda points: np.stack(on_chart(points), -1)
        )
        return rasterize(
            [(shape, number) for number, shape in enumerate(placed, 1)],
            self.box.shape,
            transform=self.box.transform,
            dtype="int32",
        )

    @cached_property
    def dishes(self) -> np.ndarray:
        """Where a dish stands in a photo or in the lidar, which is no tree."""
        spots = self.site.structures.stood
        if not spots:
            return np.zeros(self.box.shape, bool)
        return self._cells([*map(self.site.round, spots)]) > 0

    def shade(self, view: Sight) -> np.ndarray:
        """How dark the shadow of a dish is on each cell, or 0 where nothing says."""
        out = np.zeros(self.box.shape, np.float32)
        for spot in self.site.structures.stood:
            if spot.dark:
                falls = self._dishes(view.flight, view.found, shadow=True, only=spot)
                out = np.where(falls > 0, np.float32(spot.dark), out)
        return out

    def _dishes(
        self,
        flight: Flight,
        found: Finding,
        *,
        shadow: bool,
        only: Stood | None = None,
    ) -> np.ndarray:
        """The greatest height of a dish, or of the ``only`` one, that lies on each
        cell of a flight, or whose shadow does."""
        out = np.zeros(self.box.shape, np.float32)
        frames = self.site.frames(flight)
        for spot in [only] if only else self.site.structures.stood:
            if spot.year != flight.year:
                continue
            place = np.array([spot.lon]), np.array([spot.lat])
            owner = self._cells([self.site.round(spot)]) - 1
            if (owner < 0).all():
                continue
            way = (
                frames.shadow(*place, found.heading) if shadow else frames.lean(*place)
            )
            solid = np.where(owner == 0, np.float32(spot.height), 0)
            lies, _ = covered(solid, owner, way, self.box, self.relief)
            np.maximum(out, lies, out=out)
        return out

    @cached_property
    def solid(self) -> np.ndarray:
        """Metres over the ground of the buildings alone."""
        return self.store.made("solid", lambda: self.standing(self.site.righted))

    def standing(self, raised: np.ndarray) -> np.ndarray:
        """``measured`` with the buildings that are ``raised`` over nothing, and
        without those that the photo lacks."""
        there = (self.owner >= 0) & (raised[self.owner] != 0)
        heights = np.maximum(raised, 0)[self.owner]
        return np.where(there, heights, self.measured).astype(np.float32)

    @cached_property
    def measured(self) -> np.ndarray:
        """Metres over the ground of the buildings that the lidar has."""

        def make() -> np.ndarray:
            stands = (self.owner >= 0) & (self.heights > LEAST_M)
            count = len(self.site.buildings)
            shapes = [building["geometry"] for building in self.site.buildings]
            if self.site.structures.overgrown:
                m2 = shapely.area(shapes) * (self.box.metres / self.box.step) ** 2
                most = [
                    self.site.structures.most_m(row["id"], area * self.box.shrink)
                    for row, area in zip(self.site.buildings, m2, strict=True)
                ]
                stands &= self.heights < np.array(most)[self.owner]
            stood = np.bincount(self.owner[stands], minlength=count)
            shapes = shapely.clip_by_rect(shapes, *self.box.bounds)
            outlined = shapely.area(shapes) / self.box.step**2
            # Another outline can lie on a part of it.
            own = np.bincount(
                self.owner[(self.owner >= 0) & self.known], minlength=count
            )
            filled = stood / np.maximum(np.minimum(outlined, own), 1)
            stands &= filled[self.owner] >= _FILLED
            heights = cv2.medianBlur(np.array(self.heights), 5)
            return np.where(stands, heights, 0).astype(np.float32)

        return self.store.made("measured", make)

    @cached_property
    def leaves(self) -> np.ndarray:
        """Where the photo, as it was taken, has plants."""
        photo = self.sources.flight(self.site.structures.flights[0].year)
        return self.store.made("leaves", lambda: self.plants(photo))

    def plants(self, photo: Sources) -> np.ndarray:
        """Where ``photo`` has some: leaves are brighter in the near infrared
        than in red. Without any, green says it, and misses many in winter."""
        photo = photo.shore
        colours = shrunk(photo.read_photo(self.area)[0], self.box.shape)
        infrared = photo.photo.has_infrared
        bright = self._infrared(photo) if infrared else colours[..., 1]
        least = self.site.structures.alive
        return blur(bright, 4) > (1 + least) / (1 - least) * blur(colours[..., 0], 4)

    @property
    def most_tree_m(self) -> float:
        """Metres of ``heights`` over which nothing is a tree. `canopy` has only
        trees."""
        structures = self.site.structures
        return structures.tree_m or _TREE_M if structures.lidar else math.inf

    @cached_property
    def forest(self) -> Forest:
        def make() -> np.ndarray:
            stands = (self.owner >= 0) | self.dishes
            forest = Forest.of(
                self.heights,
                self.most_tree_m,
                stands,
                self.leaves,
                self.box,
            )
            return np.stack([forest.there, forest.height]).astype(np.float32)

        there, height = self.store.made("forest", make)
        return Forest(self.box, there > 0, height)

    @cached_property
    def sights(self) -> tuple[Sight, ...]:
        """Each flight, that of the photo first."""
        return tuple(self._sight(flight) for flight in self.site.structures.flights)

    @cached_property
    def views(self) -> tuple[View, ...]:
        """The same with all that they see."""
        return tuple(map(self._view, self.sights))

    def _lying(self, solid: np.ndarray, found: Finding) -> np.ndarray:
        """`lying` of the roofs: a frame of steel has none."""
        steel = np.isin(self.owner, list(self.site.towers))
        return lying(np.where(steel, 0, solid), self.owner, found.lean, self.box)

    def upright(self, view: Sight, kind: str) -> np.ndarray:
        """The picture of ``view`` with its roofs on their buildings, 0..255:
        its colours on ``area``, or its near infrared on ``box``."""

        def make() -> np.ndarray:
            lies = self._lying(view.solid, view.found)
            if kind == "infrared":
                values = righted(self._infrared(view.sources), lies)
                return np.rint(values).clip(0, 255).astype(np.uint8)
            colours, _ = view.sources.read_photo(self.area)
            return righted(colours, 2 * np.repeat(np.repeat(lies, 2, 0), 2, 1))

        return self.store.made(f"{kind}-{view.flight.year}", make)

    def light(self, view: Sight, kind: str) -> np.ndarray:
        """``upright`` on ``box``, 0..1, its channels last."""
        values = shrunk(self.upright(view, kind), self.box.shape) / 255
        return values.reshape(*self.box.shape, -1)

    def _infrared(self, sources: Sources) -> np.ndarray:
        coarse = self.box.at(min(self.box.level, sources.photo.edge_level))
        return enlarged(sources.read_infrared(coarse)[0], coarse, self.box)

    def _sight(self, flight: Flight) -> Sight:
        found = self.site.found[flight.year]
        solid = self.solid
        if found.gone.any():
            solid = np.where(found.gone[self.owner] & (self.owner >= 0), 0, solid)
        return Sight(
            flight,
            self.sources.flight(flight.year),
            self.site.frames(flight),
            found,
            solid,
            self.store.made(
                f"cover-{flight.year}",
                lambda: np.maximum(
                    self._covered(solid, found.lean)[0],
                    self._dishes(flight, found, shadow=False),
                ),
            ),
        )

    def _covered(
        self, solid: np.ndarray, way: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """`covered`, without the towers that stay in the photo."""
        stays = (self.owner >= 0) & self.site.kept[self.owner]
        return covered(
            np.where(stays, 0, solid), self.owner, way, self.box, self.relief
        )

    def _view(self, sight: Sight) -> View:
        def make() -> np.ndarray:
            solid, owner, found = sight.solid, self.owner, sight.found
            _, there = sight.sources.read_photo(self.box)
            free = is_free(sight.cover, solid, owner, found.lean, self.box, 5)
            lies = self._lying(solid, found)
            # A roof past the edge of the photo has no data either.
            there = righted(there.astype(np.float32), lies, cv2.BORDER_CONSTANT)
            there = there > 0.99
            cover, whose = self._covered(solid, found.shadow)
            dishes = self._dishes(sight.flight, found, shadow=True)
            cover = np.maximum(cover, dishes)
            lit = is_free(cover, solid, owner, found.shadow, self.box, 7)
            picture = grey(
                shrunk(sight.sources.read_photo(self.area)[0], self.box.shape)
            )
            crowns = self._shaded_crowns(cover, whose, picture, found)
            lit = np.where(self.forest.there, ~crowns, lit)
            dark = found.dark[self.frame(sight.frames)]
            planes = dark, there, there & free, lit
            return np.stack(planes).astype(np.float16)

        dark, *flags = self.store.made(f"view-{sight.flight.year}", make)
        there, seen, lit = (flag > 0 for flag in flags)
        return View(**vars(sight), there=there, seen=seen, lit=lit, dark=dark)

    def frame(self, frames: Frames | Overhead | Unseamed) -> np.ndarray:
        """The frame that shows each cell."""
        coarse = self.box.at(self.box.level - _FRAME_LEVELS)
        left, _, _, top = coarse.bounds
        down, right = np.indices(coarse.shape) + 0.5
        frame = frames.number(
            *coarse.lonlat(left + right * coarse.step, top - down * coarse.step)
        )
        side = 1 << _FRAME_LEVELS
        return np.repeat(np.repeat(frame, side, 0), side, 1)

    def _shaded_crowns(
        self, cover: np.ndarray, whose: np.ndarray, light: np.ndarray, found: Finding
    ) -> np.ndarray:
        """The forest in shadow, where `covered` gives ``cover`` and ``whose``
        for the shadows."""
        if not (whose >= 0).any():
            return np.zeros(self.box.shape, bool)
        rows, columns = ndimage.distance_transform_edt(
            whose < 0, return_distances=False, return_indices=True
        )
        nearest = whose[rows, columns]
        return self.forest.shaded(
            cover, found.lean[nearest], found.shadow[nearest], log_light(light)
        )

    def grade(self, sight: Sight, kind: str) -> Grade:
        """What gives ``upright`` the colours of the photo."""
        coarse = self.box.at(self.box.level - _GRADE_LEVELS)
        year, channels = sight.flight.year, 1 if kind == "infrared" else 3
        if year == self.site.structures.flights[0].year:
            return Grade(
                coarse,
                np.ones((*coarse.shape, 1), np.float32),
                np.zeros((*coarse.shape, channels), np.float32),
            )

        def make() -> np.ndarray:
            first = self.views[0]
            (view,) = (view for view in self.views if view.flight == sight.flight)
            both = (view.seen & view.lit & first.seen & first.lit)[..., None]
            both = both.astype(np.float32)
            share = both.mean()
            if not share:
                log.warning("%s: %d keeps its own colours", self.block, year)
                return np.dstack(
                    [np.ones(coarse.shape), *[np.zeros(coarse.shape)] * channels]
                ).astype(np.float32)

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

        # The meshes read it after the window is gone.
        name = name_of(f"grade-{kind}-{year}", self.block)
        kept = self.site.store.made(name, make)
        return Grade(coarse, kept[..., :1], kept[..., 1:])

    def crowns(self, view: View, kind: str) -> tuple[Tone, np.ndarray]:
        """What gives the forest of ``view``, in the colours that `grade` gives
        it, those of the sunlit forest around it in the photo. Then the share
        of each cell that takes it: forest in shadow in the photo itself, and
        in the sun in the others."""
        first = self.views[0]
        lit = view.lit != (view is first)
        tone = self.forest.tone(
            self.grade(view, kind).of(self.light(view, kind), self.box),
            view.seen & lit,
            self.light(first, kind),
            first.seen & first.lit,
        )
        takes = self.forest.there & lit & tone.known_on(self.box)[..., 0]
        return tone, blur(takes.astype(np.float32), 1).astype(np.float16)


def _levelled(ground: np.ndarray, owner: np.ndarray) -> np.ndarray:
    """``ground`` with one height under each building, the mean of what is around
    it: ``owner`` has its index on its cells, and -1 elsewhere."""
    there = owner >= 0
    count = np.bincount(owner[there])
    level = np.bincount(owner[there], ground[there]) / np.maximum(count, 1)
    out = ground.copy()
    out[there] = level[owner[there]]
    return out
