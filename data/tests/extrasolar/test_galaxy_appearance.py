"""Tests for the rest-frame colour, the K-corrections and V of a galaxy, against
the numbers of space-map-cache/galaxies-3d/reports/appearance.md."""

import numpy as np
import pytest

from space_map_data.extrasolar.galaxies import appearance


class TestEyeColour:
    """The colour temperature of a rest g − r."""

    @pytest.mark.parametrize(
        "rest,kelvin",
        [
            # An E (Fukugita et al. 1995), an Im, and the Milky Way (Licquia,
            # Newman & Bershady 2015).
            (0.77, 4880),
            (0.20, 7800),
            (0.682, 5190),
        ],
    )
    def test_known_galaxies(self, rest, kelvin):
        assert appearance.cct_of_rest_colour(rest) == pytest.approx(kelvin, abs=10)

    def test_the_span_is_4200_to_11000_k(self):
        span = appearance.cct_of_rest_colour(np.array([-0.5, 1.5]))
        assert span == pytest.approx([11010, 4198], abs=5)


class TestRestColour:
    """The observed g − r less the K-corrections."""

    def test_nothing_changes_at_z_0(self):
        assert appearance.rest_colour(0.6, 0.0) == pytest.approx(0.6)

    @pytest.mark.parametrize(
        "observed,z,rest",
        [
            # Medians of the Brown 2014 SEDs: a red galaxy of rest 0.70 to
            # 0.85 is 0.93 at z 0.1, 1.47 at z 0.3 and 1.57 at z 0.5; a blue
            # one of 0.35 to 0.55 is 0.49, 0.81 and 0.96.
            (0.93, 0.1, 0.77),
            (1.47, 0.3, 0.77),
            (1.57, 0.5, 0.77),
            (0.49, 0.1, 0.45),
            (0.81, 0.3, 0.45),
            (0.96, 0.5, 0.45),
        ],
    )
    def test_the_redshifted_atlas(self, observed, z, rest):
        assert appearance.rest_colour(observed, z) == pytest.approx(rest, abs=0.04)

    @pytest.mark.parametrize("observed", [-3.0, 2.5, 40.0])
    def test_a_colour_outside_the_atlas_is_unknown(self, observed):
        assert np.isnan(appearance.rest_colour(observed, 0.1))

    @pytest.mark.parametrize(
        "observed,z",
        [
            # Inside −0.4..2.2 but outside the atlas at that z: the polynomials
            # gave rest 3.88 and −1.48.
            (2.2, 0.05),
            (-0.4, 0.2),
            (-0.4, 0.3),
        ],
    )
    def test_a_colour_outside_the_atlas_at_its_redshift_is_unknown(self, observed, z):
        assert np.isnan(appearance.rest_colour(observed, z))

    def test_a_rest_colour_outside_the_atlas_span_is_unknown(self):
        # Observed 0.95 at z 0 is in the atlas's observed span, past its rest one.
        assert np.isnan(appearance.rest_colour(0.95, 0.0))

    @pytest.mark.parametrize("observed", [0.5, 0.8, 1.2, 1.6])
    def test_it_does_not_jump_at_z_0_3(self, observed):
        below = appearance.rest_colour(observed, 0.2999)
        above = appearance.rest_colour(observed, 0.3001)
        assert below == pytest.approx(above, abs=0.002)

    def test_it_grows_with_the_observed_colour(self):
        observed = np.linspace(-0.4, 2.2, 261)
        for z in (0.1, 0.25, 0.3, 0.8, 1.5):
            rest = appearance.rest_colour(observed, z)
            known = rest[np.isfinite(rest)]
            assert len(known) > 10
            assert (np.diff(known) >= -0.01).all()


class TestKCorrections:
    """K_W1 is negative and depends little on the colour; K_g is Chilingarian's
    below z 0.2 and the atlas's from z 0.3."""

    @pytest.mark.parametrize(
        "rest,z,k",
        [(0.77, 0.1, -0.19), (0.77, 0.5, -1.01), (0.2, 0.1, -0.19), (0.2, 0.5, -0.84)],
    )
    def test_w1(self, rest, z, k):
        assert appearance.k_w1(rest, z) == pytest.approx(k, abs=0.05)

    def test_w1_keeps_its_last_row_past_z_1_5(self):
        assert appearance.k_w1(0.6, 3.0) == pytest.approx(appearance.k_w1(0.6, 1.5))

    def test_g_below_z_0_2_is_chilingarian(self):
        # K_g(z 0.1, g − r 0.93) from the polynomials of Chilingarian et al. 2010.
        assert appearance.k_g(0.77, 0.93, 0.1) == pytest.approx(0.2497, abs=1e-4)

    def test_g_from_z_0_3_is_the_atlas(self):
        assert appearance.k_g(0.77, 1.57, 0.5) == pytest.approx(1.7, abs=0.1)

    def test_g_does_not_jump_at_z_0_3(self):
        below = appearance.k_g(0.77, 1.47, 0.2999)
        assert below == pytest.approx(appearance.k_g(0.77, 1.47, 0.3001), abs=0.005)


class TestV:
    """V from g and r (rms 0.03 mag) or from W1 by colour (rms 0.38 mag)."""

    def test_from_w1(self):
        # V − W1 is 2.46 for g − r 0 and 3.57 for an E.
        assert appearance.v_from_w1(10.0, np.array([0.0, 0.77])) == pytest.approx(
            [12.46, 13.5688]
        )

    def test_from_g(self):
        assert appearance.v_from_g(10.0, 0.5) == pytest.approx(10.0 + 0.045 - 0.3145)

    def test_the_typical_colour_is_the_atlas_median(self):
        assert appearance.typical_rest_colour() == pytest.approx(0.615, abs=0.01)
