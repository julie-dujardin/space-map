"""The adopted distance of a galaxy, a group or a star cluster.

Each object has up to four candidates, each a comoving distance with a 1σ
error in Mpc: its own measured distance, its group's measured distance, its
group's velocity through the flow model and its own redshift through the flow
model. The candidate of the best rank of method wins and names its method
(METHOD_RANKS). In a rank, the smallest relative error wins, then the better
rank of method before its error, then the earlier candidate. A distance with
no error comes last in its rank. A distance that is not larger than its
error comes after every other candidate. An error of 0 counts as none. A
galaxy with a group candidate never takes its own redshift. In a cluster,
that velocity carries internal motions of up to ±1,000 km/s. Callers give
group candidates only to members of a group of two or more galaxies. A
galaxy whose own distance has no error does not take its own redshift
either: its catalogue chose that distance over the Hubble law. Nor does a
galaxy whose own distance is that of the group or cluster where its
catalogue puts it (`membership`).

A measured distance modulus is a luminosity distance. Its comoving distance
is d_L / (1 + z). Its relative error is ln(10) / 5 times the modulus error,
so a modulus error of 2.17 mag or more is an error of 100% or more. The
error of a redshift distance is the velocity scatter that the flow model
leaves (SIGMA_V), with the redshift's own error, over dz/dr: about
sqrt((σ_v / cz)² + (σ_z / z)²) of the distance. The span of the roots near a
cluster adds to it, and so does the bias of the flow model within about
12 Mpc (`Bias`).

A redshift distance is a candidate only where it is larger than its error
at FLOOR_SIGMA_V: 3.0 Mpc for a galaxy outside a cluster, 3.5 Mpc for a
group. With SIGMA_V it is not larger than its error, and ranks last, below
4.2 Mpc for a galaxy and 5.2 Mpc for a group: the scatter of 300 km/s is
4.0 Mpc at H0, and the bias adds 75% from 2 to 4 Mpc. Against the TRGB,
Cepheid, maser, SBF and SN Ia distances of the galaxies in no group of two
or more, 48% of the 33 redshift distances below 3.0 Mpc are within a factor
of 2, 60% of the 53 below 4.2 Mpc, and 91% of the 116 from 4.2 to 10 Mpc.
"""

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.cosmology import CMB_DIPOLE_SPEED, C
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.flow import FlowModel

PC_PER_MPC = 1e6
# km/s. The 1σ scatter of a CMB-frame velocity about the 2M++ prediction,
# from the Cosmicflows-4 groups: 300 puts 91-92% of their velocity distances
# within 2σ of their measured one from 10 to 100 Mpc. Peterson et al. 2022
# (ApJ 938, 112, Sect. 4.1) give 250, which fits beyond ~30 Mpc but is too
# small nearer (85% at 10-20 Mpc).
SIGMA_V = 300.0
# km/s. A redshift distance is a candidate only past its error at this
# scatter (Carrick et al. 2015, about 2M++): nearer, the redshift says nothing.
FLOOR_SIGMA_V = 150.0
# A redshift this many σ above a distance of CALIBRATED rank or better is of
# another galaxy (`redshift_limit`). Of the 2,300 galaxies with such a
# distance and a redshift, 31 lie past 20σ: near dwarfs with the spectrum of
# a galaxy behind them, or a wrong catalogue value. None lie from 7 to 20σ.
# From 5 to 7σ lie redshifts that DR17 or a cluster confirms (Z 193-15,
# NGC 4709 in Cen 45). A slow redshift is no sign of another galaxy: a
# cluster member can be far slower than its distance.
LIMIT_SIGMA = 10.0

# The methods of a measured distance, as `measured_distance_method` names
# them. Readers add the methods of their catalogues. A distance whose
# catalogue names no method is `measured`; its reference names the paper.
TRGB = "trgb"
CEPHEID = "cepheid"
MASER = "maser"
SBF = "sbf"
SN_IA = "sn-ia"
SN_II = "sn-ii"
TULLY_FISHER = "tully-fisher"
FUNDAMENTAL_PLANE = "fundamental-plane"
SUPERNOVA = "supernova"
BARYONIC_TULLY_FISHER = "baryonic-tully-fisher"
BRIGHTEST_STARS = "brightest-stars"
NUMERICAL_ACTION = "numerical-action"
# The distance of the group or cluster where the catalogue puts the galaxy.
MEMBERSHIP = "membership"
# A guess from the texture of the image (the LVG's `txt`).
TEXTURE = "texture"
MEASURED = "measured"
# The methods of the other candidates, as `adopted_method` names them.
GROUP = "group"
GROUP_REDSHIFT = "group-redshift"
REDSHIFT = "redshift"
# A star cluster at the distance of its host galaxy.
HOST = "host"
# A group that holds the Sun, at the centre of its galaxies.
MEMBERS = "members"

# The rank of a distance method, best first. A rank is a class of method.
# Stated errors compare only within one rank.
# - GEOMETRIC: a parallax, a maser's orbits, eclipsing binaries, the orbits
#   of stars about Sgr A*.
# - RESOLVED: the stars of the object: Cepheids, the TRGB, RR Lyrae, the
#   horizontal branch, isochrone and SED fits, and the stars in front of and
#   behind a cloud (dust). Also the distance of an associated object or of
#   the Galactic Centre. Karachentsev et al. 2013 (AJ 145, 101) give 5% for
#   the TRGB.
# - CALIBRATED: supernovae, SBF and the PNLF of a whole galaxy. These take
#   their zero point from rank 1. Karachentsev et al. 2013 give 5 to 10% for
#   supernovae.
# - BROAD: every other method: Tully-Fisher (20 to 25%, Karachentsev et al.
#   2013), the fundamental plane, the distance of the group or galaxy that
#   holds the object, a velocity through a flow model, a method not listed or
#   none.
# A value with no error or one past WEAK_ERROR, the error of Tully-Fisher,
# ranks BROAD at best (`demoted`): it says no more than a BROAD method.
GEOMETRIC, RESOLVED, CALIBRATED, BROAD = range(4)
WEAK_ERROR = 0.25
METHOD_RANKS = {
    MASER: GEOMETRIC,
    "eclipsing-binary": GEOMETRIC,
    "geometric": GEOMETRIC,
    "dynamical": GEOMETRIC,
    "parallax": GEOMETRIC,
    # A nebula's central or illuminating star (`nebulae/distances.py`).
    "star": GEOMETRIC,
    # A paper's distance whose method its catalogue does not name: the LVDB's
    # dwarf galaxies and clusters, Baumgardt's and Wright's. These are of
    # resolved stars of the object.
    MEASURED: RESOLVED,
    CEPHEID: RESOLVED,
    TRGB: RESOLVED,
    "rr-lyrae": RESOLVED,
    "horizontal-branch": RESOLVED,
    "cmd": RESOLVED,
    # NED's weighted mean of its primary indicators.
    "primary-average": RESOLVED,
    "isochrone": RESOLVED,
    "sed-fitting": RESOLVED,
    "dust": RESOLVED,
    "association": RESOLVED,
    "galactic-centre": RESOLVED,
    SN_IA: CALIBRATED,
    SN_II: CALIBRATED,
    SUPERNOVA: CALIBRATED,
    SBF: CALIBRATED,
    "pnlf": CALIBRATED,
    # MOCAdb's model of a cluster's members puts distant globular clusters 10
    # to 60 times too near.
    "kinematic-model": BROAD,
}


def method_ranks(
    method: str | pa.Array | pa.ChunkedArray,
    n: int,
    low_accuracy: np.ndarray | None = None,
) -> np.ndarray:
    """The METHOD_RANKS rank of n methods, given as one name or one per row,
    before their errors (`demoted`). A method that is not listed and a null
    rank BROAD, and a value that `low_accuracy` marks BROAD at best."""
    names = _methods(method, n)
    keys = pa.array(list(METHOD_RANKS), pa.string())
    at = pc.index_in(names, value_set=keys).fill_null(len(keys))
    ranks = np.append(np.array(list(METHOD_RANKS.values())), BROAD)
    found = ranks[at.to_numpy(zero_copy_only=False)]
    if low_accuracy is None:
        return found
    return np.where(low_accuracy, np.maximum(found, BROAD), found)


def demoted(
    rank: np.ndarray,
    relative: np.ndarray,
    limit: float = WEAK_ERROR,
    floor: int = BROAD,
) -> np.ndarray:
    """`rank`, but `floor` at best where the relative error is NaN or past
    `limit`."""
    return np.where(relative <= limit, rank, np.maximum(rank, floor))


# The typical fractional error of a method, for a catalogue distance with no
# error. Each value is the larger end of the range that the paper states.
# - TRGB 5%: Karachentsev et al. 2013 (AJ 145, 101) Sect. 2; Karachentsev et
#   al. 2025 (arXiv 2508.21494) Sect. 1.
# - Cepheids and supernovae 10%: TRGB, Cepheids and supernovae 5 to 10%,
#   Karachentsev et al. 2013 Sect. 3.
# - Tully-Fisher 25%: 20 to 25%, Karachentsev et al. 2013 Sect. 4. The
#   baryonic relation takes the same value.
# - Numerical action 10%: no paper states it. NAM and TF/BTF differ by 22% rms
#   (Karachentsev et al. 2024, A&A 684, L24, Sect. 4), so NAM is at most 9%
#   with TF at 20%. Four LVG NAM galaxies against their TRGB give 7.5%. NAM
#   fails near the Virgo zero-velocity surface (same paper, Sect. 2).
# - Brightest stars 25%: no better than 25%, Karachentsev et al. 2013 Sect. 2.
# - SBF 15%: ground-based SBF against HST TRGB, 15% rms (Carlsten et al. 2022,
#   ApJ 933, 47, Sect. 5.3). Most SBF rows with no error are from that paper.
# The other methods have no typical error here. A distance by one of them
# with no error ranks BROAD at best, and last there.
TYPICAL_ERRORS = {
    TRGB: 0.05,
    CEPHEID: 0.10,
    SUPERNOVA: 0.10,
    TULLY_FISHER: 0.25,
    BARYONIC_TULLY_FISHER: 0.25,
    NUMERICAL_ACTION: 0.10,
    BRIGHTEST_STARS: 0.25,
    SBF: 0.15,
}


def typical_modulus_error(method: str | None) -> float:
    """The modulus error in mag of the method's typical error, NaN if none."""
    fraction = TYPICAL_ERRORS.get(method or "")
    return np.nan if fraction is None else 5.0 / np.log(10.0) * fraction


class Bias(NamedTuple):
    """The fractional bias of a redshift distance through the flow model, by
    that distance: `fraction[i]` from `edges[i]` to `edges[i + 1]` Mpc, none
    outside. It adds to the error, not to the distance."""

    edges: tuple[float, ...]
    fraction: tuple[float, ...]

    def at(self, distance: np.ndarray) -> np.ndarray:
        """The bias times the distance, in Mpc. 0 where there is none."""
        distance = np.asarray(distance, float)
        fraction = np.asarray((*self.fraction, 0.0))
        at = np.searchsorted(self.edges, np.nan_to_num(distance, nan=-1.0), "right")
        inside = (at > 0) & (at <= len(self.fraction))
        return np.where(inside, fraction[at - 1], 0.0) * distance


# The mean of (measured / redshift distance - 1) by redshift distance, over
# Cosmicflows-4: field galaxies with a TRGB, Cepheid, maser, SBF or SN Ia
# distance against their own velocity, and groups of two or more galaxies
# against their table 4 distance. A bin whose mean is less than 2σ from 0
# takes none. The first bin also covers the distances below its data (1 Mpc
# for galaxies, 2 Mpc for groups). 2M++, smoothed at 4 Mpc/h, does not
# resolve the local flow.
OWN_BIAS = Bias((0.0, 2.0, 4.0, 6.0, 8.0), (1.50, 0.75, 0.26, 0.25))
GROUP_BIAS = Bias((0.0, 4.0, 6.0, 8.0, 10.0), (0.82, 0.63, 0.68, 0.53))
NO_BIAS = Bias((), ())


class Candidate(NamedTuple):
    """Comoving distances and their 1σ errors in Mpc, NaN where an object
    has none. `method` is one name for every row or a name per row. `rank`
    is the rank of each row before its error, None for that of its method
    (`method_ranks`)."""

    distance: np.ndarray
    error: np.ndarray
    method: str | pa.Array | pa.ChunkedArray
    rank: np.ndarray | None = None

    def unsound(self) -> np.ndarray:
        """True where the distance is not larger than its error."""
        return self.error >= self.distance


class Adopted(NamedTuple):
    """The winning candidate of each object: comoving distance and error in
    Mpc, and the method, null where no candidate has a distance."""

    distance: np.ndarray
    error: np.ndarray
    method: pa.Array

    def columns(self) -> dict[str, pa.Array]:
        """The computed columns of a Redshift row: distances in pc and the
        light-travel time in years. Population and Galaxy group rows take all
        but the light-travel time."""
        z = cosmology.redshift_of_comoving(self.distance)
        return {
            "adopted_distance": pa.array(self.distance * PC_PER_MPC, from_pandas=True),
            "adopted_distance_error": pa.array(
                self.error * PC_PER_MPC, from_pandas=True
            ),
            "adopted_method": self.method,
            "light_travel_time": pa.array(
                cosmology.light_travel_time(z), from_pandas=True
            ),
        }


def measured(
    modulus: np.ndarray,
    modulus_error: np.ndarray,
    method: str | pa.Array | pa.ChunkedArray,
) -> Candidate:
    """The candidate of a measured distance modulus and its error in mag."""
    modulus = np.asarray(modulus, float)
    luminosity = 10.0 ** ((modulus - 25.0) / 5.0)
    distance = cosmology.luminosity_to_comoving(luminosity)
    z = cosmology.redshift_of_comoving(distance)
    # A redshift candidate's error is of d_C too. d(d_L)/d(d_C) = 1 + z + d_C H/c.
    per_comoving = 1.0 + z + distance * cosmology.hubble(z) / C
    error = (
        luminosity
        * np.log(10.0)
        / 5.0
        * np.asarray(modulus_error, float)
        / per_comoving
    )
    return Candidate(distance, error, method)


def redshift_limit(
    modulus: np.ndarray,
    modulus_error: np.ndarray,
    method: str | pa.Array | pa.ChunkedArray,
) -> np.ndarray:
    """The largest redshift that a measured distance of CALIBRATED rank or
    better (`demoted` by its error) allows, NaN for another distance. It is
    LIMIT_SIGMA times the error of a redshift at that distance (SIGMA_V and
    the distance's error) past the distance's own redshift, plus the speed of
    the CMB dipole, so it holds in either frame."""
    modulus_error = np.asarray(modulus_error, float)
    found = measured(modulus, modulus_error, method)
    relative = np.log(10.0) / 5.0 * np.where(modulus_error > 0, modulus_error, np.nan)
    rank = demoted(method_ranks(method, found.distance.size), relative)
    z = cosmology.redshift_of_comoving(found.distance)
    sigma = np.hypot((1.0 + z) * SIGMA_V / C, cosmology.hubble(z) * found.error / C)
    limit = z + LIMIT_SIGMA * sigma + CMB_DIPOLE_SPEED / C
    return np.where(rank <= CALIBRATED, limit, np.nan)


def from_redshift(
    flow: FlowModel,
    ra: np.ndarray,
    dec: np.ndarray,
    z_cmb: np.ndarray,
    z_error: np.ndarray,
    method: str,
    sigma_v: float = SIGMA_V,
    bias: Bias = NO_BIAS,
) -> Candidate:
    """The candidate of a CMB-frame redshift through `flow`, with its
    measurement error, the leftover velocity scatter `sigma_v` in km/s and
    the flow's `bias`. A missing z_error counts as none. A redshift that no
    distance past the observer gives has no candidate: it is below what the
    flow predicts at the observer, as a velocity near zero is. Nor does one
    whose distance is not larger than its error at FLOOR_SIGMA_V."""
    solved = flow.solve(ra, dec, z_cmb)
    placed = (solved.roots > 0) & (solved.distance > 0)
    solved = solved._replace(distance=np.where(placed, solved.distance, np.nan))
    z = cosmology.redshift_of_comoving(solved.distance)
    per_z = C / cosmology.hubble(z)
    spread = np.fmax(
        solved.distance - solved.nearest, solved.farthest - solved.distance
    )
    error, floor = (
        np.hypot(
            np.hypot(spread, bias.at(solved.distance)),
            per_z * np.hypot((1.0 + z) * scatter / C, np.nan_to_num(z_error)),
        )
        for scatter in (sigma_v, FLOOR_SIGMA_V)
    )
    kept = floor < solved.distance
    return Candidate(
        np.where(kept, solved.distance, np.nan), np.where(kept, error, np.nan), method
    )


def adopt(candidates: Sequence[Candidate]) -> Adopted:
    """For each object, the candidate of the best rank (`method_ranks`,
    `demoted` by its error), then of the smallest relative error, then of
    the best rank before its error, then the earliest. A distance with no
    error, or an error of 0, comes last in its rank, and its error is then
    NaN. A distance that is not larger than its error comes after every
    other."""
    distance = np.stack([c.distance for c in candidates])
    error = np.stack([np.where(c.error > 0, c.error, np.nan) for c in candidates])
    known = np.isfinite(distance)
    unsound = error >= distance
    n = distance.shape[1]
    methods = [_methods(c.method, n) for c in candidates]
    with np.errstate(divide="ignore", invalid="ignore"):
        relative = np.where(np.isfinite(error), error / distance, np.inf)
    by_method = np.stack(
        [
            method_ranks(m, n) if c.rank is None else c.rank
            for c, m in zip(candidates, methods, strict=True)
        ]
    )
    rank = demoted(by_method, relative)
    pick = np.lexsort((by_method, relative, rank, unsound, ~known), axis=0)[0]
    rows = np.arange(n)
    has = known[pick, rows]
    method = pc.choose(pa.array(pick, pa.int8()), *methods)
    return Adopted(
        np.where(has, distance[pick, rows], np.nan),
        np.where(has, error[pick, rows], np.nan),
        pc.if_else(pa.array(has), method, pa.nulls(n, pa.string())),
    )


def adopt_galaxy(
    own: Candidate, group: Candidate, group_redshift: Candidate, redshift: Candidate
) -> Adopted:
    """The adopted distance of galaxies. A galaxy with a group candidate
    larger than its error drops its own redshift. So does a galaxy whose own
    distance has no error or is a MEMBERSHIP distance: its catalogue chose
    that distance over the Hubble law."""
    grouped = (np.isfinite(group.distance) & ~group.unsound()) | (
        np.isfinite(group_redshift.distance) & ~group_redshift.unsound()
    )
    bare = np.isfinite(own.distance) & ~(own.error > 0)
    member = pc.equal(_methods(own.method, own.distance.size), MEMBERSHIP)
    member = member.fill_null(False).to_numpy(zero_copy_only=False)
    redshift = redshift._replace(
        distance=np.where(grouped | bare | member, np.nan, redshift.distance)
    )
    return adopt([own, group, group_redshift, redshift])


def _methods(method: str | pa.Array | pa.ChunkedArray, n: int) -> pa.Array:
    """`method` as n values of type string. `pc.choose` fails on null and
    large_string arrays."""
    if isinstance(method, str):
        return pa.array([method] * n, pa.string())
    if isinstance(method, pa.ChunkedArray):
        method = method.combine_chunks()
    return method.cast(pa.string())
