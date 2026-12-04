"""Cosmicflows-4 (Tully et al. 2023) as a source of galaxies and of groups.

Table 2 gives each galaxy's PGC number, its group (the PGC number of the
group's dominant galaxy, 1PGC), its CMB-frame velocity and its distance
modulus from all methods, with the modulus of each method. Table 4 gives each
group's distance modulus from its members, its CMB-frame velocity and its
centre. Each galaxy claims its PGC number. A group is keyed by its 1PGC, which
Kourkchi & Tully 2017 and Tully 2015 share. A group mints when two or more
galaxies of table 2 are in it.

Only the galaxies and groups within MAX_DISTANCE are read.

Licence: none stated. The Extragalactic Distance Database asks for a
citation: Tully et al. 2023, ApJ 944, 94.
"""

import gzip
import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, PGC, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.tree import CMB, Parents, parent_links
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
# Mpc, as a luminosity distance.
MAX_DISTANCE = 11.0
MAX_MODULUS = 5 * math.log10(MAX_DISTANCE * 1e6 / 10)
SOURCE = Source(
    name=COSMICFLOWS_4,
    catalogue="cosmicflows-4",
    release="pgc",
    home=REDSHIFT_TABLE,
    matcher=rows.MATCHER,
    kind=GALAXY_KIND,
)
# The key of a group: the PGC number of its dominant galaxy.
GROUP_KEY = ("pgc-group", "1pgc")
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
    """A row of table 2. The method of the combined modulus is the method
    with the smallest error, none when no method gives one."""
    errors = {name: _field(line, *e) for name, m, e in METHOD_BYTES}
    known = {name: error for name, error in errors.items() if not math.isnan(error)}
    return Galaxy(
        pgc=int(line[0:7]),
        group=int(line[8:15]),
        velocity=_field(line, 23, 27),
        modulus=_field(line, 29, 34),
        error=_field(line, 36, 40),
        method=min(known, key=known.__getitem__) if known else None,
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


def group_sizes(galaxies: list[Galaxy]) -> Counter[int]:
    """The count of galaxies of table 2 in each group."""
    return Counter(galaxy.group for galaxy in galaxies)


def _near(modulus: float) -> bool:
    return modulus <= MAX_MODULUS


@dataclass
class Cosmicflows4:
    """The galaxies of table 2."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    _all: list[Galaxy] = field(default_factory=list)
    _galaxies: list[Galaxy] = field(default_factory=list)
    _groups: set[int] = field(default_factory=set)

    def _read(self) -> list[Galaxy]:
        if not self._all:
            self._all = read_galaxies(self.directory)
            self._galaxies = [g for g in self._all if _near(g.modulus)]
            sizes = group_sizes(self._all)
            groups = {
                g.pgc
                for g in read_groups(self.directory)
                if _near(g.modulus) and sizes[g.pgc] >= 2
            }
            self._groups = groups
            logger.info(
                "Cosmicflows-4: %d of %d galaxies within %.0f Mpc",
                len(self._galaxies),
                len(self._all),
                MAX_DISTANCE,
            )
        return self._galaxies

    def names(self) -> pa.Array:
        return pa.array([f"PGC {g.pgc}" for g in self._read()], pa.string())

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        found = self._read()
        return np.array([g.ra for g in found]), np.array([g.dec for g in found])

    def staged(self) -> pa.Table:
        found = self._read()
        ra, dec = self.centres()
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
        table, _ = rows.finish(self.staged(), idents)
        return [table]

    def parents(self) -> list[Parents]:
        """Each galaxy's group, where the group mints."""
        member = [g for g in self._read() if g.group in self._groups]
        links = parent_links(
            (self.source.catalogue, self.source.release),
            [str(g.pgc) for g in member],
            GROUP_KEY,
            [str(g.group) for g in member],
        )
        return [Parents("Cosmicflows-4 groups", links)]


def read_groups(directory: Path = DIRECTORY) -> list[Group]:
    return [parse_group(line) for line in _lines(directory / "table4.dat.gz")]


@dataclass
class Cosmicflows4Groups:
    """The groups of table 4 with two or more galaxies."""

    directory: Path = DIRECTORY
    source: Source = GROUPS
    families: frozenset[str] = GALAXY_FAMILIES
    _groups: list[Group] = field(default_factory=list)
    _sizes: Counter[int] = field(default_factory=Counter)

    def _read(self) -> list[Group]:
        if not self._groups:
            self._sizes = group_sizes(read_galaxies(self.directory))
            every = read_groups(self.directory)
            self._groups = [
                g for g in every if _near(g.modulus) and self._sizes[g.pgc] >= 2
            ]
            logger.info(
                "Cosmicflows-4: %d of %d groups have two or more galaxies within"
                " %.0f Mpc",
                len(self._groups),
                len(every),
                MAX_DISTANCE,
            )
        return self._groups

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        return np.zeros(0), np.zeros(0)

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = self._read()
        ra = np.array([g.ra for g in found])
        dec = np.array([g.dec for g in found])
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": [str(g.pgc) for g in found],
                    "mint": np.ones(len(found), bool),
                    "match_ra": ra,
                    "match_dec": dec,
                    "class": [rows.GROUP_CLASS] * len(found),
                    "ra": ra,
                    "dec": dec,
                    "z": rows.redshift(np.array([g.velocity for g in found])),
                    "z_frame": [CMB] * len(found),
                    "distance_modulus": [g.modulus for g in found],
                    "distance_modulus_error": [g.error for g in found],
                    "member_count": [self._sizes[g.pgc] for g in found],
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []
