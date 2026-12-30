import logging
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import shapely

from space_map_data.launch_imagery import sites, sources
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.sources import Sources, write_block
from space_map_data.launch_imagery.store import Store, name_of
from space_map_data.launch_imagery.structures import (
    files as structure_files,
)
from space_map_data.launch_imagery.structures import (
    findings,
    leans,
    lidar,
    shade,
    shadows,
    survey,
    upright,
)
from space_map_data.launch_imagery.structures import (
    site as structure_site,
)
from space_map_data.launch_imagery.structures.config import (
    Flight,
    Stood,
    Structures,
    Tower,
    WaterTower,
)
from space_map_data.launch_imagery.structures.files import StructureFiles
from space_map_data.launch_imagery.structures.forest import Forest
from space_map_data.launch_imagery.structures.frames import Frames
from space_map_data.launch_imagery.structures.site import Site
from space_map_data.launch_imagery.structures.survey import Survey
from space_map_data.launch_imagery.structures.upright import straighten
from tests.launch_imagery.flights import flight, strip, write_seams

# A block of the photo: a tile of its finest level here, to be quick.
AREA = Box.of_tiles(16, 36168, 22356, 36168, 22356)
BLOCK = AREA.tiles()[:2]
# The cells of the block, and of its window.
PAD = 128
INNER = AREA.at(15)
CELLS = INNER.grown(PAD)
CELL_M = CELLS.metres * CELLS.shrink
# A house on these cells of the block, 20 m high; and the same in the window.
MIDDLE = 230 + PAD, 230 + PAD
ROWS, COLUMNS, HEIGHT = slice(200, 260), slice(200, 260), 20
HOUSE = np.s_[200 + PAD : 260 + PAD, 200 + PAD : 260 + PAD]
FLIGHTS = flight(2025), flight(2023, cost=0.3)
# Metres east that each lays the roof for a metre of height.
LEANS = {2025: 0.6, 2023: -0.6}
GRASS, ROOF, WALL = (80, 110, 70), (200, 190, 180), (30, 30, 40)


def _seen_by(year: int, shape: tuple[int, int], *houses: tuple[slice, slice]):
    """Some blocks as the flight of a year sees them: the roofs to the side, and the
    walls between each and its foot."""
    picture = np.empty((*shape, 3), np.uint8)
    picture[:] = GRASS
    # A grain, or its contrast would say nothing.
    picture += np.random.default_rng(1).integers(0, 9, (*shape, 1), np.uint8)
    lies = round(2 * LEANS[year] * HEIGHT / CELL_M)
    for rows, columns in houses:
        y0, y1 = 2 * rows.start, 2 * rows.stop
        x0, x1 = 2 * columns.start, 2 * columns.stop
        picture[y0:y1, min(x0, x0 + lies) : max(x1, x1 + lies)] = WALL
        picture[y0:y1, x0 + lies : x1 + lies] = ROOF
    return picture


def _outline(ground: Box, rows: slice, columns: slice) -> shapely.Polygon:
    """Some cells of ``ground``, in degrees."""
    west, _, _, north = ground.bounds
    corners = (columns.start, rows.start, columns.stop, rows.stop)
    x0, y0, x1, y1 = (value * ground.step for value in corners)
    return shapely.box(west + x0, north - y1, west + x1, north - y0)


def _tile(block: tuple[int, int]) -> Box:
    return Box.of_tiles(16, *block, *block)


def _write(files: Sources, area: Box, picture: np.ndarray, year: int) -> None:
    """The blocks of a flight, from a picture of ``area`` in three bands or four."""
    if picture.shape[2] == 3:
        picture = np.dstack([picture, np.ones(picture.shape[:2], np.uint8)])
    x0, y0, x1, y1 = area.tiles()
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            box = Box.of_tiles(16, x, y, x, y)
            bands = picture[box.within(area)]
            own = files.flight(year)
            write_block(own._block_path("colour", x, y), bands.transpose(2, 0, 1), box)
            near = bands[::2, ::2, :2].transpose(2, 0, 1)
            write_block(own._block_path("infrared", x, y), near, box.at(15))


@pytest.fixture
def made(tmp_path, monkeypatch) -> Callable[..., Site]:
    """A site of some blocks, with houses on some of their cells."""
    for module in (sources, structure_files, survey, structure_site):
        monkeypatch.setattr(module, "BLOCK_LEVEL", 16)
    for module in (survey, structure_files):
        monkeypatch.setattr(module, "MARGIN_M", 50)
    monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(StructureFiles, "lidar", lambda self, box: [[]])

    def make(
        area: Box, *houses: tuple[slice, slice], trees: tuple[slice, slice]
    ) -> Site:
        ground = area.at(15)
        top = np.zeros(ground.shape, np.float32)
        top[trees] = 9
        for house in houses:
            top[house] = HEIGHT

        def cells(_files: object, box: Box) -> np.ndarray:
            part = top[box.within(ground)]
            return np.stack([part, np.zeros_like(part)])

        monkeypatch.setattr(lidar, "cells", cells)
        rows = [
            {
                "id": str(number),
                "geometry": _outline(ground, *house),
                "names": None,
                "height": None,
                "class": None,
                "sources": [],
            }
            for number, house in enumerate(houses)
        ]
        monkeypatch.setattr(StructureFiles, "_rows", lambda self, kind: [*rows])
        photo = sites._naip(2025, 16, 0.3, ("Q2",))
        structures = Structures("cloud", (area,), area, FLIGHTS)
        site = ImagerySite("cape", "Cape", ((-80.6, 28.6),), photo, structures)
        x0, y0, x1, y1 = area.tiles()
        blocks = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
        monkeypatch.setattr(Sources, "blocks", SimpleNamespace(all=blocks))
        files = Sources(site, upright=tmp_path / "upright")
        middle = _outline(ground, *(houses or [(ROWS, COLUMNS)])[0]).centroid
        for flown in FLIGHTS:
            write_seams(
                files.structures.seams(flown),
                strip(middle.x, middle.y, LEANS[flown.year]),
            )
            picture = _seen_by(flown.year, area.shape, *houses)
            _write(files, area, picture, flown.year)
        (tmp_path / "work").mkdir()
        return Site(files, Store(tmp_path / "work"))

    return make


@pytest.fixture
def standing(made) -> Survey:
    """The window of the only block."""
    # A tree is not a building.
    site = made(AREA, (ROWS, COLUMNS), trees=np.s_[400:410, 400:410])
    folder = site.store.folder / "own"
    folder.mkdir()
    return Survey(site, BLOCK, Store(folder))


class TestStraighten:
    def test_puts_the_roof_back_and_fills_the_ground_from_the_other_flight(
        self, standing
    ):
        files = standing.sources
        upright._straighten(standing)
        colours, seen = files.read_photo(AREA)
        house = colours[2 * ROWS.start + 8 : 2 * ROWS.stop - 8]
        roof = house[:, 2 * COLUMNS.start + 8 : 2 * COLUMNS.stop - 8]
        assert seen.all()
        assert np.abs(np.median(roof, (0, 1)) - ROOF).max() < 4
        # Where the wall and the roof lay.
        beside = house[:, 2 * COLUMNS.stop + 8 : 2 * COLUMNS.stop + 70]
        assert np.abs(np.median(beside, (0, 1)) - GRASS).max() < 6
        infrared, _ = files.read_infrared(INNER)
        assert np.median(infrared[210:250, 210:250]) == pytest.approx(190, abs=4)
        assert np.median(infrared[210:250, 266:290]) == pytest.approx(110, abs=6)

    def test_a_dish_goes_with_its_shadow_and_no_tree_stands_on_it(
        self, made, monkeypatch
    ):
        site = made(AREA, (ROWS, COLUMNS), trees=np.s_[400:410, 400:410])
        lon, lat = _outline(INNER, *np.s_[400:410, 400:410]).centroid.coords[0]
        spots = tuple(Stood(year, lon, lat, 20, 30) for year in (2025, 2023))
        settings = site.structures
        folder = site.store.folder / "own"

        def seen(*stood: Stood) -> Survey:
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            own = replace(settings, stood=stood)
            monkeypatch.setattr(type(site), "structures", own)
            return Survey(site, BLOCK, Store(folder))

        middle = 405 + PAD, 405 + PAD
        # It leans to the east in the photo, and to the west in the other.
        leans = round(0.6 * 25 / CELL_M)
        beside = middle[0], middle[1] + leans
        survey = seen(spots[0])
        first, other = survey.views
        assert not first.seen[middle] and not first.seen[beside]
        assert other.seen[middle] and other.seen[beside]
        assert not survey.repainted.any() and not survey.forest.there[middle]
        assert upright._best(survey)[beside] == 1
        survey = seen(*spots)
        assert survey.repainted[middle] and not survey.repainted[beside]
        far = first.found.shadow[0] * 20 / (CELL_M, -CELLS.metres)
        fallen = middle[0] + round(far[1]), middle[1] + round(far[0])
        assert not survey.views[0].lit[fallen]
        assert not survey.shade(survey.views[0]).any()
        survey = seen(replace(spots[0], dark=1.1))
        shade = survey.shade(survey.views[0])
        assert shade[fallen] == pytest.approx(1.1, abs=1e-3)
        assert not shade[0, 0]

    def test_leaves_the_rest_as_the_flight_took_it(self, standing):
        files = standing.sources
        upright._straighten(standing)
        raw = files.flight(2025).block(*BLOCK)
        new = files.block(*BLOCK)
        assert np.array_equal(raw[600:], new[600:])
        assert not np.array_equal(raw, new)

    def test_paints_over_what_a_model_stands_for(self, standing, monkeypatch):
        """Its shadow, beside it, stays and gives no colour."""
        under = np.zeros(CELLS.shape, bool)
        under[300 + PAD : 340 + PAD, 100 + PAD : 140 + PAD] = True
        monkeypatch.setitem(vars(standing), "repainted", under)
        files = standing.sources
        bands = files.flight(2025).block(*BLOCK).copy()
        bands[600:680, 200:280, :3] = 250
        bands[600:680, 280:330, :3] = 30
        path = files.flight(2025)._block_path("colour", *BLOCK)
        write_block(path, bands.transpose(2, 0, 1), AREA)
        upright._straighten(standing)
        new = files.block(*BLOCK)[..., :3].astype(int)
        assert np.abs(new[606:674, 206:274] - GRASS).max() < 8
        assert new[610:670, 290:325].max() < 40

    def test_lightens_a_shadow_without_steps(self, standing, monkeypatch):
        lit = np.ones(CELLS.shape, bool)
        lit[300 + PAD : 360 + PAD, 100 + PAD : 160 + PAD] = False
        # Every flight has it in shadow, so the first keeps it.
        views = tuple(replace(view, lit=lit) for view in standing.views)
        monkeypatch.setitem(vars(standing), "views", views)
        files = standing.sources
        path = files.flight(2025)._block_path("colour", *BLOCK)
        bands = files.flight(2025).block(*BLOCK).copy()
        bands[600:720, 200:320, :3] = np.multiply(GRASS, 0.7)
        write_block(path, bands.transpose(2, 0, 1), AREA)
        upright._straighten(standing)
        shadow = files.block(*BLOCK)[600:720, 200:320, :3].mean(-1)
        assert shadow[40:80, 40:80].mean() > 0.7 * np.mean(GRASS) + 8
        assert np.ptp(shadow[20:100, 20:100]) < 4

    def test_the_middle_of_a_wide_shadow_is_as_dark_as_is_known(
        self, standing, monkeypatch
    ):
        """What is beside it hides its edge, and small shadows are faint."""
        around, inside = (
            np.s_[300 + PAD - by : 480 + PAD + by, 40 + PAD - by : 220 + PAD + by]
            for by in (40, 0)
        )
        small = np.s_[60 + PAD : 100 + PAD, 60 + PAD : 100 + PAD]
        lit, seen = np.ones((2, *CELLS.shape), bool)
        lit[inside] = lit[small] = seen[around] = False
        seen[inside] = True
        first = replace(standing.views[0], lit=lit, seen=seen)
        colours = np.full((*CELLS.shape, 3), 0.5, np.float32)
        colours[small], colours[inside] = 0.35, 0.12
        shade = np.zeros(CELLS.shape, np.float32)
        lifted = []
        for dark in (0, 1.31):
            shade[inside] = dark
            monkeypatch.setitem(vars(standing), "shade", lambda _view: shade)
            gain = upright._lift(colours, first, standing)[390 + PAD, 130 + PAD]
            lifted.append(float(gain.mean() * 0.14 - 0.02))
        assert lifted[0] < 0.25
        assert lifted[1] == pytest.approx(0.5, abs=0.03)

    def test_leaves_the_photo_alone_where_the_building_is_gone(self, standing):
        """The later flight shows grass, where the lidar and the other flight have
        the house."""
        files = standing.sources
        middle = standing.site.buildings[0]["geometry"].centroid
        # An hour or two after noon, for a shadow that is long enough.
        write_seams(
            files.structures.seams(FLIGHTS[0]),
            strip(middle.x, middle.y, 0, "06/21/2025 20:24"),
        )
        path = files.flight(2025)._block_path("colour", *BLOCK)
        bands = files.flight(2025).block(*BLOCK).copy()
        bands[300:700, 300:700, :3] = bands[300:700, 624:, :3].clip(0, 119)
        write_block(path, bands.transpose(2, 0, 1), AREA)
        first, second = standing.views
        assert not first.solid.any() and second.solid.max() == HEIGHT
        upright._straighten(standing)
        assert np.array_equal(files.block(*BLOCK), bands)

    def test_goes_on_after_a_stop(self, standing, monkeypatch):
        files, site = standing.sources, standing.site
        straighten(site)
        whole = files.block(*BLOCK)
        with monkeypatch.context() as patch:
            patch.setattr(upright, "_straighten", None)
            straighten(site)
        path = files.upright / "colour" / "{}_{}.tif".format(*BLOCK)
        path.unlink()
        path.with_suffix(".partial").touch()
        straighten(site)
        assert np.array_equal(files.block(*BLOCK), whole)


class TestWithoutSeams:
    """The newest flight says nothing of its frames, nor has it infrared."""

    @pytest.fixture
    def site(self, standing) -> Site:
        site = standing.site
        files = site.sources
        photo = replace(files.photo, collection=sites.NGS)
        flights = Flight(2025, day="2025-06-21"), FLIGHTS[1]
        structures = replace(files.site.structures, flights=flights)
        others = replace(files.photo, year=2023)
        spec = replace(files.site, photo=photo, others=others)
        fresh = Sources(replace(spec, structures=structures), upright=files.upright)
        picture = _seen_by(2025, AREA.shape, (ROWS, COLUMNS))
        # A shadow to the north that no other flight has.
        reach = 2 * round(1.2 * HEIGHT / CELLS.metres)
        north = np.s_[2 * ROWS.start - reach : 2 * ROWS.start]
        picture[north, 2 * COLUMNS.start : 2 * COLUMNS.stop] //= 2
        bands = np.dstack([picture, np.ones(picture.shape[:2], np.uint8)])
        path = fresh.flight(2025)._block_path("colour", *BLOCK)
        write_block(path, bands.transpose(2, 0, 1), AREA)
        return Site(fresh, site.store)

    def test_the_pictures_say_what_they_would(self, site):
        found = site.found[2025]
        assert np.allclose(found.lean, [(LEANS[2025], 0)], atol=0.05)
        assert np.allclose(found.shadow, [(0, 1.2)], atol=0.15)

    def test_the_roof_is_put_back(self, site):
        straighten(site)
        colours, _ = site.sources.read_photo(AREA)
        roof = colours[2 * ROWS.start + 8 : 2 * ROWS.stop - 8]
        roof = roof[:, 2 * COLUMNS.start + 8 : 2 * COLUMNS.stop - 8]
        assert np.abs(np.median(roof, (0, 1)) - ROOF).max() < 4
        assert not (site.sources.upright / "infrared").exists()

    def test_a_lean_known_by_eye_holds(self, site):
        first, *others = site.structures.flights
        first = replace(first, leans=(("0", 0.4, 0.3),))
        structures = replace(site.structures, flights=(first, *others))
        spec = replace(site.sources.site, structures=structures)
        site = replace(site, sources=Sources(spec, upright=site.sources.upright))
        assert np.allclose(site.found[2025].lean, [(0.4, 0.3)])
        assert np.allclose(site.frames(first).lean(*site.places), [(0.4, 0.3)])

    def test_where_the_one_in_the_lidar_is_gone_the_shadow_stays(
        self, site, monkeypatch
    ):
        found = site.found[2025]
        monkeypatch.setitem(
            vars(site), "found", {2025: replace(found, gone=np.ones(1, bool))}
        )
        monkeypatch.setitem(vars(site), "empty", np.zeros(1, bool))
        assert site.shaded.all() and not site.renewed.any()
        structures = replace(site.structures, rebuilt=True)
        spec = replace(site.sources.site, structures=structures)
        rebuilt = replace(site, sources=Sources(spec))
        vars(rebuilt).update(found=site.found, empty=site.empty)
        assert rebuilt.shaded.all() and rebuilt.renewed.all()


class TestWindows:
    """Three blocks in a row: a house on the first join, whose shadow falls east, one
    beside it on the first, and only a tree on the third."""

    WIDE = Box.of_tiles(16, BLOCK[0], BLOCK[1], BLOCK[0] + 2, BLOCK[1])
    HOUSES = (ROWS, slice(480, 540)), (slice(80, 130), slice(440, 495))
    BLOCKS = tuple((BLOCK[0] + index, BLOCK[1]) for index in range(3))

    @pytest.fixture
    def row(self, made) -> Site:
        site = made(self.WIDE, *self.HOUSES, trees=np.s_[400:410, 1300:1310])
        middle = site.buildings[0]["geometry"].centroid
        for flown in FLIGHTS:
            write_seams(
                site.sources.structures.seams(flown),
                strip(middle.x, middle.y, LEANS[flown.year], "06/21/2025 20:24"),
            )
        return site

    def _windows(self, site: Site) -> list[Survey]:
        out = []
        for index, block in enumerate(self.BLOCKS):
            folder = site.store.folder / f"own-{index}"
            folder.mkdir()
            out.append(Survey(site, block, Store(folder)))
        return out

    def test_only_blocks_near_buildings_take_the_other_flights(self, row):
        assert row.built == list(self.BLOCKS[:2])
        assert row.surveyed == set(self.BLOCKS)
        straighten(row)
        assert {path.stem for path in row.sources.upright.rglob("*.tif")} == {
            "{}_{}".format(*block) for block in self.BLOCKS[:2]
        }

    def test_neighbours_see_the_same(self, row):
        first, second, _ = self._windows(row)
        both = first.box.overlap(second.box)
        # Past this the margins do not know all that reaches them.
        near = both.grown(-90)
        one, other = near.within(first.box), near.within(second.box)
        assert not first.views[0].lit[one].all()
        for name in ("heights", "owner", "solid"):
            assert np.array_equal(
                getattr(first, name)[one], getattr(second, name)[other]
            )
        for left, right in zip(first.views, second.views, strict=True):
            for name in ("cover", "seen", "lit", "dark"):
                here, there = getattr(left, name)[one], getattr(right, name)[other]
                assert np.array_equal(here, there), name

    def test_a_shadow_on_a_block_without_buildings_is_taken_out(self, made):
        """The house ends 5 m from the join, and its shadow is longer."""
        house = ROWS, slice(440, 502)
        site = made(self.WIDE, house, trees=np.s_[400:410, 1300:1310])
        middle = site.buildings[0]["geometry"].centroid
        for flown in FLIGHTS:
            write_seams(
                site.sources.structures.seams(flown),
                strip(middle.x, middle.y, LEANS[flown.year], "06/21/2025 21:54"),
            )
        solid = np.zeros(self.WIDE.at(15).shape, np.float32)
        solid[house] = HEIGHT
        frames = Frames.read(site.sources.structures.seams(FLIGHTS[0]), FLIGHTS[0])
        way = frames.shadow(*site.places, np.zeros(len(frames.days)))
        owner = np.where(solid > 0, 0, -1)
        shadow = shade.covered(solid, owner, way, self.WIDE.at(15))[0] > 0
        assert shadow[:, 512 + 8 :].any()
        picture = _seen_by(2025, self.WIDE.shape, house)
        dark = np.repeat(np.repeat(shadow & (solid == 0), 2, 0), 2, 1)
        dark &= (picture == picture[-1, -1]).all(-1) | (picture[..., 0] < 100)
        picture[dark] = np.multiply(picture[dark], 0.5)
        _write(site.sources, self.WIDE, picture, 2025)
        assert site.built == list(self.BLOCKS[:2])
        straighten(site)
        joined, _ = site.sources.read_photo(self.WIDE)
        beyond = joined[2 * ROWS.start + 20 : 2 * ROWS.stop, 1024:1064]
        assert np.abs(np.median(beyond, (0, 1)) - GRASS).max() < 8

    def test_a_shadow_on_forest_has_no_join(self, made, monkeypatch):
        """A tall house beside a wood on the first join. Only the window of the
        second block has another shadow, of other colours."""
        monkeypatch.setattr(sys.modules[__name__], "HEIGHT", 60)
        for module in (survey, structure_files):
            monkeypatch.setattr(module, "MARGIN_M", 110)
        tall, other = (
            (slice(120, 330), slice(400, 470)),
            (slice(150, 300), slice(820, 880)),
        )
        ground = self.WIDE.at(15)
        site = made(self.WIDE, tall, other, trees=np.s_[:, 472:])
        middle = site.buildings[0]["geometry"].centroid
        for flown in FLIGHTS:
            write_seams(
                site.sources.structures.seams(flown),
                strip(middle.x, middle.y, 0, "06/21/2025 20:54"),
            )
        rng = np.random.default_rng(3)
        crowns = cv2.GaussianBlur(rng.normal(0, 1, (*ground.shape, 3)), (0, 0), 3)
        crowns = 95 + 60 * crowns.astype(np.float32)[..., :1] + 25 * crowns
        plain = np.repeat(np.repeat(crowns, 2, 0), 2, 1) * (0.8, 1.1, 0.7)
        solid = np.zeros(ground.shape, np.float32)
        owner = np.full(ground.shape, -1, np.int32)
        for number, house in enumerate((tall, other)):
            solid[house], owner[house] = HEIGHT, number
        frames = Frames.read(site.sources.structures.seams(FLIGHTS[0]), FLIGHTS[0])
        way = frames.shadow(*site.places, np.zeros(len(frames.days)))
        _, whose = shade.covered(np.maximum(solid - 9, 0), owner, way, ground)
        dark = np.ones((*ground.shape, 3), np.float32)
        dark[whose == 0] = 0.4
        dark[whose == 1] = 0.3, 0.45, 0.6
        dark = cv2.GaussianBlur(dark, (0, 0), 1)
        dark[solid > 0] = 1
        picture = plain * np.repeat(np.repeat(dark, 2, 0), 2, 1)
        picture = picture.clip(1, 255).astype(np.uint8)
        for flown in FLIGHTS:
            _write(site.sources, self.WIDE, picture, flown.year)
        _ = site.found
        box = Box.of_tiles(16, BLOCK[0], BLOCK[1], BLOCK[0], BLOCK[1])
        box = replace(box, x0=box.x0 + 512, x1=box.x1 + 512)
        found = []
        for window in self._windows(site)[:2]:
            shaded = window.forest.there & ~window.views[0].lit
            assert shaded[box.at(15).within(window.box)].sum() > 10_000
            layers = upright._layers(window, upright._best(window))
            found.append(upright._filled(window, layers, box).astype(int))
        assert np.abs(found[0] - found[1])[:, 480:544].max() <= 3

    def test_a_house_past_the_lidar_is_measured_from_beside_it(self, row):
        first, second, _ = self.BLOCKS
        assert [row.built[home] for home in row.homes] == [first, first]
        only = replace(row.sources.structures.structures, area=(_tile(second),))
        files = replace(row.sources, site=replace(row.sources.site, structures=only))
        alone = Site(files, Store(row.store.folder / "alone"))
        alone.store.folder.mkdir()
        assert alone.surveyed == {second} and alone.homes.tolist() == [0, 0]
        assert alone.found and alone._evidence("tall")[0] > 0

    def test_a_house_and_its_shadow_have_no_join(self, row, monkeypatch):
        straighten(row)
        joined, _ = row.sources.read_photo(self.WIDE)
        roof = joined[2 * ROWS.start + 8 : 2 * ROWS.stop - 8, 968:1072]
        assert np.abs(np.median(roof, 0) - ROOF).max() < 6
        shutil.rmtree(row.sources.upright)
        for path in row.store.folder.glob("grade-*"):
            path.unlink()
        # Twice the margin.
        monkeypatch.setattr(survey, "MARGIN_M", 110)
        straighten(row)
        whole, _ = row.sources.read_photo(self.WIDE)
        assert np.abs(joined.astype(int) - whole).max() <= 3

    def test_each_house_belongs_to_one_block(self, row):
        own = np.stack([window.own for window in self._windows(row)])
        assert np.array_equal(own.sum(0), [1, 1])

    def test_a_stopped_site_goes_on_from_its_last_window(self, row, monkeypatch):
        done, real = [], structure_site._on_window

        def stops(work: Callable, site: Site, block: tuple[int, int]) -> None:
            if work is upright._straighten and block == self.BLOCKS[1]:
                raise KeyboardInterrupt
            real(work, site, block)

        with monkeypatch.context() as patch:
            patch.setattr(structure_site, "_on_window", stops)
            with pytest.raises(KeyboardInterrupt):
                straighten(row)

        def noted(work: Callable, site: Site, block: tuple[int, int]) -> None:
            done.append((work, block))
            real(work, site, block)

        monkeypatch.setattr(structure_site, "_on_window", noted)
        straighten(Site(row.sources, row.store))
        assert done == [(upright._straighten, self.BLOCKS[1])]
        # Only what the meshes and the neighbours need is left.
        assert not list(row.store.folder.glob("window-*"))

    def test_a_block_that_nothing_reaches_stays_as_it_is(self, row, monkeypatch):
        monkeypatch.setattr(structure_files, "MARGIN_M", 400)
        assert row.built == list(self.BLOCKS)
        straighten(row)
        photo, block = row.sources.flight(2025), self.BLOCKS[2]
        assert np.array_equal(row.sources.block(*block), photo.block(*block))
        ground = _tile(block).at(15)
        for new, old in zip(
            row.sources.read_infrared(ground), photo.read_infrared(ground), strict=True
        ):
            assert np.array_equal(new, old)

    def test_lidar_without_ground_is_an_error(self, row, monkeypatch):
        monkeypatch.setattr(
            lidar, "cells", lambda _files, box: np.full((2, *box.shape), np.inf)
        )
        with pytest.raises(ValueError, match="cloud"):
            _ = row.found

    def test_a_site_without_buildings_keeps_the_photo(self, made):
        site = made(AREA, trees=np.s_[400:410, 400:410])
        assert site.built == []
        straighten(site)
        assert not site.sources.upright.exists()
        assert site.found == {}


def _noted(window: Survey) -> None:
    window.site.store.keep(name_of("noted", window.block), np.array(os.getpid()))
    logging.getLogger(__name__).info("noted")


def _broken(window: Survey) -> None:
    raise ValueError(f"no {window.block}")


class TestEach:
    """Windows in processes of their own."""

    def test_works_beside_each_other_and_raises_what_one_does(
        self, tmp_path, caplog, capfd
    ):
        caplog.set_level(logging.INFO)
        photo = sites._naip(2025, 16, 0.3, ("Q2",))
        site = ImagerySite("cape", "Cape", ((-80.6, 28.6),), photo)
        whole = Site(Sources(site), Store(tmp_path), 2)
        blocks = [(1, 1), (2, 1), (3, 1)]
        whole.each(_noted, blocks)
        found = {int(whole.store.get(name_of("noted", block))) for block in blocks}
        assert os.getpid() not in found
        assert "noted" in capfd.readouterr().err
        assert not list(tmp_path.glob("window-*"))
        with pytest.raises(ValueError, match="no "):
            whole.each(_broken, blocks)


class TestBest:
    @pytest.fixture(autouse=True)
    def same_ground(self, monkeypatch) -> None:
        monkeypatch.setattr(upright, "_is_changed", lambda survey, view: False)

    @staticmethod
    def _pick(first: dict, second: dict, *, forest: bool = False) -> int:
        """The flight taken for a cell of ground that both see in the sun,
        but for what is given."""
        plain = {"there": True, "seen": True, "lit": True, "cover": 0, "solid": 0}
        views = [
            SimpleNamespace(
                flight=flown, **{k: np.array([[v]]) for k, v in (plain | own).items()}
            )
            for flown, own in zip(FLIGHTS, (first, second), strict=True)
        ]
        cells = SimpleNamespace(
            block=BLOCK, views=views, forest=SimpleNamespace(there=np.array([[forest]]))
        )
        # Only the views and the forest are read.
        return upright._best(cells)[0, 0]  # ty: ignore[invalid-argument-type]

    def test_what_no_flight_sees_is_not_taken_from_a_wall(self):
        hidden = {"seen": False}
        assert self._pick(hidden, hidden) == 0
        assert self._pick(hidden | {"cover": 20}, hidden) == 1

    def test_no_data_is_worse_than_all_else(self):
        absent = {"there": False, "seen": False}
        worst = {"seen": False, "lit": False, "cover": 20}
        assert self._pick(absent, worst) == 1

    def test_forest_in_shadow_is_the_photos_own(self):
        shaded = {"lit": False}
        assert self._pick(shaded, {}) == 1
        assert self._pick(shaded, {}, forest=True) == 0
        assert self._pick({"seen": False}, {}, forest=True) == 1

    def test_a_flight_without_the_building_does_not_give_its_roof(self):
        roof = {"solid": 20, "lit": False}
        assert self._pick(roof, {"solid": 20}) == 1
        assert self._pick(roof, {}) == 0

    def test_a_shadow_on_ground_that_changed_is_the_photos_own(self, monkeypatch):
        monkeypatch.setattr(
            upright, "_is_changed", lambda survey, view: view.flight is FLIGHTS[1]
        )
        assert self._pick({"lit": False}, {}) == 0
        assert self._pick({"seen": False}, {}) == 1


class TestChanged:
    def test_is_told_by_the_ground_beside_the_shadow(self, standing, monkeypatch):
        """The north of the block was cleared after the other flight."""
        flown = standing.sources.flight(2025).block(*BLOCK).copy()
        flown[:300, :, :3] = 225
        _write(standing.sources, AREA, flown, 2025)
        coarse = CELLS.at(CELLS.level - 1)
        same = survey.Grade(
            coarse,
            np.ones((*coarse.shape, 1), np.float32),
            np.zeros((*coarse.shape, 3), np.float32),
        )
        monkeypatch.setattr(Survey, "grade", lambda *_: same)
        lit = np.ones(CELLS.shape, bool)
        lit[PAD + 60 : PAD + 90, PAD + 300 : PAD + 400] = False
        views = tuple(replace(view, lit=lit & view.lit) for view in standing.views)
        monkeypatch.setitem(vars(standing), "views", views)
        first, other = standing.views
        changed = upright._is_changed(standing, other)[standing.inner]
        assert changed[60:90, 300:400].all()
        assert not changed[450:].any()
        assert not upright._is_changed(standing, first).any()
        site = standing.site
        steady = replace(site.structures, steady=True)
        monkeypatch.setitem(vars(site.sources.structures), "structures", steady)
        assert not upright._is_changed(standing, other).any()


class TestSurvey:
    def test_trees_are_not_solid(self, standing):
        assert standing.heights[405 + PAD, 405 + PAD] == 9
        assert standing.solid[405 + PAD, 405 + PAD] == 0
        assert standing.solid[MIDDLE] == HEIGHT

    def test_a_mast_on_a_wide_deck_is_not_a_roof(self, standing):
        west, south, east, north = standing.site.buildings[0]["geometry"].bounds
        standing.site.buildings[0]["geometry"] = shapely.box(
            west - 2 * (east - west), south, east, north
        )
        assert not standing.solid.any()

    def test_an_outline_under_another_is_still_a_roof(self, standing):
        west, south, east, north = standing.site.buildings[0]["geometry"].bounds
        on_top = shapely.box(west + 0.3 * (east - west), south, east, north)
        row = standing.site.buildings[0] | {"id": "1", "geometry": on_top}
        standing.site.buildings.append(row)
        assert (standing.solid[HOUSE] == HEIGHT).mean() > 0.95

    def test_a_flight_does_not_see_behind_a_leaning_house(self, standing):
        first, second = standing.views
        behind = 230 + PAD, COLUMNS.stop + PAD + 8
        assert not first.seen[behind] and second.seen[behind]
        assert first.cover[behind] > 5 and second.cover[behind] == 0
        assert first.seen[MIDDLE] and first.seen[230 + PAD, 100 + PAD]

    def test_a_house_leans_as_its_edges_say(self, standing):
        # The seams say 0.5.
        path = standing.sources.structures.seams(FLIGHTS[0])
        middle = standing.site.buildings[0]["geometry"].centroid
        write_seams(path, strip(middle.x, middle.y, 0.5))
        assert standing.views[0].found.lean[0] == pytest.approx([0.6, 0], abs=0.06)

    def test_a_house_can_lean_north_too(self, standing):
        lean = np.array([(0.6, -0.3)], np.float32)
        # It lies to the south, and the ground north of it is free.
        cover, _ = shade.covered(standing.solid, standing.owner, lean, CELLS)
        free = shade.is_free(cover, standing.solid, standing.owner, lean, CELLS, 1)
        south = round(0.3 * HEIGHT / CELLS.metres)
        below = ROWS.stop + PAD + south - 2
        assert cover[below, 240 + PAD] > 15
        assert not free[below, 240 + PAD]
        assert free[ROWS.start + PAD - 3, 240 + PAD]
        picture = np.zeros(CELLS.shape, np.float32)
        east = round(0.6 * HEIGHT / CELL_M)
        picture[340 + south, 340 + east] = 1
        lying = shade.lying(standing.solid, standing.owner, lean, CELLS)
        put_back = shade.righted(picture, lying)
        row, column = np.unravel_index(put_back.argmax(), put_back.shape)
        assert abs(row - 340) <= 1 and abs(column - 340) <= 1

    def test_a_roof_past_the_edge_is_not_seen(self, standing):
        solid = np.zeros(CELLS.shape, np.float32)
        solid[200:260, PAD + 472 : PAD + 512] = HEIGHT
        standing.store.keep("solid", solid)
        standing.store.keep("owner", np.where(solid > 0, 0, -1).astype(np.int32))
        east, west = standing.views
        lies = 0.6 * HEIGHT / CELL_M
        roof = PAD + 511 - np.arange(40)
        assert np.array_equal(east.seen[230, roof], np.arange(40) >= lies)
        assert np.array_equal(east.there[230, roof], np.arange(40) >= lies)
        assert west.seen[230, roof].all()

    def test_reads_infrared_coarser_than_the_cells(self, standing, monkeypatch):
        fine = standing.upright(standing.views[0], "infrared").astype(int)
        monkeypatch.setattr(sites, "_EDGE_LEVEL", 14)
        files = standing.sources.flight(2025)
        picture = _seen_by(2025, AREA.shape, (ROWS, COLUMNS))
        near = picture[::4, ::4, :2].transpose(2, 0, 1)
        write_block(files._block_path("infrared", *BLOCK), near, AREA.at(14))
        standing.store.path("infrared-2025").unlink()
        coarse = standing.upright(standing.views[0], "infrared")
        assert np.median(coarse[HOUSE][10:50, 10:50]) == 190
        assert np.percentile(np.abs(coarse - fine), 95) < 12

    def test_ground_past_the_lidar_is_level(self, standing, monkeypatch):
        usual = standing.site.structures
        monkeypatch.setattr(Site, "structures", replace(usual, hilly=True))
        assert np.isfinite(standing.relief).all()
        bare = replace(
            standing,
            block=(BLOCK[0] + 9, BLOCK[1]),
            store=Store(standing.store.folder / "x"),
        )
        bare.store.folder.mkdir()
        assert bare.relief is None

    def test_buildings_and_tanks_go_to_where_the_lidar_has_them(
        self, standing, monkeypatch
    ):
        rows = [{"class": kind} for kind in ("pier", "storage_tank", "parking")]
        monkeypatch.setattr(StructureFiles, "outlines", lambda *_: rows)
        monkeypatch.setattr(StructureFiles, "standing", lambda *_: rows[:1])
        monkeypatch.setattr(
            structure_site, "fitted", lambda _, rows: [row | {"at": 1} for row in rows]
        )
        usual = standing.site.structures
        for there in (False, True):
            monkeypatch.setattr(Site, "structures", replace(usual, fitted=there))
            site = replace(standing.site)
            assert ["at" in row for row in site.buildings] == [there]
            moved = {row["class"] for row in site.works if "at" in row}
            assert moved == ({"storage_tank"} if there else set())

    def test_what_burnt_is_no_plant(self, standing, monkeypatch):
        """The grass has an NDVI of 0.16."""
        grass = np.s_[200:240, 100:140]
        usual = standing.site.structures
        for least, there in ((0, True), (0.1, True), (0.22, False)):
            monkeypatch.setattr(Site, "structures", replace(usual, alive=least))
            plants = standing.plants(standing.sources)[standing.inner]
            assert (plants[grass] == there).all()

    def test_places_move_with_the_photo(self, standing):
        standing.site.store.keep("shift", np.array([3, -2]))
        lon, lat = standing.site.on_map(np.array(-80.6), np.array(28.6))
        assert (lon + 80.6) / AREA.step == pytest.approx(3, abs=1e-3)
        assert (lat - 28.6) / AREA.step == pytest.approx(2, abs=1e-3)


class TestGone:
    """The later flight shows no edges where the lidar has the house."""

    @pytest.fixture
    def shown(self, standing) -> Callable[[Callable[..., None]], np.ndarray]:
        """The buildings that the flight lacks, once its plain grass is painted.
        The painter gets the picture, and the pixels of the shadow expected."""
        files = standing.sources
        middle = standing.site.buildings[0]["geometry"].centroid
        path = files.structures.seams(FLIGHTS[0])
        write_seams(path, strip(middle.x, middle.y, 0, "06/21/2025 20:24"))
        frames = Frames.read(path, FLIGHTS[0])
        way = frames.shadow(
            np.array([middle.x]), np.array([middle.y]), np.zeros(len(frames.days))
        )
        solid, owner = standing.measured, standing.owner
        shadow = (shade.covered(solid, owner, way, CELLS)[0] > 0) & (solid == 0)
        shadow = shadow[standing.inner]

        def gone(paint: Callable[..., None]) -> np.ndarray:
            picture = files.flight(2025).block(*BLOCK).copy()
            picture[..., :3] = GRASS
            paint(picture[..., :3], np.repeat(np.repeat(shadow, 2, 0), 2, 1))
            _write(files, AREA, picture, 2025)
            return standing.views[0].found.gone

        return gone

    def test_is_what_has_neither_edges_nor_a_shadow(self, shown):
        assert shown(lambda picture, shadow: None).all()

    def test_a_house_with_a_shadow_on_bright_ground_is_not(self, shown, monkeypatch):
        monkeypatch.setattr(leans, "_CLEAR", np.inf)

        def paint(picture: np.ndarray, shadow: np.ndarray) -> None:
            """The house has the colour of the concrete around it, on which its
            shadow is lighter than the ground beyond."""
            picture[:] = np.multiply(GRASS, 0.6)
            rows, columns = np.nonzero(shadow)
            apron = picture[: shadow.shape[0], : shadow.shape[1]]
            apron[
                rows.min() - 30 : rows.max() + 30,
                columns.min() - 30 : columns.max() + 30,
            ] = np.multiply(GRASS, 2)
            apron[shadow] = GRASS

        assert not shown(paint).any()

    def test_a_house_whose_shadow_does_not_show_is_not(self, standing, shown):
        # Trees stand where the shadow falls.
        top, low = standing.site.cells(BLOCK)
        top = np.where(standing.owner[standing.inner] < 0, 5, top)
        standing.site.store.keep(name_of("lidar", BLOCK), np.stack([top, low]))
        assert not shown(lambda picture, shadow: None).any()


def _raised(survey: Survey) -> float:
    return shadows.raised(survey, shadows.Shadows.of(survey))[0]


class TestRaised:
    """The house was built after the lidar."""

    @pytest.fixture
    def raised(self, standing) -> Callable[..., float]:
        """The height that the house gets, with a shadow in the photo or none,
        and with more in its row."""
        files = standing.sources
        middle = standing.site.buildings[0]["geometry"].centroid
        path = files.structures.seams(FLIGHTS[0])
        write_seams(path, strip(middle.x, middle.y, 0, "06/21/2025 20:24"))
        way = Frames.read(path, FLIGHTS[0]).shadow(
            np.array([middle.x]), np.array([middle.y]), np.zeros(1)
        )
        shadow = shade.covered(standing.measured, standing.owner, way, CELLS)[0] > 0
        shadow &= standing.owner < 0
        flat = np.stack([np.zeros(INNER.shape, np.float32)] * 2)

        def of(*, shown: bool, **extra) -> float:
            picture = files.flight(2025).block(*BLOCK).copy()
            picture[..., :3] = GRASS
            if shown:
                there = np.repeat(np.repeat(shadow[standing.inner], 2, 0), 2, 1)
                picture[..., :3][there] //= 2
            _write(files, AREA, picture, 2025)
            site = standing.site
            site.buildings[0] |= extra
            site.store.keep(name_of("lidar", BLOCK), flat)
            folder = site.store.folder / "fresh"
            folder.mkdir(exist_ok=True)
            return _raised(Survey(site, BLOCK, Store(folder)))

        return of

    def test_its_shadow_says_the_height(self, raised):
        assert raised(shown=True) == pytest.approx(HEIGHT, abs=3)

    def test_the_map_says_it_better(self, raised):
        assert raised(shown=True, height=17) == 17

    def test_without_a_shadow_there_is_none(self, raised):
        assert raised(shown=False) == -1

    def test_past_the_lidar_no_shadow_says_nothing(self, raised, standing):
        assert raised(shown=False) == -1
        site = standing.site
        top, low = site.cells(BLOCK).copy()
        _, columns = np.nonzero(standing.owner[standing.inner] >= 0)
        end = columns.min() - round(110 / CELLS.metres)
        assert end > 0
        top[:, end:], low[:, end:] = -np.inf, np.inf
        site.store.keep(name_of("lidar", BLOCK), np.stack([top, low]))
        folder = site.store.folder / "ends"
        folder.mkdir()
        assert _raised(Survey(site, BLOCK, Store(folder))) == 0

    def test_what_the_configuration_gives_a_height_is_there(
        self, raised, standing, monkeypatch
    ):
        given = ((standing.site.buildings[0]["id"], 17),)
        structures = replace(standing.site.structures, by_eye=given)
        monkeypatch.setattr(Site, "structures", structures)
        assert raised(shown=False, height=17) == 17

    def test_an_outline_that_shows_without_a_shadow_can_be_one(
        self, raised, monkeypatch
    ):
        monkeypatch.setattr(shadows.Shadows, "rim", lambda *_: 0.5)
        assert raised(shown=False) == 0
        # The photo shows the earth on a bunker too.
        assert raised(shown=False, **{"class": "bunker"}) == -1

    @pytest.mark.parametrize(
        ("lidar", "share", "extra", "found"),
        [
            (None, 0.1, {}, -1),
            (None, 0.25, {}, 0),
            (None, 0.1, {"num_floors": 2}, 0),
            (None, 0.1, {"height": 4}, 0),
            ("lidar", 0.1, {}, 0),
        ],
    )
    def test_a_small_outline_that_hardly_shows_is_gone_without_lidar(
        self, raised, standing, monkeypatch, lidar, share, extra, found
    ):
        structures = replace(standing.site.structures, lidar=lidar)
        monkeypatch.setattr(Site, "structures", structures)
        monkeypatch.setattr(shadows, "_WIDE_M2", np.inf)
        monkeypatch.setattr(shadows.Shadows, "rim", lambda *_: share)
        assert raised(shown=False, **{"num_floors": None} | extra) == found

    def test_one_that_is_not_ready_is_as_high_as_its_shadow(self, raised, standing):
        source = {"property": "", "update_time": "2025-12-01T00:00:00.000Z"}
        found = raised(shown=True, height=70, sources=[source])
        assert found == pytest.approx(HEIGHT, abs=3)

    def test_a_height_of_after_the_photo_is_that_of_a_newer_one(self, standing):
        site = standing.site
        source = {"property": "", "update_time": "2025-12-01T00:00:00.000Z"}
        site.buildings[0] |= {"height": 9, "sources": [source]}
        assert site.newer.all()
        # A machine measured it, and a person mapped only the rest.
        machine = {"property": "/properties/height", "update_time": None}
        site.buildings[0]["sources"] = [source, machine]
        assert not replace(site).newer.any()
        site.buildings[0] |= {"height": None, "sources": [source]}
        assert not replace(site).newer.any()

    def test_a_bare_outline_has_no_newer_height(self, standing, monkeypatch):
        source = {"property": "", "update_time": "2025-12-01T00:00:00.000Z"}
        standing.site.buildings[0] |= {"height": 146, "sources": [source]}
        bare = replace(standing.site.structures, bare=("0",))
        monkeypatch.setattr(Site, "structures", bare)
        assert not replace(standing.site).newer.any()

    @pytest.mark.parametrize("rebuilt", [False, True])
    def test_one_in_the_place_of_another_is_not_as_high(
        self, standing, monkeypatch, rebuilt
    ):
        site = standing.site
        structures = replace(site.structures, rebuilt=rebuilt)
        monkeypatch.setattr(Site, "structures", structures)
        gone = SimpleNamespace(gone=np.array([True]))
        for empty in (False, True):
            other = replace(site)
            monkeypatch.setitem(vars(other), "found", {2025: gone})
            monkeypatch.setitem(vars(other), "empty", np.array([empty]))
            assert other.renewed[0] == (rebuilt and not empty)

    def test_a_site_can_have_taller_trees(self, standing, monkeypatch):
        assert standing.most_tree_m == survey._TREE_M
        tall = replace(standing.site.structures, tree_m=38)
        monkeypatch.setattr(Site, "structures", tall)
        assert standing.most_tree_m == 38

    @pytest.mark.parametrize("wide", [False, True])
    def test_a_small_house_under_trees_is_low(self, standing, monkeypatch, wide):
        assert _raised(standing) == 0
        wooded = replace(standing.site.structures, wooded=(CELLS,))
        monkeypatch.setattr(Site, "structures", wooded)
        monkeypatch.delitem(vars(standing.site), "wooded")
        monkeypatch.setattr(shadows, "_WIDE_M2", 0 if wide else 1e6)
        assert _raised(standing) == (0 if wide else shadows._STOREY_M)

    def test_a_height_by_eye_is_before_that_of_the_lidar(self, standing, monkeypatch):
        """The lidar has the trees that made way for it."""
        given = ((standing.site.buildings[0]["id"], 7),)
        structures = replace(standing.site.structures, by_eye=given)
        monkeypatch.setattr(Site, "structures", structures)
        assert _raised(standing) == 7

    @pytest.mark.parametrize(
        ("tower", "stays"),
        [
            (WaterTower("0", HEIGHT, since=2023), False),
            (WaterTower("0", HEIGHT, since=2025), True),
            (Tower("0", HEIGHT, (0, 0, 12)), False),
            (Tower("0", HEIGHT, (0, 0, 1.6)), True),
        ],
    )
    def test_new_water_towers_and_thin_masts_stay_in_the_photo(
        self, standing, monkeypatch, tower, stays
    ):
        monkeypatch.setitem(vars(standing.site), "towers", {0: tower})
        vars(standing.site).pop("kept", None)
        view = standing.views[0]
        assert view.cover.any() != stays
        assert view.lit.all() == stays
        assert standing.site.shaded[0] == stays

    def test_a_known_tower_is_as_high_as_it_is_known_to_be(self, standing, monkeypatch):
        """The lidar has it too, but lower."""
        tower = Tower("0", height=40)
        monkeypatch.setitem(vars(standing.site), "towers", {0: tower})
        assert _raised(standing) == 40

    def test_a_launch_table_is_bare(self, raised, standing, monkeypatch):
        structures = standing.site.structures
        bare = replace(structures, bare=("0",))
        monkeypatch.setattr(Site, "structures", bare)
        assert raised(shown=True) == -1

    def test_a_bare_outline_with_lidar_has_no_roof(self, standing, monkeypatch):
        bare = replace(standing.site.structures, bare=("0",))
        monkeypatch.setattr(Site, "structures", bare)
        found = shadows.raised(standing, shadows.Shadows.of(standing))
        assert not standing.standing(found).any()


class TestTowers:
    TOWER = Tower("0", height=HEIGHT, since=2020)

    @pytest.fixture(autouse=True)
    def tower(self, standing, monkeypatch) -> None:
        monkeypatch.setitem(vars(standing.site), "towers", {0: self.TOWER})

    def test_its_top_is_not_put_on_its_foot(self, standing):
        first = standing.views[0]
        raw, _ = standing.sources.flight(2025).read_photo(standing.area)
        assert first.solid[MIDDLE] == HEIGHT
        assert np.array_equal(standing.upright(first, "colour"), raw)

    def test_its_shadow_goes_from_the_photo_if_it_is_known(self, standing, monkeypatch):
        site = standing.site
        assert not site.shaded[0]
        for high, empty, stays in ((0, False, True), (0, True, False)):
            other = replace(site)
            monkeypatch.setitem(vars(other), "found", site.found)
            monkeypatch.setitem(vars(other), "empty", np.array([empty]))
            monkeypatch.setattr(
                Site, "_evidence", lambda _site, _name, high=high: np.array([high])
            )
            assert other.shaded[0] == stays

    def test_a_flight_from_before_it_does_not_show_it(self, standing):
        gone = {
            flight.year: standing.site.found[flight.year].gone[0] for flight in FLIGHTS
        }
        assert gone == {flight.year: flight.year < 2020 for flight in FLIGHTS}


class TestLift:
    """A blue shadow on grass, that the sun comes through on some of it."""

    SHADE = np.s_[400:440, 100:400]
    GAP = np.s_[415:420, 200:230]

    @pytest.fixture
    def lifted(self, standing) -> np.ndarray:
        colours = np.empty((*CELLS.shape, 3), np.float32)
        colours[:] = grass = np.divide(GRASS, 255)
        colours[self.SHADE] = grass * (0.4, 0.5, 0.65)
        colours[self.GAP] = grass
        lit = np.ones(CELLS.shape, bool)
        lit[self.SHADE] = False
        clear = np.ones(CELLS.shape, bool)
        view = replace(standing.views[0], lit=lit, seen=clear)
        view = replace(view, solid=np.zeros(CELLS.shape, np.float32))
        lift = upright._lift(colours, view, standing)
        return 255 * upright._lighter(colours, lift)

    def test_gives_it_the_colours_of_the_sunlit_ground(self, lifted):
        middle = lifted[405:412, 110:390]
        assert np.abs(np.median(middle, (0, 1)) - GRASS).max() < 5

    def test_leaves_what_is_in_the_sun(self, lifted):
        assert np.abs(lifted[self.GAP] - GRASS)[1:-1, 3:-3].max() < 12
        assert np.abs(lifted[450:] - GRASS).max() < 1

    def test_a_black_shadow_gets_the_colour_of_the_ground(self, standing):
        """The sky alone lights it, so red is the darkest. Most of what is known
        as shadow is hardly dark."""
        view = standing.views[0]
        shape = CELLS.shape
        lit = np.ones(shape, bool)
        lit[300:400, 300:500] = False
        colours = np.full((*shape, 3), 0.55, np.float32)
        colours[300:400, 300:500] = 0.42
        colours[300:400, 300:340] = 0.06, 0.13, 0.25
        view = replace(
            view,
            lit=lit,
            seen=np.ones(shape, bool),
            solid=np.zeros(shape, np.float32),
            dark=np.full(shape, 1.2, np.float32),
        )
        lift = upright._lift(colours, view, standing)
        shown = upright._lighter(colours, lift)[320:380, 306:334]
        assert np.abs(shown - 0.55).max() < 0.05


class TestCrowns:
    """Forest from row 300 on, some of it in shadow."""

    SHADED = slice(340 + PAD, 380 + PAD), slice(100 + PAD, 160 + PAD)

    @pytest.fixture
    def wood(self, standing, monkeypatch) -> Survey:
        there = np.zeros(CELLS.shape, bool)
        there[300 + PAD :] = True
        lit = np.ones(CELLS.shape, bool)
        lit[self.SHADED] = False
        height = np.full(CELLS.shape, 9, np.float32)
        views = tuple(replace(view, lit=lit) for view in standing.views)
        monkeypatch.setitem(vars(standing), "views", views)
        monkeypatch.setitem(vars(standing), "forest", Forest(CELLS, there, height))
        return standing

    def test_are_those_in_shadow_in_the_photo_and_in_the_sun_elsewhere(self, wood):
        first, second = (wood.crowns(view, "colour")[1] for view in wood.views)
        assert first[360 + PAD, 130 + PAD] == 1 and second[360 + PAD, 130 + PAD] == 0
        assert first[360 + PAD, 300 + PAD] == 0 and second[360 + PAD, 300 + PAD] == 1

    def test_are_none_without_sunlit_forest_near(self, wood):
        wood.forest.there[:] = False
        wood.forest.there[self.SHADED] = True
        assert not wood.crowns(wood.views[0], "colour")[1].any()


class TestShadows:
    """A flight over the house from before noon to after it."""

    TIMES = "06/21/2025 15:24", "06/21/2025 19:24"

    @pytest.fixture
    def view(self, standing, monkeypatch) -> survey.View:
        """The ground darkens by a half where the shadow of the later end is,
        and most of that of the earlier end has no data."""
        monkeypatch.setattr(findings, "_HEADING_CELLS", 50)
        middle = standing.site.buildings[0]["geometry"].centroid
        path = standing.sources.structures.seams(FLIGHTS[0])
        # The house is near the north end.
        strips = strip(middle.x, middle.y - 0.08, 0, *self.TIMES)
        write_seams(path, strips)
        frames = Frames.read(path, FLIGHTS[0])
        places = np.array([middle.x]), np.array([middle.y])
        earlier, later = (frames.shadow(*places, np.array([way])) for way in (-1, 1))
        assert later[0, 0] > 0.3
        dark, empty = (
            np.repeat(
                np.repeat(
                    ((cover > 0) & (standing.measured == 0))[standing.inner], 2, 0
                ),
                2,
                1,
            )
            for cover in (
                shade.covered(standing.measured, standing.owner, shadow, CELLS)[0]
                for shadow in (later, earlier)
            )
        )
        empty &= ~dark
        empty[2 * ROWS.stop - 40 :] = False
        colours = np.empty((*AREA.shape, 3), np.uint8)
        colours[:] = GRASS
        colours[
            2 * ROWS.start : 2 * ROWS.stop, 2 * COLUMNS.start : 2 * COLUMNS.stop
        ] = ROOF
        colours[dark] //= 2
        bands = np.dstack([colours, np.full(AREA.shape, 1, np.uint8)])
        bands[empty] = 0
        _write(standing.sources, AREA, bands, 2025)
        return standing.views[0]

    def test_say_which_way_it_was_flown(self, view):
        assert view.found.shadow[0, 0] > 0.3

    def test_say_how_dark_they_are(self, view, monkeypatch):
        monkeypatch.setattr(findings, "_DARK_CELLS", 1)
        assert view.dark == pytest.approx(np.log(2), abs=0.08)


def test_a_shadow_falls_north_of_what_stands():
    solid = np.zeros((60, 60), np.float32)
    solid[30:40, 30:40] = 10
    owner = np.where(solid > 0, 0, -1).astype(np.int32)
    box = Box(15, 0, 0, 60, 60)
    lean = np.array([[0, 1]])
    cover, _ = shade.covered(solid, owner, lean, box)
    lit = shade.is_free(cover, solid, owner, lean, box, 1)
    fallen = round(10 / box.metres)
    assert not lit[30 - fallen + 3 : 29, 35].any()
    assert lit[30 - fallen - 4, 35] and lit[45, 35] and lit[35, 35]
