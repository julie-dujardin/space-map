import io
import json
import math
from collections.abc import Iterator
from dataclasses import replace

import httpx
import laspy
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import shapely
from pyproj import CRS, Transformer

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.squares import CLOUDS, Product
from space_map_data.launch_imagery.structures import fetch, lidar, outlines
from space_map_data.launch_imagery.structures import files as structures_files
from space_map_data.launch_imagery.structures.config import (
    CAPE_CANAVERAL,
    Stood,
    Tower,
    WaterTower,
    _dishes,
    _in_other_years,
    _vlba_dish,
)
from space_map_data.launch_imagery.structures.files import StructureFiles

AREA = Box.of_tiles(14, 9042, 5589, 9042, 5589)
BLOCKS = [(9042, 5589)]
GROUND = Box.of_tiles(12, 36168 >> 4, 22358 >> 4, 36168 >> 4, 22358 >> 4)


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


class TestFetched:
    def test_asks_again_while_the_host_is_busy(self, monkeypatch):
        monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
        answers = [httpx.Response(503), httpx.Response(200, content=b"all")]
        with _client(lambda _: answers.pop(0)) as client:
            assert fetch.fetched(client, "https://host/file") == b"all"

    @pytest.mark.parametrize("asked", ["7", "86400"])
    def test_waits_as_asked_up_to_a_limit_and_not_after_the_last(
        self, monkeypatch, asked
    ):
        waits = []
        monkeypatch.setattr(fetch.time, "sleep", waits.append)
        busy = httpx.Response(429, headers={"Retry-After": asked})
        with _client(lambda _: busy) as client, pytest.raises(DownloadError):
            fetch.fetched(client, "https://host/file")
        wait = min(int(asked), fetch._LONGEST)
        assert [pause for pause in waits if pause] == [wait] * (fetch._ATTEMPTS - 1)

    def test_refuses_a_whole_file_in_place_of_a_part(self):
        with (
            _client(lambda _: httpx.Response(200, content=b"whole")) as client,
            pytest.raises(DownloadError),
        ):
            fetch.fetched(client, "https://host/file", (0, 2))


class TestOutlines:
    @pytest.fixture
    def rows(self) -> bytes:
        """A file of many groups, of which one row is on the ground."""
        west, south, _, _ = GROUND.bounds
        places = [(west - 5 + i * 0.5 + 0.01, south + 0.01) for i in range(20)]
        table = pa.table(
            {
                "id": [str(i) for i in range(20)],
                "geometry": [shapely.Point(x, y).buffer(0.001).wkb for x, y in places],
                "bbox": [
                    {"xmin": x, "xmax": x + 0.001, "ymin": y, "ymax": y + 0.001}
                    for x, y in places
                ],
                "pad": [bytes(np.random.default_rng(i).bytes(9000)) for i in range(20)],
            }
        )
        sink = io.BytesIO()
        pq.write_table(table, sink, row_group_size=2)
        return sink.getvalue()

    def test_reads_only_the_groups_of_the_ground_from_the_newest_release(
        self, rows, tmp_path
    ):
        west, south, east, north = GROUND.bounds
        near = {"xmin": west, "ymin": south, "xmax": east, "ymax": north}
        far = {"xmin": 0.0, "ymin": 0.0, "xmax": 1.0, "ymax": 1.0}

        def part(kind: str, bbox: dict, host: str) -> dict:
            asset = {"href": f"https://{host}/{kind}", "file:size": len(rows)}
            return {"collection": kind, "bbox": bbox, "assets": {"aws": asset}}

        index = io.BytesIO()
        # No part of a building is near.
        kinds = [kind for kind in outlines.KINDS if kind != "building_part"]
        parts = [part(kind, near, "near") for kind in kinds]
        parts += [part("building", far, "far"), part("building_part", far, "near")]
        pq.write_table(pa.Table.from_pylist(parts), index)
        sent = []

        def answer(request: httpx.Request) -> httpx.Response:
            if "amazonaws" in request.url.host:
                names = ("2026-09-23.0", "2026-10-21.10", "2026-10-21.2")
                listing = "".join(f"<Prefix>release/{n}/</Prefix>" for n in names)
                return httpx.Response(200, text=f"<Prefix>release/</Prefix>{listing}")
            if "stac" in request.url.host:
                assert "/2026-10-21.10/" in request.url.path
                return httpx.Response(200, content=index.getvalue())
            assert request.url.host == "near"
            first, last = request.headers["Range"].removeprefix("bytes=").split("-")
            sent.append(int(last) + 1 - int(first))
            return httpx.Response(206, content=rows[int(first) : int(last) + 1])

        with _client(answer) as client:
            found = outlines.fetch(client, GROUND)
        assert sum(sent) < len(rows)
        assert len(pq.read_table(io.BytesIO(found["building_part"]))) <= 1
        path = tmp_path / "building.parquet"
        path.write_bytes(found["building"])
        assert pq.read_schema(path).metadata[b"release"] == b"2026-10-21.10"
        (row,) = outlines.read(path)
        assert row["id"] == "10"
        assert row["geometry"].geom_type == "Polygon"


def _none(_client: httpx.Client, _bounds: object) -> Iterator[str]:
    return iter(())


def _cloud(
    path, points: list[tuple[float, float, float, int]], crs: str | None = None
) -> None:
    """Points of longitude, latitude, height and class. A file that names no
    ``crs`` is in web Mercator."""
    lon, lat, height, kind = map(np.array, zip(*points, strict=True))
    header = laspy.LasHeader(version="1.4", point_format=6)
    header.scales = np.full(3, 0.01)
    cloud = laspy.LasData(header)
    if crs:
        cloud.header.add_crs(CRS(crs))
    to_metres = Transformer.from_crs("EPSG:4326", crs or "EPSG:3857", always_xy=True)
    cloud.x, cloud.y = to_metres.transform(lon, lat)
    cloud.z, cloud.classification = height, kind
    cloud.write(path)


class TestLidar:
    def test_walks_the_pages_of_the_hierarchy_over_the_ground(self):
        side = 20037508.0
        pages = {
            "0-0-0-0": {"0-0-0-0": 5, "1-0-1-0": -1, "1-1-1-0": 7},
            # The area is in the north-west quarter of the map.
            "1-0-1-0": {"1-0-1-0": 3, "2-1-2-0": 0},
        }

        def answer(request: httpx.Request) -> httpx.Response:
            name = request.url.path.rpartition("/")[2].removesuffix(".json")
            if name == "ept":
                low, high = [-side] * 3, [side] * 3
                return httpx.Response(200, json={"bounds": low + high})
            return httpx.Response(200, json=pages[name])

        with _client(answer) as client:
            listed = lidar.listing(client, "cloud", [AREA], np.array([], object))
        assert listed["nodes"] == ["0-0-0-0", "1-0-1-0"]
        assert lidar.nodes_over(listed, AREA) == listed["nodes"]
        assert lidar.nodes_over(listed, Box.of_tiles(1, 3, 1, 3, 1)) == ["0-0-0-0"]

    def test_a_cloud_in_sheets_has_those_on_the_ground_that_are_there(self):
        ground = Box.over(14, 177.861, -39.263, 177.869, -39.260)
        name = "CL2_BJ42_2023_1000_2150"
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.params["prefix"])
            keys = "".join(
                f"<Key>NZ23_Hawkes/{key}.la{kind}</Key>"
                for key in (name, "CL2_BJ42_2023_1000_2101")
                for kind in "xz"
            )
            return httpx.Response(200, text=keys)

        with _client(answer) as client:
            nothing = np.array([], object)
            listed = lidar.listing(client, "NZ23_Hawkes", [ground], nothing)
        assert "NZ23_Hawkes/CL2_BJ42_2023_1000_21" in asked
        assert listed["nodes"] == [name]
        assert lidar.nodes_over(listed, ground) == [name]
        assert not lidar.nodes_over(listed, AREA)
        file = _client(lambda asked: httpx.Response(200, text=asked.url.path))
        content = lidar.fetch(file, "NZ23_Hawkes", listed, name)
        assert content.endswith(f"/NZ23_Hawkes/{name}.laz".encode())

    def test_the_smallest_nodes_are_for_buildings_alone(self):
        west, south, east, north = AREA.bounds
        to_metres = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)
        x, y = to_metres.transform((west + east) / 2, (south + north) / 2)
        house = shapely.Point(west + 0.8 * (east - west), (south + north) / 2)

        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("ept.json"):
                bounds = [x - 150, y - 150, 0, x + 150, y + 150, 300]
                return httpx.Response(200, json={"bounds": bounds})
            corners = [(i, j) for i in (0, 1) for j in (0, 1)]
            nodes = ["0-0-0-0", *(f"1-{i}-{j}-0" for i, j in corners)]
            nodes += [
                f"2-{2 * i + k}-{2 * j + n}-0" for i, j in corners for k, n in corners
            ]
            return httpx.Response(200, json=dict.fromkeys(nodes, 1))

        def listed(*built: shapely.Geometry) -> set[str]:
            with _client(answer) as client:
                shapes = np.array(built, object)
                return set(lidar.listing(client, "cloud", [AREA], shapes)["nodes"])

        assert {node[0] for node in listed()} == {"0", "1"}
        near = shapely.Point((west + east) / 2, (south + north) / 2)
        assert {node[0] for node in listed(near)} == {"0", "1", "2"}
        assert {node[0] for node in listed(house)} == {"0", "1"}

    def test_no_points_over_the_ground_is_an_error(self):
        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("ept.json"):
                return httpx.Response(200, json={"bounds": [0, 0, 0, 9, 9, 9]})
            return httpx.Response(200, json={"0-0-0-0": 1})

        with _client(answer) as client, pytest.raises(DownloadError):
            lidar.listing(client, "cloud", [AREA], np.array([], object))

    @pytest.mark.parametrize("crs", [None, "EPSG:32617+5703"])
    def test_heights_are_over_the_ground_and_without_noise(self, tmp_path, crs):
        x0, y0 = AREA.at(15).x0, AREA.at(15).y0
        box = Box(15, x0, y0, x0 + 40, y0 + 40)
        west, _, _, north = box.bounds
        points = []
        for row in range(40):
            for column in range(40):
                place = (
                    west + (column + 0.5) * box.step,
                    north - (row + 0.5) * box.step,
                )
                roof = 10 <= row < 20 and 10 <= column < 20
                points.append((*place, 15.0 if roof else 5.0, 6 if roof else 2))
                if row == column == 30:
                    points += [(*place, 900.0, kind) for kind in (7, 18, 23)]
        _cloud(tmp_path / "a.laz", points, crs)
        top, low = lidar.cells([tmp_path / "a.laz"], box)
        heights = lidar.heights(top, lidar.ground(low))
        assert heights[14, 14] == pytest.approx(10, abs=0.05)
        assert np.abs(heights[25:]).max() < 0.05

    @pytest.mark.parametrize(
        ("dataset", "on_ground"),
        [("USGS_LPC_MD_VA_Sandy_NCR_2014_LAS_2015", [2, 18]), ("cloud", [2])],
    )
    def test_18_is_ground_where_a_cloud_has_overlaps_apart(
        self, tmp_path, dataset, on_ground
    ):
        box = Box.over(16, -76.827, 39.0217, -76.827, 39.0217).grown(20)
        path = tmp_path / f"lidar-{dataset}" / "a.laz"
        path.parent.mkdir()
        kinds = 1, 2, 7, 17, 18, 23
        _cloud(path, [(-76.827, 39.0217, float(kind), kind) for kind in kinds])
        ((_, _, height, ground),) = lidar.points([path], box)
        assert height[ground].tolist() == on_ground
        assert height[~ground].tolist() == [1, 17]

    @pytest.mark.parametrize("crs", [None, "EPSG:2056", "EPSG:3301"])
    def test_a_box_has_its_points_up_to_the_edges(self, tmp_path, crs):
        lon, lat = (26.46, 58.266) if crs == "EPSG:3301" else (7.465, 46.877)
        box = Box.over(16, lon, lat, lon, lat).grown(200)
        west, south, east, north = box.bounds
        random = np.random.default_rng(0)
        places = random.uniform(-0.02, 1.02, (20_000, 2)) * (east - west, north - south)
        places += west, south
        _cloud(tmp_path / "a.laz", [(*place, 1.0, 2) for place in places], crs)
        ((x, y, _, _),) = lidar.points([tmp_path / "a.laz"], box)
        inside = (places > (west, south)) & (places < (east, north))
        # A point can round over an edge.
        assert abs(len(x) - inside.all(1).sum()) <= 1
        assert np.ptp(x) == pytest.approx(east - west, rel=1e-3)
        assert np.ptp(y) == pytest.approx(north - south, rel=1e-3)

    @pytest.mark.parametrize("bare", [False, True])
    def test_a_product_says_what_its_files_do_not(self, tmp_path, monkeypatch, bare):
        """The projection, and the classes of the ground and of noise."""
        crs = "EPSG:4083"
        product = Product(crs, "", _none, bare=bare, ground=(20,), noise=(1,))
        monkeypatch.setitem(CLOUDS, "own-2023-X", product)
        box = Box.over(16, -17.885, 28.757, -17.884, 28.758)
        west, south, east, north = box.bounds
        place = (west + east) / 2, (south + north) / 2
        path = tmp_path / "lidar-own-2023-X" / "a.LAZ"
        path.parent.mkdir()
        _cloud(
            path, [(*place, z, kind) for z, kind in ((1, 20), (2, 2), (900, 1))], crs
        )
        with laspy.open(path) as file:
            cloud = file.read()
        # A bare file can name a wrong one.
        cloud.header.vlrs.clear()
        if bare:
            cloud.header.add_crs(CRS("EPSG:4326"))
        cloud.write(path)
        ((lon, lat, height, ground),) = lidar.points([path], box)
        assert np.allclose((lon, lat), np.array(place)[:, None], atol=1e-6)
        assert height.tolist() == [1, 2] and ground.tolist() == [True, False]

    def test_the_overlap_of_two_strips_is_a_top_and_no_ground(self, tmp_path):
        box = Box(15, AREA.at(15).x0, AREA.at(15).y0, AREA.at(15).x1, AREA.at(15).y1)
        west, _, _, north = box.bounds
        place = west + 0.5 * box.step, north - 0.5 * box.step
        _cloud(tmp_path / "a.laz", [(*place, 5.0, 2), (*place, 15.0, 12)])
        top, low = lidar.cells([tmp_path / "a.laz"], box)
        assert top[0, 0] == pytest.approx(15) and low[0, 0] == pytest.approx(5)

    def test_ground_without_points_has_no_height(self):
        box = Box(15, 0, 0, 40, 40)
        top, low = lidar.cells([], box)
        assert not lidar.heights(top, lidar.ground(low)).any()


def test_an_older_cloud_is_for_the_ground_that_the_new_one_lacks():
    cells, older = np.full((2, 1, 200), np.nan), np.ones((2, 1, 200))
    assert (lidar.patched(cells, older) == 1).all()
    cells[:, :, :100] = 5
    # A hole in the survey, not an end of it.
    cells[:, :, 40:50] = np.nan
    found = lidar.patched(cells, older)
    assert np.isnan(found[:, :, 40:50]).all()
    assert np.isnan(found[:, :, 100 + lidar._GAP - 2]).all()
    assert (found[:, :, 100 + lidar._GAP :] == 1).all()


def test_a_height_of_the_photo_is_before_that_of_the_map(tmp_path, monkeypatch):
    rows = [
        {"id": name, "height": height, "geometry": shapely.Point(-80.6, 28.6)}
        for name, height in (("frame", 116.0), ("other", 7.0))
    ]
    monkeypatch.setattr(outlines, "read", lambda _path: rows)
    structures = replace(CAPE_CANAVERAL, towers=(), heights=(("frame", 20),))
    found = StructureFiles(structures, tmp_path).outlines("building")
    assert [row["height"] for row in found] == [20, 7]


def test_an_outline_goes_to_where_the_building_is(tmp_path, monkeypatch):
    rows = [
        {"id": name, "height": 7.0, "geometry": shapely.box(-75.48, 38, -75.47, 38.01)}
        for name in ("off", "other")
    ]
    monkeypatch.setattr(outlines, "read", lambda _path: rows)
    structures = replace(CAPE_CANAVERAL, towers=(), moved=(("off", 30, -40),))
    off, other = StructureFiles(structures, tmp_path).outlines("building")
    assert other == rows[1]
    metres = Transformer.from_crs("EPSG:4326", "EPSG:32618", always_xy=True)
    ends = [
        metres.transform(*row["geometry"].centroid.coords[0]) for row in (off, other)
    ]
    assert math.dist(*ends) == pytest.approx(50, rel=0.01)
    assert off["geometry"].centroid.x > other["geometry"].centroid.x
    assert off["geometry"].centroid.y < other["geometry"].centroid.y


def test_an_outline_can_have_other_corners(tmp_path, monkeypatch):
    rows = [
        {"id": name, "height": 7.0, "geometry": shapely.box(-75.48, 38, -75.47, 38.01)}
        for name in ("box", "other")
    ]
    monkeypatch.setattr(outlines, "read", lambda _path: rows)
    corners = ((-75.48, 38), (-75.47, 38), (-75.47, 38.02))
    structures = replace(CAPE_CANAVERAL, towers=(), traced=(("box", corners),))
    box, other = StructureFiles(structures, tmp_path).outlines("building")
    assert other == rows[1]
    assert box == rows[0] | {"geometry": shapely.Polygon(corners)}


def test_the_roofs_beside_a_dome_stay_a_building(tmp_path, monkeypatch):
    # A hall of 40 by 20 m with a dome of 24 m on its west end.
    north, east = 1 / 111320, 1 / 111320 / math.cos(math.radians(38))
    hall = shapely.box(-75, 38, -75 + 40 * east, 38 + 20 * north)
    rows = [{"id": "hall", "height": 7.0, "names": None, "geometry": hall}]
    monkeypatch.setattr(outlines, "read", lambda _path: rows)
    structures = replace(
        CAPE_CANAVERAL, towers=(), moved=(("hall", -12, 0, 24),), annexed=("hall",)
    )
    dome, rest = StructureFiles(structures, tmp_path).outlines("building")
    assert outlines.domed(dome) and not outlines.domed(rest)
    assert rest["geometry"].intersection(dome["geometry"]).area < 1e-15
    # The slivers past the dome go.
    assert rest["geometry"].geom_type == "Polygon"
    assert rest["geometry"].area == pytest.approx(20 * 20 * north * east, rel=0.1)


def test_a_dome_that_the_map_lacks_is_a_round_outline(tmp_path, monkeypatch):
    monkeypatch.setattr(outlines, "read", lambda _path: [])
    structures = replace(
        CAPE_CANAVERAL, towers=(), unmapped_domes=(("North dome", -80.6, 28.6, 12),)
    )
    (dome,) = StructureFiles(structures, tmp_path).outlines("building")
    assert outlines.domed(dome) and dome["id"] == "North dome"
    assert dome["geometry"].centroid.coords[0] == pytest.approx((-80.6, 28.6))
    west, south, east, north = dome["geometry"].bounds
    assert (north - south) * 111320 == pytest.approx(12, rel=0.01)
    assert (east - west) * 111320 * 0.878 == pytest.approx(12, rel=0.01)


def test_a_building_that_the_map_lacks_has_its_corners(tmp_path, monkeypatch):
    monkeypatch.setattr(outlines, "read", lambda _path: [])
    corners = ((-80.6, 28.6), (-80.599, 28.6), (-80.6, 28.601))
    structures = replace(
        CAPE_CANAVERAL, towers=(), unmapped_buildings=(("Shed", corners),)
    )
    (shed,) = StructureFiles(structures, tmp_path).outlines("building")
    assert shed["id"] == "Shed" and not shed["height"] and not outlines.domed(shed)
    assert shed["geometry"].equals(shapely.Polygon(corners))


def test_a_tower_that_the_map_lacks_is_an_outline(tmp_path, monkeypatch):
    monkeypatch.setattr(outlines, "read", lambda _path: [])
    tower = Tower("Mast", height=90, foot=(-80.6, 28.6, 10))
    without, files = (
        StructureFiles(replace(CAPE_CANAVERAL, towers=towers), tmp_path)
        for towers in ((), (tower,))
    )
    (row,) = files.outlines("building")
    assert tower.has(row) and row["height"] == 90
    west, south, east, north = row["geometry"].bounds
    assert (north - south) * 111320 == pytest.approx(10)
    assert (east - west) * 111320 == pytest.approx(10 / 0.878, rel=1e-3)
    assert files.outlines("infrastructure") == []
    # The lidar around it is asked for too.
    path = files._outline("building")
    path.parent.mkdir()
    path.touch()
    assert files._asked(LIDAR, BLOCKS) != without._asked(LIDAR, BLOCKS)


def test_only_a_list_with_small_nodes_is_for_the_shapes(tmp_path, monkeypatch):
    monkeypatch.setattr(outlines, "read", lambda _path: [])
    domes = (("Dome", -80.6, 28.6, 10),)
    without, files = (
        StructureFiles(replace(CAPE_CANAVERAL, unmapped_domes=found), tmp_path)
        for found in ((), domes)
    )
    assert files._asked(LIDAR, BLOCKS) != without._asked(LIDAR, BLOCKS)
    assert files._asked("bev_als", BLOCKS) == without._asked("bev_als", BLOCKS)


LIDAR = str(CAPE_CANAVERAL.lidar)


class TestStructureFiles:
    @pytest.fixture
    def files(self, tmp_path, monkeypatch) -> StructureFiles:
        """Every file there but empty."""
        structures = replace(CAPE_CANAVERAL, area=(AREA,), mapped=GROUND)
        files = StructureFiles(structures, tmp_path)
        paths = [files._outline(kind) for kind in outlines.KINDS]
        paths += [files.model(model.file) for model in structures.models]
        paths += map(files.seams, structures.flights)
        paths += [files._node(LIDAR, node) for node in ("0-0-0-0", "1-0-0-0")]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        rows = [{"geometry": shapely.box(*AREA.bounds).centroid.buffer(1e-4)}]
        for name in ("outlines", "_rows"):
            monkeypatch.setattr(StructureFiles, name, lambda _self, _kind: rows)
        listed = {"bounds": [0] * 6, "nodes": ["0-0-0-0", "1-0-0-0"]}
        asked = files._asked(LIDAR, BLOCKS)
        files._list(LIDAR).write_text(json.dumps(listed | asked))
        monkeypatch.setattr(structures_files, "HEIGHTS", tmp_path / "heights.tif")
        structures_files.HEIGHTS.touch()
        return files

    def test_is_complete_when_every_file_is_there(self, files):
        assert files.complete(BLOCKS)
        assert len(files.all()) == 12

    def test_needs_the_heights_of_the_ground(self, files):
        structures_files.HEIGHTS.unlink()
        assert not files.complete(BLOCKS)

    def test_other_ground_does_not_reuse_the_outlines(self, files):
        other = replace(files.structures, mapped=Box.of_tiles(12, 0, 0, 0, 0))
        assert not replace(files, structures=other).complete(BLOCKS)

    def test_fetches_only_the_seams_that_are_missing(self, files):
        first, *_ = files.structures.flights
        files.seams(first).unlink()
        assert not files.complete(BLOCKS)
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.path)
            return httpx.Response(200, json={"features": [{}]})

        with _client(answer) as client:
            files.download(client, BLOCKS, force=False)
        assert files.complete(BLOCKS) and files.seams(first).stat().st_size
        assert len(asked) == 1 and first.seams.service in asked[0]

    def test_other_blocks_need_another_list(self, files):
        assert not files.complete([*BLOCKS, (9043, 5589)])

    def test_other_outlines_need_another_list(self, files, monkeypatch):
        rows = [{"geometry": shapely.box(0, 0, 1, 1)}]
        monkeypatch.setattr(StructureFiles, "_rows", lambda _self, _kind: rows)
        assert not files.complete(BLOCKS)

    def test_only_blocks_near_a_building_are_built(self, files, monkeypatch):
        """The house is 230 m from the block to the east: the longest shadow of
        the Cape is as long."""
        west, south, east, north = AREA.bounds
        house = shapely.Point(east - 230 * (east - west) / 1075, (south + north) / 2)
        rows = [{"geometry": house.buffer(1e-5)}]
        monkeypatch.setattr(StructureFiles, "outlines", lambda _self, _kind: rows)
        blocks = [(x, y) for y in (5588, 5589, 5590) for x in (9041, 9042, 9043)]
        assert files.built(blocks) == [(9042, 5589), (9043, 5589)]
        spot = Stood(2025, east - 5e-4, north - 5e-4, 25, 28)
        settings = replace(files.structures, stood=(spot,))
        beside = replace(files, structures=settings).built(blocks)
        assert set(beside) == {(x, y) for x in (9042, 9043) for y in (5588, 5589)}

    def test_only_what_can_reach_a_block_stands_there(self, files, monkeypatch):
        west, south, east, north = AREA.bounds
        side, middle = east - west, (south + north) / 2
        rows = [
            {
                "id": str(share),
                "geometry": shapely.Point(east + share * side, middle).buffer(1e-5),
            }
            for share in (0.1, 0.9)
        ]
        towers = (
            WaterTower("0.1", 88),
            WaterTower("0.9", 88),
            WaterTower("Unmapped", 80, place=(east, middle)),
        )
        files = replace(
            files, structures=replace(files.structures, water_towers=towers)
        )
        monkeypatch.setattr(StructureFiles, "_rows", lambda _self, _kind: [*rows])
        mapped, tower, unmapped = files.standing({(9042, 5589)})
        assert mapped == rows[0]
        assert unmapped["id"] == "Unmapped" and unmapped["height"] == 80
        assert tower["id"] == "0.1" and tower["height"] == 88

    def test_a_missing_node_or_list_is_seen(self, files):
        files._node(LIDAR, "1-0-0-0").unlink()
        assert not files.complete(BLOCKS)
        files._node(LIDAR, "1-0-0-0").touch()
        files._list(LIDAR).unlink()
        assert not files.complete(BLOCKS)

    @pytest.mark.parametrize("force", [False, True])
    def test_what_a_person_saves_is_never_fetched(self, files, monkeypatch, force):
        structures = replace(
            files.structures, lidar="own-2023", saved=("a.laz", "b.LAZ"), models=()
        )
        files = replace(files, structures=structures)
        paths = [files._node("own-2023", name) for name in ("a.laz", "b.LAZ")]
        paths[0].parent.mkdir()
        paths[0].write_bytes(b"saved")

        def answer(request: httpx.Request) -> httpx.Response:
            assert "own" not in str(request.url)
            return httpx.Response(200, json={"features": [{}]})

        monkeypatch.setattr(outlines, "fetch", lambda *_: {})
        monkeypatch.setattr(lidar, "listing", None)
        monkeypatch.setattr(lidar, "fetch", None)
        with _client(answer) as client:
            assert not files.complete(BLOCKS)
            with pytest.raises(DownloadError, match="only a person can save .*/b.LAZ$"):
                files.download(client, BLOCKS, force=force)
            paths[1].write_bytes(b"too")
            files.download(client, BLOCKS, force=force)
        assert files.complete(BLOCKS)
        assert [path.read_bytes() for path in paths] == [b"saved", b"too"]
        assert not files._list("own-2023").exists()
        assert {*paths} < {*files.all()}

    def test_a_stopped_download_leaves_no_file(self, files):
        files._node(LIDAR, "0-0-0-0").unlink()

        def answer(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("cut")

        with _client(answer) as client, pytest.MonkeyPatch.context() as patch:
            patch.setattr(fetch.time, "sleep", lambda _: None)
            with pytest.raises(DownloadError):
                files.download(client, BLOCKS, force=False)
        assert files._missing_nodes(LIDAR, BLOCKS) == ["0-0-0-0"]


def test_a_smaller_dish_stands_on_a_foot_up_to_its_mount():
    made = _dishes("Here", 2021, 2022, (((21.0, 67.8), 17, 12, 90, 45),) * 2)
    assert [name for name, *_ in made.feet] == ["Here, foot 1", "Here, foot 2"]
    foot, dish = made.cones[0], made.models[0]
    assert foot.building == "Here, foot 1"
    # The hinge of NASA's is half its width over its foot.
    assert foot.height == dish.raised == 12 - 17 / 2
    assert dish.scale == 0.5
    assert dish.height is None
    assert {stood.year for stood in made.stood} == {2021, 2022}


def test_a_dish_of_the_vlba_stands_as_in_each_photo_with_the_lidar_in_none():
    made = _vlba_dish((-108.1, 34.3), {2024: (90, 60), 2020: (0, 0)})
    (dish,) = made.models
    assert (dish.heading, dish.tip) == (90, 60)
    assert {spot.year for spot in made.stood} == {2024, 2020, 0}
    # Tipped to the east, it lies there from its axis.
    assert all(spot.lon > dish.lon for spot in made.stood if spot.year == 2024)


def test_the_dishes_stand_another_way_in_each_other_photo():
    dishes = ((21.0, 67.8), 17, 12, 90, 45), ((21.1, 67.8), 10, 8, 0, 0)
    made = _in_other_years(dishes, {2020: ((270, 60), (0, 0)), 2018: ((90, 60),) * 2})
    first = [spot for spot in made if abs(spot.lon - 21.0) < 0.01]
    assert all(spot.lon < 21.0 for spot in first if spot.year == 2020)
    assert all(spot.lon > 21.0 for spot in first if spot.year == 2018)
    with pytest.raises(ValueError):
        _in_other_years(dishes, {2020: ((0, 0),)})
