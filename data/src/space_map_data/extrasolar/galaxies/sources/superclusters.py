"""The superclusters of galaxies of MSCC, SSCC and Einasto et al. 2001.

MSCC (Chow-Martínez et al. 2014) lists the superclusters of the rich Abell
clusters out to z = 0.15 on the whole sky, SSCC those of the rich and the
supplementary Abell clusters south of δ = −17°. Einasto et al. 2001 lists
the superclusters of Abell clusters out to z = 0.13 with the names in common
use (table A1), the X-ray clusters in them (table B1), and the superclusters
of X-ray clusters that table A1 does not list (table B2). A supercluster that
its catalogue calls a candidate is left out.

The members are Abell clusters: an MSCC or SSCC member is a line-of-sight
component of `cat.dat` (`mscc-cluster/2014`), an Einasto member Abell's
cluster (`aco/1989`), which is its main component (`main_components`).
Superclusters share a member when they share a component. A cluster takes
its supercluster from MSCC, then SSCC, then Einasto. The X-ray clusters
that Abell does not list are not linked: their catalogues are not read.

One ID per supercluster. A supercluster of a later catalogue (SSCC, then
Einasto) is one of an earlier catalogue when an MSCC or SSCC row names it
(the Einasto numbers of `mscc.dat` and `sscc.dat`), or when more than half
of the members of one of the two are members of the other. Each earlier
supercluster takes at most one: a name first, then the most shared
members (`match.assign`). The registry holds one row of a catalogue per
ID, so a later supercluster that is part of an earlier one but loses mints
as a piece of it: an earlier row names it, or more than half of its members
are in earlier superclusters. The earlier supercluster that ranks first by
the same order is its parent.

The extent of a supercluster is half the largest separation of two members
that MSCC and SSCC give, else the largest separation of a member's Abell
centre from the supercluster's centre, strays left out. A row links its
SIMBAD object within its extent, as a cluster row within its R500. An MSCC
or SSCC row gives its half largest separation as its `radius`. A name in
common use (Einasto's) beats SIMBAD's main identifier when that is a
designation (`rows.is_designation`).

Licence: none stated. MSCC is open (made in Mexico), Einasto 2001 too (the
EU database right of 2001 ran out in 2016).
"""

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import astropy.units as u
import numpy as np
import pyarrow as pa
from astropy.coordinates import SkyCoord

from space_map_data.constants.galaxies.cosmology import H0
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.idents import GROUP_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.clusters import (
    ABELL_SOURCE,
    DIRECTORY,
    MSCC_CLUSTERS_SOURCE,
    Component,
    abell_name,
    abell_of,
    group_source,
    main_components,
    read_abell,
    read_components,
)
from space_map_data.extrasolar.galaxies.sources.rows import is_designation
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents, parent_links
from space_map_data.extrasolar.match import assign
from space_map_data.extrasolar.tables import CROSS_ID, EINASTO_2001, MSCC, SSCC

logger = logging.getLogger(__name__)

SUPERCLUSTER_CLASS = "supercluster"
MSCC_DIRECTORY = DIRECTORY / "mscc"
EINASTO_DIRECTORY = DIRECTORY / "einasto-2001"
# Einasto 2001 B1 and B2 name an Abell cluster by one of these references.
EINASTO_ABELL = frozenset({"", "G", "D", "B"})
COMPONENT_KEY = (MSCC_CLUSTERS_SOURCE.catalogue, MSCC_CLUSTERS_SOURCE.release)
ABELL_KEY = (ABELL_SOURCE.catalogue, ABELL_SOURCE.release)
MSCC_SOURCE = group_source(MSCC, "mscc", "2014")
SSCC_SOURCE = group_source(SSCC, "sscc", "2014")
EINASTO_SOURCE = group_source(EINASTO_2001, "einasto-scl", "2001")
# km/s/Mpc. MSCC and SSCC give distances in h_70^-1 Mpc.
H70 = 70.0
# The definition of the radius of an MSCC or SSCC row: half its largest
# separation of two member clusters.
HALF_LARGEST_SEPARATION = "half-largest-separation"
# A member farther from the centre than this many times the median member is
# a stray. Einasto's SCl 199 lists A1921 at 129° (the others within 4.2°) and
# SCl 40 A189 at 42° (the others within 9.4°); Hydra at 34° in SCl 128 (median
# 8.7°) stays.
STRAY = 4.0


class Supercluster(NamedTuple):
    """A supercluster: its id, ICRS centre in deg, heliocentric z, and its
    members as the child ends of the parent links."""

    id: str
    name: str | None
    ra: float
    dec: float
    z: float
    count: int
    # (catalogue, release, id) of each member cluster.
    members: tuple[tuple[str, str, str], ...]
    # The ids of the Einasto 2001 superclusters that the row names.
    einasto: tuple[str, ...] = ()
    # deg. The radius that the catalogue gives, NaN where it gives none.
    size: float = np.nan
    # Mpc. The same radius, comoving.
    radius: float = np.nan

    def components(self, main: Mapping[str, Component]) -> set[str]:
        """The members as components of `cat.dat`. `main` gives Abell's
        cluster of each Abell name."""
        return {
            main[member[2]].id
            if member[:2] == ABELL_KEY and member[2] in main
            else member[2]
            for member in self.members
        }

    def extent(self, places: Mapping[str, tuple[float, float]]) -> float:
        """The radius in deg: the catalogue's, else the largest separation of
        a member from the centre, strays left out. `places` give the centre of
        each Abell cluster. NaN when no member has a centre."""
        if np.isfinite(self.size):
            return self.size
        names = (
            member[2] if member[:2] == ABELL_KEY else abell_of(member[2][:5])
            for member in self.members
        )
        found = [places[name] for name in names if name in places]
        if not found:
            return np.nan
        ra, dec = np.array(found).T
        apart = sky.separation(self.ra, self.dec, ra, dec) / 3600
        return float(apart[apart <= STRAY * np.median(apart)].max())


def read_chow_martinez(
    file: str, prefix: str, directory: Path = MSCC_DIRECTORY
) -> list[Supercluster]:
    """The superclusters of `mscc.dat` or `sscc.dat`, candidates left out,
    with the Einasto 2001 superclusters that each names."""
    lines = rows.read_lines(directory / file)
    candidate = np.array(rows.texts(lines, 4, 4)) == "c"
    ra, dec, z = (rows.numbers(lines, *at) for at in ((27, 32), (34, 39), (41, 45)))
    radius = rows.numbers(lines, 47, 51) / 2 * H70 / H0
    size = _angle(radius, z, ra, dec)
    found = [
        Supercluster(
            f"{prefix} {int(number)}",
            None,
            float(ra),
            float(dec),
            float(z),
            int(count),
            tuple(
                (*COMPONENT_KEY, member.strip().rstrip("e"))
                for member in members.split(",")
                if member.strip()
            ),
            tuple(f"SCl {int(n)}" for n in re.findall(r"\d+", einasto)),
            float(angle),
            float(mpc),
        )
        for number, einasto, ra, dec, z, count, members, angle, mpc, is_candidate in zip(
            rows.integers(lines, 1, 3),
            rows.texts(lines, 6, 21),
            ra,
            dec,
            z,
            rows.integers(lines, 24, 25),
            [line[52:] for line in lines],
            size,
            radius,
            candidate,
            strict=True,
        )
        if not is_candidate
    ]
    logger.info(
        "%s: %d superclusters, %d candidates left out",
        prefix,
        len(found),
        int(candidate.sum()),
    )
    return found


def _angle(
    radius: np.ndarray, z: np.ndarray, ra: np.ndarray, dec: np.ndarray
) -> np.ndarray:
    """A comoving radius in Mpc as an angle in deg at the heliocentric z."""
    distance = cosmology.comoving(cosmology.cmb_redshift(z, ra, dec))
    return np.degrees(radius / distance)


def _icrs_of_b1950(ra: np.ndarray, dec: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    found = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="fk4", equinox="B1950").icrs
    return np.asarray(found.ra.deg, float), np.asarray(found.dec.deg, float)


def _redshift_of_distance(distance: np.ndarray) -> np.ndarray:
    """z of a comoving distance in Mpc/h with h = H0/100 km/s/Mpc."""
    return cosmology.redshift_of_comoving(np.asarray(distance, float) / (H0 / 100))


def _xray_members(line: str) -> tuple[list[str], int]:
    """The Abell clusters of a line of table B1 or B2, and the count of its
    other X-ray clusters."""
    abell, other = [], 0
    for at in range(49, len(line), 7):
        number, reference = line[at : at + 4].strip(), line[at + 4 : at + 6].strip()
        if not number:
            continue
        if reference in EINASTO_ABELL:
            abell.append(abell_name(int(number), False))
        else:
            other += 1
    return abell, other


def read_einasto(directory: Path = EINASTO_DIRECTORY) -> list[Supercluster]:
    """The superclusters of tables A1 and B2 with their Abell clusters, those
    of B1 in the superclusters of A1, candidates left out."""
    xray: dict[int, list[str]] = {}
    skipped = 0
    for line in rows.read_lines(directory / "tableb1.dat"):
        abell, other = _xray_members(line)
        xray.setdefault(int(line[0:3]), []).extend(abell)
        skipped += other
    found = []
    candidates = 0
    for table in ("tablea1", "tableb2"):
        lines = rows.read_lines(directory / f"{table}.dat")
        a1 = table == "tablea1"
        ra, dec = _icrs_of_b1950(
            rows.numbers(lines, 10, 14 if a1 else 15),
            rows.numbers(lines, 16 if a1 else 17, 20 if a1 else 22),
        )
        z = _redshift_of_distance(
            rows.numbers(lines, 22 if a1 else 24, 25 if a1 else 27)
        )
        names = rows.texts(lines, 27 if a1 else 29, 47 if a1 else 48)
        for at, line in enumerate(lines):
            if line[4:5] == "c":
                candidates += 1
                continue
            number = int(line[0:3])
            if a1:
                members = [
                    abell_name(int(line[s : s + 4]), False)
                    for s in range(47, len(line), 6)
                    if line[s : s + 4].strip()
                ]
                members += xray.get(number, [])
            else:
                members, other = _xray_members(line)
                skipped += other
            found.append(
                Supercluster(
                    f"SCl {number}" if a1 else f"SCl X{number}",
                    names[at] or None,
                    float(ra[at]),
                    float(dec[at]),
                    float(z[at]),
                    int(line[6:8]),
                    tuple(dict.fromkeys((*ABELL_KEY, m) for m in members)),
                )
            )
    # Table A1 lists SCl 124 twice: Shapley (28 clusters) and 3 of its clusters.
    kept: dict[str, Supercluster] = {}
    for given in found:
        held = kept.get(given.id)
        if held is None or given.count > held.count:
            kept[given.id] = given
    if len(kept) < len(found):
        logger.info(
            "einasto-2001: %d rows repeat the number of a larger supercluster and"
            " are left out",
            len(found) - len(kept),
        )
    logger.info(
        "einasto-2001: %d superclusters, %d candidates left out, %d X-ray clusters"
        " of other catalogues not linked",
        len(kept),
        candidates,
        skipped,
    )
    return list(kept.values())


class Placed(NamedTuple):
    """A supercluster of a catalogue and where its row goes: the id of the
    earlier one that it is, else None; the id of the earlier one that it is a
    piece of, else None; where it stages, and its extent in deg."""

    supercluster: Supercluster
    claim: tuple[str, str, str] | None
    parent: tuple[str, str, str] | None
    ra: float
    dec: float
    size: float


class Head(NamedTuple):
    """A supercluster that mints and is no piece of another, with its
    members as components and the Einasto ids that its rows name."""

    source: Source
    supercluster: Supercluster
    members: set[str]
    named: set[str]

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.source.catalogue, self.source.release, self.supercluster.id)


def _joins(
    earlier: Sequence[Head], later: Sequence[Supercluster], members: list[set[str]]
) -> tuple[dict[int, int], dict[int, int]]:
    """Which earlier supercluster each later one is, and which earlier one
    holds each later one that is a piece of one, by index. A supercluster has
    the members that its catalogue counts, also the X-ray clusters that it
    does not link."""
    sizes = [max(len(m), given.count) for given, m in zip(later, members)]
    pairs = []
    for i, given in enumerate(later):
        for j, head in enumerate(earlier):
            shared = len(members[i] & head.members)
            named = given.id in head.named
            if named or shared:
                size = max(len(head.members), head.supercluster.count)
                apart = sky.separation(
                    given.ra, given.dec, head.supercluster.ra, head.supercluster.dec
                )
                same = named or 2 * shared > min(sizes[i], size)
                pairs.append((i, j, named, shared, apart / 3600, same))
    if not pairs:
        return {}, {}
    row, key, named, shared, apart, same = (np.array(values) for values in zip(*pairs))
    # A name ranks first, then the most shared members, then the separation.
    rank = np.where(named, -1000, 0) - shared + apart / 360
    kept = np.flatnonzero(same)[assign(row[same], key[same], rank[same])]
    joins = dict(zip(row[kept].tolist(), key[kept].tolist()))
    held = set().union(*(head.members for head in earlier))
    part = {i for i in range(len(later)) if 2 * len(members[i] & held) > sizes[i]}
    part = (part | set(row[named].tolist())) - joins.keys()
    best = np.lexsort((rank, row))
    first = best[np.unique(row[best], return_index=True)[1]]
    pieces = {
        i: j for i, j in zip(row[first].tolist(), key[first].tolist()) if i in part
    }
    return joins, pieces


def abell_places(
    directory: Path = DIRECTORY / "abell-aco",
) -> dict[str, tuple[float, float]]:
    """The centre in deg of each Abell cluster by SIMBAD's name."""
    abell = read_abell(directory).matcher
    return dict(zip(abell.ids, zip(abell.ra.tolist(), abell.dec.tolist())))


@dataclass
class Superclusters:
    """The supercluster catalogues of one ingest, matched in order.
    `components` reads `cat.dat`, which gives Abell's cluster of each Abell
    name."""

    readers: Sequence[tuple[Source, Callable[[], list[Supercluster]]]]
    components: Callable[[], list[Component]] = read_components
    # The centre in deg of each Abell cluster by SIMBAD's name.
    places: Callable[[], Mapping[str, tuple[float, float]]] = abell_places
    _placed: dict[str, list[Placed]] = field(default_factory=dict)

    def placed(self, name: str) -> list[Placed]:
        """The superclusters of the catalogue `name`, all catalogues matched
        once."""
        if self._placed:
            return self._placed[name]
        main = main_components(self.components())
        places = self.places()
        earlier: list[Head] = []
        for source, read in self.readers:
            found = read()
            members = [given.components(main) for given in found]
            joins, pieces = _joins(earlier, found, members)
            placed = []
            for at, given in enumerate(found):
                size = given.extent(places)
                if at in joins:
                    head = earlier[joins[at]]
                    head.named.update(given.einasto)
                    ra, dec = head.supercluster.ra, head.supercluster.dec
                    # The row stages at the head, so its reach grows by the gap.
                    gap = sky.separation(given.ra, given.dec, ra, dec) / 3600
                    placed.append(Placed(given, head.key, None, ra, dec, size + gap))
                else:
                    parent = earlier[pieces[at]].key if at in pieces else None
                    placed.append(
                        Placed(given, None, parent, given.ra, given.dec, size)
                    )
            self._placed[source.name] = placed
            earlier += [
                Head(source, p.supercluster, members[at], set(p.supercluster.einasto))
                for at, p in enumerate(placed)
                if not p.claim and not p.parent
            ]
            parts = [(p.supercluster.id, p.parent[2]) for p in placed if p.parent]
            logger.info(
                "%s: %d superclusters, %d are one of an earlier catalogue, %d are"
                " a piece of one and mint under it%s",
                source.name,
                len(found),
                len(joins),
                len(parts),
                f", e.g. {parts[:5]}" if parts else "",
            )
        return self._placed[name]

    def catalogues(self) -> tuple[SuperclusterCatalogue, ...]:
        return tuple(SuperclusterCatalogue(self, source) for source, _ in self.readers)


@dataclass
class SuperclusterCatalogue:
    """One supercluster catalogue as a pass of the galaxy ingest."""

    superclusters: Superclusters
    source: Source
    families: frozenset[str] = GROUP_FAMILIES

    def _staged(self) -> pa.Table:
        placed = self.superclusters.placed(self.source.name)
        found = [p.supercluster for p in placed]
        z = np.array([s.z for s in found], float)
        names = [[s.id, *([s.name] if s.name else [])] for s in found]
        # Einasto 2001 gives no size.
        sized = "radius" in rows.schema(self.source).names
        radius = np.array([s.radius for s in found], float)
        return rows.staged(
            self.source,
            {
                "catalogue_id": [s.id for s in found],
                "mint": np.ones(len(found), bool),
                "match_ra": [p.ra for p in placed],
                "match_dec": [p.dec for p in placed],
                "match_size": [p.size * 3600 for p in placed],
                "claims": [
                    None if p.claim is None else [dict(zip(CROSS_ID.names, p.claim))]
                    for p in placed
                ],
                "class": [SUPERCLUSTER_CLASS] * len(found),
                "ra": [s.ra for s in found],
                "dec": [s.dec for s in found],
                "z": z,
                "z_frame": [HELIOCENTRIC] * len(found),
                "member_count": [s.count for s in found],
                **(rows.radius(radius, HALF_LARGEST_SEPARATION) if sized else {}),
            },
            names,
            [s.name or s.id for s in found],
        )

    def names(self) -> pa.Array:
        return pa.array(
            [
                n
                for s in self.superclusters.placed(self.source.name)
                for n in (s.supercluster.id, s.supercluster.name)
                if n
            ],
            pa.string(),
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        staged = self._staged()
        linked = rows.link(self.source.name, staged, idents)
        table = rows.finish(self.source, staged, idents, linked)
        hit = np.flatnonzero(linked.oid)
        simbad: list[str | None] = [None] * len(linked.oid)
        for at, found in zip(hit.tolist(), idents.main_ids(linked.oid[hit])):
            simbad[at] = found
        # Einasto's names leave out the word ("Leo A", "Shapley").
        common = [
            f"{p.supercluster.name} Supercluster" if p.supercluster.name else None
            for p in self.superclusters.placed(self.source.name)
        ]
        names = [
            given if given and (found is None or is_designation(found)) else name
            for given, found, name in zip(common, simbad, table["name"].to_pylist())
        ]
        at = table.schema.get_field_index("name")
        return [table.set_column(at, "name", pa.array(names, pa.string()))]

    def parents(self) -> list[Parents]:
        """The member clusters of each supercluster, and the supercluster
        that holds each piece."""
        own = (self.source.catalogue, self.source.release)
        placed = self.superclusters.placed(self.source.name)
        links = [
            parent_links(member[:2], [member[2]], own, [p.supercluster.id])
            for p in placed
            for member in p.supercluster.members
        ]
        links += [
            parent_links(own, [p.supercluster.id], p.parent[:2], [p.parent[2]])
            for p in placed
            if p.parent
        ]
        if not links:
            return []
        return [Parents(f"{self.source.name} members", pa.concat_tables(links))]


READERS: tuple[tuple[Source, Callable[[], list[Supercluster]]], ...] = (
    (MSCC_SOURCE, lambda: read_chow_martinez("mscc.dat", "MSCC")),
    (SSCC_SOURCE, lambda: read_chow_martinez("sscc.dat", "SSCC")),
    (EINASTO_SOURCE, read_einasto),
)


def superclusters() -> tuple[SuperclusterCatalogue, ...]:
    """The supercluster catalogues of one ingest, in pass order."""
    return Superclusters(READERS).catalogues()
