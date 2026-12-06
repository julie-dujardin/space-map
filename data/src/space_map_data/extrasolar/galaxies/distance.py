"""The adopted distance of a galaxy, a group or a star cluster.

Each object has up to four candidates, each a comoving distance with a 1σ
error in Mpc: its own measured distance, its group's measured distance, its
group's velocity through the flow model and its own redshift through the flow
model. The candidate with the smallest error wins and names its method. A
distance with no error wins only where no candidate has one. A galaxy with a
group candidate never takes its own redshift. In a cluster, that velocity
carries internal motions of up to ±1,000 km/s. Callers give group candidates
only to members of a group of two or more galaxies. A galaxy whose own
distance has no error does not take its own redshift either: its catalogue
chose that distance over the Hubble law. Nor does a galaxy whose own distance
is that of the group or cluster where its catalogue puts it (`membership`).

A measured distance modulus is a luminosity distance. Its comoving distance
is d_L / (1 + z). The error of a redshift distance is the leftover velocity
scatter of the flow model, with the redshift's own error, over dz/dr. The
span of the roots near a cluster adds to it, and so does the bias of the flow
model within about 12 Mpc (`Bias`).

A redshift distance that is not larger than its error is no candidate: the
redshift does not tell it from zero. For a galaxy outside a cluster, that is
a distance below 3.0 Mpc: the scatter of 150 km/s (Carrick et al. 2015) is
2.0 Mpc at H0, and the bias adds 75% from 2 to 4 Mpc. For a group it is
3.5 Mpc. Against the TRGB, Cepheid, maser, SBF and SN Ia distances of the
galaxies in no group of two or more, 51% of the 35 redshift distances below
3.0 Mpc are within a factor of 2, and 89% of the 135 from 3.0 to 10 Mpc.
"""

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.flow import FlowModel

PC_PER_MPC = 1e6
# km/s. The scatter of CMB-frame velocities about the 2M++ prediction that
# the distance errors do not explain. Fitted on the Cosmicflows-4 galaxies
# with a TRGB, Cepheid, maser, SBF or SN Ia distance: 150 for a field
# galaxy's own velocity, 143 to 160 for a group's mean velocity. Carrick et
# al. 2015 give 150.
SIGMA_V = 150.0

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
MEASURED = "measured"
# The methods of the other candidates, as `adopted_method` names them.
GROUP = "group"
GROUP_REDSHIFT = "group-redshift"
REDSHIFT = "redshift"
# A star cluster at the distance of its host galaxy.
HOST = "host"
# A group that holds the Sun, at the centre of its galaxies.
MEMBERS = "members"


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
# with no error wins only where no candidate has an error.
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
    has none. `method` is one name for every row or a name per row."""

    distance: np.ndarray
    error: np.ndarray
    method: str | pa.Array | pa.ChunkedArray

    def usable(self) -> np.ndarray:
        """True where the candidate has both a distance and an error."""
        return np.isfinite(self.distance) & np.isfinite(self.error)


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
    flow predicts at the observer, as a velocity near zero is. A distance
    that is not larger than its error has none either."""
    solved = flow.solve(ra, dec, z_cmb)
    placed = (solved.roots > 0) & (solved.distance > 0)
    solved = solved._replace(distance=np.where(placed, solved.distance, np.nan))
    z = cosmology.redshift_of_comoving(solved.distance)
    per_z = C / cosmology.hubble(z)
    spread = np.fmax(
        solved.distance - solved.nearest, solved.farthest - solved.distance
    )
    error = np.hypot(
        np.hypot(spread, bias.at(solved.distance)),
        per_z * np.hypot((1.0 + z) * sigma_v / C, np.nan_to_num(z_error)),
    )
    sure = error < solved.distance
    return Candidate(
        np.where(sure, solved.distance, np.nan), np.where(sure, error, np.nan), method
    )


def adopt(candidates: Sequence[Candidate]) -> Adopted:
    """The candidate with the smallest error for each object. A tie goes to
    the earlier candidate. A distance with no error wins only where no
    candidate has an error, the earliest first. Its error is then NaN."""
    distance = np.stack([c.distance for c in candidates])
    error = np.stack([c.error for c in candidates])
    usable = np.stack([c.usable() for c in candidates])
    known = np.isfinite(distance)
    pick = np.where(usable, error, np.inf).argmin(0)
    n = pick.size
    rows = np.arange(n)
    bare = ~usable.any(0) & known.any(0)
    pick = np.where(bare, known.argmax(0), pick)
    has = usable[pick, rows] | bare
    methods = [_methods(c.method, n) for c in candidates]
    method = pc.choose(pa.array(pick, pa.int8()), *methods)
    return Adopted(
        np.where(has, distance[pick, rows], np.nan),
        np.where(has, error[pick, rows], np.nan),
        pc.if_else(pa.array(has), method, pa.nulls(n, pa.string())),
    )


def adopt_galaxy(
    own: Candidate, group: Candidate, group_redshift: Candidate, redshift: Candidate
) -> Adopted:
    """The adopted distance of galaxies. A galaxy with a usable group
    candidate drops its own redshift. So does a galaxy whose own distance
    has no error or is a MEMBERSHIP distance: its catalogue chose that
    distance over the Hubble law."""
    grouped = group.usable() | group_redshift.usable()
    bare = np.isfinite(own.distance) & ~own.usable()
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
