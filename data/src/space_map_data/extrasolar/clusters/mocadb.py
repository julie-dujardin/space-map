"""The associations, moving groups and clusters of MOCAdb, snapshot 20260106.

`summary_tables.zip` holds the summary of each association
(`summary_all_association.csv.gz`): its names, its members' mean position,
distance, proper motion and radial velocity, their spreads, and its
literature age and [Fe/H] with errors. `moca_tables.zip` holds the
association table (`moca_associations.csv.gz`) with its physical nature and
its SIMBAD identifier. Only the confirmed ones (`is_real` = 1) of the
natures in NATURES are kept, so star-forming regions, coronae, streams and
clouds are left out. The key is MOCAdb's association id. `radius_50` is the
radius that holds half the members of a round Gaussian with the spread on
the sky, at the distance.

A child of a kept open or globular cluster (`all_children`), such as Oh 0
of the Pleiades, is a part of it and is left out. A name that cites a Hunt
& Reffert 2023 cluster ID claims that cluster. The distance is the centre of
the BANYAN Σ model of the members (`calculation_method` `banyan_model`;
Gagné et al. 2026, Sect. 5.3). MOCAdb gives no error for it, so it takes the
typical error of that method (KINEMATIC_MODEL_ERROR). The model is made for
young nearby groups, so a row of a globular cluster has no distance and no
size in pc. The mean motion has no error.

Licence: CC BY 4.0; the snapshot holds Gaia DR3 values (CC BY-NC 3.0 IGO).
Cite Gagné et al. 2026, arXiv:2602.15695.
"""

import csv
import gzip
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import hunt_reffert
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    ASSOCIATION,
    GLOBULAR,
    HALF_RADIUS_SIGMA,
    MOVING_GROUP,
    OB_ASSOCIATION,
    OPEN,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.sources.distances import HUNT_REFFERT_DIR
from space_map_data.extrasolar.tables import MOCADB
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "star-clusters" / "mocadb"
SUMMARY = ("summary_tables.zip", "summary_all_association.csv.gz")
ASSOCIATIONS = ("moca_tables.zip", "moca_associations.csv.gz")
SOURCE = cluster_rows.source(MOCADB, "mocadb", "20260106")
NATURES = {
    "open cluster": OPEN,
    "globular cluster": GLOBULAR,
    "moving group": MOVING_GROUP,
    "OB association": OB_ASSOCIATION,
    "association": ASSOCIATION,
}
CONFIRMED = "1"
KINEMATIC_MODEL = "kinematic-model"
# The typical fractional error of a MOCAdb model distance. No paper states
# it. It is the 68th percentile of |d − d_HR| / d_HR over the 6,160 clusters
# that MOCAdb and Hunt & Reffert 2024 share (median 5.9%, 95th percentile
# 28%). The Hunt & Reffert errors are much smaller.
KINEMATIC_MODEL_ERROR = 0.08
# MOCAdb's way to cite a Hunt & Reffert cluster.
HUNT_REFFERT_ID = re.compile(r"^Hunt and Reffert \(2023\) open cluster ID (\d+)$")
# The kind that MOCAdb appends to a name: "Melotte 22 open cluster".
_KIND_SUFFIX = re.compile(
    r"\s+(open cluster|globular cluster|moving group|OB association|association)$"
)


def _table(directory: Path, archive: str, member: str) -> list[dict[str, str]]:
    # The summary's list of other names outgrows csv's default field size.
    csv.field_size_limit(1 << 30)
    with (
        zipfile.ZipFile(directory / archive) as zipped,
        zipped.open(member) as raw,
        gzip.open(raw, "rt", encoding="utf-8", newline="") as text,
    ):
        return list(csv.DictReader(text))


def _names(row: dict[str, str]) -> list[str]:
    given = [row["name"], *row["other_names"].split(",")]
    return list(
        dict.fromkeys(
            _KIND_SUFFIX.sub("", name.strip())
            for name in given
            if name.strip() not in ("", "NULL")
        )
    )


@dataclass
class Mocadb(ClusterCatalogue):
    """The confirmed clusters, associations and moving groups."""

    source: Source = SOURCE
    directory: Path = DIRECTORY
    hunt_reffert: Path = HUNT_REFFERT_DIR
    globular_distances: bool = False

    def _read(self) -> tuple[list[dict[str, str]], list[str], list[str | None]]:
        """The kept summary rows, their classes and SIMBAD identifiers."""
        nature = {
            row["moca_aid"]: (row["physical_nature"], row["simbad_id"])
            for row in _table(self.directory, *ASSOCIATIONS)
        }
        every = _table(self.directory, *SUMMARY)
        confirmed = [row for row in every if row["is_real"] == CONFIRMED]
        known = [
            row for row in confirmed if nature.get(row["moca_aid"], ("",))[0] in NATURES
        ]
        left = sorted(
            {nature.get(row["moca_aid"], ("none",))[0] for row in confirmed}
            - set(NATURES)
        )
        clusters = {
            row["moca_aid"]
            for row in known
            if NATURES[nature[row["moca_aid"]][0]] in (OPEN, GLOBULAR)
        }
        parts = {
            child
            for row in known
            if row["moca_aid"] in clusters
            for child in row["all_children"].split(",")
        }
        kept = [row for row in known if row["moca_aid"] not in parts]
        logger.info(
            "MOCAdb: %d of %d associations kept, %d confirmed; natures left out:"
            " %s; %d are parts of a kept cluster",
            len(kept),
            len(every),
            len(confirmed),
            left,
            len(known) - len(kept),
        )
        classes = [NATURES[nature[row["moca_aid"]][0]] for row in kept]
        simbad = [nature[row["moca_aid"]][1] for row in kept]
        return kept, classes, [None if s in ("", "NULL") else s for s in simbad]

    def stage(self) -> Staged:
        found, classes, simbad = self._read()
        n = len(found)

        def column(name: str) -> np.ndarray:
            return cluster_rows.numbers([row[name] for row in found])

        hunt_reffert_names = hunt_reffert.names_by_id(self.hunt_reffert)
        names, claims = [], []
        for row, simbad_id in zip(found, simbad):
            given = _names(row) + ([simbad_id] if simbad_id else [])
            cited = {int(m[1]) for name in given if (m := HUNT_REFFERT_ID.match(name))}
            names.append([name for name in given if not HUNT_REFFERT_ID.match(name)])
            target = hunt_reffert_names.get(cited.pop()) if len(cited) == 1 else None
            claims.append(
                None
                if target is None
                else (
                    hunt_reffert.SOURCE.catalogue,
                    hunt_reffert.SOURCE.release,
                    target,
                )
            )
        ra, dec = column("avg_ra"), column("avg_dec")
        spread = np.hypot(
            column("ra_stddev_deg") * np.cos(np.radians(dec)),
            column("dec_stddev_deg"),
        )
        radius = HALF_RADIUS_SIGMA * spread / np.sqrt(2)
        age_error = rows.modulus_error(
            column("age_myr_unc_neg"), column("age_myr_unc_pos")
        )
        table = rows.staged(
            self.source,
            {
                "catalogue_id": [row["moca_aid"] for row in found],
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": radius * 3600,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": column("avg_dist"),
                "distance_error": KINEMATIC_MODEL_ERROR * column("avg_dist"),
                "distance_method": [KINEMATIC_MODEL] * n,
                "pmra": column("avg_pmra"),
                "pmdec": column("avg_pmdec"),
                "radial_velocity": column("avg_rv"),
                "radius_50": cluster_rows.parsec(radius * 60, column("avg_dist")),
                "age": column("age_myr"),
                "age_error": np.where(
                    np.isnan(age_error), column("age_myr_unc"), age_error
                ),
                "metallicity": column("feh"),
                "metallicity_error": np.abs(column("feh_unc")),
            },
            names,
            [_KIND_SUFFIX.sub("", row["name"]) for row in found],
        )
        return Staged(
            table,
            cluster_rows.astrometry(
                ra,
                dec,
                radius,
                classes,
                pmra=column("avg_pmra"),
                pmdec=column("avg_pmdec"),
            ),
            claims,
            [None] * n,
        )
