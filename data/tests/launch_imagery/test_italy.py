import io
import warnings
import zipfile

import httpx
import numpy as np
import pytest
from pyproj import Transformer
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box

HOST = "https://www502.regione.toscana.it"
# The photos of the test meet inside the second.
WHOLE, SHARED = (Box.of_tiles(14, x, 4220, x, 4220) for x in (17340, 17339))
EDGE = sum(SHARED.bounds[::2]) / 2
METRES = Transformer.from_crs(4326, 7791, always_xy=True)


def _sheet(side: int, *bands: int) -> bytes:
    """One of 10 km to the ``side`` of the edge, which does not say its place."""
    east, north = METRES.transform(EDGE, SHARED.bounds[3])
    place = f"100\n0\n0\n-100\n{east + min(side, 0) * 10_000 + 50}\n{north + 5000}"
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with memory.open(
            driver="GTiff", width=100, height=100, count=4, dtype="uint8"
        ) as file:
            file.write(
                np.full((4, 100, 100), 1, np.uint8) * np.reshape(bands, (4, 1, 1))
            )
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("a.tfw", place)
            archive.writestr("a.tif", memory.read())
    return out.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch) -> httpx.Client:
    monkeypatch.setattr(aerial, "CACHE_DIR", tmp_path)
    sheets = {
        "/east.zip": _sheet(1, 50, 60, 70, 200),
        "/west.zip": _sheet(-1, 5, 6, 7, 20),
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path in sheets:
            return httpx.Response(200, content=sheets.pop(request.url.path))
        asked = request.url.params
        assert asked["map"] == "wmscartoteca"
        if asked["LAYERS"] != "rt_cartoteca.ofc5k_2024_2025":
            return httpx.Response(200, text="<ServiceException/>")
        west, _, east, _ = map(float, asked["BBOX"].split(","))
        name = "east" if (west + east) / 2 > EDGE else "west"
        return httpx.Response(200, text=f'<a href="{HOST}/{name}.zip">TIFF</a>')

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_a_tile_can_be_on_two_files(client):
    read = aerial.reader(sites._tuscany(2024, ("Q4",)), client, WHOLE)
    colour, infrared = read(WHOLE)
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
    assert (infrared == np.array([60, 200])[:, None, None]).all()
    colour, infrared = read(SHARED)
    middle = colour.shape[2] // 2
    assert (colour[0, :, : middle - 200] == 5).all()
    assert (colour[0, :, middle + 200 :] == 50).all()
    assert colour[3].all()


def test_a_year_without_sheets_is_an_error(client):
    with pytest.raises(DownloadError):
        aerial.reader(sites._tuscany(2020, ("Q4",)), client, WHOLE)


def test_an_error_beside_the_middle_is_no_hole(client):
    good = client._transport.handler

    def answer(request: httpx.Request) -> httpx.Response:
        box = request.url.params.get("BBOX")
        if box and float(box.split(",")[0]) < SHARED.bounds[0] + 1e-3:
            return httpx.Response(200, text="<ServiceException/>")
        return good(request)

    broken = httpx.Client(transport=httpx.MockTransport(answer))
    read = aerial.reader(sites._tuscany(2024, ("Q4",)), broken, WHOLE)
    with pytest.raises(DownloadError):
        read(SHARED)
