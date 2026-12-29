from dataclasses import replace

import numpy as np

from space_map_data.download.providers.images.earth_sentinel2 import NODATA
from space_map_data.launch_imagery import water
from space_map_data.launch_imagery.cap import NorthCap
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.ground import noon_sun

# Four tiles of the map's first site level: the rim takes 3 km of each side.
BOX = Box(11, 0, 1024 * 1024, 1024, 1024 * 1024 + 1024)
_CAP = NorthCap.around([(16.0, 69.2)], 1000, 11)
NORTH = replace(_CAP, x1=_CAP.x0 + 1024, y1=_CAP.y0 + 1024)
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


def _high(box: Box) -> list[str]:
    """The quarters with the highest sun."""
    return sorted(QUARTERS, key=lambda quarter: noon_sun(quarter, box))[-2:]


def _masks(colours: dict, infrareds: dict, light: np.ndarray, box: Box = BOX) -> dict:
    coarse = box.at(9).shape
    served = {quarter: np.zeros(coarse, np.uint8) for quarter in QUARTERS}
    return water.season_masks(
        colours, infrareds, light, np.zeros(coarse, bool), served, box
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

    def test_lava_and_shade_are_ground_and_a_pond_and_the_deep_sea_are_not(self):
        colours, infrareds, light = _seasons()
        lava, cliff = np.s_[300:400, 200:300], np.s_[600:700, 200:300]
        pond, deep = np.s_[500:520, 380:400], np.s_[:, 512:]
        for quarter in QUARTERS:
            summer = quarter in _high(BOX)
            colours[quarter][lava], infrareds[quarter][lava] = 310, 300
            colours[quarter][cliff] = 1700 if summer else 900
            infrareds[quarter][cliff] = 2700 if summer else 550
            # Its glint, and a sea too dark to have a colour.
            colours[quarter][pond] = 760 if summer else 300
            infrareds[quarter][pond] = 720 if summer else 100
            colours[quarter][deep] = infrareds[quarter][deep] = 60
        coarse = BOX.at(9).shape
        sea = np.zeros(coarse, bool)
        sea[:, 128:] = True
        # Waves, where the map has water.
        served = {
            quarter: np.where(sea, 255, 0).astype(np.uint8) for quarter in QUARTERS
        }
        sea[130:150, 160:180] = False
        masks = water.season_masks(
            colours, infrareds, light, sea, served, BOX, lava=True
        )
        for mask in masks.values():
            assert mask[lava].max() == 0
            assert mask[cliff].max() == 0
            assert mask[pond].min() > 150
            assert mask[100:900, 530:750].min() > 200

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

    def test_a_shadow_of_the_low_sun_is_dry_in_the_wild_too(self):
        colours, infrareds, light = _seasons()
        slope = np.s_[700:740, 700:740]
        for quarter in (QUARTERS[0], QUARTERS[3]):
            colours[quarter][slope], infrareds[quarter][slope] = 250, 150
        hole = np.s_[600:840, 600:840]
        colours[QUARTERS[1]][hole] = infrareds[QUARTERS[1]][hole] = NODATA
        masks = _masks(colours, infrareds, light, NORTH)
        assert max(mask[slope].max() for mask in masks.values()) == 0
        assert min(mask[POND].min() for mask in masks.values()) > 200

    def test_a_lake_under_ice_half_the_year_is_water_in_the_other_half(self):
        colours, infrareds, light = _seasons()
        for quarter in (QUARTERS[0], QUARTERS[3]):
            colours[quarter][:], infrareds[quarter][:] = 7000, 6000
        light[:] = 120
        masks = _masks(colours, infrareds, light, NORTH)
        for quarter in QUARTERS[1:3]:
            assert masks[quarter][505:515, 505:515].min() > 200
        for quarter in (QUARTERS[0], QUARTERS[3]):
            assert masks[quarter].max() == 0

    def test_a_rocky_slope_under_snow_half_the_year_is_no_water(self):
        colours, infrareds, light = _seasons()
        slope = np.s_[700:760, 700:760]
        # Grey rock passes for shallow water, and its shadow in autumn for deep.
        for quarter, green, near in zip(
            QUARTERS, (7000, 7000, 600, 250), (6000, 6000, 850, 150), strict=True
        ):
            colours[quarter][slope], infrareds[quarter][slope] = green, near
        light[680:780, 680:780] = 120
        masks = _masks(colours, infrareds, light, NORTH)
        assert max(mask[710:750, 710:750].max() for mask in masks.values()) < 30

    def test_a_shadow_on_bright_ground_is_no_water_under_ice(self):
        colours, infrareds, light = _seasons()
        desert = Box(11, 0, 550 * 1024, 1024, 551 * 1024)
        yard, shadow = np.s_[560:660, 560:680], np.s_[600:616, 600:640]
        for quarter in QUARTERS:
            colours[quarter][yard], infrareds[quarter][yard] = 2200, 2800
        for quarter in (QUARTERS[0], QUARTERS[3]):
            colours[quarter][shadow], infrareds[quarter][shadow] = 250, 150
        masks = _masks(colours, infrareds, light, desert)
        assert max(mask[shadow].max() for mask in masks.values()) < 60

    def test_rock_that_a_season_did_not_see_is_no_water(self):
        colours, infrareds, light = _seasons()
        slope = np.s_[700:760, 700:760]
        for quarter, green, near in zip(
            QUARTERS, (7000, NODATA, 600, 7000), (6000, NODATA, 850, 6000), strict=True
        ):
            colours[quarter][slope], infrareds[quarter][slope] = green, near
        masks = _masks(colours, infrareds, light, NORTH)
        assert max(mask[710:750, 710:750].max() for mask in masks.values()) < 30

    def test_a_lake_that_only_the_winter_saw_is_as_on_the_map(self):
        colours, infrareds, light = _seasons()
        lake = np.s_[300:700, 300:700]
        for quarter in QUARTERS:
            colours[quarter][lake], infrareds[quarter][lake] = 300, 100
        for quarter in QUARTERS[1:3]:
            colours[quarter][lake] = infrareds[quarter][lake] = NODATA
        coarse = NORTH.at(9).shape
        served = {quarter: np.full(coarse, 255, np.uint8) for quarter in QUARTERS}
        masks = water.season_masks(
            colours, infrareds, light, np.zeros(coarse, bool), served, NORTH
        )
        assert min(mask[500, 500] for mask in masks.values()) > 200

    def test_a_muddy_river_under_ice_in_one_season_is_water_in_the_others(self):
        colours, infrareds, light = _seasons()
        plains = Box(11, 0, 500 * 1024, 1024, 501 * 1024)
        river = np.s_[700:740, 400:700]
        for quarter in QUARTERS:
            iced = quarter.endswith("Q1")
            colours[quarter][river] = 7000 if iced else 900
            infrareds[quarter][river] = 6000 if iced else 450
        masks = _masks(colours, infrareds, light, plains)
        for quarter in QUARTERS[1:]:
            assert masks[quarter][705:735, 450:650].min() > 200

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
