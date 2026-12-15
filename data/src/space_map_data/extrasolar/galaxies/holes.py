"""The computed columns of the central black holes (`tables.BLACK_HOLE_MASS`),
set at the commit from their host galaxies (`tree.GalaxyTreeExtension`).

A hole is at its host's point and adopts its host's distance, with the
method `distance.HOST`. A mass of a method of `black_holes.SCALED` is
proportional to the distance that its work adopts. The hole's mass is then
the paper's mass times the host's angular-diameter distance over the paper's
distance. Any other mass keeps the paper's value: a reverberation mass does
not depend on the distance, an orbit mass does not scale linearly, and a mass
whose work fits the distance holds at that distance only. A hole whose host
has no distance also keeps the paper's mass.
"""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.black_holes import SCALED
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.utils.arrays import floats

# The columns that `columns` reads.
COLUMNS = (
    "id",
    "paper_mass",
    "paper_mass_lower",
    "paper_mass_upper",
    "mass_method",
    "paper_distance",
    "paper_distance_fitted",
)


def mass_factor(
    method: pa.Array | pa.ChunkedArray,
    fitted: np.ndarray,
    paper_distance: np.ndarray,
    comoving: np.ndarray,
) -> np.ndarray:
    """The factor that takes each paper mass to the host's distance:
    angular-diameter distance (from `comoving`, Mpc) over `paper_distance`
    (pc) for a mass of SCALED whose work does not fit the distance (`fitted`),
    else 1."""
    scaled = pc.is_in(method, value_set=pa.array(sorted(SCALED))).to_numpy(
        zero_copy_only=False
    )
    z = cosmology.redshift_of_comoving(comoving)
    diameter = comoving * distance.PC_PER_MPC / (1.0 + z)
    factor = diameter / paper_distance
    use = scaled & ~fitted & np.isfinite(factor) & (factor > 0)
    return np.where(use, factor, 1.0)


def columns(
    holes: pa.Table, ra: np.ndarray, dec: np.ndarray, host: Candidate
) -> pa.Table:
    """The computed columns of the `holes` (COLUMNS), each at its host's
    `ra` and `dec` (deg) and `host` distance, NaN where it has no host."""
    adopted = distance.adopt([host._replace(method=distance.HOST)])
    factor = mass_factor(
        holes["mass_method"],
        pc.fill_null(holes["paper_distance_fitted"], False).to_numpy(
            zero_copy_only=False
        ),
        floats(holes, "paper_distance"),
        adopted.distance,
    )
    found = adopted.columns()
    del found["light_travel_time"]
    return pa.table(
        {
            "id": holes["id"],
            "ra": pa.array(ra, pa.float64(), from_pandas=True),
            "dec": pa.array(dec, pa.float64(), from_pandas=True),
            **found,
            **{
                name.replace("paper_", ""): pa.array(
                    floats(holes, name) * factor, pa.float32(), from_pandas=True
                )
                for name in ("paper_mass", "paper_mass_lower", "paper_mass_upper")
            },
        }
    )
