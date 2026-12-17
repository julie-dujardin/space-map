"""The star clusters and associations of the Magellanic Clouds (Bica et al.).

Bica et al. 2008 (MNRAS 389, 678) catalogue the extended objects of the
LMC, the SMC and the Magellanic Bridge. Table 3 holds the star clusters,
table 4 the associations, table 5 the emission nebulae and table 6 the HI
shells. Bica et al. 2020 (AJ 159, 82) update the SMC and the Bridge: their
table 2 holds the clusters, associations and nebulae of both, with the most
reliable age and [M/H] of the literature; an age that it flags as a limit
is a lower or upper bound with no age. Their table 4 lists the faint
clusters and dwarf galaxies that may belong to the Magellanic System.

Both are fixed-width tables. A row gives its names (in time order, joined by
commas; a list that ends in a comma goes on in the comments, after a `&` if
the comments hold one), its J2000 position, its type, and its major and
minor axes in arcmin. A row's key is its first name. Two rows of 2020 share
their first name (BMS258, WG17), so a name that two rows hold takes the
row's place in its file as well. The types say what an object is. A cluster
(C), a cluster like an association (CA), a cluster with emission (CN) and a
cluster freed from its nebula (DCN) are star clusters. An association (A,
AC, AN, DAN) is a stellar association. The nebulae (NA, NC, EN, DNC, DNA)
are the rows of the nebula pass (`nebulae/bica.py`). A supernova remnant, an
HI shell, a cluster candidate (CC) and a tidal dwarf galaxy (TDG) are left
out. So table 6 of 2008 and table 4 of 2020 are not read. The possible
members of table 4 are confirmed galaxies or unconfirmed clusters of the
Local Volume Database.

2020 supersedes 2008 for the SMC and the Bridge, and types some objects
again (a cluster of 2008 can be a nebula of 2020). So a 2008 row that shares
a name with a 2020 row of a type that a pass reads is left out, and gives
that row the names that no 2020 row holds (2008's IDK2w is 2020's ICA45, a
part of IDK2). A 2008 row that shares names with two 2020 rows gives none,
nor does a name that two 2008 rows give to two 2020 rows. Names compare
without case, spaces and hyphens (2008's AM-3 and H-A8 are 2020's AM 3 and
HA-8). Both tables write some DEM S names without the S (DEM66): 2008's are
in the SMC too, and 2020 holds no LMC object.

The host of a 2020 row is the SMC: the catalogue holds the SMC and the
Bridge, which the SMC lost. A 2008 row takes the Cloud whose centre is
nearer on the sky. No row gives a distance: the host gives it.

Licence: none stated. The makers are in Brazil, outside the EU, the UK and
Russia.
"""

import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.match import CrossId
from space_map_data.extrasolar.clusters.rows import (
    ASSOCIATION,
    LMC,
    SMC,
    STAR_CLUSTER,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import BICA_2008, BICA_2020
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "star-clusters"
SOURCE_2008 = cluster_rows.source(BICA_2008, "bica", "2008")
SOURCE_2020 = cluster_rows.source(BICA_2020, "bica", "2020")
CLASSES = {
    **dict.fromkeys(("C", "CA", "CN", "DCN"), STAR_CLUSTER),
    **dict.fromkeys(("A", "AC", "AN", "DAN"), ASSOCIATION),
}
# The types of the nebula pass (`nebulae/bica.py`).
NEBULAE = ("NA", "NC", "EN", "DNC", "DNA")
PASS_TYPES = frozenset((*CLASSES, *NEBULAE))
PATH_2020 = DIRECTORY / "bica-2020" / "table2.dat"
# The 2008 tables of the clusters, the associations and the nebulae.
PATHS_2008 = tuple(DIRECTORY / "bica-2008" / f"table{n}.dat" for n in (3, 4, 5))
# deg, the centres of the Clouds in the Local Volume Database.
CENTRES: dict[CrossId, tuple[float, float]] = {
    LMC: (78.76, -69.19),
    SMC: (16.25, -72.42),
}
MYR = 1e6
# A name and the number after it, as in "NGC1466" or "KMHK1".
_SPACED = re.compile(r"^([A-Za-z]+)(\d+[A-Za-z]?)$")
_DIGIT = re.compile(r"\d")
_LETTER = re.compile(r"[A-Za-z]")
_BARE_DEM = re.compile(r"^DEM(?=\d)")


class Layout(NamedTuple):
    """The byte spans of a table's fields, as `str` slices."""

    names: slice
    ra: tuple[slice, slice, slice]
    sign: slice
    dec: tuple[slice, slice, slice]
    type: slice
    major: slice
    minor: slice
    position_angle: slice | None
    comments: slice


LAYOUT_2008 = Layout(
    slice(0, 32),
    (slice(32, 34), slice(35, 37), slice(38, 40)),
    slice(42, 43),
    (slice(43, 45), slice(46, 48), slice(49, 51)),
    slice(52, 55),
    slice(56, 62),
    slice(63, 68),
    slice(69, 72),
    slice(73, 120),
)
LAYOUT_2020 = Layout(
    slice(0, 39),
    (slice(40, 42), slice(43, 45), slice(46, 50)),
    slice(51, 52),
    (slice(52, 54), slice(55, 57), slice(58, 60)),
    slice(61, 64),
    slice(65, 71),
    slice(72, 77),
    None,
    slice(124, 173),
)
LIMIT_2020, LOG_AGE_2020, METALLICITY_2020 = slice(80, 81), slice(81, 86), slice(87, 92)


def number(text: str) -> float:
    text = text.strip()
    return float(text) if text and text != "-" else np.nan


def sexagesimal(line: str, parts: tuple[slice, slice, slice]) -> float:
    whole, minutes, seconds = (number(line[part]) for part in parts)
    return whole + minutes / 60 + seconds / 3600


def names_of(line: str, layout: Layout) -> list[str]:
    """The names of a row. A list that ends in a comma goes on in the
    comments: after their `&`, else in their first word."""
    given = line[layout.names].strip()
    found = [name.strip() for name in given.split(",") if name.strip()]
    if given.endswith(","):
        comments = line[layout.comments].strip()
        if "&" in comments:
            rest = comments.split("&", 1)[1].strip()
        else:
            rest = comments.split(" ", 1)[0]
        found += [n for n in re.split(r"[,\s]+", rest) if _DIGIT.search(n)]
    # A bare number lost its acronym (" 2" of L 2 in 2020).
    kept = [name for name in found if _LETTER.search(name)]
    if len(kept) < len(found):
        logger.debug("Bica: %s: a name with no acronym is left out", given)
    return kept


def spaced(name: str) -> str:
    """A name with a space before its number: "NGC1466" is "NGC 1466"."""
    return _SPACED.sub(r"\1 \2", name)


def nearer_cloud(ra: np.ndarray, dec: np.ndarray) -> list[CrossId]:
    """The Cloud whose centre is nearer each position on the sky."""
    (lmc_ra, lmc_dec), (smc_ra, smc_dec) = CENTRES[LMC], CENTRES[SMC]
    lmc = sky.separation(ra, dec, lmc_ra, lmc_dec)
    smc = sky.separation(ra, dec, smc_ra, smc_dec)
    return [LMC if near else SMC for near in (lmc <= smc).tolist()]


class Entries(NamedTuple):
    """The kept rows of a table, field by field."""

    names: list[list[str]]
    classes: list[str]
    ra: np.ndarray
    dec: np.ndarray
    major: np.ndarray
    minor: np.ndarray
    position_angle: np.ndarray
    lines: list[str]
    keys: list[str]


def _spelled(name: str) -> str:
    return _BARE_DEM.sub("DEMS", "".join(name.split()).upper().replace("-", ""))


# A row of a table: its file and line, the line, its names.
type Numbered = list[tuple[str, str, list[str]]]


def _numbered(paths: Sequence[Path], layout: Layout) -> Numbered:
    return [
        (f"{path.name}:{number}", line, names_of(line, layout))
        for path in paths
        for number, line in enumerate(
            path.read_text(encoding="latin-1").splitlines(), 1
        )
        if line.strip()
    ]


def _holders(numbered: Numbered, layout: Layout) -> dict[str, set[str]]:
    """The places of the rows of a type that a pass reads, by spelled name."""
    found: dict[str, set[str]] = {}
    for place, line, names in numbered:
        if line[layout.type].strip() in PASS_TYPES:
            for name in names:
                found.setdefault(_spelled(name), set()).add(place)
    return found


def _superseded_names(
    numbered: Numbered, older: Sequence[Path]
) -> dict[str, list[str]]:
    """The names that the rows of the 2008 tables `older` give the 2020 rows
    `numbered`, by place (module text)."""
    holders = _holders(numbered, LAYOUT_2020)
    given: dict[str, dict[str, str]] = {}
    for _, line, names in _numbered(older, LAYOUT_2008):
        if line[LAYOUT_2008.type].strip() not in PASS_TYPES:
            continue
        places = {p for name in names for p in holders.get(_spelled(name), ())}
        if len(places) == 1:
            for name in names:
                if _spelled(name) not in holders:
                    given.setdefault(_spelled(name), {}).setdefault(*places, name)
    found: dict[str, list[str]] = {}
    for by_place in given.values():
        if len(by_place) == 1:
            ((place, name),) = by_place.items()
            found.setdefault(place, []).append(name)
    return found


def read(
    paths: Sequence[Path],
    layout: Layout,
    classes: Mapping[str, str] = CLASSES,
    updated_by: Path | None = None,
    supersedes: Sequence[Path] = (),
) -> Entries:
    """The rows of tables whose type is a key of `classes`, with the class
    that it maps to. A row's key is its first name. Where two rows of the
    types that the passes read share a first name, the key adds the row's
    file and line. So the passes of other types over the same tables give
    other keys. A row that shares a name with a row of the 2020 table
    `updated_by` is left out; a 2020 row takes the names that the rows of
    the 2008 tables `supersedes` give it (module text)."""
    numbered = _numbered(paths, layout)
    if supersedes:
        given = _superseded_names(numbered, supersedes)
        numbered = [(p, line, [*n, *given.get(p, ())]) for p, line, n in numbered]
        logger.info(
            "%s: %d names of the Bica 2008 rows that it supersedes",
            ", ".join(path.name for path in paths),
            sum(len(names) for names in given.values()),
        )
    firsts = Counter(
        names[0]
        for _, line, names in numbered
        if names and line[layout.type].strip() in PASS_TYPES
    )
    kept = [row for row in numbered if row[1][layout.type].strip() in classes]
    if updated_by is not None:
        held = _holders(_numbered([updated_by], LAYOUT_2020), LAYOUT_2020).keys()
        before = len(kept)
        kept = [row for row in kept if not held & {_spelled(n) for n in row[2]}]
        logger.info(
            "%s: %d rows are left to Bica 2020",
            ", ".join(path.name for path in paths),
            before - len(kept),
        )
    dropped = Counter(
        line[layout.type].strip()
        for _, line, _ in numbered
        if line[layout.type].strip() not in classes
    )
    if dropped:
        logger.info(
            "%s: %d of %d rows are of other types: %s",
            ", ".join(path.name for path in paths),
            sum(dropped.values()),
            len(numbered),
            dict(dropped.most_common()),
        )
    lines = [line for _, line, _ in kept]
    names = [given for _, _, given in kept]
    keys = [
        f"{given[0]} ({place})" if firsts[given[0]] > 1 else given[0]
        for place, _, given in kept
    ]
    sign = np.array([-1.0 if line[layout.sign] == "-" else 1.0 for line in lines])

    def field(part: slice | None) -> np.ndarray:
        if part is None:
            return np.full(len(lines), np.nan)
        return np.array([number(line[part]) for line in lines])

    return Entries(
        names,
        [classes[line[layout.type].strip()] for line in lines],
        np.array([15 * sexagesimal(line, layout.ra) for line in lines]),
        sign * np.array([sexagesimal(line, layout.dec) for line in lines]),
        field(layout.major),
        field(layout.minor),
        field(layout.position_angle),
        lines,
        keys,
    )


def stage_entries(
    source: Source,
    entries: Entries,
    hosts: Sequence[CrossId],
    extra: dict[str, np.ndarray] | None = None,
) -> Staged:
    """The staged rows of a table."""
    given: list[CrossId | None] = list(hosts)
    n = len(entries.names)
    radius = entries.major / 2 / 60
    table = rows.staged(
        source,
        {
            "catalogue_id": entries.keys,
            "mint": np.ones(n, bool),
            "match_ra": entries.ra,
            "match_dec": entries.dec,
            "match_size": radius * 3600,
            "class": entries.classes,
            "ra": entries.ra,
            "dec": entries.dec,
            "diameter": entries.major,
            "axis_ratio": entries.minor / entries.major,
            "position_angle": entries.position_angle,
            **(extra or {}),
        },
        entries.names,
        [spaced(names[0]) for names in entries.names],
    )
    return Staged(
        table,
        cluster_rows.astrometry(
            entries.ra, entries.dec, radius, entries.classes, hosts=given
        ),
        [None] * n,
        given,
    )


@dataclass
class Bica2020(ClusterCatalogue):
    """The clusters and associations of the SMC and the Magellanic Bridge."""

    source: Source = SOURCE_2020
    path: Path = PATH_2020
    supersedes: Sequence[Path] = PATHS_2008

    def stage(self) -> Staged:
        entries = read([self.path], LAYOUT_2020, supersedes=self.supersedes)
        log_age = np.array([number(line[LOG_AGE_2020]) for line in entries.lines])
        age, lower, upper = cluster_rows.limits(
            [line[LIMIT_2020] for line in entries.lines], 10**log_age / MYR
        )
        logger.info(
            "Bica 2020: %d ages given as a lower limit, %d as an upper limit",
            int(np.isfinite(lower).sum()),
            int(np.isfinite(upper).sum()),
        )
        metallicity = [number(line[METALLICITY_2020]) for line in entries.lines]
        return stage_entries(
            self.source,
            entries,
            [SMC] * len(entries.names),
            {
                "age": age,
                "age_lower": lower,
                "age_upper": upper,
                "metallicity": np.array(metallicity),
            },
        )


@dataclass
class Bica2008(ClusterCatalogue):
    """The clusters and associations of the LMC, the SMC and the Bridge,
    less those of `updated_by`."""

    source: Source = SOURCE_2008
    directory: Path = DIRECTORY / "bica-2008"
    updated_by: Path | None = PATH_2020

    def stage(self) -> Staged:
        paths = [self.directory / name for name in ("table3.dat", "table4.dat")]
        entries = read(paths, LAYOUT_2008, updated_by=self.updated_by)
        hosts = nearer_cloud(entries.ra, entries.dec)
        logger.info(
            "Bica 2008: %d rows nearer the LMC, %d nearer the SMC",
            hosts.count(LMC),
            hosts.count(SMC),
        )
        return stage_entries(self.source, entries, hosts)
