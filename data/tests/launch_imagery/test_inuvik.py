import json

import httpx
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.cap import NorthCap
from space_map_data.launch_imagery.structures import lidar

STATION = NorthCap.around([(-133.5505, 68.3195)], 1, 14)
NAME = r"\\host\photos\IBL_AirPhoto_Inuvik145.tif"


def _photo(*bands: int) -> bytes:
    """One that is wider than the block."""
    west, south, east, north = transform_bounds(
        STATION.crs, "EPSG:3155", *STATION.bounds
    )
    place = from_bounds(west - 50, south - 50, east + 50, north + 50, 99, 99)
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=99,
            height=99,
            count=3,
            dtype="uint8",
            crs="EPSG:3155",
            transform=place,
        ) as file:
            file.write(np.full((3, 99, 99), np.array(bands)[:, None, None], "uint8"))
        return memory.read()


def _service(features: list[dict]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        asked, what = request.url.params, request.url.path.rpartition("/")[2]
        if what == "query":
            assert "Year = 2021" in asked["where"]
            return httpx.Response(200, json={"features": features})
        if what == "download":
            files = [{"id": NAME}, {"id": f"{NAME}.aux.xml"}]
            return httpx.Response(200, content=json.dumps({"rasterFiles": files}))
        assert (asked["id"], asked["rasterId"]) == (NAME, "7")
        return httpx.Response(200, content=_photo(50, 60, 70))

    agent = {"User-Agent": "agent"}
    return httpx.Client(transport=httpx.MockTransport(answer), headers=agent)


def test_the_photo_is_read_from_its_files(tmp_path, monkeypatch):
    monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
    west, south, east, north = STATION.edges
    ring = [[west, south], [west, north], [east, north], [east, south], [west, south]]
    near = {"attributes": {"OBJECTID": 7}, "geometry": {"rings": [ring]}}
    with _service([near]) as client:
        read = aerial.reader(sites._gnwt(2021, ("Q3",)), client, STATION)
        (colour,) = read(STATION)
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()


def test_a_year_without_files_is_an_error():
    with _service([]) as client, pytest.raises(DownloadError):
        aerial.reader(sites._gnwt(2021, ("Q3",)), client, STATION)


def test_the_lidar_has_a_file_for_each_kilometre():
    ground = NorthCap.around([(-133.5505, 68.3195)], 1, 20)
    prefix = "pointclouds_nuagespoints/NWT/Inuvik_UTM8_2021/"
    page = f"<Key>{prefix}559000_7579000_merge.copc.laz</Key>"
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=page))
    )
    with client:
        nothing = np.array([], object)
        listed = lidar.listing(client, "Inuvik_UTM8_2021", [ground], nothing)
    assert listed["nodes"] == ["559000_7579000_merge"]
