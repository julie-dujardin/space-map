import numpy as np

from space_map_data.download.providers.images.earth_sentinel2 import NODATA
from space_map_data.launch_imagery import ground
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
        out, unseen = ground.repaired(seasons, "a")
        assert not unseen.any()
        assert abs(out[90:110, 90:110].mean() - whole.mean()) < 25

    def test_a_cloud_speck_goes_and_a_pond_stays(self):
        seasons = _seasons()
        seasons["a"][50:52, 50:52] = 5000
        for values in seasons.values():
            values[150:153, 150:153] = 200
        out, _ = ground.repaired(seasons, "a")
        assert out[50:52, 50:52].max() < 1200
        assert out[151, 151].max() < 300

    def test_what_no_season_saw_is_unseen(self):
        seasons = _seasons()
        for values in seasons.values():
            values[20:30, 20:30] = NODATA
        _, unseen = ground.repaired(seasons, "a")
        assert unseen[20:30, 20:30].all()


class TestFindSea:
    BOX = Box(11, 0, 1024 * 1024, 4096, 1024 * 1024 + 4096)

    def test_is_the_widest_water_at_the_edge(self):
        water = np.zeros(self.BOX.shape, bool)
        water[:, 3000:], water[:, :600], water[1000:3000, 1000:2500] = True, True, True
        sea = ground.find_sea(water, self.BOX)
        assert sea[:, 760:].all()
        assert not sea[:, :740].any()

    def test_a_pond_at_the_edge_is_none(self):
        water = np.zeros(self.BOX.shape, bool)
        water[:200, :200] = True
        assert not ground.find_sea(water, self.BOX).any()
