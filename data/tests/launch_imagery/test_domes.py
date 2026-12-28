import numpy as np
import pytest
import shapely
from shapely import Point

from space_map_data.launch_imagery.structures.domes import Dome

# A hall of 40 m by 24 m.
HALL = shapely.box(0, 0, 40, 24)


def _points(count: int = 8000) -> np.ndarray:
    """Places on the hall, as the lidar would have them."""
    return np.random.default_rng(3).random((count, 2)) * (40, 24)


def _with(points: np.ndarray, middle: float, radius: float, reach: float = 1):
    """The heights of a flat roof at 9 m, with the part of a ball on it whose rim
    is at the share ``reach`` of its radius."""
    far = np.hypot(*(points - (middle, 12)).T)
    ball = np.sqrt(np.maximum(radius**2 - far**2, 0))
    ball -= radius * np.sqrt(1 - reach**2)
    heights = np.where(far < reach * radius, 9 + ball, 9)
    return heights + np.random.default_rng(4).normal(0, 0.05, len(points))


class TestDome:
    """It is found by its shape alone."""

    @pytest.mark.parametrize(("radius", "reach"), [(3.5, 1), (8, 1), (9, 0.9)])
    def test_one_on_a_roof_is_found_whole(self, radius, reach):
        points = _points()
        dome = Dome.of(HALL, points, _with(points, 14, radius, reach))
        assert dome
        assert dome.middle == pytest.approx((14, 12), abs=0.15)
        assert dome.radius == pytest.approx(reach * radius, rel=0.1)
        assert dome.spring == pytest.approx(9, abs=1)
        top = 9 + radius * (1 - np.sqrt(1 - reach**2))
        assert dome.top == pytest.approx(top, abs=0.2)
        assert dome.ball == pytest.approx(radius, rel=0.1)

    def test_what_is_seen_through_its_slot_does_not_matter(self):
        points = _points()
        heights = _with(points, 14, 8)
        slot = (np.abs(points[:, 0] - 14) < 1.5) & (np.abs(points[:, 1] - 12) < 7)
        heights[slot] -= 5
        dome = Dome.of(HALL, points, heights)
        assert dome and dome.top == pytest.approx(17, abs=0.3)

    def test_the_shutters_of_a_large_one_stand_over_it(self):
        points = 44 * np.random.default_rng(3).random((8000, 2)) - 22
        points = points[np.hypot(*points.T) < 22]
        far = np.hypot(*points.T)
        heights = 9 + np.sqrt(np.maximum(21**2 - far**2, 0))
        heights += np.random.default_rng(4).normal(0, 0.3, len(points))
        heights[(np.abs(points[:, 0]) < 7) & (far < 19)] += 1.8
        dome = Dome.of(Point(0, 0).buffer(22), points, heights)
        assert dome
        assert dome.radius == pytest.approx(21, abs=0.6)
        assert dome.top == pytest.approx(30, abs=0.6)

    @pytest.mark.parametrize("roof", ["flat", "gable", "crowns", "few"])
    def test_another_roof_has_none(self, roof):
        points = _points(20 if roof == "few" else 8000)
        heights = {
            "flat": np.full(len(points), 9.0),
            "gable": 14 - 0.4 * np.abs(points[:, 1] - 12),
            "crowns": 9 + 6 * np.random.default_rng(5).random(len(points)),
            "few": _with(points, 14, 8),
        }[roof]
        assert Dome.of(HALL, points, heights) is None

    def test_it_stays_on_its_building(self):
        points = _points()
        shed = shapely.box(0, 0, 14, 24)
        heights = _with(points, 14, 8)
        there = points[:, 0] < 14
        assert Dome.of(shed, points[there], heights[there]) is None

    def test_its_ground_is_round(self):
        ground = Dome((3, 4), 5, 10, 15).ground
        assert ground.centroid.distance(Point(3, 4)) < 1e-6
        assert ground.area == pytest.approx(np.pi * 25, rel=0.01)

    def test_one_whose_shutters_hide_it_is_found_where_it_is_known(self):
        points = _points()
        far = np.hypot(*(points - (14, 12)).T)
        hidden = points[:, 0] % 3 < 1.6
        heights = _with(points, 14, 8) - np.where(hidden, 1.5, 0)
        circle, there = Point(14, 12).buffer(8), far < 8
        assert Dome.of(circle, points[there], heights[there]) is None
        dome = Dome.of(circle, points[there], heights[there], whole=True)
        assert dome and dome.radius == pytest.approx(8, abs=0.6)
        assert dome.top == pytest.approx(17, abs=0.4)
