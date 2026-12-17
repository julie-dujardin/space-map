"""One ID per nebula across the nebula catalogues.

The matcher takes the catalogues in their pass order. It keeps the nebulae
of the catalogues before, and matches each row of the next catalogue to at
most one of them:

1. A claim: the row's catalogue names the nebula's id in another catalogue.
   The row's names that another nebula holds stay that nebula's: the
   claimed nebula does not take them.
2. A name: a name of the row, in the spelling of `idents.spelling`, or its
   SIMBAD object, is a name or the SIMBAD object of exactly one nebula. A
   row whose names reach two nebulae is a conflict and goes on to step 3. A
   name match farther apart than CLASH_RADII times the larger extent, and
   than CLASH_FLOOR, is two nebulae that share a name: a conflict too, as
   is one that joins a cloud to a nebula of light (`classes_named_alike`).
   A nebula kept `apart` from the row is no candidate, here and in step 3.
3. A position: each is within the extent of the other, plus their combined
   position error; their extents differ by at most SIZE_RATIO where both
   are known; their classes agree (`classes_agree`); and they are not kept
   `apart`. A row with no extent is a point.

Each nebula takes at most one row of a catalogue. Of two rows of a catalogue
that claim or name one nebula, the row whose first name is a name of the
nebula wins, then the better position score; the other goes on to step 3.
Position pairs are kept by best score, mutually (`match.assign`). A row that
matches nothing is a new nebula. Its rows give it their names. Its point,
extent and class stay those of its first row: the minting catalogue's.

A bright nebula whose extent is at least INVENTORY_RADIUS is in the
inventory (`inventory`): the big objects whose point is a choice. Its point
is its first row's, which for a remnant of Green's is "a point within the
boundary", and the rows of later catalogues match it there.

A name of `parts` names a part of a nebula: the Veil's NGC 6960, the
Rosette's NGC 2238. Such a name never reaches the whole. A row that gives
one joins the nebula that another row of that part made, else matches by
its other names, else by position, else is a new nebula: that part, whose
parent is the nebula that holds the whole's name (`part_parents`). A row
named after a part that matches another nebula is that nebula under the
part's name: LBN 191, "NGC 6960", is the whole Cygnus Loop by its size and
centre. Its SIMBAD object is the part's, so it links none.

A row links its SIMBAD object only when no other nebula links it. A row
whose link is dropped gives its nebula no SIMBAD key.

The pass rows claim the id of the first row of their nebula, so the engine
joins them, and a matched row stages at its nebula's point.
"""

import logging
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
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

PLANETARY = "planetary nebula"
REMNANT = "supernova remnant"
HII = "H II region"
REFLECTION = "reflection nebula"
DARK = "dark nebula"
MOLECULAR = "molecular cloud"
HERBIG_HARO = "Herbig-Haro object"
# A catalogue row that says only that it is a nebula: a bright nebula of
# unknown kind (LBN, Cederblad).
NEBULA = "nebula"
# The classes of light that a generic nebula can be.
BRIGHT = frozenset({PLANETARY, REMNANT, HII, REFLECTION})
# Clouds whose centre is that of a map's extinction or emission, no choice.
CLOUDS = frozenset({DARK, MOLECULAR})

# The largest ratio of the extents of one nebula in two catalogues.
SIZE_RATIO = 3.0
# deg. A bright nebula of this extent or more is in the inventory. Simeis 147,
# the smallest of the spec's big objects, has Green's 180′ diameter.
INVENTORY_RADIUS = 1.5
# A name match this many extents apart, and farther than CLASH_FLOOR (deg),
# is two nebulae with one name.
CLASH_RADII = 3.0
CLASH_FLOOR = 0.5


def classes_agree(row: np.ndarray, key: np.ndarray) -> np.ndarray:
    """Whether the classes of each pair agree: equal, or a generic nebula and
    a class of light."""
    bright = np.array(sorted(BRIGHT), object)
    return (row == key) | (
        ((row == NEBULA) & np.isin(key, bright))
        | ((key == NEBULA) & np.isin(row, bright))
    )


def classes_named_alike(row: np.ndarray, key: np.ndarray) -> np.ndarray:
    """Whether a name can join each pair: classes that agree, or two classes
    of light, which the older lists confuse (Sharpless lists planetary
    nebulae among its H II regions). A cloud and a nebula of light are two
    objects."""
    light = np.array(sorted(BRIGHT | {NEBULA}), object)
    return classes_agree(row, key) | (np.isin(row, light) & np.isin(key, light))


@dataclass(frozen=True)
class Sky:
    """The point, the extent and the class of each nebula of a catalogue."""

    ra: np.ndarray
    dec: np.ndarray
    # deg. The semi-major extent, NaN where unknown.
    radius: np.ndarray
    # deg. The position error.
    error: np.ndarray
    classes: np.ndarray

    @classmethod
    def of(
        cls,
        ra: np.ndarray,
        dec: np.ndarray,
        radius: np.ndarray,
        error: float | np.ndarray,
        classes: str | Sequence[str],
    ) -> Sky:
        """Arrays of the rows from scalars or sequences; `error` in deg. An
        extent of 0 is below the catalogue's precision, so it is unknown."""
        n = len(ra)
        given = [classes] * n if isinstance(classes, str) else list(classes)
        radius = np.asarray(radius, float)
        return cls(
            np.asarray(ra, float),
            np.asarray(dec, float),
            np.where(radius > 0, radius, np.nan),
            np.broadcast_to(np.asarray(error, float), (n,)).copy(),
            np.array(given, object),
        )

    @classmethod
    def concat(cls, parts: Sequence[Sky]) -> Sky:
        return cls(
            *(
                np.concatenate([getattr(p, name) for p in parts])
                for name in cls.__dataclass_fields__
            )
        )

    def take(self, at: np.ndarray) -> Sky:
        return Sky(*(getattr(self, name)[at] for name in self.__dataclass_fields__))

    def __len__(self) -> int:
        return self.ra.size


class Matched(NamedTuple):
    """The nebula of each row of a catalogue."""

    # The id that the row claims: the first id of its nebula, None for a new
    # nebula.
    claims: list[CrossId | None]
    # CLAIM, NAME, POSITION or NEW.
    how: np.ndarray
    # Whether the row's claim or names reached a nebula that it did not get.
    conflict: np.ndarray
    # Whether the row's SIMBAD object is another nebula's, so that the row
    # links none: another nebula links it, or the row names a part that it
    # is not.
    foreign_oid: np.ndarray
    # The index of the row's nebula in the matcher.
    nebula: np.ndarray
    # The point of the row's nebula, its first row's (deg).
    ra: np.ndarray
    dec: np.ndarray
    lines: list[str]

    def counts(self) -> dict[str, int]:
        found = {how: int((self.how == how).sum()) for how in (CLAIM, NAME, POSITION)}
        found[NEW] = int((self.how == NEW).sum())
        found["conflicts"] = int(self.conflict.sum())
        return found


class Reached(NamedTuple):
    """The nebula that the names of each row of a value catalogue reach."""

    # The first id of the row's nebula, None where its names reach none.
    claims: list[CrossId | None]
    # The point of the row's nebula (deg), NaN where none.
    ra: np.ndarray
    dec: np.ndarray
    # Whether a name of the row reaches two nebulae.
    conflict: np.ndarray


class Part(NamedTuple):
    """A nebula that is a part of another."""

    part: CrossId
    whole: CrossId


class Big(NamedTuple):
    """A nebula of the inventory."""

    first: CrossId
    name: str | None
    ra: float
    dec: float
    radius: float
    nebula_class: str


# The key of a SIMBAD object among a nebula's names: no name starts so.
_OID_KEY = "\0oid "


def _oid_key(oid: int) -> str:
    return f"{_OID_KEY}{oid}"


def _spelled(names: Mapping[str, str]) -> dict[str, str]:
    keys = list(names)
    found = spelling(pa.array(keys + list(names.values()), pa.string())).to_pylist()
    return dict(zip(found[: len(keys)], found[len(keys) :]))


@dataclass
class NebulaMatcher:
    """The nebulae of the catalogues matched so far, one per ID. `parts`
    maps the name of a part to the name of its whole."""

    parts: Mapping[str, str] = field(default_factory=dict)
    size_ratio: float = SIZE_RATIO
    _first: list[CrossId] = field(default_factory=list)
    _sky: list[Sky] = field(default_factory=list)
    # The first name of each nebula, as its first row gives it.
    _labels: list[str | None] = field(default_factory=list)
    _by_key: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    # The keys of each nebula, in the order of the rows that gave them.
    _names: list[dict[str, None]] = field(default_factory=list)
    _by_id: dict[CrossId, int] = field(default_factory=dict)
    # The classes that the catalogues of each nebula's rows keep `apart`.
    _kept: list[set[str]] = field(default_factory=list)
    # The nebula that each part name made, and the whole of each such nebula.
    _by_part: dict[str, int] = field(default_factory=dict)
    _whole_of: dict[int, str] = field(default_factory=dict)
    _spelled_parts: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        self._spelled_parts = _spelled(self.parts)

    def _known(self) -> Sky:
        if not self._sky:
            empty = np.zeros(0)
            return Sky(empty, empty, empty, empty, np.zeros(0, object))
        return Sky.concat(self._sky)

    def score(
        self, rows: Sky, row: np.ndarray, known: Sky, key: np.ndarray
    ) -> np.ndarray:
        """The score of each pair (row[i], key[i]), lower is better, NaN where
        the pair does not match by position."""
        a, b = rows.take(row), known.take(key)
        apart = sky.separation(a.ra, a.dec, b.ra, b.dec) / 3600
        reach = np.fmin(np.nan_to_num(a.radius), np.nan_to_num(b.radius))
        reach += np.hypot(a.error, b.error)
        ratio = np.fmax(a.radius, b.radius) / np.fmin(a.radius, b.radius)
        ok = (apart <= reach) & ~(ratio > self.size_ratio)
        ok &= classes_agree(a.classes, b.classes)
        size_term = np.nan_to_num(np.log(ratio) / np.log(self.size_ratio))
        return np.where(ok, (apart / reach) ** 2 + size_term**2, np.nan)

    def _kept_apart(
        self,
        rows: Sky,
        row: np.ndarray,
        known: Sky,
        key: np.ndarray,
        apart: Collection[str],
    ) -> np.ndarray:
        """Whether each pair (row[i], key[i]) is kept apart, both ways: the
        nebula's class is in the row catalogue's `apart`, or the row's class
        is in the `apart` of a catalogue that holds the nebula."""
        theirs = [
            c in self._kept[k]
            for c, k in zip(rows.classes[row], key.tolist(), strict=True)
        ]
        return np.isin(known.classes[key], list(apart)) | np.array(theirs, bool)

    def _pairs(
        self,
        rows: Sky,
        free: np.ndarray,
        known: Sky,
        open_: np.ndarray,
        apart: Collection[str],
    ) -> tuple[np.ndarray, np.ndarray]:
        """Row and key of each pair of a free row and an open nebula close
        enough to match by position, the row's extent and both errors, and
        not kept apart."""
        keys = np.flatnonzero(open_)
        if not free.size or not keys.size:
            empty = np.zeros(0, np.int64)
            return empty, empty
        tree = KDTree(unit_vectors(known.ra[keys], known.dec[keys]))
        reach = np.nan_to_num(rows.radius[free]) + rows.error[free]
        reach += known.error[keys].max()
        found = tree.query_ball_point(
            unit_vectors(rows.ra[free], rows.dec[free]),
            2 * np.sin(np.radians(np.fmin(reach, 180)) / 2),
        )
        row = np.repeat(free, [len(f) for f in found])
        key = keys[np.concatenate([np.asarray(f, np.int64) for f in found])]
        kept = self._kept_apart(rows, row, known, key, apart)
        return row[~kept], key[~kept]

    def match(
        self,
        catalogue: tuple[str, str],
        ids: Sequence[str],
        names: pa.ListArray,
        oids: np.ndarray,
        claims: Sequence[CrossId | None],
        rows: Sky,
        apart: Collection[str] = (),
    ) -> Matched:
        """Match the rows of the next catalogue, then add them: each row to
        its nebula, or as a new nebula. `names` lists the names of each row,
        its first name first, `oids` gives its SIMBAD object or 0, `claims`
        the id of another catalogue that the row's catalogue gives it.
        `apart` lists the classes that the catalogue keeps from its rows, both
        ways (`_kept_apart`)."""
        n = len(ids)
        known = self._known()
        target = np.full(n, -1, np.int64)
        how = np.full(n, NEW, object)
        conflict = np.zeros(n, bool)
        lines: list[str] = []
        keys, first, parts = self._row_keys(names)

        def candidates(at: int, found: Collection[int]) -> set[int]:
            """The nebulae of `found` not kept apart from row `at`."""
            key = np.array(sorted(found), np.int64)
            kept = self._kept_apart(rows, np.full(key.size, at), known, key, apart)
            return set(key[~kept].tolist())

        for at in range(n):
            claim = claims[at]
            if claim is not None and claim in self._by_id:
                target[at], how[at] = self._by_id[claim], CLAIM
                continue
            part = parts[at]
            if part in self._by_part and candidates(at, {self._by_part[part]}):
                target[at], how[at] = self._by_part[part], NAME
                continue
            # The SIMBAD object of a row that names a part is the part's.
            looked = set(keys[at])
            if part is None and oids[at]:
                looked.add(_oid_key(int(oids[at])))
            reached = candidates(
                at, set().union(*(self._by_key.get(k, ()) for k in looked))
            )
            if len(reached) == 1:
                target[at], how[at] = reached.pop(), NAME
            elif reached:
                conflict[at] = True
                lines.append(
                    f"{ids[at]}: its names reach {len(reached)} nebulae,"
                    f" {', '.join('/'.join(self._first[k]) for k in sorted(reached))}"
                )

        named = np.flatnonzero(how == NAME)
        if named.size:
            a, b = rows.take(named), known.take(target[named])
            gap = sky.separation(a.ra, a.dec, b.ra, b.dec) / 3600
            extent = np.nan_to_num(np.fmax(a.radius, b.radius))
            far = (gap > CLASH_RADII * extent) & (gap > CLASH_FLOOR)
            unlike = ~classes_named_alike(a.classes, b.classes)
            for at, is_far, other in zip(
                named[far | unlike].tolist(),
                far[far | unlike],
                b.classes[far | unlike],
                strict=True,
            ):
                why = "which is elsewhere" if is_far else f"a {other}"
                lines.append(
                    f"{ids[at]}: its name reaches"
                    f" {'/'.join(self._first[target[at]])}, {why}"
                )
            clash = named[far | unlike]
            conflict[clash] = True
            target[clash], how[clash] = -1, NEW

        # A contested nebula goes to the row that it names first, then by
        # position.
        taken = np.flatnonzero(target >= 0)
        if taken.size:
            score = self.score(rows, taken, known, target[taken])
            own = np.array(
                [first[at] in self._names[target[at]] for at in taken.tolist()]
            )
            order = np.lexsort(
                (taken, np.nan_to_num(score, nan=np.inf), ~own, target[taken])
            )
            winners = np.unique(target[taken][order], return_index=True)[1]
            losers = np.setdiff1d(taken, taken[order][winners])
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
        row, key = self._pairs(rows, free, known, open_, apart)
        if row.size:
            score = self.score(rows, row, known, key)
            kept = assign(row, key, score)
            target[row[kept]], how[row[kept]] = key[kept], POSITION

        # A row that names a part and joins another nebula links nothing.
        not_part = np.array(
            [
                part is not None and t >= 0 and self._by_part.get(part) != t
                for part, t in zip(parts, target.tolist(), strict=True)
            ],
            bool,
        )
        own = np.where(not_part, 0, oids)
        linked = np.where(self._foreign_oids(own, target), 0, own)
        found = [self._first[t] if t >= 0 else None for t in target.tolist()]
        at = np.maximum(target, 0)
        ra = np.where(target >= 0, known.ra[at] if len(known) else 0, rows.ra)
        dec = np.where(target >= 0, known.dec[at] if len(known) else 0, rows.dec)
        for at in np.flatnonzero(how == CLAIM).tolist():
            keys[at] = {
                k for k in keys[at] if not self._by_key.get(k, set()) - {target[at]}
            }
        labels = [list(found) for found in names.to_pylist()]
        for row in np.flatnonzero(linked).tolist():
            keys[row].add(_oid_key(int(linked[row])))
        nebula = self._add(
            catalogue, ids, keys, claims, parts, labels, target, rows, apart
        )
        if lines:
            logger.info(
                "%s: %d nebula match conflicts", "/".join(catalogue), len(lines)
            )
            for line in lines:
                logger.debug("nebula match: %s", line)
        return Matched(
            found,
            how.astype(str),
            conflict,
            (oids != 0) & (linked == 0),
            nebula,
            ra,
            dec,
            lines,
        )

    def _row_keys(
        self, names: pa.ListArray
    ) -> tuple[list[set[str]], list[str | None], list[str | None]]:
        """The spelled names of each row, its first name spelled, and the part
        that it names. A part's name is no key."""
        spelled = spelling(pc.list_flatten(names)).to_pylist()
        owner = pc.list_parent_indices(names).to_numpy()
        keys: list[set[str]] = [set() for _ in range(len(names))]
        first: list[str | None] = [None] * len(names)
        parts: list[str | None] = [None] * len(names)
        for at, name in zip(owner.tolist(), spelled):
            if not name:
                continue
            first[at] = first[at] or name
            if name in self._spelled_parts:
                parts[at] = parts[at] or name
            else:
                keys[at].add(name)
        return keys, first, parts

    def _foreign_oids(self, oids: np.ndarray, target: np.ndarray) -> np.ndarray:
        """Whether each row's SIMBAD object is also that of another nebula,
        of an earlier catalogue or of another row, so that its link would
        join the two."""
        # A new row is a nebula of its own.
        nebula = np.where(target >= 0, target, -1 - np.arange(target.size))
        nebulae_of: dict[int, set[int]] = defaultdict(set)
        for at in np.flatnonzero(oids).tolist():
            nebulae_of[int(oids[at])].add(int(nebula[at]))
        foreign = np.zeros(oids.size, bool)
        for at in np.flatnonzero(oids).tolist():
            oid = int(oids[at])
            holders = self._by_key.get(_oid_key(oid), set()) | nebulae_of[oid]
            foreign[at] = bool(holders - {int(nebula[at])})
        return foreign

    def _add(
        self,
        catalogue: tuple[str, str],
        ids: Sequence[str],
        keys: list[set[str]],
        claims: Sequence[CrossId | None],
        parts: list[str | None],
        labels: list[list[str]],
        target: np.ndarray,
        rows: Sky,
        apart: Collection[str],
    ) -> np.ndarray:
        """Add the rows to their nebulae, the new ones as nebulae of their
        own, and give each row's nebula. A new row that names a part makes
        that part."""
        new = np.flatnonzero(target < 0)
        start = len(self._first)
        target = target.copy()
        target[new] = start + np.arange(new.size)
        self._first += [(*catalogue, ids[at]) for at in new.tolist()]
        self._labels += [labels[at][0] if labels[at] else None for at in new.tolist()]
        self._names += [{} for _ in range(new.size)]
        self._kept += [set() for _ in range(new.size)]
        self._sky.append(rows.take(new))
        for at in new.tolist():
            part = parts[at]
            if part is not None:
                self._by_part[part] = int(target[at])
                self._whole_of[int(target[at])] = self._spelled_parts[part]
        for at, nebula in enumerate(target.tolist()):
            self._kept[nebula].update(apart)
            for key in keys[at]:
                self._by_key[key].add(nebula)
            self._names[nebula].update(dict.fromkeys(sorted(keys[at])))
            self._by_id[(*catalogue, ids[at])] = nebula
            claim = claims[at]
            if claim is not None:
                self._by_id.setdefault(claim, nebula)
        return target

    def reach(
        self, names: Sequence[Sequence[str]], classes: Collection[str]
    ) -> Reached:
        """The nebula of `classes` that each row's names reach, for a
        catalogue that adds values and mints nothing. The first name that
        reaches one nebula, by a name or as a part, gives it. A name that
        reaches two is a conflict and the row reaches none."""
        known = self._known()
        allowed = np.isin(known.classes, list(classes))
        flat = [name for given in names for name in given]
        spelled = iter(spelling(pa.array(flat, pa.string())).to_pylist())
        claims: list[CrossId | None] = []
        conflict = np.zeros(len(names), bool)
        at = np.full(len(names), -1, np.int64)
        for row, given in enumerate(names):
            for key in [next(spelled) for _ in given]:
                if not key or at[row] >= 0 or conflict[row]:
                    continue
                held = set(self._by_key.get(key, set()))
                if key in self._by_part:
                    held.add(self._by_part[key])
                held = {n for n in held if allowed[n]}
                if len(held) == 1:
                    at[row] = held.pop()
                elif held:
                    conflict[row] = True
            claims.append(self._first[at[row]] if at[row] >= 0 else None)
        ok = at >= 0
        pick = np.maximum(at, 0)
        ra = np.where(ok, known.ra[pick], np.nan) if known.ra.size else at * np.nan
        dec = np.where(ok, known.dec[pick], np.nan) if known.ra.size else at * np.nan
        return Reached(claims, ra, dec, conflict)

    def named(self, classes: Collection[str]) -> list[tuple[CrossId, list[str]]]:
        """The first id and the spelled names of each nebula of `classes`, those
        of its first catalogue first, without its SIMBAD keys."""
        known = self._known()
        return [
            (
                self._first[at],
                [n for n in self._names[at] if not n.startswith(_OID_KEY)],
            )
            for at in np.flatnonzero(np.isin(known.classes, list(classes))).tolist()
        ]

    def part_links(self) -> list[Part]:
        """The parts and their wholes, once every catalogue has matched. A
        whole's name that reaches no nebula, or two, gives no link."""
        found = []
        for nebula, whole in sorted(self._whole_of.items()):
            holders = self._by_key.get(whole, set()) - {nebula}
            if len(holders) == 1:
                found.append(Part(self._first[nebula], self._first[holders.pop()]))
            else:
                logger.warning(
                    "nebula parts: %s names a part of %s, which %d nebulae hold",
                    "/".join(self._first[nebula]),
                    whole,
                    len(holders),
                )
        return found

    def inventory(self) -> list[Big]:
        """The bright nebulae of INVENTORY_RADIUS or more, largest first."""
        known = self._known()
        big = np.nan_to_num(known.radius) >= INVENTORY_RADIUS
        big = np.flatnonzero(big & ~np.isin(known.classes, list(CLOUDS)))
        big = big[np.argsort(-known.radius[big], kind="stable")]
        return [
            Big(
                self._first[at],
                self._labels[at],
                float(known.ra[at]),
                float(known.dec[at]),
                float(known.radius[at]),
                str(known.classes[at]),
            )
            for at in big.tolist()
        ]

    def __len__(self) -> int:
        return len(self._first)
