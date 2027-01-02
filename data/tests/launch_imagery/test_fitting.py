from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import shapely

from space_map_data.launch_imagery.grid import DEGREE_M, Box
from space_map_data.launch_imagery.structures import fitting, lidar, outlines

WEST, NORTH = -111.6, 31.96
AREA = Box.over(16, WEST, NORTH - 0.002, WEST + 0.002, NORTH)
EAST_M = DEGREE_M * AREA.shrink


def _box(east: float, south: float, width: float, height: float) -> shapely.Polygon:
    """A house, in metres from a corner."""
    return shapely.box(
        WEST + east / EAST_M,
        NORTH - (south + height) / DEGREE_M,
        WEST + (east + width) / EAST_M,
        NORTH - south / DEGREE_M,
    )


HOUSE, SHED = _box(60, 60, 20, 12), _box(60, 90, 10, 14)


@pytest.fixture
def moved(monkeypatch):
    """Where outlines go on ground with a house and a shed. Trees hide a half of
    theirs, all over the west."""

    def cells(_files: object, box: Box) -> np.ndarray:
        west, _, _, north = box.bounds
        rows, columns = np.indices(box.shape) + 0.5
        lon, lat = west + columns * box.step, north - rows * box.step
        roof = np.zeros(box.shape, bool)
        for house in (HOUSE, SHED):
            roof |= shapely.contains_xy(house, lon, lat)
        trees = (lon < WEST + 50 / EAST_M) & (lon > WEST)
        top = 2000 + 7.0 * (roof | trees)
        chance = np.random.default_rng(2).random(box.shape)
        low = np.where(roof | (trees & (chance < 0.5)), np.inf, 2000)
        return np.stack([top, low]).astype(np.float32)

    monkeypatch.setattr(lidar, "cells", cells)
    known = SimpleNamespace(
        moved=(("known", 1, 1),), traced=(("drawn", ()),), mapped=Box(0, 0, 0, 0, 0)
    )
    files: Any = SimpleNamespace(structures=known, lidar=lambda _box: [[]])

    def fit(*outlines: shapely.Polygon, **extra) -> list[tuple[float, float]]:
        rows = [
            {"id": str(number), "geometry": shape, "sources": ["a map"]} | extra
            for number, shape in enumerate(outlines)
        ]
        return [
            tuple(
                np.subtract(new["geometry"].bounds, old.bounds)[:2] * (EAST_M, DEGREE_M)
            )
            for new, old in zip(fitting.fitted(files, rows), outlines, strict=True)
        ]

    return fit


class TestFitted:
    def test_an_outline_goes_to_its_building(self, moved):
        ((east, north),) = moved(_box(48, 64, 20, 12))
        assert (east, north) == pytest.approx((12, 4), abs=0.7)

    def test_one_that_is_right_stays(self, moved):
        ((east, north),) = moved(HOUSE)
        assert (east, north) == pytest.approx((0, 0), abs=0.7)

    def test_each_has_its_own(self, moved):
        """That of the shed is nearer to the house."""
        house, shed = moved(_box(58, 60, 20, 12), _box(62, 76, 10, 14))
        assert house == pytest.approx((2, 0), abs=0.7)
        assert shed == pytest.approx((-2, -14), abs=0.7)

    def test_one_without_a_building_takes_no_other(self, moved):
        """The house is where the map has it, and both are as large."""
        gone = _box(60, 45, 20, 12)
        assert moved(gone, HOUSE) == [(0, 0), (0, 0)]
        assert moved(gone, HOUSE, sources=None) == [(0, 0), (0, 0)]

    def test_a_large_one_has_its_roof_before_a_small_one(self, moved):
        """The small one gains more by its move, onto a corner of the house."""
        small, house = moved(_box(75, 53, 5, 5), _box(58, 60, 20, 12))
        assert small == (0, 0)
        assert house == pytest.approx((2, 0), abs=0.7)

    def test_one_among_trees_stays(self, moved):
        assert moved(_box(10, 60, 14, 12)) == [(0, 0)]

    def test_the_points_are_read_once_for_all(self, moved, monkeypatch):
        reads, cells = [], lidar.cells
        monkeypatch.setattr(
            lidar, "cells", lambda *of: reads.append(of[1]) or cells(*of)
        )
        moved(HOUSE, SHED, _box(10, 60, 14, 12))
        assert len(reads) == 1

    @pytest.mark.parametrize(
        "extra", [{"id": "known"}, {"id": "drawn"}, {"sources": None}]
    )
    def test_one_that_was_placed_by_hand_stays(self, moved, extra):
        assert moved(_box(48, 64, 20, 12), **extra) == [(0, 0)]


class TestHoled:
    def _offices(self, dome: shapely.Polygon, *, domed: bool = True) -> Any:
        rows = [{"geometry": HOUSE}, {"geometry": dome, "domed": domed}]
        offices, kept = (row["geometry"] for row in fitting._holed(rows, DEGREE_M))
        assert kept == dome
        return offices

    def test_offices_have_a_hole_for_the_dome_in_them(self):
        dome = _box(65, 62, 6, 6)
        assert self._offices(dome).equals(HOUSE.difference(dome))

    def test_what_is_no_known_dome_or_is_beside_makes_none(self):
        assert self._offices(_box(65, 62, 6, 6), domed=False) == HOUSE
        assert self._offices(_box(75, 62, 10, 6)) == HOUSE

    def test_no_sliver_stays_past_the_rim_of_a_dome(self):
        east = _box(67, 60, 13, 12)
        offices = self._offices(_box(61, 59, 6, 14))
        assert len(offices.geoms) == 1
        assert offices.symmetric_difference(east).area < 1e-3 * east.area

    def test_an_outline_that_is_all_dome_stays(self):
        assert self._offices(_box(60.5, 60.5, 19, 11)) == HOUSE


def test_an_outline_can_be_replaced_by_the_circle_of_its_dome():
    row = {"id": "dome", "geometry": HOUSE}
    circle = outlines.moved(row, 5, -7, 30)
    assert outlines.domed(circle) and not outlines.domed(outlines.moved(row, 5, -7))
    west, south, east, north = circle["geometry"].bounds
    assert (east - west) * EAST_M == pytest.approx(30, abs=0.1)
    assert (north - south) * DEGREE_M == pytest.approx(30, abs=0.1)
    off = np.subtract(circle["geometry"].centroid.coords[0], HOUSE.centroid.coords[0])
    assert off * (EAST_M, DEGREE_M) == pytest.approx((5, -7), abs=0.05)
