"""The ages of `constants.body_ages`: each one is a value, a range or a limit
of a known kind, and cites works of the module."""

import pytest

from space_map_data.constants.body_ages import (
    AGES,
    FRAMES,
    KINDS,
    REFERENCES,
    UNITS,
    Age,
)

ALL = [(naif_id, age) for naif_id, ages in AGES.items() for age in ages]


@pytest.mark.parametrize(("naif_id", "age"), ALL)
class TestEachAge:
    """What every age of the table holds."""

    def test_names_a_kind_a_frame_and_a_unit(self, naif_id: int, age: Age):
        assert age.kind in KINDS
        assert age.frame in FRAMES
        assert age.unit in UNITS

    def test_cites_works_of_the_module(self, naif_id: int, age: Age):
        assert age.references
        assert set(age.references) <= set(REFERENCES)

    def test_has_a_value_or_a_bound(self, naif_id: int, age: Age):
        assert (age.value, age.lower, age.upper) != (None, None, None)

    def test_a_value_has_both_bounds_or_none(self, naif_id: int, age: Age):
        if age.value is not None:
            assert (age.lower is None) == (age.upper is None)

    def test_the_bounds_hold_the_value(self, naif_id: int, age: Age):
        ordered = [n for n in (age.lower, age.value, age.upper) if n is not None]
        assert ordered == sorted(ordered)
        if age.lower is not None and age.upper is not None:
            assert age.lower < age.upper

    def test_only_a_surface_age_names_a_feature(self, naif_id: int, age: Age):
        if age.feature is not None:
            assert age.kind == "surface"


class TestTheTable:
    """What holds across the bodies."""

    def test_every_work_is_cited(self):
        cited = {key for _, age in ALL for key in age.references}
        assert cited == set(REFERENCES)

    @pytest.mark.parametrize("naif_id", AGES)
    def test_a_body_has_one_age_of_a_kind_and_feature(self, naif_id: int):
        dated = [(age.kind, age.feature) for age in AGES[naif_id]]
        assert len(dated) == len(set(dated))

    def test_the_sun_has_the_preferred_age_of_its_paper(self):
        """Connelly et al. 2012 prefer CAI 22E to their pooled mean."""
        (age,) = AGES[10]
        assert (age.value, age.lower, age.upper) == (4567.35, 4567.07, 4567.63)

    def test_the_moon_is_a_range(self):
        (age,) = AGES[301]
        assert (age.value, age.lower, age.upper) == (None, 4.43, 4.53)

    def test_saturn_has_the_exposure_of_its_rings_and_no_formation(self):
        assert [age.kind for age in AGES[699]] == ["ring_exposure"]
