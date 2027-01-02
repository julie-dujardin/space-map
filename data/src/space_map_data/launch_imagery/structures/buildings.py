"""The mapped buildings, tanks, towers and launch pads of a block as meshes.

A building in the lidar has the heights of its roofs from there. The others
have the height of the map or of their shadow, or one that is usual for their
floors or their size.
"""

import logging
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property, partial

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize, shapes, sieve
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely import MultiPoint, Point, Polygon

from ..grid import TILE, Box, to_linear
from . import lidar
from .config import Cone, Deck, Radome, SolarTelescope, Tower, WaterTower
from .domes import Dome
from .outlines import domed
from .shapes import (
    Painted,
    Thing,
    cone_faces,
    cone_ring,
    crossed,
    cupola,
    framework,
    polygons,
    roof,
    sides,
    solar_tower,
    solar_tube,
    water_tower,
)
from .site import Site
from .survey import Survey
from .terrain import Terrain
from .walls import WallPhotos

log = logging.getLogger(__name__)

# Metres around an outline whose points can be of its dome.
_ROOM_M = 1
# Metres that an outline can be simplified by.
_SIMPLE_M = 0.15
# A water tower is drawn in place of what is mapped this near to it.
_WATER_TOWER_M = 14
# Metres between two buildings that touch, as outlines are drawn.
_TOUCH_M = 0.5
# Roofs of one building: the step of their heights, and the least height and
# area of one.
_STEP_M, _LEAST_M, _LEAST_M2 = 0.25, 1.8, 8
# The least area with a height of its own, and its share of the building: the usual
# one, and that where a wide building has a narrow tower.
_OWN_M2, _OWN, _NARROW = 25, 0.03, 0.01
_STOREY_M = 3.8
# Half the metres across of what is a roof beside a dome, and not its rim: at least
# this, and this share of the radius.
_RING_M, _RING = 1, 0.15
# The columns and the rows of a radome.
_COLUMNS, _ROWS = 80, 32
# A pad's top is cut to squares this wide, to follow its ramps.
_DECK_CELL_M = 10
# The last level of the meshes, which a photo can lack.
_FINEST = 16
# The share of a roof in the colour of its walls, and what the rest is.
_ROOF_SHARE, _PLAIN = 0.45, np.array((0.74, 0.73, 0.71))
_TALL_M = 100


@dataclass(frozen=True)
class _Pad:
    """A deck, on the plane."""

    deck: Deck
    shape: shapely.Geometry
    terrain: Terrain

    def heights(self, points: np.ndarray) -> np.ndarray:
        """Metres over the sea of its top."""
        up = np.ones(len(points))
        corners = shapely.get_coordinates(shapely.box(*self.shape.bounds))
        for ramp in self.deck.ramps:
            angle = math.radians(ramp.heading)
            way = np.array([math.sin(angle), math.cos(angle)])
            along = points @ way - (corners @ way).min() - ramp.start
            up = np.minimum(up, along / ramp.length)
        foot, top = self.deck.foot, self.deck.top
        climbs = foot + (top - foot) * np.maximum(up, 0)
        return np.maximum(climbs, self.terrain.ground(points) + 0.4)


def check(site: Site) -> None:
    """Raise where the outlines lack what the configuration of the site names,
    or where the seams do not fit it: each download has the newest ones."""
    structures, rows = site.structures, site.buildings
    for flight in structures.flights:
        if flight.seams:
            site.frames(flight)
    towers = {
        tower.building: [row for row in rows if tower.has(row)]
        for tower in structures.towers
    }
    works = {_name(row) for row in site.works}
    known = {row["id"] for row in site.works}
    faults = [
        *(
            []
            if structures.mapped.chart == site.sources.wide.chart
            else ["mapped on another chart than the site"]
        ),
        *(f"no building {name}" for name, found in towers.items() if not found),
        *(
            f"no deck {deck.name}"
            for deck in structures.decks
            if deck.name not in works
        ),
        *(
            f"no water tower {tower.work}"
            for tower in structures.water_towers
            if not tower.place and tower.work not in known
        ),
        *(
            f"no outline {outline}"
            for outline in (
                *structures.bare,
                *structures.mistaken,
                *(name for name in structures.given if name not in known),
                *(name for name, *_ in (*structures.moved, *structures.traced)),
                *(telescope.building for telescope in structures.solar_telescopes),
                *(cone.building for cone in structures.cones),
                *(radome.building for radome in structures.radomes),
            )
            if outline not in {row["id"] for row in rows}
        ),
        *(
            f"no building {name}"
            for flight in structures.flights
            for name in {name for name, *_ in flight.leans}
            - {row["id"] for row in rows}
            - {_name(row) for row in rows}
        ),
        *(
            f"no height of {tower.building}"
            for tower in structures.towers
            if not tower.height
            and not all(row["height"] for row in towers[tower.building])
        ),
    ]
    if faults:
        raise ValueError(f"the outlines have {', '.join(faults)}")


@dataclass(frozen=True)
class Buildings:
    survey: Survey
    terrain: Terrain
    _found: Counter[str] = field(default_factory=Counter)

    def things(self) -> list[Thing]:
        out = [
            *(
                thing
                for pad in self._pads
                if self._holds(pad.shape)
                for thing in self._deck(pad)
            ),
            *(
                thing
                for number in np.flatnonzero(self.survey.own).tolist()
                if self._pictured(self.survey.site.middles[:, number])
                for thing in self._building(number)
            ),
            *self._tanks(),
        ]
        log.info(
            "%s: %d structures: %s",
            self.survey.block,
            len(out),
            ", ".join(f"{count} {kind}" for kind, count in self._found.items()),
        )
        return out

    def _holds(self, shape: shapely.Geometry) -> bool:
        """Whether a shape on the plane belongs to the block, and is on the photo."""
        middle = np.array(
            self.terrain.on_chart(shapely.get_coordinates(shape.centroid))
        )
        return bool(self.survey.holds(*middle)[0]) and self._pictured(middle[:, 0])

    def _pictured(self, middle: np.ndarray) -> bool:
        """Whether the photo shows the middle of something, on the chart."""
        return bool(self.survey.site.pictured(middle[:1], middle[1:])[0, 0])

    @cached_property
    def _cloud(self) -> lidar.Cloud:
        site = self.survey.site
        return lidar.Cloud(
            self.survey.box,
            [
                self._around(flat)
                for number in np.flatnonzero(self.survey.own).tolist()
                for outline in polygons(site.buildings[number]["geometry"])
                for flat in [self.terrain.flat(outline)]
                if domed(site.buildings[number]) or self._may_be_dome(flat)
            ],
        )

    def _around(self, flat: Polygon) -> Box:
        """The ground that the points of a dome on an outline are on."""
        x, y = self.terrain.on_chart(shapely.get_coordinates(flat.buffer(_ROOM_M)))
        level = self.survey.box.level
        return self.survey.box.over(level, x.min(), y.min(), x.max(), y.max())

    @cached_property
    def _pads(self) -> list[_Pad]:
        decks = {deck.name: deck for deck in self.survey.site.structures.decks}
        return [
            _Pad(decks[name], self.terrain.flat(row["geometry"]), self.terrain)
            for row in self.survey.site.works
            if (name := _name(row)) in decks
        ]

    @cached_property
    def _water_towers(self) -> list[Point]:
        site = self.survey.site
        return [
            self.terrain.flat(site.buildings[number]["geometry"]).centroid
            for number, tower in site.towers.items()
            if isinstance(tower, WaterTower)
        ]

    def _of_water_tower(self, shape: shapely.Geometry) -> bool:
        middle = shape.centroid
        return any(
            middle.distance(tower) < _WATER_TOWER_M for tower in self._water_towers
        )

    def _foot(self, place: Point) -> float:
        """Metres over the sea of what a building stands on: a pad or the
        ground."""
        points = shapely.get_coordinates(place)
        for pad in self._pads:
            if pad.shape.contains(place):
                return float(pad.heights(points)[0])
        return float(self.terrain.ground(points)[0])

    @cached_property
    def _largest(self) -> np.ndarray:
        """The index of the largest building of those that touch, for each."""
        rows = self.survey.site.buildings
        shapes = [self.terrain.flat(row["geometry"]) for row in rows]
        pairs = shapely.STRtree(shapes).query(
            shapes, predicate="dwithin", distance=_TOUCH_M
        )
        links = coo_matrix((np.ones(len(pairs[0])), pairs), (len(rows), len(rows)))
        count, group = connected_components(links)
        largest = np.zeros(count, int)
        up = np.argsort(shapely.area(shapes), kind="stable")
        largest[group[up]] = up
        return largest[group]

    def _foot_of(self, number: int, place: Point) -> float:
        """`_foot` at a ``place`` of a building, which can be ``joined`` to others."""
        survey = self.survey
        if not survey.site.structures.joined:
            return self._foot(place)
        first = self._largest[number]
        own, others = (survey.owner == at for at in (number, first))
        if first == number or not own.any() or not others.any():
            return self._foot(place)
        if not survey.known[own | others].all():
            return self._foot(place)
        shape = self.terrain.flat(survey.site.buildings[first]["geometry"])
        up = survey.ground[own].mean() - survey.ground[others].mean()
        return self._foot(shape.representative_point()) + float(up)

    def _thing(self, shape: shapely.Geometry, area: float, height: float) -> Thing:
        x, y = self.terrain.shown(shapely.get_coordinates(shape)[0])
        return Thing((float(x), float(y)), area, height)

    def _pieces[G: shapely.Geometry](self, shape: G) -> list[G] | list[Polygon]:
        """``shape``, cut where it reaches more than a tile from its middle: a
        mesh shows the photo of its own tile and of those around it."""
        box = self.survey.area
        # The plane can be turned on the grid of the tiles.
        turned = np.abs(box.to_chart(np.eye(2))).sum(0)
        step = min(box.step, box.at(_FINEST).step)
        tile = np.multiply(self.terrain.box.unit, TILE * step) / turned
        middle = shapely.get_coordinates(shape.representative_point())
        reach = np.abs(np.reshape(shape.bounds, (2, 2)) - middle).max(0)
        if (reach <= tile).all():
            return [shape]
        return [part for square in _squares(shape, *tile) for part in _outlines(square)]

    def _deck(self, pad: _Pad) -> Iterator[Thing]:
        for shape in self._pieces(pad.shape):
            thing = self._thing(
                shape.representative_point(), pad.shape.area, pad.deck.top
            )
            for outline in _outlines(shape):
                thing.draped += [
                    roof(self.terrain, part, pad.heights)
                    for part in _squares(outline, _DECK_CELL_M, _DECK_CELL_M)
                ]
                thing.painted += sides(
                    self.terrain,
                    shapely.segmentize(outline, _DECK_CELL_M / 2),
                    pad.deck.foot,
                    pad.heights,
                    to_linear(255 * 0.9 * self._colour(outline)),
                )
            yield thing

    def _tower(self, number: int, tower: Tower | WaterTower) -> Thing:
        row = self.survey.site.buildings[number]
        shape = self.terrain.flat(row["geometry"])
        middle, height = shape.centroid, tower.height or row["height"]
        thing = self._thing(middle, shape.area, height)
        thing.casts = not self.survey.site.shaded[number]
        foot = self._foot(middle)
        at = shapely.get_coordinates(middle)[0]
        if isinstance(tower, WaterTower):
            parts = water_tower(self.terrain, at, foot, height, tower)
        elif tower.cross:
            parts = crossed(self.terrain, at, foot, tower.cross)
        else:
            parts = framework(self.terrain, shape, foot, height, tower)
        thing.painted += parts
        self._found["towers"] += 1
        return thing

    def _solar_telescope(
        self, number: int, telescope: SolarTelescope
    ) -> Iterator[Thing]:
        tower = solar_tower(self.terrain, telescope)
        middle = tower.centroid
        foot = self._foot(middle)
        yield from self._roofed(number, foot, [(tower, telescope.height)])
        area = self.terrain.flat(self.survey.site.buildings[number]["geometry"]).area
        thing = self._thing(middle, area, telescope.mirror)
        thing.casts = not self.survey.site.shaded[number]
        thing.painted += solar_tube(self.terrain, foot, telescope)
        self._found["solar telescopes"] += 1
        yield thing

    def _building(self, number: int) -> Iterator[Thing]:
        site = self.survey.site
        if tower := site.towers.get(number):
            yield self._tower(number, tower)
            return
        row = site.buildings[number]
        shape = self.terrain.flat(row["geometry"])
        if row["is_underground"] or self._of_water_tower(shape):
            return
        for telescope in site.structures.solar_telescopes:
            if telescope.building == row["id"]:
                yield from self._solar_telescope(number, telescope)
                return
        cones = [cone for cone in site.structures.cones if cone.building == row["id"]]
        if cones:
            for outline in polygons(shape):
                yield from self._coned(number, outline, cones)
            return
        radomes = [
            radome for radome in site.structures.radomes if radome.building == row["id"]
        ]
        if radomes:
            yield from self._radomes(number, shape, radomes)
            return
        empty = site.empty[number]
        if empty and not site.newer[number]:
            self._found["outlines that the photo has empty"] += 1
            return
        for outline in polygons(row["geometry"]):
            flat = self.terrain.flat(outline)
            foot = self._foot_of(number, flat.representative_point())
            # What the lidar has on such a one was there before.
            before = empty or site.raised[number] or site.renewed[number]
            if dome := None if before else self._dome(number, flat):
                self._found["domes"] += 1
                yield from self._domed(number, flat, foot, dome)
                continue
            most = site.structures.most_m(row["id"], flat.area)
            roofs = [] if before else self._roofs(outline, most)
            if not roofs:
                # The map has the crowns there too.
                known = row | {"height": None} if site.wooded[number] else row
                height, how = _usual(
                    known,
                    flat.area,
                    float(site.raised[number]),
                    self._sources.get(row["id"], "the map"),
                )
                self._found[how] += 1
                yield from self._solids(
                    flat, foot, height, shown=not empty, casts=not site.shaded[number]
                )
                continue
            self._found["buildings in the lidar"] += 1
            yield from self._roofed(number, foot, roofs)

    def _roofed(
        self, number: int, foot: float, roofs: list[tuple[Polygon, float]]
    ) -> Iterator[Thing]:
        tall = max((height for _, height in roofs), default=0) > _TALL_M
        picture = partial(self._photos.picture, number, tall)
        casts = not self.survey.site.shaded[number]
        for part, height in roofs:
            yield from self._solids(part, foot, height, picture, casts=casts)

    def _dome(self, number: int, flat: Polygon) -> Dome | None:
        """The dome that the lidar has on an outline, with its heights over the
        ground."""
        site = self.survey.site
        known = domed(site.buildings[number])
        if not site.structures.lidar or not (known or self._may_be_dome(flat)):
            return None
        own = self.survey.owner == number
        if not own.any():
            return None
        room, around = flat.buffer(_ROOM_M), self._around(flat)
        for files in site.sources.structures.lidar(around):
            parts = [*self._cloud.points(files, around)]
            if not parts:
                continue
            x, y, heights = map(np.concatenate, zip(*parts, strict=True))
            places = self.terrain.plane(x, y)
            there = shapely.contains_xy(room, *places.T)
            if not there.any():
                continue
            heights = heights - np.median(self.survey.ground[own])
            there &= heights > _LEAST_M
            return Dome.of(flat, places[there], heights[there], whole=known)
        return None

    def _may_be_dome(self, flat: Polygon) -> bool:
        site = self.survey.site
        if not site.structures.domes_km:
            return site.structures.domes
        places = np.array(site.sources.site.places).T
        away = MultiPoint(self.terrain.at(*places)).distance(flat)
        return site.structures.domes and away < 1000 * site.structures.domes_km

    def _domed(
        self, number: int, flat: Polygon, foot: float, dome: Dome
    ) -> Iterator[Thing]:
        """A building with a ``dome``: the drum under it, and the roofs around."""
        colour = to_linear(255 * self._photos.colour(number, *_on_dome(dome)))
        (drum,) = _outlines(dome.ground)
        walls = len(drum.exterior.coords) - 1
        for thing in self._roofed(number, foot, [(dome.ground, dome.spring)]):
            thing.painted.append(cupola(self.terrain, dome, foot, walls, colour))
            thing.height = dome.top
            yield thing
        yield from self._beside(number, foot, flat, dome.ground)

    def _coned(self, number: int, flat: Polygon, cones: list[Cone]) -> Iterator[Thing]:
        """A building with ``cones``, and the roofs around."""
        grounds = [Polygon(cone_ring(self.terrain, cone, 0)) for cone in cones]
        foot = self._foot(grounds[0].centroid)
        for cone, ground in zip(cones, grounds, strict=True):
            yield from self._cone(number, foot, cone, ground)
        yield from self._beside(number, foot, flat, shapely.union_all(grounds))

    def _cone(
        self, number: int, foot: float, cone: Cone, ground: Polygon
    ) -> Iterator[Thing]:
        shares = np.linspace(0.1, 0.9, 9)
        rings = [cone_ring(self.terrain, cone, share) for share in shares]
        up = cone.start + shares * (cone.height - cone.start)
        colour = self._photos.colour(
            number, np.concatenate(rings), np.repeat(up, cone.sides)
        )
        for thing in self._roofed(number, foot, [(ground, cone.start)]):
            thing.painted += cone_faces(
                self.terrain, foot, cone, to_linear(255 * colour)
            )
            thing.height = cone.height
            yield thing
        self._found["cones"] += 1

    def _radomes(
        self, number: int, shape: shapely.Geometry, radomes: list[Radome]
    ) -> Iterator[Thing]:
        """The whole building up to its roof, and the balls on that."""
        roofs = [(part, radomes[0].roof) for part in polygons(shape)]
        domes = []
        for radome in radomes:
            middle = self.terrain.at(*np.array(radome.place))
            spring = radome.roof + radome.wall
            ball, high = radome.across / 2, radome.top - spring
            rim = math.sqrt(high * (2 * ball - high))
            dome = Dome(tuple(middle), rim, spring, radome.top)
            domes.append((Point(middle), ball, dome))
            if radome.wall:
                roofs.append((dome.ground, spring))
        foot = self._foot(domes[0][0])
        yield from self._roofed(number, foot, roofs)
        for middle, ball, dome in domes:
            thing = self._thing(middle, math.pi * ball**2, dome.top)
            thing.casts = not self.survey.site.shaded[number]
            colour = to_linear(255 * self._photos.colour(number, *_on_dome(dome)))
            thing.painted.append(
                cupola(self.terrain, dome, foot, _COLUMNS, colour, _ROWS)
            )
            self._found["radomes"] += 1
            yield thing

    def _beside(
        self, number: int, foot: float, flat: Polygon, ground: Polygon
    ) -> Iterator[Thing]:
        """The roofs of a building around the ``ground`` of its dome or cone, but for
        those that a dish hides from the lidar."""
        site = self.survey.site
        dishes = [site.round(spot) for spot in site.structures.stood]
        beside = flat.difference(shapely.union_all([ground, *dishes]))
        rim = max(_RING_M, _RING * math.sqrt(ground.area / math.pi))
        for part in polygons(beside.buffer(-rim).buffer(rim).intersection(beside)):
            outline = shapely.transform(
                part, lambda points: np.stack(self.terrain.on_chart(points), -1)
            )
            yield from self._roofed(number, foot, self._roofs(outline))

    def _tanks(self) -> Iterator[Thing]:
        for row in self.survey.site.works:
            if row["class"] != "storage_tank":
                continue
            whole = self.terrain.flat(row["geometry"])
            if not self._holds(whole):
                continue
            given = self.survey.site.structures.given.get(row["id"])
            for outline in polygons(row["geometry"]):
                flat = self.terrain.flat(outline)
                if self._of_water_tower(flat):
                    continue
                across = 2 * math.sqrt(flat.area / math.pi)
                guess = row["height"] or min(max(0.7 * across, 3), 14)
                self._found["tanks"] += 1
                foot = self._foot(flat.representative_point())
                known = [(flat, given)] if given else []
                if not known and self.survey.site.structures.lidar:
                    known = self._roofs(outline)
                for part, height in known or [(flat, guess)]:
                    # The building on its outline casts it, or the photo has it.
                    yield from self._solids(part, foot, height, casts=False)

    def _solids(
        self,
        shape: Polygon,
        foot: float,
        height: float,
        picture: partial | None = None,
        *,
        shown: bool = True,
        casts: bool = True,
    ) -> Iterator[Thing]:
        """``shape`` from the ground to a flat roof, on which the photo lies if
        the building is ``shown`` there."""

        def top(points: np.ndarray) -> np.ndarray:
            return np.full(len(points), foot + height)

        for whole in _outlines(shape):
            for outline in self._pieces(whole):
                thing = self._thing(outline.representative_point(), whole.area, height)
                thing.casts = casts
                colour = self._colour(outline)
                colour = _ROOF_SHARE * colour + (1 - _ROOF_SHARE) * _PLAIN
                colour = to_linear(255 * colour)
                face = roof(self.terrain, outline, top)
                if shown:
                    thing.draped.append(face)
                else:
                    thing.painted.append(
                        Painted(face.points, face.normals, colour, face.triangles)
                    )
                thing.painted += sides(
                    self.terrain,
                    outline,
                    foot,
                    top,
                    colour,
                    picture and partial(picture, height),
                )
                yield thing

    @cached_property
    def _sources(self) -> dict[str, str]:
        """What gave the heights of the configuration, by building."""
        structures = self.survey.site.structures
        return {
            **dict.fromkeys(dict(structures.heights), "a source"),
            **dict.fromkeys(dict(structures.by_eye), "the photo, by eye"),
        }

    @cached_property
    def _photos(self) -> WallPhotos:
        return WallPhotos(self.survey, self.terrain)

    def _colour(self, outline: Polygon) -> np.ndarray:
        """That of the map around ``outline``, sRGB 0..1."""
        corners = shapely.get_coordinates(outline)
        return self.survey.site.colour(*self.terrain.shown(corners))

    @cached_property
    def _heights(self) -> np.ndarray:
        return cv2.medianBlur(np.array(self.survey.heights), 3)

    def _roofs(
        self, outline: Polygon, most: float = math.inf
    ) -> list[tuple[Polygon, float]]:
        """The flat roofs of a building, on the plane, with their heights; none
        where the lidar has no such building, or only what is ``most`` metres high
        or more."""
        around = self.survey.box
        cells = around.over(around.level, *outline.bounds).grown(2)
        if cells.overlap(around) != cells:
            return []
        if not self.survey.known[cells.within(self.survey.box)].all():
            return []
        inside = rasterize([outline], cells.shape, transform=cells.transform) > 0
        heights = self._heights[cells.within(self.survey.box)]
        # Walls blur the heights at the rim.
        inner = ndimage.binary_erosion(inside, iterations=2)
        if inner.sum() <= 20:
            inner = inside
        if not inner.any() or np.median(heights[inner]) < _LEAST_M:
            return []
        flat = self.terrain.flat(outline)
        cell_m2 = cells.metres**2 * cells.shrink
        share = _NARROW if self.survey.site.structures.narrow else _OWN
        least_m2 = max(_OWN_M2, share * flat.area)
        tops = _tops(heights[inner], cell_m2, least_m2)
        tops = tops[tops < most]
        if not len(tops):
            return []
        if len(tops) == 1:
            return [(flat, float(tops[0]))]
        steps = np.abs(cv2.medianBlur(heights, 5)[..., None] - tops)
        nearest = ndimage.distance_transform_edt(
            ~inner, return_distances=False, return_indices=True
        )
        # Numbers from 1: `shapes` and `sieve` take 0 for nothing.
        level = (steps.argmin(-1) + 1).astype(np.uint8)[tuple(nearest)]
        level = sieve(level, max(4, int(30 / cell_m2)))
        roofs = []
        for number in np.unique(level):
            parts = [
                shapely.geometry.shape(part)
                for part, _ in shapes(level, level == number, transform=cells.transform)
            ]
            # The steps of the cells go, and with them the joints of the parts.
            part = self.terrain.flat(shapely.union_all(parts)).simplify(1.2)
            roofs += [
                (piece, float(tops[number - 1]))
                for piece in polygons(part.buffer(0.05).intersection(flat))
                if piece.area > _LEAST_M2
            ]
        return roofs or [(flat, float(np.median(heights[inner])))]


def _tops(heights: np.ndarray, cell_m2: float, least_m2: float) -> np.ndarray:
    """The heights that at least ``least_m2`` of a building has."""
    counts, edges = np.histogram(heights, np.arange(0, 180, _STEP_M))
    often = ndimage.gaussian_filter1d(counts.astype(np.float64), 2)
    often[: round(2 / _STEP_M)] = 0
    # A hill of the curve is about five steps wide.
    peaks = (often == ndimage.maximum_filter1d(often, 17)) & (
        often * 5 * cell_m2 > least_m2
    )
    tops = edges[:-1][peaks] + _STEP_M / 2
    return tops if len(tops) else np.array([np.median(heights)])


def _on_dome(dome: Dome) -> tuple[np.ndarray, np.ndarray]:
    """Places on a dome, and their heights over the foot of the building."""
    side = np.linspace(-1, 1, 41)
    unit = np.stack(np.meshgrid(side, side), -1).reshape(-1, 2)
    unit = unit[np.hypot(*unit.T) < 0.95] * dome.radius
    fall = dome.ball - np.sqrt(dome.ball**2 - (unit**2).sum(1))
    return unit + dome.middle, dome.top - fall


def _usual(row: dict, area: float, raised: float, source: str) -> tuple[float, str]:
    """The height of a building that no lidar has, and how it is known.
    ``raised`` is that of its shadow, or 0, and ``source`` has given that of the
    row."""
    if row["height"]:
        return row["height"], f"with the height of {source}"
    if raised:
        return raised, "with the height of their shadow"
    if row["num_floors"]:
        return _STOREY_M * row["num_floors"], "with a count of floors"
    height = 3.5 if area < 80 else 5 if area < 600 else 8
    return height, "with a height for their size"


def _outlines(shape: shapely.Geometry) -> list[Polygon]:
    """Simple outlines, their outer rings anticlockwise."""
    return [
        shapely.geometry.polygon.orient(part)
        for part in polygons(shape.simplify(_SIMPLE_M))
    ]


def _squares(shape: shapely.Geometry, width: float, height: float) -> Iterator[Polygon]:
    """``shape`` cut by a grid from its corner."""
    west, south, east, north = shape.bounds
    for x in np.arange(west, east, width):
        for y in np.arange(south, north, height):
            square = shapely.box(x, y, x + width, y + height)
            yield from polygons(shape.intersection(square))


def _name(row: dict) -> str | None:
    return (row["names"] or {}).get("primary")
