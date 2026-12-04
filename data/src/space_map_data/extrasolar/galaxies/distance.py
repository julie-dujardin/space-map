"""The adopted distance of a galaxy, a group or a star cluster.

Each object has up to four candidates, each a comoving distance with a 1σ
error in Mpc: its own measured distance, its group's measured distance, its
group's velocity through the flow model and its own redshift through the flow
model. The candidate with the smallest error wins and names its method. A
galaxy with a group candidate never takes its own redshift. In a cluster,
that velocity carries internal motions of up to ±1,000 km/s. Callers give
group candidates only to members of a group of two or more galaxies.

A measured distance modulus is a luminosity distance. Its comoving distance
is d_L / (1 + z). The error of a redshift distance is the leftover velocity
scatter of the flow model, with the redshift's own error, over dz/dr. The
span of the roots near a cluster adds to it.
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
# them. Readers add the methods of their catalogues.
TRGB = "trgb"
CEPHEID = "cepheid"
MASER = "maser"
SBF = "sbf"
SN_IA = "sn-ia"
SN_II = "sn-ii"
TULLY_FISHER = "tully-fisher"
FUNDAMENTAL_PLANE = "fundamental-plane"
# The methods of the other candidates, as `adopted_method` names them.
GROUP = "group"
GROUP_REDSHIFT = "group-redshift"
REDSHIFT = "redshift"
# A star cluster at the distance of its host galaxy.
HOST = "host"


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
) -> Candidate:
    """The candidate of a CMB-frame redshift through `flow`, with its
    measurement error and the leftover velocity scatter `sigma_v` in km/s.
    A missing z_error counts as none."""
    solved = flow.solve(ra, dec, z_cmb)
    z = cosmology.redshift_of_comoving(solved.distance)
    per_z = C / cosmology.hubble(z)
    spread = np.fmax(
        solved.distance - solved.nearest, solved.farthest - solved.distance
    )
    error = np.hypot(
        spread,
        per_z * np.hypot((1.0 + z) * sigma_v / C, np.nan_to_num(z_error)),
    )
    return Candidate(solved.distance, error, method)


def adopt(candidates: Sequence[Candidate]) -> Adopted:
    """The candidate with the smallest error for each object. A tie goes to
    the earlier candidate. A distance with no error never wins."""
    distance = np.stack([c.distance for c in candidates])
    error = np.stack([c.error for c in candidates])
    usable = np.stack([c.usable() for c in candidates])
    pick = np.where(usable, error, np.inf).argmin(0)
    n = pick.size
    rows = np.arange(n)
    has = usable[pick, rows]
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
    candidate drops its own redshift."""
    grouped = group.usable() | group_redshift.usable()
    redshift = redshift._replace(distance=np.where(grouped, np.nan, redshift.distance))
    return adopt([own, group, group_redshift, redshift])


def _methods(method: str | pa.Array | pa.ChunkedArray, n: int) -> pa.Array:
    """`method` as n values of type string. `pc.choose` fails on null and
    large_string arrays."""
    if isinstance(method, str):
        return pa.array([method] * n, pa.string())
    if isinstance(method, pa.ChunkedArray):
        method = method.combine_chunks()
    return method.cast(pa.string())
