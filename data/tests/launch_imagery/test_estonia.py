import io
import zipfile

import httpx
import laspy
import numpy as np
import pytest
import rasterio
from laspy.vlrs.known import WktCoordinateSystemVlr
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.squares import PHOTOS
from space_map_data.launch_imagery.structures import credits, lidar
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles

TORAVERE = Box.over(14, 26.4621, 58.2672, 26.4622, 58.2673)


def _archive(name: str, *bands: int) -> bytes:
    """A photo of 5 km with the same colour everywhere and a mask that has no data,
    beside a file of its place."""
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=500,
            height=500,
            count=3,
            dtype="uint8",
            crs="EPSG:3301",
            transform=from_origin(640_000, 6_465_000, 10, 10),
        ) as file:
            file.write(
                np.full((3, 500, 500), 1, np.uint8)
                * np.array(bands, np.uint8)[:, None, None]
            )
            file.write_mask(np.zeros((500, 500), bool))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr(f"{name}.tfw", "10")
            archive.writestr(f"{name}.tif", memory.read())
    return out.getvalue()


class _Portal:
    """The one of Estonia, with some files of each sheet."""

    def __init__(self, contents: dict[str, bytes]) -> None:
        self.contents = contents
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        assert asked["lang_id"] and asked["page_id"]
        self.asked.append(asked.get("f", asked["kaardiruut"]))
        if "dl" in asked:
            return httpx.Response(200, content=self.contents[asked["f"]])
        links = (
            f'<a href="index.php?dl=1&amp;f={name}&amp;page_id=662">{name}</a>'
            for name in self.contents
            if name.startswith(asked["kaardiruut"])
        )
        return httpx.Response(200, text="".join(links) or "File not found")

    def client(self) -> httpx.Client:
        agent = {"User-Agent": "agent"}
        return httpx.Client(transport=httpx.MockTransport(self), headers=agent)


class TestPhotos:
    @pytest.fixture
    def portal(self, tmp_path, monkeypatch) -> _Portal:
        monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
        return _Portal(
            {
                "54641_OF_RGB_GeoTIFF_2025_06_15-07_02.zip": _archive("a", 5, 6, 7),
                "54641_OF_RGB_GeoTIFF_2023_04_20.zip": _archive("b", 50, 60, 70),
                "54641_OF_CIR_GeoTIFF_2023_04_20.zip": _archive("b", 200, 50, 60),
                "54641_OF_RGB_ECW_2023_04_20.zip": b"",
            }
        )

    def test_the_near_infrared_is_in_a_file_of_its_own(self, portal):
        with portal.client() as client:
            read = aerial.reader(sites._maaruum(2023, ("Q2",)), client, TORAVERE)
            for _ in range(2):
                colour, infrared = read(TORAVERE)
        assert portal.asked == [
            "54641",
            "54641_OF_RGB_GeoTIFF_2023_04_20.zip",
            "54641_OF_CIR_GeoTIFF_2023_04_20.zip",
        ]
        assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
        assert (infrared == np.array([60, 200])[:, None, None]).all()

    def test_the_last_photos_have_none(self, portal):
        with portal.client() as client:
            read = aerial.reader(sites._maaruum(2025, ("Q2",)), client, TORAVERE)
            (colour,) = read(TORAVERE)
        assert (colour == np.array([5, 6, 7, 1])[:, None, None]).all()

    def test_an_error_of_the_portal_is_no_empty_square(self, portal, monkeypatch):
        def refuse(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="Error: map sheet numbers are wrong")

        monkeypatch.setattr(_Portal, "__call__", lambda _self, request: refuse(request))
        with portal.client() as client, pytest.raises(DownloadError, match="did not"):
            read = aerial.reader(sites._maaruum(2025, ("Q2",)), client, TORAVERE)
            read(TORAVERE)

    def test_a_square_without_a_new_photo_has_the_colours_of_the_one_before(
        self, portal
    ):
        del portal.contents["54641_OF_RGB_GeoTIFF_2025_06_15-07_02.zip"]
        portal.contents["54642_OF_RGB_GeoTIFF_2025_06_15.zip"] = _archive("a", 5, 6, 7)
        both = Box.over(14, 26.4621, 58.2672, 26.55, 58.2673)
        with portal.client() as client:
            read = aerial.reader(sites._maaruum(2025, ("Q2",)), client, both)
            (colour,) = read(TORAVERE)
        assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()

    @pytest.mark.parametrize(
        ("lon", "lat", "sheet"),
        [(26.38, 58.245, "54534"), (26.5, 58.245, "54544"), (24.7536, 59.437, "63843")],
    )
    def test_a_sheet_has_the_numbers_of_the_squares_that_it_is_in(
        self, lon, lat, sheet
    ):
        portal, product = _Portal({}), PHOTOS[sites.MAARUUM]
        with portal.client() as client:
            assert not product.files(client, Box.over(20, lon, lat, lon, lat))
        assert portal.asked == [sheet]


def test_a_cloud_says_again_where_it_is(tmp_path):
    """Its own projection has a stroke before each quote."""
    header = laspy.LasHeader(version="1.4", point_format=8)
    header.scales = np.full(3, 0.01)
    broken = CRS("EPSG:3301").to_wkt().replace('"', r"\"")
    header.vlrs.append(WktCoordinateSystemVlr(broken))
    cloud = laspy.LasData(header)
    cloud.x, cloud.y, cloud.z = [644_345.5], [6_461_010.5], [80]
    cloud.classification = [2]
    content = io.BytesIO()
    cloud.write(content, do_compress=True)
    names = [f"461644_{year}_tava.laz" for year in (2019, 2023)]
    portal = _Portal(dict.fromkeys(names, content.getvalue()))
    lon, lat = 26.46, 58.266
    ground = Box.over(20, lon, lat, lon, lat).grown(4)
    dataset = "maaruum_tava-2023"
    with portal.client() as client:
        listed = lidar.listing(client, dataset, [ground], np.array([], object))
        assert listed["nodes"] == ["644_6461_2023"]
        assert lidar.nodes_over(listed, ground) == listed["nodes"]
        path = tmp_path / "cloud.laz"
        path.write_bytes(lidar.fetch(client, dataset, listed, "644_6461_2023"))
    assert portal.asked == ["461644", names[1]]
    with laspy.open(path) as file:
        assert file.header.parse_crs() == CRS("EPSG:3301")
    ((_, _, height, on_ground),) = lidar.points([path], ground.grown(10_000))
    assert height.tolist() == [80]
    assert on_ground.all()


def test_the_credit_has_the_year_of_the_flight(tmp_path):
    ground = Box.of_tiles(14, 0, 0, 0, 0)
    structures = Structures(
        lidar="maaruum_tava-2023", area=(), mapped=ground, flights=()
    )
    credit = credits._own_lidar(StructureFiles(structures, tmp_path))
    assert credit
    assert "elevation data 2023, Republic of Estonia" in credit["attribution"]
