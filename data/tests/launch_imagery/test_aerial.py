import io
import math
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box

TANEGASHIMA = Box.of_tiles(14, 28303, 5422, 28303, 5422)
MAHIA = Box.of_tiles(14, 32573, 11765, 32573, 11765)
WESTERBORK = Box.of_tiles(14, 16985, 3375, 16985, 3375)
CALERN = Box.of_tiles(14, 17014, 4209, 17014, 4209)
PHOTO = sites._gsi(2025, ("Q3",))


def _client(answer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize(
    ("lon", "lat", "scale", "sheet"),
    [
        (177.8794, -39.2385, 5000, "BJ43_5000_0401"),
        (177.8544, -39.2716, 5000, "BJ42_5000_0510"),
        (177.8652, -39.2616, 1000, "BJ42_1000_2150"),
    ],
)
def test_a_place_in_new_zealand_is_on_its_sheet(lon, lat, scale, sheet):
    degrees = Box(20, 0, 0, 1, 1).degrees
    x, y = int((lon + 180) / degrees), int((90 - lat) / degrees)
    assert aerial.nz_sheets(Box(20, x, y, x + 1, y + 1), scale) == [sheet]


class TestSheets:
    GROUND = Box.over(14, 177.86, -39.265, 177.87, -39.26)

    def _client(self) -> httpx.Client:
        """A catalogue of three surveys, with the same two sheets each."""
        surveys = (
            "hawkes-bay/hawkes-bay_2023-2024_0.25m/rgb/2193",
            "hawkes-bay/hawkes-bay_2023-2024_0.25m/rgbnir/2193",
            "southland/invercargill_2022_0.1m/rgbnir/2193",
        )

        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/catalog.json":
                links = [
                    {"rel": "child", "href": f"./{survey}/collection.json"}
                    for survey in surveys
                ]
            else:
                names = ("BJ42_10000_0305", "BJ42_10000_0101")
                links = [{"rel": "item", "href": f"./{name}.json"} for name in names]
            return httpx.Response(200, json={"links": links})

        return _client(answer)

    @pytest.mark.parametrize(
        ("region", "year", "metres", "folder"),
        [
            ("hawkes-bay", 2023, 0.25, "hawkes-bay/hawkes-bay_2023-2024_0.25m"),
            ("invercargill", 2022, 0.1, "southland/invercargill_2022_0.1m"),
        ],
    )
    def test_have_the_scale_of_their_names(self, region, year, metres, folder):
        photo = sites._linz(region, year, metres, ("Q1",), "a council")
        with self._client() as client:
            (link,) = aerial._sheets(photo, client, self.GROUND)(self.GROUND)
            assert link.endswith(f".com/{folder}/rgbnir/2193/BJ42_10000_0305.tiff")
            with pytest.raises(DownloadError):
                aerial._sheets(photo, client, Box.over(14, 176, -39.3, 176.1, -39.2))

    def test_a_year_without_a_survey_is_refused(self):
        photo = sites._linz("invercargill", 2016, 0.1, ("Q1",), "a council")
        with self._client() as client, pytest.raises(DownloadError, match="_2016"):
            aerial._sheets(photo, client, self.GROUND)


def test_the_newer_file_of_a_quarter_of_a_sheet_comes_first():
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("stac/noaa_item_collection_m9668.json")
        names = ("m_1_ne_20220328", "m_1_ne_20221110", "m_2_nw_20220428")
        items = [
            {
                "id": name,
                "bbox": [-155.5, 19.8, -155.4, 19.9]
                if at < 2
                else [-155, 19, -154, 20],
                "assets": {"data": {"href": name}},
            }
            for at, name in enumerate(names)
        ]
        return httpx.Response(200, json={"features": items})

    photo = sites._naip(2022, 16, 0.6, ("Q4",), sites.NAIP_HAWAII)
    ground = Box.over(14, -155.47, 19.82, -155.46, 19.83)
    with _client(answer) as client:
        links = [*aerial._quarters(photo, client, ground)(ground)]
        assert links == ["m_1_ne_20221110", "m_1_ne_20220328"]
        with pytest.raises(DownloadError):
            aerial._quarters(photo, client, Box.over(14, -157, 21, -156.9, 21.1))


class TestTiles:
    @pytest.fixture(autouse=True)
    def _no_waiting(self, monkeypatch):
        monkeypatch.setattr(aerial, "_GSI_PACE", 0)
        monkeypatch.setattr(aerial, "_GSI_RETRY", 0)

    def test_puts_each_tile_on_the_ground_it_shows(self):
        """Tiles whose red is their longitude, and none past the middle."""
        west, _, east, _ = TANEGASHIMA.bounds
        middle = (west + east) / 2

        def answer(request: httpx.Request) -> httpx.Response:
            zoom, column, _ = request.url.path.removesuffix(".png").split("/")[-3:]
            lon = (int(column) + np.arange(256) / 256) / 2 ** int(zoom) * 360 - 180
            if lon[0] > middle:
                return httpx.Response(404)
            pixels = np.full((256, 256, 4), 255, np.uint8)
            pixels[..., 0] = np.clip((lon - west) / (east - west) * 200 + 20, 0, 255)
            file = io.BytesIO()
            Image.fromarray(pixels).save(file, "png")
            return httpx.Response(200, content=file.getvalue())

        (colour,) = aerial.reader(PHOTO, _client(answer), TANEGASHIMA)(TANEGASHIMA)
        height, width = TANEGASHIMA.at(15).shape
        assert colour.shape == (4, height, width)
        expected = np.arange(width // 2 - 8) / width * 200 + 20
        assert np.abs(colour[0, height // 2, : width // 2 - 8] - expected).max() < 2
        assert colour[3, :, : width // 2 - 8].all()
        assert not colour[:, :, -width // 4 :].any()

    def test_a_host_that_fails_is_not_ground_without_a_photo(self):
        read = aerial.reader(
            PHOTO, _client(lambda request: httpx.Response(503)), TANEGASHIMA
        )
        with pytest.raises(DownloadError, match="HTTP 503"):
            read(TANEGASHIMA)


class TestWindows:
    PHOTO = sites._pnoa(2024, 0.2, ("Q2",))
    LA_PALMA = Box.of_tiles(14, 14755, 5574, 14755, 5574)

    @pytest.fixture(autouse=True)
    def _no_waiting(self, monkeypatch):
        monkeypatch.setattr(aerial, "_WMS_RETRY", 0)

    def test_puts_each_window_on_the_ground_it_shows(self):
        """Windows whose red is their longitude and green their latitude, and no
        photo in the west."""
        west, south, east, north = self.LA_PALMA.bounds
        middle = (west + east) / 2

        def answer(request: httpx.Request) -> httpx.Response:
            asked = request.url.params
            assert asked["LAYERS"] == "PNOA2024"
            left, bottom, right, top = map(float, asked["BBOX"].split(","))
            width, height = int(asked["WIDTH"]), int(asked["HEIGHT"])
            assert max(width, height) <= 1024
            lon = np.linspace(left, right, width)
            lat = np.linspace(top, bottom, height)
            pixels = np.zeros((height, width, 4), np.uint8)
            pixels[..., 0] = (lon - west) / (east - west) * 250
            pixels[..., 1] = ((lat - south) / (north - south) * 250)[:, None]
            pixels[..., 3] = (lon > middle) * 255
            file = io.BytesIO()
            Image.fromarray(pixels).save(file, "png")
            return httpx.Response(200, content=file.getvalue())

        read = aerial.reader(self.PHOTO, _client(answer), self.LA_PALMA)
        (colour,) = read(self.LA_PALMA)
        height, width = self.LA_PALMA.at(16).shape
        assert colour.shape == (4, height, width)
        x, y = np.arange(width), np.arange(height)
        half = width // 2 + 2
        assert np.abs(colour[0, 9, half:] - x[half:] / width * 250).max() < 2
        assert np.abs(colour[1, :, -9] - (1 - y / height) * 250).max() < 2
        assert colour[3, :, half:].all()
        assert not colour[:, :, : half - 4].any()

    def test_a_year_without_the_region_is_refused(self):
        file = io.BytesIO()
        Image.new("RGBA", (16, 16)).save(file, "png")
        client = _client(lambda _: httpx.Response(200, content=file.getvalue()))
        with pytest.raises(DownloadError, match="no PNOA of 2024"):
            aerial.reader(self.PHOTO, client, self.LA_PALMA)

    def test_a_failed_window_is_asked_for_at_another_address(self):
        """The cache of the host answers the first one with the same error."""
        file = io.BytesIO()
        Image.new("RGBA", (16, 16), (9, 9, 9, 255)).save(file, "png")
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url)
            if asked.count(request.url) > 1 or len(asked) == 1:
                return httpx.Response(500)
            return httpx.Response(200, content=file.getvalue())

        aerial.reader(self.PHOTO, _client(answer), self.LA_PALMA)
        assert len(asked) == 2

    def test_an_error_with_the_status_of_a_picture_is_an_error(self):
        client = _client(lambda _: httpx.Response(200, content=b"<ServiceException>"))
        with pytest.raises(DownloadError, match="ServiceException"):
            aerial.reader(self.PHOTO, client, self.LA_PALMA)


class TestOrthos:
    PHOTO = sites._bd_ortho(2023, ("Q3",))

    def _read(self, newest: int, has: set[str]) -> tuple[list[np.ndarray], set[str]]:
        """A block of a service whose layers ``has`` have a photo, white in the west
        and with a white roof in each window, and the layers asked for."""
        west, _, east, _ = CALERN.bounds
        asked = set()

        def answer(request: httpx.Request) -> httpx.Response:
            query = request.url.params
            if query["SERVICE"] == "WFS":
                assert "INTERSECTS(geom,POLYGON((43.7" in query["CQL_FILTER"]
                parts = [{"properties": {"pva": newest}}] * 2
                return httpx.Response(200, json={"features": parts})
            layer = query["LAYERS"].removeprefix("ORTHOIMAGERY.ORTHOPHOTOS")
            asked.add(layer)
            assert query["CRS"] == "CRS:84"
            left, _, right, _ = map(float, query["BBOX"].split(","))
            width, height = int(query["WIDTH"]), int(query["HEIGHT"])
            assert max(width, height) <= 1024
            share = np.linspace(left - west, right - west, width) / (east - west)
            pixels = np.full((height, width, 3), 255, np.uint8)
            if layer in has:
                shown = (200, 90, 80) if "IRC" in layer else (90, 80, 70)
                pixels[:, share > 0.25] = shown
                # The first corner of a window.
                pixels[:4, :4] = 255
            file = io.BytesIO()
            Image.fromarray(pixels).save(file, "png")
            return httpx.Response(200, content=file.getvalue())

        read = aerial.reader(self.PHOTO, _client(answer), CALERN)
        return read(CALERN), asked

    @pytest.mark.parametrize(
        ("newest", "layers"),
        [(2023, {"", ".IRC"}), (2026, {"2023", ".IRC.2023"})],
    )
    def test_the_newest_photo_is_in_the_layers_of_today(self, newest, layers):
        (colour, infrared), asked = self._read(newest, layers)
        assert asked == layers
        height, width = CALERN.at(16).shape
        assert colour.shape == (4, height, width)
        assert infrared.shape == (2, *CALERN.at(15).shape)
        assert colour[:, 9, -9].tolist() == [90, 80, 70, 1]
        assert infrared[:, 9, -9].tolist() == [80, 200]

    def test_white_is_no_photo_but_on_a_roof(self):
        (colour, infrared), _ = self._read(2023, {"", ".IRC"})
        height, width = colour.shape[1:]
        assert not colour[:, :, : width // 4 - 4].any()
        assert not infrared[:, :, : width // 8 - 4].any()
        assert colour[:, height // 2 + 1, width // 2 + 1].tolist() == [255] * 3 + [1]
        assert colour[3, :, width // 4 + 16 :].all()

    def test_a_year_without_the_department_is_refused(self):
        with pytest.raises(DownloadError, match="no bd-ortho of 2023"):
            self._read(2026, set())


_SIDES = "WIDTH", "HEIGHT"
_SPRING = "/arcgis/services/IMAGERIE/ORTHO_2026_PRINTEMPS"


class TestLayered:
    @pytest.mark.parametrize(
        "photo, colours, false_colours",
        [
            (
                sites._ortho_hr(2025, ("Q1",)),
                "/hwh/luchtfotorgb/wms/v1_0 2025_orthoHR",
                "/hwh/luchtfotocir/wms/v1_0 2025_orthoHRIR",
            ),
            (
                sites._printemps(2026, ("Q2",)),
                f"{_SPRING}/MapServer/WMSServer 0",
                f"{_SPRING}_IR/MapServer/WMSServer 0",
            ),
            (
                sites._omz(2024, ("Q3",)),
                "/OMZ/wms OMZRGB24VL",
                "/OMZ/wms OMZNIR24VL",
            ),
        ],
    )
    def test_its_near_infrared_is_in_another_layer(self, photo, colours, false_colours):
        def answer(request: httpx.Request) -> httpx.Response:
            query = request.url.params
            assert query["FORMAT"] == "image/jpeg"
            shown = {colours: (90, 80, 70), false_colours: (200, 90, 80)}[
                f"{request.url.path} {query['LAYERS']}"
            ]
            size = int(query["WIDTH"]), int(query["HEIGHT"])
            file = io.BytesIO()
            Image.new("RGB", size, shown).save(file, "jpeg", quality=100)
            return httpx.Response(200, content=file.getvalue())

        colour, infrared = aerial.reader(photo, _client(answer), WESTERBORK)(WESTERBORK)
        assert colour[3].all()
        assert colour[:3, 9, 9].tolist() == pytest.approx([90, 80, 70], abs=2)
        assert infrared[:, 9, 9].tolist() == pytest.approx([80, 200], abs=2)

    def test_a_blurred_edge_of_the_photo_is_no_photo(self):
        west, _, east, _ = WESTERBORK.bounds

        def answer(request: httpx.Request) -> httpx.Response:
            left, _, right, _ = map(float, request.url.params["BBOX"].split(","))
            width, height = (int(request.url.params[side]) for side in _SIDES)
            share = np.linspace(left - west, right - west, width) / (east - west)
            row = np.full((width, 3), 255, np.uint8)
            row[share > 0.249] = 252
            row[share > 0.25] = 90
            file = io.BytesIO()
            Image.fromarray(np.tile(row, (height, 1, 1))).save(file, "png")
            return httpx.Response(200, content=file.getvalue())

        photo = sites._ortho_hr(2025, ("Q1",))
        colour, _ = aerial.reader(photo, _client(answer), WESTERBORK)(WESTERBORK)
        assert colour[0].max() == 90
        assert colour[3, :, colour.shape[2] // 4 + 16 :].all()


class TestFromFiles:
    def test_the_first_file_with_data_shows(self, tmp_path, monkeypatch):
        """Two files of New Zealand's grid, the first with a hole."""
        monkeypatch.setattr(aerial, "GDAL", {})
        photo = sites._PICTURED["mahia"].photo
        west, south, east, north = transform_bounds(
            MAHIA.crs, "EPSG:2193", *MAHIA.bounds
        )
        side = math.ceil(max(east - west, north - south) / 8)
        links = []
        for number, red in enumerate((50, 200)):
            bands = np.full((5, side, side), 255, np.uint8)
            bands[:4] = np.array([red, 100, 90, 30 + number])[:, None, None]
            if number == 0:
                bands[:, :, : side // 2] = 0
            links.append(str(tmp_path / f"{number}.tiff"))
            with rasterio.open(
                links[-1],
                "w",
                driver="GTiff",
                width=side,
                height=side,
                count=5,
                dtype="uint8",
                crs="EPSG:2193",
                transform=from_origin(west, north, 8, 8),
            ) as file:
                file.colorinterp = [
                    ColorInterp.red,
                    ColorInterp.green,
                    ColorInterp.blue,
                    ColorInterp.undefined,
                    ColorInterp.alpha,
                ]
                file.write(bands)
        opened = rasterio.open
        monkeypatch.setattr(
            rasterio, "open", lambda path: opened(path.removeprefix("/vsicurl/"))
        )
        colour, infrared = aerial._from_files(
            photo, "agent", lambda tile: iter(links), MAHIA
        )
        rows, columns = (side // 2 for side in colour.shape[1:])
        assert (colour[[0, 3], rows, columns // 2] == (200, 2)).all()
        assert (colour[[0, 3], rows, columns * 3 // 2] == (50, 1)).all()
        rows, columns = (side // 2 for side in infrared.shape[1:])
        assert (infrared[:, rows, columns // 2] == (100, 31)).all()
        assert (infrared[:, rows, columns * 3 // 2] == (100, 30)).all()


def test_a_photo_without_infrared_has_its_alpha_last(tmp_path, monkeypatch):
    monkeypatch.setattr(aerial, "GDAL", {})
    west, _, _, north = MAHIA.bounds
    path = str(tmp_path / "ngs.tif")
    bands = np.full((4, 100, 100), 90, np.uint8)
    bands[3] = 255
    bands[:, :, 50:] = 0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=100,
        height=100,
        count=4,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(west, north, MAHIA.degrees * 2, MAHIA.degrees * 2),
        photometric="RGB",
        alpha="yes",
    ) as file:
        file.write(bands)
    opened = rasterio.open
    monkeypatch.setattr(
        rasterio, "open", lambda path: opened(path.removeprefix("/vsicurl/"))
    )
    (colour,) = aerial._from_files(
        sites._NGS_2026, "agent", lambda tile: iter([path]), MAHIA
    )
    seen = 100 * MAHIA.at(sites._NGS_2026.level).shape[1] // MAHIA.shape[1]
    assert (colour[:3, seen // 2, seen // 2] == 90).all()
    assert colour[3, seen // 2, seen // 2] and not colour[3, seen // 2, -1]


def test_a_square_of_the_ngs_has_the_name_of_its_north_west_corner():
    # Two files that the host has, side by side.
    side = 1 / aerial._NGS_SIDE
    west, north = -97.175, 26.0
    box = SimpleNamespace(
        bounds=(west + side / 4, north - side / 2, west + side * 1.5, north - side / 4)
    )
    assert aerial.ngs_squares(box) == ["0971030w260000n", "0970945w260000n"]  # ty: ignore[invalid-argument-type] -- only its bounds are read


def test_an_infrared_that_says_it_is_alpha_is_a_band(tmp_path):
    path = str(tmp_path / "naip.tif")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=8,
        height=8,
        count=4,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(0, 8, 1, 1),
        photometric="RGB",
        alpha="yes",
    ) as file:
        file.write(np.full((4, 8, 8), 40, np.uint8))
    box = Box(0, 1030, 480, 1060, 510)
    with (
        aerial._opened(path, has_infrared=True) as source,
        aerial.warped(source, box, Resampling.nearest, True) as view,
    ):
        assert view.read([4, 5]).max((1, 2)).tolist() == [40, 255]
