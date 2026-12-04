"""Baumgardt's star clusters of other Local Group galaxies.

`lgclusters_combined_table.txt` is the `lgclusters` table of Baumgardt's
globular-cluster site: the massive clusters of the LMC, the SMC, Fornax and
M 31. It is a whitespace table, one row per cluster, keyed by the cluster's
name with `_` for spaces. A row gives the cluster's galaxy, its position, its
distance in kpc, its radial velocity and proper motion with errors, its log
age, its mass with error, its integrated V and its core and half-light radii
in pc. 99.99 and 999.99 mark a value that is unknown.

Most clusters of a galaxy have one distance, the galaxy's (LMC 50.10, SMC
62.40, Fornax 140, M 31 761 kpc). A cluster at the most common distance of
its galaxy has no distance of its own; the others keep theirs, which has no
error. The table names no class: it holds old globular clusters and young
massive clusters side by side. So a row is a star cluster, the generic
class, which a globular cluster of another catalogue overrules.

Licence: as Baumgardt's other tables (`baumgardt.py`).
"""

import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.baumgardt import DIRECTORY
from space_map_data.extrasolar.clusters.match import CrossId
from space_map_data.extrasolar.clusters.rows import (
    FORNAX,
    LMC,
    M31,
    PC_PER_KPC,
    SMC,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import BAUMGARDT_LOCAL_GROUP

logger = logging.getLogger(__name__)

FILE = "lgclusters_combined_table.txt"
SOURCE = cluster_rows.source(BAUMGARDT_LOCAL_GROUP, "baumgardt", "local-group")
HOSTS: dict[str, CrossId] = {"LMC": LMC, "SMC": SMC, "Fornax": FORNAX, "M31": M31}
# The fields of a row, by their place.
FIELDS = {
    "ra": 2,
    "dec": 3,
    "distance": 4,
    "radial_velocity": 6,
    "radial_velocity_error": 7,
    "pmra": 8,
    "pmra_error": 9,
    "pmdec": 10,
    "pmdec_error": 11,
    "log_age": 12,
    "mass": 13,
    "mass_error": 14,
    "v_mag": 15,
    "radius_core": 19,
    "radius_half_light": 20,
}
UNKNOWN = (99.99, 999.99)
# The fields where UNKNOWN marks no value, each with its error.
_MARKED = {
    "radial_velocity": "radial_velocity_error",
    "pmra": "pmra_error",
    "pmdec": "pmdec_error",
    "v_mag": None,
}


def read(path: Path) -> tuple[list[str], list[str], dict[str, np.ndarray]]:
    """The names, the galaxies and the fields of the clusters."""
    names, galaxies, values = [], [], []
    for line in path.read_text(encoding="latin-1").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        names.append(parts[0])
        galaxies.append(parts[1])
        values.append([float(parts[at]) for at in FIELDS.values()])
    table = np.array(values, float).reshape(-1, len(FIELDS))
    fields = {name: table[:, at] for at, name in enumerate(FIELDS)}
    for name, error in _MARKED.items():
        unknown = np.isin(fields[name], UNKNOWN)
        for marked in (name, error) if error else (name,):
            fields[marked] = np.where(unknown, np.nan, fields[marked])
    return names, galaxies, fields


def own_distances(galaxies: list[str], kpc: np.ndarray) -> np.ndarray:
    """Each cluster's distance in pc, NaN where it is its galaxy's: the most
    common distance of the galaxy's clusters."""
    found = kpc * PC_PER_KPC
    for galaxy in set(galaxies):
        at = np.array([g == galaxy for g in galaxies])
        common = Counter(kpc[at].tolist()).most_common(1)[0][0]
        found[at & (kpc == common)] = np.nan
    return found


@dataclass
class BaumgardtLocalGroup(ClusterCatalogue):
    """The clusters of the Magellanic Clouds, Fornax and M 31."""

    source: Source = SOURCE
    path: Path = DIRECTORY / FILE

    def stage(self) -> Staged:
        keys, galaxies, fields = read(self.path)
        unknown = sorted(set(galaxies) - set(HOSTS))
        if unknown:
            raise ValueError(f"{self.path}: no host galaxy for {unknown}")
        n = len(keys)
        ra, dec = fields["ra"], fields["dec"]
        own = own_distances(galaxies, fields["distance"])
        logger.info(
            "Baumgardt Local Group: %d of %d clusters have a distance of their own",
            int(np.isfinite(own).sum()),
            n,
        )
        half_light = fields["radius_half_light"]
        names = [" ".join(key.replace("_", " ").split()) for key in keys]
        classes = [cluster_rows.STAR_CLUSTER] * n
        table = rows.staged(
            self.source,
            {
                "catalogue_id": keys,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "class": classes,
                "match_size": cluster_rows.degrees(
                    half_light, fields["distance"] * PC_PER_KPC
                )
                * 3600,
                "ra": ra,
                "dec": dec,
                "distance": own,
                "distance_method": [distance.MEASURED] * n,
                **{
                    name: fields[name]
                    for name in (
                        "radial_velocity",
                        "radial_velocity_error",
                        "pmra",
                        "pmra_error",
                        "pmdec",
                        "pmdec_error",
                        "mass",
                        "mass_error",
                        "radius_core",
                        "radius_half_light",
                    )
                },
                "age": 10 ** fields["log_age"] / 1e6,
                "integrated_v_mag": fields["v_mag"],
            },
            [[name] for name in names],
            names,
        )
        hosts: list[CrossId | None] = [HOSTS[galaxy] for galaxy in galaxies]
        return Staged(
            table,
            cluster_rows.astrometry(
                ra,
                dec,
                cluster_rows.degrees(half_light, fields["distance"] * PC_PER_KPC),
                classes,
                hosts=hosts,
                pmra=fields["pmra"],
                pmra_error=fields["pmra_error"],
                pmdec=fields["pmdec"],
                pmdec_error=fields["pmdec_error"],
            ),
            [None] * n,
            hosts,
        )
