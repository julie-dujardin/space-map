"""Tests for the tidal lock of a planet: Gladman et al.'s despinning time
against the age of its star, Tobie et al.'s rocky k₂, and Hut's
pseudo-synchronous spin."""

import pytest

from space_map_data.constants.planets.families import (
    EARTH_MASSES_PER_JUPITER,
    EARTH_RADII_PER_JUPITER,
)
from space_map_data.export.extrasolar.tidal_lock import (
    lock_time,
    pseudo_synchronous_ratio,
    rocky_k2,
    tidally_locked,
)

EARTH_MASS = 1 / EARTH_MASSES_PER_JUPITER
EARTH_RADIUS = 1 / EARTH_RADII_PER_JUPITER
HOST = {"mass": 1.0, "age": None}


class TestRockyK2:
    """Tobie et al.'s eq. 2 for the Earth's iron content."""

    def test_the_earth(self):
        assert rocky_k2(1.0, 1.0) == pytest.approx(0.30, abs=1e-3)

    def test_bounded_outside_the_fitted_masses(self):
        """0.2997 ∓ 0.1688 at no and at infinite gravity."""
        assert rocky_k2(1e-6, 1.0) == pytest.approx(0.1309)
        assert rocky_k2(1e6, 1.0) == pytest.approx(0.4685)

    def test_more_gravity_deforms_more(self):
        assert rocky_k2(0.1, 0.5) < rocky_k2(1.0, 1.0) < rocky_k2(10.0, 1.9)


class TestLockTime:
    """The despinning time in years."""

    def test_the_earth_around_the_sun(self):
        """About 6 × 10¹⁰ years with Q = 100, k₂ = 0.30, I = 0.25 m R² and a
        spin of 1 d: the Earth is not locked."""
        years = lock_time(1.0, EARTH_MASS, EARTH_RADIUS, 1.0)
        assert years == pytest.approx(6.26e10, rel=0.01)

    def test_a_planet_with_an_envelope_despins_slower(self):
        """Above 1.6 Earth radii, Q is 1000 times larger, k₂ is 0.5 where a
        rocky planet of 3.2 Earth masses has 0.338, I / (m R²) is 0.4 where it
        is 0.25, and the initial spin twice as fast."""
        rocky = lock_time(0.05, 0.01, 1.59 * EARTH_RADIUS, 0.5)
        gas = lock_time(0.05, 0.01, 1.61 * EARTH_RADIUS, 0.5)
        size = (1.59 / 1.61) ** 3
        expected = 1000 * 0.33767 / 0.5 * 0.4 / 0.25 * 2 * size
        assert gas / rocky == pytest.approx(expected, rel=1e-4)

    def test_the_sixth_power_of_the_distance(self):
        near = lock_time(0.1, 1.0, 1.0, 1.0)
        assert lock_time(0.2, 1.0, 1.0, 1.0) == pytest.approx(64 * near)


class TestPseudoSynchronousRatio:
    """Hut 1981, eq. 42."""

    def test_a_circular_orbit_is_synchronous(self):
        assert pseudo_synchronous_ratio(0.0) == 1.0

    def test_the_tolerance_is_near_an_eccentricity_of_0_09(self):
        assert pseudo_synchronous_ratio(0.09) < 1.05 < pseudo_synchronous_ratio(0.1)


class TestTidallyLocked:
    """Locked when the despinning time is shorter than the star's age and
    the spin is near synchronous."""

    def test_a_close_rocky_planet_is_locked(self):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        assert tidally_locked(values | {"star_mass": 0.09}, HOST) is True

    def test_a_far_planet_is_not(self):
        values = {"semi_major_axis": 0.8, "mass": 0.03, "radius": 0.19}
        assert tidally_locked(values | {"star_mass": 0.86}, HOST) is False

    def test_the_age_of_the_star_counts(self):
        """6 × 10¹⁰ years: locked around a star of 1000 Gyr, not at 1 Gyr."""
        values = {"semi_major_axis": 1.0, "mass": EARTH_MASS, "radius": EARTH_RADIUS}
        assert tidally_locked(values, HOST) is False
        assert tidally_locked(values, HOST | {"age": 1000.0}) is True

    def test_the_host_mass_stands_in_for_the_fit(self):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        assert tidally_locked(values, {"mass": 0.09, "age": None}) is True

    @pytest.mark.parametrize("missing", ["semi_major_axis", "mass", "radius"])
    def test_unknown_without_a_value(self, missing):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        del values[missing]
        assert tidally_locked(values, HOST) is None

    def test_unknown_without_a_star_mass(self):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        assert tidally_locked(values, {"mass": None, "age": None}) is None

    def test_a_despun_eccentric_planet_is_not_locked(self):
        """HAT-P-11 b despins in about 10⁶ years, but at e = 0.26 it spins
        about 1.4 times per orbit."""
        values = {
            "semi_major_axis": 0.05254,
            "mass": 0.0736,
            "radius": 0.389,
            "star_mass": 0.81,
        }
        host = {"mass": 0.81, "age": 6.5}
        assert lock_time(0.05254, 0.0736, 0.389, 0.81) < 1e7
        assert tidally_locked(values | {"eccentricity": 0.2644}, host) is False
        assert tidally_locked(values | {"eccentricity": 0.0}, host) is True

    def test_a_small_eccentricity_stays_locked(self):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        assert tidally_locked(values | {"eccentricity": 0.05}, HOST) is True

    def test_unknown_with_an_eccentricity_outside_the_ellipse(self):
        values = {"semi_major_axis": 0.03, "mass": 0.002, "radius": 0.08}
        assert tidally_locked(values | {"eccentricity": 1.2}, HOST) is None
