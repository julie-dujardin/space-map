import numpy as np
import pytest
from scipy import ndimage

from space_map_data.launch_imagery.grid import Box, blur
from space_map_data.launch_imagery.structures.forest import Forest

BOX = Box(15, 9260000, 5723000, 9260400, 5723400)
CELL_M = BOX.metres * BOX.shrink
CROWNS_M, WALL_M, MOST_M = 10, 40, 25
SUNLIT = np.array((0.3, 0.42, 0.25), np.float32)
SHADED = np.array((0.14, 0.2, 0.2), np.float32)


@pytest.fixture
def forest() -> Forest:
    heights = np.full(BOX.shape, CROWNS_M, np.float32)
    nothing = np.zeros(BOX.shape, bool)
    return Forest.of(heights, MOST_M, nothing, ~nothing, BOX)


def _crowns() -> np.ndarray:
    """How light each crown is, about 0."""
    grain = blur(np.random.default_rng(1).normal(0, 1, BOX.shape), 1.5)
    return (grain / grain.std()).astype(np.float32)


def _picture(shade: np.ndarray) -> np.ndarray:
    """Forest whose crowns differ much in the sun, and little in ``shade``."""
    crowns = _crowns()[..., None]
    sunlit = SUNLIT * (1 + 0.2 * crowns)
    return np.where(shade[..., None], SHADED * (1 + 0.05 * crowns), sunlit)


class TestForest:
    def test_is_trees_with_leaves(self):
        heights = np.zeros(BOX.shape, np.float32)
        heights[:, 200:] = 8
        leaves = np.zeros(BOX.shape, bool)
        leaves[:200] = True
        built = np.zeros(BOX.shape, bool)
        built[90:110, 290:310] = True
        heights[60:70, 200:] = 0
        there = Forest.of(heights, MOST_M, built, leaves, BOX).there
        assert there[50, 300] and not there[100, 300]
        assert not there[65, 300]
        assert not there[50, 100] and not there[350, 300]


class TestShaded:
    """The shadow of a wall falls 1 m east for a metre of height, and at some
    places the photo has it a few metres to the side."""

    # The last column of the shadow on the ground.
    END = 300

    def _shaded(self, forest: Forest, light: np.ndarray) -> np.ndarray:
        cover = np.zeros(BOX.shape, np.float32)
        far = np.arange(BOX.shape[1]) - (self.END - WALL_M / CELL_M)
        cover[100:300] = np.where((far > 0) & (far < WALL_M / CELL_M), far * CELL_M, 0)
        flat = np.zeros((*BOX.shape, 2), np.float32)
        return forest.shaded(cover, flat, flat + (1, 0), light)

    def test_ends_sooner_on_crowns(self, forest):
        shade = self._shaded(forest, np.zeros(BOX.shape, np.float32))
        end = np.flatnonzero(shade[200]).max()
        assert end == pytest.approx(self.END - CROWNS_M / CELL_M, abs=3)

    @pytest.mark.parametrize(
        ("rows", "columns"), [(0, 0), (6, 0), (-6, 0), (0, 6), (0, -6), (10, 0)]
    )
    def test_takes_its_rim_from_the_photo(self, forest, rows, columns):
        shade = self._shaded(forest, np.zeros(BOX.shape, np.float32))
        seen = np.roll(shade, (rows, columns), (0, 1))
        found = self._shaded(forest, np.log(_picture(seen).mean(-1)))
        rim = seen & ~ndimage.binary_erosion(seen)
        # Less than a cell on average.
        assert (found != seen).sum() < rim.sum()


class TestTone:
    def test_shadow_becomes_sunlit_forest(self, forest):
        shade = np.zeros(BOX.shape, bool)
        shade[120:280, 120:280] = True
        picture = _picture(shade)
        tone = forest.tone(picture, shade, picture, ~shade)
        lightened = tone.of(picture, BOX)[130:270, 130:270]
        around = picture[~shade]
        assert lightened.mean((0, 1)) == pytest.approx(around.mean(0), abs=0.02)
        assert lightened.std((0, 1)) == pytest.approx(around.std(0), rel=0.35)

    def test_the_soft_rim_of_a_shadow_becomes_no_lighter_than_the_rest(self, forest):
        shade = np.zeros(BOX.shape, bool)
        shade[120:280, 120:280] = True
        inside = ndimage.distance_transform_edt(shade)[..., None]
        picture = _picture(shade)
        picture = np.where(
            shade[..., None], picture * (1 + 0.15 / (inside + 0.1)), picture
        )
        tone = forest.tone(picture, shade, picture, ~shade)
        lightened = tone.of(picture, BOX)
        rim = shade & (inside[..., 0] < 3)
        assert lightened[rim].mean() == pytest.approx(
            lightened[shade].mean(), abs=0.015
        )

    def test_leaves_what_has_no_sunlit_forest_near(self, forest):
        every = np.ones(BOX.shape, bool)
        picture = _picture(every)
        tone = forest.tone(picture, every, picture, ~every)
        assert np.array_equal(tone.of(picture, BOX), picture)
