import io
import json
import zipfile

import httpx
import laspy
import numpy as np
import pytest
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.squares import CLOUDS
from space_map_data.launch_imagery.structures import credits, lidar
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles

ONDREJOV = Box.over(14, 14.781, 49.9151, 14.7811, 49.9152)
# The kilometres of its square.
EAST, NORTH = 484, 5528
PLACE = f"{EAST}_{NORTH}"
CLOUD = "dmpok_cz-2025"


def _archive(**files: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for ending, content in files.items():
            archive.writestr(f"{PLACE}.{ending}", content)
    return out.getvalue()


def _raster(values: np.ndarray, metres: float, **more) -> bytes:
    with MemoryFile() as memory:
        with memory.open(
            width=values.shape[2],
            height=values.shape[1],
            count=len(values),
            dtype=values.dtype,
            transform=from_origin(EAST * 1000, (NORTH + 2) * 1000, metres, metres),
            **more,
        ) as file:
            file.write(values)
        return memory.read()


@pytest.fixture
def photo() -> bytes:
    """One that does not say its place, beside files that do."""
    colours = np.full((3, 500, 500), 1, np.uint8)
    colours *= np.array([50, 60, 70], np.uint8)[:, None, None]
    picture = _raster(
        colours, 1, driver="JP2OpenJPEG", QUALITY=100, REVERSIBLE="YES", GMLJP2="NO"
    )
    place = 4, 0, 0, -4, EAST * 1000 + 2, NORTH * 1000 + 1998
    return _archive(jp2=picture, j2w="\n".join(map(str, place)).encode(), gml=b"")


@pytest.fixture
def surface() -> bytes:
    heights = np.full((1, 400, 400), 540, np.float32)
    # The pixel in the north-west corner, and one that it lacks.
    heights[0, 0, 0], heights[0, 5, 5] = 550, -9999
    return _archive(
        tif=_raster(heights, 5, driver="GTiff", crs="EPSG:25833", nodata=-9999)
    )


@pytest.fixture
def ground() -> bytes:
    """A slope that falls a metre in a hundred to the east."""
    cloud = laspy.LasData(laspy.LasHeader(version="1.4", point_format=6))
    cloud.header.scales = np.full(3, 0.01)
    x, y = np.meshgrid([0, 700, 2000], [0, 900, 2000])
    cloud.x, cloud.y = EAST * 1000.0 + x.ravel(), NORTH * 1000.0 + y.ravel()
    cloud.z = 530 - x.ravel() / 100
    out = io.BytesIO()
    cloud.write(out, do_compress=True)
    return _archive(laz=out.getvalue())


def _cuzk(asked: list[str], year: int = 2025, **folders: bytes) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/query"):
            field = request.url.params["outFields"]
            rows = [{"attributes": {field: str(year)}}]
            return httpx.Response(200, json={"features": rows})
        asked.append(request.url.path)
        (content,) = (v for k, v in folders.items() if f"/{k}" in request.url.path)
        return httpx.Response(200, content=content)

    transport = httpx.MockTransport(answer)
    return httpx.Client(transport=transport, headers={"User-Agent": "agent"})


def test_a_photo_is_placed_by_its_square(photo):
    asked = []
    with _cuzk(asked, OI=photo) as client:
        read = aerial.reader(sites._cuzk(2025, ("Q2",)), client, ONDREJOV)
        (colour,) = read(ONDREJOV)
    assert asked == [f"/opendata/OI/{PLACE}.zip"]
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()


def test_a_year_that_the_index_does_not_have_is_refused():
    with _cuzk([]) as client, pytest.raises(DownloadError, match="of 2024"):
        aerial.reader(sites._cuzk(2024, ("Q2",)), client, ONDREJOV)


def test_a_cloud_is_made_from_two_height_models(surface, ground):
    asked = []
    with _cuzk(asked, DMPOK=surface, DMR5G=ground) as client:
        listed = lidar.listing(client, CLOUD, [ONDREJOV], np.array([], object))
        listed = json.loads(json.dumps(listed))
        (node,) = listed["nodes"]
        assert node == f"2025_{PLACE}"
        assert lidar.nodes_over(listed, ONDREJOV) == [node]
        content = lidar.fetch(client, CLOUD, listed, node)
    assert asked == [
        f"/opendata/{model}/epsg-3045/{PLACE}.zip" for model in ("DMPOK-TIFF", "DMR5G")
    ]
    with laspy.open(io.BytesIO(content)) as file:
        assert file.header.parse_crs() == CRS("EPSG:25833")
        cloud = file.read()
    x, y, z = (np.asarray(axis) for axis in (cloud.x, cloud.y, cloud.z))
    kinds = np.asarray(cloud.classification)
    assert np.bincount(kinds).tolist() == [0, 400 * 400 - 1, 2000 * 2000]
    (top,) = np.flatnonzero(z == 550)
    assert (x[top], y[top]) == (EAST * 1000 + 2.5, NORTH * 1000 + 1997.5)
    places = set(zip(x[kinds == 1], y[kinds == 1], strict=True))
    under = set(zip(x[kinds == 2], y[kinds == 2], strict=True))
    # Each of the surface has one of the ground.
    assert len(places & under) == 400 * 400 - 1
    slope = 530 - (x[kinds == 2] - EAST * 1000) / 100
    assert z[kinds == 2] == pytest.approx(slope, abs=0.011)


def test_a_square_of_two_kilometres_has_one_file():
    product = CLOUDS["dmpok_cz"]
    assert product.squares(ONDREJOV) == {(EAST // 2, NORTH // 2)}
    # Some two kilometres to the east.
    beside = Box.over(14, 14.809, 49.9151, 14.8091, 49.9152)
    assert product.squares(beside) == {(EAST // 2 + 1, NORTH // 2)}


def test_the_credit_of_the_heights_has_their_year(tmp_path):
    structures = Structures(lidar=CLOUD, area=(), mapped=ONDREJOV, flights=())
    assert (own := credits._own_lidar(StructureFiles(structures, tmp_path)))
    assert own["attribution"].startswith("Heights and trees: ČÚZK, 2025.")
