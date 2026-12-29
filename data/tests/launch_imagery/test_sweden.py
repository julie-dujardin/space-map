import base64
import io
import logging
import traceback

import httpx
import laspy
import numpy as np
import pytest
import rasterio
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import credits, fetch, lidar
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles

ONSALA = Box.over(14, 11.9179, 57.39299, 11.918, 57.393)
FILES, SEARCH = "https://dl1.lantmateriet.se", "https://api.lantmateriet.se"
FINE = "/bild/data/orto/se0_16m_sweref"
CLOUDS = "/hojd/data/pointcloud/sls"
LOGIN = "somebody", "not-a-real-one"
BASIC = "Basic " + base64.b64encode(":".join(LOGIN).encode()).decode()


@pytest.fixture(autouse=True)
def _login(monkeypatch):
    monkeypatch.setenv("LANTMATERIET_IDENTITY", LOGIN[0])
    monkeypatch.setenv("LANTMATERIET_PASSWORD", LOGIN[1])


def _photo(west: int, north: int, side: int, *bands: int) -> bytes:
    """One with the same red, green, blue and near infrared everywhere."""
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=500,
            height=500,
            count=4,
            dtype="uint8",
            crs="EPSG:3006",
            transform=from_origin(west, north, side / 500, side / 500),
            nodata=0,
            tiled=True,
            blockxsize=256,
            blockysize=256,
            compress="deflate",
        ) as file:
            file.write(
                np.ones((4, 500, 500), np.uint8)
                * np.array(bands, np.uint8)[:, None, None]
            )
        return memory.read()


class _Agency:
    """Its catalogue, which is open, and its files, which need the login."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.asked: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        said = request.headers.get("Authorization")
        if request.url.host == "api.lantmateriet.se":
            assert said is None
            items = [
                {"assets": {"data": {"href": FILES + path}}}
                for path in self.files
                if path.startswith("/" + request.url.path[6:10])
            ]
            return httpx.Response(200, json={"features": items, "links": []})
        assert request.url.host == "dl1.lantmateriet.se"
        if said != BASIC:
            return httpx.Response(401)
        self.asked.add(request.url.path)
        content = self.files[request.url.path]
        if not (span := request.headers.get("Range")):
            return httpx.Response(200, content=content)
        first, last = map(int, span.removeprefix("bytes=").split("-"))
        said = {"Content-Range": f"bytes {first}-{last}/{len(content)}"}
        return httpx.Response(206, content=content[first : last + 1], headers=said)

    def client(self) -> httpx.Client:
        return _client(self)


def _client(answer) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(answer),
        headers={"User-Agent": "agent"},
        follow_redirects=True,
    )


class TestPhotos:
    def test_a_photo_is_read_behind_the_login(self):
        path = f"{FINE}/2026_G2/o63650_3125_25_mr26.tif"
        agency = _Agency(
            {
                path: _photo(312_500, 6_367_500, 2500, 50, 60, 70, 200),
                f"{FINE}/2024_G2/o63650_3125_25_mr24.tif": b"",
                # Another product, with terms of its own.
                "/bild/data/orto/orto-yhm/2026_g2/o2026_g2-636_31_5025.tif": b"",
            }
        )
        with agency.client() as client:
            read = aerial.reader(sites._lantmateriet(2026, ("Q2",)), client, ONSALA)
            colour, infrared = read(ONSALA)
        assert agency.asked == {path}
        seen = colour[3] > 0
        assert seen.any()
        assert (colour[:3, seen] == np.array([50, 60, 70])[:, None]).all()
        assert set(np.unique(infrared[1])) <= {0, 200}

    def test_the_files_of_a_town_and_of_the_wilds_are_apart(self):
        town = "/bild/data/orto/tatort_m/2025/Kiruna/o75325_7250_25_mr25.tif"
        wide = "/bild/data/orto/se0_4m_sweref/2021_K6/o75300_7250_50_mq21.tif"
        ground = Box.over(14, 20.41, 67.84, 20.4101, 67.8401)
        found = {}
        with _Agency({town: b"", wide: b""}).client() as client:
            for name in sites.LANTMATERIET:
                (file,) = aerial.PHOTOS[name].files(client, ground)
                found[name] = file.url.removeprefix(FILES), file.year
        assert found == {"ortofoto-se-16": (town, 2025), "ortofoto-se-40": (wide, 2021)}


def test_a_cloud_is_of_the_year_in_its_name(tmp_path):
    header = laspy.LasHeader(version="1.4", point_format=6)
    header.scales = np.full(3, 0.01)
    header.add_crs(CRS("EPSG:5845"))
    cloud = laspy.LasData(header)
    cloud.x = np.full(4, 314_785.5)
    cloud.y = np.full(4, 6_365_340.5)
    cloud.z = np.array([12, 3, 1, 900])
    # A roof, the ground, the sea and a cloud in the sky.
    cloud.classification = np.array([1, 2, 9, 18])
    content = io.BytesIO()
    cloud.write(content, do_compress=True)
    names = [f"{year}b001-63650_3125_25" for year in (19, 25)]
    paths = [f"{CLOUDS}/{name[:6]}/y{name}.copc.laz" for name in names]
    agency = _Agency(dict.fromkeys(paths, content.getvalue()))
    dataset = "laserdata_skog-2019"
    with agency.client() as client:
        listed = lidar.listing(client, dataset, [ONSALA], np.array([], object))
        assert listed["nodes"] == names[:1]
        assert lidar.nodes_over(listed, ONSALA) == names[:1]
        path = tmp_path / "cloud.laz"
        path.write_bytes(lidar.fetch(client, dataset, listed, names[0]))
    ((_, _, height, ground),) = lidar.points([path], ONSALA.grown(50))
    assert height.tolist() == [12, 3, 1]
    assert ground.tolist() == [False, True, False]


def test_the_credits_say_what_the_terms_ask_for(tmp_path):
    mapped = Box.of_tiles(14, 0, 0, 0, 0)
    structures = Structures("laserdata_skog-2019", area=(), mapped=mapped, flights=())
    own = credits._own_lidar(StructureFiles(structures, tmp_path))
    assert own
    photo = sites._lantmateriet(2026, ("Q2",)).attribution
    assert "Ortofoto Nedladdning, 2026" in photo
    assert "Laserdata Nedladdning, skog, 2019" in own["attribution"]
    for line in (photo, own["attribution"]):
        assert "©Lantmäteriet" in line
        assert "CC BY 4.0" in line
        assert "Edited" in line


class TestLogin:
    URL = f"{FILES}{FINE}/2026_G2/o63650_3125_25_mr26.tif"

    def test_no_error_and_no_log_shows_it(self, caplog, capfd):
        """Not that of httpx, nor that of GDAL, at any level."""
        caplog.set_level(logging.DEBUG)
        said = []

        def refused(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.lantmateriet.se":
                items = [{"assets": {"data": {"href": self.URL}}}]
                return httpx.Response(200, json={"features": items, "links": []})
            assert request.headers["Authorization"] == BASIC
            return httpx.Response(403, request=request)

        with _client(refused) as client, rasterio.Env(CPL_DEBUG=True):
            read = aerial.reader(sites._lantmateriet(2026, ("Q2",)), client, ONSALA)
            for ask in (
                lambda: fetch.fetched(client, self.URL),
                lambda: fetch.remote(client, self.URL, 10),
                lambda: read(ONSALA),
            ):
                with pytest.raises((httpx.HTTPStatusError, OSError)) as error:
                    ask()
                said.append(repr(error.value))
                said += traceback.format_exception(error.value)
        said = "".join((*said, caplog.text, *capfd.readouterr()))
        assert "o63650_3125_25_mr26" in said
        for secret in (*LOGIN, BASIC.removeprefix("Basic ")):
            assert secret not in said

    @pytest.mark.parametrize(
        "elsewhere", ["https://example.org/file", "http://dl1.lantmateriet.se/file"]
    )
    def test_it_stays_with_its_host_after_a_redirect(self, elsewhere):
        def moved(request: httpx.Request) -> httpx.Response:
            if str(request.url) == self.URL:
                assert request.headers["Authorization"] == BASIC
                return httpx.Response(302, headers={"Location": elsewhere})
            assert "Authorization" not in request.headers
            return httpx.Response(200, content=b"there")

        with _client(moved) as client:
            assert fetch.fetched(client, self.URL) == b"there"

    def test_it_is_not_sent_without_encryption(self):
        client = _client(lambda _: pytest.fail("asked"))
        with pytest.raises(DownloadError, match="encryption"):
            fetch.fetched(client, self.URL.replace("https", "http"))

    def test_the_names_of_the_variables_are_in_the_error_without_it(self, monkeypatch):
        monkeypatch.delenv("LANTMATERIET_PASSWORD")
        client = _client(lambda _: pytest.fail("asked"))
        with pytest.raises(DownloadError, match="LANTMATERIET_PASSWORD not set"):
            fetch.fetched(client, self.URL)
