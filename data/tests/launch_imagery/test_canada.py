import io
import json

import httpx
import laspy
import numpy as np
import pytest
import rasterio
from PIL import Image
from pyproj import CRS, Transformer
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.squares import CLOUDS
from space_map_data.launch_imagery.structures import credits, fetch, lidar, rasters

DUNLAP = Box.over(14, -79.42271, 43.86299, -79.4227, 43.863)
MEGANTIC = Box.over(14, -71.15271, 45.45579, -71.1527, 45.4558)
NOTHING = np.array([], object)


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


def _file(number: int, west: float, south: float, east: float, north: float) -> dict:
    ring = [[west, south], [west, north], [east, north], [east, south], [west, south]]
    return {"attributes": {"OBJECTID": number}, "geometry": {"rings": [ring]}}


class TestOntario:
    PHOTO = sites._ontario("SCOOP2023", 2023, 0.16, ("Q2",))

    def test_shows_the_files_of_the_project_on_a_tile(self):
        """A photo with none of its files in the east, and one far away."""
        west, south, east, north = DUNLAP.bounds
        files = _file(7, west, south, east, north), _file(8, -70, 40, -69, 41)

        def answer(request: httpx.Request) -> httpx.Response:
            asked = request.url.params
            assert "Service_2023to2027/ImageServer" in request.url.path
            if request.url.path.endswith("query"):
                assert asked["where"].startswith("Project = 'SCOOP2023' AND")
                assert asked["spatialRel"]
                return httpx.Response(200, json={"features": files})
            assert json.loads(asked["mosaicRule"])["lockRasterIds"] == [7]
            assert [*map(float, asked["bbox"].split(","))] == [*DUNLAP.bounds]
            width, height = map(int, asked["size"].split(","))
            bands = np.zeros((4, height, width), np.uint8)
            bands[..., : width // 2] = np.array([10, 20, 0, 40])[:, None, None]
            with MemoryFile() as memory:
                with memory.open(
                    driver="GTiff", width=width, height=height, count=4, dtype="uint8"
                ) as file:
                    file.write(bands)
                return httpx.Response(200, content=memory.read())

        with _client(answer) as client:
            read = aerial.reader(self.PHOTO, client, DUNLAP)
            colour, infrared = read(DUNLAP)
            nothing = read(MEGANTIC)
        assert colour.shape == (4, *DUNLAP.at(16).shape)
        half = colour.shape[2] // 2
        assert (colour[..., :half] == np.array([10, 20, 0, 1])[:, None, None]).all()
        assert not colour[..., half:].any()
        assert infrared.shape == (2, *DUNLAP.at(15).shape)
        assert infrared.dtype == np.uint8
        assert infrared[:, 0, 0].tolist() == [20, 40]
        assert [band.shape[1:] for band in nothing] == [
            MEGANTIC.at(16).shape,
            MEGANTIC.at(15).shape,
        ]
        assert not any(band.any() for band in nothing)

    @pytest.mark.parametrize(
        "page",
        [
            {"features": []},
            {"error": {"code": 400}},
            {"features": [_file(1, 0, 0, 1, 1)], "exceededTransferLimit": True},
        ],
    )
    def test_no_list_of_the_files_is_an_error(self, page):
        client = _client(lambda _: httpx.Response(200, json=page))
        with client, pytest.raises(DownloadError):
            aerial.reader(self.PHOTO, client, DUNLAP)


def test_a_gap_between_two_files_has_the_mean_of_its_sides():
    bands = np.zeros((4, 8, 12), np.uint8)
    bands[:, :, :4], bands[:, :, 5:9] = 10, 20
    assert (aerial._joined(bands)[:, :, 4] == 15).all()
    assert (bands[:, :, 3] == 10).all()
    assert not bands[:, :, 9:].any()


def test_the_photo_of_the_estrie_is_the_layer_of_its_year():
    def answer(request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        assert request.url.host == "servicesmatriciels.mern.gouv.qc.ca"
        assert asked["LAYERS"] == "Orthomosaique_2023_2023_Partenariat_Estrie_20cm_RVB"
        file = io.BytesIO()
        size = int(asked["WIDTH"]), int(asked["HEIGHT"])
        Image.new("RGBA", size, (9, 8, 7, 255)).save(file, "png")
        return httpx.Response(200, content=file.getvalue())

    tile = Box.of_tiles(14, *MEGANTIC.tiles())
    with _client(answer) as client:
        (colour,) = aerial.reader(sites._ESTRIE_2023, client, tile)(tile)
    assert (colour == np.array([9, 8, 7, 1])[:, None, None]).all()


class TestClouds:
    def test_asks_for_the_next_page_of_a_project(self):
        ((east, north),) = CLOUDS["GTA_2023"].squares(DUNLAP.at(20))
        name = "ON_TRCA2023_20230511_NAD83CSRS_UTMZ17_1km_E{}0_N{}0"
        names = [name.format(east + step, north) for step in (0, 50)]

        def answer(request: httpx.Request) -> httpx.Response:
            asked = request.url.params
            assert asked["prefix"] == "pointclouds_nuagespoints/TRCA/GTA_2023/"
            last = asked.get("continuation-token") == "a+/="
            key = f"<Key>{asked['prefix']}{names[not last]}_CLASS.copc.laz</Key>"
            more = "<NextContinuationToken>a+/=</NextContinuationToken>"
            return httpx.Response(200, text=key if last else key + more)

        with _client(answer) as client:
            listed = lidar.listing(client, "GTA_2023", [DUNLAP.at(20)], NOTHING)
        assert listed["nodes"] == names[:1]
        assert listed["links"][names[0]].endswith(f"{names[0]}_CLASS.copc.laz")
        assert lidar.nodes_over(listed, DUNLAP) == names[:1]

    def test_the_forest_inventory_has_the_year_in_a_name(self):
        ground = Box.over(14, -78.0732, 45.9555, -78.0731, 45.9556)
        names = [f"1kmZ17726050930{year}L" for year in (2019, 2028)]
        page = {
            "features": [
                {"attributes": {"Download_LAZ": f"https://host/{name}.copc.laz"}}
                for name in names
            ]
        }
        with _client(lambda _: httpx.Response(200, json=page)) as client:
            listed = lidar.listing(client, "fri_spl-2019", [ground], NOTHING)
        assert listed["nodes"] == names[:1]

    def test_each_project_of_height_models_has_its_file(self):
        ground = Box.over(20, -123.418, 48.5198, -123.41799, 48.51981)
        with _client(lambda _: httpx.Response(500)) as client:
            listed = lidar.listing(client, "hrdem_VancouverIsland", [ground], NOTHING)
        ((square, link),) = listed["links"].items()
        assert square == "-2034_408"
        assert "/BC-Vancouver_Island_Sunshine_Coast_2018-1m-{}.tif#" in link

    def test_height_models_become_a_cloud(self, tmp_path, monkeypatch):
        """A tower of one metre on a slope that goes up to the east."""
        monkeypatch.setattr(rasters, "GDAL", {})
        ground = Box.over(20, -71.1527, 45.4558, -71.15269, 45.45581)
        with _client(lambda _: httpx.Response(500)) as client:
            client.headers["User-Agent"] = "agent"
            listed = lidar.listing(client, "hrdem_GrandMtl", [ground], NOTHING)
            (square,) = lidar.nodes_over(listed, ground)
            x, y = (int(edge) * 1000 for edge in square.split("_"))
            assert y < 0
            slope = np.tile(np.arange(1200, dtype=np.float32) / 10, (1100, 1))
            slope[:, 300] = -32767
            tower = slope.copy()
            tower[600, 700] += 50
            for model, heights in (("dtm", slope), ("dsm", tower)):
                with rasterio.open(
                    tmp_path / f"{model}.tif",
                    "w",
                    driver="GTiff",
                    width=1200,
                    height=1100,
                    count=1,
                    dtype="float32",
                    nodata=-32767,
                    crs="EPSG:3979",
                    transform=from_origin(x - 100, y + 1050, 1, 1),
                ) as file:
                    file.write(heights, 1)
            opened = rasterio.open
            monkeypatch.setattr(
                rasterio,
                "open",
                lambda path: opened(tmp_path / f"{path.rpartition('-')[2]}"),
            )
            content = lidar.fetch(client, "hrdem_GrandMtl", listed, square)
        path = tmp_path / "cloud.laz"
        path.write_bytes(content)
        cloud = laspy.read(path)
        assert cloud.header.parse_crs() == CRS("EPSG:3979")
        # A column has no heights.
        assert len(cloud.points) == 2 * (1000 * 1000 - 1000)
        places = cloud.xyz
        top = np.argmax(places[:, 2])
        tower_at = x - 100 + 700.5, y + 1050 - 600.5
        assert places[top] == pytest.approx((*tower_at, 120))
        assert cloud.classification[top] != 2
        to_degrees = Transformer.from_crs("EPSG:3979", "EPSG:4326", always_xy=True)
        lon, lat = to_degrees.transform(*tower_at)
        around = Box.over(18, lon, lat, lon, lat).grown(20)
        cells = lidar.cells([path], around)
        heights = lidar.heights(cells[0], lidar.ground(cells[1]))
        assert heights.max() == pytest.approx(50, abs=0.2)


def test_a_slow_host_gets_the_time_it_needs():
    waits = []

    def answer(request: httpx.Request) -> httpx.Response:
        waits.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, content=b"photo")

    with _client(answer) as client:
        assert fetch.fetched(client, "https://host/", wait=180) == b"photo"
        fetch.fetched(client, "https://host/")
    assert waits == [180, 60]


def test_every_cloud_in_squares_has_a_credit():
    assert credits._LIDARS.keys() >= {name.partition("-")[0] for name in CLOUDS}
