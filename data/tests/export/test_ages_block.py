"""The `ages` list of an object: which bodies have one, and what each age
keeps of its entry in `constants.body_ages`."""

import pytest

from space_map_data.constants.body_ages import AGES, REFERENCES
from space_map_data.export.objects.ages import ages_block

SUN = 10
MOON = 301
TRITON = 801
EARTH = 399
VESTA = 2000004
EROS = 2000433


def ages(naif_id: int) -> list[dict]:
    """`ages_block` for a body that must have one."""
    result = ages_block(naif_id)
    assert result is not None, naif_id
    return result


class TestWhoGetsOne:
    """A body has the list only when the table names it."""

    @pytest.mark.parametrize("naif_id", AGES)
    def test_every_named_body_ships_each_of_its_ages(self, naif_id: int):
        assert len(ages(naif_id)) == len(AGES[naif_id])

    def test_a_body_out_of_the_table_gets_nothing(self):
        assert ages_block(EROS) is None

    def test_an_object_with_no_naif_id_gets_nothing(self):
        assert ages_block(None) is None


class TestAnAge:
    """A value keeps its bounds, a range and a limit have no value."""

    def test_a_value_with_bounds(self):
        (age,) = ages(SUN)
        connelly = REFERENCES["connelly_2012"]
        assert age == {
            "kind": "formation",
            "frame": "before_present",
            "unit": "Myr",
            "value": 4567.35,
            "lower": 4567.07,
            "upper": 4567.63,
            "references": [{"title": connelly.title, "url": connelly.url}],
        }

    def test_a_range_has_no_value(self):
        (age,) = ages(MOON)
        assert "value" not in age
        assert (age["lower"], age["upper"]) == (4.43, 4.53)

    def test_an_upper_limit_has_its_bound_alone(self):
        (age,) = ages(TRITON)
        assert age["upper"] == 100
        assert not {"value", "lower"} & age.keys()

    def test_a_lower_limit_in_the_frame_of_the_cais(self):
        core = next(age for age in ages(EARTH) if age["kind"] == "core_formation")
        assert (core["frame"], core["unit"], core["lower"]) == ("after_cais", "Myr", 34)
        assert not {"value", "upper"} & core.keys()

    def test_a_body_keeps_its_kinds_apart(self):
        assert [(age["kind"], age.get("feature")) for age in ages(VESTA)] == [
            ("core_formation", None),
            ("differentiation", None),
            ("surface", "Rheasilvia"),
        ]

    def test_a_zero_bound_ships(self):
        """Inverness Corona on Miranda: 0.1 Ga, from 0.0."""
        inverness = ages(705)[-1]
        assert inverness["lower"] == 0.0
