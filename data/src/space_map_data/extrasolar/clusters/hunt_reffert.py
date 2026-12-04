"""The clusters of Hunt & Reffert 2024 (A&A 686, A42).

`clusters.dat.gz` gives each cluster's name, its type, its densest point,
its mean parallax and proper motion with their standard errors, its
distance from the members' parallaxes (16th, 50th, 84th percentiles), its
radii in pc, its age, A_V and mass, and the names of the clusters it
crossmatched. `crossma.dat.gz` lists each literature cluster that one of
its clusters crossmatched. Both give names for the matcher. The types kept
are open (o), globular (g), moving group (m) and too far to classify (d);
the rejected ones (r) are left out. The key is the cluster's name.
`members.dat.gz` lists the member stars (`members.py`), read with the
clusters: their summed G is the cluster's `integrated_g_mag`. The distance
error holds the parallax systematic (`rows.parallax_error`), which the
percentiles leave out. A row of a globular cluster has no distance and no
size in pc: the globular cluster catalogues place them (C 0422−213 is at
5 kpc here and at 85 kpc in Baumgardt's).

The star-distance source of the same catalogue (`sources/distances.py`)
keys nothing, so this one has a catalogue name of its own.

Licence: none stated; the article is CC BY 4.0, and the values derive from
Gaia DR3 (CC BY-NC 3.0 IGO).
"""

import logging
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.download.cds import README, read_fixed_width
from space_map_data.extrasolar.clusters import members as member_lists
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    MOVING_GROUP,
    OPEN,
    STAR_CLUSTER,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.sources.distances import (
    CLUSTERS_FILE,
    HUNT_REFFERT_DIR,
)
from space_map_data.extrasolar.tables import HUNT_REFFERT_CLUSTERS

logger = logging.getLogger(__name__)

CROSSMATCH_FILE = "crossma.dat.gz"
SOURCE = cluster_rows.source(HUNT_REFFERT_CLUSTERS, "hunt-reffert-clusters", "2024")
CLASSES = {"o": OPEN, "g": GLOBULAR, "m": MOVING_GROUP, "d": STAR_CLUSTER}
PARALLAX = "parallax"
LABELS = {
    "Name": "name",
    "ID": "id",
    "AllNames": "all_names",
    "Type": "type",
    "N": "member_count",
    "RAdeg": "ra",
    "DEdeg": "dec",
    "r50": "r50",
    "r50pc": "radius_50",
    "rcpc": "radius_core",
    "rtpc": "radius_tidal",
    "pmRA": "pmra",
    "e_pmRA": "pmra_error",
    "pmDE": "pmdec",
    "e_pmDE": "pmdec_error",
    "Plx": "parallax",
    "e_Plx": "parallax_error",
    "dist16": "dist16",
    "dist50": "dist50",
    "dist84": "dist84",
    "RV": "radial_velocity",
    "e_RV": "radial_velocity_error",
    "logAge16": "age16",
    "logAge50": "age50",
    "logAge84": "age84",
    "AV16": "av16",
    "AV50": "av50",
    "AV84": "av84",
    "MassTot": "mass",
    "e_MassTot": "mass_error",
}


def read_clusters(directory: Path = HUNT_REFFERT_DIR) -> pa.Table:
    """Every row of the cluster table, the rejected ones too."""
    readme = (directory / README).read_text(encoding="latin-1")
    return read_fixed_width(directory / CLUSTERS_FILE, readme, LABELS)


def names_by_id(directory: Path = HUNT_REFFERT_DIR) -> dict[int, str]:
    """The name of each cluster by its internal ID, which other catalogues
    cite."""
    table = read_clusters(directory)
    return dict(zip(table["id"].to_pylist(), table["name"].to_pylist()))


def crossmatched(directory: Path = HUNT_REFFERT_DIR) -> dict[int, list[str]]:
    """The literature names of each cluster by its internal ID."""
    readme = (directory / README).read_text(encoding="latin-1")
    table = read_fixed_width(
        directory / CROSSMATCH_FILE, readme, {"ID": "id", "NameLit": "name"}
    )
    found: dict[int, list[str]] = defaultdict(list)
    for id_, name in zip(table["id"].to_pylist(), table["name"].to_pylist()):
        if id_ is not None and name:
            found[id_].append(name)
    return found


def _spread(low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """Half the width between two percentiles, a 1σ error."""
    return (high - low) / 2


@dataclass
class HuntReffert(ClusterCatalogue):
    """The open and globular clusters, moving groups and distant clusters."""

    source: Source = SOURCE
    directory: Path = HUNT_REFFERT_DIR
    globular_distances: bool = False

    def stage(self) -> Staged:
        every = read_clusters(self.directory)
        types = every["type"].to_pylist()
        kept = np.array([t in CLASSES for t in types])
        logger.info(
            "Hunt & Reffert: %d of %d clusters kept; %d rejected ones left out",
            int(kept.sum()),
            len(types),
            int((~kept).sum()),
        )
        table = every.filter(pa.array(kept))
        n = table.num_rows

        def column(name: str) -> np.ndarray:
            return table[name].cast(pa.float64()).fill_null(np.nan).to_numpy()

        names = table["name"].to_pylist()
        literature = crossmatched(self.directory)
        given = [
            [
                n
                for n in dict.fromkeys(
                    [name, *(all_names or "").split(","), *literature.get(id_, [])]
                )
                if n
            ]
            for name, all_names, id_ in zip(
                names, table["all_names"].to_pylist(), table["id"].to_pylist()
            )
        ]
        classes = [CLASSES[t] for t in table["type"].to_pylist()]
        ra, dec = column("ra"), column("dec")
        age = 10 ** np.stack([column(f"age{p}") for p in (16, 50, 84)]) / 1e6
        members = member_lists.hunt_reffert(
            (self.source.catalogue, self.source.release), names, self.directory
        )
        staged = rows.staged(
            self.source,
            {
                "catalogue_id": names,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": column("r50") * 3600,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": column("dist50"),
                "distance_error": cluster_rows.parallax_error(
                    column("dist50"), _spread(column("dist16"), column("dist84"))
                ),
                "distance_method": [PARALLAX] * n,
                **{
                    name: column(name)
                    for name in (
                        "parallax",
                        "parallax_error",
                        "pmra",
                        "pmra_error",
                        "pmdec",
                        "pmdec_error",
                        "radial_velocity",
                        "radial_velocity_error",
                        "radius_core",
                        "radius_50",
                        "radius_tidal",
                        "mass",
                        "mass_error",
                    )
                },
                "age": age[1],
                "age_error": _spread(age[0], age[2]),
                "extinction": column("av50"),
                "extinction_error": _spread(column("av16"), column("av84")),
                "member_count": table["member_count"].to_numpy(),
                "integrated_g_mag": members.integrated_mag(),
            },
            given,
            [name.replace("_", " ") for name in names],
        )
        return Staged(
            staged,
            cluster_rows.astrometry(
                ra,
                dec,
                column("r50"),
                classes,
                *(
                    column(name)
                    for name in (
                        "parallax",
                        "parallax_error",
                        "pmra",
                        "pmra_error",
                        "pmdec",
                        "pmdec_error",
                    )
                ),
            ),
            [None] * n,
            [None] * n,
            (members,),
        )
