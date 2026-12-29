from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from space_map_data.launch_imagery.grid import Box, blur
from space_map_data.launch_imagery.structures.config import Flight
from space_map_data.launch_imagery.structures.unseamed import (
    LEANS,
    SHADOWS,
    STEP,
    Unseamed,
    _pooled,
    scored,
)

BOX = Box.of_tiles(16, 36168, 22356, 36168, 22356).at(15)
FLIGHT = Flight(2026, day="2026-01-14")
CELL_M = np.array((BOX.metres * BOX.shrink, -BOX.metres))
NOTHING_KNOWN = np.zeros((0, 4))
# Degrees of a kilometre to the east, on the equator.
KM = 1000 / 111320


def _hill(lean: tuple[float, float], steps: np.ndarray = LEANS) -> np.ndarray:
    """Scores that are the best at a lean."""
    east, north = np.meshgrid(steps - lean[0], steps - lean[1], indexing="ij")
    return np.exp(-(east**2 + north**2) / 0.01).astype(np.float32)


def _settled(
    places: np.ndarray, leans: np.ndarray, known: np.ndarray = NOTHING_KNOWN
) -> Unseamed:
    shadow = _hill((-0.6, 1), SHADOWS)[None]
    return Unseamed.settled(FLIGHT, places, leans, np.zeros((1, 2)), shadow, known)


class TestScored:
    """A picture of houses, whose roofs and shadows lie off their places."""

    LEAN, SHADOW = np.array((0.3, -0.2)), np.array((-0.6, 1.0))
    # First row and column, side in cells, and metres of height. The map alone
    # has the height of the last one.
    HOUSES = ((60, 60, 60, 20), (60, 300, 50, 9), (300, 80, 40, 14), (320, 320, 60, 25))

    @pytest.fixture
    def survey(self) -> SimpleNamespace:
        solid = np.zeros(BOX.shape, np.float32)
        owner = np.full(BOX.shape, -1, np.int32)
        light = np.full(BOX.shape, 120, np.float32)
        for number, (row, column, side, height) in enumerate(self.HOUSES):
            solid[row : row + side, column : column + side] = height
            owner[row : row + side, column : column + side] = number
        # The shadows, the walls and the roofs.
        for way, value, first in (
            (self.SHADOW, 40, 0),
            (self.LEAN, 90, 0),
            (self.LEAN, 200, 1),
        ):
            for row, column, side, height in self.HOUSES:
                for part in np.linspace(
                    first * height, height, 1 if first else 2 * height
                ):
                    east, south = np.rint(way * part / CELL_M).astype(int)
                    down, across = row + south, column + east
                    light[down : down + side, across : across + side] = value
        light = blur(light, 0.7) + np.random.default_rng(1).normal(0, 2, BOX.shape)
        photo = np.repeat(np.repeat(light, 2, 0), 2, 1)[..., None].repeat(3, 2)
        measured = np.where(owner == len(self.HOUSES) - 1, 0, solid)

        def read_photo(box: Box) -> tuple[np.ndarray, np.ndarray]:
            return photo, np.ones(box.shape, bool)

        def standing(raised: np.ndarray) -> np.ndarray:
            there = (owner >= 0) & (raised[owner] != 0)
            return np.where(there, raised[owner], measured)

        return SimpleNamespace(
            site=SimpleNamespace(
                homes=np.zeros(len(self.HOUSES), int),
                built=[(0, 0)],
                buildings=[
                    {"id": str(number), "height": height}
                    for number, (*_, height) in enumerate(self.HOUSES)
                ],
                towers={},
                structures=SimpleNamespace(bare=()),
            ),
            block=(0, 0),
            box=BOX,
            area=BOX.at(16),
            owner=owner,
            measured=measured,
            heights=measured.copy(),
            standing=standing,
            sources=SimpleNamespace(
                flight=lambda _year: SimpleNamespace(read_photo=read_photo)
            ),
        )

    def test_the_pictures_say_the_lean_and_the_shadow(self, survey):
        leans, shadows = scored(survey, FLIGHT)
        assert leans.shape == (len(self.HOUSES), len(LEANS), len(LEANS))
        assert leans[-1].any()
        places = np.random.default_rng(2).uniform(0, 1e-4, (len(leans), 2))
        seen = Unseamed.settled(
            FLIGHT, places, leans, np.zeros((1, 2)), shadows[None], NOTHING_KNOWN
        )
        lon, lat = places.T
        assert np.abs(seen.lean(lon, lat) - self.LEAN).max() < 0.06
        shadow = seen.shadow(lon, lat, np.zeros(1))
        assert np.abs(shadow - self.SHADOW).max() < 0.1

    def test_towers_and_what_is_bare_say_nothing(self, survey):
        survey.site.towers = {0: None}
        survey.site.structures.bare = ("3",)
        leans, _ = scored(survey, FLIGHT)
        assert leans.any((1, 2)).tolist() == [False, True, True, False]

    def test_trees_on_the_outline_of_a_later_building_say_nothing(self, survey):
        trees = survey.owner == 1
        survey.heights[trees] = np.random.default_rng(4).uniform(1, 9, trees.sum())
        leans, _ = scored(survey, FLIGHT)
        assert leans.any((1, 2)).tolist() == [True, False, True, True]


class TestSettled:
    def test_a_low_camera_has_leans_that_change(self):
        """All that the pictures say is around the middle of the ground."""
        east = np.arange(-10, 11) * 0.05
        leans = np.stack([_hill((0.1 + 0.6 * km, 0)) for km in east])
        seen = _settled(np.stack([east * KM, 0 * east], -1), leans)
        assert np.allclose(seen.slope, (0.6, 0), atol=0.051)
        lean = seen.lean(np.array([0, 0.7 * KM]), np.zeros(2))
        assert np.allclose(lean, [(0.1, 0), (0.52, 0)], atol=0.06)

    def test_one_that_leans_as_none_around_it_is_not_believed(self):
        places = np.stack([np.arange(9) * 0.02 * KM, np.zeros(9)], -1)
        leans = np.stack([_hill((0.2, 0.1))] * 9)
        leans[4] = 9 * _hill((-0.5, 0.5))
        seen = _settled(places, leans)
        assert np.allclose(seen.lean(*places.T), (0.2, 0.1), atol=0.05)

    def test_two_sides_of_a_seam_are_believed(self):
        """Most of the buildings around the few are of the other side."""
        east = np.concatenate([np.arange(4), 40 + np.arange(12)]) * 0.01 * KM
        places = np.stack([east, 0 * east], -1)
        leans = np.stack([_hill((-0.5, 0.5))] * 4 + [_hill((0.4, 0.1))] * 12)
        lean = _settled(places, leans).lean(*places.T)
        assert np.allclose(lean[:4], (-0.5, 0.5), atol=0.05)
        assert np.allclose(lean[4:], (0.4, 0.1), atol=0.05)

    def test_few_buildings_past_a_known_seam_are_not_outvoted(self):
        """Without one, those here lean as the many past it."""
        east = np.concatenate([np.arange(4), 5 + np.arange(40) / 8]) * 0.01 * KM
        places = np.stack([east, 0 * east], -1)
        leans = np.stack([_hill((-0.5, 0.5))] * 4 + [_hill((0.4, 0.1))] * 40)
        assert _settled(places, leans).lean(*places.T)[0, 0] > 0.3
        shadow = _hill((-0.6, 1), SHADOWS)[None]
        flight = replace(FLIGHT, split=((0.04 * KM, -1), (0.05 * KM, 1)))
        seen = Unseamed.settled(
            flight, places, leans, np.zeros((1, 2)), shadow, NOTHING_KNOWN
        )
        assert np.allclose(seen.lean(*places.T)[:4], (-0.5, 0.5), atol=0.05)
        lon = np.array([[0.044, 0.046]]) * KM
        lean = seen.lean(lon, 0 * lon)
        assert np.allclose(lean, [[(-0.5, 0.5), (0.4, 0.1)]], atol=0.05)

    def test_a_known_lean_holds_against_the_pictures(self):
        places = np.random.default_rng(3).uniform(0, KM, (40, 2))
        known = np.hstack([places[:20], np.tile((-0.3, 0.5), (20, 1))])
        leans = np.stack([_hill((0.2, 0.1))] * 40)
        lean = _settled(places, leans, known).lean(*places[:20].T)
        assert np.allclose(lean, (-0.3, 0.5))

    def test_a_known_lean_holds_beside_it(self):
        places = np.array([(0, 0), (KM, 0)])
        leans = np.stack([_hill((0.2, 0.1))] * 2)
        known = np.array([(0.5 * KM, 0, -0.3, 0.5)])
        lon = np.array([0, 0.4, 0.6, 1]) * KM
        lean = _settled(places, leans, known).lean(lon, 0 * lon)
        assert np.allclose(lean[1:3], (-0.3, 0.5), atol=0.01)
        assert np.allclose(lean[[0, 3]], (0.2, 0.1), atol=0.05)

    def test_known_shadows_and_leans_need_no_picture_that_says_them(self):
        shadows = ((0, 0, -0.6, 0.8), (KM, 0, -0.4, 0.8))
        known = np.array([(0, 0, 0.3, 0.1)])
        nothing = np.zeros((1, len(LEANS), len(LEANS)))
        dark = np.zeros((1, len(SHADOWS), len(SHADOWS)))
        place = np.zeros((1, 2))
        seen = Unseamed.settled(
            replace(FLIGHT, shadows=shadows), place, nothing, place, dark, known
        )
        lon = np.array([0.4, 0.6]) * KM
        assert np.allclose(seen.lean(lon, 0 * lon), (0.3, 0.1))
        shadow = seen.shadow(lon, 0 * lon, np.zeros(1))
        assert np.allclose(shadow, [(-0.6, 0.8), (-0.4, 0.8)])

    def test_unsure_pictures_do_not_say_how_a_known_lean_changes(self):
        places = np.array([(0, 0), (KM, 0)])
        # Two ways that fit as well, and that a slope makes alike.
        leans = np.stack(
            [_hill((at - 0.4, 0)) + _hill((at + 0.2, 0)) for at in (0, 0.4)]
        )
        known = np.array([(0, 0, 0.3, 0.1)])
        flight = replace(FLIGHT, shadows=((0, 0, -0.6, 0.8),))
        dark = np.zeros((2, len(SHADOWS), len(SHADOWS)))
        seen = Unseamed.settled(flight, places, leans, places, dark, known)
        assert len(seen.leans) == 1 and not seen.slope.any()

    def test_a_best_lean_at_the_end_of_those_tried_is_none(self):
        leans = np.stack([_hill((0.9, 0))] * 3)
        with pytest.raises(ValueError, match="2026"):
            _settled(np.zeros((3, 2)), leans)

    def test_says_the_day_as_one_frame(self):
        seen = _settled(np.zeros((1, 2)), _hill((0, 0))[None])
        ((first, last),) = seen.days
        assert last - first == 1
        # Days from 2000-01-01 12:00.
        assert first == 9509.5
        assert np.array_equal(seen.number(np.zeros(3), np.zeros(3)), [0, 0, 0])


@pytest.mark.parametrize("slope", [(0, 0), (0.3, 0), (0.35, 0.35)])
def test_a_building_hears_those_around_it_at_the_lean_they_have_then(slope):
    rng = np.random.default_rng(4)
    places = rng.uniform(0, KM, (12, 2))
    scores = rng.random((12, len(LEANS), len(LEANS)), np.float32)
    rows, columns = np.indices(scores.shape[1:], np.float32)
    first = 3 * scores[0]
    for place, score in zip(places, scores, strict=True):
        east, north = apart = (place - places[0]) / KM
        far = np.hypot(*apart)
        weight = np.exp(-((far / 0.25) ** 2) / 2) + 0.1 * np.exp(-(far**2) / 2)
        first += weight * cv2.remap(
            score,
            columns + np.float32(north * slope[1] / STEP),
            rows + np.float32(east * slope[0] / STEP),
            cv2.INTER_LINEAR,
        )
    pooled = _pooled(scores, places, 0.25, slope)
    assert np.allclose(pooled[0], first, rtol=1e-3)


@pytest.mark.parametrize("said", [{}, {"height_km": 5.0}])
def test_a_flight_has_seams_and_a_height_or_a_day(said):
    with pytest.raises(ValueError, match="2026 needs"):
        Flight(2026, **said)
