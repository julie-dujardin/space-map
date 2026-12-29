import numpy as np

from space_map_data.download.providers.images.earth_sentinel2 import NODATA
from space_map_data.launch_imagery import ground
from space_map_data.launch_imagery.cap import NorthCap, SouthCap
from space_map_data.launch_imagery.grid import Box


def _seasons() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(2)
    land = rng.normal(800, 20, (200, 200, 1)).astype(np.int16)
    return {
        name: np.repeat(land + shift, 3, -1)
        for name, shift in (("a", 0), ("b", 100), ("c", -100), ("d", 50))
    }


class TestRepaired:
    def test_a_hole_takes_the_other_seasons_in_its_own_tone(self):
        seasons = _seasons()
        whole = seasons["a"].copy()
        seasons["a"][90:110, 90:110] = NODATA
        out, unseen = ground.repaired(seasons, "a", snow=True)
        assert not unseen.any()
        assert abs(out[90:110, 90:110].mean() - whole.mean()) < 25

    def test_a_wide_hole_shows_the_quarter_that_the_map_shows_there(self):
        seasons = _seasons()
        seasons["d"] = seasons["d"] + np.int16(3000)
        for name in ("a", "b"):
            seasons[name][20:180, 20:180] = NODATA
        out, _ = ground.repaired(seasons, "a", snow=True)
        assert abs(out[90:110, 90:110].mean() - 3850) < 25
        out, _ = ground.repaired(seasons, "b", snow=True)
        assert abs(out[90:110, 90:110].mean() - 700) < 25

    def test_a_cloud_speck_goes_and_a_pond_stays(self):
        seasons = _seasons()
        seasons["a"][50:52, 50:52] = 5000
        for values in seasons.values():
            values[150:153, 150:153] = 200
        out, _ = ground.repaired(seasons, "a", snow=True)
        assert out[50:52, 50:52].max() < 1200
        assert out[151, 151].max() < 300

    def test_specks_of_snow_stay_in_a_snowy_season(self):
        seasons = _seasons()
        seasons["a"][:, 60:] = 7000
        seasons["a"][50:150, 100:130] = 900
        seasons["a"][100:102, 114:116] = 7000
        out, _ = ground.repaired(seasons, "a", snow=True)
        assert np.allclose(out, seasons["a"])

    def test_a_cloud_goes_where_there_is_no_snow(self):
        seasons = _seasons()
        seasons["a"][40:160:4, 40:160:4] = 7000
        out, _ = ground.repaired(seasons, "a", snow=False)
        assert out[42:158, 42:158].max() < 1200

    def test_a_dry_road_in_summer_takes_no_snow_of_the_winter(self):
        seasons = _seasons()
        seasons["b"][:], seasons["d"][100, 20:180] = 6000, NODATA
        seasons["a"][100, 20:180], seasons["c"][100, 20:180] = 1800, 1000
        out, _ = ground.repaired(seasons, "a", snow=True)
        assert out[95:106, 20:180].max() < 1900
        out, _ = ground.repaired(seasons, "d", snow=True)
        assert out[95:106, 20:180].max() < 1900

    def test_a_hole_beside_snow_does_not_glow(self):
        seasons = _seasons()
        seasons["a"][:, 100:] = 7000
        seasons["a"][80:120, 80:120] = NODATA
        out, _ = ground.repaired(seasons, "a", snow=True)
        assert out[80:120, 80:120].max() < 1100

    def test_what_no_season_saw_is_unseen(self):
        seasons = _seasons()
        for values in seasons.values():
            values[20:30, 20:30] = NODATA
        _, unseen = ground.repaired(seasons, "a", snow=True)
        assert unseen[20:30, 20:30].all()

    def test_lit_rock_stays_where_the_other_seasons_are_in_shade(self):
        seasons = _seasons()
        for name in ("b", "c", "d"):
            seasons[name][60:140, 60:140] = -40
        seasons["a"][60:140, 60:140] = 100
        seasons["a"][98:101, 98:101] = 900
        out, _ = ground.repaired(seasons, "a", snow=False)
        assert out[99, 99].max() < 200
        out, _ = ground.repaired(seasons, "a", snow=False, cliffs=True)
        assert np.allclose(out[99, 99], 900)

    def test_shade_below_zero_is_dark_and_keeps_its_order(self):
        seasons = _seasons()
        shade = np.linspace(-300, 400, 80).astype(np.int16)
        for values in seasons.values():
            values[60:140, 60:140] = shade[:, None, None]
        out, _ = ground.repaired(seasons, "a", snow=False, cliffs=True)
        column = out[60:140, 100, 0]
        assert column.min() > 0
        assert (np.diff(column) > 0).all()
        assert np.allclose(column[shade > 200], shade[shade > 200])

    def test_a_wide_cloud_goes_and_fills_no_hole(self):
        seasons = _seasons()
        seasons["a"][60:140, 60:140] = 7000
        seasons["b"][80:120, 80:120] = NODATA
        for quarter in ("a", "b"):
            out, _ = ground.repaired(seasons, quarter, snow=False, cliffs=True)
            assert out[60:140, 60:140].max() < 1200


def test_snow_in_the_sun_is_not_water():
    colour = np.array([[[8000, 8200, 8400], [300, 400, 500]]], np.int16)
    infrared = np.array([[[7000], [80]]], np.int16)
    assert ground.is_water(colour, infrared).tolist() == [[False, True]]


def test_a_winter_near_a_pole_has_no_high_sun():
    north = NorthCap.around([(16.0, 69.2)], 25000, 10)
    south = SouthCap.around([(16.0, -69.2)], 25000, 10)
    cape = Box.of_tiles(10, 563, 347, 567, 351)
    names = ("2026-Q1", "2026-Q2", "2026-Q3", "2025-Q4")

    def sunny(box: Box) -> list[str]:
        return [name[-2:] for name in names if ground.has_high_sun(name, box)]

    assert sunny(north) == ["Q2", "Q3"]
    assert sunny(south) == ["Q1", "Q4"]
    assert sunny(cape) == ["Q1", "Q2", "Q3", "Q4"]


def test_the_brightness_of_the_year_is_without_its_snow():
    grounds = {
        name: np.full((4, 4, 3), value, np.float32)
        for name, value in (("a", 60), ("b", 70), ("c", 200), ("d", 220))
    }
    assert ground.brightness(grounds, snow=True).max() < 75
    assert ground.brightness(grounds, snow=False).min() > 120


class TestFindSea:
    BOX = Box(11, 0, 1024 * 1024, 4096, 1024 * 1024 + 4096)

    def test_is_the_open_water_at_the_edge(self):
        water = np.zeros(self.BOX.shape, bool)
        ocean, bay = np.s_[:, 3000:], np.s_[:1500, :700]
        lagoon, lake = np.s_[2500:, :300], np.s_[200:2000, 1000:2800]
        for part in (ocean, bay, lagoon, lake):
            water[part] = True
        sea = ground.find_sea(water, self.BOX)
        assert sea[:, 750:].all()
        assert sea[:375, :175].all()
        assert not sea[375:, :750].any()
        assert not sea[:, 175:750].any()

    def test_a_pond_at_the_edge_is_none(self):
        water = np.zeros(self.BOX.shape, bool)
        water[:200, :200] = True
        assert not ground.find_sea(water, self.BOX).any()


def test_the_ground_fades_at_a_patch_beside_it():
    box = Box.of_tiles(9, 540, 118, 541, 118)
    beside = Box.of_tiles(10, 1076, 236, 1080, 237)
    alone, edge = ground.rim(box), ground.rim(box, beside)
    column = beside.at(9).x1 - box.x0
    middle = len(edge) // 2
    assert (edge[:, :column] == 1).all()
    assert edge[middle, column] == 1
    assert alone[middle, column] == 0
    past = column + round(ground.RIM_M / box.metres) + 1
    assert np.allclose(edge[:, past:], alone[:, past:])
