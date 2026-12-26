from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import shapely

from space_map_data.launch_imagery import sites, sources
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.sources import Sources, write_block
from space_map_data.launch_imagery.store import Store
from space_map_data.launch_imagery.structures import leans, lidar, survey, upright
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles
from space_map_data.launch_imagery.structures.forest import Forest
from space_map_data.launch_imagery.structures.frames import Frames
from space_map_data.launch_imagery.structures.survey import Survey
from space_map_data.launch_imagery.structures.upright import straighten
from tests.launch_imagery.flights import flight, strip, write_seams

# One tile of the photo, the first of its block.
AREA = Box.of_tiles(16, 36168, 22356, 36168, 22356)
BLOCK = AREA.at(14).tiles()[:2]
CELLS = AREA.at(15)
CELL_M = CELLS.metres * CELLS.shrink
# A house on these cells, 20 m high.
ROWS, COLUMNS, HEIGHT = slice(200, 260), slice(200, 260), 20
FLIGHTS = flight(2025), flight(2023, cost=0.3)
# Metres east that each lays the roof for a metre of height.
LEANS = {2025: 0.6, 2023: -0.6}
GRASS, ROOF, WALL = (80, 110, 70), (200, 190, 180), (30, 30, 40)


def _seen_by(year: int) -> np.ndarray:
    """The block as the flight of a year sees it: its roof to the side, and the wall
    between the roof and its foot."""
    picture = np.empty((4096, 4096, 3), np.uint8)
    picture[:] = GRASS
    # A grain, or its contrast would say nothing.
    picture[:1024, :1024] += np.random.default_rng(1).integers(
        0, 9, (1024, 1024, 1), np.uint8
    )
    lies = round(2 * LEANS[year] * HEIGHT / CELL_M)
    y0, y1 = 2 * ROWS.start, 2 * ROWS.stop
    x0, x1 = 2 * COLUMNS.start, 2 * COLUMNS.stop
    picture[y0:y1, min(x0, x0 + lies) : max(x1, x1 + lies)] = WALL
    picture[y0:y1, x0 + lies : x1 + lies] = ROOF
    return picture


@pytest.fixture
def standing(tmp_path, monkeypatch) -> Survey:
    monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
    heights = np.zeros(CELLS.shape, np.float32)
    heights[ROWS, COLUMNS] = HEIGHT
    # A tree, which is not a building.
    heights[400:410, 400:410] = 9
    monkeypatch.setattr(StructureFiles, "lidar", lambda self: [])
    monkeypatch.setattr(lidar, "heights", lambda files, box: heights)
    west, _, _, north = CELLS.bounds
    corners = (COLUMNS.start, ROWS.start, COLUMNS.stop, ROWS.stop)
    x0, y0, x1, y1 = (value * CELLS.degrees for value in corners)
    house = shapely.box(west + x0, north - y1, west + x1, north - y0)
    monkeypatch.setattr(
        StructureFiles,
        "outlines",
        lambda self, kind: [{"geometry": house, "names": None}],
    )
    structures = Structures("cloud", AREA, AREA, FLIGHTS, ())
    photo = sites._naip(2025, 16, 0.3, ("Q2",))
    site = ImagerySite("cape", "Cape", ((-80.6, 28.6),), photo, structures)
    files = Sources(site, upright=tmp_path / "upright")
    for flown in FLIGHTS:
        write_seams(
            files.structures.seams(flown),
            strip(house.centroid.x, house.centroid.y, LEANS[flown.year]),
        )
        colours = _seen_by(flown.year)
        bands = np.dstack([colours, np.full(colours.shape[:2], 1, np.uint8)])
        block = Box.of_tiles(14, *BLOCK, *BLOCK)
        year = files.flight(flown.year)
        write_block(
            year._block_path("colour", *BLOCK), bands.transpose(2, 0, 1), block.at(16)
        )
        near = colours[::2, ::2, :2].transpose(2, 0, 1)
        write_block(year._block_path("infrared", *BLOCK), near, block.at(15))
    (tmp_path / "work").mkdir()
    return Survey(files, Store(tmp_path / "work"))


class TestStraighten:
    def test_puts_the_roof_back_and_fills_the_ground_from_the_other_flight(
        self, standing
    ):
        files = standing.sources
        straighten(standing)
        colours, seen = files.read_photo(AREA)
        house = colours[2 * ROWS.start + 8 : 2 * ROWS.stop - 8]
        roof = house[:, 2 * COLUMNS.start + 8 : 2 * COLUMNS.stop - 8]
        assert seen.all()
        assert np.abs(np.median(roof, (0, 1)) - ROOF).max() < 4
        # Where the wall and the roof lay.
        beside = house[:, 2 * COLUMNS.stop + 8 : 2 * COLUMNS.stop + 70]
        assert np.abs(np.median(beside, (0, 1)) - GRASS).max() < 6
        infrared, _ = files.read_infrared(CELLS)
        assert np.median(infrared[210:250, 210:250]) == pytest.approx(190, abs=4)
        assert np.median(infrared[210:250, 266:290]) == pytest.approx(110, abs=6)

    def test_leaves_the_rest_as_the_flight_took_it(self, standing):
        files = standing.sources
        straighten(standing)
        raw = files.flight(2025).block(*BLOCK)
        new = files.block(*BLOCK)
        assert np.array_equal(raw[600:], new[600:])
        assert not np.array_equal(raw, new)

    def test_lightens_a_shadow_without_steps(self, standing, monkeypatch):
        lit = np.ones(CELLS.shape, bool)
        lit[300:360, 100:160] = False
        # Every flight has it in shadow, so the first keeps it.
        views = tuple(replace(view, lit=lit) for view in standing.views)
        monkeypatch.setitem(vars(standing), "views", views)
        files = standing.sources
        path = files.flight(2025)._block_path("colour", *BLOCK)
        bands = files.flight(2025).block(*BLOCK).copy()
        bands[600:720, 200:320, :3] = np.multiply(GRASS, 0.7)
        block = Box.of_tiles(14, *BLOCK, *BLOCK)
        write_block(path, bands.transpose(2, 0, 1), block.at(16))
        straighten(standing)
        shadow = files.block(*BLOCK)[600:720, 200:320, :3].mean(-1)
        assert shadow[40:80, 40:80].mean() > 0.7 * np.mean(GRASS) + 8
        assert np.ptp(shadow[20:100, 20:100]) < 4

    def test_leaves_the_photo_alone_where_the_building_is_gone(self, standing):
        """The later flight shows grass, where the lidar and the other flight have
        the house."""
        files = standing.sources
        middle = standing.buildings[0]["geometry"].centroid
        # An hour or two after noon, for a shadow that is long enough.
        write_seams(
            files.structures.seams(FLIGHTS[0]),
            strip(middle.x, middle.y, 0, "06/21/2025 20:24"),
        )
        path = files.flight(2025)._block_path("colour", *BLOCK)
        bands = files.flight(2025).block(*BLOCK).copy()
        bands[300:700, 300:700, :3] = bands[700:1100, 300:700, :3].clip(0, 119)
        block = Box.of_tiles(14, *BLOCK, *BLOCK)
        write_block(path, bands.transpose(2, 0, 1), block.at(16))
        first, second = standing.views
        assert not first.solid.any() and second.solid.max() == HEIGHT
        straighten(standing)
        assert np.array_equal(files.block(*BLOCK), bands)

    def test_goes_on_after_a_stop(self, standing):
        files = standing.sources
        straighten(standing)
        whole = files.block(*BLOCK)
        path = files.upright / "colour" / "{}_{}.tif".format(*BLOCK)
        path.unlink()
        path.with_suffix(".partial").touch()
        straighten(standing)
        assert np.array_equal(files.block(*BLOCK), whole)


class TestBest:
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
            views=views, forest=SimpleNamespace(there=np.array([[forest]]))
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


class TestSurvey:
    def test_trees_are_not_solid(self, standing):
        assert standing.heights[405, 405] == 9
        assert standing.solid[405, 405] == 0
        assert standing.solid[230, 230] == HEIGHT

    def test_a_mast_on_a_wide_deck_is_not_a_roof(self, standing):
        west, south, east, north = standing.buildings[0]["geometry"].bounds
        standing.buildings[0]["geometry"] = shapely.box(
            west - 2 * (east - west), south, east, north
        )
        assert not standing.solid.any()

    def test_an_outline_under_another_is_still_a_roof(self, standing):
        west, south, east, north = standing.buildings[0]["geometry"].bounds
        on_top = shapely.box(west + 0.3 * (east - west), south, east, north)
        standing.buildings.append({"geometry": on_top, "names": None})
        assert (standing.solid[ROWS, COLUMNS] == HEIGHT).mean() > 0.95

    def test_a_flight_does_not_see_behind_a_leaning_house(self, standing):
        first, second = standing.views
        behind = 230, COLUMNS.stop + 8
        assert not first.seen[behind] and second.seen[behind]
        assert first.cover[behind] > 5 and second.cover[behind] == 0
        assert first.seen[230, 230] and first.seen[230, 100]

    def test_a_house_leans_as_its_edges_say(self, standing):
        # The seams say 0.5.
        path = standing.sources.structures.seams(FLIGHTS[0])
        middle = standing.buildings[0]["geometry"].centroid
        write_seams(path, strip(middle.x, middle.y, 0.5))
        assert standing.views[0].lean[0] == pytest.approx([0.6, 0], abs=0.06)

    def test_a_house_can_lean_north_too(self, standing):
        lean = np.array([(0.6, -0.3)], np.float32)
        # It lies to the south, and the ground north of it is free.
        free, cover = survey._clear(standing.solid, standing.owner, lean, CELLS, 1)
        south = round(0.3 * HEIGHT / CELLS.metres)
        assert cover[ROWS.stop + south - 2, 240] > 15
        assert not free[ROWS.stop + south - 2, 240] and free[ROWS.start - 3, 240]
        picture = np.zeros(CELLS.shape, np.float32)
        east = round(0.6 * HEIGHT / CELL_M)
        picture[210 + south, 210 + east] = 1
        lying = survey._lying(standing.solid, standing.owner, lean, CELLS)
        put_back = survey._righted(picture, lying)
        row, column = np.unravel_index(put_back.argmax(), put_back.shape)
        assert abs(row - 210) <= 1 and abs(column - 210) <= 1

    def test_a_roof_past_the_edge_is_not_seen(self, standing):
        solid = np.zeros(CELLS.shape, np.float32)
        solid[200:260, -40:] = HEIGHT
        standing.store.keep("solid", solid)
        standing.store.keep("owner", np.where(solid > 0, 0, -1).astype(np.int32))
        east, west = standing.views
        lies = 0.6 * HEIGHT / CELL_M
        roof = CELLS.shape[1] - 1 - np.arange(40)
        assert np.array_equal(east.seen[230, roof], np.arange(40) >= lies)
        assert np.array_equal(east.there[230, roof], np.arange(40) >= lies)
        assert west.seen[230, roof].all()

    def test_reads_infrared_coarser_than_the_cells(self, standing, monkeypatch):
        fine = standing.upright(standing.views[0], "infrared").astype(int)
        monkeypatch.setattr(sites, "_EDGE_LEVEL", 14)
        block = Box.of_tiles(14, *BLOCK, *BLOCK)
        files = standing.sources.flight(2025)
        near = _seen_by(2025)[::4, ::4, :2].transpose(2, 0, 1)
        write_block(files._block_path("infrared", *BLOCK), near, block)
        standing.store.path("infrared-2025").unlink()
        coarse = standing.upright(standing.views[0], "infrared")
        assert np.median(coarse[210:250, 210:250]) == 190
        assert np.percentile(np.abs(coarse - fine), 95) < 12

    def test_places_move_with_the_photo(self, standing):
        standing.store.keep("shift", np.array([3, -2]))
        lon, lat = standing.on_map(np.array(-80.6), np.array(28.6))
        assert (lon + 80.6) / AREA.degrees == pytest.approx(3, abs=1e-3)
        assert (lat - 28.6) / AREA.degrees == pytest.approx(2, abs=1e-3)


class TestGone:
    """The later flight shows no edges where the lidar has the house."""

    @pytest.fixture
    def shown(self, standing) -> Callable[[Callable[..., None]], np.ndarray]:
        """The buildings that the flight lacks, once its plain grass is painted.
        The painter gets the picture, and the pixels of the shadow expected."""
        files = standing.sources
        middle = standing.buildings[0]["geometry"].centroid
        path = files.structures.seams(FLIGHTS[0])
        write_seams(path, strip(middle.x, middle.y, 0, "06/21/2025 20:24"))
        frames = Frames.read(path, FLIGHTS[0])
        way = frames.shadow(
            np.array([middle.x]), np.array([middle.y]), np.zeros(len(frames.days))
        )
        solid, owner = standing.solid, standing.owner
        shadow = (survey._cover(solid, owner, way, CELLS)[0] > 0) & (solid == 0)

        def gone(paint: Callable[..., None]) -> np.ndarray:
            picture = files.flight(2025).block(*BLOCK).copy()
            picture[:1024, :1024, :3] = GRASS
            paint(picture[..., :3], np.repeat(np.repeat(shadow, 2, 0), 2, 1))
            write_block(
                files.flight(2025)._block_path("colour", *BLOCK),
                picture.transpose(2, 0, 1),
                Box.of_tiles(14, *BLOCK, *BLOCK).at(16),
            )
            return standing.views[0].gone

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
        heights = np.where(standing.owner < 0, 5, standing.heights)
        standing.store.keep("heights", heights.astype(np.float32))
        del vars(standing)["heights"]
        assert not shown(lambda picture, shadow: None).any()


class TestCrowns:
    """Forest from row 300 on, some of it in shadow."""

    SHADED = slice(340, 380), slice(100, 160)

    @pytest.fixture
    def wood(self, standing, monkeypatch) -> Survey:
        there = np.zeros(CELLS.shape, bool)
        there[300:] = True
        lit = np.ones(CELLS.shape, bool)
        lit[self.SHADED] = False
        height = np.full(CELLS.shape, 9, np.float32)
        views = tuple(replace(view, lit=lit) for view in standing.views)
        monkeypatch.setitem(vars(standing), "views", views)
        monkeypatch.setitem(vars(standing), "forest", Forest(CELLS, there, height))
        return standing

    def test_are_those_in_shadow_in_the_photo_and_in_the_sun_elsewhere(self, wood):
        first, second = (wood.crowns(view, "colour")[1] for view in wood.views)
        assert first[360, 130] == 1 and second[360, 130] == 0
        assert first[360, 300] == 0 and second[360, 300] == 1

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
        monkeypatch.setattr(survey, "_HEADING_CELLS", 50)
        middle = standing.buildings[0]["geometry"].centroid
        path = standing.sources.structures.seams(FLIGHTS[0])
        # The house is near the north end.
        strips = strip(middle.x, middle.y - 0.08, 0, *self.TIMES)
        write_seams(path, strips)
        frames = Frames.read(path, FLIGHTS[0])
        places = np.array([middle.x]), np.array([middle.y])
        earlier, later = (frames.shadow(*places, np.array([way])) for way in (-1, 1))
        assert later[0, 0] > 0.3
        dark, empty = (
            np.repeat(np.repeat((cover > 0) & (standing.solid == 0), 2, 0), 2, 1)
            for cover in (
                survey._cover(standing.solid, standing.owner, shadow, CELLS)[0]
                for shadow in (later, earlier)
            )
        )
        empty &= ~dark
        empty[2 * ROWS.stop - 40 :] = False
        files = standing.sources.flight(2025)
        colours = np.empty((4096, 4096, 3), np.uint8)
        colours[:] = GRASS
        colours[
            2 * ROWS.start : 2 * ROWS.stop, 2 * COLUMNS.start : 2 * COLUMNS.stop
        ] = ROOF
        rows, columns = dark.shape
        colours[:rows, :columns][dark] //= 2
        bands = np.dstack([colours, np.full(colours.shape[:2], 1, np.uint8)])
        bands[:rows, :columns][empty] = 0
        block = Box.of_tiles(14, *BLOCK, *BLOCK).at(16)
        write_block(
            files._block_path("colour", *BLOCK), bands.transpose(2, 0, 1), block
        )
        return standing.views[0]

    def test_say_which_way_it_was_flown(self, view):
        assert view.shadow[0, 0] > 0.3

    def test_say_how_dark_they_are(self, view, monkeypatch):
        monkeypatch.setattr(survey, "_DARK_CELLS", 1)
        assert view.dark == pytest.approx(np.log(2), abs=0.08)


def test_a_shadow_falls_north_of_what_stands():
    solid = np.zeros((60, 60), np.float32)
    solid[30:40, 30:40] = 10
    owner = np.where(solid > 0, 0, -1).astype(np.int32)
    box = Box(15, 0, 0, 60, 60)
    lit, _ = survey._clear(solid, owner, np.array([[0, 1]]), box, 1)
    fallen = round(10 / box.metres)
    assert not lit[30 - fallen + 3 : 29, 35].any()
    assert lit[30 - fallen - 4, 35] and lit[45, 35] and lit[35, 35]
