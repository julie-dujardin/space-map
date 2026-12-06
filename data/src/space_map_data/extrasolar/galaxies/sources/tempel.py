"""The groups of galaxies of Tempel et al. 2017 at SDSS depth.

Tempel et al. 2017 group the 584,449 galaxies of the SDSS main sample
(Petrosian r < 17.77, z < 0.2) by friends of friends. Table 1 gives the
group of each galaxy (0 for none), its luminosity rank in the group (1 is
the most luminous), its position and its heliocentric redshift. Table 2
gives each group of two or more galaxies: centre, member count, CMB
redshift (the mean of its members), velocity dispersion, and M200 and R200,
the mass inside and the radius where the mean density is 200 times the mean
density of the Universe. VizieR serves both tables as TSV.

Members follow the most accurate catalogue that covers the galaxy
(`groups.Membership`). A Tempel galaxy at the place of a galaxy that a
listing of Kourkchi & Tully 2017, Tully 2015 or Cosmicflows-4 lists takes
that listing's group, also a group of one, and no Tempel group. A Tempel
group joins the group that holds its brightest galaxy when that group mints:
its row claims the group's key and stages where that group stages. When the
brightest galaxies of two Tempel groups are in one group, the Tempel group
with more members joins it. A Tempel group that joins no group mints at its
own centre when two or more of its galaxies take it; its galaxies link to
it. A cluster of galaxies can be such a group of CLUSTER_MIN_MEMBERS or
more galaxies (`clusters.GalaxyClusters`).

Table 1 names no PGC number, so each member links to the galaxy at its
place (`Parents.places`). A group of its own takes the name of the brightest
of its own galaxies ("LEDA 1507140 Group"): SIMBAD's main identifier of the
galaxy within `surveys.TWIN_RADIUS` of it, when that names a group
(`rows.group_name`), else no name. Its brightest galaxy can be a listed
galaxy, which is in the listing's group and so names no Tempel group.

Licence: none stated. The makers are in Estonia, so the EU database right
covers it. Cite Tempel et al. 2017 (A&A 602, A100).
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.groups import GROUP_KEY, Membership
from space_map_data.extrasolar.galaxies.sources.surveys import TWIN_RADIUS
from space_map_data.extrasolar.galaxies.tree import CMB, Parents, parent_links
from space_map_data.extrasolar.match import GROUP_KIND
from space_map_data.extrasolar.tables import CROSS_ID, GALAXY_GROUP_TABLE, TEMPEL_2017
from space_map_data.utils.arrays import find_sorted
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "tempel-2017"
NAME = "Tempel 2017"
TEMPEL_KEY = ("tempel-group", "2017")
# The galaxies of table 1. No ID holds one, so a member links by its place.
GALAXY_KEY = ("tempel-galaxy", "2017")
SOURCE = Source(
    name=TEMPEL_2017,
    catalogue=TEMPEL_KEY[0],
    release=TEMPEL_KEY[1],
    home=GALAXY_GROUP_TABLE,
    kind=GROUP_KIND,
)
# The definitions of the mass and of the radius of table 2.
M200, R200 = "m200", "r200"
MIN_MEMBERS = 2
# A group of its own with fewer members is no cluster of galaxies. With the
# groups moved 3°, clusters took a group of 2 galaxies by chance for 57 of
# 189 real ones, of 3–4 for 45 of 335, of 5–9 for 19 of 351, of 10 or more
# for 4 of 303.
CLUSTER_MIN_MEMBERS = 5


def read_tsv(path: Path) -> dict[str, np.ndarray]:
    """The columns of a VizieR ASU TSV file as floats, NaN where blank."""
    with path.open("rb") as file:
        lines = [line for line in file.read().split(b"\n") if line[:1] != b"#"]
    names = next(line for line in lines if line.strip()).decode().split("\t")
    # The rows follow the line of dashes under the units.
    dashes = next(at for at, line in enumerate(lines) if line.startswith(b"-"))
    cells = np.char.strip(
        np.array(
            [line.split(b"\t") for line in lines[dashes + 1 :] if line.strip()],
            np.bytes_,
        )
    )
    values = np.where(cells == b"", b"nan", cells).astype(float)
    if values.size == 0:
        values = values.reshape(0, len(names))
    return {name: values[:, at] for at, name in enumerate(names)}


class Galaxies(NamedTuple):
    """Table 1: the id, group, rank, ICRS position in deg and heliocentric
    redshift of each galaxy."""

    ids: np.ndarray
    groups: np.ndarray
    rank: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    z: np.ndarray

    def places(self, at: np.ndarray) -> pa.Table:
        """The places of the galaxies `at`, as `Parents.places`."""
        return pa.table({"ra": self.ra[at], "dec": self.dec[at], "z": self.z[at]})


def read_galaxies(directory: Path = DIRECTORY) -> Galaxies:
    found = read_tsv(directory / "galaxies.tsv")
    return Galaxies(
        found["GalID"].astype(np.int64),
        found["GroupID"].astype(np.int64),
        found["Rank"].astype(np.int64),
        found["RAJ2000"],
        found["DEJ2000"],
        found["zobs"],
    )


class Matched(NamedTuple):
    """The catalogue with its groups decided."""

    galaxies: Galaxies
    # Table 2, by its VizieR column names, sorted by GroupID.
    groups: dict[str, np.ndarray]
    # Per galaxy: whether a listing of the membership lists it.
    listed: np.ndarray
    # Per group: the key of the group it joins, 0 for none.
    joins: np.ndarray
    # Per group: whether it mints a group of its own.
    own: np.ndarray

    def kept(self) -> np.ndarray:
        return (self.joins > 0) | self.own


@dataclass
class TempelGroups:
    """The groups of the catalogue, each joined to a group of `membership`
    or of its own. Read once, at the first call."""

    membership: Membership
    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    _matched: Matched | None = field(default=None, repr=False)

    def matched(self) -> Matched:
        if self._matched is None:
            self._matched = self._match(
                read_galaxies(self.directory), read_tsv(self.directory / "groups.tsv")
            )
        return self._matched

    def _match(self, galaxies: Galaxies, groups: dict[str, np.ndarray]) -> Matched:
        order = np.argsort(groups["GroupID"], kind="stable")
        groups = {name: values[order] for name, values in groups.items()}
        ids = groups["GroupID"].astype(np.int64)
        pgc, key = self.membership.listed(galaxies.places(np.arange(galaxies.ids.size)))
        listed = pgc > 0
        minted = listed & np.isin(key, self.membership.minted())
        grouped = np.isin(galaxies.groups, ids)
        brightest = np.flatnonzero((galaxies.rank == 1) & grouped)
        of_group = np.searchsorted(ids, galaxies.groups[brightest])
        joins = np.zeros(ids.size, np.int64)
        joins[of_group] = np.where(minted[brightest], key[brightest], 0)
        joins = _one_per_key(joins, groups["Ngal"])
        # The joins where the brightest galaxy is the one that names the group.
        named = np.zeros(ids.size, bool)
        named[of_group] = pgc[brightest] == key[brightest]
        free = grouped & ~listed
        taken = np.bincount(
            np.searchsorted(ids, galaxies.groups[free]), minlength=ids.size
        )
        own = (joins == 0) & (taken >= MIN_MEMBERS)
        logger.info(
            "%s: %d of %d galaxies are at the place of a galaxy that a group"
            " catalogue lists, so they take its group; of %d groups, %d join the"
            " group of their brightest galaxy (%d of them named by it), %d mint"
            " their own, %d keep fewer than %d galaxies and mint nothing",
            NAME,
            int(listed.sum()),
            galaxies.ids.size,
            ids.size,
            int((joins > 0).sum()),
            int((named & (joins > 0)).sum()),
            int(own.sum()),
            int(((joins == 0) & ~own).sum()),
            MIN_MEMBERS,
        )
        return Matched(galaxies, groups, listed, joins, own)

    def own_groups(self) -> dict[str, np.ndarray]:
        """The columns of table 2 of the groups of their own."""
        matched = self.matched()
        return {name: values[matched.own] for name, values in matched.groups.items()}

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        matched = self.matched()
        kept = matched.kept()
        groups = {name: values[kept] for name, values in matched.groups.items()}
        joins = matched.joins[kept]
        joined = joins > 0
        names = self._names(idents, groups["GroupID"], joined)
        stage_ra, stage_dec = self.membership.staging(joins)
        ra, dec = groups["RAJ2000"], groups["DEJ2000"]
        mass = groups["M200"] * 1e12
        claims = [
            [dict(zip(CROSS_ID.names, (*GROUP_KEY, str(key))))] if key else None
            for key in joins.tolist()
        ]
        count = ra.size
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": groups["GroupID"].astype(np.int64).astype(str),
                    "mint": np.ones(count, bool),
                    "match_ra": np.where(joined, stage_ra, ra),
                    "match_dec": np.where(joined, stage_dec, dec),
                    "claims": pa.array(claims, pa.list_(CROSS_ID)),
                    "name": names,
                    "class": [rows.GROUP_CLASS] * count,
                    "ra": ra,
                    "dec": dec,
                    "z": groups["zcmb"],
                    "z_frame": [CMB] * count,
                    "member_count": groups["Ngal"].astype(np.int64),
                    "velocity_dispersion": groups["sig.v"],
                    "mass": mass,
                    "mass_definition": [None if np.isnan(m) else M200 for m in mass],
                    **rows.radius(groups["R200"], R200),
                },
                None,
                None,
            )
        ]

    def _names(
        self, idents: Idents, ids: np.ndarray, joined: np.ndarray
    ) -> list[str | None]:
        """The name of each group of `ids` that joins no group, after the
        brightest of its own galaxies; None for a group that joins one, whose
        catalogue names it."""
        matched = self.matched()
        galaxies = matched.galaxies
        # A galaxy that a listing lists is in that listing's group.
        own = np.flatnonzero(~matched.listed)
        if not own.size:
            return [None] * ids.size
        own = own[np.lexsort((galaxies.rank[own], galaxies.groups[own]))]
        keys, first = np.unique(galaxies.groups[own], return_index=True)
        listed = find_sorted(keys, ids)
        at = own[first][np.maximum(listed, 0)]
        oids = idents.nearest(galaxies.ra[at], galaxies.dec[at], TWIN_RADIUS)
        oids[(listed < 0) | joined] = 0
        names = [rows.group_name([found]) for found in idents.main_ids(oids)]
        logger.info(
            "%s: %d of %d groups of their own are named after their brightest"
            " galaxy; %d others have a SIMBAD galaxy within %s″ of it whose"
            " identifier names no group",
            NAME,
            sum(name is not None for name in names),
            int((~joined).sum()),
            int((oids > 0).sum()) - sum(name is not None for name in names),
            TWIN_RADIUS,
        )
        return names

    def parents(self) -> list[Parents]:
        """Each galaxy that no listing lists, under the group that its Tempel
        group joins, else under its Tempel group."""
        matched = self.matched()
        galaxies = matched.galaxies
        ids = matched.groups["GroupID"].astype(np.int64)
        at = np.minimum(np.searchsorted(ids, galaxies.groups), max(ids.size - 1, 0))
        member = ~matched.listed & (ids[at] == galaxies.groups) & matched.kept()[at]
        rows_at = np.flatnonzero(member)
        joins = matched.joins[at[rows_at]]
        joined = joins > 0
        child = galaxies.ids[rows_at].astype(str)
        links = pa.concat_tables(
            [
                parent_links(
                    GALAXY_KEY, child[joined], GROUP_KEY, joins[joined].astype(str)
                ),
                parent_links(
                    GALAXY_KEY,
                    child[~joined],
                    TEMPEL_KEY,
                    galaxies.groups[rows_at][~joined].astype(str),
                ),
            ]
        )
        places = pa.concat_tables(
            [galaxies.places(rows_at[joined]), galaxies.places(rows_at[~joined])]
        )
        return [Parents(f"{NAME} groups", links, places=places)]


def _one_per_key(joins: np.ndarray, members: np.ndarray) -> np.ndarray:
    """`joins` with one group per key: the one with the most members, then
    the first."""
    order = np.lexsort((np.arange(joins.size), -members))
    seen: set[int] = set()
    out = np.zeros_like(joins)
    for at in order.tolist():
        key = int(joins[at])
        if key and key not in seen:
            seen.add(key)
            out[at] = key
    lost = int((joins > 0).sum() - (out > 0).sum())
    if lost:
        logger.info(
            "%s: %d groups have their brightest galaxy in a group that a larger"
            " Tempel group joins, so they do not join it",
            NAME,
            lost,
        )
    return out
