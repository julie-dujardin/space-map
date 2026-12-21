"""Tests for the Earth cloud downloaders and the mask they compose."""

import io
import json
from datetime import UTC, datetime, timedelta

import h5py
import httpx
import numpy as np
import pytest
from PIL import Image

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.images import (
    earth_cloud_height,
    earth_cloud_mask,
    earth_clouds,
    earth_polar_clouds,
)
from space_map_data.download.providers.images.earth_cloud_mask import (
    GRID,
    NO_DEPTH,
    OPAQUE,
    UNSEEN,
    Granule,
    Infrared,
    PolarMosaic,
    PolarMosaics,
    compose_cap,
    compose_map,
    grid_position,
    infrared_opacity,
    match_infrared,
    reduce_granule,
)

SLOT = datetime(2026, 12, 12, 3, tzinfo=UTC)
SMALL = GRID // 8
WIDTH, HEIGHT, CAP_SIZE = 2048, 1024, 1024


def _touch(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def _png(value: int, width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("L", (width, height), value).save(buffer, "png")
    return buffer.getvalue()


class TestReduceGranule:
    """Averaging VIIRS pixels on the polar grid."""

    LAT = np.full((1, 4), 80.0, dtype=np.float32)
    LON = np.full((1, 4), 90.0, dtype=np.float32)

    def _reduce(self, mask, day=None, night=None) -> tuple[int, int, np.ndarray]:
        reduced = reduce_granule(mask, self.LAT, self.LON, day, night)
        assert reduced is not None
        return reduced

    def test_averages_clear_and_cloudy_pixels_of_a_cell(self):
        row, col, cells = self._reduce(
            np.array([[0, 1, 3, 3]]), day=np.array([[-999.0, -999.0, 1e6, 1e6]])
        )
        assert cells.tolist() == [[OPAQUE // 2]]
        expected = grid_position(np.array(80.0), np.array(90.0))
        assert (row, col) == tuple(int(np.rint(p)) for p in expected)

    def test_night_depth_fills_in_for_the_day_one(self):
        _, _, cells = self._reduce(
            np.full((1, 4), 3),
            day=np.full((1, 4), -999.0),
            night=np.full((1, 4), 1e6),
        )
        assert cells.tolist() == [[OPAQUE]]

    def test_marks_cloud_without_a_depth(self):
        _, _, cells = self._reduce(np.full((1, 4), 3))
        assert cells.tolist() == [[NO_DEPTH]]

    def test_ignores_pixels_off_the_grid(self):
        assert (
            reduce_granule(np.full((1, 4), 3), self.LAT - 50, self.LON, None, None)
            is None
        )


class TestPolarMosaic:
    """Laying passes over each other, on a grid of 12 km cells."""

    @pytest.fixture(autouse=True)
    def _small_grid(self, monkeypatch):
        monkeypatch.setattr(earth_cloud_mask, "GRID", SMALL)
        monkeypatch.setattr(earth_cloud_mask, "_BLOCK", 1)
        monkeypatch.setattr(earth_cloud_mask, "_BLUR_BLOCK", 1)
        monkeypatch.setattr(earth_cloud_mask, "_SOFTEN_CELLS", 0.7 * SMALL / GRID)
        monkeypatch.setattr(
            earth_cloud_mask, "CELL_KM", earth_cloud_mask.CELL_KM * GRID / SMALL
        )

    @staticmethod
    def _granule(hours: float, value: int, cells: np.ndarray | None = None) -> Granule:
        if cells is None:
            cells = np.full((SMALL, SMALL), value, dtype=np.uint8)
        return Granule("n20", SLOT + timedelta(hours=hours), 0, 0, lambda: cells)

    def test_the_nearest_pass_is_on_top(self):
        mosaic = PolarMosaics().compose(
            [self._granule(-5, OPAQUE), self._granule(1, OPAQUE // 4)], SLOT, None
        )
        middle = SMALL // 2
        assert mosaic.opacity[middle, middle] == pytest.approx(match_infrared(0.25))
        assert mosaic.coverage[middle, middle] == 1

    def test_a_pass_fades_out_towards_its_edge(self):
        half = np.full((SMALL, SMALL), OPAQUE, dtype=np.uint8)
        half[:, SMALL // 2 :] = UNSEEN
        mosaic = PolarMosaics().compose(
            [self._granule(-5, 0), self._granule(1, 0, half)], SLOT, None
        )
        row = mosaic.opacity[SMALL // 2]
        assert row[SMALL // 4] == pytest.approx(match_infrared(1))
        assert 0 < row[SMALL // 2 - 2] < 0.3
        assert row[SMALL // 2 + 8] == 0

    def test_removes_detail_that_stays_still_over_ice(self):
        base = np.full((SMALL, SMALL), OPAQUE // 2, dtype=np.uint8)
        middle = SMALL // 2
        floe = (slice(middle, middle + 2), slice(middle, middle + 2))
        granules = []
        for i, hours in enumerate((-2, -0.5, 1)):
            cells = base.copy()
            cells[floe] = OPAQUE
            cells[
                middle + 200 : middle + 202, middle + 60 * i : middle + 60 * i + 2
            ] = OPAQUE
            granules.append(self._granule(hours, 0, cells))
        ice = np.ones((SMALL, SMALL), dtype=np.float32)

        mosaic = PolarMosaics().compose(granules, SLOT, ice)

        assert mosaic.opacity[middle, middle] == pytest.approx(
            match_infrared(0.5), abs=0.06
        )
        # The cloud of the pass on top moved between passes, so it stays.
        assert mosaic.opacity[middle + 200, middle + 60] > match_infrared(0.95)

    def test_cloud_without_a_depth_is_only_a_fallback(self):
        mosaic = PolarMosaics().compose([self._granule(0, NO_DEPTH)], SLOT, None)
        middle = SMALL // 2
        assert mosaic.coverage[middle, middle] == 0
        assert 0 < mosaic.any_opacity[middle, middle] < 1


class TestCompose:
    """Infrared opacity and the blend with the poles, on a smaller map."""

    @pytest.fixture(autouse=True)
    def _small_map(self, monkeypatch):
        monkeypatch.setattr(earth_cloud_mask, "WIDTH", WIDTH)
        monkeypatch.setattr(earth_cloud_mask, "HEIGHT", HEIGHT)
        monkeypatch.setattr(earth_cloud_mask, "CAP_SIZE", CAP_SIZE)

    def test_infrared_opacity_is_relative_to_the_clear_sky(self):
        image = np.full((HEIGHT, WIDTH), 60, dtype=np.uint8)
        image[:, WIDTH // 2 :] = 200
        image[:100] = 255
        clear = [np.full((64, 128), 60, dtype=np.uint8)] * 3

        infrared = infrared_opacity(image, clear, np.zeros((64, 128)))

        assert infrared.opacity[500, 25] == 0
        assert infrared.opacity[500, WIDTH - 25] == 1
        assert infrared.valid[99].max() == 0
        assert 0 < infrared.valid[112].min() < 1
        assert infrared.valid[500].min() == 1

    def test_a_cold_cloud_top_is_not_blank(self):
        image = np.full((HEIGHT, WIDTH), 220, dtype=np.uint8)
        image[500:510, 700:710] = 255
        clear = [np.full((64, 128), 60, dtype=np.uint8)] * 3

        infrared = infrared_opacity(image, clear, np.zeros((64, 128)))

        assert infrared.blank == 0
        assert infrared.opacity[480:530, 680:730].min() == 1

    def test_another_picture_fills_a_blank_sector(self):
        clear = [np.full((64, 128), 60, dtype=np.uint8)] * 3
        image = np.full((HEIGHT, WIDTH), 60, dtype=np.uint8)
        cloudy = infrared_opacity(image + 140, clear, np.zeros((64, 128)))
        image[:, 800:1200] = 255
        infrared = infrared_opacity(image, clear, np.zeros((64, 128)))
        assert infrared.blank > 0.19
        assert infrared.opacity[500, 1000] == 0

        infrared.fill(cloudy)

        assert infrared.blank == pytest.approx(0, abs=1e-6)
        assert infrared.opacity[500, 1000] == 1
        assert infrared.opacity[500, 100] == 0

    def test_changing_ground_is_not_cloud_on_land(self):
        image = np.full((HEIGHT, WIDTH), 70, dtype=np.uint8)
        clear = [np.full((64, 128), v, dtype=np.uint8) for v in (60, 68, 68)]
        land = np.zeros((64, 128))
        land[:, 64:] = 1

        opacity = infrared_opacity(image, clear, land).opacity

        assert opacity[500, 250] > 0.05
        assert opacity[500, WIDTH - 250] == 0

    def test_poles_take_over_and_infrared_shows_where_no_pass_is(self):
        picture = np.full((HEIGHT, WIDTH), 0.2, dtype=np.float32)
        infrared = Infrared(picture, np.ones_like(picture))
        full = np.ones((GRID, GRID), dtype=np.float32)
        north = PolarMosaic(full * 0.8, full, full * 0.8, full)
        south = PolarMosaic(*[full * 0] * 4)

        mask = compose_map(infrared, north, south)

        assert mask.shape == (HEIGHT, WIDTH)
        assert mask[10, 0] == round(0.8 * 255)
        assert mask[HEIGHT // 2, 0] == mask[-10, 0] == round(0.2 * 255)

    @pytest.mark.parametrize("north", [True, False])
    def test_a_cap_shows_the_map_around_its_pole(self, north):
        # Opacity grows with longitude, so a turned or mirrored cap shows.
        ramp = np.linspace(0, 1, WIDTH, dtype=np.float32)
        picture = np.broadcast_to(ramp, (HEIGHT, WIDTH))
        infrared = Infrared(picture, np.ones((HEIGHT, WIDTH), dtype=np.float32))
        empty = PolarMosaic(*[np.zeros((GRID, GRID), dtype=np.float32)] * 4)

        cap = compose_cap(infrared, empty, north)

        middle, edge = CAP_SIZE // 2, 12
        up, down = (0.75, 0.25) if north else (0.25, 0.75)
        assert cap[middle, -edge] / 255 == pytest.approx(0.5, abs=0.01)
        assert cap[edge, middle] / 255 == pytest.approx(up, abs=0.01)
        assert cap[-edge, middle] / 255 == pytest.approx(down, abs=0.01)


class TestEarthPolarCloudsDownloader:
    """Reading granules off the bucket."""

    STAMP = "_s202612120312571_e202612120314218_c202612120342222.nc"

    @staticmethod
    def _file(lat: float, **fields: np.ndarray) -> bytes:
        buffer = io.BytesIO()
        with h5py.File(buffer, "w") as file:
            for i in ("first", "last"):
                for j in ("first", "last"):
                    file.attrs[f"geospatial_{i}_scanline_{j}_fov_lat"] = lat
            for name, values in fields.items():
                file.create_dataset(name, data=values, chunks=values.shape)
        return buffer.getvalue()

    def _downloader(self, tmp_path, monkeypatch, lat: float):
        shape = (2, 3)
        mask = self._file(
            lat,
            CloudMask=np.full(shape, 3, dtype=np.int8),
            Latitude=np.full(shape, lat, dtype=np.float32),
            Longitude=np.zeros(shape, dtype=np.float32),
        )
        depth = self._file(lat, CloudMicroVisOD=np.full(shape, 1e6, dtype=np.float32))
        files = {
            f"{product}/2026/12/12/x{self.STAMP}": body
            for product, body in (
                (earth_polar_clouds.MASK, mask),
                (earth_polar_clouds.DAY, depth),
            )
        }

        def handler(request: httpx.Request) -> httpx.Response:
            if "seaice" in request.url.host:
                return httpx.Response(404)
            if prefix := request.url.params.get("prefix"):
                items = "".join(
                    f"<Contents><Key>{key}</Key><Size>{len(body)}</Size></Contents>"
                    for key, body in files.items()
                    if key.startswith(prefix) and "n21" in request.url.path
                )
                return httpx.Response(
                    200,
                    text='<ListBucketResult xmlns="http://s3.amazonaws.com/doc/'
                    f'2006-03-01/">{items}</ListBucketResult>',
                )
            first, last = request.headers["range"].removeprefix("bytes=").split("-")
            body = files[request.url.path.split("/", 2)[2]]
            return httpx.Response(206, content=body[int(first) : int(last) + 1])

        monkeypatch.setattr(earth_polar_clouds, "SOURCES_TEXTURES_DIR", tmp_path)
        client = httpx.Client(transport=httpx.MockTransport(handler))
        downloader = earth_polar_clouds.EarthPolarCloudsDownloader(client)
        downloader.download(since=SLOT, until=SLOT + timedelta(hours=1))
        return downloader

    def test_stores_a_polar_granule(self, tmp_path, monkeypatch):
        self._downloader(tmp_path, monkeypatch, -80.0)

        north, south = earth_polar_clouds.load_granules(SLOT, SLOT + timedelta(hours=1))

        assert not north
        assert [g.satellite for g in south] == ["n21"]
        assert south[0].start == datetime(2026, 12, 12, 3, 12, 57, tzinfo=UTC)
        assert south[0].read().max() == OPAQUE

    def test_lists_a_granule_off_the_poles_once(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, 10.0)
        listing = tmp_path / "polar-clouds/20261212/elsewhere.txt"
        assert listing.read_text() == "n21_20261212031257\n"

        downloader.download(since=SLOT, until=SLOT + timedelta(hours=1))

        assert listing.read_text() == "n21_20261212031257\n"

    def test_skips_a_granule_far_from_the_poles_unopened(self):
        remote = earth_polar_clouds._Remote
        southbound = datetime.fromtimestamp(
            1000 * earth_polar_clouds.ORBIT_SECONDS
            + earth_polar_clouds.SOUTHBOUND["n20"],
            tz=UTC,
        )
        quarter = timedelta(seconds=earth_polar_clouds.ORBIT_SECONDS / 4)
        assert remote("n20", southbound).pole_seconds > 1500
        for pole in (southbound - quarter, southbound + quarter):
            assert remote("n20", pole).pole_seconds < 1
            late = remote("n20", pole + timedelta(seconds=300))
            assert late.pole_seconds == pytest.approx(300, abs=1)

    def test_sea_ice_out_of_reach_does_not_stop_the_passes(self, tmp_path, monkeypatch):
        def no_answer(client: httpx.Client, url: str) -> bytes:
            raise DownloadError("no answer")

        monkeypatch.setattr(earth_polar_clouds, "fetch_tiff", no_answer)
        with pytest.raises(DownloadError, match="no answer"):
            self._downloader(tmp_path, monkeypatch, -80.0)

        _, south = earth_polar_clouds.load_granules(SLOT, SLOT + timedelta(hours=1))
        assert len(south) == 1
        assert earth_polar_clouds.fetched_until() == SLOT + timedelta(hours=1)

    def test_waits_for_the_optical_depth(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, 10.0)
        remote = earth_polar_clouds._Remote("n21", datetime.now(UTC))
        remote.files[earth_polar_clouds.MASK] = ("https://example.org/x.nc", 1)
        assert downloader._reduce(remote) == "no optical depth yet"

    def test_an_empty_listing_is_a_failure(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, 10.0)

        with pytest.raises(DownloadError, match="no granules"):
            downloader.download(
                since=SLOT - timedelta(days=90), until=SLOT - timedelta(days=89)
            )


class TestEarthCloudsDownloader:
    """Fetching pictures and choosing slots."""

    def _downloader(self, tmp_path, monkeypatch, respond, kind=None):
        for module in (earth_clouds, earth_polar_clouds):
            monkeypatch.setattr(module, "SOURCES_TEXTURES_DIR", tmp_path)
        monkeypatch.setattr(earth_cloud_height, "HEIGHT_DIR", tmp_path / "heights")
        monkeypatch.setattr(earth_clouds, "RETRY_PAUSE_SECONDS", 0.0)
        client = httpx.Client(transport=httpx.MockTransport(respond))
        return (kind or earth_clouds.EarthCloudsDownloader)(client)

    def test_joins_the_pieces_of_a_picture(self, tmp_path, monkeypatch):
        def respond(request: httpx.Request) -> httpx.Response:
            south, west, _, _ = map(float, request.url.params["bbox"].split(","))
            value = (100 if south < 0 else 0) + (10 if west >= 0 else 0)
            size = [int(request.url.params[k]) for k in ("width", "height")]
            return httpx.Response(
                200,
                content=_png(value, *size),
                headers={"content-type": "image/png; mode=8bit"},
            )

        monkeypatch.setattr(earth_clouds, "PIECE", 4)
        downloader = self._downloader(tmp_path, monkeypatch, respond)

        picture = downloader._picture("small", (16, 8), SLOT)

        assert picture[0].tolist() == [0] * 8 + [10] * 8
        assert picture[7].tolist() == [100] * 8 + [110] * 8
        assert downloader._infrared_path("small", SLOT).exists()

    def test_a_substituted_time_counts_as_missing(self, tmp_path, monkeypatch):
        downloader = self._downloader(
            tmp_path,
            monkeypatch,
            lambda _: httpx.Response(
                200,
                content=_png(0, 2, 2),
                headers={
                    "content-type": "image/png",
                    "warning": "99 Nearest value used: time=2026-12-12T00:00:00.000Z",
                },
            ),
        )
        with pytest.raises(earth_clouds.SlotMissing):
            downloader._picture("small", (2, 2), SLOT)

    def test_gives_up_on_a_server_error(self, tmp_path, monkeypatch):
        downloader = self._downloader(
            tmp_path, monkeypatch, lambda _: httpx.Response(503)
        )
        with pytest.raises(DownloadError, match="503"):
            downloader._picture("small", (2, 2), SLOT)

    def test_a_small_picture_comes_from_a_stored_full_one(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_clouds, "FULL_SIZE", (16, 8))
        monkeypatch.setattr(earth_clouds, "SMALL_SIZE", (4, 2))
        downloader = self._downloader(
            tmp_path, monkeypatch, lambda _: pytest.fail("no request expected")
        )
        downloader._infrared_path("full", SLOT).write_bytes(_png(70, 16, 8))

        assert downloader._picture("small", (4, 2), SLOT).tolist() == [[70] * 4] * 2

    def test_a_failed_slot_does_not_stop_the_next(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, lambda _: None)
        built = []

        def build(slot: datetime) -> None:
            if slot == SLOT:
                raise DownloadError("no answer")
            built.append(slot)

        monkeypatch.setattr(downloader, "_build", build)
        monkeypatch.setattr(downloader, "_build_height", lambda _: None)
        later = SLOT + timedelta(hours=3)
        with pytest.raises(DownloadError, match="1 of 2 slots failed"):
            downloader.download(slots=[SLOT, later])
        assert built == [later]

    def test_a_stored_mask_gets_only_its_height(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, lambda _: None)
        built = []
        monkeypatch.setattr(downloader, "_build", lambda s: built.append(("mask", s)))
        monkeypatch.setattr(
            downloader, "_build_height", lambda s: built.append(("height", s))
        )
        later = SLOT + timedelta(hours=3)
        path = downloader._mask_path(SLOT)
        path.parent.mkdir(parents=True)
        path.touch()

        downloader.download(slots=[SLOT, later], heights_only=True)
        assert built == [("height", SLOT), ("height", later)]

        built.clear()
        _touch(earth_cloud_height.height_path("map", f"{SLOT:%Y%m%d%H}"))
        downloader.download(slots=[SLOT], heights_only=True)
        assert built == []

        downloader.download(slots=[SLOT])
        assert built == [("mask", SLOT), ("height", SLOT)]

    def test_only_slots_with_all_their_passes_are_due(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, lambda _: None)
        assert downloader._due() == []

        until = datetime.now(UTC) - timedelta(days=1)
        record = tmp_path / "polar-clouds/metadata.json"
        record.parent.mkdir()
        record.write_text(json.dumps({"until": until.isoformat()}))
        due = downloader._due()

        assert len(due) == 56
        assert until - timedelta(hours=6) < due[0] <= until - timedelta(hours=3)
        path = downloader._mask_path(due[0])
        path.parent.mkdir(parents=True)
        path.touch()
        assert downloader._due() == due
        _touch(earth_cloud_height.height_path("map", f"{due[0]:%Y%m%d%H}"))
        assert downloader._due() == due[1:]

    def test_the_backfill_makes_the_missing_heights_of_stored_masks(
        self, tmp_path, monkeypatch
    ):
        downloader = self._downloader(
            tmp_path,
            monkeypatch,
            lambda _: None,
            earth_clouds.EarthCloudHeightsDownloader,
        )
        built = []
        monkeypatch.setattr(downloader, "_build", lambda s: built.append(("mask", s)))
        monkeypatch.setattr(
            downloader, "_build_height", lambda s: built.append(("height", s))
        )
        slots = [SLOT + timedelta(hours=3 * i) for i in range(3)]
        for slot in slots:
            _touch(downloader._mask_path(slot))
        # Without its full picture a slot waits; with a height it is done.
        for slot in slots[1:]:
            _touch(downloader._infrared_path("full", slot))
        _touch(earth_cloud_height.height_path("map", f"{slots[1]:%Y%m%d%H}"))

        assert downloader._due() == [slots[2]]
        downloader.download()
        assert built == [("height", slots[2])]

    def test_nearest_slots_fill_a_blank_sector(self, tmp_path, monkeypatch):
        downloader = self._downloader(tmp_path, monkeypatch, lambda _: None)
        shape = (earth_cloud_mask.HEIGHT, earth_cloud_mask.WIDTH)
        asked = []

        def derived(slot: datetime, derive) -> Infrared:
            asked.append((slot - SLOT) // timedelta(hours=3))
            if asked[-1] == -1:
                raise earth_clouds.SlotMissing
            valid = np.full(shape, float(asked[-1] != 0), dtype=np.float32)
            return Infrared(valid * 0.5, valid)

        monkeypatch.setattr(downloader, "_derived", derived)
        filled = downloader._filled(SLOT, lambda image, clear: pytest.fail())
        assert asked == [0, -1, 1]
        assert filled.opacity[shape[0] // 2, 0] == 0.5
