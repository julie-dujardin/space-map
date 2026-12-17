"""The nebulae of the NGC and IC, from OpenNGC.

OpenNGC (Verga, release v20260501: `NGC.csv` and `addendum.csv` of the
archive that the galaxy code downloads) gives each object a type, a position
and, for most, its axes in arcmin. The pass reads every row of a nebula type
(CLASSES) of the Milky Way and the Magellanic Clouds. It comes after the
nebula catalogues, so a row joins the nebula that holds one of its names,
else the nebula at its position within its size (`match.py`), and mints only
a nebula that no catalogue before lists. Every row is a pass row, so each
nebula of the NGC and IC holds the id `openngc/<release>/<designation>`. The
designation has one space and no leading zeros, as SIMBAD spells an NGC or
IC number ("NGC 2024", "IC 405"). The addendum's designations ("B 33",
"C 99") take the same form, but SIMBAD does not know them.

The names of a row are its designation, its Messier number, the NGC and IC
numbers that OpenNGC lists as its duplicates (NGC 6533 of NGC 6523), the LBN,
Sharpless, PN G and PK numbers of its identifiers, and its common names. A
star or a cluster among the identifiers (HD, HIP, MWSC) is no name of the
nebula, and neither is a common name of a cluster. SIMBAD files many NGC
names on the cluster in the nebula. The SIMBAD links reach only the nebula
types, so such a name links nothing, and the row's position and type decide.

A cluster with nebulosity (Cl+N) mints nothing. OpenNGC gives the cluster's
point and size (IC 2944: "Position is for Lambda Centauri"), so the row has
no axes. The cluster catalogues hold the cluster. A row that OpenNGC's notes
call a part of another row ("This is part of the Galactic diffuse nebula
NGC 7129" on IC 5134, "IC 2599 is a part of this emission nebula" on
NGC 3324) is a part of that row's nebula. The rows match in three calls:
the other rows, then the clusters, then the parts. So a cluster holds only
a nebula that no other row reaches (the Rosette goes to NGC 2237, not to
NGC 2239, its cluster), and a part never takes its whole's nebula. The pass
is `claiming` (`match.py`): a row whose names or point reach a nebula that
another row holds mints nothing, because a catalogue before lists it, and a
row whose names reach two nebulae joins one of them by position or none. A
part row that reaches no nebula makes that part, as a name of
`ingest.PARTS` (NGC 6974, IC 4703) does.

A row inside the extent of a galaxy of OpenNGC is left out: an H II region
of M 33 or M 101 waits for its host. A row inside the extent of a Magellanic
Cloud (NGC 292, the SMC; ESO 56-115, the LMC) has that Cloud as its host.

Licence: CC BY-SA 4.0, built in part from HyperLEDA (non-commercial). Cite
M. Verga, OpenNGC, https://github.com/mattiaverga/OpenNGC.
"""

import csv
import io
import logging
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.clusters.rows import LMC, SMC
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import (
    DARK,
    HII,
    NEBULA,
    PLANETARY,
    REFLECTION,
    REMNANT,
    CrossId,
)
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.tables import OPENNGC_NEBULAE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "openngc"
RELEASE = "v20260501"
PATH = DIRECTORY / f"OpenNGC-{RELEASE}.tar.gz"
FILES = ("NGC.csv", "addendum.csv")
# OpenNGC's types of a nebula. A cluster with nebulosity (Cl+N) and an
# emission nebula (EmN) are nebulae of unknown kind.
CLASSES = {
    "PN": PLANETARY,
    "HII": HII,
    "SNR": REMNANT,
    "RfN": REFLECTION,
    "DrkN": DARK,
    "EmN": NEBULA,
    "Neb": NEBULA,
    "Cl+N": NEBULA,
}
NEBULA_TYPES = frozenset(CLASSES)
CLUSTER = "Cl+N"
GALAXY_TYPES = frozenset({"G", "GPair", "GTrpl", "GGroup"})
# The galaxies of OpenNGC that are Magellanic Clouds, by common name.
CLOUD_NAMES = {"Small Magellanic Cloud": SMC, "Large Magellanic Cloud": LMC}
# deg. OpenNGC gives positions to 0.01 s and 0.1″.
POSITION_ERROR = 1.0 / 3600
# The identifiers that name a nebula.
_NEBULA_ID = re.compile(r"^(LBN |SH 2-|PN G|PK )")
_DESIGNATION = re.compile(r"^([A-Z]+)0*(\d+)(.*)$")
_CLUSTER = re.compile(r"\bCluster\b")
# A designation that ends the phrase: "part of the NGC 2079 complex" names
# a group, not a row.
_PART_OF = re.compile(r"\b[Pp]art of [^.;]*?\b(NGC|IC) ?(\d+[A-Z]?)\s*(?:[.,;]|$)")
_HAS_PART = re.compile(r"\b(NGC|IC) ?(\d+[A-Z]?) is (?:a |the )?part of this\b")


def _degrees(text: str, hours: bool) -> float:
    parts = [float(p) for p in text.lstrip("+-").split(":")]
    value = rows.sexagesimal(*parts) * (15 if hours else 1)
    return -value if text.startswith("-") else value


def designation(name: str) -> str:
    """An OpenNGC name with one space and no leading zeros: "IC0405" is
    "IC 405"."""
    return _DESIGNATION.sub(r"\1 \2\3", name)


def _names(row: dict[str, str]) -> tuple[list[str], list[str]]:
    """The names of a row, its designation first, and its common names."""
    found = [designation(row["Name"])]
    if row["M"]:
        found.append(f"M {int(row['M'])}")
    for prefix in ("NGC", "IC"):
        found += [f"{prefix} {n.lstrip('0')}" for n in row[prefix].split(",") if n]
    found += [i for i in row["Identifiers"].split(",") if _NEBULA_ID.match(i)]
    common = [n for n in row["Common names"].split(",") if n and not _CLUSTER.search(n)]
    return list(dict.fromkeys(found + common)), common


def _wholes(name: str, row: dict[str, str]) -> dict[str, str]:
    """The part and whole that the notes of a row name, by designation."""
    found = {}
    for notes in (row["NED notes"], row["OpenNGC notes"]):
        if given := _PART_OF.search(notes):
            found[name] = designation(given[1] + given[2])
        if given := _HAS_PART.search(notes):
            found[designation(given[1] + given[2])] = name
    return {part: whole for part, whole in found.items() if part != whole}


class Listed(NamedTuple):
    """An object of OpenNGC."""

    type: str
    # deg.
    ra: float
    dec: float
    # arcmin, NaN where not given.
    major_axis: float
    minor_axis: float
    position_angle: float
    # Its designation first.
    names: list[str]
    # Its common names, among `names`.
    common: list[str]
    # The designation of the object that OpenNGC's notes call it a part of.
    part_of: str | None


def read(path: Path = PATH) -> dict[str, Listed]:
    """The objects of the database files that have a position, by
    designation."""
    found = {}
    wholes: dict[str, str] = {}
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            if Path(member.name).name not in FILES:
                continue
            handle = archive.extractfile(member)
            if handle is None:
                raise ValueError(f"{path}: {member.name} is not a file")
            for row in csv.DictReader(
                io.TextIOWrapper(handle, encoding="utf-8"), delimiter=";"
            ):
                name = designation(row["Name"])
                wholes |= _wholes(name, row)
                if row["RA"] and row["Dec"]:
                    found[name] = Listed(
                        row["Type"],
                        _degrees(row["RA"], True),
                        _degrees(row["Dec"], False),
                        rows.number(row["MajAx"]),
                        rows.number(row["MinAx"]),
                        rows.number(row["PosAng"]),
                        *_names(row),
                        None,
                    )
    return {n: g._replace(part_of=wholes.get(n)) for n, g in found.items()}


def hosts(listed: dict[str, Listed], ra: np.ndarray, dec: np.ndarray) -> list:
    """The host of each position: None for the Milky Way, a Magellanic
    Cloud, or False inside another galaxy of `listed`. A Cloud wins over a
    galaxy behind it."""
    found: list[CrossId | bool | None] = [None] * len(ra)
    for galaxy in listed.values():
        if galaxy.type not in GALAXY_TYPES or not np.isfinite(galaxy.major_axis):
            continue
        apart = sky.separation(ra, dec, galaxy.ra, galaxy.dec) / 3600
        cloud = next((CLOUD_NAMES[n] for n in galaxy.names if n in CLOUD_NAMES), False)
        for at in np.flatnonzero(apart <= galaxy.major_axis / 2 / 60).tolist():
            if cloud or found[at] is None:
                found[at] = cloud
    return found


OPENNGC_SOURCE = rows.source(OPENNGC_NEBULAE, "openngc", RELEASE)


@dataclass
class OpenNgc(NebulaCatalogue):
    source: Source = OPENNGC_SOURCE
    path: Path = PATH
    claiming: bool = True

    def stage(self) -> Staged:
        listed = read(self.path)
        nebulae = [(n, g) for n, g in listed.items() if g.type in CLASSES]
        ra = np.array([g.ra for _, g in nebulae])
        dec = np.array([g.dec for _, g in nebulae])
        found = hosts(listed, ra, dec)
        elsewhere = [n for (n, _), h in zip(nebulae, found, strict=True) if h is False]
        if elsewhere:
            logger.info(
                "OpenNGC: %d nebulae of other galaxies wait for their hosts: %s",
                len(elsewhere),
                ", ".join(elsewhere),
            )
        kept = np.array([h is not False for h in found], bool)
        nebulae = [given for given, k in zip(nebulae, kept.tolist()) if k]
        designations = {name for name, _ in nebulae}
        cluster = np.array([g.type == CLUSTER for _, g in nebulae], bool)
        major = np.array([g.major_axis for _, g in nebulae]) * 60
        minor = np.array([g.minor_axis for _, g in nebulae]) * 60
        minor = np.where(np.isfinite(minor), minor, major)
        angle = np.array([g.position_angle for _, g in nebulae])
        return rows.staged(
            self.source,
            [name for name, _ in nebulae],
            ra[kept],
            dec[kept],
            major / 2 / rows.ARCSEC_PER_DEG,
            POSITION_ERROR,
            [CLASSES[g.type] for _, g in nebulae],
            {
                # It replaces the `mint` that `rows.staged` sets.
                "mint": ~cluster,
                "major_axis": np.where(cluster, np.nan, major),
                "minor_axis": np.where(cluster, np.nan, minor),
                "position_angle": np.where(cluster, np.nan, angle),
            },
            [g.names for _, g in nebulae],
            [h for h in found if h is not False],
            [g.part_of if g.part_of in designations else None for _, g in nebulae],
            [g.common for _, g in nebulae],
        )
