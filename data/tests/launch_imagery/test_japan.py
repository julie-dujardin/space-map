"""What the sites without lidar need: outlines of the GSI, trees of a model of
their heights, and buildings as high as they look."""

import json
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import rasterio
import shapely
from rasterio.transform import from_origin

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.launch_imagery import build, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.store import Store
from space_map_data.launch_imagery.structures import canopy, gsi, outlines
from space_map_data.launch_imagery.structures import files as structure_files
from space_map_data.launch_imagery.structures import survey as structure_survey
from space_map_data.launch_imagery.structures.config import (
    TANEGASHIMA,
    UCHINOURA,
    Flight,
)
from space_map_data.launch_imagery.structures.credits import (
    photo_attribution,
    structure_credits,
)
from space_map_data.launch_imagery.structures.files import StructureFiles
from space_map_data.launch_imagery.structures.site import Site
from space_map_data.launch_imagery.structures.survey import Survey

AREA = Box.of_tiles(14, 28305, 5424, 28305, 5424)
SMALL = replace(TANEGASHIMA, mapped=AREA, towers=(), bare=(), heights=(), by_eye=())
TILE = 56611, 27024


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes([*out, value])


def _field(number: int, value: int | bytes) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _numbers(*values: int) -> bytes:
    return b"".join(map(_varint, values))


def _tile(*squares: tuple[int, int, int, int]) -> bytes:
    """A vector tile with squares: west, north and side in 4096ths, and code."""
    codes = sorted({code for *_, code in squares})
    features = b""
    for west, north, side, code in squares:
        # Steps are zigzag: 2n to the east and south, 2n - 1 back.
        ring = 9, 2 * west, 2 * north, 26
        ring += 2 * side, 0, 0, 2 * side, 2 * side - 1, 0, 15
        features += _field(
            2, _field(2, _numbers(0, codes.index(code))) + _field(4, _numbers(*ring))
        )
    layer = _field(1, b"building") + features + _field(3, b"ftCode")
    layer += b"".join(_field(4, _field(4, code)) for code in codes)
    other = _field(1, b"road")
    return _field(3, other) + _field(3, layer + _field(5, 4096))


def _row(name: str, *bounds: float, **extra) -> dict:
    return {
        "id": name,
        "geometry": shapely.box(*bounds),
        "names": None,
        "height": None,
        "num_floors": None,
        "sources": [],
    } | extra


class TestGsi:
    def test_reads_the_buildings_of_a_tile(self):
        tile = _tile((1024, 1024, 512, 3101), (0, 0, 100, 3102))
        found = dict(gsi.buildings(tile, *TILE))
        assert set(found) == {3101, 3102}
        west, south, east, north = found[3101].bounds
        assert [gsi._tile(west, north), gsi._tile(east, south)] == [
            pytest.approx((TILE[0] + 0.25, TILE[1] + 0.25)),
            pytest.approx((TILE[0] + 0.375, TILE[1] + 0.375)),
        ]

    def test_a_building_that_tiles_cut_is_whole_and_the_sea_has_none(self, monkeypatch):
        monkeypatch.setattr(gsi, "_PACE", 0)
        x, y = TILE
        tiles = {
            f"{x}/{y}": _tile((3996, 500, 100, 3102)),
            f"{x + 1}/{y}": _tile((0, 500, 100, 3102)),
        }

        def answer(request: httpx.Request) -> httpx.Response:
            name = request.url.path.removesuffix(".pbf").split("/", 4)[-1]
            content = tiles.get(name)
            return httpx.Response(200 if content else 404, content=content or b"")

        (west, north), (east, south) = gsi._place(x, y), gsi._place(x + 2, y + 1)
        level = AREA.level
        with httpx.Client(transport=httpx.MockTransport(answer)) as client:
            content = gsi.fetch(client, Box.over(level, west, south, east, north))
        (row,) = gsi.read(content)
        assert row["num_floors"] == 3 and row["id"].startswith("gsi-130.9")
        west, _, east, _ = row["geometry"].bounds
        assert east - west == pytest.approx(200 / 4096 * 360 / 65536, rel=0.01)

    def test_a_shed_without_walls_is_none(self):
        shape = json.loads(shapely.to_geojson(shapely.box(0, 0, 1, 1)))
        features = [
            {"geometry": shape, "properties": {"code": code}}
            for code in (3101, 3111, 3112)
        ]
        assert len(gsi.read(json.dumps({"features": features}).encode())) == 1

    def test_a_neighbour_that_touches_what_is_mapped_is_another_building(self):
        rows = [_row("a", 0, 0, 2, 2)]
        own = [_row("gsi-a", 0, 0, 1, 2), _row("gsi-b", 1.9, 0, 4, 2)]
        assert [row["id"] for row in gsi.merged(rows, own)] == ["a", "gsi-b"]

    def test_adds_only_what_the_map_lacks_and_the_floors_it_does_not_know(self):
        rows = [_row("a", 0, 0, 2, 2), _row("b", 5, 5, 6, 6, num_floors=7)]
        rows.append(_row("c", 8, 8, 9, 9))
        own = [
            _row("gsi-a", 0, 0, 2, 1.5, num_floors=3),
            _row("gsi-b", 5, 5, 6, 6, num_floors=3),
            _row("gsi-c", 8, 8, 8.4, 9, num_floors=3),
            _row("gsi-d", 20, 20, 21, 21),
        ]
        found = {row["id"]: row["num_floors"] for row in gsi.merged(rows, own)}
        assert found == {"a": 3, "b": 7, "c": None, "gsi-d": None}


class TestCanopy:
    def test_names_the_files_of_a_place(self):
        assert canopy.files_over(TANEGASHIMA.mapped) == ["1321310302"]
        assert canopy.files_over(UCHINOURA.mapped) == ["1321310120"]

    @pytest.fixture
    def trees(self, tmp_path) -> Path:
        """A square wood in the west."""
        x, y = canopy.transform_bounds("EPSG:4326", "EPSG:3857", *AREA.bounds)[::3]
        heights = np.zeros((1200, 1400), np.uint8)
        heights[200:500, 200:500] = 12
        path = tmp_path / "trees.tif"
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            width=1400,
            height=1200,
            count=1,
            dtype="uint8",
            crs="EPSG:3857",
            transform=from_origin(x, y, 1.2, 1.2),
        ) as file:
            file.write(heights, 1)
        return path

    def test_has_the_trees_over_a_flat_ground(self, trees):
        top, low = canopy.cells([trees], AREA.at(15), (0, 0))
        assert not low.any() and set(np.unique(top[450:800, 450:800])) == {12}
        assert not top[:, 1100:].any()

    def test_puts_trees_that_lie_off_the_photo_back(self, trees):
        """The file has them 20 m too far west and 30 m too far north."""
        box = AREA.at(15)
        first, moved = (
            np.argwhere(canopy.cells([trees], box, off)[0] > 6).mean(0)
            for off in ((0, 0), (-20, 30))
        )
        south, east = (moved - first) * box.metres * (1, box.shrink)
        assert (east, south) == pytest.approx((20, 30), abs=1)


class TestFiles:
    PART = _row("part", 0, 0, 1, 1, building_id="hall", **{"class": "x"})

    @pytest.fixture
    def files(self, tmp_path, monkeypatch) -> StructureFiles:
        """A site whose map has a hall with a part, and a hut."""
        rows = {
            "building": [_row("hall", 0, 0, 2, 2), _row("hut", 5, 5, 6, 6, height=4)],
            "building_part": [self.PART, self.PART | {"building_id": "other"}],
        }
        monkeypatch.setattr(outlines, "read", lambda path: rows[path.stem])
        monkeypatch.setattr(structure_files, "HEIGHTS", tmp_path)
        files = StructureFiles(replace(SMALL, parts=("hall",)), tmp_path)
        own = shapely.to_geojson(shapely.box(8, 8, 9, 9))
        feature = {"geometry": json.loads(own), "properties": {"code": 3101}}
        for path in (*map(files._outline, outlines.KINDS), *files._gsi, *files.canopy):
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"features": [feature]}))
        return files

    def test_a_building_is_drawn_as_its_parts(self, files):
        found = [row["id"] for row in files.outlines("building")]
        assert found == ["hut", "part", "gsi-8.500000-8.500000"]

    def test_heights_read_by_eye_are_before_those_of_the_map(self, files):
        heights = (("hut", 5), ("part", 81))
        structures = replace(files.structures, by_eye=heights)
        rows = replace(files, structures=structures).outlines("building")
        assert [row["height"] for row in rows] == [5, 81, None]

    def test_needs_the_outlines_of_the_gsi_and_the_trees(self, files):
        assert files.complete([])
        assert {*files._gsi, *files.canopy} < {*files.all()}
        for path in (*files._gsi, *files.canopy):
            content = path.read_bytes()
            path.unlink()
            assert not files.complete([])
            path.write_bytes(content)

    def test_fetches_only_what_is_missing(self, files, monkeypatch):
        asked = []

        def fetch(*args: object) -> bytes:
            asked.append(args[0])
            return b"trees"

        monkeypatch.setattr(canopy, "fetch", fetch)
        (path,) = files.canopy
        path.unlink()
        with httpx.Client(headers={"User-Agent": "test"}) as client:
            files.download(client, [], force=False)
        assert asked == ["test"] and path.read_bytes() == b"trees"


class TestWithoutLidar:
    """The heights of buildings that only the photo has."""

    @staticmethod
    def _site(lidar: str | None) -> Site:
        structures = replace(SMALL, lidar=lidar, by_eye=(("a", 9),))
        site = Site.__new__(Site)
        rows = [_row(name, 0, 0, 1, 1) for name in "abc"]
        site.__dict__.update(
            {
                "sources": SimpleNamespace(
                    structures=SimpleNamespace(structures=structures)
                ),
                "buildings": rows,
                "raised": np.array([9, 6, -1.0]),
                "empty": np.array([False, False, True]),
                "found": {
                    2025: SimpleNamespace(
                        sure=np.array([True, False, False]), gone=np.zeros(3, bool)
                    )
                },
                "_evidence": lambda _name: np.array([9, 6, 0.0]),
            }
        )
        return site

    def test_the_photo_changes_only_where_the_lean_is_sure(self):
        site = self._site(None)
        assert site.righted.tolist() == [9, 0, -1]
        assert site.shaded.tolist() == [False, True, False]

    def test_one_with_a_height_by_eye_is_not_empty(self):
        site = self._site(None)
        del site.__dict__["empty"]
        site.__dict__["found"] = {
            2025: SimpleNamespace(gone=np.array([True, True, False]))
        }
        site.__dict__["_evidence"] = lambda _name: np.zeros(3)
        assert site.empty.tolist() == [False, True, True]

    def test_with_lidar_every_building_is_put_upright(self):
        site = self._site("cloud")
        assert site.righted.tolist() == [9, 6, -1]
        assert not site.shaded.any()

    @pytest.mark.parametrize(("lidar", "over"), [(None, 0), ("cloud", 12)])
    def test_a_tree_of_the_model_on_a_building_is_none(self, monkeypatch, lidar, over):
        monkeypatch.setattr(structure_survey, "block_box", lambda *_: AREA)
        box = AREA
        cells = np.stack([np.full(box.shape, 12.0), np.zeros(box.shape)])
        owner = np.full(box.shape, -1)
        owner[100:200, 100:200] = 0
        survey = Survey.__new__(Survey)
        survey.__dict__.update(
            {
                "box": box,
                "owner": owner,
                "store": SimpleNamespace(made=lambda _name, make: make()),
                "_surveyed": lambda: [((0, 0), box)],
                "site": SimpleNamespace(
                    structures=replace(SMALL, lidar=lidar), cells=lambda _block: cells
                ),
            }
        )
        heights = survey.heights
        assert heights[150, 150] == pytest.approx(over)
        assert heights[400, 400] == pytest.approx(12)


class TestCredits:
    @pytest.fixture
    def files(self, tmp_path, monkeypatch) -> StructureFiles:
        row = _row("a", 0, 0, 1, 1)
        row["sources"] = [{"dataset": "OpenStreetMap", "license": "ODbL-1.0"}]
        monkeypatch.setattr(StructureFiles, "outlines", lambda _self, _kind: [row])
        return StructureFiles(TANEGASHIMA, tmp_path)

    SITE = ImagerySite("t", "T", ((130.97, 30.4),), sites._gsi(2025, ("Q3",)))

    def test_names_the_gsi_and_the_model_of_the_trees_but_no_lidar(self, files):
        credits = structure_credits(files, self.SITE)
        assert [(work["organisation"], work["license"]) for work in credits] == [
            ("OpenStreetMap contributors", "ODbL 1.0"),
            ("GSI", "PDL 1.0"),
            ("Meta and World Resources Institute", "CC BY 4.0"),
            ("GSI", "PDL 1.0"),
        ]
        assert "aerial photos of 2018 and 2025" in credits[-1]["attribution"]

    def test_the_photo_says_whose_outlines_put_its_buildings_upright(self, files):
        line = photo_attribution(files, self.SITE)
        assert "vector tiles of the GSI" in line and "lidar" not in line
        assert "Meta and the World Resources Institute (CC BY 4.0)" in line


def test_a_building_across_the_edge_of_the_photo_has_the_colour_there(tmp_path):
    photo = AREA.at(10)
    store = Store(tmp_path)
    colours = np.full((*photo.shape, 3), 51, np.float16)
    colours[:, :2] = 102
    for quarter in QUARTERS:
        store.keep(f"joined-{quarter}", colours)
    sources = SimpleNamespace(blocks=SimpleNamespace(box=photo))
    site = Site(sources, store)  # ty: ignore[invalid-argument-type]
    west, south, _, north = photo.bounds
    lat = np.array([south + 5 * photo.degrees, north - 5 * photo.degrees])
    for start, end, colour in ((-3, 2, 0.4), (-9, -4, 0.4), (4, 8, 0.2)):
        lon = west + np.array([start, end]) * photo.degrees
        assert site.colour(lon, lat) == pytest.approx([colour] * 3)


def test_what_only_japan_has_is_signed_only_there():
    said = asdict(TANEGASHIMA, dict_factory=build._said)
    assert said["gsi"] and said["parts"] and said["by_eye"]
    other = replace(TANEGASHIMA, gsi=False, parts=(), by_eye=())
    assert not {"gsi", "parts", "by_eye", "canopy_off"} & set(
        asdict(other, dict_factory=build._said)
    )
    assert "shadows" not in asdict(
        Flight(2025, day="2025-10-10"), dict_factory=build._said
    )
