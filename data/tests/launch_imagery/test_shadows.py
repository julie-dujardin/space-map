from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import shapely

from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures.config import Flight
from space_map_data.launch_imagery.structures.shade import covered
from space_map_data.launch_imagery.structures.shadows import (
    RIM_M,
    SHOWN,
    Shadows,
    raised,
)
from space_map_data.launch_imagery.structures.site import Site

_CORNER = Box.of_tiles(14, 9042, 5589, 9042, 5589).at(15)
BOX = replace(_CORNER, x1=_CORNER.x0 + 800, y1=_CORNER.y0 + 800)
# The sun is in the south-west, and the flight passed in the east.
SHADOW, LEAN = np.array([(0.9, 0.9)], np.float32), np.array([(-0.4, 0)], np.float32)
FOOT = np.s_[330:390, 300:380]


def _outline() -> shapely.Polygon:
    rows, columns = FOOT
    foot = Box(
        BOX.level,
        BOX.x0 + columns.start,
        BOX.y0 + rows.start,
        BOX.x0 + columns.stop,
        BOX.y0 + rows.stop,
    )
    return shapely.box(*foot.bounds)


def _shadows(height: float) -> Shadows:
    """A building of some height on ground of a little noise."""
    solid = np.zeros(BOX.shape, np.float32)
    solid[FOOT] = height
    owner = np.where(solid > 0, 0, -1)
    dark = np.random.default_rng(1).normal(0, 0.15, BOX.shape).astype(np.float32)
    dark[covered(solid, owner, SHADOW, BOX)[0] > 0] += 1
    return Shadows(BOX, dark, np.ones(BOX.shape, bool), LEAN, SHADOW)


def _height(shadows: Shadows) -> float | None:
    return shadows.height(0, _outline())


class TestHeight:
    @pytest.mark.parametrize("height", [6, 10, 20, 50])
    def test_the_end_of_a_shadow_says_it(self, height):
        assert _height(_shadows(height)) == pytest.approx(height, abs=1)

    def test_dark_ground_far_behind_a_shadow_does_not_hide_its_end(self):
        shadows = _shadows(10)
        shadows.dark[200:300, 440:560] += 1
        assert _height(shadows) == pytest.approx(10, abs=1)

    def test_bare_ground_has_none(self):
        assert _height(_shadows(0)) == 0

    @pytest.mark.parametrize("height", [0, 100])
    def test_ground_that_is_dark_to_the_end_says_nothing(self, height):
        shadows = _shadows(height)
        shadows.dark[:] += height == 0
        assert _height(shadows) is None

    def test_ground_that_is_not_seen_says_nothing(self):
        shadows = _shadows(20)
        shadows.clear[:] = False
        assert _height(shadows) is None


class TestRim:
    def test_bare_ground_shows_no_outline(self):
        assert _shadows(0).rim(0, _outline(), RIM_M) < SHOWN

    def test_a_bright_roof_shows_it(self):
        shadows = _shadows(0)
        shadows.dark[FOOT] -= 0.6
        assert shadows.rim(0, _outline(), RIM_M) > 0.9

    def test_a_roof_shows_it_where_it_leans(self):
        """It is 10 m high, and lies 4 m to the west."""
        shadows = _shadows(0)
        rows, columns = FOOT
        west = round(4 / (BOX.metres * BOX.shrink))
        shadows.dark[rows, columns.start - west : columns.stop - west] -= 0.6
        assert shadows.rim(0, _outline(), 0) < 0.8
        assert shadows.rim(0, _outline(), RIM_M) > 0.9


class TestEmpty:
    """A building without a shadow stays where something shows on its outline,
    unless it is so tall that its shadow cannot be missed."""

    @pytest.mark.parametrize(
        ("high", "rim", "empty"), [(15, 0.6, False), (15, 0.1, True), (118, 0.6, True)]
    )
    def test_a_building_that_the_photo_lacks(self, high, rim, empty):
        evidence = {"high": np.array([high, high]), "rim": np.array([rim, rim])}
        site = SimpleNamespace(
            raised=np.zeros(2),
            found={2025: SimpleNamespace(gone=np.array([True, False]))},
            structures=SimpleNamespace(flights=[SimpleNamespace(year=2025)], given={}),
            buildings=[{"id": "a"}, {"id": "b"}],
            _evidence=evidence.get,
        )
        assert Site.__dict__["empty"].func(site).tolist() == [empty, False]


class TestRaised:
    def test_a_scene_of_a_satellite_leaves_heights_to_the_map(self):
        """At 2 m, bare ground does not say that a building is gone."""
        rows = [
            {"id": name, "height": height, "class": None, "num_floors": None}
            | {"geometry": _outline()}
            for name, height in (("wide", 29), ("unknown", None), ("dish", 12))
        ]
        owner = np.full(BOX.shape, -1)
        for number in range(3):
            owner[100 * number : 100 * number + 60, :60] = number
        site = SimpleNamespace(
            buildings=rows,
            towers={},
            wooded=np.zeros(3, bool),
            newer=np.zeros(3, bool),
            structures=SimpleNamespace(
                lidar=None,
                by_eye=(),
                bare=("dish",),
                given={},
                flights=(Flight(2026, day="2026-01-13T14:36", orbit=True),),
            ),
        )
        nothing = np.zeros(BOX.shape, np.float32)
        survey = SimpleNamespace(
            site=site,
            owner=owner,
            known=np.ones(BOX.shape, bool),
            measured=nothing,
            heights=nothing,
            box=BOX,
        )
        found = raised(survey, _shadows(0))  # ty: ignore[invalid-argument-type]
        assert found.tolist() == [29, 0, -1]
