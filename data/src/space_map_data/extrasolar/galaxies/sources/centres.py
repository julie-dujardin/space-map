"""The galaxies that a catalogue of values claims, from the catalogues that
place them.

A catalogue of bars, rings, voids or nuclei places no galaxy. Its rows add
their values to the galaxies of the other catalogues, which they claim. The
engine never matches the row of such a source by position (`engine.py`), so
`Centres` finds each row's galaxy before the passes. A row whose id is the id
of a survey row (`Listed.claim`, as DESIVAST's DESI TARGETIDs) claims that id
when the survey index holds it within the catalogue's radius. Such a row
and the survey row share a position. Another row takes the first of:

1. its PGC number, when a pass row of a galaxy catalogue claims or links it.
   The row claims the number.
2. its names, through SIMBAD (`Idents.link`), when a pass row of a galaxy
   catalogue links the object or one of its PGC numbers. The row claims the
   PGC numbers and the oid of the object. A row is dropped when HECATE or
   Cosmicflows-4 puts a PGC number of its object farther than LINK_RADIUS
   from it (`places.Places.farthest`), as in `kinematics.py`. A row whose
   names reach two objects, or a star, reaches none.
3. its position: the nearest pass row of a galaxy catalogue (LVDB, LVG,
   HECATE, Cosmicflows-4, NED-LVS) or of the DESI DR1 or SDSS DR17 index
   within the catalogue's radius. Where the row and that centre both have a
   redshift, they agree within the catalogue's |Δz|, else the next nearest
   is tried. So is a survey spectrum above the redshift limit of a galaxy
   row within `surveys.TWIN_RADIUS` not itself above it, the best-ranked of
   its galaxy (`sdss.Limits`), for a row with no redshift or one under that
   limit: the engine gives the spectrum to a galaxy behind that one
   (`engine._released`), and the row's values are of the galaxy in front,
   as Galaxy Zoo DESI's bar of LEDA 3844474. The row claims the id of that
   pass row.

The pass rows are those that the galaxy catalogues give the engine, so a
claim reaches the galaxy of a row that the catalogue keeps. The engine can
still make a survey or NED-LVS row a part of another galaxy, and a claim of
its id then reaches nothing. Such a row is in a galaxy's ellipse, so its
galaxy's own centre is near and the loss is small.

A row that reaches nothing adds nothing. Of the rows that claim one id, the
first stays, as the engine gives an object to one row of a source that is
not permanent. A caller that stages no row itself can keep the others
(`twins`).
"""

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.spatial import KDTree

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    LINK_RADIUS,
    PGC,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.sources.surveys import (
    TWIN_RADIUS,
    FitsTable,
    Survey,
)
from space_map_data.extrasolar.galaxies.tree import Parents
from space_map_data.extrasolar.tables import CROSS_ID, REDSHIFT_TABLE
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)

# The number of example ids that a log line names.
EXAMPLES = 5
# The nearest centres that a position match tries for an agreeing redshift.
NEIGHBOURS = 8


class Placed(NamedTuple):
    """The galaxy rows of one catalogue: their centres in deg, the catalogue
    and release of the ids that a claim names, and `take`, the ids and the
    heliocentric z (NaN where none) of the rows at some positions. `limit`
    is each row's redshift limit (`match_z_limit`), None for the spectra of
    a survey."""

    claim: tuple[str, str]
    ra: np.ndarray
    dec: np.ndarray
    take: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]
    limit: np.ndarray | None = None


def pass_centres(
    source: Source,
    tables: Sequence[pa.Table],
    limit: Callable[[pa.Table], np.ndarray] | None = None,
) -> Placed:
    """The pass rows of a galaxy catalogue. `limit` gives the redshift limit
    of each row of a table, by default its own `match_z_limit`."""
    ids = pa.concat_arrays([t["catalogue_id"].combine_chunks() for t in tables])
    z = np.concatenate([floats(t, "match_z") for t in tables])
    bound = np.concatenate(
        [
            np.full(t.num_rows, np.nan)
            if "match_z_limit" not in t.column_names
            else floats(t, "match_z_limit")
            if limit is None
            else limit(t)
            for t in tables
        ]
    )
    # A row above its galaxy's limit is of a galaxy behind it that shares its
    # ids (NED-LVS's IC 3602, 170″ from PGC 42205), so it bounds nothing.
    bound[z > bound] = np.nan
    return Placed(
        (source.catalogue, source.release),
        np.concatenate([floats(t, "match_ra") for t in tables]),
        np.concatenate([floats(t, "match_dec") for t in tables]),
        lambda at: (ids.take(pa.array(at)).to_numpy(zero_copy_only=False), z[at]),
        bound,
    )


def survey_centres(
    source: Source, survey: Survey, ids: Callable[[FitsTable, np.ndarray], np.ndarray]
) -> Placed:
    """The rows of a survey's index; `ids` reads the ids of file rows."""
    index = survey.index

    def take(at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        found = np.asarray(index.rows)[at]
        # The file is read in row order, then put back in the order asked.
        order = np.argsort(found)
        back = np.argsort(order)
        found = found[order]
        z = survey.table.read(survey.layout.z, found).astype(float)
        return ids(survey.table, found)[back], z[back]

    return Placed(
        (source.catalogue, source.release),
        np.asarray(index.ra),
        np.asarray(index.dec),
        take,
    )


def _held_ids(tables: Iterable[pa.Table], pair: tuple[str, str]) -> np.ndarray:
    """The sorted ids of catalogue `pair` that the rows claim or link."""
    found = [np.zeros(0, np.int64)]
    for table in tables:
        for column in ("claims", "links"):
            if column in table.column_names:
                found.append(_ids_of(table[column].combine_chunks(), pair)[1])
    return np.unique(np.concatenate(found))


def _ids_of(
    lists: pa.ListArray, pair: tuple[str, str]
) -> tuple[np.ndarray, np.ndarray]:
    """The row and the id of each cross id of catalogue `pair` in `lists`."""
    flat = pc.list_flatten(lists)
    mine = (
        pc.and_(
            pc.equal(flat.field("catalogue"), pair[0]),
            pc.equal(flat.field("release"), pair[1]),
        )
        .fill_null(False)
        .to_numpy(zero_copy_only=False)
    )
    row = pc.list_parent_indices(lists).to_numpy()[mine]
    ids = flat.field("catalogue_id").filter(pa.array(mine)).cast(pa.int64())
    return row, ids.to_numpy()


class Listed(NamedTuple):
    """The rows of a catalogue of values: each row's id, centre (deg) and
    values by column, null as None or NaN. `names` are each row's names for
    SIMBAD, `pgc` its PGC number (0 for none) and `z` its heliocentric
    redshift (NaN for none), where the catalogue gives them. `claim` is the
    catalogue and release of the ids, where they are those of a survey."""

    ids: list[str]
    ra: np.ndarray
    dec: np.ndarray
    values: dict[str, np.ndarray]
    names: list[list[str]] | None = None
    pgc: np.ndarray | None = None
    z: np.ndarray | None = None
    claim: tuple[str, str] | None = None


@dataclass
class Centres:
    """The galaxy rows that the catalogues of values can claim: the pass rows
    of the galaxy catalogues (`place`) and the survey indexes of `surveys`,
    read at the first position match. `close` frees them."""

    places: Places = field(default_factory=Places)
    surveys: Sequence[Callable[[], Placed]] = ()
    _given: list[Placed] | None = None
    # The PGC numbers and the SIMBAD oids that the pass rows claim or link.
    _pgc: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    _oid: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    _placed: list[Placed] = field(default_factory=list)
    # The catalogue and the row of each point of the tree.
    _catalogue: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int8))
    _row: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    _tree: KDTree | None = None
    # The least redshift limit of the galaxy rows within TWIN_RADIUS of each
    # survey point of the tree, NaN for none (`_limits`).
    _limit: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def place(
        self,
        catalogues: Iterable[tuple[Source, Sequence[pa.Table]]],
        limit: Callable[[pa.Table], np.ndarray] | None = None,
    ) -> None:
        """Take the pass rows of the permanent galaxy catalogues among
        `catalogues`, once. `limit` gives the redshift limit of the galaxy of
        each row of a table (`sdss.Limits.of`)."""
        if self._given is not None:
            return
        given = [
            (source, tables)
            for source, tables in catalogues
            if source.home == REDSHIFT_TABLE and source.permanent and tables
        ]
        self._given = [pass_centres(source, tables, limit) for source, tables in given]
        tables = [table for _, found in given for table in found]
        self._pgc = _held_ids(tables, PGC)
        self._oid = _held_ids(tables, SIMBAD_OID)

    def close(self) -> None:
        """Free the rows and the index."""
        self._given, self._placed, self._tree = None, [], None
        self._pgc = self._oid = np.zeros(0, np.int64)
        self._limit = np.zeros(0)
        self._catalogue, self._row = np.zeros(0, np.int8), np.zeros(0, np.int64)

    def _index(self) -> KDTree | None:
        if self._tree is None:
            self._placed = [*(self._given or []), *(read() for read in self.surveys)]
            if not self._placed:
                return None
            known = [
                np.flatnonzero(np.isfinite(p.ra) & np.isfinite(p.dec))
                for p in self._placed
            ]
            self._catalogue = np.concatenate(
                [np.full(at.size, n, np.int8) for n, at in enumerate(known)]
            )
            self._row = np.concatenate(known)
            self._tree = KDTree(
                np.concatenate(
                    [
                        unit_vectors(p.ra[at], p.dec[at])
                        for p, at in zip(self._placed, known)
                    ]
                )
            )
            self._limit = self._limits(self._tree)
            logger.info(
                "Galaxy centres: %d rows of %d catalogues; %d survey spectra"
                " lie within %g″ of a galaxy row with a redshift limit",
                self._row.size,
                len(self._placed),
                int(np.isfinite(self._limit).sum()),
                TWIN_RADIUS,
            )
        return self._tree

    def _limits(self, tree: KDTree) -> np.ndarray:
        """The least redshift limit of the galaxy rows within TWIN_RADIUS of
        each survey point of `tree`, NaN for none."""
        found = np.full(self._row.size, np.nan)
        limit = np.full(self._row.size, np.nan)
        survey = np.zeros(self._row.size, bool)
        for n, placed in enumerate(self._placed):
            mine = np.flatnonzero(self._catalogue == n)
            if placed.limit is None:
                survey[mine] = True
            else:
                limit[mine] = placed.limit[self._row[mine]]
        limited = np.flatnonzero(np.isfinite(limit))
        if not limited.size or not survey.any():
            return found
        near = tree.query_ball_point(
            tree.data[limited], 2 * np.sin(np.radians(TWIN_RADIUS / 3600) / 2)
        )
        count = np.array([len(points) for points in near])
        point = np.fromiter(
            (p for points in near for p in points), np.int64, int(count.sum())
        )
        bound = np.repeat(limit[limited], count)
        on = survey[point]
        np.fmin.at(found, point[on], bound[on])
        return found

    def _take(self, points: np.ndarray) -> tuple[list[dict], np.ndarray]:
        """The claim and the z of the row of each point of the tree."""
        catalogue, row = self._catalogue[points], self._row[points]
        claims: list[dict] = [{}] * points.size
        z = np.full(points.size, np.nan)
        for n, placed in enumerate(self._placed):
            mine = np.flatnonzero(catalogue == n)
            if not mine.size:
                continue
            ids, their_z = placed.take(row[mine])
            z[mine] = their_z
            for at, given in zip(mine.tolist(), ids.tolist()):
                claims[at] = dict(zip(CROSS_ID.names, (*placed.claim, str(given))))
        return claims, z

    def _query(
        self, ra: np.ndarray, dec: np.ndarray, radius: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """The positions with a centre, and the chords and the points of the
        NEIGHBOURS nearest centres of each within `radius` (arcsec); an
        infinite chord for none. None when nothing is asked."""
        asked = np.flatnonzero(np.isfinite(ra) & np.isfinite(dec))
        tree = self._index() if asked.size else None
        if tree is None:
            return None
        chord, point = tree.query(
            unit_vectors(ra[asked], dec[asked]),
            k=NEIGHBOURS,
            distance_upper_bound=2 * np.sin(np.radians(radius / 3600) / 2),
        )
        return asked, chord, point

    def _own(
        self,
        pair: tuple[str, str],
        ids: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        radius: float,
    ) -> np.ndarray:
        """Whether a row of catalogue `pair` within `radius` (arcsec) of each
        position has the id given for it."""
        held = np.zeros(ids.size, bool)
        found = self._query(ra, dec, radius)
        if found is None:
            return held
        asked, chord, point = found
        mine = [n for n, placed in enumerate(self._placed) if placed.claim == pair]
        for nth in range(NEIGHBOURS):
            near = np.flatnonzero(np.isfinite(chord[:, nth]))
            for n in mine:
                here = near[self._catalogue[point[near, nth]] == n]
                given, _ = self._placed[n].take(self._row[point[here, nth]])
                same = np.asarray(given, object) == ids[asked[here]]
                held[asked[here[same]]] = True
        return held

    def _nearest(
        self,
        ra: np.ndarray,
        dec: np.ndarray,
        radius: float,
        z: np.ndarray,
        dz: float,
    ) -> list[dict | None]:
        """The claim of the nearest centre of each position within `radius`
        (arcsec) whose z agrees within `dz`, None for none."""
        found: list[dict | None] = [None] * ra.size
        queried = self._query(ra, dec, radius)
        if queried is None:
            return found
        asked, chord, point = queried
        pending = np.arange(asked.size)
        for nth in range(NEIGHBOURS):
            pending = pending[np.isfinite(chord[pending, nth])]
            if not pending.size:
                break
            claims, their_z = self._take(point[pending, nth])
            own_z = z[asked[pending]]
            agree = ~(np.abs(own_z - their_z) > dz)
            limit = self._limit[point[pending, nth]]
            agree &= ~((their_z > limit) & ~(own_z > limit))
            for at in np.flatnonzero(agree).tolist():
                found[asked[pending[at]]] = claims[at]
            pending = pending[~agree]
        return found

    def _holds(self, links: pa.ListArray) -> np.ndarray:
        """Whether a pass row holds a PGC number or a SIMBAD oid of each list."""
        held = np.zeros(len(links), bool)
        for pair, ids in ((PGC, self._pgc), (SIMBAD_OID, self._oid)):
            row, found = _ids_of(links, pair)
            held[row[np.isin(found, ids)]] = True
        return held

    def rows(
        self,
        source: Source,
        idents: Idents,
        listed: Listed,
        radius: float,
        dz: float = np.inf,
        twins: bool = False,
    ) -> pa.Table:
        """The pass rows of `listed` that claim a galaxy row, with their
        claims. A row's position matches within `radius` (arcsec) and `dz`.
        `twins` keeps a row that claims an id of an earlier row."""
        n = len(listed.ids)
        ids = np.array(listed.ids, object)
        claims: list[list[dict] | None] = [None] * n
        counts = {"their own id": 0, "PGC number": 0, "name": 0, "position": 0}
        open_ = np.ones(n, bool)
        if listed.claim is not None:
            held = self._own(listed.claim, ids, listed.ra, listed.dec, radius)
            for at in np.flatnonzero(held).tolist():
                claims[at] = [dict(zip(CROSS_ID.names, (*listed.claim, ids[at])))]
            counts["their own id"] = int(held.sum())
            open_ &= ~held
        if listed.pgc is not None:
            held = (listed.pgc > 0) & np.isin(listed.pgc, self._pgc)
            for at in np.flatnonzero(held).tolist():
                claims[at] = [dict(zip(CROSS_ID.names, (*PGC, str(listed.pgc[at]))))]
            counts["PGC number"] = int(held.sum())
            open_ &= ~held
        far = np.zeros(0, np.int64)
        if listed.names is not None:
            asked = np.flatnonzero(open_)
            linked = idents.link(
                source.name,
                ids[asked].tolist(),
                pa.array([listed.names[at] for at in asked], pa.list_(pa.string())),
                listed.ra[asked],
                listed.dec[asked],
                np.full(asked.size, np.nan),
            )
            apart = self.places.farthest(
                listed.ra[asked], listed.dec[asked], linked.links
            )
            reached = linked.oid != 0
            near = reached & ~(apart > LINK_RADIUS) & self._holds(linked.links)
            far = asked[reached & (apart > LINK_RADIUS)]
            for at, given in zip(
                asked[near].tolist(), linked.links.filter(pa.array(near)).to_pylist()
            ):
                claims[at] = given
            counts["name"] = int(near.sum())
            # A row whose names reach no galaxy row tries its position. One
            # that reaches two objects or a star stays unmatched.
            open_[asked[near | linked.conflict | linked.star]] = False
            open_[far] = False
        asked = np.flatnonzero(open_)
        z = listed.z if listed.z is not None else np.full(n, np.nan)
        for at, given in zip(
            asked.tolist(),
            self._nearest(listed.ra[asked], listed.dec[asked], radius, z[asked], dz),
        ):
            if given is not None:
                claims[at] = [given]
                counts["position"] += 1
        reached = np.array([c is not None for c in claims], bool)
        twin = _twins(claims, reached)
        keep = np.flatnonzero(reached & (twins | ~twin))
        logger.info(
            "%s: %d of %d rows claim a galaxy row, by %s; %d claim the row of an"
            " earlier row; %d claim none, e.g. %s",
            source.name,
            keep.size,
            n,
            ", ".join(f"{how} {count}" for how, count in counts.items()),
            int(twin.sum()),
            int((~reached).sum()),
            ", ".join(ids[~reached][:EXAMPLES].tolist()),
        )
        if far.size:
            logger.warning(
                "%s: a catalogue puts the PGC number of the SIMBAD object of %d"
                " rows farther than %.0f″ from them, so they add nothing, e.g. %s",
                source.name,
                far.size,
                LINK_RADIUS,
                ", ".join(ids[far][:EXAMPLES].tolist()),
            )
        return rows.staged(
            source,
            {
                "catalogue_id": ids[keep].tolist(),
                "mint": np.zeros(keep.size, bool),
                "match_ra": listed.ra[keep],
                "match_dec": listed.dec[keep],
                "claims": [claims[at] for at in keep.tolist()],
                **{name: values[keep] for name, values in listed.values.items()},
            },
            None,
            None,
        )


def _twins(claims: list[list[dict] | None], reached: np.ndarray) -> np.ndarray:
    """Whether each row claims an id that an earlier row claims."""
    seen: set[tuple[str, str, str]] = set()
    twin = np.zeros(len(claims), bool)
    for at in np.flatnonzero(reached).tolist():
        given = {tuple(claim.values()) for claim in claims[at] or []}
        twin[at] = bool(given & seen)
        seen |= given
    return twin


def source(name: str) -> Source:
    """The source of a catalogue of values, `name` also its catalogue."""
    return Source(
        name=name,
        catalogue=name,
        release="name",
        home=REDSHIFT_TABLE,
        permanent=False,
        labels=True,
    )


@dataclass
class Values:
    """A catalogue whose rows add values to the galaxies that they claim
    (`Centres.rows`). `read` gives its rows, read once."""

    source: Source
    read: Callable[[], Listed]
    centres: Centres
    # arcsec, and the largest |Δz| of a position match.
    radius: float
    dz: float = np.inf
    families: frozenset[str] = GALAXY_FAMILIES
    _listed: Listed | None = None

    def _rows(self) -> Listed:
        if self._listed is None:
            self._listed = self.read()
        return self._listed

    def names(self) -> pa.Array:
        given = self._rows().names or []
        return pa.array([name for names in given for name in names], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = self.centres.rows(
            self.source, idents, self._rows(), self.radius, self.dz
        )
        self._listed = None
        return [found]

    def parents(self) -> list[Parents]:
        return []
