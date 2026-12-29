"""Where the catalogues that claim PGC numbers put each galaxy.

HECATE and Cosmicflows-4 claim the PGC number of each row. The engine finds a
claimed ID only near the row, so two catalogues that put one PGC number far
apart give it to two IDs. A row is misplaced when another of these
catalogues and SIMBAD's object of the number both put the number farther
from the row than LINK_RADIUS and the row's extent, within LINK_RADIUS of
each other. A misplaced row mints nothing and claims nothing; the other
catalogue's row gives the galaxy. Where SIMBAD agrees with neither row, both
stay. A NED-LVS row has no PGC number, so it takes those of its SIMBAD
object, and it is misplaced when each of them is. It drops each SIMBAD link
to a PGC number that one of these catalogues puts far from it: the engine
finds an id only near the row, so such a link would give the number to a
second ID. A Salo 2015 row is dropped when a catalogue puts a PGC number of
its object outside the row's outer isophote (`farthest`).

LVDB and LVG name their galaxies (`Namesakes`). A row is misplaced when its
SIMBAD object is beyond the reach of a link and a row of the other catalogue
links that object: LVG puts Carina II and III 2° north of where LVDB and
SIMBAD have them. It mints nothing and claims nothing. A row claims the row
of the earlier catalogue that shares a name with it within that reach, else
the one that MATCHER pairs with it, also a few extents away at the same
measured distance. A claim joins two IDs, which a position match or a SIMBAD
link never does: SIMBAD knows no name of some dwarfs whose two centres are
1′ apart, and each catalogue has its own name for others (LVG's UMin is
LVDB's Ursa Minor, and its misspelt Columbia I, 5′ off, LVDB's Columba I).
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import (
    LINK_RADIUS,
    PGC,
    Idents,
    spelling,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.match import Pairs, assign
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import floats, map_sorted

logger = logging.getLogger(__name__)

# The share of the smaller extent within which two rows that no name joins
# are one galaxy at agreeing distances (`GalaxyMatcher.distance_share`). LVG
# puts Columbia I 2.6 of it from LVDB's Columba I (5′ north), and dw1323-40
# 3.8 from cena_dw1323-40a. Shares from 4 to 40 join the same four LVG rows,
# these and Lac I and UMa I at 0.3, and no two galaxies: a neighbour in a
# group has a name or a SIMBAD object of its own.
DISTANCE_SHARE = 4.0
MATCHER = replace(rows.MATCHER, distance_share=DISTANCE_SHARE)
# The methods of a distance that is not a measurement of the galaxy itself:
# its group's or host's, a numerical action model of the velocities, a guess
# from the texture of its image. Two neighbours can agree in such a distance.
SHARED_METHODS = (
    distance.HOST,
    distance.MEMBERSHIP,
    distance.NUMERICAL_ACTION,
    distance.TEXTURE,
)


class Positions(NamedTuple):
    """The ICRS position in deg of each galaxy of one catalogue, by PGC
    number."""

    name: str
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray


@dataclass
class Places:
    """The positions of the galaxies of several catalogues. Each is read once,
    at the first call."""

    readers: Sequence[Callable[[], Positions]] = ()
    _read: list[Positions] = field(default_factory=list)

    def _positions(self) -> list[Positions]:
        if not self._read:
            self._read = [read() for read in self.readers]
        return self._read

    def misplaced(
        self,
        name: str,
        pgc: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        idents: Idents,
    ) -> np.ndarray:
        """Whether each row of the catalogue `name` is misplaced. `size` is
        the radius of the row's extent in arcsec, NaN where unknown."""
        reach = np.fmax(LINK_RADIUS, size)
        simbad_ra, simbad_dec = idents.place_of(pgc)
        wrong = np.zeros(len(pgc), bool)
        for other in self._positions():
            if other.name == name:
                continue
            other_ra, other_dec = _place(other, pgc)
            wrong |= (sky.separation(ra, dec, other_ra, other_dec) > reach) & (
                sky.separation(other_ra, other_dec, simbad_ra, simbad_dec)
                <= LINK_RADIUS
            )
        wrong &= sky.separation(ra, dec, simbad_ra, simbad_dec) > reach
        if wrong.any():
            logger.warning(
                "%s: %d rows sit far from where another catalogue and SIMBAD put"
                " their PGC number, so they add nothing: PGC %s",
                name,
                int(wrong.sum()),
                ", ".join(map(str, pgc[wrong][:20].tolist())),
            )
        return wrong

    def numbers(self) -> np.ndarray:
        """The PGC numbers that the catalogues give a place, sorted."""
        given = [p.pgc for p in self._positions()]
        return np.unique(np.concatenate([np.zeros(0, np.int64), *given]))

    def near_links(
        self,
        name: str,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        links: pa.ListArray,
    ) -> pa.ListArray:
        """`links` of the rows of the catalogue `name` without the PGC
        numbers that a catalogue puts farther from the row than LINK_RADIUS
        and its extent. SIMBAD gives some objects the number of another
        galaxy too (MCG+09-19-108 holds PGC 35595 and 39595)."""
        flat, parent, number = _pgc_links(links)
        reach = np.fmax(LINK_RADIUS, size)[parent]
        far = np.zeros(number.size, bool)
        for other in self._positions():
            other_ra, other_dec = _place(other, number)
            far |= sky.separation(ra[parent], dec[parent], other_ra, other_dec) > reach
        if far.any():
            logger.warning(
                "%s: %d SIMBAD links name a PGC number that another catalogue"
                " puts far from the row, so they are dropped: PGC %s",
                name,
                int(far.sum()),
                ", ".join(map(str, number[far][:20].tolist())),
            )
        counts = np.bincount(parent[~far], minlength=len(links))
        offsets = np.concatenate([[0], np.cumsum(counts)]).astype(np.int32)
        return pa.ListArray.from_arrays(
            offsets, flat.filter(pa.array(~far)), mask=links.is_null()
        )

    def farthest(
        self, ra: np.ndarray, dec: np.ndarray, links: pa.ListArray
    ) -> np.ndarray:
        """Arcsec from each row to the farthest place that a catalogue gives a
        PGC number of its `links`, NaN where none gives one."""
        _, parent, number = _pgc_links(links)
        out = np.full(len(links), np.nan)
        for other in self._positions():
            other_ra, other_dec = _place(other, number)
            apart = sky.separation(ra[parent], dec[parent], other_ra, other_dec)
            np.fmax.at(out, parent, apart)
        return out


def _pgc_links(links: pa.ListArray) -> tuple[pa.Array, np.ndarray, np.ndarray]:
    """The flat links, the row of each and its PGC number, 0 for another id."""
    flat = pc.list_flatten(links)
    parent = pc.list_parent_indices(links).to_numpy()
    is_pgc = pc.and_(
        pc.equal(flat.field("catalogue"), PGC[0]),
        pc.equal(flat.field("release"), PGC[1]),
    ).to_numpy(zero_copy_only=False)
    texts = flat.field("catalogue_id").to_pylist()
    number = np.array([int(t) if p else 0 for t, p in zip(texts, is_pgc)], np.int64)
    return flat, parent, number


def _place(positions: Positions, pgc: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The position of each PGC number in `positions`, NaN where it has none."""
    order = np.argsort(positions.pgc)
    keys = positions.pgc[order]
    return (
        map_sorted(keys, positions.ra[order], pgc, np.nan),
        map_sorted(keys, positions.dec[order], pgc, np.nan),
    )


@dataclass
class Namesakes:
    """The catalogues that name their galaxies, in pass order, each with the
    reader of its staged rows."""

    catalogues: Sequence[tuple[Source, Callable[[], pa.Table]]] = ()
    # The catalogue ids of the pass rows of each catalogue, by source name.
    _kept: dict[str, list[str]] = field(default_factory=dict)

    def finish(self, source: Source, staged: pa.Table, idents: Idents) -> pa.Table:
        """The pass rows of `source` (`rows.finish`) without its misplaced
        rows. A row claims the row of an earlier catalogue that shares a name
        with it within the reach of a link, else the one that MATCHER pairs
        with it: the two rows are one galaxy, also when a past ingest gave
        them two IDs. It claims none when SIMBAD links the two rows to two
        objects, or when its names are those of two rows."""
        wrong = self._misplaced(source, staged, idents)
        if wrong.any():
            logger.warning(
                "%s: %d rows sit far from their SIMBAD object, which a row of"
                " another catalogue links, so they mint nothing: %s",
                source.name,
                int(wrong.sum()),
                ", ".join(staged["catalogue_id"].filter(pa.array(wrong)).to_pylist()),
            )
        kept = staged.filter(pa.array(~wrong))
        table = rows.finish(source, kept, idents)
        self._kept[source.name] = table["catalogue_id"].to_pylist()
        found = self._claims(source, kept, idents)
        if not found:
            return table
        logger.info(
            "%s: %d rows claim the row of an earlier catalogue",
            source.name,
            len(found),
        )
        at = table.schema.get_field_index("claims")
        claims = [
            (given or []) + found.get(row, []) or None
            for row, given in zip(self._kept[source.name], table["claims"].to_pylist())
        ]
        return table.set_column(at, "claims", pa.array(claims, table.schema.types[at]))

    def _misplaced(
        self, source: Source, staged: pa.Table, idents: Idents
    ) -> np.ndarray:
        """Whether each staged row of `source` is misplaced."""
        oid, near = _placed(staged, idents)
        linked = [np.zeros(0, np.int64)]
        for other, read in self.catalogues:
            if other.name != source.name:
                theirs, there = _placed(read(), idents)
                linked.append(theirs[there])
        return (oid > 0) & ~near & np.isin(oid, np.concatenate(linked))

    def _claims(
        self, source: Source, staged: pa.Table, idents: Idents
    ) -> dict[str, list[dict]]:
        """The claims of the staged rows of `source`, by row."""
        mine = _by_name(staged)
        ids = staged["catalogue_id"].to_pylist()
        ra, dec = floats(staged, "match_ra"), floats(staged, "match_dec")
        reach = np.fmax(LINK_RADIUS, floats(staged, "match_size"))
        mine_oid, mine_near = _placed(staged, idents)
        mine_oid = np.where(mine_near, mine_oid, 0)
        found: dict[str, list[dict]] = {}
        for other, read in self.catalogues:
            if other.name == source.name:
                break
            theirs = read()
            if other.name not in self._kept:
                self.finish(other, theirs, idents)
            theirs = theirs.filter(
                pc.is_in(
                    theirs["catalogue_id"],
                    pa.array(self._kept[other.name], pa.string()),
                )
            )
            their_ids = theirs["catalogue_id"].to_pylist()
            named = sorted(
                (row, their)
                for name, their in _by_name(theirs).items()
                if (row := mine.get(name)) is not None
            )
            at = np.array([row for row, _ in named], np.int64)
            to = np.array([their for _, their in named], np.int64)
            apart = sky.separation(
                ra[at],
                dec[at],
                floats(theirs, "match_ra")[to],
                floats(theirs, "match_dec")[to],
            )
            far = apart > reach[at]
            for row, their, gap in zip(
                at[far].tolist(), to[far].tolist(), apart[far].tolist()
            ):
                logger.warning(
                    "%s: %s shares its name with %s of %s, %.0f″ away, so it"
                    " claims nothing",
                    source.name,
                    ids[row],
                    their_ids[their],
                    other.name,
                    gap,
                )
            placed_at, placed_to = _matched(
                source,
                staged,
                np.setdiff1d(np.arange(len(ids)), at),
                theirs,
                np.setdiff1d(np.arange(len(their_ids)), to),
            )
            at, to = np.r_[at[~far], placed_at], np.r_[to[~far], placed_to]
            their_oid, their_near = _placed(theirs, idents)
            their_oid = np.where(their_near, their_oid, 0)
            refused = (mine_oid[at] > 0) & (their_oid[to] > 0)
            refused &= mine_oid[at] != their_oid[to]
            refused |= np.bincount(at, minlength=len(ids))[at] > 1
            for row, their in zip(at[refused].tolist(), to[refused].tolist()):
                logger.warning(
                    "%s: %s claims nothing of %s %s: SIMBAD links them to two"
                    " objects, or it shares its names with two rows",
                    source.name,
                    ids[row],
                    other.name,
                    their_ids[their],
                )
            for row, their in zip(at[~refused].tolist(), to[~refused].tolist()):
                claim = (other.catalogue, other.release, their_ids[their])
                found.setdefault(ids[row], []).append(dict(zip(CROSS_ID.names, claim)))
        return found


def _placed(staged: pa.Table, idents: Idents) -> tuple[np.ndarray, np.ndarray]:
    return idents.placed(
        staged[rows.NAMES].combine_chunks(),
        floats(staged, "match_ra"),
        floats(staged, "match_dec"),
        floats(staged, "match_size"),
    )


def _by_name(staged: pa.Table) -> dict[str, int]:
    """The staged row of each spelled name that one row has."""
    names = staged[rows.NAMES].combine_chunks()
    parent = pc.list_parent_indices(names).to_pylist()
    found: dict[str, set[int]] = {}
    for name, row in zip(spelling(pc.list_flatten(names)).to_pylist(), parent):
        if name:
            found.setdefault(name, set()).add(row)
    return {name: min(given) for name, given in found.items() if len(given) == 1}


def _matched(
    source: Source,
    staged: pa.Table,
    mine: np.ndarray,
    theirs: pa.Table,
    free: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """The rows `mine` of `staged` that MATCHER pairs with the rows `free`
    of `theirs`, and the row of each."""
    if not mine.size or not free.size:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    row, key = (side.ravel() for side in np.meshgrid(mine, free, indexing="ij"))
    kind = pa.array([source.kind] * row.size, pa.string())
    unknown = np.full(row.size, np.nan)
    score = MATCHER.score(
        Pairs(
            separation=sky.separation(
                floats(staged, "match_ra")[row],
                floats(staged, "match_dec")[row],
                floats(theirs, "match_ra")[key],
                floats(theirs, "match_dec")[key],
            ),
            row_error=floats(staged, "match_error")[row],
            row_size=floats(staged, "match_size")[row],
            row_mag=unknown,
            row_kind=kind,
            key_error=floats(theirs, "match_error")[key],
            key_size=floats(theirs, "match_size")[key],
            key_mag=unknown,
            key_kind=kind,
            row_z=floats(staged, "match_z")[row],
            key_z=floats(theirs, "match_z")[key],
            row_modulus=_own_modulus(staged)[row],
            row_modulus_error=floats(staged, "distance_modulus_error")[row],
            key_modulus=_own_modulus(theirs)[key],
            key_modulus_error=floats(theirs, "distance_modulus_error")[key],
        )
    )
    kept = assign(row, key, score)
    return row[kept], key[kept]


def _own_modulus(staged: pa.Table) -> np.ndarray:
    """The distance modulus of each row, NaN where SHARED_METHODS gives it."""
    shared = pc.is_in(
        staged["measured_distance_method"], pa.array(SHARED_METHODS, pa.string())
    )
    shared = shared.fill_null(False).to_numpy(zero_copy_only=False)
    return np.where(shared, np.nan, floats(staged, "distance_modulus"))
