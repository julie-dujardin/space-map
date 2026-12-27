"""Scanned charts drawn on the equirectangular grid of a map."""

import numpy as np
import pytest
import tifffile
from PIL import Image

from space_map_data.ingest.providers.textures import charts, config

GREY = [72, 72, 72]


def _at(sheet: dict, lon: float, lat: float) -> tuple[float, float] | None:
    x, y, inside = charts.sheet_pixels(sheet, np.array([[lat]]), np.array([[lon]]))
    return (float(x[0, 0]), float(y[0, 0])) if inside[0, 0] else None


class TestSheetPixels:
    def test_mercator(self):
        sheet = {
            "crop": [10, 20, 210, 220],
            "projection": "mercator",
            "lat_range": [-50, 50],
            "lon_range": [-100, 100],
        }
        assert _at(sheet, 0, 0) == pytest.approx((110, 120))
        assert _at(sheet, -50, 50) == pytest.approx((60, 20))
        up = np.arcsinh(np.tan(np.radians(30))) / np.arcsinh(np.tan(np.radians(50)))
        assert _at(sheet, 100, 30) == pytest.approx((210, 120 - 100 * up))
        assert _at(sheet, 101, 0) is None
        assert _at(sheet, 0, 51) is None

    def test_south_up(self):
        """East is to the left of a map with south at the top."""
        sheet = {
            "crop": [0, 0, 360, 140],
            "lat_range": [-70, 70],
            "lon_range": [-140, 220],
            "turn": 180,
        }
        assert _at(sheet, 40, 0) == pytest.approx((180, 70))
        assert _at(sheet, -130, -60) == pytest.approx((350, 10))
        assert _at(sheet, 150, 60) == pytest.approx((70, 130))

    def test_orthographic(self):
        sheet = {
            "crop": [0, 0, 200, 200],
            "projection": "orthographic",
            "centre": [-10, 20],
        }
        assert _at(sheet, -10, 20) == pytest.approx((100, 100))
        assert _at(sheet, -10, 50) == pytest.approx((100, 50))
        assert _at(sheet, 175, 0) is None
        assert _at(sheet | {"reach": 30}, -10, 49) is not None
        assert _at(sheet | {"reach": 30}, -10, 51) is None
        # A quarter turn clockwise takes north to the right.
        assert _at(sheet | {"turn": 90}, -10, 50) == pytest.approx((150, 100))

    @pytest.mark.parametrize(("pole", "away"), [(90, 1), (-90, -1)])
    def test_stereographic(self, pole, away):
        """Longitude 0 is at the bottom about the north pole, and at the top
        about the south pole. East is to the right on both."""
        sheet = {
            "crop": [0, 0, 200, 200],
            "projection": "stereographic",
            "lat_range": sorted([pole, pole / 2]),
            "centre": [0, pole],
        }
        assert _at(sheet, 33, pole) == pytest.approx((100, 100))
        radius = 100 * np.tan(np.radians(10)) / np.tan(np.radians(22.5))
        assert _at(sheet, 0, pole - 20 * away) == pytest.approx(
            (100, 100 + away * radius)
        )
        assert _at(sheet, 90, pole - 20 * away) == pytest.approx((100 + radius, 100))
        assert _at(sheet, 0, pole - 46 * away) is None


class TestCompose:
    @pytest.fixture(autouse=True)
    def _charts_dir(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "CHARTS_DIR", tmp_path / "charts")

    def _entry(self, tmp_path) -> dict:
        for name, level in (("a.png", 200), ("b.png", 100)):
            Image.fromarray(np.full((40, 100, 3), level, np.uint8)).save(
                tmp_path / name
            )
        box = {"crop": [0, 0, 100, 40], "lon_range": [-100, 100]}
        return {
            "file": "a.png",
            **box,
            "lat_range": [-40, 40],
            "sheets": [{"file": "b.png", **box, "lat_range": [-80, 80]}],
        }

    def test_a_sheet_fills_what_the_ones_before_leave_blank(self, tmp_path):
        path = charts.compose(self._entry(tmp_path), tmp_path)
        img = tifffile.imread(path)
        assert img.shape == (90, 180, 3)
        assert img[45, 90].tolist() == [200] * 3
        assert img[10, 90].tolist() == [100] * 3
        assert img[2, 90].tolist() == GREY
        assert img[45, 10].tolist() == GREY

    def test_the_frame_stays_out(self, tmp_path):
        scan = np.zeros((60, 120, 3), np.uint8)
        scan[10:50, 10:110] = 200
        Image.fromarray(scan).save(tmp_path / "framed.png")
        entry = {
            "file": "framed.png",
            "crop": [10, 10, 110, 50],
            "lat_range": [-72, 72],
        }
        img = tifffile.imread(charts.compose(entry, tmp_path))
        assert np.unique(img).tolist() == [GREY[0], 200]

    def test_the_sheets_take_the_tones_of_the_first(self, tmp_path):
        entry = self._entry(tmp_path)
        lats, lons = np.mgrid[1:-1:400j, 0 : 6 * np.pi : 1000j]
        ground = 140 + 40 * np.sin(lons)[..., None] * np.cos(3 * lats)[..., None]
        first = np.repeat(ground, 3, axis=2)
        Image.fromarray(first.astype(np.uint8)).save(tmp_path / "a.png")
        # The same ground on pinker paper, with less contrast.
        second = first * 0.5 + [90, 60, 70]
        Image.fromarray(second.astype(np.uint8)).save(tmp_path / "b.png")
        box = {"crop": [0, 0, 1000, 400], "lat_range": [-40, 40]}
        entry |= box | {"match_tones": True}
        entry["sheets"] = [
            {"file": "b.png", **box, "lon_range": [80, 280]},
        ]
        plain = tifffile.imread(
            charts.compose(entry | {"match_tones": False}, tmp_path)
        )
        toned = tifffile.imread(charts.compose(entry, tmp_path))
        near = np.s_[400:500, 400:1300]
        assert np.array_equal(plain[near], toned[near])
        far = np.concatenate([toned[300:600, 1450:], toned[300:600, :350]], axis=1)
        assert far.mean((0, 1)) == pytest.approx([140] * 3, abs=12)
        assert np.ptp(far.mean((0, 1))) < 3
        assert far.std() > 20

    def test_meridians_near_the_pole_are_erased(self, tmp_path):
        scan = np.full((800, 800, 3), 200, np.uint8)
        scan[399:401] = scan[:, 399:401] = 0
        # A stroke of a letter, on ground that has no line.
        scan[340:352, 440:443] = 30
        Image.fromarray(scan).save(tmp_path / "polar.png")
        entry = {
            "file": "polar.png",
            "crop": [0, 0, 800, 800],
            "projection": "stereographic",
            "lat_range": [45, 90],
            "centre": [0, 90],
        }
        assert tifffile.imread(charts.compose(entry, tmp_path))[0].min() < 50
        entry["pole_lines"] = {"every": 90, "within": 20}
        img = tifffile.imread(charts.compose(entry, tmp_path))
        width = img.shape[1]
        degree = width / 360
        assert img[: int(5 * degree)].min() > 190
        assert img[: int(19 * degree)].min() < 60
        assert img[int(25 * degree), width // 2 - 5 : width // 2 + 5].min() < 100

    def test_a_changed_value_replaces_the_map(self, tmp_path):
        entry = self._entry(tmp_path)
        first = charts.compose(entry, tmp_path)
        assert charts.compose(entry | {"description": "new"}, tmp_path) == first
        # What a stopped build leaves.
        first.with_suffix(".building").touch()
        second = charts.compose(entry | {"lat_range": [-30, 40]}, tmp_path)
        assert second != first
        assert list(config.CHARTS_DIR.iterdir()) == [second]

    def test_a_new_recipe_draws_the_map_again(self, tmp_path, monkeypatch):
        entry = self._entry(tmp_path)
        first = charts.compose(entry, tmp_path)
        monkeypatch.setattr(charts, "RECIPE", charts.RECIPE + 1)
        assert charts.compose(entry, tmp_path) != first
