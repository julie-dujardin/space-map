"""The OB associations of Quintana et al. 2026 and Wright 2020.

Quintana et al. 2026 (MNRAS 549, stag853; `table1.dat`) found 56 OB
associations within 1 kpc in Gaia DR3. A row gives the name and another
name, the members' median position and SED-fitted distance (no error), the
member count, A_V, the spread of the members in pc, two kinematic ages with
errors, and the total mass with its 16th and 84th percentiles. The row takes
the kinematic age with the smaller relative error. `radius_50` is the
radius that holds half the members of a round Gaussian with the mean spread.

Wright 2020 (New Astronomy Reviews 90, 101549; `table1.dat`) lists the 78
known OB associations with Galactic coordinates, a distance and an age with
errors where known. Code C, "existence uncertain", is left out. An age
given as a limit is that bound with no age.

Licences: Quintana CC BY 4.0, derived from Gaia DR3 (CC BY-NC 3.0 IGO);
Wright none stated.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.download.cds import README, read_fixed_width
from space_map_data.dust.nest import galactic_to_icrs
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    HALF_RADIUS_SIGMA,
    OB_ASSOCIATION,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import QUINTANA, WRIGHT
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

QUINTANA_DIR = SOURCES_CATALOGUES_DIR / "star-clusters" / "quintana-2026"
WRIGHT_DIR = SOURCES_CATALOGUES_DIR / "star-clusters" / "wright-2020"
TABLE_FILE = "table1.dat"
QUINTANA_SOURCE = cluster_rows.source(QUINTANA, "quintana", "2026")
WRIGHT_SOURCE = cluster_rows.source(WRIGHT, "wright", "2020")
SED_FITTING = "sed-fitting"
UNCERTAIN = "C"
QUINTANA_LABELS = {
    "Name": "name",
    "AName": "other_name",
    "N": "member_count",
    "RAdeg": "ra",
    "DEdeg": "dec",
    "AV": "extinction",
    "d": "distance",
    "s_X": "spread_x",
    "s_Y": "spread_y",
    "s_Z": "spread_z",
    "Agekinl": "age_l",
    "e_Agekinl": "age_l_error",
    "Agekinb": "age_b",
    "e_Agekinb": "age_b_error",
    "Mtot": "mass",
    "e_Mtot": "mass16",
    "E_Mtot": "mass84",
}
WRIGHT_LABELS = {
    "Name": "name",
    "Code": "code",
    "GLON": "l",
    "GLAT": "b",
    "Dist": "distance",
    "e_Dist": "distance_error",
    "l_Age": "age_limit",
    "Age": "age",
    "e_Age": "age_error",
}


def _read(directory: Path, labels: dict[str, str]) -> pa.Table:
    readme = (directory / README).read_text(encoding="latin-1")
    return read_fixed_width(directory / TABLE_FILE, readme, labels, nulls=("-", "---"))


@dataclass
class Quintana(ClusterCatalogue):
    """The OB associations within 1 kpc of Quintana et al. 2026."""

    source: Source = QUINTANA_SOURCE
    directory: Path = QUINTANA_DIR

    def stage(self) -> Staged:
        table = _read(self.directory, QUINTANA_LABELS)
        n = table.num_rows

        def column(name: str) -> np.ndarray:
            return table[name].cast(pa.float64()).fill_null(np.nan).to_numpy()

        ra, dec = column("ra"), column("dec")
        distance_pc = column("distance")
        sigma = np.sqrt(
            (
                column("spread_x") ** 2
                + column("spread_y") ** 2
                + column("spread_z") ** 2
            )
            / 3
        )
        half = HALF_RADIUS_SIGMA * sigma
        radius = cluster_rows.degrees(half, distance_pc)
        with np.errstate(divide="ignore", invalid="ignore"):
            relative_l, relative_b = (
                np.nan_to_num(
                    column(f"age_{axis}_error") / column(f"age_{axis}"), nan=np.inf
                )
                for axis in "lb"
            )
        by_l = relative_l <= relative_b
        age = np.where(by_l, column("age_l"), column("age_b"))
        age_error = np.where(by_l, column("age_l_error"), column("age_b_error"))
        names = table["name"].to_pylist()
        others = table["other_name"].to_pylist()
        classes = [OB_ASSOCIATION] * n
        staged = rows.staged(
            self.source,
            {
                "catalogue_id": names,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": radius * 3600,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": distance_pc,
                "distance_method": [SED_FITTING] * n,
                "radius_50": half,
                "age": age,
                "age_error": np.where(np.isfinite(age), age_error, np.nan),
                "extinction": column("extinction"),
                "mass": column("mass"),
                "mass_error": (column("mass84") - column("mass16")) / 2,
                "member_count": table["member_count"].to_numpy(),
            },
            [[name, other] if other else [name] for name, other in zip(names, others)],
            names,
        )
        return Staged(
            staged,
            cluster_rows.astrometry(ra, dec, radius, classes),
            [None] * n,
            [None] * n,
        )


@dataclass
class Wright(ClusterCatalogue):
    """The OB associations of Wright 2020 whose existence is not uncertain."""

    source: Source = WRIGHT_SOURCE
    directory: Path = WRIGHT_DIR

    def stage(self) -> Staged:
        every = _read(self.directory, WRIGHT_LABELS)
        kept = pc.not_equal(every["code"], UNCERTAIN).fill_null(True)
        table = every.filter(kept)
        logger.info(
            "Wright 2020: %d of %d OB associations kept; %d of uncertain existence",
            table.num_rows,
            every.num_rows,
            every.num_rows - table.num_rows,
        )
        n = table.num_rows

        def column(name: str) -> np.ndarray:
            return table[name].cast(pa.float64()).fill_null(np.nan).to_numpy()

        galactic = unit_vectors(column("l"), column("b"))
        x, y, z = (galactic @ galactic_to_icrs().T).T
        ra = np.degrees(np.arctan2(y, x)) % 360
        dec = np.degrees(np.arcsin(np.clip(z, -1, 1)))
        age, lower, upper = cluster_rows.limits(
            table["age_limit"].to_pylist(), column("age")
        )
        names = table["name"].to_pylist()
        classes = [OB_ASSOCIATION] * n
        staged = rows.staged(
            self.source,
            {
                "catalogue_id": names,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": column("distance"),
                "distance_error": column("distance_error"),
                "distance_method": [distance.MEASURED] * n,
                "age": age,
                "age_error": np.where(np.isnan(age), np.nan, column("age_error")),
                "age_lower": lower,
                "age_upper": upper,
            },
            [[name] for name in names],
            names,
        )
        return Staged(
            staged,
            cluster_rows.astrometry(ra, dec, np.full(n, np.nan), classes),
            [None] * n,
            [None] * n,
        )
