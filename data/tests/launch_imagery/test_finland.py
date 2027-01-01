import io

import httpx
import laspy
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from space_map_data.launch_imagery import aerial, sites, squares
from space_map_data.launch_imagery.cap import NorthCap
from space_map_data.launch_imagery.structures import lidar

IN_THE_MIDDLE = NorthCap.around([(24.3445, 60.2409)], 1, 14)
FOLDER = "index/geodata/mml"


@pytest.mark.parametrize(
    ("sheet", "corner"),
    [
        ("L4113H", (350_000, 6_672_000)),
        ("L4132A", (356_000, 6_678_000)),
        ("L3324E2", (248_000, 6_705_000)),
        ("U4344C", (482_000, 7_470_000)),
    ],
)
def test_the_place_is_in_the_name_of_a_sheet(sheet, corner):
    east, north = squares._sheet(sheet)
    assert (east + squares._NLS_START, north) == corner
    assert not east % 3000 and not north % 3000


def _mirror(contents: dict[str, bytes]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path.partition(f"{FOLDER}/")[2]
        return httpx.Response(200, content=contents[path])

    agent = {"User-Agent": "agent"}
    return httpx.Client(transport=httpx.MockTransport(answer), headers=agent)


def _photo(*bands: int) -> bytes:
    with MemoryFile(ext="jp2") as memory:
        with memory.open(
            driver="JP2OpenJPEG",
            width=600,
            height=600,
            count=3,
            dtype="uint8",
            crs="EPSG:3067",
            transform=from_origin(350_000, 6_684_000, 10, 10),
            QUALITY="100",
            REVERSIBLE="YES",
        ) as file:
            file.write(np.full((3, 600, 600), np.array(bands)[:, None, None], "uint8"))
        return memory.read()


def test_the_photo_is_that_of_its_year():
    folder = "orto/normal_color_3067"
    there = {
        f"{folder}/mara_v_25000_50/{year}/L41/02m/1/L4114G.jp2": _photo(*bands)
        for year, bands in ((2010, (1, 2, 3)), (2024, (50, 60, 70)), (2030, (4, 5, 6)))
    }
    grey = f"{folder}/mara_mv_20000_50/2024/L41/10m/1/L4114G.jp2"
    index = "   ".join(f"mml/{path}" for path in (*there, grey)).encode()
    with _mirror(there | {f"{folder}/ortho_all.dbf": index}) as client:
        read = aerial.reader(sites._nls(2024, ("Q2",)), client, IN_THE_MIDDLE)
        (colour,) = read(IN_THE_MIDDLE)
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()


def test_the_lidar_has_a_file_for_a_quarter_of_a_sheet():
    folder = "laserkeilaus/2008_latest"
    files = [f"{folder}/{year}/L411/1/L4114G4.laz" for year in (2008, 2020)]
    index = "   ".join(f"mml/{path}" for path in files).encode()
    ground = NorthCap.around([(24.358, 60.249)], 1, 20)
    nothing = np.array([], object)
    with _mirror({f"{folder}/2008_latest.dbf": index}) as client:
        listed = lidar.listing(client, "nls_laser-2008", [ground], nothing)
    assert listed["nodes"] == ["2008_117_2227"]
    assert lidar.nodes_over(listed, ground) == listed["nodes"]
    assert listed["links"]["2008_117_2227"].partition("#")[0].endswith(files[0])


def test_a_cloud_of_the_first_format_can_be_kept():
    made = laspy.create(point_format=1, file_version="1.2")
    made.x, made.y, made.z = np.array([[350_010.0], [6_680_010.0], [50.0]])
    out = io.BytesIO()
    made.write(out)
    old = bytearray(out.getvalue())
    old[25] = 0  # the minor version
    with laspy.open(io.BytesIO(lidar._placed(bytes(old), "EPSG:3067", bare=True))) as f:
        assert str(f.header.version) == "1.2"
        assert f.read().x[0] == 350_010
