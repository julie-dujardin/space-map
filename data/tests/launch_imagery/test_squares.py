import io
import json
import zipfile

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
from space_map_data.launch_imagery.squares import CLOUDS, PHOTOS
from space_map_data.launch_imagery.structures import lidar

ZIMMERWALD = Box.over(14, 7.465, 46.8765, 7.4651, 46.8766)
EFFELSBERG = Box.over(14, 6.8827, 50.5247, 6.8829, 50.5248)
ESTEC = Box.over(14, 4.4202, 52.2182, 4.4203, 52.2183)
WETTZELL = Box.over(14, 12.8773, 49.1449, 12.8775, 49.1451)
POTSDAM = Box.over(14, 13.0635, 52.3788, 13.0637, 52.379)
FIGL = Box.over(14, 15.9207, 48.0825, 15.9209, 48.0826)
BERGEDORF = Box.over(14, 10.241, 53.4804, 10.2411, 53.4805)
ESOC = Box.over(14, 8.6227, 49.8711, 8.6228, 49.8712)
GEO600 = Box.over(14, 9.8083, 52.2458, 9.8084, 52.2459)
TAUTENBURG = Box.over(14, 11.7111, 50.98, 11.7112, 50.9801)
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


def _tiff(crs: str, corner: tuple[int, int], colours: tuple[int, ...]) -> bytes:
    """A square kilometre of one colour."""
    east, north = corner
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=250,
            height=250,
            count=len(colours),
            dtype="uint8",
            crs=crs,
            transform=from_origin(east * 1000, (north + 1) * 1000, 4, 4),
        ) as file:
            file.write(
                np.full((len(colours), 250, 250), 1, np.uint8)
                * np.array(colours, np.uint8)[:, None, None]
            )
        return memory.read()


def _laz(corner: tuple[int, int], crs: str | None) -> bytes:
    """A point of the ground in a square kilometre."""
    header = laspy.LasHeader(version="1.4", point_format=6)
    header.scales = np.full(3, 0.01)
    if crs:
        header.add_crs(CRS(crs))
    cloud = laspy.LasData(header)
    cloud.x, cloud.y = (np.array([side * 1000 + 500.0]) for side in corner)
    cloud.z, cloud.classification = np.array([80.5]), np.array([2])
    out = io.BytesIO()
    cloud.write(out, do_compress=True)
    return out.getvalue()


def _zipped(**files: bytes) -> bytes:
    """An archive of files, each named by its ending."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as file:
        for ending, content in files.items():
            file.writestr(f"file.{ending}", content)
    return archive.getvalue()


def _ldbv(*links: str, content: bytes = b""):
    """The list for a polygon on the host of Bavaria, and the bytes of its files."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method != "POST":
            return httpx.Response(200, content=content)
        assert request.content.startswith(b"SRID=25832;POLYGON((")
        urls = "".join(f"<url>{link}</url>" for link in links)
        return httpx.Response(200, text=f"<metalink>{urls}</metalink>")

    return answer


def _lgb(*names: str, content: bytes = b""):
    """The page of a folder of Brandenburg, and the same bytes for its files."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/"):
            page = "".join(f'<a href="{name}">{name}</a>' for name in names)
            return httpx.Response(200, text=f'<a href="?C=N;O=D"></a>{page}')
        return httpx.Response(200, content=content)

    return answer


def _archives(**archives: dict[str, bytes]):
    """Zip archives, each named by a part of its name, whose host sends parts of
    them."""
    contents = {}
    for part, files in archives.items():
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as file:
            for name, content in files.items():
                file.writestr(name, content)
        contents[part] = archive.getvalue()

    def answer(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rpartition("/")[2]
        content = next(c for part, c in contents.items() if part in name)
        start, end = map(int, request.headers["Range"][len("bytes=") :].split("-"))
        return httpx.Response(
            206,
            content=content[start : end + 1],
            headers={"Content-Range": f"bytes {start}-{end}/{len(content)}"},
        )

    return answer


def _heights(corner: tuple[int, int], heights: np.ndarray) -> bytes:
    """A height model of a square kilometre, or of its south."""
    east, north = corner
    height, width = heights.shape
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=width,
            height=height,
            count=1,
            dtype="float32",
            crs="EPSG:25832",
            transform=from_origin(east * 1000, north * 1000 + height, 1, 1),
        ) as file:
            file.write(heights.astype(np.float32), 1)
        return memory.read()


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
        # Without the ending, its place is not written.
        with MemoryFile(ext="jp2") as memory:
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

    def test_a_file_of_bavaria_is_of_the_year_of_the_photo(self):
        ((east, north),) = PHOTOS[sites.BAVARIA].squares(WETTZELL)
        links = [f"https://host/data/32{east + step}_{north}.tif" for step in (0, 50)]
        photo = sites._bavaria(2026, ("Q2",))
        files = aerial._kilometres(photo, _client(_ldbv(*links)), WETTZELL)
        assert not photo.has_infrared
        assert [*files(WETTZELL)] == links[:1]

    def test_a_file_of_brandenburg_is_in_an_archive(self, tmp_path, monkeypatch):
        monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
        product = PHOTOS[sites.BRANDENBURG]
        ((east, north),) = product.squares(POTSDAM)
        archive = _zipped(
            tif=_tiff(product.crs, (east, north), (50, 60, 70, 200)), html=b"about"
        )
        client = _client(_lgb(f"dop_33{east}-{north}.zip", content=archive))
        client.headers["User-Agent"] = "agent"
        read = aerial.reader(sites._brandenburg(2024, ("Q2",)), client, POTSDAM)
        colour, infrared = read(POTSDAM)
        assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
        assert (infrared == np.array([60, 200])[:, None, None]).all()

    def test_a_photo_of_hamburg_ends_at_its_border(self, tmp_path, monkeypatch):
        monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
        product = PHOTOS[sites.HAMBURG]
        ground = Box.over(14, 10.245, 53.4804, 10.255, 53.4805)
        squares = sorted(product.squares(ground))
        files = {
            f"photos/dop20rgbi_32_{east}_{north}_1_hh_2024_6.tif": _tiff(
                product.crs, (east, north), (50, 60, 70, 200) if number else (0,) * 4
            )
            for number, (east, north) in enumerate(squares)
        }
        client = _client(_archives(DOP2024=files))
        client.headers["User-Agent"] = "agent"
        photo = sites._hamburg(2024, ("Q2",))
        colour, infrared = aerial.reader(photo, client, ground)(ground)
        seen = colour[3] > 0
        assert 0 < seen.mean() < 1
        assert not colour[:, ~seen].any()
        assert (colour[:3, seen] == np.array([50, 60, 70])[:, None]).all()
        assert set(np.unique(infrared[1])) == {0, 200}

    def test_a_jpeg_of_hesse_is_on_its_square(self):
        product = PHOTOS[sites.HESSE]
        ((east, north),) = product.squares(ESOC)
        half = np.full((500, 500, 3), 90, np.uint8)
        half[:, 250:] = 180
        jpeg = io.BytesIO()
        Image.fromarray(half).save(jpeg, "jpeg", quality=95)
        name = f"DOP20_32_{east}_{north}_1_he"
        files = {f"{name}.jgw": b"0.2", f"{name}.jpg": jpeg.getvalue()}
        days = set()

        def answer(request: httpx.Request) -> httpx.Response:
            days.add(request.url.path.split("/")[2])
            # A square on the border of a town is in the archives of both.
            return archives(request)

        archives = _archives(Darmstadt=files, Griesheim=files, Weiterstadt={})
        client = _client(answer)
        client.headers["User-Agent"] = "agent"
        photo = sites._hesse(2025, ("Q2",))
        (colour,) = aerial.reader(photo, client, ESOC)(ESOC)
        assert (colour[3] == 1).all()
        # The place is east of the middle of its square.
        assert colour[:3].min() > 170
        assert all(day.isdigit() for day in days)

    def test_a_photo_of_lower_saxony_is_cut_from_its_file(self, tmp_path, monkeypatch):
        """Files of two by two kilometres, on both sides of a border between them."""
        product = PHOTOS[sites.LOWER_SAXONY]
        ground = Box.over(14, 9.79, 52.2458, 9.8084, 52.2459)
        squares = [(2 * x, 2 * y) for x, y in sorted(product.squares(ground))]
        names = []
        for number, (east, north) in enumerate(squares):
            for year in (2022, 2025):
                names.append(f"dop20rgbi_32_{east}_{north}_2_ni_{year}-03-07.tif")
                colours = np.array([50 + number, 60, 70, year % 100], np.uint8)
                with rasterio.open(
                    tmp_path / names[-1],
                    "w",
                    driver="GTiff",
                    width=500,
                    height=500,
                    count=4,
                    dtype="uint8",
                    crs=product.crs,
                    transform=from_origin(east * 1000, (north + 2) * 1000, 4, 4),
                ) as file:
                    file.write(
                        np.ones((4, 500, 500), np.uint8) * colours[:, None, None]
                    )
        opened, read = rasterio.open, []

        def local(path, *mode, **how):
            if isinstance(path, str) and path.startswith("/vsicurl/"):
                path = tmp_path / path.rpartition("/")[2]
                read.append(path.name)
            return opened(path, *mode, **how)

        monkeypatch.setattr(rasterio, "open", local)
        client = _client(_swisstopo(*names))
        client.headers["User-Agent"] = "agent"
        photo = sites._lower_saxony(2025, ("Q1",))
        colour, infrared = aerial.reader(photo, client, ground)(ground)
        assert read == [name for name in names if "2025" in name]
        assert colour[3].all()
        # Each pixel has the colour of the file that it is said to be from.
        assert (colour[0] == colour[3] + 49).all()
        assert len(np.unique(colour[3])) == len(squares) > 1
        assert (infrared[1] == 25).all()

    def test_a_photo_that_a_person_saved_is_only_read(self, tmp_path):
        product = PHOTOS[sites.THURINGIA]
        ((east, north),) = product.squares(TAUTENBURG)
        names = [
            f"dop20rgbi_32_{east + step}_{north}_1_th_2024.tif" for step in (0, 50)
        ]
        photo = sites._thuringia(2024, ("Q2",), tuple(names))
        content = _tiff(product.crs, (east, north), (50, 60, 70, 200))
        paths = [tmp_path / name for name in names]
        paths[0].write_bytes(content)
        with pytest.raises(DownloadError, match=f"only a person can save {paths[1]}$"):
            aerial.saved(photo, tmp_path)
        # It is of other ground, so nobody opens it.
        paths[1].touch()
        colour, infrared = aerial.saved(photo, tmp_path)(TAUTENBURG)
        assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
        assert (infrared == np.array([60, 200])[:, None, None]).all()
        assert paths[0].read_bytes() == content
        assert {*tmp_path.iterdir()} == {*paths}

    def test_a_flight_of_austria_is_one_file(self):
        photo = sites._bev("bev-2023250", 2023, ("Q3",))
        assert not photo.has_infrared
        (link,) = aerial._flight(photo, _client(_ldbv()), FIGL)(FIGL)
        assert str(link).endswith("/download/DOP/20240625/2023250_Mosaik_RGB.tif")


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
        cloud = _laz((east, north), "EPSG:25832")
        answer = _geobasis(*(f"{name}.laz" for name in names), content=cloud)
        with _client(answer) as client:
            listed = lidar.listing(client, "3dm_nw", [EFFELSBERG], NOTHING)
            assert listed["nodes"] == names[:1]
            assert lidar.nodes_over(listed, EFFELSBERG) == names[:1]
            assert not lidar.nodes_over(listed, ZIMMERWALD)
            assert lidar.fetch(client, "3dm_nw", listed, names[0]) == cloud

    def test_a_cloud_of_bavaria_is_told_where_it_is(self):
        ((east, north),) = CLOUDS["laser_by"].squares(WETTZELL)
        name, cloud = f"{east}_{north}", _laz((east, north), None)
        answer = _ldbv(f"https://host/laser/{name}.laz", content=cloud)
        with _client(answer) as client:
            listed = lidar.listing(client, "laser_by", [WETTZELL], NOTHING)
            assert listed["nodes"] == [name]
            content = lidar.fetch(client, "laser_by", listed, name)
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.are_points_compressed
            assert file.header.parse_crs() == CRS("EPSG:25832")
            assert file.read().z == 80.5

    def test_a_cloud_of_thuringia_has_no_tops_that_its_survey_made_up(self, tmp_path):
        dataset = "TH-2010-2013"
        ((east, north),) = CLOUDS[dataset].squares(TAUTENBURG)
        header = laspy.LasHeader(version="1.1", point_format=1)
        header.scales = np.full(3, 0.01)
        cloud = laspy.LasData(header)
        to_metres = Transformer.from_crs("EPSG:4326", "EPSG:25832", always_xy=True)
        x, y = to_metres.transform(11.71115, 50.98005)
        kinds = np.array([2, 13, 17, 18, 19, 20, 30])
        cloud.x, cloud.y = (np.full(kinds.size, side) for side in (x, y))
        cloud.z, cloud.classification = kinds.astype(float), kinds
        path = tmp_path / f"lidar-{dataset}" / f"las_{east}_{north}_1_th_2010-2013.laz"
        path.parent.mkdir()
        cloud.write(path)
        assert CLOUDS[dataset].over([path.name], TAUTENBURG) == [path.name]
        ((_, _, height, ground),) = lidar.points([path], TAUTENBURG)
        assert height.tolist() == [2, 13, 18, 20]
        assert height[ground].tolist() == [2, 18, 20]

    def test_a_cloud_of_brandenburg_is_in_an_archive(self):
        ((east, north),) = CLOUDS["als_bb"].squares(POTSDAM)
        name, cloud = f"als_33{east}-{north}", _laz((east, north), "EPSG:25833")
        answer = _lgb(f"{name}.zip", content=_zipped(laz=cloud, xml=b"about"))
        with _client(answer) as client:
            listed = lidar.listing(client, "als_bb", [POTSDAM], NOTHING)
            assert listed["nodes"] == [name]
            assert lidar.fetch(client, "als_bb", listed, name) == cloud

    def test_a_cloud_of_austria_is_made_from_its_height_models(
        self, tmp_path, monkeypatch
    ):
        ((east, north),) = CLOUDS["bev_als"].squares(FIGL)
        corner = east // 50 * 50_000, north // 50 * 50_000
        surface = np.full((1000, 1000), 870, np.float32)
        # The north-west corner, and a metre that the model lacks.
        surface[0, 0], surface[5, 5] = 900, -9999
        for model, heights in (("DSM", surface), ("DTM", np.full_like(surface, 860))):
            with rasterio.open(
                tmp_path / f"{model}.tif",
                "w",
                driver="GTiff",
                width=1000,
                height=1000,
                count=1,
                dtype="float32",
                nodata=-9999,
                crs="EPSG:3035",
                transform=from_origin(east * 1000 - 0.5, north * 1000 + 999.5, 1, 1),
            ) as file:
                file.write(heights, 1)
        opened, links = rasterio.open, []

        def local(path: str):
            links.append(path)
            return opened(tmp_path / f"{path.partition('ALS_')[2][:3]}.tif")

        monkeypatch.setattr(rasterio, "open", local)
        with _client(lambda _: httpx.Response(404)) as client:
            listed = lidar.listing(client, "bev_als", [FIGL], NOTHING)
            assert listed["nodes"] == [f"{east}_{north}"]
            content = lidar.fetch(client, "bev_als", listed, listed["nodes"][0])
        assert links[0].endswith(f"mN{corner[1]}E{corner[0]}.tif")
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.parse_crs() == CRS("EPSG:3035")
            cloud = file.read()
        kinds = np.asarray(cloud.classification)
        assert np.bincount(kinds).tolist() == [0, 999_999, 1_000_000]
        assert (np.asarray(cloud.z)[kinds == 2] == 860).all()
        (top,) = np.flatnonzero(np.asarray(cloud.z) == 900)
        assert np.asarray(cloud.x)[top] == east * 1000
        assert np.asarray(cloud.y)[top] == north * 1000 + 999

    def test_a_cloud_of_hamburg_is_made_from_two_archives(self):
        ((east, north), *_) = sorted(CLOUDS["dom1_hh"].squares(BERGEDORF))
        surface, ground = np.full((500, 1000), 50.0), np.full((1000, 1000), 40.0)
        # A dome in the north-west of the southern half, and ground past the border.
        surface[0, 0], ground[999, 999] = 60, -9999
        name = f"32_{east}_{north}_1_hh_2022.tif"
        answer = _archives(
            dom1={
                "about.csv": b"",
                f"s32/dom1_{name}": _heights((east, north), surface),
            },
            dgm1={
                f"s32/dgm1_{name}": _heights((east, north), ground),
                f"s32/dgm1_32_{east}_{north + 1}_1_hh_2022.tif": b"",
            },
        )
        with _client(answer) as client:
            listed = lidar.listing(client, "dom1_hh", [BERGEDORF], NOTHING)
            assert listed["nodes"] == [f"dom1_32_{east}_{north}_1_hh"]
            assert lidar.nodes_over(listed, BERGEDORF) == listed["nodes"]
            content = lidar.fetch(client, "dom1_hh", listed, listed["nodes"][0])
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.parse_crs() == CRS("EPSG:25832")
            cloud = file.read()
        kinds = np.asarray(cloud.classification)
        assert np.bincount(kinds).tolist() == [0, 500_000, 999_999]
        (top,) = np.flatnonzero(np.asarray(cloud.z) == 60)
        assert np.asarray(cloud.x)[top] == east * 1000 + 0.5
        assert np.asarray(cloud.y)[top] == north * 1000 + 499.5

    def test_a_link_to_a_cloud_of_hesse_does_not_expire(self):
        ((east, north),) = CLOUDS["dom1_he"].squares(ESOC)
        name = f"32_{east}_{north}_1_he"
        model = _heights((east, north), np.full((1000, 1000), 120.0))
        surface, ground = (
            {f"{kind}_{name}.tif": model, f"{kind}_{name}.tfw": b"1"}
            for kind in ("dom1", "dgm1")
        )
        with _client(_archives(DOM1=surface, DGM1=ground)) as client:
            listed = lidar.listing(client, "dom1_he", [ESOC], NOTHING)
            ((node, link),) = listed["links"].items()
            content = lidar.fetch(client, "dom1_he", listed, node)
        assert node == f"dom1_{name}"
        assert link.count("{day}") == 2
        assert ".tfw" not in link
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.point_count == 2_000_000

    def test_the_models_of_lower_saxony_are_from_two_services(self):
        ((east, north),) = CLOUDS["dom1_ni"].squares(GEO600)
        place = f"32_{east}_{north}_1_ni_2016"

        def answer(request: httpx.Request) -> httpx.Response:
            kind = request.url.host.partition(".")[0]
            return _swisstopo(f"{kind}1_{place}.tif")(request)

        with _client(answer) as client:
            listed = lidar.listing(client, "dom1_ni", [GEO600], NOTHING)
        assert listed["links"] == {
            f"dom1_32_{east}_{north}_1_ni": f"https://host/dom1_{place}.tif"
            f"|https://host/dgm1_{place}.tif#{east}_{north}"
        }

    def test_a_height_model_can_end_in_its_square(self, tmp_path, monkeypatch):
        ((east, north),) = CLOUDS["dom1_ni"].squares(GEO600)
        path = tmp_path / "south.tif"
        path.write_bytes(_heights((east, north), np.full((400, 1000), 90.0)))
        opened = rasterio.open
        monkeypatch.setattr(rasterio, "open", lambda _: opened(path))
        name = f"32_{east}_{north}_1_ni_2016.tif"
        link = f"https://host/dom1_{name}|https://host/dgm1_{name}#{east}_{north}"
        listed = {"dataset": "dom1_ni", "links": {"node": link}}
        with _client(_swisstopo()) as client:
            content = lidar.fetch(client, "dom1_ni", listed, "node")
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.point_count == 2 * 400 * 1000
            assert file.header.maxs[1] == north * 1000 + 399.5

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
