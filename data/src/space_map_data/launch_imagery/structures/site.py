"""A site as one: what its windows share, and the work on each of them.

A site does not fit in memory, so it is done a block of the photo at a time.
``Survey`` is the window of one block, with some ground around it. All that
neighbours must agree on is here.
"""

import logging
import multiprocessing
import shutil
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import cached_property, partial
from typing import TYPE_CHECKING

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS

from ..grid import TILE, Box
from ..sites import BLOCK_LEVEL
from ..store import Store, name_of
from . import canopy, lidar, shadows
from .config import Flight, Stood, Structures, Tower, WaterTower
from .files import Block, block_box
from .findings import Finding, measure, settled
from .fitting import fitted
from .frames import Frames, Overhead, days_of
from .outlines import measured
from .survey import LOOSE_M, Survey
from .terrain import Terrain
from .unseamed import Unseamed, scored

if TYPE_CHECKING:
    from ..sources import Sources

# Threads of OpenCV in each process with windows: more take more memory.
_THREADS = 3
# Metres across under which a mast hides less than the patch that would fill it.
_MAST_M = 3
# The names of what is kept of a flight without seams, as `Unseamed` takes it.
_UNSEAMED = "seen-leans", "seen-slope", "seen-shadows"


@dataclass(frozen=True)
class Site:
    # With the folder of the upright photo.
    sources: Sources
    # Keeps the arrays as long as the build runs.
    store: Store
    # Windows at a time. One with buildings takes 3.5 GB.
    workers: int = 1

    @property
    def structures(self) -> Structures:
        return self.sources.structures.structures

    @cached_property
    def surveyed(self) -> frozenset[Block]:
        """The blocks with lidar."""
        return frozenset(self.sources.surveyed)

    @cached_property
    def built(self) -> list[Block]:
        """The blocks whose photo buildings can change."""
        return self.sources.built

    @cached_property
    def buildings(self) -> list[dict]:
        """Overture's buildings on the photo or near it, past the lidar too."""
        blocks = frozenset(self.sources.blocks.all)
        return self._fitted(self.sources.structures.standing(blocks))

    @cached_property
    def towers(self) -> dict[int, Tower | WaterTower]:
        """Those of ``buildings`` that are frames of steel, by their index."""
        towers = (*self.structures.towers, *self.structures.water_towers)
        return {
            number: tower
            for number, row in enumerate(self.buildings)
            for tower in towers
            if tower.has(row)
        }

    @cached_property
    def kept(self) -> np.ndarray:
        """The towers that stay in the photo, with their shadow: thin masts, and
        water towers newer than the other flights, which show the ground of
        before their pad."""
        out = np.zeros(len(self.buildings), bool)
        years = [flight.year for flight in self.structures.flights[1:]]
        for number, tower in self.towers.items():
            if isinstance(tower, WaterTower):
                out[number] = tower.since > max(years, default=9999)
            else:
                out[number] = bool(tower.foot) and tower.foot[2] < _MAST_M
        return out

    @cached_property
    def works(self) -> list[dict]:
        """Overture's tanks, towers and launch pads."""
        rows = self.sources.structures.outlines("infrastructure")
        tanks = [row for row in rows if row["class"] == "storage_tank"]
        others = [row for row in rows if row["class"] != "storage_tank"]
        return others + self._fitted(tanks)

    def _fitted(self, rows: list[dict]) -> list[dict]:
        if not self.structures.fitted:
            return rows
        return fitted(self.sources.structures, rows)

    @cached_property
    def places(self) -> np.ndarray:
        """The longitudes and the latitudes of `middles`."""
        return np.stack(self.structures.mapped.lonlat(*self.middles))

    @cached_property
    def middles(self) -> np.ndarray:
        """Where the middles of ``buildings`` are on the chart."""
        shapes = np.array([row["geometry"] for row in self.buildings], object)
        return shapely.get_coordinates(shapely.centroid(shapes)).T

    @cached_property
    def mapped(self) -> frozenset[Block]:
        """The blocks of the photo with the middle of something that Overture
        has."""
        shapes = [row["geometry"] for row in (*self.buildings, *self.works)]
        places = shapely.get_coordinates(shapely.centroid(np.array(shapes, object)))
        there = frozenset(
            map(tuple, np.floor(self._in_blocks(*places.T)).astype(int).tolist())
        )
        return there.intersection(self.sources.blocks.all)

    @cached_property
    def wooded(self) -> np.ndarray:
        """Which buildings stand under tall trees."""
        x, y = self.middles
        out = np.zeros(len(x), bool)
        for box in self.structures.wooded:
            left, bottom, right, top = box.bounds
            out |= (x > left) & (x < right) & (y > bottom) & (y < top)
        return out

    @cached_property
    def homes(self) -> np.ndarray:
        """The index in ``built`` of the block that measures each building: that
        of its middle, or the nearest one where its middle is past the lidar."""
        at = self._in_blocks(*self.middles)
        first = np.array(self.built)[:, None]
        off = np.maximum(np.maximum(first - at, at - first - 1), 0)
        return np.hypot(*np.moveaxis(off, -1, 0)).argmin(0)

    def _in_blocks(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """The column and the row of blocks of places on the chart, with the part of
        the block."""
        first = self.structures.mapped.of_tiles(BLOCK_LEVEL, 0, 0, 0, 0)
        return np.stack(first.pixels(x, y), -1) / TILE

    def frames(self, flight: Flight) -> Frames | Overhead | Unseamed:
        """How ``flight`` sees what stands; ``found`` first makes that of one
        without seams."""
        if flight.seams:
            return Frames.read(self.sources.structures.seams(flight), flight)
        if flight.orbit:
            return Overhead(flight)
        kept = [self.store.get(f"{name}-{flight.year}") for name in _UNSEAMED]
        return Unseamed(flight, *kept)

    def by_eye(self, flight: Flight) -> dict[int, tuple[float, float]]:
        """The leans that the configuration has of ``flight``, by the index of
        the building."""
        return {
            number: (east, north)
            for name, east, north in flight.leans
            for number, row in enumerate(self.buildings)
            if name in (row["id"], (row["names"] or {}).get("primary"))
        }

    @cached_property
    def terrain(self) -> Terrain:
        return Terrain(self.structures.mapped, self.on_map, self.relief)

    def relief(self) -> tuple[Box, np.ndarray] | None:
        """The ground of the site's own patch of the heights, metres over the sea."""
        if not self.structures.lidar:
            return None
        box = type(self.structures.mapped)(*self.store.get("relief-box").tolist())
        return box, self.store.get("relief")

    def round(self, spot: Stood) -> shapely.Polygon:
        """The ground under a dish, on the plane."""
        middle = self.terrain.at(np.array(spot.lon), np.array(spot.lat))
        return shapely.Point(middle).buffer(spot.across / 2)

    @cached_property
    def found(self) -> dict[int, Finding]:
        """What the windows say together of each flight, by its year. Empty for a
        site without buildings on its lidar."""
        self.each(_read_cells, self._without("lidar", self.surveyed))
        if not any(np.isfinite(self.cells(block)[1]).any() for block in self.surveyed):
            raise ValueError(f"{self.structures.lidar} has no points of the ground")
        self._see_unseamed()
        self.each(_measure, self._without("evidence-tall", self.built))
        return settled(self, self._evidence) if self.built else {}

    def _see_unseamed(self) -> None:
        """Keep what ``frames`` needs of each flight without seams."""
        first = self.structures.mapped.of_tiles(BLOCK_LEVEL, 0, 0, 0, 0)
        middles = (np.array(self.built).reshape(-1, 2).T + 0.5) * TILE
        blocks = np.stack(first.lonlat(*first.spots(*middles)), -1)
        for flight in self.structures.flights:
            year = flight.year
            if flight.seams or flight.orbit:
                continue
            if self.store.path(f"{_UNSEAMED[-1]}-{year}").exists():
                continue
            self.each(
                partial(_score, flight=flight),
                self._without(f"shadows-{year}", self.built),
            )
            leans, shadows = (
                [self.store.get(name_of(f"{name}-{year}", at)) for at in self.built]
                for name in ("leans", "shadows")
            )
            by_eye = self.by_eye(flight)
            own = [self.places[:, self.homes == at] for at in range(len(self.built))]
            seen = Unseamed.settled(
                flight,
                np.concatenate(own, 1).T,
                np.concatenate(leans),
                blocks,
                np.stack(shadows),
                np.hstack([self.places[:, list(by_eye)].T, [*by_eye.values()]])
                if by_eye
                else np.zeros((0, 4)),
            )
            for name, values in zip(
                _UNSEAMED, (seen.leans, seen.slope, seen.shadows), strict=True
            ):
                self.store.keep(f"{name}-{year}", values)

    @cached_property
    def raised(self) -> np.ndarray:
        """Metres of the buildings that the lidar lacks, from the map or from
        their shadows: 0 where neither says, and -1 where the photo has none."""
        out = np.zeros(len(self.buildings), np.float32)
        if self.found:
            out += self._evidence("raised")
        return out

    @cached_property
    def righted(self) -> np.ndarray:
        """``raised`` for what the photo is changed by. Without lidar only the
        pictures say how a building leans: where they do not, the photo stays."""
        if self.structures.lidar or not self.found:
            return self.raised
        sure = self.found[self.structures.flights[0].year].sure
        return np.where(sure | (self.raised < 0), self.raised, 0)

    @cached_property
    def empty(self) -> np.ndarray:
        """The outlines on which the photo shows no building."""
        out = self.raised < 0
        if self.found:
            gone = self.found[self.structures.flights[0].year].gone
            # The shadow of a low one can lie on others or in clutter. That of a
            # tall one cannot be missed.
            low = self._evidence("high") < shadows.PLAIN_M
            seen = low & (self._evidence("rim") >= shadows.SHOWN)
            given = [row["id"] in self.structures.given for row in self.buildings]
            out = out | (gone & ~seen & ~np.array(given, bool))
        return out

    @cached_property
    def renewed(self) -> np.ndarray:
        """The buildings that stand in the place of one that the lidar has."""
        if not self.structures.rebuilt or not self.found:
            return np.zeros(len(self.buildings), bool)
        return self.found[self.structures.flights[0].year].gone & ~self.empty

    @cached_property
    def shaded(self) -> np.ndarray:
        """The buildings whose shadow stays in the photo: it shows them, and
        `straighten` does not know them."""
        stands = np.zeros(len(self.buildings), bool)
        if self.found:
            gone = self.found[self.structures.flights[0].year].gone
            stands = (self._evidence("high") > 0) & ~gone
            if not self.structures.lidar:
                stands &= self.righted > 0
        return (~stands | self.kept) & ~self.empty

    @cached_property
    def newer(self) -> np.ndarray:
        """The buildings that the map has with a height from after the photo. What
        is ``bare`` is none, whatever the map says, and what the configuration
        gives a height is on the photo."""
        flight = self.structures.flights[0]
        frames = self.frames(flight)
        taken = frames.days[frames.number(*self.places), 1]
        known = {*self.structures.bare, *self.structures.given}
        return np.array(
            [
                bool(
                    row["height"]
                    and row["id"] not in known
                    and (time := measured(row))
                    and days_of(time) > day
                )
                for row, day in zip(self.buildings, taken, strict=True)
            ],
            bool,
        )

    def cells(self, block: Block) -> np.ndarray:
        """`lidar.cells` of one block."""

        def make() -> np.ndarray:
            box = block_box(self.structures.mapped, block, self.sources.photo.level - 1)
            if files := self.sources.structures.canopy:
                return canopy.cells(files, box, self.structures.canopy_off or (0, 0))
            first, *others = self.sources.structures.lidar(box)
            found = lidar.cells(first, box)
            for older in others:
                found = lidar.patched(found, lidar.cells(older, box))
            if names := self.structures.mistaken:
                loose = LOOSE_M / box.unit[1]
                roofs = [
                    row["geometry"].buffer(loose)
                    for row in self.buildings
                    if row["id"] in names
                ]
                there = rasterize(roofs, box.shape, transform=box.transform) > 0
                found[1][there] = np.inf
            return found

        return self.store.made(name_of("lidar", block), make)

    def each(self, work: Callable[[Survey], None], blocks: Iterable[Block]) -> None:
        """Do ``work`` on the window of each block. What it keeps in the store
        of the window goes with it."""
        blocks = list(blocks)
        do = partial(_on_window, work, self)
        if self.workers == 1 or len(blocks) < 2:
            for block in blocks:
                do(block)
            return
        # A fork takes a copy of the locks of OpenCV's threads, and waits on them.
        with ProcessPoolExecutor(
            self.workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_start,
            initargs=(logging.getLogger().getEffectiveLevel(),),
        ) as pool:
            for _ in pool.map(do, blocks):
                pass

    def on_map(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the served photo shows a place of the chart. The whole photo is moved onto
        Sentinel-2, and what stands on it must move too."""
        east, south = self.store.get("shift")
        step = self.structures.mapped.at(self.sources.photo.level).step
        return x + east * step, y - south * step

    def pictured(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Whether the served photo shows the places at the columns ``x`` and the rows
        ``y`` of a grid on the chart: past its seam nothing stands."""
        photo = self.sources.blocks.box
        columns, rows = photo.pixels(*self.on_map(x, y))
        columns = np.floor(columns).astype(int) - photo.x0
        rows = np.floor(rows).astype(int) - photo.y0
        on = [
            (at >= 0) & (at < size)
            for at, size in zip((rows, columns), photo.shape, strict=True)
        ]
        out = np.zeros((len(y), len(x)), bool)
        depth = self.store.get("depth")
        out[np.ix_(*on)] = depth[np.ix_(rows[on[0]], columns[on[1]])] > 0
        return out

    def colour(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """The middle colour that the map has over the year on the box around
        some places of the chart, sRGB 0..1. Past the photo it is that of its edge."""
        photo = self.sources.blocks.box
        box = photo.over(photo.level, x.min(), y.min(), x.max(), y.max())
        height, width = photo.shape
        part = np.ix_(
            np.clip(np.arange(box.y0, box.y1) - photo.y0, 0, height - 1),
            np.clip(np.arange(box.x0, box.x1) - photo.x0, 0, width - 1),
        )
        seasons = [self.store.get(f"joined-{quarter}")[part] for quarter in QUARTERS]
        colours = np.concatenate(seasons).reshape(-1, 3).astype(np.float32)
        return np.median(colours, 0) / 255

    def _evidence(self, name: str) -> np.ndarray:
        """The sum over the windows: each counts what is its own."""
        windows = (
            self.store.get(name_of(f"evidence-{name}", block)) for block in self.built
        )
        return sum(windows, np.zeros(1, np.float32))

    def _without(self, name: str, blocks: Iterable[Block]) -> list[Block]:
        return [
            block
            for block in sorted(blocks)
            if not self.store.path(name_of(name, block)).exists()
        ]


def _start(level: int) -> None:
    """Set up a process of its own, which has no logging."""
    logging.basicConfig(level=level, format="%(levelname)s %(message)s")
    cv2.setNumThreads(_THREADS)


def _on_window(work: Callable[[Survey], None], site: Site, block: Block) -> None:
    folder = site.store.folder / name_of("window", block)
    folder.mkdir(exist_ok=True)
    work(Survey(site, block, Store(folder)))
    shutil.rmtree(folder)


def _score(survey: Survey, flight: Flight) -> None:
    kinds = f"leans-{flight.year}", f"shadows-{flight.year}"
    for kind, values in zip(kinds, scored(survey, flight), strict=True):
        survey.site.store.keep(name_of(kind, survey.block), values)


def _read_cells(survey: Survey) -> None:
    survey.site.cells(survey.block)


def _measure(survey: Survey) -> None:
    evidence = measure(survey)
    # The last says that all are there.
    for name in sorted(evidence, key=lambda name: name == "tall"):
        kind = name_of(f"evidence-{name}", survey.block)
        survey.site.store.keep(kind, evidence[name])
