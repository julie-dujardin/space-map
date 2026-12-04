"""One ID per cluster of galaxies across the cluster catalogues.

The matcher takes the catalogues in their pass order. It keeps the clusters
of the catalogues before, and matches each row of the next catalogue to at
most one of them:

1. A claim: the row's catalogue names the cluster's id in another catalogue.
2. A name: a name of the row (`cluster_name`), or its SIMBAD object, is a
   name or the SIMBAD object of exactly one cluster at the same redshift.
   A name that reaches two clusters at the row's redshift, one at another
   redshift, or one farther than CLASH_R500 radii is a conflict, and the row
   goes on to step 3.
3. A position: the row is within F_R500 radii of the cluster and at the same
   redshift. The radius is the larger R500 of the two, else DEFAULT_R500, as
   an angle at the cluster's redshift. A row or a cluster with no redshift
   matches no position.

Redshifts agree within Z_TOLERANCE and N_SIGMA times their combined errors,
in the CMB frame. Each cluster takes at most one row of a catalogue: a claim
first, then the row whose first name is a name of the cluster, then the best
score. Position pairs are kept by best score, mutually (`match.assign`). A
row that matches nothing is a new cluster. A cluster keeps the keys of all
its rows. Its centre, redshift and R500 come from its rows in the source
order of the Galaxy group table.

`groups` then gives each cluster the group of galaxies (`GROUP_KEY`) whose
centre and redshift fall inside it by the rule of step 3: the group with the
most galaxies first, then the best score. A group is at most one cluster.
`more_groups` gives a cluster the other groups inside its reach, as its
members.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import pyarrow as pa
from scipy.spatial import KDTree

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.idents import spelling
from space_map_data.extrasolar.match import assign
from space_map_data.extrasolar.tables import GALAXY_GROUP

logger = logging.getLogger(__name__)

CrossId = tuple[str, str, str]
CLAIM, NAME, POSITION, NEW = "claim", "name", "position", "new"
# The radius of a match in R500, and of a name clash. Of the rows of two
# catalogues that share a name, 95% sit within 0.66 R500 and 99% within 1.13.
# With one catalogue moved 3° in dec, 6 pairs fall within 1 R500 and
# 1,500 km/s, against 780 pairs that share no name.
F_R500 = 1.0
CLASH_R500 = 5.0
# Mpc. The R500 of a cluster that no catalogue gives one: the median of the
# MCXC-II clusters with an Abell name (16th to 84th percentile 0.72 to 1.07).
DEFAULT_R500 = 0.9
# km/s. Two redshifts agree within this, or N_SIGMA of their errors. Of the
# pairs with a name in common at the same place, 68% agree within 450 km/s.
Z_TOLERANCE = 1500.0
N_SIGMA = 3.0
# deg. The largest radius of the position search.
MAX_RADIUS = 5.0
# The rank of a value that no row gave yet: after every source.
UNRANKED = 1_000
# Abell's clusters: ACO 1656, Abell 1656, A1656, A 1656 A (a component
# along the line of sight), ACO S 373, AS373, S0373.
_ABELL = re.compile(r"^(?:ACO|ABELL|ABCG|A)\s*0*(\d{1,4})\s*([A-GNSW]?)$")
_SUPPLEMENTARY = re.compile(r"^(?:ACO\s*S|ABELL\s*S|AS|S)\s*0*(\d{1,4})\s*([A-G]?)$")


def cluster_name(name: str) -> str:
    """The name in the form that the catalogues share. Abell's clusters take
    SIMBAD's form, `ACO 1656` and `ACO S 373`, with a component letter."""
    text = " ".join(name.upper().split())
    if found := _SUPPLEMENTARY.match(text):
        return f"ACO S {int(found[1])}" + (f" {found[2]}" if found[2] else "")
    if found := _ABELL.match(text):
        return f"ACO {int(found[1])}" + (f" {found[2]}" if found[2] else "")
    return name


class Rows(NamedTuple):
    """The rows of one catalogue as the matcher sees them. NaN where
    unknown."""

    ids: list[str]
    # The names of each row, in any spelling.
    names: list[list[str]]
    # The SIMBAD object of each row, 0 for none.
    oids: np.ndarray
    # The id of another catalogue that the row's catalogue gives it.
    claims: list[CrossId | None]
    ra: np.ndarray
    dec: np.ndarray
    # Heliocentric, with its error.
    z: np.ndarray
    z_error: np.ndarray
    # Mpc.
    r500: np.ndarray


class Matched(NamedTuple):
    """The cluster of each row of a catalogue."""

    cluster: np.ndarray
    # CLAIM, NAME, POSITION or NEW.
    how: np.ndarray
    # Whether the row's claim or names reached a cluster that it did not get.
    conflict: np.ndarray
    lines: list[str]

    def counts(self) -> dict[str, int]:
        found = {how: int((self.how == how).sum()) for how in (CLAIM, NAME, POSITION)}
        found[NEW] = int((self.how == NEW).sum())
        found["conflicts"] = int(self.conflict.sum())
        return found


def _rank(group: str, source: str) -> int:
    (found,) = [g for g in GALAXY_GROUP.groups if g.name == group]
    return (
        found.sources.index(source) if source in found.sources else len(found.sources)
    )


def radius(r500: np.ndarray, z: np.ndarray) -> np.ndarray:
    """R500 in Mpc as an angle in deg at the redshift z, NaN with no z."""
    size = np.where(np.isfinite(r500), r500, DEFAULT_R500)
    with np.errstate(divide="ignore", invalid="ignore"):
        across = cosmology.comoving(np.asarray(z, float)) / (1 + np.asarray(z, float))
        return np.minimum(np.degrees(size / across), MAX_RADIUS)


def gaps(
    ra: tuple[np.ndarray, np.ndarray],
    dec: tuple[np.ndarray, np.ndarray],
    z: tuple[np.ndarray, np.ndarray],
    error: tuple[np.ndarray, np.ndarray],
    r500: tuple[np.ndarray, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """For pairs of two sides (CMB z): the separation in units of the larger
    R500 at the second side's z, else the first's, and the redshift gap in
    units of the tolerance. NaN where neither side has a z, and a NaN gap
    where one has none."""
    apart = sky.separation(ra[0], dec[0], ra[1], dec[1]) / 3600
    size = radius(np.fmax(*r500), np.where(np.isfinite(z[1]), z[1], z[0]))
    mean = (z[0] + z[1]) / 2
    sigma = np.hypot(np.nan_to_num(error[0]), np.nan_to_num(error[1]))
    allowed = np.hypot(Z_TOLERANCE, N_SIGMA * C * sigma / (1 + mean))
    return apart / size, C * np.abs(z[0] - z[1]) / (1 + mean) / allowed


@dataclass
class GalaxyClusterMatcher:
    """The clusters of the catalogues matched so far, one per ID."""

    first: list[CrossId] = field(default_factory=list)
    # The centre, CMB z and R500 of each cluster, with the rank of the
    # catalogue that gives each (lower first).
    ra: list[float] = field(default_factory=list)
    dec: list[float] = field(default_factory=list)
    z: list[float] = field(default_factory=list)
    z_error: list[float] = field(default_factory=list)
    r500: list[float] = field(default_factory=list)
    _centre_rank: list[int] = field(default_factory=list)
    _z_rank: list[int] = field(default_factory=list)
    _r500_rank: list[int] = field(default_factory=list)
    _keys: list[set[str]] = field(default_factory=list)
    _by_key: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    _by_id: dict[CrossId, int] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.first)

    def arrays(self) -> tuple[np.ndarray, ...]:
        """ra, dec, CMB z, z error and R500 of every cluster."""
        return tuple(
            np.array(values, float)
            for values in (self.ra, self.dec, self.z, self.z_error, self.r500)
        )

    def match(self, source: str, catalogue: tuple[str, str], rows: Rows) -> Matched:
        """Match the rows of the next catalogue, then add them: each row to
        its cluster, or as a new cluster."""
        n = len(rows.ids)
        z = cosmology.cmb_redshift(rows.z, rows.ra, rows.dec)
        known = self.arrays()
        target = np.full(n, -1, np.int64)
        how = np.full(n, NEW, object)
        conflict = np.zeros(n, bool)
        lines: list[str] = []
        keys, first = _row_keys(rows.names, rows.oids)

        def gap(at: np.ndarray, cluster: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return gaps(
                (rows.ra[at], known[0][cluster]),
                (rows.dec[at], known[1][cluster]),
                (z[at], known[2][cluster]),
                (rows.z_error[at], known[3][cluster]),
                (rows.r500[at], known[4][cluster]),
            )

        for at in range(n):
            claim = rows.claims[at]
            if claim is not None and claim in self._by_id:
                target[at], how[at] = self._by_id[claim], CLAIM
                continue
            reached = np.array(
                sorted(set().union(*(self._by_key.get(k, ()) for k in keys[at]))),
                np.int64,
            )
            if not reached.size:
                continue
            apart, dz = gap(np.full(reached.size, at), reached)
            near = reached[~(apart > CLASH_R500) & ~(dz > 1)]
            if near.size == 1:
                target[at], how[at] = near[0], NAME
                continue
            conflict[at] = True
            lines.append(
                f"{rows.ids[at]}: its names reach {reached.size} clusters, of which"
                f" {near.size} at its place and redshift:"
                f" {', '.join('/'.join(self.first[k]) for k in reached[:5])}"
            )

        # A contested cluster takes a claim, then a first name, then the best score.
        taken = np.flatnonzero(target >= 0)
        if taken.size:
            apart, dz = gap(taken, target[taken])
            score = np.nan_to_num(apart**2 + np.nan_to_num(dz) ** 2, nan=np.inf)
            own = np.array(
                [first[at] in self._keys[target[at]] for at in taken.tolist()]
            )
            order = np.lexsort((taken, score, ~own, how[taken] != CLAIM, target[taken]))
            won = np.unique(target[taken][order], return_index=True)[1]
            losers = np.setdiff1d(taken, taken[order][won])
            for at in losers.tolist():
                lines.append(
                    f"{rows.ids[at]}: {'/'.join(self.first[target[at]])} went to"
                    " another row of the catalogue"
                )
            conflict[losers] = True
            target[losers], how[losers] = -1, NEW

        free = np.flatnonzero((target < 0) & np.isfinite(z))
        row, key = self._pairs(
            rows, z, free, np.setdiff1d(np.arange(len(self)), target)
        )
        if row.size:
            apart, dz = gap(row, key)
            ok = (apart <= F_R500) & (dz <= 1)
            score = np.where(ok, apart**2 + dz**2, np.nan)
            kept = assign(row, key, score)
            target[row[kept]], how[row[kept]] = key[kept], POSITION

        cluster = self._add(source, catalogue, rows, z, keys, target)
        if lines:
            logger.info("%s: %d cluster match conflicts", source, len(lines))
            for line in lines:
                logger.debug("galaxy cluster match: %s", line)
        return Matched(cluster, how.astype(str), conflict, lines)

    def _pairs(
        self, rows: Rows, z: np.ndarray, free: np.ndarray, open_: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Row and cluster of each pair within MAX_RADIUS·F_R500 that might
        match by position."""
        known = self.arrays()
        open_ = open_[np.isfinite(known[2][open_])]
        if not free.size or not open_.size:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        tree = KDTree(cosmology.unit_vectors(known[0][open_], known[1][open_]))
        reach = np.fmax(
            radius(rows.r500[free], z[free]),
            np.nanmax(radius(known[4][open_], known[2][open_])),
        )
        chord = 2 * np.sin(np.radians(np.minimum(F_R500 * reach, MAX_RADIUS)) / 2)
        found = tree.query_ball_point(
            cosmology.unit_vectors(rows.ra[free], rows.dec[free]), chord
        )
        sizes = np.array([len(f) for f in found], np.int64)
        row = np.repeat(free, sizes)
        key = open_[np.concatenate([np.asarray(f, np.int64) for f in found])]
        return row, key

    def _add(
        self,
        source: str,
        catalogue: tuple[str, str],
        rows: Rows,
        z: np.ndarray,
        keys: list[set[str]],
        target: np.ndarray,
    ) -> np.ndarray:
        """Add the rows to their clusters, the new ones as clusters of their
        own, and give each row's cluster."""
        ranks = {
            group: _rank(group, source) for group in ("centre", "redshift", "r500")
        }
        target = target.copy()
        for at in range(len(rows.ids)):
            if target[at] < 0:
                target[at] = len(self.first)
                self.first.append((*catalogue, rows.ids[at]))
                self._keys.append(set())
                for values in (self.ra, self.dec, self.z, self.z_error, self.r500):
                    values.append(np.nan)
                for ranked in (self._centre_rank, self._z_rank, self._r500_rank):
                    ranked.append(UNRANKED)
            cluster = int(target[at])
            self._update(cluster, at, rows, z, ranks)
            for key in keys[at]:
                self._by_key[key].add(cluster)
            self._keys[cluster] |= keys[at]
            self._by_id[(*catalogue, rows.ids[at])] = cluster
            claim = rows.claims[at]
            if claim is not None:
                self._by_id.setdefault(claim, cluster)
        return target

    def _update(
        self, cluster: int, at: int, rows: Rows, z: np.ndarray, ranks: dict[str, int]
    ) -> None:
        """Take the row's values where its catalogue ranks before the
        cluster's."""
        if np.isfinite(rows.ra[at]) and ranks["centre"] < self._centre_rank[cluster]:
            self.ra[cluster], self.dec[cluster] = rows.ra[at], rows.dec[at]
            self._centre_rank[cluster] = ranks["centre"]
        if np.isfinite(z[at]) and ranks["redshift"] < self._z_rank[cluster]:
            self.z[cluster], self.z_error[cluster] = z[at], rows.z_error[at]
            self._z_rank[cluster] = ranks["redshift"]
        if np.isfinite(rows.r500[at]) and ranks["r500"] < self._r500_rank[cluster]:
            self.r500[cluster] = rows.r500[at]
            self._r500_rank[cluster] = ranks["r500"]

    def holders(self, oid: int) -> set[int]:
        """The clusters whose rows link the SIMBAD object `oid`."""
        return set(self._by_key.get(_oid_key(oid), ()))

    def groups(
        self,
        keys: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        z: np.ndarray,
        members: np.ndarray,
        free: np.ndarray | None = None,
    ) -> np.ndarray:
        """The group of each cluster, 0 for none: the groups `keys` with their
        centres, CMB z and member counts. Only the clusters of `free` (all
        when none) take one."""
        found = np.zeros(len(self), np.int64)
        known = self.arrays()
        placed = np.isfinite(known[2])
        placed = np.flatnonzero(placed if free is None else placed & free)
        if not placed.size or not keys.size:
            return found
        cluster, group, score = self._inside(placed, known[4][placed], ra, dec, z)
        taken_cluster: set[int] = set()
        taken_group: set[int] = set()
        for at in np.lexsort((score, -members[group])).tolist():
            c, g = int(cluster[at]), int(group[at])
            if c in taken_cluster or g in taken_group:
                continue
            taken_cluster.add(c)
            taken_group.add(g)
            found[c] = keys[g]
        return found

    def more_groups(
        self,
        held: np.ndarray,
        size: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        z: np.ndarray,
    ) -> np.ndarray:
        """The cluster of each group, -1 for none: of the clusters of `held`,
        the one with the best score whose reach holds the group's centre and
        CMB z. `size` is the reach of each cluster in Mpc, NaN for
        DEFAULT_R500."""
        found = np.full(ra.size, -1, np.int64)
        known = self.arrays()
        placed = np.flatnonzero(held & np.isfinite(known[2]))
        if not placed.size or not ra.size:
            return found
        cluster, group, score = self._inside(placed, size[placed], ra, dec, z)
        best = np.full(ra.size, np.inf)
        for c, g, s in zip(cluster.tolist(), group.tolist(), score.tolist()):
            if s < best[g]:
                best[g], found[g] = s, c
        return found

    def _inside(
        self,
        placed: np.ndarray,
        size: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        z: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The pairs of a cluster of `placed` and a group whose centre is
        within F_R500 of the cluster's `size` (Mpc, NaN for DEFAULT_R500) at
        its z and whose CMB z agrees, with their scores."""
        known = self.arrays()
        tree = KDTree(cosmology.unit_vectors(ra, dec))
        reach = F_R500 * radius(size, known[2][placed])
        hits = tree.query_ball_point(
            cosmology.unit_vectors(known[0][placed], known[1][placed]),
            2 * np.sin(np.radians(reach) / 2),
        )
        sizes = np.array([len(h) for h in hits], np.int64)
        cluster = np.repeat(placed, sizes)
        own = np.repeat(size, sizes)
        group = np.concatenate(
            [np.zeros(0, np.int64), *(np.asarray(h, np.int64) for h in hits)]
        )
        nothing = np.full(group.size, np.nan)
        apart, dz = gaps(
            (ra[group], known[0][cluster]),
            (dec[group], known[1][cluster]),
            (z[group], known[2][cluster]),
            (nothing, known[3][cluster]),
            (nothing, own),
        )
        ok = (apart <= F_R500) & (dz <= 1)
        return cluster[ok], group[ok], apart[ok] ** 2 + dz[ok] ** 2


def _oid_key(oid: int) -> str:
    return f"\0oid {oid}"


def _row_keys(
    names: Sequence[Sequence[str]], oids: np.ndarray
) -> tuple[list[set[str]], list[str | None]]:
    """The spelled names and the SIMBAD object of each row, and its first
    name spelled."""
    flat = [cluster_name(name) for given in names for name in given]
    spelled = spelling(pa.array(flat, pa.string())).to_pylist()
    keys: list[set[str]] = [set() for _ in names]
    first: list[str | None] = [None] * len(names)
    at = 0
    for row, given in enumerate(names):
        for name in spelled[at : at + len(given)]:
            if name:
                keys[row].add(name)
                first[row] = first[row] or name
        at += len(given)
    for row in np.flatnonzero(oids).tolist():
        keys[row].add(_oid_key(int(oids[row])))
    return keys, first
