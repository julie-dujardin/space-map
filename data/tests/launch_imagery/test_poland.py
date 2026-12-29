import io
import json

import httpx
import laspy
import numpy as np
import pytest
from laspy.vlrs.known import WktCoordinateSystemVlr
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import credits, lidar
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import StructureFiles

TORUN = Box.over(14, 18.5627, 53.0952, 18.5628, 53.0953)
WEST, SOUTH, EAST, NORTH = TORUN.bounds
MIDDLE = (WEST + EAST) / 2
CLOUD = "laser_pl-2024"


def _member(name: str, west: float, east: float, **said: str | float) -> str:
    said["godlo"] = f"N-{west}-{east}"
    fields = "".join(
        f"<gugik:{key}>{value}</gugik:{key}>" for key, value in said.items()
    )
    return (
        "<wfs:member><gml:Envelope>"
        f"<gml:lowerCorner>{SOUTH} {west}</gml:lowerCorner>"
        f"<gml:upperCorner>{NORTH} {east}</gml:upperCorner></gml:Envelope>"
        f"{fields}<gugik:url_do_pobrania>https://files/{name}</gugik:url_do_pobrania>"
        "</wfs:member>"
    )


def _gugik(asked: list[str], *members: str, **files: bytes) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "files":
            name = request.url.path[1:].partition(".")[0]
            return httpx.Response(200, content=files[name])
        asked.append(request.url.params["TYPENAMES"])
        return httpx.Response(200, text="".join(members))

    transport = httpx.MockTransport(answer)
    return httpx.Client(transport=transport, headers={"User-Agent": "agent"})


def _photo(name: str, west: float, east: float, colours: str, metres=0.25) -> str:
    return _member(
        f"{name}.tif", west, east, kolor=colours, piksel=metres, uklad_xy="PL-1992"
    )


def _picture(west: float, east: float, *colours: int) -> bytes:
    values = np.full((3, 256, 256), 1, np.uint8)
    values *= np.array(colours, np.uint8)[:, None, None]
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=256,
            height=256,
            count=3,
            dtype="uint8",
            crs="EPSG:4326",
            transform=from_bounds(west, SOUTH, east, NORTH, 256, 256),
        ) as file:
            file.write(values)
        return memory.read()


def test_the_near_infrared_comes_from_a_file_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
    files = {
        "a": _picture(WEST, MIDDLE, 50, 60, 70),
        "b": _picture(MIDDLE, EAST, 80, 90, 100),
        "c": _picture(WEST, MIDDLE, 200, 50, 60),
        "d": _picture(MIDDLE, EAST, 210, 80, 90),
    }
    members = (
        _photo("a", WEST, MIDDLE, "RGB"),
        _photo("b", MIDDLE, EAST, "RGB"),
        _photo("c", WEST, MIDDLE, "CIR"),
        _photo("d", MIDDLE, EAST, "CIR"),
        # Finer, and with another look.
        _photo("0", WEST, EAST, "RGB", metres=0.1),
    )
    asked = []
    with _gugik(asked, *members, **files) as client:
        read = aerial.reader(sites._gugik(2025, ("Q3",)), client, TORUN)
        colour, infrared = read(TORUN)
    assert asked == ["gugik:SkorowidzOrtofomapy2025"]
    for block, west, east in (
        (colour, (50, 60, 70, 1), (80, 90, 100, 2)),
        (infrared, (60, 200), (90, 210)),
    ):
        half, blurred = block.shape[2] // 2, 8
        assert (block[:, :, : half - blurred].T == west).all()
        assert (block[:, :, half + blurred :].T == east).all()


def test_a_photo_with_colours_alone_is_refused():
    member = _photo("a", WEST, EAST, "RGB")
    with _gugik([], member) as client, pytest.raises(DownloadError, match="of 2025"):
        aerial.reader(sites._gugik(2025, ("Q3",)), client, TORUN)


def test_ground_without_near_infrared_is_refused():
    files = {
        "a": _picture(WEST, EAST, 50, 60, 70),
        "c": _picture(WEST, MIDDLE, 200, 50, 60),
    }
    members = _photo("a", WEST, EAST, "RGB"), _photo("c", WEST, MIDDLE, "CIR")
    with _gugik([], *members, **files) as client:
        read = aerial.reader(sites._gugik(2025, ("Q3",)), client, TORUN)
        with pytest.raises(DownloadError, match="near infrared"):
            read(TORUN)


@pytest.fixture
def cloud() -> bytes:
    """One whose text for the projection is empty."""
    points = laspy.LasData(laspy.LasHeader(version="1.2", point_format=3))
    points.header.vlrs.append(WktCoordinateSystemVlr(""))
    points.x, points.y, points.z = [471000.0], [582000.0], [80.0]
    out = io.BytesIO()
    points.write(out, do_compress=True)
    return out.getvalue()


@pytest.mark.parametrize(
    ("said", "crs"), [("PL-1992", "EPSG:2180"), ("PL-2000:S6", "EPSG:2177")]
)
def test_a_cloud_gets_the_projection_that_the_index_says(cloud, said, crs):
    beside = EAST + 0.01
    members = (
        _member("a.1.2.laz", WEST, EAST, uklad_xy=said),
        _member("b.laz", beside, beside + 0.01, uklad_xy=said),
    )
    asked = []
    with _gugik(asked, *members, a=cloud) as client:
        listed = lidar.listing(client, CLOUD, [TORUN], np.array([], object))
        listed = json.loads(json.dumps(listed))
        assert listed["nodes"] == lidar.nodes_over(listed, TORUN) == ["a.1.2"]
        content = lidar.fetch(client, CLOUD, listed, "a.1.2")
    assert asked == ["gugik:SkorowidzDanychPomiarowychLIDAR2024"]
    with laspy.open(io.BytesIO(content)) as file:
        assert file.header.parse_crs() == CRS(crs)
        assert np.asarray(file.read().x).tolist() == [471000.0]


def test_ground_without_a_cloud_is_refused():
    with _gugik([]) as client, pytest.raises(DownloadError, match="no points"):
        lidar.listing(client, CLOUD, [TORUN], np.array([], object))


def test_the_credit_of_a_cloud_has_its_year(tmp_path):
    structures = Structures(lidar=CLOUD, area=(), mapped=TORUN, flights=())
    assert (own := credits._own_lidar(StructureFiles(structures, tmp_path)))
    assert "GUGiK, geoportal.gov.pl, 2024." in own["attribution"]
