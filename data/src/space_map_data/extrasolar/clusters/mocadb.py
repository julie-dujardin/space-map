"""The associations, moving groups and clusters of MOCAdb, snapshot 20260106.

`summary_tables.zip` holds the summary of each association
(`summary_all_association.csv.gz`): its names, its members' mean position,
distance, proper motion and radial velocity, their spreads, and its
literature age and [Fe/H] with errors. An age that the summary prints as a
range (`age_string_myr` "1-10") or a limit ("< 2") is that range or limit,
with no age. `moca_tables.zip` holds the association table
(`moca_associations.csv.gz`) with its physical nature and its SIMBAD
identifier. Only the confirmed ones (`is_real` = 1) of the natures in
NATURES are kept, so star-forming regions, coronae, streams and clouds are
left out. The key is MOCAdb's association id. `radius_50` is the radius
that holds half the members of a round Gaussian with the spread on the sky,
at the distance.

A child of a kept open or globular cluster (`all_children`), such as Oh 0
of the Pleiades, is a part of it and is left out. A name that cites a Hunt
& Reffert 2023 cluster ID claims that cluster.

Some names of MOCAdb cite their paper ("Cluster 1 from Prisinzano et al.
2022"). Such a row shows the name that its paper gives (`own_name`): the
Hunt & Reffert name of the cited cluster, the name of a SigMA cluster in
Ratzenböck et al. 2023, else another name of the row that cites nothing,
else the paper's designation. The row's bibcode in MOCAdb keeps the
citation.

The distance is the centre of the BANYAN Σ model of the members
(`calculation_method` `banyan_model`; Gagné et al. 2026, Sect. 5.3). MOCAdb
gives no error for it, so it takes the typical error of that method
(KINEMATIC_MODEL_ERROR). The model is made for young nearby groups, so a row
of a globular cluster has no distance and no size in pc. The mean motion has
no error.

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
# MOCAdb's name of a SigMA cluster of Ratzenböck et al. 2023 (A&A 677, A59).
RATZENBOECK_SUBREGION = re.compile(
    r"^Sco-Cen subregion (\d+) from Ratzenboeck et al\. 2023$"
)
# The names of the SigMA clusters by their number (Ratzenböck et al. 2023,
# Table 3). MOCAdb's other names give 23 of its 34.
RATZENBOECK_2023 = dict(
    enumerate(
        (
            "ρ Oph/L1688",
            "ν Sco",
            "δ Sco",
            "β Sco",
            "σ Sco",
            "Antares",
            "ρ Sco",
            "Scorpio-Body",
            "US-foreground",
            "V1062-Sco",
            "μ Sco",
            "Libra-South",
            "Lupus 1-4",
            "η Lup",
            "φ Lup",
            "Norma-North",
            "e Lup",
            "UPK 606",
            "ρ Lup",
            "ν Cen",
            "σ Cen",
            "Acrux",
            "Musca-foreground",
            "ε Cham",
            "η Cham",
            "B59",
            "Pipe-North",
            "θ Oph",
            "CrA-Main",
            "CrA-North",
            "Scorpio-Sting",
            "Centaurus-Far",
            "Chamaeleon-1",
            "Chamaeleon-2",
            "L134/L183",
            "Oph-Southeast",
            "Oph-NorthFar",
        ),
        start=1,
    )
)
# Other MOCAdb names that cite their paper, and the paper's designation. A
# paper with no designation in SIMBAD takes one in the IAU format, the
# initials of its first three authors and its year: Prisinzano, Damiani,
# Sciortino 2022 (A&A 664, A175); Liu, Fang, Tian 2021 (ApJS 254, 20).
# Kerr et al. 2021 and 2022 (SPYGLASS I, II) name their subgroups.
CITED = (
    (re.compile(r"^Cluster (\d+) from Prisinzano et al\. 2022$"), "[PDS2022] {}"),
    (re.compile(r"^Taurus Moving Group Jiaming Liu (\d+)$"), "[LFT2021] {}"),
    (re.compile(r"^(.+) from SPYGLASS I{1,2}$"), "{}"),
)
# A citation in a name that no pattern above reads.
_CITATION = re.compile(r"\bet al\b|\bfrom SPYGLASS\b|\(\d{4}\)")
# An age that MOCAdb prints as a range ("1-10", "~500-600") or a limit
# ("< 2"), in Myr. Its numeric columns hold a range as a value with errors.
_NUMBER = r"(\d+(?:\.\d+)?)"
_AGE_RANGE = re.compile(rf"^~?\s*{_NUMBER}\s*-\s*{_NUMBER}$")
_AGE_LIMIT = re.compile(rf"^([<>])\s*{_NUMBER}$")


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


def _cites(name: str) -> bool:
    return bool(
        HUNT_REFFERT_ID.match(name)
        or RATZENBOECK_SUBREGION.match(name)
        or _CITATION.search(name)
        or any(pattern.match(name) for pattern, _ in CITED)
    )


def printed_bounds(printed: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """The lower and upper bound in Myr of each age that MOCAdb prints as a
    range or a limit, NaN for any other."""
    lower, upper = np.full(len(printed), np.nan), np.full(len(printed), np.nan)
    for at, text in enumerate(printed):
        if found := _AGE_RANGE.match(text.strip()):
            lower[at], upper[at] = float(found[1]), float(found[2])
        elif found := _AGE_LIMIT.match(text.strip()):
            (lower if found[1] == ">" else upper)[at] = float(found[2])
    return lower, upper


def own_name(name: str, others: list[str], hunt_reffert_names: dict[int, str]) -> str:
    """The name to show of a row named `name`, with its `others` names."""
    if (found := HUNT_REFFERT_ID.match(name)) and (
        cited := hunt_reffert_names.get(int(found[1]))
    ):
        return cited.replace("_", " ")
    if (found := RATZENBOECK_SUBREGION.match(name)) and (
        sigma := RATZENBOECK_2023.get(int(found[1]))
    ):
        return sigma
    for pattern, designation in CITED:
        if found := pattern.match(name):
            plain = [other for other in others if not _cites(other)]
            return plain[0] if plain else designation.format(*found.groups())
    return name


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
        plain = [_KIND_SUFFIX.sub("", row["name"]) for row in found]
        names, claims, shown = [], [], []
        for row, simbad_id, first in zip(found, simbad, plain):
            given = _names(row) + ([simbad_id] if simbad_id else [])
            shown.append(own_name(first, given, hunt_reffert_names))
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
        renamed = sum(a != b for a, b in zip(plain, shown))
        citing = [name for name in shown if _cites(name)]
        logger.info("MOCAdb: %d names that cite their paper are replaced", renamed)
        if citing:
            logger.warning(
                "MOCAdb: %d names still cite their paper, e.g. %s",
                len(citing),
                citing[:5],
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
        lower, upper = printed_bounds([row["age_string_myr"] for row in found])
        bounded = ~(np.isnan(lower) & np.isnan(upper))
        logger.info(
            "MOCAdb: %d ages printed as a range, %d as a limit",
            int((np.isfinite(lower) & np.isfinite(upper)).sum()),
            int((np.isfinite(lower) ^ np.isfinite(upper)).sum()),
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
                "age": np.where(bounded, np.nan, column("age_myr")),
                "age_error": np.where(
                    bounded,
                    np.nan,
                    np.where(np.isnan(age_error), column("age_myr_unc"), age_error),
                ),
                "age_lower": lower,
                "age_upper": upper,
                "metallicity": column("feh"),
                "metallicity_error": np.abs(column("feh_unc")),
            },
            names,
            shown,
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
