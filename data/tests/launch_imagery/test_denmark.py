import io
import json
import logging
import traceback

import httpx
import laspy
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import credits, fetch, lidar
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles

BRORFELDE = Box.over(14, 11.6639, 55.6245, 11.664, 55.6246)
API = "https://api.datafordeler.dk/FileDownloads"
KEY = "NotARealKey123"
PHOTO, SURFACE, GROUND = "GeoDKO12,5cm", "Overflade", "Terraen"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("DATAFORDELER_API_KEY", KEY)


def _raster(values: np.ndarray, metres: float) -> bytes:
    """One on the square of the observatory, with the same values everywhere."""
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=500,
            height=500,
            count=len(values),
            dtype=values.dtype,
            crs="EPSG:25832",
            transform=from_origin(667_000, 6_168_000, metres, metres),
        ) as file:
            file.write(np.ones((1, 500, 500), values.dtype) * values[:, None, None])
        return memory.read()


class _Agency:
    """Datafordeleren, which lists one file on a page. ``files`` has the name of each
    with its data set and its content."""

    def __init__(self, files: list[tuple[str, str, bytes]]) -> None:
        self.files = files
        self.sent: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        # What the host gets: the URL of a request does not show the key.
        asked = httpx.QueryParams(request.url.raw_path.partition(b"?")[2].decode())
        assert request.url.host == "api.datafordeler.dk"
        if asked.get("apikey") != KEY:
            return httpx.Response(401)
        if request.url.path.endswith("/GetRasterFile"):
            name, _, content = self.files[int(asked["Id"])]
            self.sent.append(name)
            return httpx.Response(200, content=content)
        assert int(asked["minx"]) <= 667_730 <= int(asked["maxx"])
        assert int(asked["miny"]) <= 6_167_511 <= int(asked["maxy"])
        found = [
            {"id": str(number), "dataSetName": kind, "fileName": name}
            for number, (name, kind, _) in enumerate(self.files)
            if kind == asked["datasetname"]
        ]
        page = int(asked["pageNumber"])
        answer = {
            "paginationMetadata": {"totalPages": len(found)},
            "availableFileDownloads": found[page - 1 : page],
            "asked": f"{API}?apikey={KEY}",
        }
        return httpx.Response(200, json=answer)


def _client(answer) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(answer),
        headers={"User-Agent": "agent"},
        follow_redirects=True,
    )


def test_a_photo_comes_as_a_file_of_its_year(tmp_path, monkeypatch):
    monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
    photo = _raster(np.array([50, 60, 70, 200], np.uint8), 2)
    agency = _Agency(
        [
            ("2025_1km_6167_667.tif", PHOTO, b""),
            ("2026_1km_6167_667.tif", PHOTO, photo),
            ("2026_1km_6167_668.tif", PHOTO, b""),
        ]
    )
    with _client(agency) as client:
        read = aerial.reader(sites._geodanmark(2026, ("Q2",)), client, BRORFELDE)
        colour, infrared = read(BRORFELDE)
        read(BRORFELDE)
    assert agency.sent == ["2026_1km_6167_667.tif"]
    seen = colour[3] > 0
    assert seen.any()
    assert (colour[:3, seen] == np.array([50, 60, 70])[:, None]).all()
    assert set(np.unique(infrared[1])) <= {0, 200}


def test_a_cloud_is_made_of_the_models_of_one_data_set():
    """Those of 2015 can have the names of the new ones."""
    agency = _Agency(
        [
            ("DTM_1km_6167_667.tif", "Terraen2015", b""),
            ("DTM_1km_6167_667.tif", GROUND, _raster(np.array([60], np.float32), 2)),
            (
                "DHM_OVERFLADE_1km_6167_667.tif",
                SURFACE,
                _raster(np.array([68], np.float32), 2),
            ),
        ]
    )
    with _client(agency) as client:
        listed = lidar.listing(client, "dhm_dk", [BRORFELDE], np.array([], object))
        assert listed["nodes"] == ["6167_667"]
        assert KEY not in json.dumps(listed)
        content = lidar.fetch(client, "dhm_dk", listed, "6167_667")
    points = laspy.read(io.BytesIO(content))
    kinds = np.asarray(points.classification)
    assert set(np.asarray(points.z)[kinds == 1]) == {68}
    assert set(np.asarray(points.z)[kinds == 2]) == {60}
    assert KEY.encode() not in content


def test_a_list_of_other_data_is_an_error():
    def everything(_request: httpx.Request) -> httpx.Response:
        files = [{"id": "0", "dataSetName": "DTK25", "fileName": "DTK25.tif"}]
        pages = {"totalPages": 7791}
        answer = {"paginationMetadata": pages, "availableFileDownloads": files}
        return httpx.Response(200, json=answer)

    with _client(everything) as client, pytest.raises(DownloadError, match="DTK25"):
        lidar.listing(client, "dhm_dk", [BRORFELDE], np.array([], object))


def test_the_credits_say_what_the_terms_ask_for(tmp_path):
    mapped = Box.of_tiles(14, 0, 0, 0, 0)
    structures = Structures("dhm_dk", area=(), mapped=mapped, flights=())
    own = credits._own_lidar(StructureFiles(structures, tmp_path))
    assert own
    photo = sites._geodanmark(2026, ("Q2",))
    assert "@geodanmark" in photo.attribution
    assert photo.source.endswith("/vilkaar-for-data-anvendelse/")
    assert "Klimadatastyrelsen" in own["attribution"]
    for line in (photo.attribution, own["attribution"]):
        assert "CC BY 4.0" in line
        assert "Edited" in line


class TestKey:
    URL = f"{API}/GetRasterFile?Id=0"

    @pytest.mark.parametrize("status", [302, 400, 403, 500])
    def test_no_error_and_no_log_shows_it(self, status, caplog, capfd, monkeypatch):
        caplog.set_level(logging.DEBUG)
        monkeypatch.setattr(fetch, "_RETRY", 0)

        def refused(request: httpx.Request) -> httpx.Response:
            assert KEY.encode() in request.url.raw_path
            there = {"Location": f"https://example.org/?apikey={KEY}"}
            return httpx.Response(status, headers=there, text=KEY, request=request)

        with (
            _client(refused) as client,
            pytest.raises((httpx.HTTPStatusError, DownloadError)) as error,
        ):
            fetch.fetched(client, self.URL)
        said = [repr(error.value), *traceback.format_exception(error.value)]
        said = "".join((*said, caplog.text, *capfd.readouterr()))
        assert self.URL in said
        assert "HTTP Request" in said
        assert KEY not in said

    def test_an_answer_that_has_it_comes_without(self):
        with _client(lambda _: httpx.Response(200, text=f"a{KEY}b")) as client:
            assert fetch.fetched(client, self.URL) == b"ab"

    def test_only_its_host_gets_it(self):
        def anybody(request: httpx.Request) -> httpx.Response:
            assert KEY.encode() not in request.url.raw_path
            return httpx.Response(200)

        with _client(anybody) as client:
            for host in ("example.org", "datafordeler.dk.example.org"):
                fetch.fetched(client, f"https://{host}/FileDownloads")

    def test_it_is_not_sent_without_encryption(self):
        client = _client(lambda _: pytest.fail("asked"))
        with pytest.raises(DownloadError, match="encryption"):
            fetch.fetched(client, self.URL.replace("https", "http"))

    def test_the_error_names_the_variable_that_is_missing(self, monkeypatch):
        monkeypatch.delenv("DATAFORDELER_API_KEY")
        client = _client(lambda _: pytest.fail("asked"))
        with pytest.raises(DownloadError, match="DATAFORDELER_API_KEY not set"):
            fetch.fetched(client, self.URL)
