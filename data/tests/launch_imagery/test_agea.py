import io

import httpx
import numpy as np
import pytest
from PIL import Image

from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box

NOTO = Box.of_tiles(14, 17747, 4835, 17747, 4835)
MATERA = Box.of_tiles(14, 17904, 4491, 17904, 4491)
MALARGUE = Box.of_tiles(14, 10049, 11419, 10049, 11419)
TICAN = Box.of_tiles(14, 17635, 4069, 17635, 4069)
CORDOBA = Box.of_tiles(14, 10540, 11051, 10540, 11051)


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


def _png(pixels: np.ndarray) -> httpx.Response:
    file = io.BytesIO()
    Image.fromarray(pixels).save(file, "png")
    return httpx.Response(200, content=file.getvalue())


def test_agea_has_its_rows_before_its_columns(monkeypatch):
    """Tiles whose red is their longitude."""
    monkeypatch.setattr(aerial, "_AGEA_PACE", 0)
    west, _, east, _ = NOTO.bounds

    def answer(request: httpx.Request) -> httpx.Response:
        assert "Ortofoto_AgEA_2022/ImageServer/WMTS" in request.url.path
        zoom, _, column = map(int, request.url.path.split("/")[-3:])
        lon = (column + np.arange(256) / 256) / 2**zoom * 360 - 180
        pixels = np.full((256, 256, 4), 255, np.uint8)
        pixels[..., 0] = np.clip((lon - west) / (east - west) * 200 + 20, 0, 255)
        return _png(pixels)

    read = aerial.reader(sites._agea(2022, ("Q3",)), _client(answer), NOTO)
    (colour,) = read(NOTO)
    height, width = NOTO.at(16).shape
    assert colour.shape == (4, height, width)
    expected = np.arange(width) / width * 200 + 20
    assert np.abs(colour[0, height // 2] - expected).max() < 2
    assert colour[3].all()


@pytest.mark.parametrize(
    ("photo", "ground", "layer"),
    [
        (sites._BASILICATA_2013, MATERA, "OI.OrthoimageCoverage"),
        (
            sites._MALARGUE_2014,
            MALARGUE,
            "ortomosaicos_fotogrametria:malargue_2014",
        ),
        (sites._DGU_2020, TICAN, "OI.OrthoimageCoverage"),
        (
            sites._GRAN_CORDOBA_2016,
            CORDOBA,
            "ortomosaicos_fotogrametria:gran_cordoba_2016",
        ),
    ],
)
def test_the_layer_of_a_photo_without_infrared(photo, ground, layer):
    asked = set()

    def answer(request: httpx.Request) -> httpx.Response:
        asked.add(request.url.params["LAYERS"])
        size = int(request.url.params["HEIGHT"]), int(request.url.params["WIDTH"])
        return _png(np.full((*size, 4), (10, 20, 30, 255), np.uint8))

    (colour,) = aerial.reader(photo, _client(answer), ground)(ground)
    assert asked == {layer}
    assert (colour[:3] == np.array([10, 20, 30])[:, None, None]).all()
    assert colour[3].all()
    assert not photo.has_infrared


def test_what_the_host_left_out_is_asked_for_again():
    """The first picture of each window lacks a part."""
    seen = set()

    def answer(request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        size = int(asked["HEIGHT"]), int(asked["WIDTH"])
        pixels = np.full((*size, 4), (10, 20, 30, 255), np.uint8)
        if asked["BBOX"] not in seen:
            pixels[100:300, 200:400] = 0
        seen.add(asked["BBOX"])
        return _png(pixels)

    read = aerial.reader(sites._GRAN_CORDOBA_2016, _client(answer), CORDOBA)
    (colour,) = read(CORDOBA)
    assert (colour[:3] == np.array([10, 20, 30])[:, None, None]).all()
    assert colour[3].all()


def test_basilicata_is_black_where_it_has_no_photo():
    """Black in the east, and a black roof in the west."""
    _, _, east, _ = MATERA.bounds
    edge = (MATERA.bounds[0] + east) / 2

    def answer(request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        left, _, right, _ = map(float, asked["BBOX"].split(","))
        height, width = int(asked["HEIGHT"]), int(asked["WIDTH"])
        pixels = np.full((height, width, 4), (10, 20, 30, 255), np.uint8)
        pixels[:, np.linspace(left, right, width) > edge, :3] = 0
        pixels[20:24, 20:24, :3] = 0
        return _png(pixels)

    photo = sites._BASILICATA_2013
    (colour,) = aerial.reader(photo, _client(answer), MATERA)(MATERA)
    middle = colour.shape[2] // 2
    assert colour[3, :, : middle - 20].all()
    assert not colour[3, :, middle + 20 :].any()
