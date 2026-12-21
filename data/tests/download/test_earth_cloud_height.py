"""Tests for the cloud-top height of the Earth cloud snapshots."""

import numpy as np
import pytest

from space_map_data.download.providers.images import earth_cloud_mask
from space_map_data.download.providers.images.earth_cloud_height import (
    HEIGHT_KM,
    KELVIN_PER_LEVEL,
    Heights,
    compose_heights,
    height_of,
    infrared_height,
)

WIDTH, HEIGHT, CAP_SIZE = 2048, 1024, 1024
GROUND = 60


def _level(km: float) -> int:
    """The picture level whose deficit under ``GROUND`` gives ``km``."""
    deficit = np.interp(km, height_of(np.arange(120.0)), np.arange(120.0))
    return round(GROUND + deficit / KELVIN_PER_LEVEL)


def _byte(km: float) -> int:
    return round(km / HEIGHT_KM * 255)


@pytest.fixture(autouse=True)
def small_grid(monkeypatch):
    monkeypatch.setattr(earth_cloud_mask, "WIDTH", WIDTH)
    monkeypatch.setattr(earth_cloud_mask, "HEIGHT", HEIGHT)
    monkeypatch.setattr(earth_cloud_mask, "CAP_SIZE", CAP_SIZE)


def _row(lat: float, height: int = HEIGHT) -> int:
    return int((90 - lat) / 180 * height)


class TestHeightOf:
    """Height of a deficit under the clear sky."""

    def test_rises_with_the_deficit(self):
        heights = height_of(np.arange(0.0, 120.0, 4.0))
        assert heights[0] == pytest.approx(1.5)
        assert (np.diff(heights) >= 0).all()
        assert height_of(np.array(40.0)) == pytest.approx(10.0)
        assert heights[-1] < HEIGHT_KM


class TestInfraredHeight:
    """Height of a full-size infrared picture."""

    def test_cloud_colder_than_the_clear_sky_is_higher(self):
        image = np.full((HEIGHT, WIDTH), GROUND, dtype=np.uint8)
        image[400:600, 1000:1200] = _level(10.0)
        clear = [np.full((HEIGHT // 8, WIDTH // 8), GROUND, dtype=np.uint8)] * 12

        heights = infrared_height(image, clear)

        assert heights.valid[500, 1100] == 1
        assert heights.height[500, 1100] == pytest.approx(10.0, abs=0.1)
        assert heights.height[500, 100] == pytest.approx(1.5)

    def test_a_blank_area_is_not_valid(self):
        image = np.full((HEIGHT, WIDTH), GROUND, dtype=np.uint8)
        image[300:700, :800] = earth_cloud_mask.INFRARED_BLANK
        clear = [np.full((HEIGHT // 8, WIDTH // 8), GROUND, dtype=np.uint8)] * 12

        heights = infrared_height(image, clear)

        assert heights.valid[500, 400] == 0
        assert heights.height[500, 400] == 0
        assert heights.valid[500, 1500] == 1
        assert heights.blank > 0.1

    def test_another_picture_fills_the_blank(self):
        shape = (HEIGHT, WIDTH)
        valid = np.ones(shape, dtype=np.float32)
        valid[:, : WIDTH // 2] = 0
        heights = Heights(valid * 4, valid.copy())

        heights.fill(Heights(np.full(shape, 8, dtype=np.float32), np.ones(shape)))

        assert heights.height[500, 10] == 8
        assert heights.height[500, -10] == 4
        assert heights.blank == 0


class TestCompose:
    """The stored map and caps."""

    @staticmethod
    def _heights(cloud_band: bool) -> Heights:
        """6 km everywhere; 10 km at 62-70° when ``cloud_band``."""
        height = np.full((HEIGHT, WIDTH), 6.0, dtype=np.float32)
        if cloud_band:
            height[_row(69) : _row(63)] = 10
            height[_row(-63) : _row(-69)] = 10
        return Heights(height, np.ones((HEIGHT, WIDTH), dtype=np.float32))

    @staticmethod
    def _opaque() -> np.ndarray:
        return np.full((HEIGHT, WIDTH), 255, dtype=np.uint8)

    def test_the_map_has_half_the_size_and_fills_the_poles(self):
        parts = compose_heights(self._heights(cloud_band=True), self._opaque())

        result = parts["map"]
        assert result.shape == (HEIGHT // 2, WIDTH // 2)
        assert result[HEIGHT // 4, 0] == _byte(6)
        assert result[_row(85, HEIGHT // 2), 10] == _byte(10)
        assert result[_row(-85, HEIGHT // 2), 10] == _byte(10)

    def test_without_cloud_near_the_pole_the_fill_is_a_default(self):
        heights = self._heights(cloud_band=False)
        opacity = self._opaque()
        opacity[: _row(60)] = 0

        result = compose_heights(heights, opacity)["map"]

        assert result[_row(85, HEIGHT // 2), 10] == _byte(3)
        assert result[_row(-85, HEIGHT // 2), 10] == _byte(6)

    def test_the_fill_counts_only_what_the_mask_calls_cloud(self):
        heights = self._heights(cloud_band=True)
        opacity = self._opaque()
        # Cold clear ground at 62-70° N reads 10 km; the cloud there is 4 km.
        band = slice(_row(69), _row(63))
        opacity[band, : WIDTH // 2] = 0
        heights.height[band, WIDTH // 2 :] = 4

        result = compose_heights(heights, opacity)["map"]

        assert result[_row(85, HEIGHT // 2), 10] == _byte(4)

    def test_a_cap_has_the_pole_in_the_middle(self):
        parts = compose_heights(self._heights(cloud_band=True), self._opaque())

        cap = parts["north"]
        assert cap.shape == (CAP_SIZE // 2, CAP_SIZE // 2)
        middle = CAP_SIZE // 4
        assert cap[middle, middle] == _byte(10)
        # The edge of the cap is at 45° of latitude.
        assert cap[middle, 0] == _byte(6)
        assert parts["south"][middle, middle] == _byte(10)

    def test_clear_sky_adds_nothing_to_a_pixel(self):
        heights = self._heights(cloud_band=False)
        heights.height[:] = 1.5
        opacity = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
        row = HEIGHT // 2
        heights.height[row, 100] = 12
        opacity[row, 100] = 255
        # Thin cloud at 3 km beside thick cloud at 12 km.
        heights.height[row, 200:202] = (3, 12)
        opacity[row, 200:202] = (51, 204)

        result = compose_heights(heights, opacity)["map"]

        assert result[row // 2, 50] == _byte(12)
        assert result[row // 2, 100] == _byte(0.2 * 3 + 0.8 * 12)

    def test_clear_sky_takes_the_height_of_the_nearest_cloud(self):
        heights = self._heights(cloud_band=False)
        opacity = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
        row = HEIGHT // 2
        heights.height[row - 4 : row + 4, :8] = 12
        opacity[row - 4 : row + 4, :8] = 255
        heights.height[row - 4 : row + 4, 600:608] = 2
        opacity[row - 4 : row + 4, 600:608] = 255

        result = compose_heights(heights, opacity)["map"][row // 2]

        assert result[20] == _byte(12)
        assert result[290] == _byte(2)
        # Across the date line.
        assert result[-20] == _byte(12)


def test_heights_and_mask_measure_the_same_blank():
    valid = np.ones((HEIGHT, WIDTH), dtype=np.float32)
    valid[: HEIGHT // 6 + 1] = 0
    valid[-HEIGHT // 6 - 1 :] = 0

    heights = Heights(valid.copy(), valid)
    infrared = earth_cloud_mask.Infrared(valid.copy(), valid)

    assert heights.blank == infrared.blank
