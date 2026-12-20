import numpy as np

from space_map_data.download.providers.images.earth_sentinel2 import NODATA
from space_map_data.launch_imagery import water
from space_map_data.launch_imagery.grid import Box

# Four tiles of the map's first site level: the rim takes 3 km of each side.
BOX = Box(11, 0, 1024 * 1024, 1024, 1024 * 1024 + 1024)
QUARTERS = ("2026-Q1", "2026-Q2", "2026-Q3", "2025-Q4")
POND, WALL, DRY = np.s_[500:520, 500:520], np.s_[600:604, 600:640], (800, 800)


def _seasons() -> tuple[dict, dict, np.ndarray]:
    colours, infrareds = {}, {}
    for quarter in QUARTERS:
        colour = np.full((1024, 1024, 3), 900, np.int16)
        infrared = np.full((1024, 1024, 1), 2500, np.int16)
        colour[POND], infrared[POND] = 300, 100
        colours[quarter], infrareds[quarter] = colour, infrared
    light = np.full((1024, 1024), 40, np.uint8)
    light[560:660, 560:680] = 160
    return colours, infrareds, light


def _masks(colours: dict, infrareds: dict, light: np.ndarray) -> dict:
    coarse = BOX.at(9).shape
    served = {quarter: np.zeros(coarse, np.uint8) for quarter in QUARTERS}
    return water.season_masks(
        colours, infrareds, light, np.zeros(coarse, bool), served, BOX
    )


class TestSeasonMasks:
    def test_a_pond_is_water_and_a_swinging_shadow_is_not(self):
        colours, infrareds, light = _seasons()
        for depth, quarter in zip((16, 6, 4, 14), QUARTERS, strict=True):
            shadow = np.s_[600 - depth : 600, 600:640]
            colours[quarter][shadow], infrareds[quarter][shadow] = 250, 150
        for mask in _masks(colours, infrareds, light).values():
            assert mask[POND].min() > 200
            assert mask[580:600, 600:640].max() < 60
            assert mask[DRY] == 0

    def test_a_lagoon_with_plants_in_one_season_stays_water(self):
        colours, infrareds, light = _seasons()
        colours[QUARTERS[2]][POND], infrareds[QUARTERS[2]][POND] = 240, 600
        mask = _masks(colours, infrareds, light)[QUARTERS[2]]
        assert mask[POND].min() > 200

    def test_a_pond_that_dries_is_ground_that_season(self):
        colours, infrareds, light = _seasons()
        colours[QUARTERS[1]][POND], infrareds[QUARTERS[1]][POND] = 900, 2200
        mask = _masks(colours, infrareds, light)[QUARTERS[1]]
        assert mask[505:515, 505:515].max() == 0

    def test_a_gap_in_a_season_takes_the_water_of_the_others(self):
        colours, infrareds, light = _seasons()
        hole = np.s_[400:620, 400:620]
        colours[QUARTERS[2]][hole] = infrareds[QUARTERS[2]][hole] = NODATA
        mask = _masks(colours, infrareds, light)[QUARTERS[2]]
        assert mask[510, 510] > 200
        assert mask[450, 450] == 0

    def test_ground_that_two_seasons_miss_is_dry(self):
        colours, infrareds, light = _seasons()
        hole = np.s_[700:900, 700:900]
        for quarter in QUARTERS[:2]:
            colours[quarter][hole] = infrareds[quarter][hole] = NODATA
        for mask in _masks(colours, infrareds, light).values():
            assert mask[DRY] == 0

    def test_what_no_season_saw_is_as_on_the_map(self):
        colours, infrareds, light = _seasons()
        for quarter in QUARTERS:
            colours[quarter][700:900, 700:900] = NODATA
            infrareds[quarter][700:900, 700:900] = NODATA
        assert _masks(colours, infrareds, light)[QUARTERS[0]][DRY] == 0


class TestSharpened:
    def _sharpened(self, infrared: np.ndarray, box: Box) -> np.ndarray:
        wide = Box(11, 0, 0, 64, 64)
        mask = np.zeros((64, 64), np.uint8)
        mask[:, :32] = 255
        levels = np.full((64, 64, 2), (20, 130), np.float32)
        seen = np.ones(box.shape, bool)
        return water.sharpened(mask, wide, infrared, seen, levels, wide, box)

    def test_the_edge_is_where_the_photo_has_it(self):
        box = Box(15, 256, 256, 768, 768)
        infrared = np.full(box.shape, 130, np.float32)
        infrared[:, : 256 + 12] = 20
        out = self._sharpened(infrared, box)
        shore = 256 + 12 - water.SHARP_MARGIN
        assert out[100, shore - 4] > 0.9
        assert out[100, shore + 4] < 0.1

    def test_a_photo_that_sees_no_water_is_not_followed(self):
        box = Box(15, 256, 256, 768, 768)
        out = self._sharpened(np.full(box.shape, 130, np.float32), box)
        # Ten pixels in: the photo's infrared would place the shore here.
        assert out[100, 256 - water.SHARP_MARGIN - 10] > 0.9
