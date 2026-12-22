"""Tests for the cloud layers of the Earth cloud snapshots from ICON and GFS."""

import os
import socket
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np
import pytest
from PIL import Image, PngImagePlugin

from space_map_data.download.providers.images import (
    earth_cloud_height,
    earth_cloud_model,
)
from space_map_data.download.providers.images.earth_cloud_model import (
    CEILING_MARGIN_KM,
    FIELDS,
    GAP_KM,
    GFS,
    HEIGHT_KM,
    ICON,
    ICON_ARCHIVE,
    MODELS,
    RAW,
    STORED,
    THIN_KM,
    WIND_MS,
    WIND_ZERO,
    EarthCloudModelDownloader,
    EarthCloudModelGfsDownloader,
    EarthCloudModelIconArchiveDownloader,
    Grid,
    Layers,
    _height_of,
    _levels,
    _overlap,
    _partial,
    _spans,
    _with_cloud,
    ceiling,
    compose,
    credit,
    every_run,
    fill,
    is_current,
    read_model,
    run_of,
    write_model,
)
from space_map_data.ingest.providers.textures import processor
from space_map_data.ingest.providers.textures.cloud_tiles import GUTTER


def _profile(covers: list[list[float]], step_m: float = 500.0):
    """Model layers of ``step_m`` from the ground up, one cover per cell."""
    cells = len(covers[0])
    for k, cover in enumerate(covers):
        bottom = np.full(cells, k * step_m, np.float32)
        yield np.asarray(cover, np.float32), bottom, bottom + step_m


class TestLayers:
    def test_two_layers_with_a_wide_gap(self):
        # 0.5 to 1.5 km, a gap of 1 km, then 2.5 to 3 km.
        layers = Layers.of(_profile([[0], [50], [80], [0], [0], [30]]))
        assert layers.base[0] == pytest.approx(0.5)
        assert layers.lower_top[0] == pytest.approx(1.5)
        assert layers.upper_base[0] == pytest.approx(2.5)
        assert layers.top[0] == pytest.approx(3.0)

    def test_a_thin_gap_joins_the_layers(self):
        layers = Layers.of(_profile([[50], [0], [50]], step_m=300.0))
        assert layers.lower_top[0] == pytest.approx(0.9)
        assert layers.upper_base[0] == pytest.approx(0.9)

    def test_one_layer_continues_up(self):
        layers = Layers.of(_profile([[0], [0], [0], [90], [90]]))
        assert layers.base[0] == pytest.approx(1.5)
        assert layers.upper_base[0] == layers.lower_top[0] == pytest.approx(2.5)

    def test_thin_cover_and_clear_sky_have_no_cloud(self):
        layers = Layers.of(_profile([[10, 0], [19, 0]]))
        assert np.isnan(layers.base).all() and np.isnan(layers.top).all()


class TestFill:
    def test_keeps_known_values_and_fills_smoothly(self):
        values = np.zeros((32, 64), np.float32)
        weight = np.zeros_like(values)
        values[:, :8], weight[:, :8] = 3.0, 1.0
        values[:, 32:40], weight[:, 32:40] = 7.0, 1.0
        result = fill(values, weight)
        assert np.allclose(result[:, :8], 3.0) and np.allclose(result[:, 32:40], 7.0)
        middle = result[16, 8:32]
        assert 3.0 <= middle.min() and middle.max() <= 7.0
        assert np.all(np.diff(middle) >= -1e-4)

    def test_fills_across_the_date_line(self):
        values = np.zeros((16, 64), np.float32)
        weight = np.zeros_like(values)
        values[:, :4], weight[:, :4] = 5.0, 1.0
        values[:, 30:34], weight[:, 30:34] = 1.0, 1.0
        result = fill(values, weight)
        # The last columns are next to the first ones.
        assert result[8, 62] > result[8, 20]

    def test_no_value_at_all_gives_zero(self):
        values = np.ones((8, 16), np.float32)
        assert not fill(values, np.zeros_like(values)).any()


class TestCeiling:
    def test_highest_top_near_and_none_far(self):
        top = np.full((64, 128), np.nan, np.float32)
        top[32, 10] = 4.0
        top[33, 11] = 2.0
        result = ceiling(top)
        assert result[32, 11] == pytest.approx(4.0 + CEILING_MARGIN_KM)
        assert result[32, 60] == HEIGHT_KM

    def test_reaches_across_the_date_line(self):
        top = np.full((64, 128), np.nan, np.float32)
        top[32, 0] = 3.0
        assert ceiling(top)[32, 127] == pytest.approx(3.0 + CEILING_MARGIN_KM)


class TestGrid:
    def test_cells_on_the_pixels_give_their_values(self):
        width = 16
        rows = 90 - (np.arange(width // 2) + 0.5) * 180 / (width // 2)
        cols = (np.arange(width) + 0.5) * 360 / width - 180
        lat, lon = (a.ravel() for a in np.meshgrid(rows, cols, indexing="ij"))
        values = np.arange(lat.size, dtype=np.float32)
        values[3] = np.nan
        mean, weight = Grid(lat, lon, width).mean(values)
        assert np.allclose(mean.ravel()[:3], values[:3])
        assert np.isnan(mean.ravel()[3]) and weight.ravel()[3] == 0

    def test_the_grid_of_the_same_cells_is_built_once(self):
        lat = np.array([10.0, -10.0, 0.0])
        lon = np.array([-90.0, -90.0, 90.0])
        grid = Grid.of(lat, lon, 4)
        assert Grid.of(lat.copy(), lon.copy(), 4) is grid
        assert Grid.of(lat, lon, 8) is not grid
        assert Grid.of(lat, lon + 1, 4) is not grid

    def test_highest_keeps_one_deep_cell_among_low_ones(self):
        # Four cells in the one pixel of a 2 × 1 grid's western half.
        lat = np.array([10.0, 10.0, -10.0, -10.0, 0.0])
        lon = np.array([-100.0, -80.0, -100.0, -80.0, 90.0])
        top = np.array([1.0, 1.0, 12.0, np.nan, np.nan], np.float32)
        grid = Grid(lat, lon, 2)
        assert grid.highest(top)[0, 0] == pytest.approx(12.0)
        assert grid.mean(top)[0][0, 0] < 5
        assert np.isnan(grid.highest(top)[0, 1])


class TestFiles:
    def test_a_slot_between_runs_takes_the_run_before(self):
        slot = datetime(2026, 12, 19, 21, tzinfo=UTC)
        assert run_of(slot) == (datetime(2026, 12, 19, 18, tzinfo=UTC), 3)
        urls = {name: part.url for name, part in ICON.files(slot).items()}
        assert urls["CLCL"].endswith("CLCL/r/2026-12-19T18%3A00/s/PT003H00M.grib2")
        # The grid and the heights of the levels are in the first step only.
        assert urls["CLAT"].endswith("PT000H00M.grib2")
        assert urls["HHL_121"].endswith(
            "lv1/121/r/2026-12-19T18%3A00/s/PT000H00M.grib2"
        )
        assert urls["u700"].endswith(
            "U/lvt1/100/lv1/70000/r/2026-12-19T18%3A00/s/PT003H00M.grib2"
        )
        assert len(urls) == 2 + 5 + 4 + 2 * len(ICON.levels) + 1


class TestCompose:
    def test_fields_of_a_synthetic_model(self):
        width = 16
        rows = 90 - (np.arange(width) + 0.5) * 180 / width
        cols = (np.arange(2 * width) + 0.5) * 360 / (2 * width) - 180
        lat, lon = (a.ravel() for a in np.meshgrid(rows, cols, indexing="ij"))
        cells = lat.size
        # Cloud from 1 to 2 km everywhere, shallow convection in the east.
        levels = ICON.levels
        level_km = {
            level: (levels[-1] + 1 - level) * 0.25
            for level in (*levels, levels[-1] + 1)
        }
        east = lon > 0
        data = {
            "CLAT": lat,
            "CLON": lon,
            "CLCL": np.full(cells, 80.0),
            "CLCM": np.zeros(cells),
            "CLCH": np.full(cells, 10.0),
            "HBAS_CON": np.where(east, 1000.0, -500.0),
            "HTOP_CON": np.where(east, 2000.0, -500.0),
            "u700": np.full(cells, 10.0),
            "v700": np.full(cells, -WIND_MS * 2),
            "u300": np.zeros(cells),
            "v300": np.zeros(cells),
        }
        for level in levels:
            data[f"CLC_{level}"] = np.full(
                cells, 90.0 if 1 <= level_km[level + 1] < 2 else 0.0
            )
        for level, km in level_km.items():
            data[f"HHL_{level}"] = np.full(cells, km * 1000)

        def read(name: str) -> np.ndarray:
            return np.asarray(data[name], np.float32)

        result = compose(ICON.cells(read), ICON.wind_cells(read), width)

        assert list(result) == list(STORED)
        assert all(
            v.shape == (width // 2, width) and v.dtype == np.uint8
            for v in result.values()
        )
        km = {n: result[n].astype(float) * HEIGHT_KM / 255 for n in FIELDS[:4]}
        assert np.allclose(km["base"], 1.0, atol=0.05)
        assert np.allclose(km["lower_top"], 2.0, atol=0.05)
        assert np.allclose(km["upper_base"], 2.0, atol=0.05)
        assert np.allclose(km["ceiling"], 2.0 + CEILING_MARGIN_KM, atol=0.05)
        assert (result["low"] == 204).all() and (result["high"] == 26).all()
        quarter = width // 4
        assert result["convective"][:, 3 * quarter].min() > 200
        assert result["convective"][:, quarter].max() < 50
        assert (result["u700"] == round(WIND_ZERO * 1.1)).all()
        assert (result["v700"] == 0).all()
        assert (result["u300"] == WIND_ZERO).all()
        assert (result["ground"] == 0).all()


class TestStoredPicture:
    def test_round_trip_and_recipe(self, tmp_path, monkeypatch):
        fields = {name: np.full((4, 8), i, np.uint8) for i, name in enumerate(STORED)}
        path = tmp_path / "2026121918.png"
        write_model(fields, path, (GFS.name,))
        assert is_current(path) and is_current(path, "gfs")
        assert not is_current(path, "icon")
        read = read_model(path)
        assert read is not None
        assert list(read) == list(STORED)
        assert all((read[name] == fields[name]).all() for name in STORED)
        monkeypatch.setattr(GFS, "recipe", GFS.recipe + 1)
        assert read_model(path) is None

    def test_each_model_has_its_own_recipe(self, tmp_path, monkeypatch):
        fields = {name: np.zeros((4, 8), np.uint8) for name in STORED}
        icon, gfs = tmp_path / "icon.png", tmp_path / "gfs.png"
        write_model(fields, icon, (ICON.name,))
        write_model(fields, gfs, (GFS.name,))
        monkeypatch.setattr(GFS, "recipe", GFS.recipe + 1)
        assert is_current(icon, "icon")
        assert not is_current(gfs)

    @pytest.mark.parametrize(
        ("model", "recipe", "current"),
        [
            ("icon", "2", True),
            ("gfs", "2", False),
            ("gfs", "3", True),
            (None, "2", False),
        ],
    )
    def test_pictures_stored_by_earlier_code(self, tmp_path, model, recipe, current):
        """The ICON collector's pictures stay current; GFS's of the recipe
        before the clear-sky base fix do not."""
        info = PngImagePlugin.PngInfo()
        info.add_text("recipe", recipe)
        if model is not None:
            info.add_text("model", model)
        path = tmp_path / "2026121918.png"
        Image.new("L", (8, 4)).save(path, pnginfo=info)
        assert is_current(path) is current

    def test_credit_names_each_model_once(self):
        assert credit({"gfs", "icon"}) == (
            "Cloud layers: modified from Deutscher Wetterdienst ICON, CC BY 4.0; "
            "NOAA GFS"
        )
        assert credit(["gfs"]) == "Cloud layers: modified from NOAA GFS"
        assert credit([]) is None
        assert list(MODELS) == ["icon", "gfs"]


class TestServedPicture:
    """The order of the heights, through the ingest's encode and a decode."""

    FRAME = "2026121918"

    def test_heights_keep_their_order_exactly(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path / "model")
        monkeypatch.setattr(earth_cloud_height, "HEIGHT_DIR", tmp_path / "heights")
        rows, cols, factor = 64, 128, 4
        rng = np.random.default_rng(1)
        # Heights in no order, covers and winds of any value.
        fields = {
            name: rng.integers(0, 256, (rows, cols), dtype=np.uint8) for name in STORED
        }
        fields["ground"] = rng.integers(0, 80, (rows, cols), dtype=np.uint8)
        write_model(fields, earth_cloud_model.model_path(self.FRAME), (ICON.name,))
        coarse = rng.integers(0, 240, (rows, cols)).repeat(factor, 0).repeat(factor, 1)
        noise = rng.integers(0, 16, coarse.shape)
        satellite = (coarse + noise).astype(np.uint8)
        height = earth_cloud_height.height_path("map", self.FRAME)
        height.parent.mkdir(parents=True)
        Image.fromarray(satellite).save(height)

        out = tmp_path / "out"
        out.mkdir()
        digest = {"sha256": "x"}
        assert processor._write_cloud_models({self.FRAME: digest}, {}, out) == [
            self.FRAME
        ]
        with Image.open(out / f"{processor.MODEL_TIER}_{self.FRAME}.webp") as webp:
            picture = np.asarray(webp.convert("L"))

        served = {
            name: picture[i * (rows + GUTTER) : i * (rows + GUTTER) + rows].astype(int)
            for i, name in enumerate(FIELDS)
        }
        base, lower, upper, ceil = (served[name] for name in FIELDS[:4])
        ground = fields["ground"].astype(int)
        lowest = satellite.reshape(rows, factor, cols, factor).min(axis=(1, 3))
        top = np.minimum(lowest, fields["ceiling"]).astype(int)
        thin, gap = int(_levels(THIN_KM)), int(_levels(GAP_KM))
        assert (ground <= base).all()
        assert (base <= lower).all() and (lower <= upper).all()
        assert (upper <= ceil).all() and (base + thin <= ceil).all()
        room = top - thin >= ground
        assert room.mean() > 0.5
        assert (base[room] <= top[room] - thin).all()
        above = top >= base
        assert (lower[above] <= top[above]).all() and (upper[above] <= top[above]).all()
        gaps = upper - lower
        assert ((gaps == 0) | (gaps >= gap)).all()
        assert (gaps == 0).any() and (gaps >= gap).any()
        for name in FIELDS[4:]:
            assert (served[name] == fields[name]).all()


def _stored(frame: str, *models: earth_cloud_model.Model) -> None:
    """An empty picture of ``models``, by default ICON."""
    write_model(
        {name: np.zeros((2, 4), np.uint8) for name in STORED},
        earth_cloud_model.model_path(frame),
        tuple(model.name for model in models or (ICON,)),
    )


class TestDownloader:
    SLOT = datetime(2026, 12, 19, 18, tzinfo=UTC)

    @staticmethod
    def _downloader(tmp_path, monkeypatch, answer) -> EarthCloudModelDownloader:
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        return EarthCloudModelDownloader(
            httpx.Client(transport=httpx.MockTransport(answer))
        )

    def test_a_file_that_dwd_lacks_skips_the_slot(self, tmp_path, monkeypatch):
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url)
            return httpx.Response(404)

        self._downloader(tmp_path, monkeypatch, answer).download(slots=[self.SLOT])

        assert len(asked) == 1
        assert not earth_cloud_model.model_path("2026121918").exists()
        assert not any(tmp_path.rglob("*.grib2"))
        assert (tmp_path / "metadata.json").exists()

    def test_files_of_a_slot_published_halfway_wait_for_the_next_run(
        self, tmp_path, monkeypatch
    ):
        # A slot of a run that DWD still keeps: older fetches are dropped.
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        slot = now.replace(hour=now.hour // 3 * 3)
        frame = f"{slot:%Y%m%d%H}"
        urls = [part.url for part in ICON.files(slot).values()]
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(str(request.url))
            if str(request.url) == urls[2] and asked.count(urls[2]) == 1:
                return httpx.Response(404)
            return httpx.Response(200, content=b"not a GRIB message")

        downloader = self._downloader(tmp_path, monkeypatch, answer)
        downloader.download(slots=[slot])
        assert asked == urls[:3]
        assert len(list(tmp_path.rglob("*.grib2"))) == 2

        downloader.download(slots=[slot])
        assert asked[3:] == urls[2:]
        # The files do not read: the slot is left out, and the first file read
        # is dropped, the others kept for the next run.
        assert not earth_cloud_model.model_path(frame).exists()
        assert len(list(tmp_path.rglob("*.grib2"))) == len(urls) - 1
        assert not (tmp_path / RAW).exists()

    def test_a_failing_slot_does_not_stop_the_others(self, tmp_path, monkeypatch):
        older = datetime(2026, 12, 19, 15, tzinfo=UTC)
        asked = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(str(request.url))
            return httpx.Response(403 if "T18" in str(request.url) else 404)

        stale = tmp_path / earth_cloud_model.FETCH / "icon" / "2026010100"
        stale.mkdir(parents=True)
        (stale / "CLAT.grib2").write_bytes(b"")
        self._downloader(tmp_path, monkeypatch, answer).download(
            slots=[self.SLOT, older]
        )

        assert not stale.exists()
        assert len(asked) == 2
        assert "T12" in asked[1]
        assert (tmp_path / "metadata.json").exists()

    def test_one_pace_holds_every_byte_of_the_run(self, tmp_path, monkeypatch):
        body = b"x" * (3 * earth_cloud_model._CHUNK)

        def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body)

        downloader = self._downloader(tmp_path, monkeypatch, answer)
        taken = []
        monkeypatch.setattr(downloader._pace, "take", taken.append)
        later = datetime(2026, 12, 19, 21, tzinfo=UTC)
        downloader.download(slots=[self.SLOT, later])

        assert sum(taken) == 2 * len(ICON.files(self.SLOT)) * len(body)
        assert max(taken) <= earth_cloud_model._CHUNK

    def test_due_slots_are_those_of_the_kept_runs_without_a_picture(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        downloader = EarthCloudModelDownloader(httpx.Client())
        due = downloader._due()
        assert due == sorted(due, reverse=True)
        assert all(slot.hour % 3 == 0 for slot in due)
        assert 6 <= len(due) <= 8
        _stored(f"{due[0]:%Y%m%d%H}")
        assert downloader._due() == due[1:]
        assert downloader._due(force=True) == due

    def test_a_picture_of_another_recipe_is_due(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        downloader = EarthCloudModelDownloader(httpx.Client())
        due = downloader._due()
        _stored(f"{due[0]:%Y%m%d%H}")
        monkeypatch.setattr(ICON, "recipe", ICON.recipe + 1)
        assert downloader._due() == due


class TestGfsFiles:
    def test_analysis_secondary_levels_and_the_hour_after(self):
        parts = GFS.files(datetime(2026, 3, 15, 12, tzinfo=UTC))
        stem = "gfs.20260315/12/atmos/gfs.t12z"
        assert parts["ground"].url.endswith(f"{stem}.pgrb2.0p25.f000")
        assert parts["ground"].message == "HGT:surface:anl:"
        assert parts["TCDC_500"].message == "TCDC:500 mb:anl:"
        assert parts["TCDC_875"].url.endswith(f"{stem}.pgrb2b.0p25.f000")
        assert parts["TCDC_875"].message == "TCDC:875 mb:anl:"
        assert parts["v300"].message == "VGRD:300 mb:anl:"
        assert parts["low_bottom"].url.endswith(f"{stem}.pgrb2.0p25.f001")
        assert parts["low_bottom"].message == (
            "PRES:low cloud bottom level:0-1 hour ave fcst:"
        )
        assert parts["low"].message == "LCDC:low cloud layer:anl:"
        levels = len(GFS.levels) + len(GFS.extra_levels)
        assert len(parts) == 12 + 2 * levels + 4
        assert len({part.url for part in parts.values()}) == 3

    def test_only_run_hours_have_an_analysis(self):
        with pytest.raises(ValueError):
            GFS.files(datetime(2026, 3, 15, 15, tzinfo=UTC))

    def test_spans_of_an_index(self):
        index = (
            "1:0:d=2026031512:PRMSL:mean sea level:anl:\n"
            "2:100:d=2026031512:HGT:500 mb:anl:\n"
            "3:250:d=2026031512:TCDC:500 mb:anl:\n"
        )
        assert _spans(index) == {
            "PRMSL:mean sea level:anl:": (0, 99),
            "HGT:500 mb:anl:": (100, 249),
            "TCDC:500 mb:anl:": (250, None),
        }


class TestOverlap:
    def test_adjacent_layers_overlap_at_most_and_separate_ones_at_random(self):
        cells = [np.array([v], np.float32) for v in (50, 50)]
        assert _overlap(cells)[0] == pytest.approx(50)
        cells = [np.array([v], np.float32) for v in (50, 0, 50)]
        assert _overlap(cells)[0] == pytest.approx(75)
        cells = [np.array([v], np.float32) for v in (0, 100, 30)]
        assert _overlap(cells)[0] == pytest.approx(100)
        assert _overlap([np.zeros(1, np.float32)] * 3)[0] == 0


class TestGfsCells:
    def test_classes_put_back_the_low_cloud_the_levels_miss(self, monkeypatch):
        monkeypatch.setattr(GFS, "rows", 3)
        monkeypatch.setattr(GFS, "cols", 2)
        cells = 6
        nan = np.nan
        # Level p hPa at 10 m per hPa under 1000 hPa; the last three cells
        # have their ground at 1.5 km.
        ground = np.array([0, 0, 0, 1500, 1500, 1500], np.float32)
        data = {
            "ground": ground,
            "surface": np.array([100000.0] * 3 + [85000.0] * 3),
            "low": np.full(cells, 40.0),
            # Cell 0: the low class from 950 to 900 hPa.
            "low_bottom": np.array([95000, nan, nan, nan, nan, nan]),
            "low_top": np.array([90000, nan, nan, nan, nan, nan]),
            # Cell 1: cloud in the boundary layer, 1 km deep, condensing at
            # 0.5 km.
            "pbl_cloud": np.array([0, 60, 0, 0, 0, 0]),
            "pbl_height": np.full(cells, 1000.0),
            "t2m": np.full(cells, 280.0),
            "d2m": np.full(cells, 276.0),
            # Cell 2: a ceiling at 2 km; cell 3: one too high to count.
            "ceiling": np.array([20000, 20000, 2000, 5000, 20000, 20000]),
            "convective_cloud": np.array([10, nan, 0, 0, 0, 0]),
            "cape": np.array([0, 0, 100, 0, 0, 0]),
        }
        for level in (*GFS.levels, *GFS.extra_levels):
            data[f"HGT_{level}"] = np.full(cells, (1000 - level) * 10.0)
            data[f"TCDC_{level}"] = np.full(cells, 50.0 if level == 600 else 0.0)
        for field in GFS.winds:
            data[field] = np.full(cells, 5.0)

        def read(name: str) -> np.ndarray:
            return np.asarray(data[name], np.float32)

        result = GFS.cells(read)

        assert result.lat.size == cells
        assert result.lat[0] == 90 and result.lat[-1] == -90
        layers = Layers.of(result.profile)
        # From the edge under 950 hPa to the one over 900 hPa.
        assert layers.base[0] == pytest.approx(0.375)
        assert layers.lower_top[0] == pytest.approx(1.125)
        # The 600 hPa cloud, between the edges to 625 and 575 hPa.
        assert layers.upper_base[0] == pytest.approx(3.875)
        assert layers.base[1] == pytest.approx(0.375)
        assert layers.base[2] == pytest.approx(1.875)
        assert layers.base[3] == pytest.approx(3.875)
        assert result.clear_base is not None
        assert result.clear_base == pytest.approx(ground + 500)
        assert result.covers["low"] == pytest.approx(0.4)
        assert result.covers["mid"] == pytest.approx(0.5)
        assert not result.covers["high"].any()
        assert result.convective.tolist() == [True, False, True, False, False, False]
        assert list(GFS.wind_cells(read).fields) == ["u700", "v700", "u300", "v300"]

    def test_a_field_of_another_grid_is_refused(self, monkeypatch):
        monkeypatch.setattr(GFS, "rows", 3)
        monkeypatch.setattr(GFS, "cols", 2)

        def read(name: str) -> np.ndarray:
            return np.zeros(5 if name == "HGT_500" else 6, np.float32)

        with pytest.raises(earth_cloud_model.DownloadError, match="HGT_500"):
            GFS.cells(read)

    def test_height_of_a_pressure(self):
        levels = [1000, 500]
        heights = [np.full(3, 100.0), np.full(3, 5600.0)]
        pascal = np.array([70711.0, 100500.0, 102000.0])
        height = _height_of(pascal, levels, heights, np.zeros(3), np.full(3, 101000.0))
        # Linear in the log of the pressure, from the ground up.
        assert height[0] == pytest.approx(2850, abs=1)
        assert 0 < height[1] < 100
        assert height[2] == 0

    def test_a_cloud_marks_the_layers_it_meets(self):
        edges = [np.array([float(e)]) for e in (0, 500, 1000, 1500)]
        covers = [np.array([c]) for c in (0.0, 10.0, 90.0)]
        result = _with_cloud(covers, edges, np.array([600.0]), np.array([700.0]))
        assert [c[0] for c in result] == [0.0, 50.0, 90.0]
        untouched = _with_cloud(covers, edges, np.array([np.nan]), np.array([700.0]))
        assert [c[0] for c in untouched] == [0.0, 10.0, 90.0]


class TestClearBase:
    @pytest.mark.parametrize(
        ("bottom_km", "clear_km"),
        # Next to low cloud, the condensation level; next to a high deck, the
        # deck's base, as without one.
        [(1.0, 0.8), (9.0, 9.0)],
    )
    def test_the_base_where_the_model_has_no_cloud(self, bottom_km, clear_km):
        width = 8
        rows = 90 - (np.arange(width) + 0.5) * 180 / width
        cols = (np.arange(2 * width) + 0.5) * 360 / (2 * width) - 180
        lat, lon = (a.ravel() for a in np.meshgrid(rows, cols, indexing="ij"))
        cloudy = lon < 0
        cover = np.where(cloudy, 90.0, 0.0).astype(np.float32)
        bottom = np.full(lat.size, bottom_km * 1000, np.float32)
        cells = earth_cloud_model.Cells(
            lat=lat,
            lon=lon,
            profile=iter([(cover, bottom, bottom + 1000)]),
            ground=np.zeros(lat.size, np.float32),
            covers={f: np.zeros(lat.size) for f in ("low", "mid", "high")},
            convective=np.zeros(lat.size, bool),
            clear_base=np.full(lat.size, 800.0, np.float32),
        )
        winds = earth_cloud_model.Winds(
            lat, lon, {f: np.zeros(lat.size) for f in FIELDS[8:]}
        )
        base = compose(cells, winds, width)["base"].astype(float) * HEIGHT_KM / 255
        assert np.allclose(base[:, : width // 2 - 1], bottom_km, atol=0.05)
        assert np.allclose(base[:, width // 2 + 1 :], clear_km, atol=0.05)


def test_winds_on_a_grid_of_their_own():
    """The clouds are those of one model and the winds those of the other, to
    the byte."""
    rng = np.random.default_rng(3)

    def model(cells: int):
        lat, lon = rng.uniform(-90, 90, cells), rng.uniform(-180, 180, cells)
        cover = rng.uniform(0, 100, cells)
        bottom = rng.uniform(0, 9000, cells)

        def cloud() -> earth_cloud_model.Cells:
            return earth_cloud_model.Cells(
                lat=lat,
                lon=lon,
                profile=iter([(cover, bottom, bottom + 1000)]),
                ground=np.zeros(cells),
                covers={f: cover / 100 for f in ("low", "mid", "high")},
                convective=cover > 50,
            )

        fields = {f: rng.uniform(-90, 90, cells) for f in FIELDS[8:]}
        return cloud, earth_cloud_model.Winds(lat, lon, fields)

    (icon, icon_winds), (gfs, gfs_winds) = model(300), model(80)
    mixed = compose(icon(), gfs_winds, 16)
    whole, other = compose(icon(), icon_winds, 16), compose(gfs(), gfs_winds, 16)
    for name in STORED:
        source = other if name in GFS.winds else whole
        assert (mixed[name] == source[name]).all()


def _body(part: earth_cloud_model.Part) -> bytes:
    """10 bytes that name the message of ``part``."""
    return str(part.message)[:10].ljust(10).encode()


def _clock(now: datetime) -> type[datetime]:
    """``datetime`` whose ``now`` is ``now``."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(now.timestamp(), tz)

    return Clock


class TestGfsDownloader:
    SLOT = datetime(2026, 3, 15, 12, tzinfo=UTC)
    FRAME = "2026031512"
    NOW = datetime(2026, 3, 20, tzinfo=UTC)

    @staticmethod
    def _server(
        asked: list[str],
        ignore_range: bool = False,
        refuse: frozenset[str] = frozenset(),
        unlisted: frozenset[str] = frozenset(),
    ):
        """An archive with every message of ``GFS.files``, 10 bytes each. The
        messages of the parts ``refuse`` answer 403; those of ``unlisted`` are
        not in their index."""
        parts = GFS.files(TestGfsDownloader.SLOT)
        bodies: dict[str, bytes] = {}
        indexes: dict[str, str] = {}
        refused: set[str] = set()
        for name, part in parts.items():
            lines = indexes.get(part.url, "")
            offset = len(bodies.get(part.url, b""))
            n = lines.count("\n") + 1
            if name not in unlisted:
                line = f"{n}:{offset}:d=2026031512:{part.message}\n"
                indexes[part.url] = lines + line
            if name in refuse:
                refused.add(f"{part.url} {offset}")
            bodies[part.url] = bodies.get(part.url, b"") + _body(part)

        def answer(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            asked.append(f"{url} {request.headers.get('Range', '')}".strip())
            if url.endswith(".idx"):
                return httpx.Response(200, text=indexes[url.removesuffix(".idx")])
            body = bodies[url]
            if ignore_range:
                return httpx.Response(200, content=body)
            start, end = request.headers["Range"].removeprefix("bytes=").split("-")
            if f"{url} {start}" in refused:
                return httpx.Response(403)
            stop = int(end) + 1 if end else len(body)
            return httpx.Response(206, content=body[int(start) : stop])

        return answer, parts

    def _downloader(self, tmp_path, monkeypatch, answer, compose=None):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        monkeypatch.setattr(earth_cloud_model, "datetime", _clock(self.NOW))
        # The bodies are not GRIB: the cells keep what was fetched.
        fetched = {}

        def cells(self, read):
            fetched.update(
                {name: read(name) for name in GFS.files(TestGfsDownloader.SLOT)}
            )

        monkeypatch.setattr(earth_cloud_model.Gfs, "cells", cells)
        monkeypatch.setattr(
            earth_cloud_model.Gfs, "wind_cells", lambda self, read: None
        )
        monkeypatch.setattr(
            earth_cloud_model, "read_grib", lambda path: path.read_bytes()
        )
        monkeypatch.setattr(
            earth_cloud_model,
            "compose",
            compose
            or (lambda cells, winds: {n: np.zeros((2, 4), np.uint8) for n in STORED}),
        )
        downloader = EarthCloudModelGfsDownloader(
            httpx.Client(transport=httpx.MockTransport(answer))
        )
        return downloader, fetched

    def _folders(self, tmp_path):
        """The slot's fetch folder and the folder its files are kept in."""
        return (
            tmp_path / earth_cloud_model.FETCH / "gfs" / self.FRAME,
            tmp_path / RAW / "gfs" / self.FRAME,
        )

    def test_byte_ranges_resume_and_a_finished_slot_is_skipped(
        self, tmp_path, monkeypatch
    ):
        asked = []
        answer, parts = self._server(asked)
        downloader, fetched = self._downloader(tmp_path, monkeypatch, answer)
        half, kept = self._folders(tmp_path)
        half.mkdir(parents=True)
        (half / "ground.grib2").write_bytes(_body(parts["ground"]))

        downloader.download(slots=[self.SLOT])

        # One index per file, then one range per message not yet fetched.
        assert sum(a.endswith(".idx") for a in asked) == 3
        assert len(asked) == 3 + len(parts) - 1
        assert all("bytes=" in a for a in asked if not a.endswith(".idx"))
        assert all(fetched[name] == _body(part) for name, part in parts.items())
        path = earth_cloud_model.model_path(self.FRAME)
        assert is_current(path, "gfs")
        assert not half.exists()
        assert (tmp_path / "metadata-gfs.json").exists()
        # The messages are kept, with the indexes.
        assert {p.name for p in kept.iterdir()} == {
            *(f"{name}.grib2" for name in parts),
            *(f"{part.url.rsplit('/', 1)[1]}.idx" for part in parts.values()),
        }

        asked.clear()
        downloader.download(slots=[self.SLOT])
        assert asked == []

    def test_a_new_recipe_recomposes_from_the_kept_files_offline(
        self, tmp_path, monkeypatch
    ):
        asked = []
        answer, parts = self._server(asked)
        downloader, fetched = self._downloader(tmp_path, monkeypatch, answer)
        downloader.download(slots=[self.SLOT])
        path = earth_cloud_model.model_path(self.FRAME)
        monkeypatch.setattr(GFS, "recipe", GFS.recipe + 1)
        assert not is_current(path)
        asked.clear()
        fetched.clear()

        downloader.download(slots=[self.SLOT])

        assert asked == []
        assert is_current(path, "gfs")
        assert all(fetched[name] == _body(part) for name, part in parts.items())

    def test_a_failed_message_keeps_the_others(self, tmp_path, monkeypatch):
        asked = []
        answer, parts = self._server(asked, refuse=frozenset({"TCDC_500"}))
        downloader, _ = self._downloader(tmp_path, monkeypatch, answer)
        downloader.download(slots=[self.SLOT])
        half, _ = self._folders(tmp_path)
        assert not earth_cloud_model.model_path(self.FRAME).exists()
        before = {p.name for p in half.glob("*.grib2")}
        assert before and "TCDC_500.grib2" not in before

        asked.clear()
        answer, _ = self._server(asked)
        downloader.client = httpx.Client(transport=httpx.MockTransport(answer))
        downloader.download(slots=[self.SLOT])
        # Only what the first run lacks, and no index again.
        assert len(asked) == len(parts) - len(before)
        assert not any(a.endswith(".idx") for a in asked)
        assert is_current(earth_cloud_model.model_path(self.FRAME), "gfs")

    def test_a_message_missing_from_the_index_fetches_nothing(
        self, tmp_path, monkeypatch
    ):
        asked = []
        answer, _ = self._server(asked, unlisted=frozenset({"TCDC_500"}))
        downloader, _ = self._downloader(tmp_path, monkeypatch, answer)
        downloader.download(slots=[self.SLOT])
        assert all(a.endswith(".idx") for a in asked)
        assert not earth_cloud_model.model_path(self.FRAME).exists()

    def test_never_overwrites_an_icon_picture(self, tmp_path, monkeypatch):
        """The ICON collector may write the slot while GFS composes it."""
        asked = []
        answer, _ = self._server(asked)

        def compose(cells, winds):
            _stored(self.FRAME, ICON)
            return {n: np.ones((2, 4), np.uint8) for n in STORED}

        downloader, _ = self._downloader(tmp_path, monkeypatch, answer, compose)
        downloader.download(slots=[self.SLOT])
        path = earth_cloud_model.model_path(self.FRAME)
        assert is_current(path, "icon")
        stored = read_model(path)
        assert stored is not None and not stored["base"].any()
        assert self._folders(tmp_path)[1].exists()

    def test_a_file_error_leaves_out_one_slot(self, tmp_path, monkeypatch):
        later = self.SLOT + timedelta(hours=6)
        asked = []
        answer, _ = self._server(asked)
        downloader, _ = self._downloader(tmp_path, monkeypatch, answer)
        compose_slot = downloader._compose

        def failing(slot):
            if slot == later:
                raise FileNotFoundError("taken by another collector")
            return compose_slot(slot)

        monkeypatch.setattr(downloader, "_compose", failing)
        downloader.download(slots=[later, self.SLOT])
        assert is_current(earth_cloud_model.model_path(self.FRAME), "gfs")

    def test_partial_files_name_their_writer(self, tmp_path, monkeypatch):
        """Collectors on two hosts never write the same partial file."""
        path = tmp_path / "ground.grib2"
        assert _partial(path).name == (
            f".ground.grib2.{socket.gethostname()}.{os.getpid()}.part"
        )
        asked = []
        answer, parts = self._server(asked)
        downloader, fetched = self._downloader(tmp_path, monkeypatch, answer)
        half, kept = self._folders(tmp_path)
        half.mkdir(parents=True)
        (half / ".ground.grib2.otherhost.1.part").write_bytes(b"theirs")
        downloader.download(slots=[self.SLOT])
        assert fetched["ground"] == _body(parts["ground"])
        assert not list(kept.glob("*.part"))

    def test_stray_entries_of_the_fetch_folder_are_cleared(self, tmp_path, monkeypatch):
        downloader, _ = self._downloader(tmp_path, monkeypatch, self._server([])[0])
        fetches = tmp_path / earth_cloud_model.FETCH / "gfs"
        (fetches / "2020010100").mkdir(parents=True)
        (fetches / "stray.txt").write_text("x")
        downloader.download(slots=[self.SLOT])
        assert [p.name for p in fetches.iterdir()] == []

    def test_a_server_that_ignores_the_range_leaves_the_slot_out(
        self, tmp_path, monkeypatch
    ):
        asked = []
        answer, _ = self._server(asked, ignore_range=True)
        downloader, _ = self._downloader(tmp_path, monkeypatch, answer)
        downloader.download(slots=[self.SLOT])
        assert not earth_cloud_model.model_path(self.FRAME).exists()
        assert not any(tmp_path.rglob("*.grib2"))

    def test_icon_wins_where_it_has_the_slot(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        # Within 3 h of a run hour, the latest run is not due yet.
        now = datetime(2026, 3, 16, 20, 50, tzinfo=UTC)
        monkeypatch.setattr(earth_cloud_model, "datetime", _clock(now))
        kept = datetime(2026, 3, 16, 12, tzinfo=UTC)
        old = [datetime(2026, 3, 15, hour, tzinfo=UTC) for hour in (0, 6, 12, 18)]
        _stored(f"{old[0]:%Y%m%d%H}", ICON)
        _stored(f"{old[1]:%Y%m%d%H}", GFS)
        between = datetime(2026, 3, 15, 3, tzinfo=UTC)
        gfs = EarthCloudModelGfsDownloader(httpx.Client())
        asked = [kept, *old, between]
        assert gfs._due(slots=asked) == old[2:]
        assert gfs._due(force=True, slots=asked) == old[1:]
        # ICON replaces a GFS picture of a slot it keeps.
        _stored(f"{kept:%Y%m%d%H}", GFS)
        assert kept in EarthCloudModelDownloader(httpx.Client())._due()

    def test_the_default_window_is_the_year_before_icon(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        due = EarthCloudModelGfsDownloader(httpx.Client())._due()
        assert due == sorted(due, reverse=True)
        assert all(slot.hour % 6 == 0 for slot in due)
        assert 4 * 365 - 5 <= len(due) <= 4 * 365
        assert datetime.now(UTC) - due[0] >= timedelta(hours=24)

    def test_every_run_between_two_times(self):
        first = datetime(2026, 1, 1, 0, tzinfo=UTC)
        last = datetime(2026, 1, 2, 5, 59, tzinfo=UTC)
        slots = every_run(first, last)
        assert slots[0] == datetime(2026, 1, 2, 0, tzinfo=UTC)
        assert slots[-1] == first and len(slots) == 5


def _run(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


class TestIconArchive:
    NOW = _run(22, 0)
    # The first is the newest run DWD no longer keeps at ``NOW``.
    RUNS = (_run(21, 6), _run(21, 0), _run(20, 18), _run(20, 12), _run(20, 6),
            _run(20, 0), _run(19, 18))  # fmt: skip
    # A folder that lacks one of the runs.
    LACKING = (f"{earth_cloud_model.ARCHIVE}/icon/p/HHL/lvt1/150/lv1/121", _run(20, 6))
    PAGE = 3

    def _server(self, asked: list[str], absent: Collection[str] = ()):
        """The archive: every run of ``RUNS`` in every folder but the one of
        ``LACKING``, listed ``PAGE`` runs at a time; every file 10 bytes but
        those of ``absent``. Only whole files go to ``asked``, not the byte
        that tells whether there is one."""

        def answer(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "Range" not in request.headers:
                asked.append(url)
            if url.endswith(".grib2"):
                return httpx.Response(404 if url in absent else 200, content=b"x" * 10)
            assert request.url.params["delimiter"] == "/s/PT"
            prefix = request.url.params["prefix"]
            folder = f"{earth_cloud_model.ARCHIVE}/{prefix.removesuffix('/r/')}"
            runs = sorted(run for run in self.RUNS if (folder, run) != self.LACKING)
            start = int(request.url.params.get("continuation-token", "0"))
            page = runs[start : start + self.PAGE]
            body = "".join(
                f"<CommonPrefixes><Prefix>icon/{prefix}{run:%Y-%m-%dT%H:%M}/s/PT/"
                "</Prefix></CommonPrefixes>"
                for run in page
            )
            if start + self.PAGE < len(runs):
                body += f"<NextContinuationToken>{start + self.PAGE}</NextContinuationToken>"
            return httpx.Response(
                200,
                text='<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<Prefix>icon/{prefix}</Prefix>{body}</ListBucketResult>",
            )

        return answer

    def _downloader(self, tmp_path, monkeypatch, asked, compose=None, absent=()):
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        monkeypatch.setattr(earth_cloud_model, "datetime", _clock(self.NOW))
        monkeypatch.setattr(
            earth_cloud_model.Icon, "cells", lambda self, read: read("CLAT")
        )
        for model in (earth_cloud_model.Icon, earth_cloud_model.Gfs):
            monkeypatch.setattr(
                model, "wind_cells", lambda self, read: [read(n) for n in self.winds]
            )
        monkeypatch.setattr(
            earth_cloud_model, "read_grib", lambda path: path.read_bytes()
        )
        monkeypatch.setattr(
            earth_cloud_model,
            "compose",
            compose
            or (lambda cells, winds: {n: np.zeros((2, 4), np.uint8) for n in STORED}),
        )
        return EarthCloudModelIconArchiveDownloader(
            httpx.Client(transport=httpx.MockTransport(self._server(asked, absent)))
        )

    def test_the_files_of_icon_from_the_copy(self):
        slot = _run(20, 12)
        live, archived = ICON.files(slot), ICON_ARCHIVE.files(slot)
        assert archived == {
            name: part._replace(url=part.url.replace(ICON.source, ICON_ARCHIVE.source))
            for name, part in live.items()
        }
        assert archived["CLC_60"].url == (
            "https://data.source.coop/bkr/icon/icon/p/CLC/lvt1/150/lv1/60/r/"
            "2026-12-20T12%3A00/s/PT000H00M.grib2"
        )
        # Its pictures are ICON's.
        assert (ICON_ARCHIVE.name, ICON_ARCHIVE.recipe) == (ICON.name, ICON.recipe)
        assert MODELS[ICON_ARCHIVE.name] is ICON
        assert ICON_ARCHIVE.folder != ICON.folder

    def test_due_slots_are_archived_runs_without_an_icon_picture(
        self, tmp_path, monkeypatch
    ):
        asked = []
        downloader = self._downloader(tmp_path, monkeypatch, asked)
        _stored("2026122018", ICON)
        _stored("2026122012", GFS)
        due = [_run(21, 0), _run(20, 12), _run(20, 0), _run(19, 18)]
        assert downloader._due() == due
        assert downloader._due(force=True) == due
        assert downloader._due(slots=[_run(20, 3), _run(20, 0)]) == [_run(20, 0)]
        # Each folder of the cloud files listed once, page by page.
        folders = {
            part.url.rsplit("/r/", 1)[0]
            for name, part in ICON_ARCHIVE.files(_run(20, 0)).items()
            if name not in ICON.winds
        }
        assert len(asked) == len(folders) * 3 - 1
        assert all(url.startswith(f"{earth_cloud_model.ARCHIVE}?") for url in asked)

    def test_replaces_a_gfs_picture_and_drops_its_files(self, tmp_path, monkeypatch):
        asked = []
        downloader = self._downloader(tmp_path, monkeypatch, asked)
        frame = "2026122012"
        _stored(frame, GFS)
        _stored("2026122018", ICON)
        live = tmp_path / earth_cloud_model.FETCH / "icon" / "2026122200"
        live.mkdir(parents=True)

        downloader.download(slots=[_run(20, 12), _run(20, 18)])

        # On two connections, each file once.
        files = [url for url in asked if url.endswith(".grib2")]
        assert sorted(files) == sorted(
            part.url for part in ICON_ARCHIVE.files(_run(20, 12)).values()
        )
        assert is_current(earth_cloud_model.model_path(frame), "icon")
        assert not list((tmp_path / earth_cloud_model.FETCH / "icon-archive").iterdir())
        assert not (tmp_path / RAW).exists()
        # The live collector's files are its own.
        assert live.exists()
        assert (tmp_path / "metadata-icon-archive.json").exists()

    def test_never_overwrites_an_icon_picture(self, tmp_path, monkeypatch):
        """The live collector may write the slot while the archive's composes."""
        frame = "2026122012"

        def compose(cells, winds):
            _stored(frame, ICON)
            return {n: np.ones((2, 4), np.uint8) for n in STORED}

        downloader = self._downloader(tmp_path, monkeypatch, [], compose)
        downloader.download(slots=[_run(20, 12)])
        stored = read_model(earth_cloud_model.model_path(frame))
        assert stored is not None and not stored["base"].any()

    def test_a_missing_file_stops_both_connections(self, tmp_path, monkeypatch):
        slot = _run(20, 12)
        urls = [part.url for part in ICON_ARCHIVE.files(slot).values()]
        asked = []
        downloader = self._downloader(tmp_path, monkeypatch, asked, absent=urls[2:3])
        downloader.download(slots=[slot])
        files = [url for url in asked if url.endswith(".grib2")]
        assert urls[2] in files and len(files) <= 4
        assert not earth_cloud_model.model_path("2026122012").exists()
        # What came waits for the next run.
        folder = tmp_path / earth_cloud_model.FETCH / "icon-archive" / "2026122012"
        assert len(list(folder.glob("*.grib2"))) == len(files) - 1

    def _without_winds(self, tmp_path, monkeypatch, slot, compose=None):
        """The downloader of an archive that lacks one wind of ``slot``, with
        the winds of GFS kept, and the files it is asked for."""
        asked = []
        absent = [ICON_ARCHIVE.files(slot)["v300"].url]
        downloader = self._downloader(tmp_path, monkeypatch, asked, compose, absent)
        kept = tmp_path / RAW / "gfs" / f"{slot:%Y%m%d%H}"
        kept.mkdir(parents=True)
        for field in GFS.winds:
            (kept / f"{field}.grib2").write_bytes(f"gfs {field}".encode())
        return downloader, asked

    def test_winds_the_archive_lacks_come_from_gfs(self, tmp_path, monkeypatch):
        slot, given = _run(20, 12), []

        def compose(cells, winds):
            given.append((cells, winds))
            return {n: np.zeros((2, 4), np.uint8) for n in STORED}

        downloader, asked = self._without_winds(tmp_path, monkeypatch, slot, compose)
        _stored("2026122012", GFS)
        waiting = tmp_path / earth_cloud_model.FETCH / "icon-archive"
        for frame in ("2026122012", "2026122006"):
            (waiting / frame).mkdir(parents=True)
            (waiting / frame / "CLAT.grib2").write_bytes(b"waited")

        downloader.download(slots=[slot])

        # All four winds of GFS, and no wind of ICON fetched.
        assert given == [(b"waited", [f"gfs {f}".encode() for f in GFS.winds])]
        assert sorted(url for url in asked if url.endswith(".grib2")) == sorted(
            part.url
            for name, part in ICON_ARCHIVE.files(slot).items()
            if name not in {*ICON.winds, "CLAT"}
        )
        path = earth_cloud_model.model_path("2026122012")
        assert is_current(path, "icon", "gfs")
        assert not is_current(path, "icon") and not is_current(path, "gfs")
        # GFS's files stay, and so do those of a run that lacks a cloud file.
        assert len(list((tmp_path / RAW / "gfs" / "2026122012").iterdir())) == 4
        assert [p.name for p in waiting.iterdir()] == ["2026122006"]
        metadata = (tmp_path / "metadata-icon-archive.json").read_text()
        assert ICON.credit in metadata and GFS.credit in metadata

    def test_a_run_without_winds_nor_gfs_is_not_due(
        self, tmp_path, monkeypatch, caplog
    ):
        slot = _run(20, 12)
        absent = [ICON_ARCHIVE.files(slot)["u700"].url]
        downloader = self._downloader(tmp_path, monkeypatch, [], absent=absent)
        with caplog.at_level("INFO", earth_cloud_model.logger.name):
            assert downloader._due(slots=[slot, _run(20, 0)]) == [_run(20, 0)]
            assert slot not in downloader._due()
        assert [r.getMessage() for r in caplog.records] == [
            f"{downloader.name}: 1 runs without winds, nor GFS's"
        ]

    def test_a_picture_with_gfs_winds_gives_way_to_one_all_of_icon(
        self, tmp_path, monkeypatch
    ):
        slot = _run(20, 12)
        path = earth_cloud_model.model_path
        _ = self._without_winds(tmp_path, monkeypatch, slot)
        _stored("2026122012", ICON, GFS)
        # The same again, and GFS even when forced, leave it.
        lacking, _ = self._without_winds(tmp_path / "x", monkeypatch, slot)
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path)
        assert slot not in lacking._due()
        gfs = EarthCloudModelGfsDownloader(httpx.Client())
        assert gfs._due(force=True, slots=[slot]) == []
        # The live collector would replace it.
        live = EarthCloudModelDownloader(httpx.Client())
        assert live._due(slots=[slot]) == [slot]
        # So does the archive once it has the winds.
        whole = self._downloader(tmp_path, monkeypatch, [])
        whole.download(slots=[slot])
        assert is_current(path("2026122012"), "icon")
        assert slot not in whole._due()

    def test_never_overwrites_a_better_picture(self, tmp_path, monkeypatch):
        """One all of ICON may come while the archive's composes."""

        def compose(cells, winds):
            _stored("2026122012", ICON)
            return {n: np.ones((2, 4), np.uint8) for n in STORED}

        slot = _run(20, 12)
        downloader, _ = self._without_winds(tmp_path, monkeypatch, slot, compose)
        downloader.download(slots=[slot])
        assert is_current(earth_cloud_model.model_path("2026122012"), "icon")

    def test_backs_off_longer_on_each_error(self, tmp_path, monkeypatch):
        asked, waits = [], []
        downloader = self._downloader(tmp_path, monkeypatch, asked)
        answers = iter([503, 429, 200])
        downloader.client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(next(answers), content=b"x")
            )
        )
        monkeypatch.setattr(downloader._pace, "take", lambda count: None)
        monkeypatch.setattr(earth_cloud_model.time, "sleep", waits.append)
        assert downloader._fetch_file("https://example.org/f", tmp_path / "f")
        assert waits == [
            earth_cloud_model.RETRY_PAUSE_SECONDS,
            2 * earth_cloud_model.RETRY_PAUSE_SECONDS,
        ]
