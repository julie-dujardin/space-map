import io
import json
import zipfile

import httpx
import laspy
import numpy as np
import pytest
import rasterio
from pyproj import CRS, Transformer
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.squares import CLOUDS, PHOTOS
from space_map_data.launch_imagery.structures import lidar

ZIMMERWALD = Box.over(14, 7.465, 46.8765, 7.4651, 46.8766)
EFFELSBERG = Box.over(14, 6.8827, 50.5247, 6.8829, 50.5248)
ESTEC = Box.over(14, 4.4202, 52.2182, 4.4203, 52.2183)
NOTHING = np.array([], object)


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


def _swisstopo(*files: str):
    """Its listing: a page for each file."""

    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", 0))
        assert page or request.url.params["bbox"]
        name = files[page]
        # Each photo has a small one beside it.
        links = f"https://host/{name}", f"https://host/{name}".replace("_0.1_", "_2_")
        found = {"assets": {link: {"href": link} for link in links}}
        after = {"rel": "next", "href": f"https://host/items?page={page + 1}"}
        more = [after] if page + 1 < len(files) else []
        return httpx.Response(200, json={"features": [found], "links": more})

    return answer


def _geobasis(*names: str, content: bytes = b""):
    """The listing of a folder of Geobasis NRW, and the same bytes for its files."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("index.json"):
            files = [{"name": name} for name in names]
            return httpx.Response(200, json={"datasets": [{"files": files}]})
        return httpx.Response(200, content=content)

    return answer


def test_a_file_is_on_the_ground_of_its_square():
    """The corner of the old observatory of Bern, from which Switzerland counts."""
    bern = Box.over(20, 7.438632, 46.951083, 7.438633, 46.951084)
    names = [
        f"swisssurface3d_2023_{east}-{north}"
        for east in (2599, 2600)
        for north in (1199, 1200)
    ]
    assert CLOUDS["swisssurface3d"].over(names, bern.grown(4)) == names
    assert CLOUDS["swisssurface3d"].over(names, ZIMMERWALD) == []


class TestPhotos:
    def test_a_square_has_its_newest_file_up_to_the_year(self):
        photo = sites._swissimage(2023, 0.25, ("Q3",))
        client = _client(
            _swisstopo(
                "swissimage-dop10_2020_2601-1191_0.1_2056.tif",
                "swissimage-dop10_2023_2601-1191_0.1_2056.tif",
                "swissimage-dop10_2018_2602-1191_0.1_2056.tif",
                "swissimage-dop10_2021_2602-1191_0.1_2056.tif",
                "swissimage-dop10_2024_2602-1191_0.1_2056.tif",
                "swissimage-dop10_2023_2700-1191_0.1_2056.tif",
            )
        )
        ground = ZIMMERWALD.grown(40)
        assert [*aerial._kilometres(photo, client, ground)(ground)] == [
            "https://host/swissimage-dop10_2023_2601-1191_0.1_2056.tif",
            "https://host/swissimage-dop10_2021_2602-1191_0.1_2056.tif",
        ]

    def test_a_year_without_the_ground_is_refused(self):
        photo = sites._swissimage(2023, 0.25, ("Q3",))
        client = _client(_swisstopo("swissimage-dop10_2020_2601-1191_0.1_2056.tif"))
        with pytest.raises(DownloadError, match="of 2023"):
            aerial._kilometres(photo, client, ZIMMERWALD.grown(40))

    def test_a_file_without_alpha_is_all_seen(self, tmp_path, monkeypatch):
        """Two files of a square, one half of the block each."""
        monkeypatch.setattr(aerial, "GDAL", {})
        product = PHOTOS[sites.SWISSIMAGE]
        links = []
        for east, north in sorted(product.squares(ZIMMERWALD)):
            links.append(str(tmp_path / f"{east}_{north}.tif"))
            with rasterio.open(
                links[-1],
                "w",
                driver="GTiff",
                width=250,
                height=250,
                count=3,
                dtype="uint8",
                crs=product.crs,
                transform=from_origin(east * 1000, (north + 1) * 1000, 4, 4),
            ) as file:
                # A blue under 128 is no alpha.
                file.write(np.full((3, 250, 250), 90, np.uint8))
        opened = rasterio.open
        monkeypatch.setattr(
            rasterio, "open", lambda path: opened(path.removeprefix("/vsicurl/"))
        )
        photo = sites._swissimage(2024, 0.1, ("Q2",))
        (colour,) = aerial._from_files(
            photo, "agent", lambda _: iter(links), ZIMMERWALD
        )
        assert (colour[:3] == 90).all()
        assert colour[3].all()

    def test_a_file_of_nrw_is_fetched_once_and_has_near_infrared(self):
        product = PHOTOS[sites.NRW]
        ((east, north),) = product.squares(EFFELSBERG)
        with MemoryFile() as memory:
            with memory.open(
                driver="JP2OpenJPEG",
                width=250,
                height=250,
                count=4,
                dtype="uint8",
                crs=product.crs,
                transform=from_origin(east * 1000, (north + 1) * 1000, 4, 4),
                QUALITY=100,
                REVERSIBLE="YES",
            ) as file:
                file.write(
                    np.full((4, 250, 250), 1, np.uint8)
                    * np.array([50, 60, 70, 200], np.uint8)[:, None, None]
                )
            content = memory.read()
        name = "dop10rgbi_32_{}_{}_1_nw_{}.jp2"
        there = [name.format(east, north, 2025), name.format(east + 50, north, 2025)]
        listing, fetched = _geobasis(*there, content=content), []

        def answer(request: httpx.Request) -> httpx.Response:
            fetched.append(request.url.path.rpartition("/")[2])
            return listing(request)

        client = _client(answer)
        client.headers["User-Agent"] = "agent"
        read = aerial.reader(sites._nrw(2025, ("Q2",)), client, EFFELSBERG)
        for _ in range(2):
            colour, infrared = read(EFFELSBERG)
        assert fetched == ["index.json", there[0]]
        assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
        assert (infrared == np.array([60, 200])[:, None, None]).all()


class TestClouds:
    @pytest.fixture
    def archive(self) -> bytes:
        """Two points of the ground, in a file that names no projection."""
        header = laspy.LasHeader(version="1.2", point_format=1)
        header.scales = np.full(3, 0.01)
        cloud = laspy.LasData(header)
        cloud.x, cloud.y = (
            np.array([2601990.5, 2601980]),
            np.array([1191710.5, 1191690]),
        )
        cloud.z, cloud.classification = np.array([898.5, 890]), np.array([2, 2])
        las, archive = io.BytesIO(), io.BytesIO()
        cloud.write(las)
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as file:
            file.writestr("2601_1191.las", las.getvalue())
        return archive.getvalue()

    def test_an_archive_becomes_a_cloud_that_says_where_it_is(self, archive, tmp_path):
        names = [f"swisssurface3d_{year}_2601-1191" for year in (2019, 2023)]
        listing = _swisstopo(*(f"{name}_2056_5728.las.zip" for name in names))

        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("zip"):
                return httpx.Response(200, content=archive)
            return listing(request)

        dataset = "swisssurface3d-2023"
        with _client(answer) as client:
            listed = lidar.listing(client, dataset, [ZIMMERWALD.grown(40)], NOTHING)
            assert listed["nodes"] == names[1:]
            listed = json.loads(json.dumps(listed))
            content = lidar.fetch(client, dataset, listed, names[1])
        path = tmp_path / "cloud.laz"
        path.write_bytes(content)
        with laspy.open(path) as file:
            assert file.header.are_points_compressed
            assert file.header.parse_crs() == CRS("EPSG:2056")
        to_degrees = Transformer.from_crs("EPSG:2056", "EPSG:4326", always_xy=True)
        place = to_degrees.transform(2601990.5, 1191710.5)
        ((lon, lat, height, ground),) = lidar.points([path], ZIMMERWALD.grown(40))
        assert (lon[0], lat[0]) == pytest.approx(place)
        assert height.tolist() == [898.5, 890]
        assert ground.all()

    def test_a_year_without_the_ground_is_an_error(self):
        name = "swisssurface3d_2019_2601-1191_2056_5728.las.zip"
        with _client(_swisstopo(name)) as client, pytest.raises(DownloadError):
            lidar.listing(client, "swisssurface3d-2023", [ZIMMERWALD], NOTHING)

    def test_a_cloud_of_nrw_has_no_year(self):
        ((east, north),) = CLOUDS["3dm_nw"].squares(EFFELSBERG)
        names = [f"3dm_32_{east + step}_{north}_1_nw" for step in (0, 50)]
        answer = _geobasis(*(f"{name}.laz" for name in names), content=b"LASF")
        with _client(answer) as client:
            listed = lidar.listing(client, "3dm_nw", [EFFELSBERG], NOTHING)
            assert listed["nodes"] == names[:1]
            assert lidar.nodes_over(listed, EFFELSBERG) == names[:1]
            assert not lidar.nodes_over(listed, ZIMMERWALD)
            assert lidar.fetch(client, "3dm_nw", listed, names[0]) == b"LASF"

    @pytest.mark.parametrize(
        ("dataset", "file"),
        [
            ("AHN5", "AHN5_KM/01_LAZ/AHN5_C_{}.COPC.LAZ"),
            ("AHN6-2025", "AHN6/01_LAZ/AHN6_2025_C_{}.COPC.LAZ"),
        ],
    )
    def test_a_sheet_of_the_ahn_has_its_corner_in_six_figures(self, dataset, file):
        def answer(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith(file.format("088000_470000"))
            return httpx.Response(200, content=b"LASF")

        client = _client(answer)
        listed = lidar.listing(client, dataset, [ESTEC], NOTHING)
        node = f"{dataset.replace('-', '_')}_C_088000_470000"
        assert node in lidar.nodes_over(listed, ESTEC)
        assert not lidar.nodes_over(listed, EFFELSBERG)
        assert lidar.fetch(client, dataset, listed, node) == b"LASF"
