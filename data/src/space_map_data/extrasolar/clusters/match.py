"""One ID per star cluster across the cluster catalogues.

The matcher takes the catalogues in their pass order. It keeps the clusters
of the catalogues before, and matches each row of the next catalogue to at
most one of them:

1. A claim: the row's catalogue names the cluster's id in another catalogue
   (MOCAdb gives the Hunt & Reffert ID).
2. A name: a name of the row, in the spelling of `idents.spelling`, or its
   SIMBAD object, is a name or the SIMBAD object of exactly one cluster.
   A row whose names reach two clusters is a conflict, and it goes on to
   step 3. A catalogue that crossmatched one cluster to many lists the
   literature name on each of them, so that name reaches them all and
   joins none. A name match farther than CLASH_RADII radii, or with a
   parallax or proper-motion pull over CLASH_SIGMA, is two clusters with one
   name, a conflict too.
3. A position: the row is within the radius of the cluster, or the cluster
   within the radius of the row, and their parallaxes and proper motions
   agree within N_SIGMA of the combined errors. With no parallax and no
   proper motion on both sides, each must be within the radius of the
   other. A cluster and an association never match by position. A radius
   is at least the row's `min_radius`: MIN_RADIUS in the Milky Way, less in
   other galaxies (`rows.min_radius`). The clash test of step 2 takes
   MIN_RADIUS at least, as a catalogue's position can be arcminutes off.

A globular cluster and a moving group or an association never match by
position, and a claim between them takes the clash test of step 2.
MOCAdb's Ursa Major moving group claims Hunt & Reffert's Palomar 4, 296σ
away in proper motion. MOCAdb also calls Pal 5, Pal 6, Pal 15 and
Ruprecht 106 moving groups, and these rows sit on their globular clusters.

Each cluster takes at most one row of a catalogue. Of two rows of a
catalogue that claim or name one cluster, the row whose first name is a name
of the cluster wins, then the better position score; the other row goes on
to step 3. Position pairs are kept by best score, mutually
(`match.assign`). A row that matches nothing is a new cluster. The rows of
a cluster give it their names, so a later catalogue can name it by any of
them. Its position and motion stay those of its first row.

The pass rows claim the id of the first row of their cluster, so the engine
joins them. The engine resolves a claim near the row only, so a matched row
stages at its cluster's centre. The engine never matches them by position.
"""

import logging
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.spatial import KDTree

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import spelling
from space_map_data.extrasolar.match import assign

logger = logging.getLogger(__name__)

CrossId = tuple[str, str, str]
CLAIM, NAME, POSITION, NEW = "claim", "name", "position", "new"
N_SIGMA = 3.0
# deg. The smallest radius of a Milky Way cluster and of a name clash, and
# the largest radius that the position search uses.
MIN_RADIUS = 1 / 60
MAX_RADIUS = 5.0
# mas and mas/yr. Added to the stated errors, which hold no systematic error
# and no difference between two lists of members.
PARALLAX_FLOOR = 0.05
MOTION_FLOOR = 0.2
# A name match this many radii away, or with a pull this large, is two
# clusters that share a name.
CLASH_RADII = 10.0
CLASH_SIGMA = 10.0
# arcsec. A row of another kind of catalogue this close to the centre of a
# globular cluster is that cluster, whatever its name. LVG truncates its
# positions to 0.1 s and 1″, so its 11 rows of the clusters of M 31 sit 0.2″
# to 1.04″ from the cluster catalogues' centres, inside the clusters: Huxor
# et al. 2014 measure half-light radii of 3 to 36 pc, 0.8″ to 9.5″ at M 31.
COINCIDENT = 2.0
# arcsec. A cluster this close to its host galaxy's centre can be its
# nucleus, on which another catalogue centres the galaxy (NED-LVS's M 110 is
# 0.5″ from NGC 205's nucleus): three times the position error of a Local
# Volume galaxy's centre (`galaxies.sources.rows.MATCH_ERROR`).
NUCLEUS = 30.0


@dataclass(frozen=True)
class Astrometry:
    """The centre, the radius and the mean motion of each cluster of a
    catalogue. NaN where unknown."""

    ra: np.ndarray
    dec: np.ndarray
    # deg. Half the members, else half the light.
    radius: np.ndarray
    parallax: np.ndarray
    parallax_error: np.ndarray
    pmra: np.ndarray
    pmra_error: np.ndarray
    pmdec: np.ndarray
    pmdec_error: np.ndarray
    # True for an association or an OB association.
    association: np.ndarray
    # True for a moving group.
    moving_group: np.ndarray
    # True for a globular cluster.
    globular: np.ndarray
    # The host galaxy that the cluster's catalogue names, None for none.
    host: np.ndarray
    # deg. The smallest radius that the matcher uses for the cluster.
    min_radius: np.ndarray

    @classmethod
    def concat(cls, parts: Sequence[Astrometry]) -> Astrometry:
        return cls(
            *(
                np.concatenate([getattr(p, name) for p in parts])
                for name in cls.__dataclass_fields__
            )
        )

    def take(self, at: np.ndarray) -> Astrometry:
        return Astrometry(
            *(getattr(self, name)[at] for name in self.__dataclass_fields__)
        )

    def __len__(self) -> int:
        return self.ra.size


class Matched(NamedTuple):
    """The cluster of each row of a catalogue."""

    # The id that the row claims: the first id of its cluster, None for a
    # new cluster.
    claims: list[CrossId | None]
    # CLAIM, NAME, POSITION or NEW.
    how: np.ndarray
    # Whether the row's claim or names reached a cluster that it did not get.
    conflict: np.ndarray
    # Whether the row's SIMBAD object belongs to another cluster.
    foreign_oid: np.ndarray
    # The index of the row's cluster in the matcher (`ClusterMatcher.kinds`).
    cluster: np.ndarray
    # The centre of the row's cluster, its first row's (deg).
    ra: np.ndarray
    dec: np.ndarray
    lines: list[str]

    def counts(self) -> dict[str, int]:
        found = {how: int((self.how == how).sum()) for how in (CLAIM, NAME, POSITION)}
        found[NEW] = int((self.how == NEW).sum())
        found["conflicts"] = int(self.conflict.sum())
        return found


def _oid_key(oid: int) -> str:
    return f"\0oid {oid}"


def _floor(error: np.ndarray, floor: float) -> np.ndarray:
    return np.hypot(np.nan_to_num(error), floor)


@dataclass
class ClusterMatcher:
    """The clusters of the catalogues matched so far, one per ID."""

    n_sigma: float = N_SIGMA
    max_radius: float = MAX_RADIUS
    parallax_floor: float = PARALLAX_FLOOR
    motion_floor: float = MOTION_FLOOR
    _first: list[CrossId] = field(default_factory=list)
    _astrometry: list[Astrometry] = field(default_factory=list)
    _by_key: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    # The keys of each cluster.
    _names: list[set[str]] = field(default_factory=list)
    _by_id: dict[CrossId, int] = field(default_factory=dict)
    # The clusters that a globular cluster row joined.
    _globular: set[int] = field(default_factory=set)
    # The clusters that a moving group or an association row joined.
    _loose: set[int] = field(default_factory=set)
    # The host galaxies of the rows that joined each cluster with one.
    _hosts: dict[int, set[CrossId]] = field(default_factory=lambda: defaultdict(set))
    # The clusters that a row that is no SIMBAD star joined: one of them mints.
    _minting: set[int] = field(default_factory=set)
    # The spelled names of the galaxy rows of the hosts that `holds` saw.
    _host_names: dict[CrossId, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    # The centre (deg) of the first placed galaxy row of each host that
    # `holds` saw.
    _host_places: dict[CrossId, tuple[float, float]] = field(default_factory=dict)

    def _known(self) -> Astrometry:
        return Astrometry.concat(self._astrometry) if self._astrometry else _empty()

    def _radius(self, given: Astrometry, clash: bool = False) -> np.ndarray:
        """The radius of each cluster, held within its smallest radius (at
        least MIN_RADIUS for a clash) and max_radius."""
        floor = np.fmax(given.min_radius, MIN_RADIUS) if clash else given.min_radius
        return np.clip(np.nan_to_num(given.radius, nan=0.0), floor, self.max_radius)

    def gaps(
        self,
        rows: Astrometry,
        row: np.ndarray,
        known: Astrometry,
        key: np.ndarray,
        strict: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        """For each pair (row[i], key[i]): the separation in units of the
        larger radius, or with `strict` of the smaller one when the pair
        compares no parallax and no proper motion, and the largest pull of
        parallax and proper motion (0 where unknown). Without `strict` (the
        clash test), each radius is at least MIN_RADIUS."""
        a, b = rows.take(row), known.take(key)
        apart = sky.separation(a.ra, a.dec, b.ra, b.dec) / 3600
        pulls = [np.zeros(row.size)]
        for value, error, floor in (
            ("parallax", "parallax_error", self.parallax_floor),
            ("pmra", "pmra_error", self.motion_floor),
            ("pmdec", "pmdec_error", self.motion_floor),
        ):
            sigma = np.hypot(
                _floor(getattr(a, error), floor), _floor(getattr(b, error), 0)
            )
            pulls.append(np.abs(getattr(a, value) - getattr(b, value)) / sigma)
        compared = np.isfinite(np.stack(pulls[1:])).any(axis=0) | (not strict)
        sizes = self._radius(a, not strict), self._radius(b, not strict)
        radius = np.where(compared, np.fmax(*sizes), np.fmin(*sizes))
        return apart / radius, np.nan_to_num(np.stack(pulls)).max(axis=0)

    def score(
        self, rows: Astrometry, row: np.ndarray, known: Astrometry, key: np.ndarray
    ) -> np.ndarray:
        """The score of each pair (row[i], key[i]), lower is better, NaN where
        the pair does not match by position."""
        radii, pull = self.gaps(rows, row, known, key)
        a, b = rows.association[row], known.association[key]
        ok = (radii <= 1) & (pull <= self.n_sigma) & (a == b)
        ok &= ~self._apart(rows, row, key)
        return np.where(ok, radii**2 + pull**2, np.nan)

    def _apart(self, rows: Astrometry, row: np.ndarray, key: np.ndarray) -> np.ndarray:
        """For each pair (row[i], cluster key[i]): whether one is a globular
        cluster and the other a moving group or an association."""
        loose = rows.moving_group[row] | rows.association[row]
        return (rows.globular[row] & np.isin(key, list(self._loose))) | (
            loose & np.isin(key, list(self._globular))
        )

    def _pairs(
        self, rows: Astrometry, free: np.ndarray, known: Astrometry, open_: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Row and key of each pair within the larger of their radii."""
        keys = np.flatnonzero(open_)
        if not free.size or not keys.size:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        tree = KDTree(unit_vectors(known.ra[keys], known.dec[keys]))
        reach = np.fmax(
            self._radius(rows.take(free)), self._radius(known.take(keys)).max()
        )
        chord = 2 * np.sin(np.radians(reach) / 2)
        found = tree.query_ball_point(
            unit_vectors(rows.ra[free], rows.dec[free]), chord
        )
        sizes = np.array([len(f) for f in found], np.int64)
        row = np.repeat(free, sizes)
        key = keys[np.concatenate([np.asarray(f, np.int64) for f in found])]
        return row, key

    def match(
        self,
        catalogue: tuple[str, str],
        ids: Sequence[str],
        names: pa.ListArray,
        oids: np.ndarray,
        claims: Sequence[CrossId | None],
        rows: Astrometry,
        stars: np.ndarray | None = None,
    ) -> Matched:
        """Match the rows of the next catalogue, then add them: each row to
        its cluster, or as a new cluster. `names` lists the names of each
        row, `oids` gives its SIMBAD object or 0, `claims` the id of another
        catalogue that the row's catalogue gives it. `stars` marks the rows
        that SIMBAD calls a star, which mint nothing (`rows.finish`)."""
        n = len(ids)
        known = self._known()
        target = np.full(n, -1, np.int64)
        how = np.full(n, NEW, object)
        conflict = np.zeros(n, bool)
        lines: list[str] = []
        keys, first = _row_keys(names, oids)

        for at in range(n):
            claim = claims[at]
            if claim is not None and claim in self._by_id:
                target[at], how[at] = self._by_id[claim], CLAIM
                continue
            reached = set().union(*(self._by_key.get(k, ()) for k in keys[at]))
            if len(reached) == 1:
                target[at], how[at] = reached.pop(), NAME
            elif reached:
                conflict[at] = True
                lines.append(
                    f"{ids[at]}: its names reach {len(reached)} clusters,"
                    f" {', '.join('/'.join(self._first[k]) for k in sorted(reached))}"
                )

        claimed = np.flatnonzero(how == CLAIM)
        apart = claimed[self._apart(rows, claimed, target[claimed])]
        named = np.union1d(np.flatnonzero(how == NAME), apart)
        if named.size:
            radii, pull = self.gaps(rows, named, known, target[named], strict=False)
            clash = named[(radii > CLASH_RADII) | (pull > CLASH_SIGMA)]
            for at in clash.tolist():
                lines.append(
                    f"{ids[at]}: its {how[at]} reaches"
                    f" {'/'.join(self._first[target[at]])}, which is elsewhere"
                )
            conflict[clash] = True
            target[clash], how[clash] = -1, NEW

        # A contested cluster goes to the row it names first, then by position.
        taken = np.flatnonzero(target >= 0)
        if taken.size:
            score = self.score(rows, taken, known, target[taken])
            own = np.array(
                [first[at] in self._names[target[at]] for at in taken.tolist()]
            )
            order = np.lexsort(
                (taken, np.nan_to_num(score, nan=np.inf), ~own, target[taken])
            )
            first = np.unique(target[taken][order], return_index=True)[1]
            losers = np.setdiff1d(taken, taken[order][first])
            for at in losers.tolist():
                lines.append(
                    f"{ids[at]}: {'/'.join(self._first[target[at]])} went to"
                    " another row of the catalogue"
                )
            conflict[losers] = True
            target[losers], how[losers] = -1, NEW

        open_ = np.ones(len(known), bool)
        open_[target[target >= 0]] = False
        free = np.flatnonzero(target < 0)
        row, key = self._pairs(rows, free, known, open_)
        if row.size:
            score = self.score(rows, row, known, key)
            kept = assign(row, key, score)
            target[row[kept]], how[row[kept]] = key[kept], POSITION

        foreign = self._foreign_oids(oids, target)
        found = [self._first[t] if t >= 0 else None for t in target.tolist()]
        at = np.maximum(target, 0)
        ra = np.where(target >= 0, known.ra[at] if len(known) else 0, rows.ra)
        dec = np.where(target >= 0, known.dec[at] if len(known) else 0, rows.dec)
        cluster = self._add(catalogue, ids, keys, claims, target, rows)
        minting = cluster if stars is None else cluster[~stars]
        self._minting.update(minting.tolist())
        if lines:
            logger.info(
                "%s: %d cluster match conflicts", "/".join(catalogue), len(lines)
            )
            for line in lines:
                logger.debug("cluster match: %s", line)
        return Matched(
            found, how.astype(str), conflict, foreign, cluster, ra, dec, lines
        )

    def named(
        self, names: Sequence[str], catalogues: Collection[tuple[str, str]]
    ) -> CrossId | None:
        """The first id of the cluster that the first name of `names` to
        reach a cluster reaches, None when that name reaches two or none
        does. Only the clusters that one of `catalogues` minted count."""
        for name in spelling(pa.array(names, pa.string())).to_pylist():
            reached = {
                at
                for at in self._by_key.get(name or "", set())
                if self._first[at][:2] in catalogues
            }
            if len(reached) == 1:
                return self._first[next(iter(reached))]
            if reached:
                return None
        return None

    def holds(
        self,
        names: pa.ListArray,
        own: Sequence[CrossId],
        ra: np.ndarray,
        dec: np.ndarray,
    ) -> np.ndarray:
        """Whether each row is a cluster that mints: its names reach one
        cluster and it sits within its radius, at least MIN_RADIUS, or it
        sits within COINCIDENT of a globular cluster. `own` is each row's id.
        Associations and moving groups reach nothing: they span degrees, and
        dwarf galaxies share their constellations' names. A cluster of
        another galaxy reaches no row that shares a name with that galaxy's
        own row, which an earlier call or this one gave: a nucleus can take
        its galaxy's name. Nor does a globular cluster reach any row by
        position within NUCLEUS of that row, or before a call gave a placed
        row of each of its hosts: another catalogue can centre a galaxy on
        its nucleus."""
        keys, _ = _row_keys(names, np.zeros(len(names), np.int64))
        hosts = set().union(*self._hosts.values())
        for at, mine in enumerate(own):
            if mine in hosts:
                self._host_names[mine] |= keys[at]
                if np.isfinite(ra[at]) and np.isfinite(dec[at]):
                    self._host_places.setdefault(mine, (float(ra[at]), float(dec[at])))

        def reaches(cluster: int, given: set[str]) -> bool:
            return (
                cluster in self._minting
                and cluster not in self._loose
                and not any(
                    given & self._host_names.get(h, set())
                    for h in self._hosts.get(cluster, ())
                )
            )

        cluster = np.full(len(names), -1, np.int64)
        for at, given in enumerate(keys):
            reached = {
                c for k in given for c in self._by_key.get(k, ()) if reaches(c, given)
            }
            if len(reached) == 1:
                cluster[at] = reached.pop()
        known = self._known()
        hit = np.flatnonzero(cluster >= 0)
        found = known.take(cluster[hit])
        apart = sky.separation(ra[hit], dec[hit], found.ra, found.dec) / 3600
        inside = np.zeros(len(names), bool)
        inside[hit] = apart <= self._radius(found, clash=True)
        globular = np.array(
            [c for c in sorted(self._globular) if self._off_nuclei(c, known)],
            np.int64,
        )
        free = np.flatnonzero(~inside & np.isfinite(ra) & np.isfinite(dec))
        if not globular.size or not free.size:
            return inside
        tree = KDTree(unit_vectors(known.ra[globular], known.dec[globular]))
        near = tree.query_ball_point(
            unit_vectors(ra[free], dec[free]),
            2 * np.sin(np.radians(COINCIDENT / 3600) / 2),
        )
        for at, candidates in zip(free.tolist(), near):
            inside[at] = any(reaches(int(globular[k]), keys[at]) for k in candidates)
        return inside

    def _off_nuclei(self, cluster: int, known: Astrometry) -> bool:
        """Whether the cluster is farther than NUCLEUS from the centre of
        each of its hosts, all of which `holds` placed."""
        hosts = self._hosts.get(cluster, set())
        if not hosts:
            return True
        if not hosts <= self._host_places.keys():
            return False
        places = [self._host_places[h] for h in hosts]
        ra, dec = (np.array(values) for values in zip(*places))
        apart = sky.separation(known.ra[cluster], known.dec[cluster], ra, dec)
        return bool((apart > NUCLEUS).all())

    def _foreign_oids(self, oids: np.ndarray, target: np.ndarray) -> np.ndarray:
        """Whether each row's SIMBAD object is also that of another cluster,
        of an earlier catalogue or of another row, so that its link would
        join the two."""
        # A new row is a cluster of its own.
        cluster = np.where(target >= 0, target, -1 - np.arange(target.size))
        clusters_of: dict[int, set[int]] = defaultdict(set)
        for at in np.flatnonzero(oids).tolist():
            clusters_of[int(oids[at])].add(int(cluster[at]))
        foreign = np.zeros(oids.size, bool)
        for at in np.flatnonzero(oids).tolist():
            oid = int(oids[at])
            holders = self._by_key.get(_oid_key(oid), set()) | clusters_of[oid]
            foreign[at] = bool(holders - {int(cluster[at])})
        return foreign

    def _add(
        self,
        catalogue: tuple[str, str],
        ids: Sequence[str],
        keys: list[set[str]],
        claims: Sequence[CrossId | None],
        target: np.ndarray,
        rows: Astrometry,
    ) -> np.ndarray:
        """Add the rows to their clusters, the new ones as clusters of their
        own, and give each row's cluster."""
        new = np.flatnonzero(target < 0)
        start = len(self._first)
        target = target.copy()
        target[new] = start + np.arange(new.size)
        self._first += [(*catalogue, ids[at]) for at in new.tolist()]
        self._names += [set() for _ in range(new.size)]
        self._astrometry.append(rows.take(new))
        for at, cluster in enumerate(target.tolist()):
            for key in keys[at]:
                self._by_key[key].add(cluster)
            self._names[cluster] |= keys[at]
            if rows.globular[at]:
                self._globular.add(cluster)
            if rows.moving_group[at] or rows.association[at]:
                self._loose.add(cluster)
            if rows.host[at] is not None:
                self._hosts[cluster].add(rows.host[at])
            self._by_id[(*catalogue, ids[at])] = cluster
            claim = claims[at]
            if claim is not None:
                self._by_id.setdefault(claim, cluster)
        return target

    def kinds(self, cluster: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Whether a globular cluster row, and whether a row with a host
        galaxy, joined each cluster so far."""
        return (
            np.isin(cluster, list(self._globular)),
            np.isin(cluster, list(self._hosts)),
        )


def _row_keys(
    names: pa.ListArray, oids: np.ndarray
) -> tuple[list[set[str]], list[str | None]]:
    """The spelled names and the SIMBAD object of each row, and its first
    name spelled."""
    spelled = spelling(pc.list_flatten(names)).to_pylist()
    owner = pc.list_parent_indices(names).to_numpy()
    keys: list[set[str]] = [set() for _ in range(len(names))]
    first: list[str | None] = [None] * len(names)
    for at, name in zip(owner.tolist(), spelled):
        if name:
            keys[at].add(name)
            first[at] = first[at] or name
    for at in np.flatnonzero(oids).tolist():
        keys[at].add(_oid_key(int(oids[at])))
    return keys, first


def _empty() -> Astrometry:
    nothing = np.zeros(0)
    return Astrometry(
        *([nothing] * 9), *([np.zeros(0, bool)] * 3), np.zeros(0, object), nothing
    )
