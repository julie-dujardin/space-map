"""The globular clusters of the Local Volume Database.

`comb_all.csv` holds the database's tables of globular clusters beside its
galaxies. A row is a cluster when `confirmed_star_cluster` is 1. Its
`gc_mw_new` table holds the Milky Way clusters found after Baumgardt's list,
its `gc_dwarf_hosted` table the clusters of other galaxies: the Magellanic
Clouds, Fornax, the satellites of M 31 and dwarfs out to 10 Mpc. This reader
takes every confirmed cluster whose host is the Milky Way or a confirmed
galaxy of the database. The galaxy pass mints those hosts.

A row gives its position, its distance modulus with errors and the method
of its reference (`lvdb.method_of`), its half-light radius in arcmin, its
proper motion and systemic velocity with errors, its [Fe/H], its V and its
age in Gyr. Its `host` is the Milky Way or the key of a galaxy of the
database. Keys are those of the galaxies' catalogue.

The database calls every cluster of another galaxy a globular cluster. A
cluster younger than YOUNG_GYR is a `star cluster` here, so that a specific
class of another catalogue wins (Lindsay 114 of the SMC is 40 Myr old).

Licence: CC0. Cite Pace 2025 (OJAp 8, 142) and link the repository.
"""

import csv
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    STAR_CLUSTER,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import lvdb, rows
from space_map_data.extrasolar.tables import LVDB_CLUSTERS

logger = logging.getLogger(__name__)

SOURCE = cluster_rows.source(LVDB_CLUSTERS, lvdb.SOURCE.catalogue, lvdb.SOURCE.release)
MYR_PER_GYR = 1000.0
# Gyr. A cluster younger than this is no globular cluster.
YOUNG_GYR = 2.0


def parsecs(modulus: np.ndarray) -> np.ndarray:
    return 10 ** (np.asarray(modulus, float) / 5 + 1)


@dataclass
class LvdbClusters(ClusterCatalogue):
    """The confirmed globular clusters of the Milky Way and other galaxies."""

    source: Source = SOURCE
    path: Path = lvdb.PATH

    def _read(self) -> list[dict[str, str]]:
        with self.path.open(newline="") as file:
            every = list(csv.DictReader(file))
        hosts = {row["key"] for row in every if row["confirmed_galaxy"] == "1"} | {
            lvdb.MILKY_WAY_KEY
        }
        clusters = [
            row
            for row in every
            if row["table"].startswith("gc_") and row["confirmed_star_cluster"] == "1"
        ]
        kept = [row for row in clusters if row["host"] in hosts]
        for row in clusters:
            if row["host"] not in hosts:
                logger.warning(
                    "LVDB: cluster %s left out, its host %s is no confirmed galaxy",
                    row["key"],
                    row["host"],
                )
        logger.info(
            "LVDB: %d of %d confirmed clusters, %d of the Milky Way",
            len(kept),
            len(clusters),
            sum(row["host"] == lvdb.MILKY_WAY_KEY for row in kept),
        )
        return kept

    def stage(self) -> Staged:
        found = self._read()
        n = len(found)

        def column(name: str) -> np.ndarray:
            return cluster_rows.numbers([row[name] for row in found])

        ra, dec = column("ra"), column("dec")
        modulus = column("distance_modulus")
        modulus_error = rows.modulus_error(
            column("distance_modulus_em"), column("distance_modulus_ep")
        )
        distance_pc = parsecs(modulus)
        methods = [
            lvdb.method_of(row["distance_measurement_method"], row["ref_distance"])
            for row in found
        ]
        half_light = column("rhalf")
        pmra_error = rows.modulus_error(column("pmra_em"), column("pmra_ep"))
        pmdec_error = rows.modulus_error(column("pmdec_em"), column("pmdec_ep"))
        age = column("age")
        classes = [STAR_CLUSTER if a < YOUNG_GYR else GLOBULAR for a in age]
        logger.info(
            "LVDB: %d clusters younger than %g Gyr are star clusters",
            classes.count(STAR_CLUSTER),
            YOUNG_GYR,
        )
        names = [row["name"] for row in found]
        table = rows.staged(
            self.source,
            {
                "catalogue_id": [row["key"] for row in found],
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": half_light * 60,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": distance_pc,
                "distance_error": distance_pc * np.log(10) / 5 * modulus_error,
                "distance_method": methods,
                "pmra": column("pmra"),
                "pmra_error": pmra_error,
                "pmdec": column("pmdec"),
                "pmdec_error": pmdec_error,
                "radial_velocity": column("vlos_systemic"),
                "radial_velocity_error": rows.modulus_error(
                    column("vlos_systemic_em"), column("vlos_systemic_ep")
                ),
                "radius_half_light": cluster_rows.parsec(half_light, distance_pc),
                "age": age * MYR_PER_GYR,
                "age_error": rows.modulus_error(column("age_em"), column("age_ep"))
                * MYR_PER_GYR,
                "metallicity": column("metallicity"),
                "metallicity_error": rows.modulus_error(
                    column("metallicity_em"), column("metallicity_ep")
                ),
                "integrated_v_mag": column("apparent_magnitude_v"),
            },
            [[name] for name in names],
            names,
        )
        own = (self.source.catalogue, self.source.release)
        hosts = [
            None if row["host"] == lvdb.MILKY_WAY_KEY else (*own, row["host"])
            for row in found
        ]
        return Staged(
            table,
            cluster_rows.astrometry(
                ra,
                dec,
                half_light / 60,
                classes,
                hosts=hosts,
                pmra=column("pmra"),
                pmra_error=pmra_error,
                pmdec=column("pmdec"),
                pmdec_error=pmdec_error,
            ),
            [None] * n,
            hosts,
        )
