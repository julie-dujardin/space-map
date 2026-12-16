"""The Unified Cluster Catalogue (Perren et al. 2023), version 260615.

`UCC_cat.csv` gives one row per cluster: its names (`;`-separated), its key
(`name`), its centre, its members' mean parallax, proper motion and radial
velocity with no errors, r50 in arcmin and the core radius in pc, and the
distance, A_V, age, [Fe/H] and mass of its isochrone fit with their spreads.
A row with no distance has only a literature age and [Fe/H] (for the CWWDL
clusters, Chi et al. 2023). Ages are rounded to whole Myr, so an age of 0 is
an upper limit of 0.5 Myr with no age (Chi's log ages of 5.0-5.6). Rows with
`bad_oc` = y, likely an asterism, a moving group or an artefact, are left
out. The catalogue calls its clusters open clusters. A row of a globular
cluster has no distance and no size in pc: the globular cluster catalogues
place them.
`UCC_members.parquet` lists the member stars (`members.py`), read with the
clusters: their summed G is the cluster's `integrated_g_mag`.

Licence: CC BY 4.0; the values derive from Gaia DR3 (CC BY-NC 3.0 IGO). Cite
Perren et al. 2023, MNRAS 526, 4107.
"""

import csv
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import members as member_lists
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    OPEN,
    PC_PER_KPC,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import UCC
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "star-clusters" / "ucc" / "UCC_cat.csv"
SOURCE = cluster_rows.source(UCC, "ucc", "260615")
ISOCHRONE = "isochrone"


@dataclass
class Ucc(ClusterCatalogue):
    """The clusters that the catalogue does not flag."""

    source: Source = SOURCE
    path: Path = PATH
    members_path: Path = member_lists.UCC_MEMBERS_PATH
    globular_distances: bool = False

    def _read(self) -> list[dict[str, str]]:
        with self.path.open(newline="") as file:
            every = list(csv.DictReader(file))
        kept = [row for row in every if row["bad_oc"] == "n"]
        logger.info(
            "UCC: %d of %d clusters kept; %d flagged as an asterism, a moving"
            " group or an artefact",
            len(kept),
            len(every),
            len(every) - len(kept),
        )
        return kept

    def stage(self) -> Staged:
        found = self._read()
        n = len(found)

        def column(name: str) -> np.ndarray:
            return cluster_rows.numbers([row[name] for row in found])

        ra, dec = column("RA_ICRS"), column("DE_ICRS")
        distance_pc = column("Dist_[kpc]") * PC_PER_KPC
        r50 = column("r_50")
        age = column("Age_[Myr]")
        young = age == 0
        logger.info("UCC: %d ages of 0 Myr are an upper limit", int(young.sum()))
        names = [
            [name.strip() for name in row["Name(s)"].split(";") if name.strip()]
            for row in found
        ]
        classes = [OPEN] * n
        keys = [row["name"] for row in found]
        members = member_lists.ucc(
            (self.source.catalogue, self.source.release), keys, self.members_path
        )
        table = rows.staged(
            self.source,
            {
                "catalogue_id": keys,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": r50 * 60,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": distance_pc,
                "distance_error": column("Dist_STDDEV") * PC_PER_KPC,
                "distance_method": [ISOCHRONE] * n,
                "parallax": column("Plx"),
                "pmra": column("pmRA"),
                "pmdec": column("pmDE"),
                "radial_velocity": column("Rv"),
                "radius_core": column("r_core"),
                "radius_50": cluster_rows.parsec(r50, distance_pc),
                "age": np.where(young, np.nan, age),
                "age_error": np.where(young, np.nan, column("Age_STDDEV")),
                "age_upper": np.where(young, 0.5, np.nan),
                "metallicity": column("FeH_[dex]"),
                "metallicity_error": column("FeH_STDDEV"),
                "extinction": column("Av_[mag]"),
                "extinction_error": column("Av_STDDEV"),
                "mass": column("Mass_[Msun]"),
                "mass_error": column("Mass_STDDEV"),
                "member_count": column("N_membs"),
                "integrated_g_mag": members.integrated_mag(),
            },
            names,
            [given[0] if given else row["name"] for given, row in zip(names, found)],
        )
        return Staged(
            table,
            cluster_rows.astrometry(
                ra,
                dec,
                r50 / 60,
                classes,
                parallax=column("Plx"),
                pmra=column("pmRA"),
                pmdec=column("pmDE"),
            ),
            [None] * n,
            [None] * n,
            (members,),
        )
