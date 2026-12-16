"""Cosmicflows-4 (Tully et al. 2023) as a source of galaxies and of groups.

Table 2 gives each galaxy's PGC number, its group (the PGC number of the
group's dominant galaxy, 1PGC), its CMB-frame velocity and its distance
modulus from all methods, with the modulus of each method. Table 4 gives each
group's distance modulus from its members, its CMB-frame velocity and its
centre. Each galaxy claims its PGC number. A group is keyed by its 1PGC, which
Kourkchi & Tully 2017 and Tully 2015 share (`groups.Membership`). Table 4
gives a row for each group that mints. A galaxy far from where HECATE and
SIMBAD put its PGC number mints nothing (`places`).

Licence: none stated. The Extragalactic Distance Database asks for a
citation: Tully et al. 2023, ApJ 944, 94.
"""

import gzip
import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, PGC, Idents
from space_map_data.extrasolar.galaxies.sources import groups, rows
from space_map_data.extrasolar.galaxies.sources.groups import GROUP_KEY, Listing
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.galaxies.tree import CMB, Parents
from space_map_data.extrasolar.match import GALAXY_KIND, GROUP_KIND
from space_map_data.extrasolar.tables import (
    COSMICFLOWS_4,
    COSMICFLOWS_4_GROUPS,
    CROSS_ID,
    GALAXY_GROUP_TABLE,
    REDSHIFT_TABLE,
)
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "cosmicflows-4"
NAME = "Cosmicflows-4"
SOURCE = Source(
    name=COSMICFLOWS_4,
    catalogue="cosmicflows-4",
    release="pgc",
    home=REDSHIFT_TABLE,
    matcher=rows.MATCHER,
    kind=GALAXY_KIND,
)
GROUPS = Source(
    name=COSMICFLOWS_4_GROUPS,
    catalogue=GROUP_KEY[0],
    release=GROUP_KEY[1],
    home=GALAXY_GROUP_TABLE,
    kind=GROUP_KIND,
)
# The bytes (1-based, inclusive) of each method's modulus and error in
# table 2, and the method's name.
METHOD_BYTES = (
    (distance.SN_IA, (42, 47), (49, 52)),
    (distance.TULLY_FISHER, (54, 59), (61, 64)),
    (distance.FUNDAMENTAL_PLANE, (66, 71), (73, 76)),
    (distance.SBF, (78, 83), (85, 89)),
    (distance.SN_II, (91, 96), (98, 101)),
    (distance.TRGB, (103, 107), (109, 112)),
    (distance.CEPHEID, (114, 119), (121, 125)),
    (distance.MASER, (127, 131), (133, 136)),
)


def _field(line: str, start: int, end: int) -> float:
    text = line[start - 1 : end].strip()
    return float(text) if text else math.nan


class Galaxy(NamedTuple):
    pgc: int
    group: int
    velocity: float
    modulus: float
    error: float
    method: str | None
    ra: float
    dec: float


def parse_galaxy(line: str) -> Galaxy:
    """A row of table 2. The method of the combined modulus is the method of
    the best rank (`distance.method_ranks`, `demoted` by its error), then of
    the smallest error, then of the best rank before its error, none when no
    method gives one."""
    errors = {name: _field(line, *e) for name, m, e in METHOD_BYTES}
    known = {name: error for name, error in errors.items() if not math.isnan(error)}
    names, mags = list(known), np.array(list(known.values()), float)
    by_method = distance.method_ranks(pa.array(names, pa.string()), len(names))
    rank = distance.demoted(by_method, np.log(10.0) / 5.0 * mags)
    return Galaxy(
        pgc=int(line[0:7]),
        group=int(line[8:15]),
        velocity=_field(line, 23, 27),
        modulus=_field(line, 29, 34),
        error=_field(line, 36, 40),
        method=names[np.lexsort((by_method, mags, rank))[0]] if names else None,
        ra=_field(line, 138, 145),
        dec=_field(line, 147, 154),
    )


class Group(NamedTuple):
    pgc: int
    modulus: float
    error: float
    velocity: float
    ra: float
    dec: float


def parse_group(line: str) -> Group:
    """A row of table 4."""
    return Group(
        pgc=int(line[0:7]),
        modulus=_field(line, 9, 14),
        error=_field(line, 16, 20),
        velocity=_field(line, 40, 44),
        ra=_field(line, 84, 91),
        dec=_field(line, 93, 100),
    )


def _lines(path: Path) -> list[str]:
    with gzip.open(path, "rt", encoding="ascii") as file:
        return [line for line in file.read().split("\n") if line.strip()]


def read_galaxies(directory: Path = DIRECTORY) -> list[Galaxy]:
    return [parse_galaxy(line) for line in _lines(directory / "table2.dat.gz")]


def read_groups(directory: Path = DIRECTORY) -> list[Group]:
    return [parse_group(line) for line in _lines(directory / "table4.dat.gz")]


def listing(directory: Path = DIRECTORY) -> Listing:
    """The group of each galaxy of table 2."""
    found = read_galaxies(directory)
    return Listing(
        NAME,
        np.array([g.pgc for g in found], np.int64),
        np.array([g.group for g in found], np.int64),
        np.array([g.ra for g in found]),
        np.array([g.dec for g in found]),
    )


def positions(directory: Path = DIRECTORY) -> Positions:
    found = listing(directory)
    return Positions(NAME, found.galaxies, found.ra, found.dec)


def read_group_rows(directory: Path = DIRECTORY) -> list[groups.Group]:
    """The groups of table 4. The member count is the count of galaxies of
    table 2 in the group."""
    sizes = Counter(g.group for g in read_galaxies(directory))
    return [
        groups.Group(
            pgc=g.pgc,
            members=sizes[g.pgc],
            ra=g.ra,
            dec=g.dec,
            velocity=g.velocity,
            frame=CMB,
            modulus=g.modulus,
            modulus_error=g.error,
        )
        for g in read_groups(directory)
    ]


def cosmicflows_4_groups(
    membership: groups.Membership, directory: Path = DIRECTORY
) -> groups.GroupCatalogue:
    return groups.GroupCatalogue(
        membership, NAME, GROUPS, partial(read_group_rows, directory)
    )


@dataclass
class Cosmicflows4:
    """The galaxies of table 2."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)
    _galaxies: list[Galaxy] = field(default_factory=list)

    def _read(self) -> list[Galaxy]:
        if not self._galaxies:
            self._galaxies = read_galaxies(self.directory)
            logger.info("Cosmicflows-4: %d galaxies", len(self._galaxies))
        return self._galaxies

    def names(self) -> pa.Array:
        return pa.array([f"PGC {g.pgc}" for g in self._read()], pa.string())

    def _centres(self) -> tuple[np.ndarray, np.ndarray]:
        found = self._read()
        return np.array([g.ra for g in found]), np.array([g.dec for g in found])

    def staged(self) -> pa.Table:
        found = self._read()
        ra, dec = self._centres()
        z = rows.redshift(np.array([g.velocity for g in found]))
        claims = [[dict(zip(CROSS_ID.names, (*PGC, str(g.pgc))))] for g in found]
        return rows.staged(
            self.source,
            {
                "catalogue_id": [str(g.pgc) for g in found],
                "mint": np.ones(len(found), bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(len(found), rows.MATCH_ERROR),
                "claims": claims,
                "class": [rows.GALAXY_CLASS] * len(found),
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_frame": [CMB] * len(found),
                "distance_modulus": [g.modulus for g in found],
                "distance_modulus_error": [g.error for g in found],
                "measured_distance_method": [g.method for g in found],
            },
            [[f"PGC {g.pgc}"] for g in found],
            [f"PGC {g.pgc}" for g in found],
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = self._read()
        ra, dec = self._centres()
        wrong = self.places.misplaced(
            NAME,
            np.array([g.pgc for g in found], np.int64),
            ra,
            dec,
            np.full(len(found), np.nan),
            idents,
        )
        return [
            rows.finish(self.source, self.staged().filter(pa.array(~wrong)), idents)
        ]

    def parents(self) -> list[Parents]:
        """None: the groups give the galaxies their parents."""
        return []
