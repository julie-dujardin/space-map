import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import H0, C
from space_map_data.extrasolar.clusters.harris import HORIZONTAL_BRANCH
from space_map_data.extrasolar.clusters.hunt_reffert import PARALLAX
from space_map_data.extrasolar.clusters.mocadb import KINEMATIC_MODEL
from space_map_data.extrasolar.clusters.ob_associations import SED_FITTING
from space_map_data.extrasolar.clusters.ucc import ISOCHRONE
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies.distance import (
    FUNDAMENTAL_PLANE,
    GROUP,
    GROUP_REDSHIFT,
    NUMERICAL_ACTION,
    REDSHIFT,
    SBF,
    SIGMA_V,
    SN_IA,
    TRGB,
    TULLY_FISHER,
    Candidate,
)
from space_map_data.extrasolar.galaxies.flow import FlowModel
from space_map_data.extrasolar.galaxies.sources.lvdb import RR_LYRAE
from space_map_data.extrasolar.nebulae import distances as nebula_distances
from space_map_data.extrasolar.nebulae.distances import STAR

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

    def test_a_distance_not_larger_than_its_error_comes_last(self):
        nan = np.nan
        weak = Candidate(np.full(4, 10.0), np.array([10.0, 10.0, 0.0, 9.9]), TRGB)
        bare = Candidate(np.array([20.0, nan, nan, nan]), np.full(4, nan), TULLY_FISHER)
        adopted = distance.adopt([weak, bare])
        assert adopted.method.to_pylist() == [TULLY_FISHER, TRGB, TRGB, TRGB]
        assert adopted.distance.tolist() == [20.0, 10.0, 10.0, 10.0]
        # An error of 0 counts as none.
        assert adopted.error[1:].tolist() == pytest.approx(
            [10.0, nan, 9.9], nan_ok=True
        )

    def test_a_tie_goes_to_the_better_method(self):
        # [PDS2022] 118: MOCAdb's model 753 pc and the UCC's isochrone
        # 3.2 kpc, both with no error.
        model = Candidate(np.array([7.532e-4]), NONE, KINEMATIC_MODEL)
        isochrone = Candidate(np.array([3.2e-3]), NONE, ISOCHRONE)
        adopted = distance.adopt([model, isochrone])
        assert adopted.method.to_pylist() == [ISOCHRONE]

    def test_a_redshift_error_adds_the_measurement(self):
        z = cosmology.redshift_of_comoving(np.array([20.0]))
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(1), np.zeros(1), z, np.array([300 / C]), REDSHIFT, 0.0
        )
        assert solved.error == pytest.approx([300 / H0], rel=0.01)

    def test_a_redshift_error_adds_the_bias_of_the_flow(self):
        z = cosmology.redshift_of_comoving(np.array([5.0, 20.0]))
        plain, biased = (
            distance.from_redshift(
                NO_FLOW, np.zeros(2), np.zeros(2), z, np.zeros(2), REDSHIFT, bias=b
            )
            for b in (distance.NO_BIAS, distance.OWN_BIAS)
        )
        assert biased.distance == pytest.approx(plain.distance)
        # 4 to 6 Mpc: redshift distances run 26% short.
        assert biased.error[0] == pytest.approx(np.hypot(plain.error[0], 0.26 * 5.0))
        assert biased.error[1] == pytest.approx(plain.error[1])

    def test_a_redshift_below_the_flow_at_the_observer_gives_no_distance(self):
        z = np.array([-100 / C, 0.0, 600 / C])
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(3), np.zeros(3), z, np.zeros(3), REDSHIFT
        )
        assert np.isnan(solved.distance[:2]).all()
        assert np.isnan(solved.error[:2]).all()
        assert solved.distance[2] == pytest.approx(600 / H0, rel=0.01)

    def test_a_redshift_distance_within_its_error_is_unsound(self):
        mpc = np.array([1.0, 2.5, 3.2, 3.9, 4.1, 4.25, 5.1, 5.3, 20.0])
        z = cosmology.redshift_of_comoving(mpc)
        plain, own, group = (
            distance.from_redshift(
                NO_FLOW, np.zeros(9), np.zeros(9), z, np.zeros(9), REDSHIFT, bias=b
            )
            for b in (distance.NO_BIAS, distance.OWN_BIAS, distance.GROUP_BIAS)
        )
        # No candidate within the error at FLOOR_SIGMA_V: 2.0 Mpc for the
        # scatter alone, 3.0 Mpc with a galaxy's bias, 3.5 Mpc with a group's.
        assert np.isnan(plain.distance).tolist() == [True] + [False] * 8
        assert np.isnan(own.distance).tolist() == [True] * 2 + [False] * 7
        assert np.isnan(group.distance).tolist() == [True] * 3 + [False] * 6
        # Unsound at SIGMA_V: below 4.0, 4.2 and 5.2 Mpc.
        assert plain.unsound().tolist() == [False] + [True] * 3 + [False] * 5
        assert own.unsound().tolist() == [False] * 2 + [True] * 3 + [False] * 4
        assert group.unsound().tolist() == [False] * 3 + [True] * 4 + [False] * 2
        assert own.distance[2:] == pytest.approx(mpc[2:], rel=1e-3)

    def test_a_redshift_within_its_own_error_gives_no_distance(self):
        z = np.array([1.9, 1.9])
        z_error = np.array([0.4, 4.7])
        solved = distance.from_redshift(
            NO_FLOW, np.zeros(2), np.zeros(2), z, z_error, REDSHIFT
        )
        assert np.isnan(solved.distance).tolist() == [False, True]
        assert np.isnan(solved.error).tolist() == [False, True]

    def test_a_group_velocity_within_its_error_stands_alone(self):
        # LEDA 2801052 Group: its velocity puts it at 4.75 Mpc.
        z = cosmology.redshift_of_comoving(np.array([4.75]))
        velocity = distance.from_redshift(
            NO_FLOW,
            np.zeros(1),
            np.zeros(1),
            z,
            np.zeros(1),
            REDSHIFT,
            bias=distance.GROUP_BIAS,
        )
        assert velocity.unsound().tolist() == [True]
        adopted = distance.adopt([_none(GROUP), velocity])
        assert adopted.method.to_pylist() == [REDSHIFT]
        assert adopted.distance == pytest.approx([4.75], rel=1e-3)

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


class TestRanks:
    """The rank of a method, and of a value with no error or a weak one."""

    def test_reader_methods_are_ranked(self):
        assert distance.METHOD_RANKS[PARALLAX] == distance.GEOMETRIC
        assert distance.METHOD_RANKS[STAR] == distance.GEOMETRIC
        assert distance.METHOD_RANKS[RR_LYRAE] == distance.RESOLVED
        assert distance.METHOD_RANKS[HORIZONTAL_BRANCH] == distance.RESOLVED
        assert distance.METHOD_RANKS[ISOCHRONE] == distance.RESOLVED
        assert distance.METHOD_RANKS[SED_FITTING] == distance.RESOLVED
        assert distance.METHOD_RANKS[distance.MEASURED] == distance.RESOLVED
        assert distance.METHOD_RANKS[KINEMATIC_MODEL] == distance.BROAD

    def test_a_group_and_a_velocity_rank_broad(self):
        methods = pa.array(
            [FUNDAMENTAL_PLANE, GROUP, distance.MEMBERSHIP, distance.HOST]
            + [REDSHIFT, GROUP_REDSHIFT, NUMERICAL_ACTION]
        )
        assert distance.method_ranks(methods, 7).tolist() == [distance.BROAD] * 7

    def test_unlisted_null_and_low_accuracy_rank_broad(self):
        methods = pa.array([TRGB, "texture", None, "dust", REDSHIFT])
        low = np.array([0, 0, 0, 1, 1], bool)
        assert distance.method_ranks(methods, 5, low).tolist() == [
            distance.RESOLVED,
            distance.BROAD,
            distance.BROAD,
            distance.BROAD,
            distance.BROAD,
        ]
        assert distance.method_ranks(SBF, 2).tolist() == [distance.CALIBRATED] * 2

    def test_a_value_past_the_weak_error_or_without_one_ranks_broad(self):
        geometric = np.full(4, distance.GEOMETRIC)
        relative = np.array([0.25, 0.26, np.nan, np.inf])
        assert (
            distance.demoted(geometric, relative).tolist()
            == [distance.GEOMETRIC] + [distance.BROAD] * 3
        )

    def test_a_better_rank_beats_a_smaller_error(self):
        # An own SBF distance places a Virgo member inside its cluster.
        adopted = distance.adopt_galaxy(
            _own(16.0, 0.15, SBF),
            _own(16.5, 0.03, GROUP),
            _none(GROUP_REDSHIFT),
            _redshift(15.0),
        )
        assert adopted.method.to_pylist() == [SBF]

    def test_a_weak_trgb_loses_to_a_tighter_sbf(self):
        # NGC 6684: the LVG's TRGB at ±1.50 mag, Cosmicflows-4's SBF at ±0.24.
        adopted = distance.adopt([_own(10.2, 1.5, TRGB), _own(13.7, 0.24, SBF)])
        assert adopted.method.to_pylist() == [SBF]

    def test_a_distance_without_error_ranks_broad(self):
        bare = Candidate(np.array([3.0]), NONE, TRGB)
        adopted = distance.adopt([bare, _own(3.5, 0.4, TULLY_FISHER)])
        assert adopted.method.to_pylist() == [TULLY_FISHER]
        alone = distance.adopt([bare])
        assert alone.method.to_pylist() == [TRGB]
        assert np.isnan(alone.error[0])

    def test_a_nebula_names_the_source_of_the_candidate_it_takes(self):
        star = Candidate(np.array([2.0e-3]), np.array([2.0e-4]), STAR)
        own = Candidate(np.array([1.0e-3]), np.array([1.0e-5]), "statistical")
        sources = [pa.array(["gaia-dr4"]), pa.array(["frew-2016"])]
        assert nebula_distances._taken([star, own], sources).to_pylist() == ["gaia-dr4"]

    def test_the_relative_error_breaks_a_tie_of_rank(self):
        near = Candidate(np.array([10.0]), np.array([1.5]), TULLY_FISHER)
        far = Candidate(np.array([20.0]), np.array([2.0]), FUNDAMENTAL_PLANE)
        assert distance.adopt([near, far]).method.to_pylist() == [FUNDAMENTAL_PLANE]


class TestBroad:
    """In BROAD, the smallest relative error wins: an own measure near, a
    redshift far."""

    def test_an_own_measure_near_and_the_redshift_far(self):
        def winner(own: Candidate, mpc: float) -> str:
            adopted = distance.adopt_galaxy(
                own, _none(GROUP), _none(GROUP_REDSHIFT), _redshift(mpc)
            )
            return adopted.method.to_pylist()[0]

        # A Tully-Fisher galaxy at 6 Mpc: 25% against 300 of 450 km/s.
        assert winner(_own(6.0, 0.54, TULLY_FISHER), 6.0) == TULLY_FISHER
        # A fundamental-plane galaxy at 300 Mpc: 22% against 1.3%.
        assert winner(_own(300.0, 0.48, FUNDAMENTAL_PLANE), 300.0) == REDSHIFT

    def test_the_group_and_its_velocity_compete_by_their_errors(self):
        nan = np.nan
        own = Candidate(
            np.array([12.0, 12.0, nan]), np.array([1.0, 3.0, nan]), TULLY_FISHER
        )
        group = Candidate(np.array([10.0, 10.0, 10.0]), np.full(3, 2.0), GROUP)
        velocity = Candidate(
            np.full(3, 11.0), np.array([3.0, 3.0, 0.3]), GROUP_REDSHIFT
        )
        adopted = distance.adopt([own, group, velocity])
        assert adopted.method.to_pylist() == [TULLY_FISHER, GROUP, GROUP_REDSHIFT]

    def test_an_own_distance_without_error_loses_to_its_group(self):
        bare = Candidate(np.array([3.0]), NONE, TRGB)
        adopted = distance.adopt([bare, _own(4.0, 0.1, GROUP)])
        assert adopted.method.to_pylist() == [GROUP]

    def test_numerical_action_competes_by_its_error(self):
        nam = _own(10.0, 0.22, NUMERICAL_ACTION)
        adopted = distance.adopt([nam, _own(14.0, 0.54, TULLY_FISHER)])
        assert adopted.method.to_pylist() == [NUMERICAL_ACTION]

    def test_a_weak_trgb_competes_by_its_error(self):
        # A TRGB at 30% ranks BROAD and loses to the redshift at 30 Mpc.
        adopted = distance.adopt_galaxy(
            _own(30.0, 0.65, TRGB), _none(GROUP), _none(GROUP_REDSHIFT), _redshift(30.0)
        )
        assert adopted.method.to_pylist() == [REDSHIFT]

    def test_a_distance_not_larger_than_its_error_gives_way_to_the_redshift(self):
        # UGC 10310: NED-LVS's secondary average 17.34 ± 411.8 mag.
        own = distance.measured(
            np.array([17.34]), np.array([411.8]), "secondary-average"
        )
        adopted = distance.adopt_galaxy(
            own, _none(GROUP), _none(GROUP_REDSHIFT), _redshift(15.2)
        )
        assert adopted.method.to_pylist() == [REDSHIFT]
        assert adopted.distance == pytest.approx([15.2], rel=1e-3)
        alone = distance.adopt_galaxy(
            own, _none(GROUP), _none(GROUP_REDSHIFT), _none(REDSHIFT)
        )
        assert alone.method.to_pylist() == ["secondary-average"]

    def test_a_group_distance_not_larger_than_its_error_keeps_the_redshift(self):
        group = Candidate(np.array([10.0]), np.array([12.0]), GROUP)
        adopted = distance.adopt_galaxy(
            _none(TRGB), group, _none(GROUP_REDSHIFT), _redshift(15.0)
        )
        assert adopted.method.to_pylist() == [REDSHIFT]


class TestRule:
    """The best rank wins, then the smallest relative error; a group member
    never takes its own redshift."""

    def test_trgb_beats_a_redshift_at_20_mpc(self):
        adopted = distance.adopt_galaxy(
            _own(20.0, 0.05, TRGB), _none(GROUP), _none(GROUP_REDSHIFT), _redshift(20.0)
        )
        assert adopted.method.to_pylist() == [TRGB]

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

    def test_a_group_with_no_error_beats_the_own_redshift(self):
        group = Candidate(np.array([15.0]), NONE, GROUP)
        adopted = distance.adopt_galaxy(
            _none(TRGB), group, _none(GROUP_REDSHIFT), _redshift(15.0)
        )
        assert adopted.method.to_pylist() == [GROUP]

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
        own_z = _redshift(15.0, sigma_v=150.0)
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


def _measured(mpc: float, error: float) -> tuple[np.ndarray, np.ndarray]:
    """The modulus and its error of a distance in Mpc and its error."""
    return np.array([_modulus(mpc)]), np.array([5 / np.log(10) * error / mpc])


class TestRedshiftLimit:
    """The largest redshift that a measured distance of CALIBRATED rank or
    better allows: a background spectrum on a near dwarf lies far above it, a
    cluster member's or a flow's redshift below it."""

    def limit(self, mpc: float, error: float, method: str) -> float:
        return float(distance.redshift_limit(*_measured(mpc, error), method)[0])

    def test_a_background_redshift_is_above_it(self):
        # LSBG F358-048 (FCC 175): SBF 15.7 ± 3.9 Mpc, NED-LVS's z 0.1048.
        assert self.limit(15.74, 3.92, SBF) < 0.1048
        # dw1258+2329: SBF 6.07 ± 0.91 Mpc, a DESI spectrum at z 1.469.
        assert self.limit(6.07, 0.91, SBF) < 0.02

    def test_a_cluster_member_and_a_flow_are_below_it(self):
        # NGC 4709 in Cen 45: SBF 36.8 ± 3.5 Mpc, z 0.0156 (5.5σ).
        assert self.limit(36.80, 3.51, SBF) > 0.0166
        # Z 193-15: SN Ia 133.9 ± 9.7 Mpc, z 0.0499 (6.2σ), as DR17 has it.
        assert self.limit(133.86, 9.67, SN_IA) > 0.0499

    def test_only_a_primary_distance_with_a_small_error_limits(self):
        assert np.isnan(self.limit(20.0, 2.0, TULLY_FISHER))
        assert np.isnan(self.limit(20.0, 6.0, SBF))
        modulus, _ = _measured(20.0, 2.0)
        assert np.isnan(distance.redshift_limit(modulus, np.array([np.nan]), SBF)[0])
