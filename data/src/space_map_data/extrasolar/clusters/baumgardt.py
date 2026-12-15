"""Baumgardt's catalogue of the Milky Way's globular clusters, 4th version.

`combined_table.txt` gives the position, the distance with its error, the
mass, the integrated V and the radii in pc: core, half-light and tidal.
`orbits_table.txt` gives the mean proper motion and the radial velocity,
with their errors. Both are whitespace tables, one row per cluster, keyed by
the cluster's name with `_` for spaces. The distance combines literature
distances, Gaia parallaxes and kinematic distances (Baumgardt & Vasiliev
2021), so its method is `measured`. The catalogue names no host. The
member stars come from Vasiliev & Baumgardt 2021 (`members.py`), and so does
the mean parallax of each cluster (`mean_parallaxes`, their Table A1).

Licence: none stated; "please give reference to the papers". The proper
motions derive from Gaia EDR3. Cite Baumgardt & Hilker 2018 (MNRAS 478,
1520) and Baumgardt & Vasiliev 2021 (MNRAS 505, 5957).
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar.clusters import harris, lvdb_gc
from space_map_data.extrasolar.clusters import members as member_lists
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.members import Members
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    PC_PER_KPC,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import BAUMGARDT
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

DIRECTORY = SOURCES_CATALOGUES_DIR / "star-clusters" / "baumgardt-globular-clusters"
COMBINED_FILE, ORBITS_FILE = "combined_table.txt", "orbits_table.txt"
PARALLAX_FILE = member_lists.VASILIEV_BAUMGARDT_PATH.with_name("tablea1.tsv")
SOURCE = cluster_rows.source(BAUMGARDT, "baumgardt", "4")
# The catalogues of globular clusters, whose clusters hold the members of
# Vasiliev & Baumgardt: this one, the Local Volume Database's and Harris's.
GLOBULAR_CATALOGUES = tuple(
    (source.catalogue, source.release)
    for source in (SOURCE, lvdb_gc.SOURCE, harris.SOURCE)
)
# The fields of each table, by their place in a row.
COMBINED = {
    "ra": 1,
    "dec": 2,
    "distance": 3,
    "distance_error": 4,
    "mass": 9,
    "mass_error": 10,
    "v_mag": 11,
    "radius_core": 15,
    "radius_half_light": 16,
    "radius_tidal": 18,
}
ORBITS = {
    "radial_velocity": 8,
    "radial_velocity_error": 9,
    "pmra": 10,
    "pmra_error": 11,
    "pmdec": 12,
    "pmdec_error": 13,
}


def read_table(path: Path, fields: dict[str, int]) -> dict[str, dict[str, float]]:
    """The fields of each cluster of a whitespace table, by name."""
    found = {}
    for line in path.read_text(encoding="latin-1").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        found[parts[0]] = {name: float(parts[at]) for name, at in fields.items()}
    return found


def cluster_key(name: str) -> str:
    """A cluster name as `mean_parallaxes` keys it."""
    return " ".join(name.split()).lower()


def mean_parallaxes(path: Path = PARALLAX_FILE) -> dict[str, tuple[float, float]]:
    """The mean Gaia EDR3 parallax of each globular cluster and its error in
    mas, by each of its names (`cluster_key`). The parallax has the zero-point
    correction of Lindegren et al. The error holds the systematic error."""
    table = read_asu_tsv(
        path, {"Name": "name", "OName": "other", "plx": "plx", "e_plx": "error"}
    ).to_pylist()
    return {
        cluster_key(name): (float(row["plx"]), float(row["error"]))
        for row in table
        if row["plx"] is not None and row["error"] is not None
        for name in (row["name"], row["other"])
        if name
    }


@dataclass
class Baumgardt(ClusterCatalogue):
    """The globular clusters of the Milky Way."""

    source: Source = SOURCE
    directory: Path = DIRECTORY
    members_path: Path = member_lists.VASILIEV_BAUMGARDT_PATH

    def stage(self) -> Staged:
        combined = read_table(self.directory / COMBINED_FILE, COMBINED)
        orbits = read_table(self.directory / ORBITS_FILE, ORBITS)
        keys = list(combined)

        def column(name: str) -> np.ndarray:
            table = combined if name in COMBINED else orbits
            return np.array([table.get(k, {}).get(name, np.nan) for k in keys])

        n = len(keys)
        ra, dec = column("ra"), column("dec")
        distance_pc = column("distance") * PC_PER_KPC
        half_light = column("radius_half_light")
        names = [key.replace("_", " ") for key in keys]
        classes = [GLOBULAR] * n
        table = rows.staged(
            self.source,
            {
                "catalogue_id": keys,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": cluster_rows.degrees(half_light, distance_pc) * 3600,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": distance_pc,
                "distance_error": column("distance_error") * PC_PER_KPC,
                "distance_method": [distance.MEASURED] * n,
                **{name: column(name) for name in ORBITS},
                "radius_core": column("radius_core"),
                "radius_half_light": half_light,
                "radius_tidal": column("radius_tidal"),
                "mass": column("mass"),
                "mass_error": column("mass_error"),
                "integrated_v_mag": column("v_mag"),
            },
            [[name] for name in names],
            names,
        )
        return Staged(
            table,
            cluster_rows.astrometry(
                ra,
                dec,
                cluster_rows.degrees(half_light, distance_pc),
                classes,
                pmra=column("pmra"),
                pmra_error=column("pmra_error"),
                pmdec=column("pmdec"),
                pmdec_error=column("pmdec_error"),
            ),
            [None] * n,
            [None] * n,
        )

    def members(self) -> list[Members]:
        """The members of Vasiliev & Baumgardt, of every catalogue's
        globular clusters."""
        return [
            member_lists.vasiliev_baumgardt(
                self.matcher, GLOBULAR_CATALOGUES, self.members_path
            )
        ]
