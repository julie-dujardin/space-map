"""What the sites in France have of their own: the buildings of the BD TOPO, and the
height models of the LiDAR HD."""

import json
from dataclasses import asdict, replace

import httpx
import laspy
import numpy as np
import pytest
import shapely
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import build, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.squares import LIDAR_HD, LIDAR_HD_REUNION
from space_map_data.launch_imagery.structures import bdtopo, lidar, outlines
from space_map_data.launch_imagery.structures import files as structure_files
from space_map_data.launch_imagery.structures.config import Flight, Structures
from space_map_data.launch_imagery.structures.credits import (
    photo_attribution,
    structure_credits,
)
from space_map_data.launch_imagery.structures.files import StructureFiles

AREA = Box.of_tiles(14, 17014, 4209, 17014, 4209)
CALERN = Structures(
    lidar=None,
    area=None,
    mapped=AREA,
    flights=(Flight(2023, day="2023-07-10"),),
    bdtopo=True,
)


def _building(name: str, west: float, height: float | None = 6.4, **said) -> dict:
    """A building of one degree, whose roof has heights over the sea."""
    ring = [[west + x, y, 1276.6] for x, y in ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))]
    return {
        "type": "Feature",
        "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]},
        "properties": {
            "cleabs": name,
            "etat_de_l_objet": "En service",
            "hauteur": height,
            "nombre_d_etages": 0,
            "date_creation": "2007-05-15T05:31:58.303Z",
            "date_modification": None,
        }
        | said,
    }


def _content(*features: dict) -> bytes:
    return json.dumps({"features": features}).encode()


def _overture(name: str, west: float, dataset: str) -> dict:
    row = outlines.unmapped(name, 9, west + 0.5, 0.5, 1)
    sources = [{"dataset": dataset, "license": None, "property": ""}]
    return row | {"geometry": shapely.box(west, 0, west + 1, 1), "sources": sources}


class TestBuildings:
    def test_asks_for_the_next_page_until_it_has_all(self):
        buildings = [_building(str(number), number) for number in range(5)]

        def answer(request: httpx.Request) -> httpx.Response:
            query = request.url.params
            south, west, north, east, _ = query["BBOX"].split(",")
            assert (float(west), float(south), float(east), float(north)) == AREA.bounds
            assert query["SORTBY"] == "cleabs"
            start = int(query["STARTINDEX"])
            page = {"features": buildings[start : start + 2], "numberMatched": 5}
            return httpx.Response(200, json=page)

        with httpx.Client(transport=httpx.MockTransport(answer)) as client:
            rows = bdtopo.read(bdtopo.fetch(client, AREA))
        assert [row["id"] for row in rows] == ["0", "1", "2", "3", "4"]

    @pytest.mark.parametrize("matched", [0, 3])
    def test_an_answer_without_buildings_is_an_error(self, matched):
        page = {"features": [], "numberMatched": matched}
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=page))
        with httpx.Client(transport=transport) as client, pytest.raises(DownloadError):
            bdtopo.fetch(client, AREA)

    def test_has_the_height_over_the_ground_of_what_stands(self):
        hall, hut = bdtopo.read(
            _content(
                _building("hall", 0),
                _building("hut", 2, None, nombre_d_etages=2),
                _building("plan", 4, etat_de_l_objet="En projet"),
            )
        )
        assert (hall["height"], hall["num_floors"]) == (6.4, None)
        assert (hut["height"], hut["num_floors"]) == (None, 2)
        assert hall["geometry"].geom_type == "Polygon" and not hall["geometry"].has_z
        assert outlines.measured(hall) is None

    def test_is_as_old_as_its_last_change(self):
        changed = _building("a", 0, date_modification="2025-02-07T21:59:15.285Z")
        assert bdtopo.updated(_content(changed, _building("b", 2))) == "2025-02-07"


class TestFiles:
    @pytest.fixture
    def files(self, tmp_path, monkeypatch) -> StructureFiles:
        """A site whose hall is on both maps, and a dome on that of Overture."""
        rows = {
            "building": [
                _overture("osm-hall", 0.1, "OpenStreetMap"),
                _overture("osm-dome", 5, "Microsoft ML Buildings"),
            ]
        }
        monkeypatch.setattr(outlines, "read", lambda path: rows.get(path.stem, []))
        monkeypatch.setattr(structure_files, "HEIGHTS", tmp_path)
        files = StructureFiles(CALERN, tmp_path)
        for path in (*map(files._outline, outlines.KINDS), *files.all()[3:-1]):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(_content(_building("hall", 0)))
        return files

    def test_official_buildings_are_in_place_of_the_others(self, files):
        hall, dome = files.outlines("building")
        assert (hall["id"], hall["height"]) == ("hall", 6.4)
        assert dome["id"] == "osm-dome"
        assert not files.outlines("infrastructure")

    def test_an_official_building_can_be_moved_too(self, files):
        moved = replace(files.structures, moved=(("hall", 30, 0),))
        first, *_ = replace(files, structures=moved).outlines("building")
        assert first["geometry"].bounds[0] == pytest.approx(30 / 111320, rel=1e-3)

    def test_needs_the_official_buildings(self, files):
        assert files.complete([])
        (path,) = files._bdtopo
        assert path in files.all()
        path.unlink()
        assert not files.complete([])

    def test_the_credits_have_the_source_and_its_date(self, files):
        site = ImagerySite("c", "C", ((6.92, 43.75),), sites._bd_ortho(2023, ("Q3",)))
        credits = structure_credits(files, site)
        own = [work for work in credits if work["organisation"] == "IGN France"]
        assert {work["license"] for work in own} == {"Licence Ouverte 2.0"}
        assert ["BD TOPO®, 2007-05-15" in own[0]["attribution"], len(own)] == [True, 2]
        assert "BD ORTHO® 2023" in own[1]["attribution"]
        (overture,) = (w for w in credits if w["organisation"].startswith("Overture"))
        assert "BD TOPO" not in overture["attribution"]
        assert "BD TOPO® of the IGN, 2007-05-15" in photo_attribution(files, site)


def test_a_site_without_the_bd_topo_does_not_say_so():
    said = asdict(replace(CALERN, bdtopo=False), dict_factory=build._said)
    assert "bdtopo" not in said
    assert asdict(CALERN, dict_factory=build._said)["bdtopo"]


def _model(height: float) -> bytes:
    """A picture of a square of the summit, flat but for one pixel without a height."""
    heights = np.full((2000, 2000), height, np.float32)
    heights[0, 1] = -9999
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=2000,
            height=2000,
            count=1,
            dtype="float32",
            nodata=-9999,
            transform=from_origin(465999.75, 6209000.25, 0.5, 0.5),
        ) as file:
            file.write(heights, 1)
        return memory.read()


class TestHeights:
    SUMMIT = Box.over(20, 0.14166, 42.93668, 0.14167, 42.93669)

    @staticmethod
    def _square(corner: str, day: str, **said) -> dict:
        name = f"a_{day}_MNS_O.tif"
        link = f"https://host/{name}?LAYERS=LIDAR-HD_MNS_ELEVATION&FILENAME={name}"
        models = {"url_mns": link, "url_mnt": link.replace("MNS", "MNT")}
        named = {"coordonnees_nw": corner, "date_edition": f"{day}Z"}
        return {"properties": named | models | said}

    def _listed(self, *squares: dict, dataset: str = LIDAR_HD, box: Box = SUMMIT):
        page = {"features": squares, "numberMatched": len(squares)}
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=page))
        with httpx.Client(transport=transport) as client:
            return lidar.listing(client, dataset, [box], np.array([], object))

    def test_a_square_is_named_by_its_other_corner_and_newest_edition(self):
        listed = self._listed(
            self._square("0466-6209", "2024-01-09"),
            self._square("0466-6209", "2025-04-03"),
            self._square("0467-6209", "2025-04-03"),
        )
        assert listed["nodes"] == ["466_6208_2025-04-03"]
        assert "a_2025-04-03_{}_O.tif" in listed["links"]["466_6208_2025-04-03"]
        assert lidar.nodes_over(listed, self.SUMMIT) == listed["nodes"]

    def test_la_reunion_has_a_projection_of_its_own(self):
        makes = Box.over(20, 55.40974, -21.19904, 55.40975, -21.19903)
        square = self._square("0334-7655", "2025-03-13")
        listed = self._listed(square, dataset=LIDAR_HD_REUNION, box=makes)
        assert listed["nodes"] == ["334_7654_2025-03-13"]

    def test_a_square_without_models_is_left_out(self):
        with pytest.raises(DownloadError):
            self._listed(self._square("0466-6209", "2025-04-03", url_mnt=None))

    def test_the_pictures_become_a_cloud(self, tmp_path):
        listed = self._listed(self._square("0466-6209", "2025-04-03"))
        (node,) = listed["nodes"]

        def answer(request: httpx.Request) -> httpx.Response:
            surface = "_MNS_" in request.url.params["LAYERS"]
            assert ("_MNS_" in request.url.params["FILENAME"]) == surface
            return httpx.Response(200, content=_model(2870 if surface else 2860))

        with httpx.Client(transport=httpx.MockTransport(answer)) as client:
            content = lidar.fetch(client, LIDAR_HD, listed, node)
        path = tmp_path / f"{node}.laz"
        path.write_bytes(content)
        cloud = laspy.read(path)
        assert cloud.header.parse_crs() == CRS("EPSG:2154")
        assert len(cloud.points) == 2 * (2000 * 2000 - 1)
        # The points are on the half metres.
        assert cloud.xyz[0] == pytest.approx((466000, 6209000, 2870))
        assert cloud.header.mins == pytest.approx((466000, 6208000.5, 2860))
        around = self.SUMMIT.at(16).grown(20)
        cells = lidar.cells([path], around)
        heights = lidar.heights(cells[0], lidar.ground(cells[1]))
        assert heights == pytest.approx(np.full(around.shape, 10), abs=0.02)

    def test_an_answer_that_is_no_picture_is_an_error(self):
        listed = self._listed(self._square("0466-6209", "2025-04-03"))
        said = httpx.MockTransport(lambda _: httpx.Response(200, text="<Exception/>"))
        with httpx.Client(transport=said) as client, pytest.raises(DownloadError):
            lidar.fetch(client, LIDAR_HD, listed, *listed["nodes"])

    def test_the_credit_has_the_newest_edition(self, tmp_path, monkeypatch):
        monkeypatch.setattr(outlines, "read", lambda _: [])
        surveyed = replace(CALERN, lidar=LIDAR_HD, bdtopo=False)
        files = StructureFiles(surveyed, tmp_path)
        listed = self._listed(self._square("0466-6209", "2025-04-03"))
        files._list(LIDAR_HD).parent.mkdir()
        files._list(LIDAR_HD).write_text(json.dumps(listed))
        site = ImagerySite("c", "C", ((6.92, 43.75),), sites._bd_ortho(2023, ("Q3",)))
        lines = [work["attribution"] for work in structure_credits(files, site)]
        assert "Heights and trees: IGN, LiDAR HD, 2025-04-03. Edited by Space Map." in (
            lines
        )
        line = photo_attribution(files, site)
        assert "lidar of IGN France (Licence Ouverte 2.0, 2025-04-03), edited" in line
