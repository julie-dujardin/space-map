from types import SimpleNamespace

import numpy as np
import pytest

from space_map_data.launch_imagery.grid import TILE, Box
from space_map_data.launch_imagery.sites import BLOCK_LEVEL
from space_map_data.launch_imagery.structures.shade import covered
from space_map_data.launch_imagery.structures.survey import Survey, _levelled

EQUATOR = TILE << 14
# There a cell is as wide as it is high.
BOX = Box(15, 0, EQUATOR, 200, EQUATOR + 200)
CELL_M = BOX.metres * BOX.shrink


class TestCovered:
    """A tower of 20 m has its shadow to the east, a metre for each of its own."""

    def _reach(self, slope: float | None) -> float:
        """Metres from the tower to the end of its shadow."""
        solid = np.zeros(BOX.shape, np.float32)
        solid[90:100, 50:60] = 20
        owner = np.where(solid > 0, 0, -1)
        ground = None
        if slope is not None:
            east = np.maximum(np.arange(200) - 59, 0) * CELL_M
            ground = np.broadcast_to(2000 - slope * east, BOX.shape)
        cover, _ = covered(solid, owner, np.array([(1.0, 0)]), BOX, ground)
        return (np.flatnonzero(cover[95] > 0).max() - 59) * CELL_M

    def test_ends_where_it_meets_the_ground(self):
        assert self._reach(None) == pytest.approx(20, abs=2)
        assert self._reach(0) == pytest.approx(20, abs=2)
        assert self._reach(0.5) == pytest.approx(40, abs=3)
        assert self._reach(-0.5) == pytest.approx(20 / 1.5, abs=2)

    def test_has_the_height_over_the_ground_where_it_lies(self):
        solid = np.zeros(BOX.shape, np.float32)
        solid[90:100, 50:60] = 20
        ground = np.where(np.arange(200) > 65, 1990.0, 2000)
        ground = np.broadcast_to(ground, BOX.shape)
        owner = np.where(solid > 0, 0, -1)
        cover, _ = covered(solid, owner, np.array([(1.0, 0)]), BOX, ground)
        flat, _ = covered(solid, owner, np.array([(1.0, 0)]), BOX)
        past = 59 + round(25 / CELL_M)
        assert not flat[95, past] and cover[95, past] > 0

    def test_is_nothing_for_a_roof_below_its_ground(self):
        solid = np.zeros(BOX.shape, np.float32)
        solid[90, 50] = -0.1
        owner = np.where(solid < 0, 0, -1)
        ground = np.full(BOX.shape, 2000.0)
        cover, _ = covered(solid, owner, np.array([(1.0, 0)]), BOX, ground)
        assert not cover.any()


def test_a_roof_among_the_ground_is_none_where_the_site_says_so():
    seen = np.full((2, TILE, TILE), 100, np.float32)
    seen[:, 90:100, 50:60] = 107
    owner = np.full(BOX.shape, -1)
    owner[90:100, 50:60] = 0
    rows = [{"id": "service"}]

    def height(*mistaken: str) -> float:
        structures = SimpleNamespace(lidar="any", hilly=False, mistaken=mistaken)
        x, y, _, _ = BOX.at(BLOCK_LEVEL).tiles()
        window = SimpleNamespace(
            box=BOX,
            owner=owner,
            site=SimpleNamespace(
                structures=structures, buildings=rows, cells=lambda _block: seen
            ),
            store=SimpleNamespace(made=lambda _name, make: make()),
            _surveyed=lambda: [((x, y), BOX)],
        )
        return Survey._land.func(window)[0][95, 55]

    assert height() < 2
    assert height("service") == pytest.approx(7)


def test_a_building_stands_on_level_ground():
    ground = np.broadcast_to(np.arange(10.0), (4, 10))
    owner = np.full((4, 10), -1)
    owner[1:3, 2:5] = 0
    owner[1:3, 7:9] = 2
    out = _levelled(ground, owner)
    assert (out[1:3, 2:5] == 3).all()
    assert (out[1:3, 7:9] == 7.5).all()
    assert np.array_equal(out[0], ground[0])
