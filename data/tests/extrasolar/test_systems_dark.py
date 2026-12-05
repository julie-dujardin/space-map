"""The dark companions of the Gaia orbits and the black holes among them."""

import math

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars.black_holes import is_black_hole
from space_map_data.extrasolar.systems.dark import dark_companions


def rows(*items: dict) -> pa.Table:
    base = {
        "combination_method": "ORBITAL_M1",
        "m1_upper": 1.0,
        "m2": None,
        "m2_lower": 9.0,
        "fluxratio": None,
        "fluxratio_upper": 0.0,
    }
    schema = pa.schema(
        [
            ("combination_method", pa.string()),
            ("m1_upper", pa.float32()),
            ("m2", pa.float32()),
            ("m2_lower", pa.float32()),
            ("fluxratio", pa.float32()),
            ("fluxratio_upper", pa.float32()),
        ]
    )
    return pa.Table.from_pylist([base | item for item in items], schema=schema)


class TestDarkCompanions:
    def test_an_astrometric_orbit_with_no_flux_range(self):
        """ORBITAL_M1 with the flux ratio range 0 to 0 is dark: its published
        m2 stays, and the flux ratio is 0."""
        found = dark_companions(rows({"m2": 9.4})).to_pylist()[0]
        assert found["dark"] and found["black_hole"]
        assert found["m2"] == pytest.approx(9.4)
        assert found["fluxratio"] == 0.0

    def test_m2_lower_stands_in_for_no_m2(self):
        found = dark_companions(rows({})).to_pylist()[0]
        assert found["m2"] == pytest.approx(9.0)

    def test_an_astrometric_orbit_with_a_flux_range(self):
        found = dark_companions(rows({"fluxratio_upper": 0.3})).to_pylist()[0]
        assert not found["dark"] and not found["black_hole"]
        assert found["m2"] is None and found["fluxratio"] is None

    @pytest.mark.parametrize(
        ("method", "upper", "dark"),
        [
            ("ASTROSPECTROSB1_M1", 0.05, True),
            ("ORBITAL_SB1_M1", 0.09, True),
            ("ORBITAL_LIA_M1", 0.05, True),
            ("ORBITAL_LIA_M1", 0.1, False),
            ("SB1_M1", 0.0, False),
            ("ECLIPSING_SB1_M1", 0.0, False),
            ("PAIR_M1", 0.0, False),
        ],
    )
    def test_a_measured_flux_ratio(self, method, upper, dark):
        """A combined solution measures the flux ratio. Its m2 stays, and a
        dark companion's flux ratio is 0, also when measured below 0."""
        found = dark_companions(
            rows(
                {
                    "combination_method": method,
                    "m2": 9.5,
                    "fluxratio": -0.02,
                    "fluxratio_upper": upper,
                }
            )
        ).to_pylist()[0]
        assert (found["dark"], found["black_hole"]) == (dark, dark)
        assert found["m2"] == pytest.approx(9.5)
        assert found["fluxratio"] == pytest.approx(0.0 if dark else -0.02)

    @pytest.mark.parametrize(
        ("m1_upper", "m2_lower", "black_hole"),
        [(1.0, 9.0, True), (1.0, 2.9, False), (2.0, 3.9, False), (None, 9.0, False)],
    )
    def test_the_masses(self, m1_upper, m2_lower, black_hole):
        """A dark companion is a black hole over 3 M☉ and twice its star."""
        found = dark_companions(rows({"m1_upper": m1_upper, "m2_lower": m2_lower}))
        assert found["dark"].to_pylist() == [True]
        assert found["black_hole"].to_pylist() == [black_hole]

    def test_no_rows(self):
        found = dark_companions(rows())
        assert found.num_rows == 0 and found.column_names[-2:] == ["dark", "black_hole"]


class TestRule:
    def test_numbers_and_arrays(self):
        assert is_black_hole(0.98, 9.44)
        assert not is_black_hole(0.98, 1.9)
        assert not is_black_hole(math.nan, 9.0)
        found = is_black_hole(np.array([1.0, 2.0]), np.array([9.0, 3.5]))
        assert found.tolist() == [True, False]
