"""The photos and the lidars of Australia."""

import io

import httpx
import laspy
import numpy as np
import pytest
from PIL import Image
from pyproj import CRS, Transformer

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import act, lidar

TIDBINBILLA = Box.of_tiles(14, 29945, 11414, 29945, 11414)
DISH = Box.over(14, 148.9812, -35.4025, 148.9814, -35.4023)
NOTHING = np.array([], object)
NAME = "ACT2015_4ppm-C3-AHD_6786080_55_0002_0002"


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


def test_puts_each_tile_of_the_photo_on_the_ground_it_shows():
    """Tiles whose red is their easting, and none north of the middle."""
    west, south, east, north = TIDBINBILLA.bounds
    to_grid = Transformer.from_crs("EPSG:4326", "EPSG:7855", always_xy=True)
    middle = to_grid.transform((west + east) / 2, (south + north) / 2)
    side = aerial._ACT_SIDE * aerial._ACT_METRES

    def answer(request: httpx.Request) -> httpx.Response:
        assert "ACT_Aerial_Imagery_202512/MapServer/tile/12/" in request.url.path
        row, column = map(int, request.url.path.split("/")[-2:])
        if 6_113_000 - row * side > middle[1] + side:
            return httpx.Response(404)
        across = 657_000 + (column + np.arange(512) / 512) * side
        pixels = np.full((512, 512, 3), 90, np.uint8)
        pixels[..., 0] = np.clip((across - middle[0]) / 10 + 128, 0, 255)
        file = io.BytesIO()
        Image.fromarray(pixels).save(file, "png")
        return httpx.Response(200, content=file.getvalue())

    photo = sites._ACT_2025
    (colour,) = aerial.reader(photo, _client(answer), TIDBINBILLA)(TIDBINBILLA)
    box = TIDBINBILLA.at(photo.level)
    assert colour.shape == (4, *box.shape)
    row = box.shape[0] * 3 // 4
    columns = np.arange(0, box.shape[1], 100)
    lon = west + (columns + 0.5) * box.step
    lat = np.full(lon.shape, north - (row + 0.5) * box.step)
    eastings, _ = to_grid.transform(lon, lat)
    expected = (eastings - middle[0]) / 10 + 128
    assert np.abs(colour[0, row, columns] - expected).max() < 2
    assert colour[3, row].all()
    assert not colour[:, : box.shape[0] // 4].any()


@pytest.mark.parametrize(
    ("photo", "block", "start"),
    [
        (
            sites._nsw(2011, 0.5, ("Q2",)),
            (29952, 11038),
            f"{aerial._NSW}/MapServer/tile/18/",
        ),
        (
            sites._tasmania(2022, ("Q1",)),
            (29803, 12091),
            f"{aerial._TASMANIA}/AerialPhoto2023/MapServer/tile/18/",
        ),
    ],
)
def test_a_state_has_the_tiles_of_a_web_map(photo, block, start, monkeypatch):
    """Tiles whose red is their row."""
    monkeypatch.setattr(aerial, "_STATES_PACE", 0)
    ground = Box.of_tiles(14, *block, *block)
    _, south, _, north = ground.bounds
    y = (1 - np.arcsinh(np.tan(np.radians([north, south]))) / np.pi) / 2 * 2**18

    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert url.startswith(start)
        row = int(url.removeprefix(start).split("/")[0])
        file = io.BytesIO()
        Image.new("RGB", (256, 256), (row - int(y[0]), 90, 90)).save(file, "png")
        return httpx.Response(200, content=file.getvalue())

    (colour,) = aerial.reader(photo, _client(answer), ground)(ground)
    assert colour[3].all()
    # A pixel at an edge can be of the next tile.
    assert colour[0, 5, 5] <= 1
    assert abs(int(colour[0, -5, 5]) - (int(y[1]) - int(y[0]))) <= 1


class TestLidar:
    @pytest.fixture
    def las(self) -> bytes:
        """A point of the ground and one over it, on the datum of 1994."""
        header = laspy.LasHeader(version="1.4", point_format=6)
        header.scales, header.offsets = np.full(3, 0.001), np.array([7e5, 6e6, 0])
        header.add_crs(CRS("EPSG:28355"))
        cloud = laspy.LasData(header)
        cloud.x = np.array([679_928.0, 679_930])
        cloud.y = np.array([6_080_529.0, 6_080_530])
        cloud.z, cloud.classification = np.array([672.5, 730]), np.array([2, 6])
        file = io.BytesIO()
        cloud.write(file)
        return file.getvalue()

    def _host(self, las: bytes, monkeypatch) -> httpx.Client:
        monkeypatch.setattr(act, "_PART", 100)

        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("catalog.xml"):
                page = f'<dataset name="{NAME}.las" ID="1"><dataset name="a.las">'
                return httpx.Response(200, text=page)
            assert request.url.path.endswith(f"/AHD/{NAME}.las")
            first, last = map(int, request.headers["Range"][6:].split("-"))
            assert last - first < 100
            return httpx.Response(
                206,
                content=las[first : last + 1],
                headers={"Content-Range": f"bytes {first}-{last}/{len(las)}"},
            )

        return _client(answer)

    def test_a_file_comes_in_parts_and_on_the_datum_of_the_photo(
        self, las, monkeypatch, tmp_path
    ):
        client = self._host(las, monkeypatch)
        listed = lidar.listing(client, act.DATASET, [DISH], NOTHING)
        assert listed["nodes"] == lidar.nodes_over(listed, DISH) == [NAME]
        path = tmp_path / "cloud.laz"
        path.write_bytes(lidar.fetch(client, act.DATASET, listed, NAME))
        with laspy.open(path) as file:
            assert file.header.are_points_compressed
            assert file.header.parse_crs() == CRS("EPSG:7855")
            cloud = file.read()
        # Australia moved north-east by some 7 cm a year from 1994 to 2020.
        assert cloud.x[0] - 679_928 == pytest.approx(0.53, abs=0.01)
        assert cloud.y[0] - 6_080_529 == pytest.approx(1.42, abs=0.01)
        ((_, _, height, ground),) = lidar.points([path], DISH.grown(40))
        assert height.tolist() == [672.5, 730]
        assert ground.tolist() == [True, False]

    def test_ground_out_of_the_territory_is_an_error(self, las, monkeypatch):
        client = self._host(las, monkeypatch)
        sydney = Box.over(14, 151.2, -33.86, 151.21, -33.85)
        with pytest.raises(DownloadError):
            lidar.listing(client, act.DATASET, [sydney], NOTHING)
