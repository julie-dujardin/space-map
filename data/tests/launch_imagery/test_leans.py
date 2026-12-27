from itertools import count

import numpy as np
import pytest

from space_map_data.launch_imagery.grid import Box, blur
from space_map_data.launch_imagery.structures.leans import (
    _ANY,
    _NEAR,
    Edges,
    sure_leans,
)

BOX = Box.of_tiles(15, 18084, 11178, 18084, 11178)
CELL_M = BOX.metres * BOX.shrink


class TestRefined:
    """Houses in a picture where all of them lean 0.5 to the east."""

    LEAN = 0.5
    # First row and column, side in cells, and metres of height.
    HOUSES = ((200, 200, 80, 40), (200, 500, 40, 15), (600, 200, 40, 3))

    @pytest.fixture
    def edges(self) -> Edges:
        solid = np.zeros(BOX.shape, np.float32)
        owner = np.full(BOX.shape, -1, np.int32)
        for number, (row, column, side, height) in enumerate(self.HOUSES):
            house = slice(row, row + side), slice(column, column + side)
            solid[house], owner[house] = height, number
        # The last building has no height.
        return Edges.of(solid, owner, len(self.HOUSES) + 1, BOX)

    @pytest.fixture
    def light(self) -> np.ndarray:
        light = np.full(BOX.shape, 90, np.float32)
        for row, column, side, height in self.HOUSES:
            east = round(self.LEAN * height / CELL_M)
            light[row : row + side, column + east : column + east + side] = 200
        return blur(light, 0.7) + np.random.default_rng(1).normal(0, 2, BOX.shape)

    @staticmethod
    def _expected(east: float) -> np.ndarray:
        return np.tile(np.array([(east, 0)], np.float32), (4, 1))

    @staticmethod
    def _refined(
        edges: Edges, light: np.ndarray, expected: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        return sure_leans(expected, *edges.fitted(light, light > 0, expected))

    @pytest.mark.parametrize("expected", [0.4, 0.5, 0.58])
    def test_finds_the_lean_near_the_expected_one(self, edges, light, expected):
        lean, trace = self._refined(edges, light, self._expected(expected))
        # As an outline can be a metre off, so can a roof.
        for number, (_, _, _, height) in enumerate(self.HOUSES[:2]):
            assert abs(lean[number, 0] - self.LEAN) * height < 1.3
        assert np.array_equal(lean[:, 1], self._expected(expected)[:, 1])
        assert np.array_equal(trace, [1, 1, 0, 0])

    def test_can_be_off_to_the_north_too(self, edges, light):
        expected = self._expected(0.4) + np.array((0, 0.1), np.float32)
        lean, clear, _ = edges.fitted(light, light > 0, expected, both=True)
        assert clear[0] and np.abs(lean[0] - (self.LEAN, 0)).max() * 40 < 1.5

    def test_one_that_is_not_clear_in_the_end_takes_the_expected(
        self, edges, light, monkeypatch
    ):
        """Its edges fit in the first of the ways, and in none after it."""
        expected = self._expected(0.42)
        fits, fit = count(), Edges._fit

        def fading(self, slopes, moved):
            first = next(fits) < (len(_ANY) + len(_NEAR)) * 9
            return fit(self, slopes, moved) if first else np.ones(len(self.count))

        monkeypatch.setattr(Edges, "_fit", fading)
        lean, clear, _ = edges.fitted(light, light > 0, expected, both=True)
        assert not clear.any()
        assert np.array_equal(lean, expected)

    def test_the_edge_of_the_data_is_no_edge_of_a_roof(self, edges, light):
        """There is data only where the first roof would be."""
        row, column, side, height = self.HOUSES[0]
        east = column + round(0.4 * height / CELL_M)
        ends = np.zeros_like(light)
        ends[row : row + side, east : east + side] = 90
        _, trace = self._refined(edges, ends, self._expected(0.4))
        assert trace[0] == 0

    def test_a_building_that_is_low_or_has_no_edges_takes_the_expected(
        self, edges, light
    ):
        expected = self._expected(0.4)
        assert np.array_equal(
            self._refined(edges, light, expected)[0][2:], expected[2:]
        )

    def test_a_plain_picture_says_nothing(self, edges):
        expected = self._expected(0.4)
        plain = np.full(BOX.shape, 90, np.float32)
        assert np.array_equal(self._refined(edges, plain, expected)[0], expected)

    def test_a_tall_building_that_is_not_there_leaves_no_trace(self, edges, light):
        row, column, side, _ = self.HOUSES[1]
        light[row - 50 : row + side + 50, column - 50 : column + side + 50] = 90
        expected = self._expected(0.4)
        lean, trace = self._refined(edges, light, expected)
        assert np.array_equal(trace, [1, -1, 0, 0])
        assert np.array_equal(lean[1], expected[1])
