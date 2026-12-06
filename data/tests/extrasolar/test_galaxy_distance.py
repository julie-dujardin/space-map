import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import H0, C
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies.distance import (
    GROUP,
    GROUP_REDSHIFT,
    REDSHIFT,
    SIGMA_V,
    TRGB,
    TULLY_FISHER,
    Candidate,
)
from space_map_data.extrasolar.galaxies.flow import FlowModel

NO_FLOW = FlowModel(np.zeros((3, 5, 5, 5)), 10.0)
NONE = np.array([np.nan])


def _modulus(mpc: float) -> float:
    """The distance modulus of a luminosity distance in Mpc."""
    return 5 * np.log10(mpc) + 25


def _own(mpc: float, error: float, method: str) -> Candidate:
    return distance.measured(np.array([_modulus(mpc)]), np.array([error]), method)


def _redshift(mpc: float, method: str = REDSHIFT, sigma_v: float = SIGMA_V):
    z = cosmology.redshift_of_comoving(np.array([mpc]))
    return distance.from_redshift(
        NO_FLOW, np.zeros(1), np.zeros(1), z, np.zeros(1), method, sigma_v
    )


def _none(method: str) -> Candidate:
    return Candidate(NONE, NONE, method)


class TestCandidates:
    """Distances and errors of each candidate."""

    def test_a_modulus_is_a_luminosity_distance(self):
        far = _own(400.0, 0.1, TRGB)
        z = cosmology.redshift_of_comoving(far.distance)
        assert far.distance * (1 + z) == pytest.approx([400.0], rel=1e-6)
        # The error is the comoving distance's, which grows slower than d_L.
        step = 0.01
        up, down = (
            _own(400.0 * 10 ** (s / 5), 0.1, TRGB).distance for s in (step, -step)
        )
        assert far.error == pytest.approx((up - down) / (2 * step) * 0.1, rel=1e-3)
        assert far.error < far.distance * np.log(10) / 50

    def test_a_redshift_error_is_the_velocity_scatter(self):
        near = _redshift(20.0)
        assert near.distance == pytest.approx([20.0], abs=1e-3)
        assert near.error == pytest.approx([SIGMA_V / H0], rel=0.01)

    def test_a_redshift_error_adds_the_measurement(self):
        z = cosmology.redshift_of_comoving(np.array([20.0]))
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(1), np.zeros(1), z, np.array([300 / C]), REDSHIFT, 0.0
        )
        assert solved.error == pytest.approx([300 / H0], rel=0.01)

    def test_a_redshift_error_adds_the_bias_of_the_flow(self):
        z = cosmology.redshift_of_comoving(np.array([3.5, 20.0]))
        plain, biased = (
            distance.from_redshift(
                NO_FLOW, np.zeros(2), np.zeros(2), z, np.zeros(2), REDSHIFT, bias=b
            )
            for b in (distance.NO_BIAS, distance.OWN_BIAS)
        )
        assert biased.distance == pytest.approx(plain.distance)
        # 2 to 4 Mpc: redshift distances run 75% short.
        assert biased.error[0] == pytest.approx(np.hypot(plain.error[0], 0.75 * 3.5))
        assert biased.error[1] == pytest.approx(plain.error[1])

    def test_a_redshift_below_the_flow_at_the_observer_gives_no_distance(self):
        z = np.array([-100 / C, 0.0, 300 / C])
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(3), np.zeros(3), z, np.zeros(3), REDSHIFT
        )
        assert np.isnan(solved.distance[:2]).all()
        assert np.isnan(solved.error[:2]).all()
        assert solved.distance[2] == pytest.approx(300 / H0, rel=0.01)

    def test_a_redshift_distance_within_its_error_gives_no_distance(self):
        mpc = np.array([0.001, 1.0, 1.9, 2.2, 3.0, 3.1, 20.0])
        z = cosmology.redshift_of_comoving(mpc)
        plain, biased = (
            distance.from_redshift(
                NO_FLOW, np.zeros(7), np.zeros(7), z, np.zeros(7), REDSHIFT, bias=b
            )
            for b in (distance.NO_BIAS, distance.OWN_BIAS)
        )
        # The scatter alone is SIGMA_V / H0 = 2.0 Mpc.
        assert np.isnan(plain.distance).tolist() == [True] * 3 + [False] * 4
        # With the bias of a galaxy's own velocity, 3.0 Mpc.
        assert np.isnan(biased.distance).tolist() == [True] * 5 + [False] * 2
        assert np.isnan(biased.error).tolist() == [True] * 5 + [False] * 2
        assert biased.distance[5:] == pytest.approx(mpc[5:], rel=1e-3)

    def test_a_redshift_within_its_own_error_gives_no_distance(self):
        z = np.array([1.9, 1.9])
        z_error = np.array([0.4, 4.7])
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(2), np.zeros(2), z, z_error, REDSHIFT
        )
        assert np.isnan(solved.distance).tolist() == [False, True]

    def test_a_bias_by_distance(self):
        bias = distance.Bias((0.0, 4.0, 10.0), (0.5, 0.1))
        found = bias.at(np.array([1.0, 4.0, 9.0, 10.0, 30.0, np.nan]))
        assert found[:5] == pytest.approx([0.5, 0.4, 0.9, 0.0, 0.0])
        assert np.isnan(found[5])
        assert distance.NO_BIAS.at(np.array([3.0])) == pytest.approx([0.0])

    def test_a_typical_error_by_method(self):
        assert distance.typical_modulus_error(TRGB) == pytest.approx(
            5 / np.log(10) * 0.05
        )
        assert distance.typical_modulus_error("numerical-action") == pytest.approx(
            5 / np.log(10) * 0.10
        )
        assert np.isnan(distance.typical_modulus_error("membership"))
        assert np.isnan(distance.typical_modulus_error(None))


class TestRule:
    """The smallest error wins; a group member never takes its own redshift."""

    def test_trgb_beats_a_redshift_at_20_mpc(self):
        adopted = distance.adopt_galaxy(
            _own(20.0, 0.05, TRGB), _none(GROUP), _none(GROUP_REDSHIFT), _redshift(20.0)
        )
        assert adopted.method.to_pylist() == [TRGB]

    def test_tully_fisher_wins_near_and_loses_far(self):
        def winner(mpc: float) -> str:
            adopted = distance.adopt_galaxy(
                _own(mpc, 0.4, TULLY_FISHER),
                _none(GROUP),
                _none(GROUP_REDSHIFT),
                _redshift(mpc),
            )
            return adopted.method.to_pylist()[0]

        assert winner(6.0) == TULLY_FISHER
        assert winner(30.0) == REDSHIFT

    def test_a_measured_distance_beats_a_redshift_near_zero(self):
        # Z 158-48: cz 131 km/s in Virgo, Tully-Fisher 17 Mpc.
        adopted = distance.adopt_galaxy(
            _own(17.3, 0.54, TULLY_FISHER),
            _none(GROUP),
            _none(GROUP_REDSHIFT),
            _redshift(0.09),
        )
        assert adopted.method.to_pylist() == [TULLY_FISHER]
        assert adopted.distance == pytest.approx([17.3], rel=0.01)

    def test_a_redshift_near_zero_alone_gives_no_distance(self):
        adopted = distance.adopt_galaxy(
            _none(TRGB), _none(GROUP), _none(GROUP_REDSHIFT), _redshift(0.5)
        )
        assert adopted.method.to_pylist() == [None]
        assert np.isnan(adopted.distance[0])
        assert adopted.columns()["adopted_distance"].null_count == 1

    def test_a_member_takes_its_group(self):
        own_z = _redshift(15.0, sigma_v=10.0)
        adopted = distance.adopt_galaxy(
            _none(TRGB),
            _own(15.0, 0.3, GROUP),
            _none(GROUP_REDSHIFT),
            own_z,
        )
        assert adopted.method.to_pylist() == [GROUP]
        assert adopted.error[0] > own_z.error[0]

    def test_a_member_takes_its_group_velocity(self):
        adopted = distance.adopt_galaxy(
            _none(TRGB),
            _none(GROUP),
            _redshift(15.0, GROUP_REDSHIFT),
            _redshift(15.0, sigma_v=10.0),
        )
        assert adopted.method.to_pylist() == [GROUP_REDSHIFT]

    def test_a_group_with_no_error_keeps_the_own_redshift(self):
        group = Candidate(np.array([15.0]), NONE, GROUP)
        adopted = distance.adopt_galaxy(
            _none(TRGB), group, _none(GROUP_REDSHIFT), _redshift(15.0)
        )
        assert adopted.method.to_pylist() == [REDSHIFT]

    def test_a_distance_without_error_is_the_last_resort(self):
        bare = Candidate(np.array([3.0, 3.0]), np.full(2, np.nan), distance.MEMBERSHIP)
        group = Candidate(np.array([np.nan, 4.0]), np.array([np.nan, 0.2]), GROUP)
        adopted = distance.adopt([bare, group])
        assert adopted.method.to_pylist() == ["membership", GROUP]
        assert adopted.distance.tolist() == [3.0, 4.0]
        assert np.isnan(adopted.error[0])

    def test_an_own_distance_without_error_drops_the_own_redshift(self):
        own = Candidate(np.array([3.0]), NONE, "membership")
        adopted = distance.adopt_galaxy(
            own, _none(GROUP), _none(GROUP_REDSHIFT), _redshift(5.0)
        )
        assert adopted.method.to_pylist() == ["membership"]
        assert adopted.distance.tolist() == [3.0]

    def test_a_membership_distance_drops_the_own_redshift(self):
        # A Virgo member at cz 1,100 km/s: the cluster at 16.5 ± 2.8 Mpc.
        own = _own(16.5, 0.37, distance.MEMBERSHIP)
        own_z = _redshift(15.0)
        assert own_z.error[0] < own.error[0]
        adopted = distance.adopt_galaxy(own, _none(GROUP), _none(GROUP_REDSHIFT), own_z)
        assert adopted.method.to_pylist() == [distance.MEMBERSHIP]
        grouped = distance.adopt_galaxy(
            own, _own(16.0, 0.1, GROUP), _none(GROUP_REDSHIFT), own_z
        )
        assert grouped.method.to_pylist() == [GROUP]

    @pytest.mark.parametrize(
        "methods",
        [
            pa.chunked_array([["sbf"], [None]]),
            pa.array(["sbf", None], pa.large_string()),
        ],
    )
    def test_methods_of_any_string_array(self, methods):
        own = Candidate(np.array([5.0, np.nan]), np.array([0.2, np.nan]), methods)
        redshift = Candidate(np.array([6.0, 7.0]), np.array([0.5, 0.5]), REDSHIFT)
        adopted = distance.adopt([own, redshift])
        assert adopted.method.to_pylist() == ["sbf", REDSHIFT]

    def test_methods_all_null(self):
        own = Candidate(NONE, NONE, pa.array([None]))
        adopted = distance.adopt([own, _redshift(15.0)])
        assert adopted.method.to_pylist() == [REDSHIFT]

    def test_methods_by_row_and_no_candidate(self):
        own = Candidate(
            np.array([5.0, np.nan]), np.array([0.2, np.nan]), pa.array(["sbf", None])
        )
        adopted = distance.adopt(
            [
                own,
                _none(REDSHIFT)._replace(
                    distance=np.full(2, np.nan), error=np.full(2, np.nan)
                ),
            ]
        )
        assert adopted.method.to_pylist() == ["sbf", None]
        assert np.isnan(adopted.distance[1])

    def test_columns_in_pc_and_years(self):
        adopted = distance.adopt([_own(100.0, 0.1, TRGB)])
        columns = adopted.columns()
        assert columns["adopted_distance"][0].as_py() == pytest.approx(
            adopted.distance[0] * 1e6
        )
        years = columns["light_travel_time"][0].as_py()
        assert years == pytest.approx(adopted.distance[0] * 1e6 * 3.2616, rel=0.02)
        empty = distance.adopt([_none(TRGB)]).columns()
        assert empty["adopted_distance"].null_count == 1
        assert empty["light_travel_time"].null_count == 1
