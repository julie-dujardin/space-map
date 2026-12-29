import io
import warnings

import httpx
import laspy
import numpy as np
import pytest
from pyproj import CRS
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile

from space_map_data.launch_imagery import aerial, sites, squares
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import lidar

IRBENE = Box.over(14, 21.854, 57.558, 21.8541, 57.5581)
HOST = "https://s3.storage.pub.lvdc.gov.lv/lgia-opendata"


def _photo(*bands: int) -> bytes:
    """One of 2.5 km that does not say its place, with some ``bands`` around Irbene
    alone."""
    values = np.ones((3, 250, 250), np.uint8)
    values[:, 90:110, 150:170] = np.array(bands)[:, None, None]
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with memory.open(
            driver="GTiff", width=250, height=250, count=3, dtype="uint8"
        ) as file:
            file.write(values)
        return memory.read()


def _bucket(contents: dict[str, bytes]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=contents[str(request.url).split("#")[0]])

    agent = {"User-Agent": "agent"}
    return httpx.Client(transport=httpx.MockTransport(answer), headers=agent)


@pytest.mark.parametrize(
    ("sheet", "corner"),
    [
        ("4143-25_1", (370_000, 380_000)),
        ("4143-25_4", (372_500, 382_500)),
        ("4143-25-24", (373_000, 381_000)),
        ("2424-11-55", (679_000, 129_000)),
    ],
)
def test_the_place_is_in_the_number_of_a_sheet(sheet, corner):
    assert squares._corner(sheet) == corner


def test_a_photo_gets_its_place(tmp_path, monkeypatch):
    monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
    folder = f"{HOST}/ortofoto_rgb_v6"
    link = f"{folder}/4143/4143-25_1.tif"
    contents = {
        f"{folder}/LGIA_OpenData_Ortofoto_rgb_v6_saites.txt": f"{link}\r\n".encode(),
        link: _photo(50, 60, 70),
        link.replace("rgb", "cir"): _photo(200, 50, 60),
    }
    contents |= {
        photo.replace(".tif", ".tfw"): b"10\r\n0\r\n0\r\n-10\r\n370005\r\n382495"
        for photo in (link, link.replace("rgb", "cir"))
    }
    with _bucket(contents) as client:
        read = aerial.reader(sites._lgia(2016, ("Q2",)), client, IRBENE)
        colour, infrared = read(IRBENE)
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
    assert (infrared == np.array([60, 200])[:, None, None]).all()


def test_a_cloud_gets_its_projection():
    header = laspy.LasHeader(version="1.2", point_format=1)
    header.scales = np.full(3, 0.01)
    cloud = laspy.LasData(header)
    cloud.x, cloud.y, cloud.z = [371_600.0], [381_000.0], [12]
    content = io.BytesIO()
    cloud.write(content)
    link = f"{HOST}/las/4143/4143-25-22.las"
    listing = f"{HOST}/las/LGIA_OpenData_las_saites.txt"
    lon, lat = 21.854, 57.5535
    ground = Box.over(20, lon, lat, lon, lat).grown(4)
    contents = {listing: f"{link}\n".encode(), link: content.getvalue()}
    with _bucket(contents) as client:
        listed = lidar.listing(client, "lgia_las", [ground], np.array([], object))
        assert listed["nodes"] == ["371_381"]
        laz = lidar.fetch(client, "lgia_las", listed, "371_381")
    with laspy.open(io.BytesIO(laz)) as file:
        assert file.header.parse_crs() == CRS("EPSG:3059")
        assert file.header.are_points_compressed
