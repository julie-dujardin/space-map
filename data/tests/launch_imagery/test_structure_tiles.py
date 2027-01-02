import gc
import json
import struct
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import numpy as np
import pytest
import rasterio
import shapely
from PIL import Image
from rasterio.transform import from_origin

from space_map_data.launch_imagery.cap import NorthCap, SouthCap
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import (
    _NGS_2026,
    ImagerySite,
    Photo,
    _naip,
    _ortho_hr,
    _swissimage,
)
from space_map_data.launch_imagery.store import Store
from space_map_data.launch_imagery.structures import lidar, pack, terrain, tiles
from space_map_data.launch_imagery.structures.buildings import (
    Buildings,
    _tops,
    check,
)
from space_map_data.launch_imagery.structures.config import (
    Cone,
    Cross,
    Deck,
    Flight,
    Model,
    Radome,
    Ramp,
    SolarTelescope,
    Stood,
    Structures,
    Tower,
    WaterTower,
)
from space_map_data.launch_imagery.structures.credits import (
    photo_attribution,
    structure_credits,
)
from space_map_data.launch_imagery.structures.domes import Dome
from space_map_data.launch_imagery.structures.files import StructureFiles
from space_map_data.launch_imagery.structures.frames import Frames
from space_map_data.launch_imagery.structures.shapes import (
    Painted,
    Thing,
    beams,
    cone_ring,
    crossed,
    framework,
    roof,
    sides,
    water_tower,
)
from space_map_data.launch_imagery.structures.site import Site
from space_map_data.launch_imagery.structures.survey import Survey
from space_map_data.launch_imagery.structures.terrain import Terrain
from space_map_data.launch_imagery.structures.trees import Trees
from tests.launch_imagery.flights import flight, strip, write_seams

BLOCK = 9042, 5589
AREA = Box.of_tiles(14, *BLOCK, *BLOCK)
PIXEL = AREA.at(16)
# The cells of the block, and some to the south and to the east.
CELLS = Box(15, AREA.x0 * 2, AREA.y0 * 2, AREA.x1 * 2 + 8, AREA.y1 * 2 + 8)
MAPPED = Box.of_tiles(14, 9042, 5588, 9043, 5590)
# The photo is this many pixels east and south of the outlines.
SHIFT = (-1, 8)
# The photo shows all this ground.
PHOTO = MAPPED.grown(4096).at(13)
# What the photo shows everywhere.
GREEN = (80, 110, 70)


def _square(row: int, column: int, side: int) -> shapely.Polygon:
    """Some cells of the survey, in degrees."""
    west, _, _, north = CELLS.bounds
    x, y, across = (value * CELLS.step for value in (column, row, side))
    return shapely.box(west + x, north - y - across, west + x + across, north - y)


def _row(shape: shapely.Geometry, **extra) -> dict:
    return {
        "id": "id",
        "geometry": shape,
        "names": None,
        "height": None,
        "num_floors": None,
        "is_underground": False,
        "class": None,
        "sources": [{"dataset": "OpenStreetMap", "license": "ODbL-1.0"}],
    } | extra


class _Site(SimpleNamespace):
    """What the meshes read of a site, with a photo of one colour."""

    round = Site.round
    pictured = Site.pictured

    def __init__(self, buildings=(), works=(), **structures) -> None:
        settings = Structures("cloud", (AREA,), MAPPED, (FLIGHT,), **structures)
        files = SimpleNamespace(model=Path)
        places = [row["geometry"].centroid.coords[0] for row in buildings]
        super().__init__(
            structures=settings,
            buildings=list(buildings),
            works=list(works),
            places=np.reshape(places, (-1, 2)).T,
            found={2025: _FOUND},
            towers={
                number: tower
                for number, row in enumerate(buildings)
                for tower in (*settings.towers, *settings.water_towers)
                if tower.has(row)
            },
            raised=np.zeros(len(buildings)),
            wooded=np.zeros(len(buildings), bool),
            empty=np.zeros(len(buildings), bool),
            newer=np.zeros(len(buildings), bool),
            renewed=np.zeros(len(buildings), bool),
            shaded=np.zeros(len(buildings), bool),
            middles=np.reshape(places, (-1, 2)).T,
            sources=SimpleNamespace(
                structures=files,
                wide=MAPPED,
                blocks=SimpleNamespace(box=PHOTO),
            ),
            # How deep in the photo each of its pixels is.
            depth=np.ones(PHOTO.shape, np.float16),
            store=SimpleNamespace(get=lambda _name: self.depth),
            surveyed={BLOCK},
            mapped={BLOCK},
            terrain=Terrain(MAPPED, self.on_map),
        )

    def each(self, work: Callable, blocks) -> None:
        for block in blocks:
            work(self.window(block))

    @staticmethod
    def frames(_flight: object) -> SimpleNamespace:
        return SimpleNamespace(lean=lambda lon, _lat: np.tile((0.5, 0), (len(lon), 1)))

    @staticmethod
    def colour(_lon: np.ndarray, _lat: np.ndarray) -> np.ndarray:
        return np.array(GREEN) / 255

    @staticmethod
    def on_map(lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        east, south = SHIFT
        return lon + east * PIXEL.step, lat - south * PIXEL.step


# A flight from the east, that sees the east walls.
FLIGHT = flight(2025, walls_m=0.3)
_FOUND = SimpleNamespace(
    lean=np.tile(np.array([(-0.5, 0)], np.float32), (9, 1)), gone=np.zeros(9, bool)
)


class _Survey(SimpleNamespace):
    """The same of a window."""

    _cells = Survey._cells
    _loose = Survey._loose
    dishes = property(Survey.dishes.func)

    def __init__(self, buildings=(), works=(), **structures) -> None:
        site = _Site(buildings, works, **structures)
        site.found = {2025: SimpleNamespace(lean=_FOUND.lean, gone=np.zeros(9, bool))}
        site.window = lambda _block: self
        sight = SimpleNamespace(
            flight=FLIGHT,
            sources=SimpleNamespace(read_photo=self._photo),
            found=site.found[2025],
            cover=np.zeros(CELLS.shape, np.float32),
        )
        super().__init__(
            site=site,
            sources=sight.sources,
            block=BLOCK,
            area=CELLS.at(16),
            box=CELLS,
            inner=AREA.at(15).within(CELLS),
            heights=np.zeros(CELLS.shape, np.float32),
            known=np.ones(CELLS.shape, bool),
            most_tree_m=25,
            own=np.ones(len(site.buildings), bool),
            sights=[sight],
        )

    @staticmethod
    def holds(lon: np.ndarray, _lat: np.ndarray) -> np.ndarray:
        return np.ones(np.shape(lon), bool)

    @staticmethod
    def grade(_view: object, _kind: str) -> SimpleNamespace:
        box = CELLS.at(12)
        gain, offset = np.ones((*box.shape, 1)), np.zeros((*box.shape, 3))
        return SimpleNamespace(box=box, gain=gain, offset=offset)

    @staticmethod
    def _photo(box: Box) -> tuple[np.ndarray, np.ndarray]:
        return np.full((*box.shape, 3), GREEN, np.uint8), np.ones(box.shape, bool)

    @staticmethod
    def plants(_photo: object) -> np.ndarray:
        # Nothing grows in the north west.
        there = np.ones(CELLS.shape, bool)
        there[:300, :300] = False
        return there


def _write_heights(path: Path, box: Box) -> None:
    """Heights that rise by 1 m for each cell to the south, from 2 m, over ``box`` and
    around it."""
    west, _, _, north = box.grown(8_000).bounds
    rows = 2 + np.arange(400, dtype=np.float32)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=400,
        height=400,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_origin(west, north, 1 / 1200, 1 / 1200),
    ) as file:
        file.write(np.repeat(rows[:, None], 400, 1), 1)


@pytest.fixture(autouse=True)
def _freed():
    """Frees the arrays of each test: the stubs of a site and its window hold each
    other."""
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def ground(tmp_path, monkeypatch) -> None:
    path = tmp_path / "heights.tif"
    _write_heights(path, MAPPED)
    monkeypatch.setattr(terrain, "HEIGHTS", path)


@pytest.fixture
def land() -> Terrain:
    return Terrain(MAPPED, _Site.on_map)


def _facing(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    a, b, c = np.moveaxis(points[triangles], 1, 0)
    out = np.cross(b - a, c - a)
    return out / np.linalg.norm(out, axis=1)[:, None]


KIRUNA = np.array(20.41), np.array(67.84)


@pytest.mark.parametrize("cap", [NorthCap, SouthCap])
class TestTerrainOfACap:
    """The chart is turned by the longitude, and the plane is not."""

    PLACES = np.array([(0, 0), (900, 0), (0, 900), (-700, 400)], np.float64)

    @pytest.fixture
    def polar(self, cap, tmp_path, monkeypatch) -> Terrain:
        middle = (20.41, 67.84 * cap.pole)
        box = cap.around([middle], 1500, 14)
        path = tmp_path / "cap.tif"
        _write_heights(path, Box.over(14, *middle, *middle))
        monkeypatch.setattr(terrain, "HEIGHTS", path)
        return Terrain(box, lambda x, y: (x, y))

    def test_the_plane_is_metres_east_and_north(self, polar):
        east, up, south = polar.placed(self.PLACES, 0).T
        assert np.allclose(np.stack([east, -south], -1), self.PLACES, atol=1)
        assert np.abs(up).max() < 0.1

    def test_a_place_in_degrees_is_the_same_place(self, polar):
        chart = np.stack(polar.on_chart(self.PLACES))
        assert np.allclose(polar.plane(*chart), self.PLACES)
        assert np.allclose(polar.at(*polar.box.lonlat(*chart)), self.PLACES)

    def test_the_ground_is_that_of_its_latitude(self, polar):
        places = np.array([(0.0, 0.0), (0.0, 700.0)])
        _, lat = polar.box.lonlat(*polar.on_chart(places))
        with rasterio.open(terrain.HEIGHTS) as file:
            rows = (file.transform.f - lat) / -file.transform.e - 0.5
        assert np.allclose(polar.ground(places), 2 + rows, atol=0.01)


class TestTerrain:
    def test_a_place_is_where_the_photo_shows_it(self, land):
        flat = Terrain(MAPPED, lambda lon, lat: (lon, lat))
        spot = np.zeros((1, 2))
        moved = land.placed(spot, 0) - flat.placed(spot, 0)
        east, south = np.array(SHIFT) * PIXEL.metres
        assert np.allclose(moved, [(east * PIXEL.shrink, 0, south)], atol=0.02)

    def test_the_axes_are_east_up_and_south(self, land):
        flat = Terrain(MAPPED, lambda lon, lat: (lon, lat))
        placed = flat.placed(
            np.array([(100, 0), (0, 100), (0, 0)]), np.array((0, 0, 9))
        )
        assert np.allclose(placed, [(100, 0, 0), (0, 0, -100), (0, 9, 0)], atol=0.6)

    def test_the_ground_is_that_of_the_shown_place(self, land):
        flat = Terrain(MAPPED, lambda lon, lat: (lon, lat))
        spot = np.array([(30.0, 70.0)])
        rises = land.ground(spot) - flat.ground(spot)
        assert rises == pytest.approx(SHIFT[1] * PIXEL.step * 1200, rel=1e-3)

    def test_finer_ground_replaces_that_of_the_map(self, land):
        lon, lat = land.origin
        box = Box.over(12, lon, lat - 0.01, lon + 0.01, lat + 0.01)
        fine = replace(land, relief=lambda: (box, np.full(box.shape, 500, np.float32)))
        spots = np.array([(300.0, 0.0), (-300.0, 0.0)])
        assert np.allclose(fine.ground(spots), (500, land.ground(spots)[1]))

    def test_a_model_without_a_height_stands_on_the_ground(self, land):
        site = _Survey().site
        lon, lat = land.origin
        model = Model("a.glb", lon, lat, 0, 0, 1)
        low, own = (
            tiles._placed(each, site)["matrix"][13]
            for each in (model, replace(model, height=None))
        )
        ground = land.ground(np.zeros((1, 2)))[0]
        assert own - low == pytest.approx(ground, rel=1e-3)
        raised = tiles._placed(replace(model, height=None, raised=7), site)
        assert raised["matrix"][13] - own == pytest.approx(7, rel=1e-3)


class TestShapes:
    """Every face looks out, and stands where it should."""

    OUTLINE = shapely.geometry.polygon.orient(
        shapely.box(0, 0, 40, 30).difference(shapely.box(10, 10, 20, 20))
    )

    def test_a_roof_looks_up_and_leaves_the_yard_open(self, land):
        face = roof(land, self.OUTLINE, lambda points: np.full(len(points), 12.0))
        assert (_facing(face.points, face.triangles)[:, 1] > 0.999).all()
        a, b, c = np.moveaxis(face.points[face.triangles], 1, 0)
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2
        assert area == pytest.approx(1100, rel=0.01)

    def test_walls_look_out_and_go_into_the_ground(self, land):
        (wall,) = sides(
            land, self.OUTLINE, 5, lambda p: np.full(len(p), 12.0), np.ones(3)
        )
        assert len(wall.triangles) == 16
        assert np.allclose(
            _facing(wall.points, wall.triangles), wall.normals[::2][:16], atol=0.02
        )
        assert np.ptp(wall.points[:, 1]) == pytest.approx(13, abs=0.01)
        middle = land.placed(np.array([(20, 15)]), 5)[0]
        outer = wall.points[:16].reshape(4, 4, 3).mean(1) - middle
        assert ((outer * wall.normals[:16:4]).sum(1) > 0).all()

    def test_beams_look_out(self, land):
        ends = np.array([(0, 0, 30), (20, 10, 5), (0, 30, 0)], np.float64)
        bars = beams(land, np.zeros((3, 3)), ends, 1, np.ones(3))
        assert np.allclose(
            _facing(bars.points, bars.triangles), bars.normals[::2], atol=0.02
        )

    def test_a_thin_mast_has_thin_beams_and_not_too_many(self, land):
        mast = Tower("Mast", 200, (0, 0, 1.5))
        parts = framework(land, shapely.box(0, 0, 1.5, 1.5), 0, 200, mast)
        points = np.concatenate([part.points for part in parts])
        assert np.ptp(points[:, 0]) < 3
        assert sum(len(part.triangles) for part in parts) < 10_000

    def test_a_tower_of_concrete_has_shorter_arms_at_each_step(self, land):
        cross = Cross(30, 2, ((6, 20), (4, 40)), slab=(16, 3))
        parts = crossed(land, np.array((50, 10)), 0, cross)
        middle = land.placed(np.array([(50, 10)]), 0)[0]
        for part in parts:
            facing = _facing(part.points, part.triangles)
            normals = part.normals[part.triangles[:, 0]]
            assert np.allclose(facing, normals, atol=0.02)
        lids = [part.points - middle for part in parts[1::2]]
        assert [lid[:, 1].mean() for lid in lids] == pytest.approx([3, 20, 40], abs=0.1)
        heading = np.radians(30)
        along = [lid[:, [0, 2]] @ (np.sin(heading), -np.cos(heading)) for lid in lids]
        assert [one.max() for one in along] == pytest.approx([8, 6, 4], abs=0.15)
        # Each step goes on from the one below.
        assert [part.points[:, 1].min() for part in parts[2::2]] == pytest.approx(
            [middle[1] + 3, middle[1] + 20], abs=0.1
        )

    @pytest.mark.parametrize("pillar", [False, True])
    def test_a_water_tower_has_its_tank_on_legs_or_on_a_pillar(self, land, pillar):
        tower = WaterTower("id", 40, tank=26, pillar=pillar)
        *carriers, tank = water_tower(land, np.zeros(2), 0, 40, tower)
        assert np.ptp(tank.points[:, 0]) == pytest.approx(26, abs=0.1)
        assert np.ptp(tank.points[:, 1]) == pytest.approx(20, abs=0.1)
        assert len(carriers) == (1 if pillar else 3)


class TestBuildings:
    def _things(self, survey, land):
        return Buildings(survey, land).things()

    def test_stand_where_the_photo_shows_their_middle(self, land):
        houses = [_row(_square(200, at, 60), height=9) for at in (200, 300)]
        survey = _Survey(houses)
        [edge, _], _ = survey.site.on_map(survey.site.middles[0], np.zeros(2))
        # Past the middle of the first.
        first = int((edge - PHOTO.bounds[0]) / PHOTO.step) + 2
        survey.site.depth[:, first:] = 0
        assert len(self._things(survey, land)) == 1
        survey.site.depth[:, first - 4 :] = 0
        assert not self._things(survey, land)

    def test_a_house_stands_on_the_ground_with_the_height_of_the_lidar(self, land):
        house = _square(200, 200, 60)
        survey = _Survey([_row(house, height=90)])
        survey.heights[200:260, 200:260] = 20
        (thing,) = self._things(survey, land)
        foot = land.ground(land.plane(house.centroid.x, house.centroid.y)[None])
        assert thing.height == pytest.approx(20, abs=0.3)
        spot = land.plane(house.centroid.x, house.centroid.y)[None]
        level = land.placed(spot, foot)[0, 1]
        assert thing.draped[0].points[:, 1].mean() - level == pytest.approx(20, abs=0.3)
        assert min(part.points[:, 1].min() for part in thing.painted) < level - 5

    @pytest.mark.parametrize("joined", [False, True])
    def test_a_tower_that_touches_a_house_stands_as_high_beside_it(self, land, joined):
        """The renderer has the ground of the tower 5 m lower, and the lidar 1 m."""
        rows = [_row(_square(200, 200, 60)), _row(_square(260, 200, 20), id="tower")]
        survey = _Survey(rows, joined=joined)
        survey.owner = np.full(CELLS.shape, -1)
        survey.owner[200:260, 200:260], survey.owner[260:280, 200:220] = 0, 1
        survey.heights[survey.owner == 0] = 10
        survey.heights[survey.owner == 1] = 21
        survey.ground = np.where(survey.owner == 1, 99.0, 100.0)
        house, tower = (
            thing.draped[0].points[:, 1].mean() for thing in self._things(survey, land)
        )
        places = [land.flat(row["geometry"]).representative_point() for row in rows]
        falls = np.subtract(*land.ground(shapely.get_coordinates(places)))
        expected = 10 if joined else 11 - falls
        assert abs(falls + 1) > 0.05
        assert tower - house == pytest.approx(expected, abs=0.3)

    def test_one_in_the_place_of_another_has_not_its_height(self, land):
        survey = _Survey([_row(_square(200, 200, 60), num_floors=2)])
        survey.heights[200:260, 200:260] = 20
        survey.site.renewed[:] = True
        assert [thing.height for thing in self._things(survey, land)] == [7.6]

    def test_a_house_with_two_heights_has_two_roofs(self, land):
        survey = _Survey([_row(_square(200, 200, 60))])
        survey.heights[200:260, 200:260] = 10
        survey.heights[200:260, 200:230] = 30
        heights = sorted(thing.height for thing in self._things(survey, land))
        assert heights == pytest.approx([10, 30], abs=0.3)

    def test_a_house_past_the_lidar_has_the_height_of_the_map(self, land):
        far = _square(-300, -300, 40)
        rows = [_row(far, height=12), _row(far, num_floors=2), _row(far)]
        heights = [thing.height for thing in self._things(_Survey(rows), land)]
        assert heights == pytest.approx([12, 7.6, 5])

    def test_a_house_under_trees_has_not_the_height_of_the_map(self, land):
        survey = _Survey([_row(_square(600, 200, 60), height=17)])
        survey.site.wooded[:] = True
        (thing,) = self._things(survey, land)
        assert thing.height < 17

    def test_trees_over_a_hut_are_not_its_height(self, land):
        """But a slim tower that the configuration names is as high as they are."""
        rows = [_row(_square(100 * i, 200, 30), id=name) for i, name in enumerate("ab")]
        survey = _Survey(rows, overgrown=True, heights=(("b", 20),))
        survey.heights[:] = 20
        hut, tower = (thing.height for thing in self._things(survey, land))
        assert hut < 8
        assert tower == pytest.approx(20, abs=0.3)

    def test_what_is_underground_is_left_out(self, land):
        rows = [_row(_square(-300, -300, 40), is_underground=True)]
        assert self._things(_Survey(rows), land) == []

    def test_a_deck_climbs_and_carries_what_is_on_it(self, land):
        apron = _square(-1000, -1000, 400)
        x, y = apron.centroid.coords[0]
        shed = shapely.Point(x, y).buffer(5e-5)
        survey = _Survey(
            [_row(shed, height=4)],
            [_row(apron, names={"primary": "Pad"}, **{"class": "apron"})],
            decks=(Deck("Pad", 600, 590, (Ramp(0, 0, 100),)),),
        )
        deck, house = self._things(survey, land)
        up = np.concatenate([part.points[:, 1] for part in deck.draped])
        assert np.ptp(up) == pytest.approx(10, abs=0.1)
        top = house.draped[0].points[:, 1].max()
        assert top - up.max() == pytest.approx(4, abs=0.1)

    def test_towers_are_found_by_name_or_id(self, land):
        far = _square(-300, -300, 20)
        rows = [
            _row(far, names={"primary": "Gantry"}, height=100),
            _row(far, id="mast", height=100),
        ]
        towers = (Tower("Gantry"), Tower("mast", taper=0.1, mast=30))
        plain, tapers = self._things(_Survey(rows, towers=towers), land)
        assert not plain.draped and not tapers.draped
        tops = [
            max(part.points[:, 1].max() for part in thing.painted)
            for thing in (plain, tapers)
        ]
        assert tops[1] - tops[0] == pytest.approx(30, abs=1)

    def test_a_tower_can_be_a_cross_of_concrete(self, land):
        cross = Cross(0, 2, ((6, 20), (4, 40)), slab=(16, 3))
        tower = Tower("id", 40, cross=cross)
        survey = _Survey([_row(_square(-300, -300, 20))], towers=(tower,))
        (thing,) = self._things(survey, land)
        assert thing.height == 40 and not thing.draped and len(thing.painted) == 6

    def test_a_tower_can_have_a_height_that_the_map_lacks(self, land):
        rows = [_row(_square(-300, -300, 20), height=12)]
        (tower,) = self._things(_Survey(rows, towers=(Tower("id", height=80),)), land)
        assert tower.height == 80

    def test_a_building_that_the_photo_lacks_is_drawn_only_if_it_is_newer(self, land):
        old, new = _square(100, 100, 40), _square(200, 200, 40)
        survey = _Survey([_row(old, height=9), _row(new, height=50)])
        survey.heights[100:140, 100:140] = survey.heights[200:240, 200:240] = 20
        survey.site.empty[:] = True
        survey.site.newer[1] = True
        (thing,) = self._things(survey, land)
        assert thing.height == 50
        assert not thing.draped

    def test_a_house_past_the_lidar_has_the_height_of_its_shadow(self, land):
        far = _square(-300, -300, 60)
        survey = _Survey([_row(far), _row(far, height=12)])
        survey.site.raised[:] = 25, 25
        assert [thing.height for thing in self._things(survey, land)] == [25, 12]

    def test_walls_reach_under_ground_that_falls(self, land, monkeypatch):
        """It falls by 10 m to the east end of the hall."""
        hall = _square(-300, -300, 60)
        flat = land.flat(hall)
        west, _, east, _ = flat.bounds

        def ground(_land, points: np.ndarray) -> np.ndarray:
            return np.interp(points[:, 0], (west, east), (20, 10))

        monkeypatch.setattr(Terrain, "ground", ground)
        (thing,) = self._things(_Survey([_row(hall, height=8)]), land)
        ups = [part.points[:, 1].min() for part in thing.painted]
        assert min(ups) < 10 - 5
        assert thing.draped[0].points[:, 1].min() == pytest.approx(23, abs=0.5)

    @pytest.mark.parametrize("kind", ["towers", "water_towers"])
    def test_a_tower_whose_shadow_is_in_the_photo_casts_none(self, land, kind):
        towers = {
            "towers": (Tower("lifted"), Tower("left")),
            "water_towers": (WaterTower("lifted", 88), WaterTower("left", 88)),
        }
        rows = [
            _row(_square(at, at, 20), id=name, height=88)
            for name, at in (("lifted", -300), ("left", 100))
        ]
        survey = _Survey(rows, **{kind: towers[kind]})
        survey.site.shaded[1] = True
        things = self._things(survey, land)
        assert [thing.casts for thing in things] == [True, False]
        names = [
            mesh.name
            for mesh in tiles._meshes(Box.of_tiles(16, 0, 0, 0, 0), None, things)
        ]
        assert names == ["walls", "frames"]
        both = tiles._meshes(Box.of_tiles(16, 0, 0, 0, 0), None, things[:1] * 2)
        assert [mesh.name for mesh in both] == ["walls"]

    def test_only_what_the_photo_has_no_shadow_of_casts_one(self, land):
        rows = [_row(_square(at, at, 20), height=9) for at in (-300, 100)]
        tank = _row(_square(-100, -100, 20), **{"class": "storage_tank"})
        survey = _Survey(rows, [tank])
        survey.site.shaded[1] = True
        things = self._things(survey, land)
        assert [thing.casts for thing in things] == [True, False, False]

    @pytest.mark.parametrize("given", [(), (("tank", 11),)])
    def test_a_tank_has_the_height_of_the_lidar_or_a_given_one(self, land, given):
        height = dict(given).get("tank", 31)
        tank = _row(
            _square(100, 100, 40), id="tank", height=height, **{"class": "storage_tank"}
        )
        survey = _Survey([], [tank], heights=given)
        survey.heights[100:140, 100:140] = 8
        (thing,) = self._things(survey, land)
        assert thing.height == pytest.approx(11 if given else 8, abs=0.2)

    def test_one_in_the_lidar_casts_none_if_the_photo_has_its_shadow(self, land):
        survey = _Survey([_row(_square(100, 100, 40))])
        survey.heights[100:140, 100:140] = 12
        survey.site.shaded[0] = True
        assert not any(thing.casts for thing in self._things(survey, land))

    def test_a_water_tower_takes_the_place_of_what_is_mapped_there(self, land):
        tank = _square(-300, -300, 10)
        tower = _row(tank.centroid.buffer(1e-5), id="tower", height=88)
        survey = _Survey(
            [_row(tank, height=80), tower], water_towers=(WaterTower("tower", 88),)
        )
        (thing,) = self._things(survey, land)
        assert thing.height == 88

    @pytest.mark.parametrize("level", [15, 16])
    @pytest.mark.parametrize("deck", [False, True])
    def test_what_is_wider_than_the_photo_of_a_tile_is_cut(self, land, deck, level):
        # Three tiles of the photo wide.
        wide = _square(-2000, -2000, 1536)
        works = [_row(wide, names={"primary": "Pad"}, **{"class": "apron"})]
        survey = (
            _Survey([], works, decks=(Deck("Pad", 600, 590, ()),))
            if deck
            else _Survey([_row(wide, height=9)])
        )
        survey.area = survey.area.at(level)
        things = self._things(survey, land)
        assert len(things) >= 9
        assert {round(thing.area) for thing in things} == {round(land.flat(wide).area)}
        covered = 0
        for part, place in ((p, one.place) for one in things for p in one.draped):
            x, y = tiles.tile_of(MAPPED, 16, *place)
            tiles.photo_places(MAPPED.of_tiles(16, x, y, x, y), part.x, part.y)
            a, b, c = np.moveaxis(part.points[part.triangles], 1, 0)
            covered += np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2
        assert covered == pytest.approx(land.flat(wide).area, rel=0.01)

    def test_noise_makes_no_roof(self):
        noise = np.random.default_rng(1).uniform(3, 60, 200)
        assert len(_tops(noise, 0.25, 25)) == 1

    @pytest.mark.parametrize("narrow", [False, True])
    def test_a_narrow_tower_has_a_roof_where_the_site_says_so(self, land, narrow):
        survey = _Survey([_row(_square(100, 100, 200))], narrow=narrow)
        survey.heights[100:300, 100:300] = 10
        survey.heights[150:176, 150:176] = 54
        tops = {round(thing.height) for thing in self._things(survey, land)}
        assert tops == ({10, 54} if narrow else {10})


class TestTelescopes:
    """An observatory has shapes that no outline tells."""

    def _things(self, survey, land):
        return Buildings(survey, land).things()

    @pytest.fixture
    def observatory(self, land, monkeypatch):
        """A hall of 71 m with a dome of 16 m on it, 12 m over the ground."""
        hall = _square(200, 200, 60)
        flat = land.flat(hall)
        points = np.random.default_rng(6).random((20_000, 2)) * np.ptp(
            np.reshape(flat.bounds, (2, 2)), axis=0
        )
        points += flat.bounds[:2]
        far = np.hypot(*(points - flat.centroid.coords[0]).T)
        up = 112 + np.sqrt(np.maximum(64 - far**2, 0))
        cloud = [(*land.on_chart(points), up, np.zeros(len(up), bool))]
        monkeypatch.setattr(lidar, "points", lambda _files, _box: iter(cloud))

        def made(*, domes: bool, outline: shapely.Polygon = hall) -> _Survey:
            survey = _Survey([_row(outline)], domes=domes)
            survey.site.sources.structures.lidar = lambda _box: [[Path("cloud.laz")]]
            survey.owner = np.full(CELLS.shape, -1)
            survey.owner[200:260, 200:260] = 0
            survey.ground = np.full(CELLS.shape, 100.0)
            survey.heights[200:260, 200:260] = 12
            return survey

        return made

    def test_a_dome_stands_on_its_drum_beside_flat_roofs(self, land, observatory):
        things = self._things(observatory(domes=True), land)
        dome, *roofs = sorted(things, key=lambda thing: -thing.height)
        assert dome.height == pytest.approx(20, abs=0.3)
        assert [roof.height for roof in roofs] == [pytest.approx(12, abs=0.3)]
        *_, cap = dome.painted
        assert np.allclose(
            _facing(cap.points, cap.triangles[-32:]),
            cap.normals[cap.triangles[-32:]].mean(1),
            atol=0.2,
        )
        assert np.ptp(cap.points[:, 0]) == pytest.approx(16, abs=1)
        # The photo of the grass, without most of its own colour.
        red, green, blue = cap.colour
        assert blue < red < green

    @pytest.mark.parametrize("radius", [3, 8])
    def test_a_dome_ends_on_the_walls_of_its_drum(
        self, land, observatory, monkeypatch, radius
    ):
        middle = land.flat(_square(200, 200, 60)).centroid
        dome = Dome((middle.x, middle.y), radius, 12, 12 + radius)
        monkeypatch.setattr(Buildings, "_dome", lambda *_: dome)
        things = self._things(observatory(domes=True), land)
        whole = max(things, key=lambda thing: thing.height)
        *walls, cap = whole.painted
        rim = cap.points[cap.points[:, 1] < cap.points[:, 1].min() + 0.01]
        tops = np.concatenate([wall.points for wall in walls])
        off = np.linalg.norm(rim[:, None] - tops, axis=2).min(1)
        assert off.max() < 0.02

    def test_a_building_past_the_lidar_has_no_dome(
        self, land, observatory, monkeypatch
    ):
        survey = observatory(domes=True)
        monkeypatch.setattr(lidar, "points", lambda *_: iter(()))
        (thing,) = self._things(survey, land)
        assert thing.height == pytest.approx(12, abs=0.3)

    def test_a_known_dome_without_any_lidar_has_a_flat_roof(self, land, observatory):
        survey = observatory(domes=True)
        survey.site.structures = replace(survey.site.structures, lidar=None)
        survey.site.sources.structures.lidar = lambda _box: []
        survey.site.buildings[0]["domed"] = True
        assert self._things(survey, land)

    @pytest.mark.parametrize("radius", [8, 9.5])
    def test_nothing_is_beside_a_dome_that_is_the_whole_building(
        self, land, observatory, radius
    ):
        middle = land.flat(_square(200, 200, 60)).centroid
        round_one = shapely.transform(
            middle.buffer(radius), lambda points: np.stack(land.on_chart(points), -1)
        )
        (dome,) = self._things(observatory(domes=True, outline=round_one), land)
        assert dome.height == pytest.approx(20, abs=0.3)

    def test_a_site_without_domes_has_flat_roofs(self, land, observatory):
        (thing,) = self._things(observatory(domes=False), land)
        assert thing.height == pytest.approx(12, abs=0.3)

    @pytest.mark.parametrize(("km", "round_one"), [(0.5, True), (0.05, False)])
    def test_a_dome_in_the_town_of_a_site_is_a_roof(
        self, land, observatory, km, round_one
    ):
        survey = observatory(domes=True)
        survey.site.structures = replace(survey.site.structures, domes_km=km)
        outline = survey.site.buildings[0]["geometry"]
        # 200 m to the north.
        away = outline.centroid.x, outline.centroid.y + 200 / 111_320
        survey.site.sources.site = SimpleNamespace(places=(away,))
        tallest = max(thing.height for thing in self._things(survey, land))
        assert tallest == pytest.approx(20 if round_one else 12, abs=0.3)

    def test_a_dome_that_the_newer_lidar_lacks_is_of_the_older(
        self, land, observatory, monkeypatch
    ):
        survey, both = observatory(domes=True), lidar.points
        survey.site.sources.structures.lidar = lambda _box: [
            [Path("new.laz")],
            [Path("old.laz")],
        ]
        monkeypatch.setattr(
            lidar,
            "points",
            lambda files, box: both(files, box) if files == [Path("old.laz")] else (),
        )
        tallest = max(thing.height for thing in self._things(survey, land))
        assert tallest == pytest.approx(20, abs=0.3)

    def test_a_known_dome_needs_no_search_of_the_site(self, land, observatory):
        middle = land.flat(_square(200, 200, 60)).centroid
        round_one = shapely.transform(
            middle.buffer(8), lambda points: np.stack(land.on_chart(points), -1)
        )
        survey = observatory(domes=False, outline=round_one)
        survey.site.buildings[0]["domed"] = True
        (dome,) = self._things(survey, land)
        assert dome.height == pytest.approx(20, abs=0.3)

    def test_the_tube_of_a_solar_telescope_comes_down_from_its_tower(self, land):
        house = _square(200, 200, 60)
        telescope = SolarTelescope(
            "id", house.centroid.coords[0], 11, 31, 38, 180, 32, 11, 9, 33
        )
        survey = _Survey([_row(house)], solar_telescopes=(telescope,))
        tower, tube = self._things(survey, land)
        assert (tower.height, tube.height) == (31, 38)
        assert tower.casts and tube.casts
        survey.site.shaded[0] = True
        assert not any(thing.casts for thing in self._things(survey, land))
        for part in tube.painted:
            assert np.allclose(
                _facing(part.points, part.triangles), part.normals[::2], atol=0.02
            )
        *faces, _ = tube.painted
        shaft = np.concatenate([face.points for face in faces])
        for face in faces:
            out = face.points.mean(0) - shaft.mean(0)
            assert (out * face.normals[0]).sum() > 0
        foot = land.ground(land.plane(house.centroid.x, house.centroid.y)[None])
        middle = land.placed(land.plane(*house.centroid.coords[0])[None], foot)[0]
        east, up, south = (shaft - middle).T
        # An edge is up, 9 m south of the middle of the tower.
        assert up.max() == pytest.approx(33, abs=0.3)
        assert south[up.argmax()] == pytest.approx(9, abs=0.3)
        assert np.abs(east).max() == pytest.approx(11 / np.sqrt(2), abs=0.3)
        # The end is upright, with its top at the foot of the tower.
        end = south > south.max() - 0.1
        assert south.max() == pytest.approx(9 + 33 / np.tan(np.radians(32)), abs=0.3)
        assert up[end].max() == pytest.approx(0, abs=0.3) and up[end].min() < -15
        # The tower keeps its roof in the photo.
        under = Survey.repainted.func(survey)
        assert under[210, 230] and not under[230, 230] and not under[100, 230]
        share = 1 - 11**2 / land.flat(house).area
        assert under[200:260, 200:260].mean() == pytest.approx(share, abs=0.01)

    def test_a_cone_leans_in_on_its_walls_beside_flat_roofs(self, land, observatory):
        survey = observatory(domes=False)
        hall = survey.site.buildings[0]["geometry"].centroid
        cone = Cone("id", hall.coords[0], 8, 20, 6, start=2, height=40, over=(-3, 4))
        survey.site.structures = replace(survey.site.structures, cones=(cone,))
        tower, *roofs = sorted(self._things(survey, land), key=lambda one: -one.height)
        assert tower.height == 40
        assert [roof.height for roof in roofs] == [pytest.approx(12, abs=0.3)]
        *sides, lid = tower.painted[-9:]
        for part in (*sides, lid):
            facing = _facing(part.points, part.triangles)
            assert np.allclose(facing, part.normals[: len(facing)], atol=0.02)
        assert all(side.normals[0, 1] > 0 for side in sides)
        ground = land.ground(land.plane(hall.x, hall.y)[None])
        middle = land.placed(land.plane(*hall.coords[0])[None], ground)[0]
        east, up, south = (lid.points - middle).T
        assert np.allclose(up, 40, atol=0.3)
        assert (east.min(), east.max()) == pytest.approx((-6, 0), abs=0.2)
        assert (south.min(), south.max()) == pytest.approx((-7, -1), abs=0.2)
        # Its walls end where the sides start.
        walls = np.concatenate([part.points for part in tower.painted[:-9]])
        for side in sides:
            low = side.points[:2]
            assert np.linalg.norm(low[:, None] - walls, axis=2).min(1).max() < 0.02

    def test_a_cone_can_be_turned(self, land):
        cone = Cone("id", land.on_chart(np.zeros(2)), 4, 20, 6, 2, 40, turn=30)
        first, *_ = cone_ring(land, cone, 0) - land.plane(*cone.place)
        # The corner after the side that faces 30 degrees.
        assert np.degrees(np.arctan2(*first)) == pytest.approx(75)
        assert np.hypot(*first) == pytest.approx(10 * np.sqrt(2))

    def test_a_cone_can_stand_on_another(self, land, observatory):
        survey = observatory(domes=False)
        hall = survey.site.buildings[0]["geometry"].centroid.coords[0]
        cones = (
            Cone("id", hall, 8, 20, 6, start=2, height=14),
            Cone("id", hall, 8, 5, 5, start=14, height=30),
        )
        survey.site.structures = replace(survey.site.structures, cones=cones)
        post, tower, *roofs = sorted(
            self._things(survey, land), key=lambda one: -one.height
        )
        assert (post.height, tower.height) == (30, 14)
        assert [roof.height for roof in roofs] == [pytest.approx(12, abs=0.3)]
        lid = post.painted[-1].points
        assert np.ptp(lid[:, 1]) < 0.01
        assert lid[:, 1].min() == pytest.approx(
            tower.painted[-1].points[:, 1].max() + 16, abs=0.05
        )

    def test_what_is_under_the_dish_of_a_tower_has_no_roof(self, land, observatory):
        survey = observatory(domes=False)
        hall = survey.site.buildings[0]["geometry"].centroid.coords[0]
        survey.site.structures = replace(
            survey.site.structures,
            cones=(Cone("id", hall, 8, 20, 6, start=2, height=40),),
            stood=(Stood(2024, *hall, across=200, height=50),),
        )
        (tower,) = self._things(survey, land)
        assert tower.height == 40

    def test_a_radome_is_most_of_a_ball_on_its_roof(self, land, observatory):
        survey = observatory(domes=True)
        hall = survey.site.buildings[0]["geometry"].centroid.coords[0]
        radome = Radome("id", hall, across=20, top=28, roof=12)
        survey.site.structures = replace(survey.site.structures, radomes=(radome,))
        house, ball = self._things(survey, land)
        assert (house.height, ball.height) == (12, 28)
        (cap,) = ball.painted
        east, up, _ = cap.points.T
        assert np.ptp(east) == pytest.approx(20, abs=0.3)
        assert np.ptp(up) == pytest.approx(16, abs=0.05)
        # Its rim is narrower than its middle, and on the roof.
        low = up < up.min() + 0.01
        assert np.ptp(east[low]) == pytest.approx(16, abs=0.3)
        assert up.min() == pytest.approx(house.draped[0].points[:, 1].max(), abs=0.05)
        middle = cap.points.mean(0) * (1, 0, 1) + (0, up.max() - 10, 0)
        out = (cap.points - middle) / 10
        assert np.allclose(out, cap.normals, atol=0.05)

    def test_the_ball_of_a_radome_can_stand_on_a_wall(self, land, observatory):
        survey = observatory(domes=True)
        hall = survey.site.buildings[0]["geometry"].centroid.coords[0]
        radome = Radome("id", hall, across=20, top=28, roof=12, wall=6)
        survey.site.structures = replace(survey.site.structures, radomes=(radome,))
        house, drum, ball = self._things(survey, land)
        assert (house.height, drum.height, ball.height) == (12, 18, 28)
        (cap,) = ball.painted
        rim = drum.draped[0].points
        assert np.ptp(rim[:, 0]) == pytest.approx(20, abs=0.1)
        assert np.ptp(cap.points[:, 1]) == pytest.approx(10, abs=0.05)
        assert cap.points[:, 1].min() == pytest.approx(rim[:, 1].max(), abs=0.05)

    def test_a_building_has_all_of_its_radomes(self, land, observatory):
        survey = observatory(domes=True)
        x, y = survey.site.buildings[0]["geometry"].centroid.coords[0]
        balls = (
            Radome("id", (x, y), across=8, top=18, roof=12),
            Radome("id", (x + 1e-4, y), across=6, top=16, roof=12),
        )
        survey.site.structures = replace(survey.site.structures, radomes=balls)
        house, first, second = self._things(survey, land)
        assert (house.height, first.height, second.height) == (12, 18, 16)
        assert len(survey.site.structures.shared_radomes) == 1

    def test_the_ground_where_the_photo_shows_a_model_is_repainted(self, land):
        west, south = _square(200, 200, 0).bounds[:2]
        model = Model("a.glb", 0, 0, 0, 0, 1)
        ground = [
            Survey.repainted.func(_Survey([], models=(each,)))
            for each in (model, replace(model, pictured=(west, south, 20)))
        ]
        assert not ground[0].any()
        round_one = ground[1].sum() * CELLS.metres**2 * CELLS.shrink
        assert round_one == pytest.approx(np.pi * 10**2, rel=0.02)


class TestCheck:
    """What a new release of the outlines can change."""

    SETTINGS: ClassVar[dict] = {
        "towers": (Tower("Gantry"),),
        "decks": (Deck("Pad", 9, 2, ()),),
        "water_towers": (WaterTower("id", 88), WaterTower("own", 80, place=(0, 0))),
        "bare": ("id",),
    }
    BY_EYE = Flight(2026, day="2026-01-14", leans=(("Gantry", 0, 1), ("id", 0, 1)))
    GANTRY = _row(_square(0, 0, 20), names={"primary": "Gantry"}, height=100)
    PAD = _row(_square(0, 0, 90), names={"primary": "Pad"})

    def _check(self, site) -> None:
        check(site)

    def test_all_is_there(self):
        self._check(_Site([self.GANTRY], [self.PAD], **self.SETTINGS))

    @pytest.mark.parametrize(
        ("buildings", "works", "fault"),
        [
            ([], [PAD], "no building Gantry"),
            ([GANTRY], [], "no deck Pad"),
            ([GANTRY], [PAD | {"id": "other"}], "no water tower id"),
            ([GANTRY | {"id": "other"}], [PAD], "no outline id"),
            ([GANTRY | {"height": None}], [PAD], "no height of Gantry"),
        ],
    )
    def test_names_what_is_not(self, buildings, works, fault):
        with pytest.raises(ValueError, match=fault):
            self._check(_Site(buildings, works, **self.SETTINGS))

    def test_names_a_lean_of_no_building(self):
        site = _Site([self.GANTRY])
        site.structures = replace(site.structures, flights=(self.BY_EYE,))
        self._check(site)
        site.buildings = [self.GANTRY | {"names": None}]
        with pytest.raises(ValueError, match="no building Gantry"):
            self._check(site)

    @pytest.mark.parametrize("name", ["moved", "traced"])
    def test_names_a_moved_outline_that_is_gone(self, name):
        self._check(_Site([self.GANTRY], **{name: (("id", 3, -4),)}))
        with pytest.raises(ValueError, match="no outline gone"):
            self._check(_Site([self.GANTRY], **{name: (("gone", 3, -4),)}))

    def test_names_a_height_of_neither_a_building_nor_a_tank(self):
        tank = self.PAD | {"id": "tank"}
        self._check(_Site([self.GANTRY], [tank], heights=(("id", 9), ("tank", 6))))
        with pytest.raises(ValueError, match="no outline tank"):
            self._check(_Site([self.GANTRY], heights=(("tank", 6),)))

    def test_names_a_solar_telescope_that_is_gone(self):
        telescope = SolarTelescope("gone", (0, 0), 11, 31, 38, 180, 32, 11, 9, 33)
        with pytest.raises(ValueError, match="no outline gone"):
            self._check(_Site([self.GANTRY], solar_telescopes=(telescope,)))

    def test_names_a_cone_that_is_gone(self):
        cone = Cone("gone", (0, 0), 8, 20, 6, 2, 40)
        with pytest.raises(ValueError, match="no outline gone"):
            self._check(_Site([self.GANTRY], cones=(cone,)))

    def test_names_a_radome_that_is_gone(self):
        radome = Radome("gone", (0, 0), 20, 28, 12)
        with pytest.raises(ValueError, match="no outline gone"):
            self._check(_Site([self.GANTRY], radomes=(radome,)))

    def test_names_the_seams_that_do_not_fit_the_clock(self, tmp_path, monkeypatch):
        site = _Site([self.GANTRY], [self.PAD], **self.SETTINGS)
        path = tmp_path / "dates.geojson"
        write_seams(path, strip(-80.65, 28.58, 0, "07/30/2025 23:00"))
        flown = flight(2025, "America/New_York")
        monkeypatch.setattr(_Site, "frames", lambda *_: Frames.read(path, flown))
        with pytest.raises(ValueError, match="dates.geojson"):
            self._check(site)


class TestWalls:
    @pytest.fixture
    def survey(self) -> _Survey:
        survey = _Survey([_row(_square(200, 200, 60))])
        survey.heights[200:260, 200:260] = 20
        return survey

    def _pictures(self, survey, land) -> list:
        (thing,) = Buildings(survey, land).things()
        return [part for part in thing.painted if part.picture]

    def test_the_wall_that_a_flight_sees_has_its_picture(self, survey, land):
        # Ten metres of picture for twenty of wall, west of its foot.
        colours, seen = survey._photo(survey.area)
        colours[400:520, 520 - round(10 / PIXEL.metres / PIXEL.shrink) : 520] = (
            200,
            0,
            0,
        )
        survey.sights[0].sources.read_photo = lambda _box: (colours, seen)
        (wall,) = self._pictures(survey, land)
        assert np.allclose(wall.normals, (1, 0, 0))
        picture = np.asarray(wall.picture)
        assert (picture[2:-2, 2:-2, 0] > picture[2:-2, 2:-2, 1] + 40).all()
        # The photo's own height, not that of the plinth in the ground.
        assert np.ptp(wall.points[:, 1]) == pytest.approx(20, abs=0.3)

    def test_a_wall_past_the_edge_of_the_data_has_none(self, survey, land):
        colours, seen = survey._photo(survey.area)
        # It shows west of its foot.
        colours[:, :515], seen[:, :515] = 0, False
        survey.sights[0].sources.read_photo = lambda _box: (colours, seen)
        assert self._pictures(survey, land) == []

    def test_a_wall_behind_a_taller_building_has_none(self, survey, land):
        survey.sights[0].cover[:] = 60
        assert self._pictures(survey, land) == []

    def test_a_building_that_the_photo_lacks_takes_nothing_from_it(self, survey, land):
        survey.site.empty[0] = survey.site.newer[0] = True
        (thing,) = Buildings(survey, land).things()
        assert not thing.draped
        assert all(part.picture is None for part in thing.painted)
        roofs = [part for part in thing.painted if (part.normals[:, 1] == 1).all()]
        assert len(roofs) == 1


class TestTrees:
    @pytest.fixture
    def survey(self) -> _Survey:
        survey = _Survey([_row(_square(100, 100, 40))])
        survey.heights[100:140, 100:140] = 8
        # A wood across the four tiles.
        survey.heights[400:600, 400:600] = 10
        # A gantry.
        survey.heights[200:230, 200:230] = 10
        return survey

    @pytest.mark.parametrize("level", [14, 15, 16])
    def test_stand_on_the_ground_at_every_level(self, survey, land, level):
        found = dict(Trees(survey, land).tiles(level))
        assert len(found) == {16: 4, 15: 1, 14: 1}[level]
        for part in found.values():
            assert (_facing(part.points, part.triangles)[:, 1] > -0.01).all()
        up = np.concatenate([part.points for part in found.values()])
        middle = land.flat(_square(400, 400, 200)).centroid
        spot = np.array([(middle.x, middle.y)])
        level_m = land.placed(spot, land.ground(spot))[0, 1]
        assert up[:, 1].max() - level_m == pytest.approx(10, abs=1.5)
        # The curtain hides the gap to a tile of another level.
        assert up[:, 1].min() < level_m - 1

    def test_are_what_has_leaves(self, survey, land):
        [part] = dict(Trees(survey, land).tiles(14)).values()
        gantry = land.flat(_square(200, 200, 30)).centroid
        assert part.points[:, 0].min() > gantry.x + 50

    def test_show_the_crowns_beside_their_feet(self, survey, land):
        parts = [part for _, part in Trees(survey, land).tiles(16)]
        west, _, _, _ = CELLS.bounds
        lon = np.concatenate([part.x for part in parts])
        x = np.concatenate([part.points[:, 0] for part in parts])
        feet = land.placed(land.plane(np.array([west]), np.array([28.6])), 0)[0, 0]
        shown = (lon - west) / CELLS.step * CELLS.metres * CELLS.shrink
        east = SHIFT[0] * PIXEL.metres * PIXEL.shrink
        leans = shown - (x - feet) - east
        assert leans.max() == pytest.approx(5, abs=0.6)
        assert leans.min() == pytest.approx(0, abs=0.6)

    def test_lean_as_their_own_crowns_say(self, survey, land):
        def shown() -> np.ndarray:
            return np.concatenate([p.x for _, p in Trees(survey, land).tiles(16)])

        before = shown()
        west, _, east, _ = CELLS.bounds
        structures = survey.site.structures
        first = replace(structures.flights[0], crowns=((west, -0.2), (east, -0.2)))
        survey.site.structures = replace(structures, flights=(first,))
        # From half a metre east to a fifth of one west, for each of the 10 metres.
        moved = (shown() - before) / CELLS.step * CELLS.metres * CELLS.shrink
        assert moved.min() == pytest.approx(-7, abs=0.6)

    def test_without_lidar_they_lie_where_the_model_has_them(self, survey, land):
        leaning = np.concatenate([p.x for _, p in Trees(survey, land).tiles(16)])
        survey.site.structures = replace(survey.site.structures, lidar=None)
        upright = np.concatenate([p.x for _, p in Trees(survey, land).tiles(16)])
        east_m = (leaning - upright) / CELLS.step * CELLS.metres * CELLS.shrink
        assert east_m.max() == pytest.approx(5, abs=0.6)

    def test_a_dish_in_the_lidar_is_none(self, survey, land):
        middle = _square(400, 400, 200).centroid
        # As wide as the wood from corner to corner, and in a year without a photo.
        spot = Stood(2000, middle.x, middle.y, 300 * CELLS.metres, 30)
        survey.site.structures = replace(survey.site.structures, stood=(spot,))
        assert not dict(Trees(survey, land).tiles(16))

    def test_end_where_the_photo_does(self, survey, land):
        middle, _ = _square(400, 400, 200).centroid.coords[0]
        shown, _ = survey.site.on_map(middle, 0)
        survey.site.depth[:, int((shown - PHOTO.bounds[0]) / PHOTO.step) :] = 0
        parts = [part for _, part in Trees(survey, land).tiles(16)]
        # Their crowns lean 5 m to the east, over the edge.
        most = shown + 7 / CELLS.metres / CELLS.shrink * CELLS.step + PHOTO.step
        assert shown - 3 * PHOTO.step < max(part.x.max() for part in parts) < most

    def test_what_is_too_tall_for_a_tree_is_none(self, survey, land):
        survey.heights[survey.heights > 0] = 30
        assert not dict(Trees(survey, land).tiles(16))
        survey.most_tree_m = np.inf
        assert dict(Trees(survey, land).tiles(16))


class TestPhotoPlaces:
    def test_packs_the_tile_and_its_neighbours(self):
        tile = Box.of_tiles(16, 36168, 22356, 36168, 22356)
        west, south, east, north = tile.bounds
        lon = np.array([west, east, west - (east - west)])
        lat = np.array([north, south, south - (north - south)])
        places = tiles.photo_places(tile, lon, lat)
        assert np.allclose(places, [(1 / 3, 1 / 3), (2 / 3, 2 / 3), (0, 1)])

    def test_a_place_on_a_cap_is_in_its_tile_there(self):
        x, y = map(float, NorthCap(0, 0, 0, 1, 1).place(*KIRUNA))
        column, row = tiles.tile_of(NorthCap(14, 0, 0, 1, 1), 16, x, y)
        tile = NorthCap.of_tiles(16, column, row, column, row)
        left, bottom, right, top = tile.bounds
        assert left < x < right and bottom < y < top
        places = tiles.photo_places(tile, np.array([left, x]), np.array([top, y]))
        assert np.allclose(places[0], 1 / 3)
        share = (x - left) / (right - left), (top - y) / (top - bottom)
        assert np.allclose(places[1] * 3 - 1, share)

    def test_refuses_what_reaches_further(self):
        tile = Box.of_tiles(16, 36168, 22356, 36168, 22356)
        with pytest.raises(ValueError, match="reaches past its neighbour"):
            tiles.photo_places(tile, np.array([0.0]), np.array([0.0]))


class TestStandingOn:
    """Which tiles are written, and what is on them."""

    WEST, SOUTH, _, NORTH = MAPPED.bounds
    TILE = MAPPED.at(16).step * 1024

    def _thing(self, column: float, height: float, picture=False) -> Thing:
        """In a tile of level 16, counted from the corner of one of level 14."""
        thing = Thing((self.WEST + column * self.TILE, self.NORTH - 1e-5), 9, height)
        if picture:
            none = np.zeros((0, 3))
            image = Image.new("RGB", (4, 4))
            thing.painted.append(Painted(none, none, none, none, image))
        return thing

    def _levels(self, things: list[Thing], grown=(), placed=()) -> dict[int, list[int]]:
        """How many things each tile of a level has."""
        out = {}
        for (level, _, _), found in sorted(
            tiles.standing_on(MAPPED, things, grown, placed).items()
        ):
            out.setdefault(level, []).append(len(found))
        return out

    def test_a_tile_with_all_of_its_ground_has_none_under_it(self):
        assert self._levels([self._thing(0.5, 40), self._thing(1.5, 40)]) == {13: [2]}
        assert self._levels([self._thing(0.5, 40), self._thing(1.5, 15)]) == {
            13: [1],
            14: [2],
        }

    def test_a_model_has_a_tile_at_every_level_though_it_stands_alone(self):
        tile = tiles.tile_of(MAPPED, 16, *self._thing(0.5, 0).place)
        placed = [(16, *tile)]
        assert self._levels([], placed=placed) == {13: [0], 14: [0], 15: [0], 16: [0]}

    def test_a_tile_whose_parent_lacks_a_thing_stays_with_those_beside_it(self):
        assert self._levels([self._thing(0.5, 40), self._thing(2.5, 3)]) == {
            13: [1],
            14: [1],
            15: [1, 1],
        }

    @pytest.mark.parametrize(
        ("column", "grown", "placed"),
        [(0.5, {16: [1, 1]}, {16: [1, 1]}), (2.5, {16: [0]}, {15: [2, 0], 16: [0]})],
    )
    def test_trees_and_models_keep_what_is_under_them(self, column, grown, placed):
        things = [self._thing(0.5, 40), self._thing(1.5, 40)]
        spot = {(16, *tiles.tile_of(MAPPED, 16, *self._thing(column, 1).place))}
        above = {13: [2], 14: [2], 15: [2]}
        assert self._levels(things, grown=spot) == above | grown
        assert self._levels(things, placed=spot) == above | placed

    def test_a_picture_of_a_wall_goes_to_where_it_is_sharp(self):
        assert self._levels([self._thing(0.5, 40, picture=True)]) == {
            13: [1],
            14: [1],
            15: [1],
        }


class TestParents:
    def test_every_tile_has_those_above_it_and_boxes_hold_boxes(self):
        fine = {"triangles": 5, "box": [0.04, 0, 0, 10, 10, 10.01], "bytes": 9}
        coarse = {"triangles": 2, "box": [-3, 0, 0, 2, 2, 2], "bytes": 4}
        found = tiles.with_parents({"16/8/12": fine, "15/4/6": coarse})
        assert set(found) == {"16/8/12", "15/4/6", "14/2/3", "13/1/1"}
        assert found["16/8/12"]["box"] == [0, 0, 0, 10, 10, 10.1]
        assert found["15/4/6"]["box"] == [-3, 0, 0, 10, 10, 10.1]
        assert found["13/1/1"] == {
            "triangles": 0,
            "box": [-3, 0, 0, 10, 10, 10.1],
            "bytes": 0,
        }


def _read(path: Path) -> dict:
    content = path.read_bytes()
    (length,) = struct.unpack("<I", content[12:16])
    return json.loads(content[20 : 20 + length])


class TestCut:
    @pytest.fixture
    def survey(self, tmp_path) -> _Survey:
        # A hall and a hut, far apart, and a wood.
        rows = [
            _row(_square(200, 200, 100), height=40),
            _row(_square(700, 700, 8), height=3),
        ]
        model = Model("launcher.glb", -80.66, 28.59, 10, 0, 2)
        survey = _Survey(rows, models=(model,))
        survey.heights[600:680, 100:180] = 9
        survey.site.store = Store(tmp_path / "work")
        survey.site.store.folder.mkdir()
        survey.site.store.keep("depth", survey.site.depth)
        return survey

    @pytest.fixture
    def packed(self, monkeypatch) -> list[dict]:
        """The models that the packer got. It copies the files."""
        got = []

        def copy(raw: Path, out: Path, models: list[dict]) -> dict[str, dict]:
            got.extend(models)
            found = {}
            for path in raw.rglob("*.glb"):
                name = path.relative_to(raw)
                (out / name).parent.mkdir(parents=True, exist_ok=True)
                content = path.read_bytes()
                (out / name).write_bytes(content)
                found[str(name.with_suffix(""))] = {
                    "triangles": 1,
                    "box": [0, 0, 0, 1, 1, 1],
                    "bytes": len(content),
                }
            return found

        monkeypatch.setattr(pack, "pack", copy)
        return got

    def test_a_coarse_level_has_the_large_things_alone(self, survey, packed, tmp_path):
        out = tmp_path / "out"
        block = tiles.cut(survey.site, out)
        site = json.loads((out / "site.json").read_text())
        files = {str(p.relative_to(out).with_suffix("")) for p in out.rglob("*.glb")}
        assert set(site) == {"lat", "lon", "top", "error", "tiles"}
        assert files == {name for name, t in site["tiles"].items() if t["triangles"]}
        assert block["tiles"] == len(files)
        assert site["top"] == 13 and site["error"]["16"] == 0
        # The hall, the wood and the hut are in three tiles, under one that the
        # wood makes coarser, and the model stands alone.
        assert {name for name in files if name.startswith("16/")} == {
            "16/36168/22356",
            "16/36168/22357",
            "16/36168/22358",
            "16/36169/22357",
        }
        meshes = {
            level: {
                mesh["name"]
                for path in (out / str(level)).rglob("*.glb")
                for mesh in _read(path)["meshes"]
            }
            for level in (13, 16)
        }
        assert meshes == {13: {"photo", "walls"}, 16: {"photo", "walls", "trees"}}

    def test_a_model_is_placed_on_its_tile(self, survey, packed, tmp_path):
        tiles.cut(survey.site, tmp_path / "out")
        (model,) = packed
        matrix = np.array(model["matrix"]).reshape(4, 4).T
        # Its x axis to the north, its y axis up.
        assert np.allclose(matrix[:3, 0], (0, 0, -2))
        assert np.allclose(matrix[:3, 1], (0, 2, 0))
        assert np.linalg.det(matrix[:3, :3]) == pytest.approx(8)
        assert model["tile"][0] == 16

    def test_a_house_on_a_join_is_drawn_once(self, survey, packed, tmp_path):
        """The block to the east has the west half of the house in its window."""
        site = survey.site
        site.buildings[0]["geometry"] = _square(200, 2010, 100)
        east = _Survey(site.buildings)
        east.site, east.block = site, (BLOCK[0] + 1, BLOCK[1])
        west, _, _, _ = CELLS.bounds
        join = west + 2048 * CELLS.step
        middles = np.array([row["geometry"].centroid.x for row in site.buildings])
        survey.own, east.own = middles < join, middles >= join
        east.box = Box(15, CELLS.x1 - 8, CELLS.y0, CELLS.x1 + 2048, CELLS.y1)
        site.window = {BLOCK: survey, east.block: east}.__getitem__
        site.mapped = {BLOCK, east.block}
        tiles.cut(site, tmp_path / "out")
        (hut,), (hall,) = (
            tiles._kept(site, "things", block) for block in (BLOCK, east.block)
        )
        assert hut.height == 3 and hall.height == 40
        whole = site.terrain.flat(site.buildings[0]["geometry"]).bounds
        assert np.ptp(hall.draped[0].points[:, 0]) == pytest.approx(
            whole[2] - whole[0], rel=0.01
        )

    def test_a_model_past_the_site_is_an_error(self, survey, packed, tmp_path):
        model = Model("launcher.glb", -70, 28.59, 10, 0, 2)
        survey.site.structures = replace(survey.site.structures, models=(model,))
        with pytest.raises(ValueError, match="past the site"):
            tiles.cut(survey.site, tmp_path / "out")

    def test_goes_on_after_a_stop(self, survey, packed, tmp_path, monkeypatch):
        with monkeypatch.context() as patch:
            patch.setattr(tiles, "_joined_tiles", lambda *_: 1 / 0)
            with pytest.raises(ZeroDivisionError):
                tiles.cut(survey.site, tmp_path / "out")
        assert not (tmp_path / "out" / "site.json").exists()
        survey.site.each = None
        # As a kill in the middle of a copy leaves it.
        half = tmp_path / "out" / "16" / "1" / "1.glb"
        half.parent.mkdir(parents=True)
        half.touch()
        assert tiles.cut(survey.site, tmp_path / "out")["tiles"]
        assert not half.exists()

    def test_the_version_is_that_of_the_bytes(self, survey, packed, tmp_path):
        first = tiles.cut(survey.site, tmp_path / "a")
        assert tiles.cut(survey.site, tmp_path / "b") == first
        path = next((tmp_path / "b").rglob("*.glb"))
        path.write_bytes(path.read_bytes()[:-1] + b"x")
        assert tiles.cut(survey.site, tmp_path / "b")["version"] != first["version"]


class TestPack:
    def test_says_that_node_is_missing(self, monkeypatch):
        monkeypatch.setattr("shutil.which", lambda _: None)
        with pytest.raises(RuntimeError, match="install Node"):
            pack.check()


class TestCredits:
    FLIGHTS = flight(2025), flight(2017)

    @pytest.fixture
    def files_of(self, monkeypatch) -> Callable[..., StructureFiles]:
        return partial(self._files, monkeypatch)

    def _files(
        self,
        monkeypatch,
        *datasets: str,
        licence: str | None = "ODbL-1.0",
        cloud: str = "cloud",
    ) -> StructureFiles:
        row = _row(
            shapely.Point(0, 0),
            sources=[{"dataset": name, "license": licence} for name in datasets],
        )
        settings = Structures(
            cloud,
            (AREA,),
            MAPPED,
            self.FLIGHTS,
            models=(Model("Tower/a.glb", 0, 0, 0, 0, 1),),
        )
        monkeypatch.setattr(StructureFiles, "outlines", lambda _self, _kind: [row])
        return StructureFiles(settings, Path())

    @staticmethod
    def _site(photo: Photo, others: Photo | None = None) -> ImagerySite:
        return ImagerySite("cape", "Cape", ((0, 0),), photo, others=others)

    def test_names_every_work(self, files_of):
        photo = _naip(2025, 16, 0.3, ("Q2",))
        files = files_of("OpenStreetMap", "Microsoft ML Buildings")
        credits = structure_credits(files, self._site(photo))
        assert all(
            set(work) == {"organisation", "source", "license", "attribution"}
            for work in credits
        )
        assert [work["organisation"] for work in credits] == [
            "OpenStreetMap",
            "Overture Maps Foundation",
            "USGS",
            "USDA",
            "NASA",
        ]
        assert "Microsoft ML Buildings" in credits[1]["attribution"]
        assert "NAIP 2017 and 2025." in credits[3]["attribution"]
        assert credits[4]["attribution"] == "Tower: NASA 3D Resources."
        own = Model("Green Bank Telescope.glb", 0, 0, 0, 0, 1)
        settings = replace(files.structures, models=(own, own))
        files = replace(files, structures=settings)
        *_, usda, print_ = structure_credits(files, self._site(photo))
        assert usda["organisation"] == "USDA"
        assert (print_["organisation"], print_["license"]) == ("somnbody", "CC BY 4.0")
        # The frontend knows the photo's own work by it.
        assert credits[3]["source"] == photo.source

    @pytest.mark.parametrize("licence", ["ODbL-1.0", None])
    def test_a_source_has_the_licence_of_the_outlines(self, files_of, licence):
        photo = _naip(2025, 16, 0.3, ("Q2",))
        files = files_of("OpenStreetMap", "Other", licence=licence)
        credits = structure_credits(files, self._site(photo))
        assert [work["license"] for work in credits[:2]] == ["ODbL 1.0", "ODbL 1.0"]

    def test_names_no_other_source_where_there_is_none(self, files_of):
        photo = _naip(2025, 16, 0.3, ("Q2",))
        credits = structure_credits(files_of("OpenStreetMap"), self._site(photo))
        assert "Overture Maps Foundation" not in [w["organisation"] for w in credits]

    def test_the_photo_names_what_made_its_buildings_upright(self, files_of):
        photo = _naip(2025, 16, 0.3, ("Q2",))
        line = photo_attribution(files_of("OpenStreetMap"), self._site(photo))
        for work in ("NAIP 2017 and 2025", "© OpenStreetMap", "USGS"):
            assert work in line

    @pytest.mark.parametrize(
        ("cloud", "owner"),
        [
            ("NZ23_Hawkes", "NIWA"),
            ("NZ16_Canterbury", "Environment Canterbury"),
            ("NZ24_Auckland2", "Auckland Council"),
            ("NZ21_South", "Environment Southland"),
        ],
    )
    def test_names_the_owner_of_a_lidar_that_is_not_of_the_usgs(
        self, files_of, cloud, owner
    ):
        site = self._site(_naip(2025, 16, 0.3, ("Q2",)))
        files = files_of("OpenStreetMap", cloud=cloud)
        works = structure_credits(files, site)
        named = {work["organisation"]: work["attribution"] for work in works}
        assert "this work has been derived is owned by" in named[owner]
        assert "USGS" not in named
        assert f"lidar of {owner} (CC BY 4.0), edited" in photo_attribution(files, site)

    def test_knows_a_cloud_of_any_year_by_its_name(self, files_of):
        files = files_of("OpenStreetMap", cloud="swisssurface3d-2022")
        works = structure_credits(files, self._site(_swissimage(2023, 0.1, ("Q3",))))
        lines = [w["attribution"] for w in works if w["organisation"] == "swisstopo"]
        assert len(lines) == 2
        assert all("©swisstopo" in line for line in lines)

    def test_names_which_ahn_its_heights_are_of(self, files_of):
        files = files_of("OpenStreetMap", cloud="AHN6-2025")
        works = structure_credits(files, self._site(_ortho_hr(2025, ("Q1",))))
        (line,) = [w["attribution"] for w in works if w["organisation"] == "AHN"]
        assert "Actueel Hoogtebestand Nederland, AHN6" in line

    def test_a_photo_of_another_collection_has_its_own_years(self, files_of):
        photo = replace(_NGS_2026, year=2025, attribution="NGS, 2025.")
        site = self._site(photo, _naip(2017, 16, 1, ("Q4",)))
        credits = structure_credits(files_of("OpenStreetMap"), site)
        lines = {work["organisation"]: work["attribution"] for work in credits}
        assert "2025" in lines["NOAA"] and "2017" not in lines["NOAA"]
        assert lines["USDA"].endswith("NAIP 2017.")
