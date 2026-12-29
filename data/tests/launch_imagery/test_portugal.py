import io

import httpx
import numpy as np
import pytest
from PIL import Image

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box

LISBON = Box.of_tiles(14, 15547, 4668, 15547, 4668)
COLOURS: dict[str, tuple[int, ...]] = {
    "Ortos2025-RGB": (50, 60, 70, 255),
    "Ortos2025-IRG": (200, 50, 60, 255),
}


def _client(colours: dict[str, tuple[int, ...]]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        assert request.url.path == "/wms/ortos2025"
        file = io.BytesIO()
        size = int(asked["WIDTH"]), int(asked["HEIGHT"])
        Image.new("RGBA", size, colours[asked["LAYERS"]]).save(file, "png")
        return httpx.Response(200, content=file.getvalue())

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_the_near_infrared_is_in_a_layer_of_its_own():
    with _client(COLOURS) as client:
        read = aerial.reader(sites._dgt(2025, ("Q2",)), client, LISBON)
        colour, infrared = read(LISBON)
    assert (colour == np.array([50, 60, 70, 1])[:, None, None]).all()
    assert (infrared == np.array([60, 200])[:, None, None]).all()


def test_ground_that_the_year_does_not_show_is_an_error():
    with (
        _client({"Ortos2025-RGB": (9, 9, 9, 0)}) as client,
        pytest.raises(DownloadError),
    ):
        aerial.reader(sites._dgt(2025, ("Q2",)), client, LISBON)
