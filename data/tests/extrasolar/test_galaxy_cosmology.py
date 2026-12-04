import numpy as np
import pytest
from scipy.integrate import quad

from space_map_data.constants.galaxies.cosmology import H0, C
from space_map_data.extrasolar.galaxies import cosmology

REDSHIFTS = np.array([0.001, 0.01, 0.1, 0.5, 1.0, 3.0])


def _integral(z: float, of) -> float:
    return quad(of, 0.0, z, epsabs=0.0, epsrel=1e-12)[0]


def _comoving(z: float) -> float:
    return _integral(z, lambda x: C / cosmology.hubble(x))


class TestDistances:
    """Comoving distance, its inverse and light-travel time against direct
    integration."""

    def test_comoving(self):
        expected = [_comoving(z) for z in REDSHIFTS]
        assert cosmology.comoving(REDSHIFTS) == pytest.approx(expected, rel=1e-7)

    def test_astropy_values(self):
        # FlatLambdaCDM(H0=74.6, Om0=0.315, Tcmb0=0) of astropy 8.
        assert cosmology.comoving(np.array([0.1, 1.0])) == pytest.approx(
            [392.21288, 3072.99089], rel=1e-7
        )

    def test_low_redshift_is_the_hubble_law(self):
        assert cosmology.comoving(1e-5) == pytest.approx(C * 1e-5 / H0, rel=1e-5)

    def test_inverse(self):
        distance = cosmology.comoving(REDSHIFTS)
        assert cosmology.redshift_of_comoving(distance) == pytest.approx(
            REDSHIFTS, rel=1e-6
        )

    def test_light_travel_time(self):
        expected = [
            _integral(z, lambda x: H0 / ((1 + x) * cosmology.hubble(x)))
            * cosmology.HUBBLE_TIME
            for z in REDSHIFTS
        ]
        assert cosmology.light_travel_time(REDSHIFTS) == pytest.approx(
            expected, rel=1e-7
        )

    def test_luminosity_distance(self):
        comoving = np.array([_comoving(z) for z in REDSHIFTS])
        luminosity = (1 + REDSHIFTS) * comoving
        assert cosmology.luminosity_to_comoving(luminosity) == pytest.approx(
            comoving, rel=1e-7
        )


class TestCmbFrame:
    """Heliocentric redshifts to the CMB frame."""

    def test_a_cosmicflows_group(self):
        # Cosmicflows-4 table 4, group 1PGC 12: Vh 6532, V3k 6179 km/s. Its
        # dipole and its sum of velocities differ from ours by a few km/s.
        z = cosmology.cmb_redshift(
            np.array([6532 / C]), np.array([0.0360]), np.array([-6.3739])
        )
        assert z[0] * C == pytest.approx(6179, abs=15)

    def test_the_apex_and_its_opposite(self):
        apex = cosmology._apex()
        ra = np.degrees(np.arctan2(apex[1], apex[0]))
        dec = np.degrees(np.arcsin(apex[2]))
        z = cosmology.cmb_redshift(
            np.zeros(2), np.array([ra, ra + 180]), np.array([dec, -dec])
        )
        # β / (1 - β) and -β / (1 + β).
        assert z * C == pytest.approx([370.28, -369.36], abs=0.01)
