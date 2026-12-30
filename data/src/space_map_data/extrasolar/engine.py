"""One ingest run: catalogue rows in, committed IDs and tables out.

    with IngestRun.start() as run:
        run.add(GAIA_DR4, gaia_batches)
        run.add(HIPPARCOS, hipparcos_batches)
        result = run.commit()

Each `add` is a pass over one source. Passes go in source priority order: the
first source of an object gives it its home table and its cell. A pass stages
its rows by sky region, then resolves them region by region against the
registry and the earlier passes, the neighbouring regions included:

1. A catalogue id seen before keeps its object, unless the row's
   `match_exclude` names that object, or the matcher does not keep the row
   there (`Matcher.keeps`): a survey spectrum above the redshift that the
   object's measured distance allows. Such a row is free.
2. A claim, a catalogue's own cross-match to an id of another catalogue,
   links the row to the object that holds that id. A claim of an object that
   another row of the pass took, or that holds another id of the row's own
   catalogue that is no twin of the row, is a conflict. The ingest logs and
   counts it, and does not apply it. `unreached_claims` gives the rows whose
   claims linked nothing.
   A claim, a link or a twin of an earlier ingest can put a row's id on its
   object. When the row's claims now link other objects, and none of its
   claims, links and twins reaches that one, the id moves to them: it
   follows the catalogue's cross-match, and the old object holds it no more
   for the rest of the run. An id that minted its object or that a position
   linked stays, and the claim joins the two objects. The ingest logs and
   counts each move.
   A row of a source of labels has no id of its own to keep its object by,
   so its claims in the source's own catalogue of an object that another row
   took move to its own object, unless the two rows share a claim of it or
   the row never mints. The ingest logs and counts each move.
   A row's links, ids that a hub such as SIMBAD gives, link it as claims
   do when they reach at most one object, the row's own if it has one, and
   no other row of the pass took it. Else the row keeps no link, and the
   ingest logs the conflict. Links never join two objects.
   A row's twins are ids of its own catalogue that the source left out
   because they list the row's object again. A twin joins the object that
   holds its id to the row's object, as a claim does. The twin's id does not
   keep the two apart. The join is a conflict when another row of the pass
   took that object, or the object holds an id of the catalogue that is no
   twin of the row.
3. A row with no link goes to the source's matcher, which searches the
   positions of the registry and of the earlier passes. A galaxy candidate
   takes its redshift and shape from the rows of the earlier passes, and its
   extent when it has none. The pairs of the whole pass are assigned
   together, so the result does not depend on the order of the regions. A
   row that keeps no pair and is a part of a candidate, such as a spectrum
   of a knot of a galaxy, mints nothing. A row that keeps its links is never
   a part. A row that claims an id nobody holds, or one that moves to it,
   does not match an object that holds another id of that catalogue, unless
   the source of that catalogue is a subset or a source supersedes that
   release. The claimed id then joins the matched object.
   A source can name catalogues that its rows reach only by a claim; its
   rows never match an object that holds an id of one. A row never matches
   an object that its `match_exclude` names.
4. A row that is still free becomes a new object of the run. A row with
   `mint` false gets an ID only when a minting row joins its object, or when
   a source mints the object by its key (`IngestRun.mint`).

A source that is not permanent, such as Wikidata, adds data to the objects
that its claims reach, and does nothing else: it never mints, never matches by
position and never joins objects. Its links hold until the next ingest, which
makes them again from its rows and ignores the old ones. Of its rows that
claim one object, the first in input order keeps it. The others lose their
claims, and the ingest logs each one.

A source can supersede an older release of its catalogue, such as Gaia DR4
of DR3. Its rows claim the old ids of the stars they match with certainty.
An ID follows the star it was minted for: a claim of the old id that minted
it outranks a claim of its other ids, whatever the row order. Its passes run
first. At the first ingest that runs the new source, a
registry ID that the old release minted and whose object no row of these
passes reached is then superseded: no id, claim or position of a later pass
reaches it, the old release's own pass included, so it has no row and
retires. A row of the new source that never mints keeps an old ID only when
a row of another pass reaches it too: the old ID is stored or referenced
like a new one. A pass can drop the registry IDs of the tables of the passes
so far that its links reach and no row so far does (`drop_unreached`): they
are dead to the later passes in the same way.

A link of an id stays until a row of the id's own catalogue links it to
another object: such a link deletes the older links of the id, unless a row
of that catalogue found the id on their object in the same ingest, as one of
two passes of a release or as a twin. The claims of a source of labels in
its own catalogue are its rows' own ids. A claim or link of an id of another
catalogue deletes nothing, and the commit refuses it as a conflict when an
object that stays live holds the id elsewhere (`Registry.record_deletes`).

A row that links two objects joins them. Each join is logged with its
evidence and shown in the report. The evidence names the work of a claim in
`citations`. When both are minted IDs, the older one survives (the earlier
ingest, then the lower number) and the other becomes its alias. Each merge is
logged with both IDs and its evidence, kept in the ingest log and shown in the
report. It stays unreviewed until `space-map-extrasolar review`.

`commit` then works region by region, and splits a crowded region into slices
of its cells. Each new object with a table row takes the next free serial in
its home table and cell: brightest first, or largest first in a table that
says so, ties by catalogue id. A rerun of a first ingest therefore gives the
same IDs. A kept ID whose row lies off its registry position (SHIFT_SHARE)
takes the row's position, as a new object does, so matching follows a
catalogue that corrects a place. Its ID and cell stay: a row moved out of the
hood of its ID's region finds the ID by its id no more, and mints anew. Every
table is rebuilt and merged by source order, the live IDs with no row left
retire, and the manifest commits the segment and the tables together. A
failure before that leaves the previous registry and tables in force.

Input batches are Arrow tables with the columns of MATCH_FIELDS, plus the
columns of every group whose source order names the source.

An extension adds content that hangs on the IDs, such as the planets of the
host stars. At commit the engine gives it the ID of each row of the sources
it names, writes the registry parts and tables it returns in the region of
their key ID, and commits them with the rest.
"""

import bisect
import itertools
import logging
import math
import shutil
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Protocol, Self

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.ids import (
    CELL_BITS,
    cell_of,
    encode,
    serial_of,
    table_of,
)
from space_map_data.extrasolar.match import (
    CLUSTER_KIND,
    GALAXY_KIND,
    GROUP_KIND,
    NEBULA_KIND,
    Matcher,
    Pairs,
    assign,
    excluded_pairs,
)
from space_map_data.extrasolar.registry import (
    ALIAS,
    CLAIM,
    IDS,
    LIVE,
    MERGES,
    MERGES_FILE,
    MINT,
    POSITION,
    POSITIONS,
    REPORT_FILE,
    RETIRED,
    STATUS_CODES,
    XIDS,
    IdStates,
    Registry,
    RegistryError,
    in_order,
    ingest_name,
    latest_index,
    of_releases,
    sort_by_cell,
)
from space_map_data.extrasolar.report import Tally, render_events, render_report
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.store import read_parquet, region_file
from space_map_data.extrasolar.tables import (
    CROSS_ID,
    METADATA,
    OBJECT_CATALOGUES,
    SOURCE_COLUMN,
    TABLES,
    TableDef,
    merge_by_source_order,
)
from space_map_data.utils.arrays import find_sorted, floats, map_sorted, unique_sorted
from space_map_data.utils.files import ParquetFiles, write_parquet
from space_map_data.utils.paths import PROJECT_ROOT, REGISTRY_BACKUP_DIR, REGISTRY_ROOT

logger = logging.getLogger(__name__)

SHAPE_FIELDS = (
    pa.field("match_z", pa.float32()),
    pa.field("match_axis_ratio", pa.float32()),
    pa.field("match_position_angle", pa.float32()),
    pa.field("match_z_limit", pa.float32()),
    pa.field("match_z_limit_rank", pa.float32()),
)
MATCH_FIELDS = (
    # The row's own id in its catalogue. Only a row that does not mint can
    # lack one.
    pa.field("catalogue_id", pa.string()),
    # False: the row gets an ID only when a minting row joins its object.
    pa.field("mint", pa.bool_()),
    # ICRS at sky.GAIA_EPOCH, in degrees.
    pa.field("match_ra", pa.float64()),
    pa.field("match_dec", pa.float64()),
    # mas/yr.
    pa.field("match_pmra", pa.float32()),
    pa.field("match_pmdec", pa.float32()),
    pa.field("match_mag", pa.float32()),
    # Position error at sky.GAIA_EPOCH and radius of the extent, in arcsec.
    pa.field("match_error", pa.float32()),
    pa.field("match_size", pa.float32()),
    # The type for matching. Null takes the kind of the source.
    pa.field("match_kind", pa.string()),
    # Ids of the same object in other catalogues, from a certain cross-match.
    pa.field("claims", pa.list_(CROSS_ID)),
    # Ids of the same object that a hub such as SIMBAD gives. They link the
    # row as claims do, but never join two objects.
    pa.field("links", pa.list_(CROSS_ID)),
    # Keys of objects of the run that the row is not. It never matches them
    # by position.
    pa.field("match_exclude", pa.list_(pa.int64())),
    # Ids of the source's own catalogue that list the row's object again. The
    # source left their rows out.
    pa.field("twins", pa.list_(pa.string())),
    # The heliocentric redshift, and the axis ratio and the position angle
    # (deg) of the extent, whose semi-major axis is `match_size`. Then the
    # largest redshift that the row's measured distance allows, and the rank
    # of that distance, lower first (`best_limits`).
    *SHAPE_FIELDS,
)
REQUIRED = ("catalogue_id", "mint", "match_ra", "match_dec")
MATCH_NAMES = [f.name for f in MATCH_FIELDS]
CELL = "_cell"
KEY = "key"
# The input order of the rows of a source that is not permanent.
SEQ = "_seq"

# Rows held in memory before the staging writes them out.
FLUSH_ROWS = 2_000_000
# Rows of the regions kept in memory during a pass for lookups and matching,
# for the registry and for the earlier passes each. A row takes about 60 bytes.
CACHE_ROWS = 30_000_000
# Threads that build the regions of a commit.
COMMIT_THREADS = 8
# Staged rows of the slices that the commit builds at one time. A row takes
# up to about 4 KB at the peak of its slice.
COMMIT_ROWS = 4_000_000
# Staged rows of a region that the commit holds at one time (`_RegionSlices`).
SLICE_ROWS = 1_000_000
# Columns that a read of a part of a row group decodes at one time.
READ_COLUMNS = 32
# Share of the live IDs that one ingest may retire unless told otherwise.
MAX_RETIRED_SHARE = 0.01
# Share of the live IDs whose older links one ingest may delete unless told
# otherwise, and the least it may delete.
MAX_DELETED_SHARE = 0.001
MIN_DELETED = 1_000
# A kept ID takes its row's position again when the row lies off its latest
# record by more than this share of the record's error and size combined,
# the scale that a matcher scores a separation on, and by more than
# MIN_SHIFT arcsec, the least error that a star match counts.
SHIFT_SHARE = 0.1
MIN_SHIFT = 0.1
# The match columns of a row that give its place, PENDING and POSITIONS from
# `ra` to `kind`.
_PLACE_COLUMNS = (
    "match_ra",
    "match_dec",
    "match_pmra",
    "match_pmdec",
    "match_mag",
    "match_error",
    "match_size",
    "match_kind",
)
REPORT_EXAMPLES = 20

# A new object of the run has a negative key until it is minted. The key holds
# the pass, the region and a sequence number, so the region of a key needs no
# lookup, and of two keys the one of the earlier pass is the larger.
_REGION_SHIFT = 40
_PASS_SHIFT = 50
_REGION_MASK = (1 << (_PASS_SHIFT - _REGION_SHIFT)) - 1
_ROW_BITS = 32

PENDING = pa.schema(
    [
        (KEY, pa.int64()),
        ("cell", pa.int64()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("pmra", pa.float32()),
        ("pmdec", pa.float32()),
        ("mag", pa.float32()),
        ("pos_error", pa.float32()),
        ("size", pa.float32()),
        ("kind", pa.string()),
        ("source", pa.string()),
        ("catalogue", pa.string()),
        ("catalogue_id", pa.string()),
        ("mintable", pa.bool_()),
    ]
)
RUN_XIDS = pa.schema(
    [
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        (KEY, pa.int64()),
        ("link", pa.string()),
        ("score", pa.float32()),
        # True where a row links its own id: only such a link deletes the
        # older links of its id (`Registry.record_deletes`).
        ("own", pa.bool_()),
    ]
)
# Pass directories of the ids that the object of a row takes: the claimed
# ids that nothing holds, those that move to it, and the linked ids that
# nothing holds.
CLAIM_DIR, MOVE_DIR, LINK_DIR = "claims", "moves", "links"
# Pass directory of the ids of a row's own catalogue that it found on an
# object, as twins or as claims of a source of labels (FOUND).
FOUND_DIR = "found"
FOUND = pa.schema(
    [
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        (KEY, pa.int64()),
    ]
)
# Staging directory of whether each xid of the segment, by region and row,
# is a link of a row's own id.
OWN_DIR = "own"
# The kinds of source whose rows in two regions can give one id, as the
# cluster rows that claim one group.
_ACROSS_REGIONS = frozenset({GALAXY_KIND, GROUP_KIND, CLUSTER_KIND, NEBULA_KIND})
CLAIM_MISSES = pa.schema(
    [
        ("row", pa.int64()),
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
    ]
)
CANDIDATES = pa.schema(
    [
        (KEY, pa.int64()),
        # The cell of the position at sky.MATCH_LEVEL.
        ("fine", pa.int64()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("mag", pa.float32()),
        ("pos_error", pa.float32()),
        ("size", pa.float32()),
        ("kind", pa.string()),
        # Of a galaxy, from the earlier passes of the run (SHAPES).
        ("z", pa.float32()),
        ("axis_ratio", pa.float32()),
        ("position_angle", pa.float32()),
        ("z_limit", pa.float32()),
    ]
)
# The staged columns of the redshift, the shape and the extent.
SHAPE_COLUMNS = (*(f.name for f in SHAPE_FIELDS), "match_size")
# The redshift, shape and extent of the object of each row of a pass that
# gives one, with the pass number. Candidates take each value from the first
# pass that has it. A candidate with an extent of its own keeps it.
SHAPES = pa.schema(
    [
        (KEY, pa.int64()),
        ("pass", pa.int64()),
        *((name.removeprefix("match_"), pa.float32()) for name in SHAPE_COLUMNS),
    ]
)
SHAPE_DIR = "shapes"
# The staging directory of the registry part of the view of each region:
# `xids` (VIEW_XIDS and VIEW_RETIRED, true where the ID of the key is retired)
# and `candidates` (CANDIDATES). Stored once: the registry does not change
# before the commit.
VIEW_DIR = "views"
VIEW_RETIRED = "retired"
VIEW_XIDS = pa.schema(
    [
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        (KEY, pa.int64()),
        ("order", pa.int64()),
        # True where this id minted its ID.
        ("mint", pa.bool_()),
        # True where a claim, a link or a twin of an earlier ingest put this
        # id on its ID (registry link CLAIM).
        ("claimed", pa.bool_()),
    ]
)
INHERITED = pa.schema(
    [
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        (KEY, pa.int64()),
    ]
)


def pending_key(pass_: int, region: int, seq: np.ndarray) -> np.ndarray:
    value = (pass_ << _PASS_SHIFT) | (region << _REGION_SHIFT) | seq.astype(np.int64)
    return -1 - value


def key_region(key: np.ndarray) -> np.ndarray:
    """The region of minted IDs (positive) and of run keys (negative)."""
    key = np.asarray(key, np.int64)
    pending = ((-1 - key) >> _REGION_SHIFT) & _REGION_MASK
    return np.where(key > 0, region_of(cell_of(key)), pending)


def code_version() -> tuple[str | None, bool]:
    """The commit of the code, and whether the tree has changes."""
    try:
        commit = subprocess.run(
            ["git", "-C", str(PROJECT_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(PROJECT_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        logger.warning("no git commit for the ingest log: %s", error)
        return None, True
    return commit, bool(status.strip())


def _has_catalogue(cross_ids: pa.Array, catalogues: frozenset[str]) -> pa.Array:
    """For each list of cross-ids, whether one is of `catalogues`."""
    flat = pc.list_flatten(cross_ids)
    found = pc.is_in(flat.field("catalogue"), pa.array(sorted(catalogues)))
    parents = pc.list_parent_indices(cross_ids).to_numpy()
    has = np.zeros(len(cross_ids), bool)
    has[parents[found.to_numpy(zero_copy_only=False)]] = True
    return pa.array(has)


def _with_computed(table: TableDef, rows: pa.Table) -> pa.Table:
    """`rows` in the column order of `table`, with null computed columns
    where they are missing. An extension can set them later."""
    for column in table.computed:
        if column.name not in rows.column_names:
            rows = rows.append_column(column, pa.nulls(rows.num_rows, column.type))
    return rows.select(table.schema.names)


def _merge_table(table: TableDef, rows_of: dict[str, pa.Table]) -> pa.Table | None:
    """The rows of `table` from the rows of each source, keyed by `key`,
    merged by source order. None when no source has a value."""
    parts = []
    for name, rows in rows_of.items():
        groups = table.groups_of(name)
        if not groups:
            continue
        fed = {column.name for group in groups for column in group.columns}
        # A row with no value here gives no row. Dropping it first keeps the
        # merge of a sparse table small.
        has = np.zeros(rows.num_rows, bool)
        for column_name in fed:
            has |= rows[column_name].is_valid().to_numpy(zero_copy_only=False)
        if not has.any():
            continue
        if not has.all():
            rows = rows.select([KEY, *fed]).filter(pa.array(has))
        columns = {
            "id": rows[KEY],
            SOURCE_COLUMN: pa.array([name] * rows.num_rows, pa.string()),
        }
        for column in table.group_fields:
            columns[column.name] = (
                rows[column.name]
                if column.name in fed
                else pa.nulls(rows.num_rows, column.type)
            )
        parts.append(pa.table(columns))
    if not parts:
        return None
    return merge_by_source_order(table, pa.concat_tables(parts))


def _bools(table: pa.Table, name: str) -> np.ndarray:
    return table[name].fill_null(False).to_numpy()


def _read_rows(paths: list[Path], wanted: np.ndarray) -> pa.Table:
    """The rows of `paths` in order, where `wanted`, which is true for one or
    more. It never holds a whole row group to keep a part of it."""
    parts = []
    start = 0
    for path in paths:
        with pq.ParquetFile(path) as file:
            names = file.schema_arrow.names
            for group in range(file.num_row_groups):
                end = start + file.metadata.row_group(group).num_rows
                here = wanted[start:end]
                start = end
                if here.all():
                    parts.append(file.read_row_group(group))
                elif here.any():
                    # Batches of rows would hold a page of every column.
                    mask = pa.array(here)
                    columns = [
                        column
                        for some in itertools.batched(names, READ_COLUMNS)
                        for column in file.read_row_group(group, list(some))
                        .filter(mask)
                        .columns
                    ]
                    parts.append(pa.table(columns, schema=file.schema_arrow))
    return pa.concat_tables(parts)


def _evict(cache: dict[int, tuple], rows: int, next_use: Callable[[int], float]) -> int:
    """Drop the regions of `cache` needed last, the least recently used first
    among equals, until it holds at most CACHE_ROWS rows, or one region.
    Returns the rows left."""
    while rows > CACHE_ROWS and len(cache) > 1:
        dropped = cache.pop(max(cache, key=next_use))
        rows -= sum(
            part.num_rows for part in dropped if isinstance(part, pa.Table | _Part)
        )
    return rows


def _candidates(table: pa.Table) -> pa.Table:
    """Match candidates from positions keyed by `key`, sorted by fine cell.
    The shape columns are null."""
    fine = sky.cells(floats(table, "ra"), floats(table, "dec"), sky.MATCH_LEVEL)
    columns = [table[KEY], pa.array(fine, pa.int64())]
    columns += [
        table[name]
        if name in table.column_names
        else pa.nulls(len(fine), CANDIDATES.field(name).type)
        for name in CANDIDATES.names[2:]
    ]
    return pa.table(columns, schema=CANDIDATES).take(np.argsort(fine, kind="stable"))


class _Claimed:
    """Keys that rows of a pass took by a claim or a link, each with its row as
    (region << _ROW_BITS | sorted row).

    A switch of Gaia releases claims ~180 M keys, so they are sorted arrays
    by key region: 16 bytes a key.
    """

    def __init__(self) -> None:
        self._keys: dict[int, np.ndarray] = {}
        self._rows: dict[int, np.ndarray] = {}

    def __len__(self) -> int:
        return sum(keys.size for keys in self._keys.values())

    def add(self, keys: np.ndarray, rows: np.ndarray) -> None:
        """Add keys that it does not hold yet."""
        keys, rows = np.asarray(keys, np.int64), np.asarray(rows, np.int64)
        regions = key_region(keys)
        for region in np.unique(regions).tolist():
            here = regions == region
            empty = np.zeros(0, np.int64)
            all_keys = np.concatenate([self._keys.get(region, empty), keys[here]])
            all_rows = np.concatenate([self._rows.get(region, empty), rows[here]])
            order = np.argsort(all_keys)
            self._keys[region], self._rows[region] = all_keys[order], all_rows[order]

    def rows(self, keys: np.ndarray) -> np.ndarray:
        """The row that took each key, -1 where none did."""
        keys = np.asarray(keys, np.int64)
        found = np.full(keys.size, -1, np.int64)
        regions = key_region(keys)
        for region in np.unique(regions).tolist():
            if region in self._keys:
                here = np.flatnonzero(regions == region)
                found[here] = map_sorted(
                    self._keys[region], self._rows[region], keys[here], -1
                )
        return found

    def add_roots(self, root: Callable[[np.ndarray], np.ndarray]) -> None:
        """Add the root of each key that it does not hold, with the row of
        the first such key."""
        found_keys, found_rows = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)]
        for region in list(self._keys):
            keys = self._keys[region]
            roots = root(keys)
            moved = roots != keys
            found_keys.append(roots[moved])
            found_rows.append(self._rows[region][moved])
        roots, rows = np.concatenate(found_keys), np.concatenate(found_rows)
        roots, first = np.unique(roots, return_index=True)
        rows = rows[first]
        new = self.rows(roots) < 0
        self.add(roots[new], rows[new])

    def clear(self) -> None:
        self._keys.clear()
        self._rows.clear()


def _claimed_ids(claims: pa.ListArray) -> list[dict[str, set[str]]]:
    """The claimed ids of each row, by `catalogue/release`."""
    found: list[dict[str, set[str]]] = [{} for _ in range(len(claims))]
    flat = pc.list_flatten(claims)
    parent = pc.list_parent_indices(claims).to_numpy().tolist()
    groups = pc.binary_join_element_wise(
        flat.field("catalogue"), flat.field("release"), "/"
    ).to_pylist()
    for row, group, claim in zip(
        parent, groups, flat.field("catalogue_id").to_pylist()
    ):
        if group is not None and claim is not None:
            found[row].setdefault(group, set()).add(claim)
    return found


def _named(xids: pa.Table) -> pa.Array:
    """Each xid as `catalogue/release/id`."""
    return pc.binary_join_element_wise(
        xids["catalogue"].combine_chunks(),
        xids["release"].combine_chunks(),
        xids["catalogue_id"].combine_chunks(),
        "/",
    )


def _in_ranges(
    owner: np.ndarray,
    low: np.ndarray,
    high: np.ndarray,
    cells: np.ndarray,
    values: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Each (owner, value) whose cell is in a range [low, high) of the owner.
    `cells` are sorted, one per value."""
    first = np.searchsorted(cells, low)
    count = np.searchsorted(cells, high) - first
    offset = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
    return np.repeat(owner, count), values[np.repeat(first, count) + offset]


def best_limits(
    keys: np.ndarray, rank: np.ndarray, limit: np.ndarray, order: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The sorted keys that a ranked distance has, and the redshift limit of
    the best-ranked distance of each: the lowest `rank`, then the lowest
    `order`. The limit is NaN where that distance allows any redshift. The
    Redshift merge bounds the redshift by the same distance."""
    ranked = np.flatnonzero(np.isfinite(rank))
    best = ranked[np.lexsort((order[ranked], rank[ranked], keys[ranked]))]
    sorted_keys, first = np.unique(keys[best], return_index=True)
    return sorted_keys, limit[best][first]


def _with_shapes(
    candidates: pa.Table,
    shapes: pa.Table,
    root: Callable[[np.ndarray], np.ndarray],
) -> pa.Table:
    """The candidates with the redshift, shape and extent of their key. Each
    value comes from the first pass that gives one, and NaN gives nothing.
    The axis ratio and the angle come from one pass, so that the ellipse is
    of one catalogue. The redshift limit is that of the key's object, the
    `root` of its keys (`best_limits`)."""
    keys = candidates[KEY].to_numpy()
    # Few candidates have a shape: the others are searched once.
    shaped = np.flatnonzero(
        find_sorted(unique_sorted(shapes[KEY].to_numpy()), keys) >= 0
    )
    oriented = pc.and_(
        pc.is_finite(shapes["axis_ratio"]), pc.is_finite(shapes["position_angle"])
    ).fill_null(False)
    for name in SHAPES.names[2:]:
        if name == "z_limit_rank":
            continue
        found = np.full(keys.size, np.nan)
        if name == "z_limit":
            sorted_keys, values = best_limits(
                root(shapes[KEY].to_numpy()),
                floats(shapes, "z_limit_rank"),
                floats(shapes, name),
                shapes["pass"].to_numpy(),
            )
            if sorted_keys.size:
                found = map_sorted(sorted_keys, values, root(keys), np.nan)
        else:
            given = shapes.filter(
                oriented
                if name in ("axis_ratio", "position_angle")
                else pc.is_finite(shapes[name]).fill_null(False)
            )
            order = np.argsort(given["pass"].to_numpy(), kind="stable")
            sorted_keys, first = np.unique(
                given[KEY].to_numpy()[order], return_index=True
            )
            values = floats(given, name)[order][first]
            found[shaped] = map_sorted(sorted_keys, values, keys[shaped], np.nan)
        if name == "size":
            own = floats(candidates, name)
            found = np.where(np.isfinite(own), own, found)
        candidates = candidates.set_column(
            CANDIDATES.get_field_index(name),
            name,
            pa.array(found, pa.float32(), from_pandas=True),
        )
    return candidates


@dataclass(frozen=True)
class Source:
    """A catalogue release that feeds the registry and the tables."""

    # The name in the source orders and source columns of the tables.
    name: str
    catalogue: str
    release: str
    # The home table of the IDs it mints.
    home: int
    # None: its rows are never matched by position.
    matcher: Matcher | None = None
    kind: str | None = None
    # False: its rows only add data to the objects that they claim, and its
    # links hold until the next ingest.
    permanent: bool = True
    # True: the ingest stores only part of the catalogue, so an id that no
    # object holds can name a stored object under another id.
    subset: bool = False
    # Catalogue releases that its rows reach only by a claim: a row with a
    # counterpart there claims it, so a row without a claim has none. A
    # release of the run that supersedes one of them counts too.
    claim_only: tuple[tuple[str, str], ...] = ()
    # True: the catalogue id of a row only names the row in the run. It links
    # nothing, and the registry does not keep it. The claims link the rows.
    labels: bool = False
    # Catalogue releases that this source replaces. Its rows keep an old ID
    # only by a claim of an id of one of them. See `IngestRun.add`.
    supersedes: tuple[tuple[str, str], ...] = ()


@dataclass
class PassState:
    number: int
    source: Source
    complete: bool
    fields: list[pa.Field]
    regions: set[int] = field(default_factory=set)
    # Staged rows by region.
    staged: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    batches: int = 0
    counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # Keys that a row of this pass took by a claim or a link, with that row.
    claimed: _Claimed = field(default_factory=lambda: _Claimed())
    # The row of a source of labels that took or moved each key, by (key,
    # claim) of each of its claims of it.
    took: dict[tuple[int, str], str] = field(default_factory=dict)
    # (catalogue id, claim) of each conflict of this pass.
    refused: list[tuple[str, str]] = field(default_factory=list)
    # Catalogue ids of the rows whose links conflict, so they keep none.
    unlinked: set[str] = field(default_factory=set)
    # Catalogue ids of the rows whose claims another row keeps.
    lost: set[str] = field(default_factory=set)
    # The key of each claim, by region, that `_settle` looked up.
    hits: dict[int, np.ndarray] = field(default_factory=dict)
    next_seq: dict[int, int] = field(default_factory=dict)
    # Position pairs: (region << 32 | sorted row), candidate key, score.
    pair_rows: list[np.ndarray] = field(default_factory=list)
    pair_keys: list[np.ndarray] = field(default_factory=list)
    pair_scores: list[np.ndarray] = field(default_factory=list)
    # Rows that are a part of a candidate, as in `pair_rows`.
    part_rows: list[np.ndarray] = field(default_factory=list)
    # Whether a row gives a redshift, a shape or an extent.
    shaped: bool = False


class _Union(NamedTuple):
    """Two keys that one row links."""

    primary: int
    target: int
    source: str
    # The row that links them, and why.
    name: str
    evidence: str
    # Whether a twin of the row links `target`.
    twin: bool


def _row_name(source: Source, row_id: str | None) -> str:
    # A row of a distance catalogue has no id of its own.
    if row_id is None:
        return f"a row of {source.catalogue}/{source.release}"
    return f"{source.catalogue}/{source.release}/{row_id}"


@dataclass
class IngestResult:
    ingest: int
    entry: dict
    report: str
    # Why the backup failed, None when it is done. The ingest stays committed.
    backup_error: str | None = None


@dataclass
class ExtensionResult:
    """What an extension adds to the ingest."""

    # Registry part name → records, and table slug → rows. The ID in the
    # column that `key` names gives the region of a row. Rows keep their
    # order inside a region.
    parts: dict[str, pa.Table]
    tables: dict[str, pa.Table]
    key: str
    # Counts for the ingest log.
    counts: dict[str, int]
    report: str
    # Changes that a person checks before the export publishes them.
    unreviewed: int = 0
    # Table slug → `id` and computed columns of that table, which the engine
    # sets on the rows of these IDs. A computed column can hold other IDs,
    # which exist only once every region is minted.
    patches: dict[str, pa.Table] = field(default_factory=dict)
    # Table slug → column groups and IDs. The engine sets these groups to null
    # on these rows, because another row now holds their values.
    cleared: dict[str, tuple[tuple[str, ...], np.ndarray]] = field(default_factory=dict)


class Extension(Protocol):
    """Content of an ingest that hangs on the IDs of the rows of some sources."""

    name: str
    sources: tuple[str, ...]

    def build(
        self,
        registry: Registry,
        ids: dict[str, pa.Table],
        ingest: int,
        complete: bool,
    ) -> ExtensionResult:
        """`ids` holds, per source, the `catalogue_id` and `id` of each row.

        The ID is 0 for a row whose object got none.
        """
        ...


ROW_IDS = pa.schema([("catalogue_id", pa.string()), ("id", pa.int64())])


@dataclass
class _Built:
    """What the commit of one region adds to the totals of the run."""

    counts: dict[str, int]
    retired: np.ndarray
    # Source name → ROW_IDS, for the extensions.
    row_ids: dict[str, pa.Table]


class _BuiltSlice(NamedTuple):
    """What the commit of one slice of a region gives its region."""

    counts: dict[str, int]
    retired: np.ndarray
    # The registry IDs that `_without_unreferenced` left out.
    unreferenced: np.ndarray
    # The kept keys that have an ID and data, and the IDs.
    keys: np.ndarray
    ids: np.ndarray


class _SlicedFiles(NamedTuple):
    """Files of the staging that the commit reads a slice at a time."""

    paths: list[Path]
    # The key of each row, which replaces the one in the files.
    keys: np.ndarray
    # The slice of each row, -1 where its object is in another region.
    slices: np.ndarray

    def read(self, number: int) -> pa.Table | None:
        """The rows of a slice in the staged order, None when it has none."""
        wanted = self.slices == number
        if not wanted.any():
            return None
        rows = _read_rows(self.paths, wanted)
        keys = pa.array(self.keys[wanted])
        at = rows.schema.get_field_index(KEY)
        if at < 0:
            return rows.append_column(KEY, keys)
        return rows.set_column(at, KEY, keys)


class _RegionSlices:
    """The staged content of a region, in slices of its cells for the commit.

    A slice is a run of cells with at most SLICE_ROWS staged rows, or one
    cell. All that the commit reads of an object goes by the cell of its kept
    key, wherever its rows and ids were staged, and serials count per cell, so
    a slice builds without the others. The slices are in cell order, the order
    of the region files.
    """

    def __init__(self, run: IngestRun, region: int) -> None:
        self.region = region
        paths = run._staged_files("pending", region)
        pending = read_parquet(paths, PENDING, [KEY, "cell"])
        keys, cells = pending[KEY].to_numpy(), pending["cell"].to_numpy()
        order = np.argsort(keys)
        self._run_keys, self._run_cells = keys[order], cells[order]

        # Source name → its files and the kept key of each row.
        rows: dict[str, list[tuple[list[Path], np.ndarray]]] = defaultdict(list)
        xids: list[tuple[list[Path], np.ndarray]] = []
        for state in run.passes:
            number = state.number
            if region in state.regions:
                kept = run._kept(run._read_keys(number, region))
                rows[state.source.name].append(
                    (run._staged_files("in", region, number), kept)
                )
            if routed := run._routed("rows", region, number):
                kept = read_parquet(routed, PENDING, [KEY])[KEY].to_numpy()
                rows[state.source.name].append((routed, kept))
            for files in (
                run._staged_files("xids", region, number),
                run._routed("xids", region, number),
            ):
                found = read_parquet(files, RUN_XIDS, [KEY])[KEY].to_numpy()
                xids.append((files, run._kept(found)))

        # The first cell of each slice after the first.
        self._starts = self._split([kept for f in rows.values() for _, kept in f])
        self.count = self._starts.size + 1
        self._pending = _SlicedFiles(paths, keys, self._of_cells(cells))
        self._rows = {
            name: [_SlicedFiles(*file, self.of(file[1])) for file in files]
            for name, files in rows.items()
        }
        self._xids = [_SlicedFiles(*file, self.of(file[1])) for file in xids]

    def _split(self, keys: list[np.ndarray]) -> np.ndarray:
        starts: list[int] = []
        if sum(found.size for found in keys) > SLICE_ROWS:
            low, high = sky.region_cells(self.region)
            rows = np.zeros(high - low, np.int64)
            for found in keys:
                cells = self._cells(found[key_region(found) == self.region])
                rows += np.bincount(cells - low, minlength=rows.size)
            ends = np.cumsum(rows)
            at = done = 0
            while ends[-1] - done > SLICE_ROWS:
                fits = int(np.searchsorted(ends, done + SLICE_ROWS, "right"))
                at = max(fits, at + 1)
                done = int(ends[at - 1])
                starts.append(low + at)
        return np.array(starts, np.int64)

    def _cells(self, keys: np.ndarray) -> np.ndarray:
        """The cell of each kept key of the region."""
        first = sky.region_cells(self.region)[0]
        run_cells = map_sorted(self._run_keys, self._run_cells, keys, first)
        return np.where(keys > 0, cell_of(keys), run_cells)

    def _of_cells(self, cells: np.ndarray) -> np.ndarray:
        # A region has 2^14 cells, so at most as many slices.
        return np.searchsorted(self._starts, cells, "right").astype(np.int16)

    def of(self, keys: np.ndarray) -> np.ndarray:
        """The slice of the object of each kept key, -1 in another region."""
        here = key_region(keys) == self.region
        found = np.full(keys.size, -1, np.int16)
        found[here] = self._of_cells(self._cells(keys[here])) if self.count > 1 else 0
        return found

    def rows(self, number: int) -> dict[str, pa.Table]:
        """The staged rows of each source in a slice, with their kept keys."""
        found = {}
        for name, files in self._rows.items():
            parts = [rows for f in files if (rows := f.read(number)) is not None]
            if parts:
                found[name] = pa.concat_tables(parts)
        return found

    def pending(self, number: int) -> pa.Table:
        """The new objects of the run in a slice, those that joined another
        object too (PENDING)."""
        rows = self._pending.read(number)
        return PENDING.empty_table() if rows is None else rows

    def xids(self, number: int) -> pa.Table:
        """The xids of the run in a slice, by kept key (RUN_XIDS)."""
        parts = [rows for f in self._xids if (rows := f.read(number)) is not None]
        return pa.concat_tables([RUN_XIDS.empty_table(), *parts])

    def row_keys(self, name: str) -> pa.Table | None:
        """The catalogue id and the kept key of each row of a source, in the
        staged order (ROW_IDS). None when the source has no file here."""
        parts = []
        for paths, keys, slices in self._rows.get(name, []):
            here = pa.array(slices >= 0)
            ids = read_parquet(paths, ROW_IDS, ["catalogue_id"])["catalogue_id"]
            parts.append(
                pa.table(
                    [ids.filter(here), pa.array(keys).filter(here)], schema=ROW_IDS
                )
            )
        return pa.concat_tables(parts) if parts else None


class _Part:
    """The xids of one region of the registry or of the earlier passes in a
    view. The rows of a catalogue release, and the rows by key from the
    second search on, are indexed on first use, and the cache keeps them with
    the region: a lookup then reads only the rows that it can find."""

    def __init__(self, xids: pa.Table) -> None:
        self.xids = xids
        self.num_rows = xids.num_rows
        self._releases: dict[tuple[str, str], np.ndarray] = {}
        self._searched = False
        self._keys: np.ndarray | None = None
        self._key_rows: np.ndarray | None = None

    def release_rows(self, catalogue: str, release: str) -> np.ndarray:
        """The rows of a catalogue release, ascending."""
        rows = self._releases.get((catalogue, release))
        if rows is None:
            hit = pc.and_(
                pc.equal(self.xids["catalogue"], catalogue),
                pc.equal(self.xids["release"], release),
            ).fill_null(False)
            rows = np.flatnonzero(hit.to_numpy()).astype(np.int32)
            self._releases[catalogue, release] = rows
        return rows

    def key_rows(self, keys: np.ndarray) -> np.ndarray:
        """The rows whose key is one of `keys`, sorted and unique, ascending."""
        # Sorting the keys costs a few searches, which a part searched once,
        # as most are in a small pass, never repays.
        if not self._searched:
            self._searched = True
            hit = pc.is_in(self.xids[KEY], value_set=pa.array(keys, pa.int64()))
            return np.flatnonzero(hit.to_numpy()).astype(np.int32)
        if self._keys is None:
            keys_of = self.xids[KEY].to_numpy()
            self._key_rows = np.argsort(keys_of, kind="stable").astype(np.int32)
            self._keys = keys_of[self._key_rows]
        assert self._key_rows is not None
        low = np.searchsorted(self._keys, keys, "left")
        count = np.searchsorted(self._keys, keys, "right") - low
        at = np.repeat(low - np.cumsum(count) + count, count) + np.arange(count.sum())
        return np.sort(self._key_rows[at])


class _Held(NamedTuple):
    """The latest record of each catalogue id that `_View.lookup` searched."""

    # 0 where none or retired.
    key: np.ndarray
    # True where its ID is retired.
    dead: np.ndarray
    # True where a claim, a link or a twin of an earlier ingest put it there.
    claimed: np.ndarray


@dataclass
class _View:
    """What the registry and the earlier passes hold in some regions."""

    # The xids of each region in turn, not sorted by order.
    parts: list[_Part]
    # Keys whose ID is retired.
    dead: np.ndarray
    # Sorted by cell. Empty unless `_view` reads them for matching.
    candidates: pa.Table
    # The registry xids that a row of the run moved off their key, as its
    # first four columns: the key no longer holds them (`with_keys`).
    moved: Collection[tuple[str, str, str, int]] = frozenset()

    @property
    def xids(self) -> pa.Table:
        return pa.concat_tables(
            [VIEW_XIDS.empty_table(), *(part.xids for part in self.parts)]
        )

    def of(self, catalogue: str, release: str) -> pa.Table:
        return pa.concat_tables(
            [VIEW_XIDS.empty_table()]
            + [
                part.xids.take(part.release_rows(catalogue, release))
                for part in self.parts
            ]
        )

    def lookup(self, catalogue: str, release: str, catalogue_ids: pa.Array) -> _Held:
        """The latest record of each catalogue id."""
        found = [VIEW_XIDS.empty_table()]
        for part in self.parts:
            rows = part.release_rows(catalogue, release)
            if rows.size:
                ids = part.xids["catalogue_id"].take(rows)
                hit = pc.is_in(ids, value_set=catalogue_ids).to_numpy()
                found.append(part.xids.take(rows[hit]))
        xids = pa.concat_tables(found)
        n = len(catalogue_ids)
        if not xids.num_rows:
            return _Held(np.zeros(n, np.int64), np.zeros(n, bool), np.zeros(n, bool))
        xids = xids.take(pc.sort_indices(xids["order"]))
        at = latest_index(catalogue_ids, xids["catalogue_id"].combine_chunks())
        latest = np.maximum(at, 0)
        keys = np.where(at >= 0, xids[KEY].to_numpy()[latest], 0)
        dead = np.isin(keys, self.dead) & (keys != 0)
        claimed = _bools(xids, "claimed")[latest] & (at >= 0)
        return _Held(np.where(dead, 0, keys), dead, claimed)

    def with_keys(self, keys: np.ndarray) -> _View:
        """The view with only the xids of these keys. `holds` of them gives
        the same result, faster."""
        wanted = np.unique(np.asarray(keys, np.int64))
        moved_keys = np.array(sorted({m[3] for m in self.moved}), np.int64)
        parts = []
        for part in self.parts:
            xids = part.xids.take(part.key_rows(wanted))
            at = np.flatnonzero(np.isin(xids[KEY].to_numpy(), moved_keys))
            if at.size:
                picked = xids.take(at).select(VIEW_XIDS.names[:4]).columns
                records = zip(*(column.to_pylist() for column in picked))
                gone = [a for a, r in zip(at.tolist(), records) if r in self.moved]
                keep = np.ones(xids.num_rows, bool)
                keep[gone] = False
                xids = xids.filter(pa.array(keep))
            parts.append(_Part(xids))
        return _View(parts, self.dead, self.candidates, self.moved)

    def holds(
        self, catalogues: Iterable[tuple[str, str]], keys: np.ndarray
    ) -> np.ndarray:
        """Whether each key already holds an id of one of these catalogue
        releases."""
        held = [np.zeros(0, np.int64)]
        for catalogue, release in catalogues:
            held += [
                part.xids[KEY].to_numpy()[part.release_rows(catalogue, release)]
                for part in self.parts
            ]
        return np.isin(keys, np.concatenate(held))

    def catalogues(self, keys: list[int]) -> dict[int, set[tuple[str, str]]]:
        found: dict[int, set[tuple[str, str]]] = {key: set() for key in keys}
        picked = self.with_keys(np.array(keys, np.int64)).xids
        for key, catalogue, release in zip(
            picked[KEY].to_pylist(),
            picked["catalogue"].to_pylist(),
            picked["release"].to_pylist(),
        ):
            found[key].add((catalogue, release))
        return found


class _Kept:
    """Maps the keys that rows joined to the key kept for their object."""

    def __init__(
        self,
        kept: dict[int, int],
        catalogues: dict[int, set[tuple[str, str]]] | None = None,
    ) -> None:
        self.keys = np.array(sorted(kept), np.int64)
        self.values = np.array([kept[k] for k in self.keys.tolist()], np.int64)
        # The catalogue releases that the keys of each object hold.
        self.catalogues = catalogues or {}

    def __call__(self, keys: np.ndarray) -> np.ndarray:
        return map_sorted(self.keys, self.values, keys, keys)


class IngestRun:
    """One ingest. Make it with `start` in a `with` block; `commit` ends it."""

    def __init__(
        self,
        registry: Registry,
        backup_root: Path,
        tables: Sequence[TableDef],
        metadata: TableDef,
    ) -> None:
        self.registry = registry
        self.backup_root = backup_root
        self.tables = tuple(tables)
        self.metadata = metadata
        self.all_tables = (metadata, *self.tables)
        self.ingest = registry.last_ingest + 1
        self.staging = registry.dir / "staging" / ingest_name(self.ingest)
        self.passes: list[PassState] = []
        self.sources: dict[str, Source] = {}
        self.unions: list[_Union] = []
        self.union_catalogues: dict[int, set[tuple[str, str]]] = {}
        # (catalogue, release, id, old key) of the ids that `_claims` moved.
        self.moved_ids: set[tuple[str, str, str, int]] = set()
        # Keys that a minting row joined after their own pass, or that `mint`
        # gives an ID.
        self.mintable_joins: set[int] = set()
        self.conflicts = Tally("conflicts")
        # Claims that moved to the object of the row that makes them.
        self.moved = Tally("moved claims")
        # Older links that the run's own links delete (`_record_deletes`).
        self.deleted = Tally("deleted links")
        # Claimed id, as `catalogue/release/id` → the work that gives it.
        self.citations: dict[str, str] = {}
        self.joins = Tally("joins")
        # The tallies of the inputs of the passes, which the report file lists
        # in full after the run's own.
        self.events: list[Tally] = []
        # The regions of the views of the pass under way. `add` empties them
        # at its end: the dead IDs and the rows of the run change between
        # passes, and the work between passes needs the memory.
        self._cache: dict[int, tuple[_Part, pa.Table | None, np.ndarray]] = {}
        self._cache_rows = 0
        self._run_cache: dict[int, tuple[_Part, pa.Table | None, pa.Table | None]] = {}
        self._run_cache_rows = 0
        # The ranked distances of the keys of the earlier passes, by region.
        self._limits: dict[int, pa.Table] = {}
        # The centre regions of the views of the sweep under way that read
        # each region, and the centre at hand: see `_sweep`.
        self._uses: dict[int, list[int]] = {}
        self._centre = 0
        self._kept = _Kept({})
        self._roots: _Kept | None = None
        self.extensions: list[Extension] = []
        self._row_ids: dict[str, list[pa.Table]] = defaultdict(list)
        self._extension_slugs: list[str] = []
        self._writer = None
        self._committed = False
        self._done = False
        # Registry IDs that a superseding source left, sorted; None until the
        # passes of the superseding sources and their old releases end.
        self._superseded: np.ndarray | None = None
        # Registry IDs that `drop_unreached` took from the later passes, sorted.
        self._dropped = np.zeros(0, np.int64)

    @classmethod
    def start(
        cls,
        root: Path = REGISTRY_ROOT,
        backup_root: Path = REGISTRY_BACKUP_DIR,
        tables: Sequence[TableDef] = TABLES,
        metadata: TableDef = METADATA,
    ) -> IngestRun:
        """Take the minting lock and remove what a failed run left behind."""
        registry = Registry(root)
        writer = registry.writer()
        writer.__enter__()
        try:
            registry.clean()
            run = cls(registry, backup_root, tables, metadata)
        except BaseException:
            writer.__exit__(None, None, None)
            raise
        run._writer = writer
        logger.info("extrasolar ingest %d in %s", run.ingest, root)
        return run

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind, error, trace) -> None:
        if not self._done:
            self.abort()

    def abort(self) -> None:
        """Remove the segment and the tables of the run and release the lock.
        The staging stays for a look at what the passes wrote, until the next
        run starts (`Registry.clean`). No run takes up the passes of another."""
        if not self._committed:
            kept = (
                f"; its staging stays in {self.staging} until the next ingest starts"
                if self.staging.exists()
                else ""
            )
            logger.warning(
                "extrasolar ingest %d stopped before its commit%s", self.ingest, kept
            )
            shutil.rmtree(self.registry.segment_dir(self.ingest), ignore_errors=True)
            for slug in self._slugs():
                shutil.rmtree(
                    self.registry.tables_dir / slug / ingest_name(self.ingest),
                    ignore_errors=True,
                )
        self._release()

    def _release(self) -> None:
        self._done = True
        if self._writer is not None:
            self._writer.__exit__(None, None, None)
            self._writer = None

    def _slugs(self) -> list[str]:
        return [table.slug for table in self.all_tables] + self._extension_slugs

    def extend(self, extension: Extension) -> None:
        """Add an extension, which builds its content at commit."""
        unknown = set(extension.sources) - set(self.sources)
        if unknown:
            raise ValueError(f"{extension.name}: no pass of {sorted(unknown)}")
        self.extensions.append(extension)

    def _pass_dir(self, number: int) -> Path:
        return self.staging / f"p{number:02d}"

    def _table_dir(self, table: TableDef) -> Path:
        return self.registry.tables_dir / table.slug / ingest_name(self.ingest)

    # Staging

    def add(
        self,
        source: Source,
        batches: Iterable[pa.Table | pa.RecordBatch],
        complete: bool = True,
    ) -> dict[str, int]:
        """Run one pass over `source`; returns its counts.

        `complete` is false when the batches hold only part of the source. An
        ingest with a partial pass retires no ID.
        """
        if source.name in self.sources:
            raise ValueError(f"{source.name} is already in this ingest")
        if not source.permanent and source.matcher is not None:
            raise ValueError(f"{source.name} is not permanent and has a matcher")
        # A source that is not permanent settles its claims on the joins of
        # the passes before it.
        if source.permanent and not all(s.permanent for s in self.sources.values()):
            raise ValueError(
                f"{source.name} is permanent and comes after a source that is not"
            )
        # The superseded IDs settle before the first pass that supersedes nothing.
        if source.supersedes and any(not s.supersedes for s in self.sources.values()):
            raise ValueError(
                f"{source.name} supersedes a release, so it runs before every"
                " other pass"
            )
        self._settle_superseded(source)
        self.sources[source.name] = source
        state = PassState(
            len(self.passes), source, complete, self._source_fields(source)
        )
        self.passes.append(state)
        # A pass that raises aborts the run, so the log is the only record of
        # the events it tallied.
        try:
            self._stage(state, batches)
            self._roots = None
            if not source.permanent:
                self._settle(state)
            # All claims go before the links, so that the region order does
            # not decide between them.
            for region in self._sweep(state.regions):
                self._resolve_claims(state, region)
            self._roots = None
            # A link sees an object as taken when a claim took one of its keys.
            state.claimed.add_roots(self._object_root)
            for region in self._sweep(state.regions):
                self._resolve(state, region)
            self._finish_pass(state)
            self._cache.clear()
            self._cache_rows = 0
            self._run_cache.clear()
            self._run_cache_rows = 0
            self._limits.clear()
        finally:
            if dead := state.counts.get("retired_hits"):
                logger.warning(
                    "%s: %d catalogue ids belong to dead IDs (retired, superseded"
                    " or dropped) and get new ones",
                    source.name,
                    dead,
                )
            self.conflicts.log(logger)
            self.moved.log(logger)
        logger.info("%s: %s", source.name, dict(state.counts))
        return dict(state.counts)

    def _replaced(self) -> set[tuple[str, str]]:
        """The releases that a source of the run supersedes at this ingest:
        no earlier ingest ran that source."""
        ran = {
            (source["catalogue"], source["release"])
            for entry in self.registry.ingests
            for source in entry["sources"]
        }
        return {
            pair
            for s in self.sources.values()
            if (s.catalogue, s.release) not in ran
            for pair in s.supersedes
        }

    def _claim_only(self, source: Source) -> list[tuple[str, str]]:
        """The `claim_only` releases of a source, with the releases of the
        run that supersede them."""
        found = set(source.claim_only)
        for other in self.sources.values():
            if found & set(other.supersedes):
                found.add((other.catalogue, other.release))
        return sorted(found)

    def _settle_superseded(self, source: Source) -> None:
        """Before the first pass that supersedes nothing, find the registry IDs
        that a superseded release minted and that no superseding row reached."""
        if self._superseded is not None or not self.passes or source.supersedes:
            return
        replaced = self._replaced()
        if not replaced:
            self._superseded = np.zeros(0, np.int64)
            return
        joined = self._join()[0]
        keys = np.fromiter(joined, np.int64, len(joined))
        order = np.argsort(keys)
        keys = keys[order]
        roots = np.fromiter(joined.values(), np.int64, len(joined))[order]
        # Per region, only the minted IDs and the roots of joined keys: a
        # switch of Gaia releases reaches ~270 M keys.
        reached, reached_roots = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)]
        for state in self.passes:
            for region in state.regions:
                here = np.unique(self._read_keys(state.number, region))
                reached.append(here[here > 0])
                at = find_sorted(keys, here)
                reached_roots.append(roots[at[at >= 0]])
        # An ID that a second claim of a row joined to its object is reached
        # too, such as the Hipparcos ID of a Gaia star.
        of_roots = np.isin(roots, np.concatenate(reached_roots))
        reached.append(keys[of_roots & (keys > 0)])
        # Sorted in place with its repeats: np.unique of ~180 M IDs peaks at
        # ~11 GB and leaves ~8 GB of the process heap behind.
        kept = np.concatenate(reached)
        del reached
        kept.sort()
        wanted = pa.array([f"{c}/{r}" for c, r in sorted(replaced)])
        found = [np.zeros(0, np.int64)]
        for region in self.registry.part_regions("xids"):
            # A deleted mint link still names the release that minted the ID.
            xids = self.registry.read_xids(
                region,
                ["catalogue", "release", "id", "link"],
                rebuild=True,
                deleted=True,
            )
            named = pc.binary_join_element_wise(xids["catalogue"], xids["release"], "/")
            # An ID that another catalogue minted only holds a claim of an old
            # id, and stays.
            home = pc.and_(pc.is_in(named, wanted), pc.equal(xids["link"], MINT))
            ids = np.unique(xids["id"].filter(home).to_numpy())
            # A survivor of a merge that another catalogue minted stays.
            own = ids[self.registry.live_end(ids) == ids]
            left = own[find_sorted(kept, own) < 0]
            # The states of the regions at hand only: those of every region
            # peak at ~23 GB.
            states = self.registry.id_states(np.unique(key_region(left)).tolist())
            found.append(left[~states.has_status(left, RETIRED)])
        live = np.unique(np.concatenate(found))
        self._superseded = live
        logger.warning(
            "%d live IDs that %s minted were not reached by a row of the passes"
            " that supersede it: they are superseded and retire. First ones: %s",
            live.size,
            sorted(f"{c}/{r}" for c, r in replaced),
            live[:REPORT_EXAMPLES].tolist(),
        )

    def _source_fields(self, source: Source) -> list[pa.Field]:
        """The table columns that the rows of `source` carry."""
        fields: dict[str, pa.Field] = {}
        for table in self.all_tables:
            for group in table.groups_of(source.name):
                for column in group.columns:
                    if column.name in (*MATCH_NAMES, CELL, KEY, SEQ):
                        raise ValueError(f"{column.name} is a name the engine uses")
                    if fields.setdefault(column.name, column).type != column.type:
                        raise ValueError(f"{column.name} has two types")
        return list(fields.values())

    def _stage(self, state: PassState, batches: Iterable[pa.Table | pa.RecordBatch]):
        buffered: dict[int, list[pa.Table]] = defaultdict(list)
        held = 0
        for batch in batches:
            table = self._conform(state, pa.table(batch))
            if not table.num_rows:
                continue
            region = region_of(table[CELL].to_numpy())
            order = np.argsort(region, kind="stable")
            region = region[order]
            table = table.take(order)
            starts = np.flatnonzero(np.r_[True, region[1:] != region[:-1]])
            for start, end in zip(starts, np.r_[starts[1:], region.size]):
                buffered[int(region[start])].append(table.slice(start, end - start))
            held += table.num_rows
            if held >= FLUSH_ROWS:
                self._flush(state, buffered)
                held = 0
        self._flush(state, buffered)

    def _conform(self, state: PassState, table: pa.Table) -> pa.Table:
        source = state.source
        names = table.column_names
        missing = [name for name in REQUIRED if name not in names]
        missing += [f.name for f in state.fields if f.name not in names]
        if missing:
            raise ValueError(f"{source.name}: columns missing: {missing}")
        columns = {}
        for column in (*MATCH_FIELDS, *state.fields):
            if column.name in names:
                columns[column.name] = table[column.name].cast(column.type)
            else:
                columns[column.name] = pa.nulls(table.num_rows, column.type)
        columns["mint"] = columns["mint"].fill_null(False)
        if source.kind is not None:
            columns["match_kind"] = columns["match_kind"].fill_null(source.kind)
        table = pa.table(columns)
        if pc.any(pc.and_(table["mint"], pc.is_null(table["catalogue_id"]))).as_py():
            raise ValueError(f"{source.name}: a minting row has no catalogue id")
        ra, dec = floats(table, "match_ra"), floats(table, "match_dec")
        valid = np.isfinite(ra) & np.isfinite(dec) & (np.abs(dec) <= 90)
        if not valid.all():
            dropped = int((~valid).sum())
            logger.warning("%s: %d rows without a valid position", source.name, dropped)
            state.counts["invalid"] += dropped
            table = table.filter(pa.array(valid))
            ra, dec = ra[valid], dec[valid]
        state.shaped |= any(
            table[name].null_count < table.num_rows for name in SHAPE_COLUMNS
        )
        if not source.permanent:
            if pc.sum(pc.list_value_length(table["links"])).as_py():
                raise ValueError(
                    f"{source.name}: a row has links, and the source is not"
                    " permanent; give them as claims, which it never joins"
                )
            if pc.any(table["mint"]).as_py() or table["catalogue_id"].null_count:
                raise ValueError(
                    f"{source.name}: a row mints or has no catalogue id,"
                    " and the source is not permanent"
                )
            start = state.counts["rows"]
            table = table.append_column(
                SEQ, pa.array(np.arange(start, start + table.num_rows))
            )
        state.counts["rows"] += table.num_rows
        return table.append_column(CELL, pa.array(sky.cells(ra, dec)))

    def _flush(self, state: PassState, buffered: dict[int, list[pa.Table]]) -> None:
        for region, parts in buffered.items():
            directory = self._pass_dir(state.number) / "in" / f"{region:03d}"
            rows = pa.concat_tables(parts)
            write_parquet(rows, directory / f"{state.batches:06d}.parquet")
            state.regions.add(region)
            state.staged[region] += rows.num_rows
        state.batches += 1
        buffered.clear()

    def _staged(
        self, number: int, region: int, columns: list[str] | None = None
    ) -> pa.Table:
        paths = self._staged_files("in", region, number)
        return pa.concat_tables([pq.read_table(p, columns=columns) for p in paths])

    def _staged_files(
        self, kind: str, region: int, number: int | None = None
    ) -> list[Path]:
        """The `kind` files of a region of pass `number`, or of each pass in
        turn."""
        numbers = [p.number for p in self.passes] if number is None else [number]
        return [
            path
            for n in numbers
            for path in sorted(
                (self._pass_dir(n) / kind / f"{region:03d}").glob("*.parquet")
            )
        ]

    def _match_rows(
        self, number: int, region: int, columns: list[str] | None = None
    ) -> tuple[pa.Table, np.ndarray]:
        """The match columns, or `columns`, of a staged region sorted by
        catalogue id, and the order.

        The sort makes the run keys independent of the batch order.
        """
        rows = self._staged(number, region, columns or [*MATCH_NAMES, CELL])
        order = pc.sort_indices(
            rows, sort_keys=[("catalogue_id", "ascending", "at_end")]
        ).to_numpy()
        return rows.take(order), order

    def _keys_path(self, number: int, region: int) -> Path:
        return region_file(self._pass_dir(number) / "keys", region)

    def _read_keys(self, number: int, region: int) -> np.ndarray:
        return pq.read_table(self._keys_path(number, region))[KEY].to_numpy()

    def _write_keys(
        self, number: int, region: int, keys: np.ndarray, order: np.ndarray
    ) -> None:
        """Write keys of sorted rows in the staged row order."""
        staged = np.empty(keys.size, np.int64)
        staged[order] = keys
        write_parquet(pa.table({KEY: staged}), self._keys_path(number, region))

    # Views

    def _hood(self, region: int) -> list[int]:
        return [region, *sky.neighbour_regions(region)]

    def _sweep(self, regions: Iterable[int]) -> Iterator[int]:
        """`regions` in order, each the centre of a view of its hood. Meanwhile
        the caches drop the region whose next such view comes last (Belady's
        rule): a pass over the sky then reads ~30% fewer registry rows than
        by LRU."""
        centres = sorted(regions)
        uses: dict[int, list[int]] = defaultdict(list)
        for centre in centres:
            for region in self._hood(centre):
                uses[region].append(centre)
        self._uses = uses
        try:
            for centre in centres:
                self._centre = centre
                yield centre
        finally:
            self._uses = {}

    def _next_use(self, region: int) -> float:
        """The centre of the next view of the sweep that reads `region`, inf
        when none does."""
        uses = self._uses.get(region, [])
        at = bisect.bisect_left(uses, self._centre)
        return uses[at] if at < len(uses) else math.inf

    def _registry_region(
        self, region: int, matching: bool
    ) -> tuple[_Part, pa.Table | None, np.ndarray]:
        """The xids by live key, the candidates and the dead keys of a region.
        Without `matching`, the candidates can be None."""
        entry = self._cache.pop(region, None)
        if entry is None or (matching and entry[1] is None):
            if entry is None:
                view_xids, dead = self._registry_xids(region)
                entry = (_Part(view_xids), None, dead)
                self._cache_rows += view_xids.num_rows
            if matching:
                candidates = self._registry_candidates(region)
                entry = (entry[0], candidates, entry[2])
                self._cache_rows += candidates.num_rows
        self._cache[region] = entry
        self._cache_rows = _evict(self._cache, self._cache_rows, self._next_use)
        return entry

    def dead(self, keys: np.ndarray) -> np.ndarray:
        """The registry IDs of `keys` that no link of the run reaches, sorted:
        those that are retired, superseded or dropped (`drop_unreached`)."""
        return unique_sorted(keys[self._retired(keys) | self._gone(keys)])

    def _retired(self, keys: np.ndarray) -> np.ndarray:
        """Whether the registry ID of each key is retired."""
        # An alias can lead to an ID in another region.
        regions = np.flatnonzero(np.bincount(region_of(cell_of(keys)))).tolist()
        retired = pa.array(self.registry.retired(regions), pa.int64())
        return pc.is_in(pa.array(keys, pa.int64()), value_set=retired).to_numpy(
            zero_copy_only=False
        )

    def _gone(self, ids: np.ndarray) -> np.ndarray:
        """Whether each registry ID is superseded or dropped."""
        gone = find_sorted(self._dropped, ids) >= 0
        if self._superseded is not None:
            gone |= find_sorted(self._superseded, ids) >= 0
        return gone

    def _registry_xids(self, region: int) -> tuple[pa.Table, np.ndarray]:
        """The registry xids of `region` that hold, by live key (VIEW_XIDS),
        and their dead keys (`dead`).

        The superseded and dropped IDs change during the run, so each read
        applies them."""
        path = region_file(self.staging / VIEW_DIR / "xids", region)
        if path.exists():
            stored = pq.read_table(path)
            view_xids = stored.select(VIEW_XIDS.names)
            keys = view_xids[KEY].to_numpy()
            retired = _bools(stored, VIEW_RETIRED)
        else:
            xids = self.registry.read_xids(
                region,
                ["catalogue", "release", "catalogue_id", "id", "ingest", "link"],
                rebuild=True,
            )
            keys = self.registry.live_end(xids["id"].to_numpy())
            view_xids = pa.table(
                [
                    xids["catalogue"],
                    xids["release"],
                    xids["catalogue_id"],
                    pa.array(keys, pa.int64()),
                    xids["ingest"].cast(pa.int64()),
                    pc.equal(xids["link"], MINT).fill_null(False),
                    pc.equal(xids["link"], CLAIM).fill_null(False),
                ],
                schema=VIEW_XIDS,
            )
            retired = self._retired(keys)
            write_parquet(
                view_xids.append_column(VIEW_RETIRED, pa.array(retired)), path
            )
        return view_xids, unique_sorted(keys[retired | self._gone(keys)])

    def _registry_candidates(self, region: int) -> pa.Table:
        """The match candidates of the live registry IDs of `region` that are
        not superseded or dropped. The stored view holds every live ID."""
        path = region_file(self.staging / VIEW_DIR / "candidates", region)
        if path.exists():
            candidates = pq.read_table(path)
        else:
            positions = self.registry.positions(
                region, ["id", "ra", "dec", "mag", "pos_error", "size", "kind"]
            )
            candidates = _candidates(positions.rename_columns({"id": KEY}))
            write_parquet(candidates, path)
        gone = self._gone(candidates[KEY].to_numpy())
        return candidates.filter(pa.array(~gone)) if gone.any() else candidates

    def _live_positions(self, region: int, columns: list[str]) -> pa.Table:
        """`columns` of the registry positions of the live IDs of `region`
        that are not superseded or dropped."""
        positions = self.registry.positions(region, ["id", *columns])
        gone = self._gone(positions["id"].to_numpy())
        return positions.filter(pa.array(~gone)) if gone.any() else positions

    def _run_region(
        self, state: PassState, region: int, matching: bool
    ) -> tuple[_Part, pa.Table | None, pa.Table | None]:
        """The xids, the candidates and the shapes of the earlier passes in a
        region. Without `matching`, the candidates and shapes can be None."""
        entry = self._run_cache.pop(region, None)
        earlier = [self._pass_dir(p.number) for p in self.passes[: state.number]]
        if entry is None:
            files = [
                path
                for base in earlier
                for path in sorted((base / "xids" / f"{region:03d}").glob("*.parquet"))
            ]
            xids = read_parquet(files, RUN_XIDS, [*VIEW_XIDS.names[:4], "link"])
            xids = pa.table(
                [
                    *xids.columns[:4],
                    pa.array(np.full(xids.num_rows, self.ingest), pa.int64()),
                    pc.equal(xids["link"], MINT).fill_null(False),
                    pa.array(np.zeros(xids.num_rows, bool)),
                ],
                schema=VIEW_XIDS,
            )
            entry = (_Part(xids), None, None)
            self._run_cache_rows += xids.num_rows
        if matching and entry[1] is None:
            files = [
                path
                for base in earlier
                for path in sorted(
                    (base / "pending" / f"{region:03d}").glob("*.parquet")
                )
            ]
            shapes = read_parquet(
                [
                    path
                    for base in earlier
                    if (path := region_file(base / SHAPE_DIR, region)).exists()
                ],
                SHAPES,
            )
            entry = (entry[0], _candidates(read_parquet(files, PENDING)), shapes)
            self._run_cache_rows += entry[1].num_rows + shapes.num_rows
        self._run_cache[region] = entry
        self._run_cache_rows = _evict(
            self._run_cache, self._run_cache_rows, self._next_use
        )
        return entry

    def _view(self, state: PassState, regions: Iterable[int], matching: bool) -> _View:
        """Without `matching`, the candidates are empty: only `_pairs` reads
        them, and they take a quarter of the time of a registry region."""
        xids, candidates, shapes, dead = [], [], [], []
        for region in regions:
            reg_xids, reg_candidates, reg_dead = self._registry_region(region, matching)
            run_xids, run_candidates, run_shapes = self._run_region(
                state, region, matching
            )
            xids += [reg_xids, run_xids]
            dead.append(reg_dead)
            if matching:
                assert reg_candidates is not None and run_candidates is not None
                assert run_shapes is not None
                candidates += [reg_candidates, run_candidates]
                shapes.append(run_shapes)
        if not matching:
            return _View(
                xids, np.concatenate(dead), CANDIDATES.empty_table(), self.moved_ids
            )
        all_candidates = pa.concat_tables(candidates)
        # Each region's candidates are sorted, which a stable sort of numpy
        # takes as runs.
        fine = all_candidates["fine"].to_numpy()
        all_candidates = all_candidates.take(np.argsort(fine, kind="stable"))
        all_shapes = pa.concat_tables(shapes)
        if all_shapes.num_rows:
            all_candidates = _with_shapes(all_candidates, all_shapes, self._object_root)
        return _View(xids, np.concatenate(dead), all_candidates, self.moved_ids)

    # The objects so far, for a source that reads them before its pass

    def _object_root(self, keys: np.ndarray) -> np.ndarray:
        """The key of the object that each key joined so far."""
        if self._roots is None:
            roots, *_, catalogues = self._join()
            self._roots = _Kept(roots, catalogues)
        return self._roots(np.asarray(keys, np.int64))

    def objects(self, region: int) -> pa.Table:
        """The objects of `region` so far: the live registry positions, then
        the new objects of the passes run. Columns `key`, `ra`, `dec` and
        `source`, the source of the position. A key joined to another counts
        as that object, with the position of its first row here."""
        columns = [KEY, "ra", "dec", "source"]
        registry = self._live_positions(region, columns[1:])
        parts = [registry.rename_columns(columns)]
        for state in self.passes:
            directory = self._pass_dir(state.number) / "pending" / f"{region:03d}"
            parts.append(
                read_parquet(sorted(directory.glob("*.parquet")), PENDING, columns)
            )
        found = pa.concat_tables(parts)
        roots = self._object_root(found[KEY].to_numpy())
        first = np.sort(np.unique(roots, return_index=True)[1])
        return found.take(first).set_column(0, KEY, pa.array(roots[first]))

    def pass_rows(
        self, keys: np.ndarray, columns: Sequence[str]
    ) -> dict[str, pa.Table]:
        """The staged rows of each pass so far that link to these objects, by
        source: `key` (as `objects` gives it), `catalogue_id`, and the
        `columns` that the source carries or that are match columns."""
        wanted = np.unique(self._object_root(keys))
        regions = sorted(
            {
                near
                for region in np.unique(key_region(wanted)).tolist()
                for near in self._hood(region)
            }
        )
        found: dict[str, pa.Table] = {}
        for state in self.passes:
            carried = [
                name
                for name in (*MATCH_NAMES, *(f.name for f in state.fields))
                if name in columns and name != "catalogue_id"
            ]
            parts = []
            for region in regions:
                if region not in state.regions:
                    continue
                roots = self._object_root(self._read_keys(state.number, region))
                at = np.flatnonzero(find_sorted(wanted, roots) >= 0)
                if not at.size:
                    continue
                rows = self._staged(state.number, region, ["catalogue_id", *carried])
                parts.append(
                    rows.take(at).append_column(KEY, pa.array(roots[at], pa.int64()))
                )
            if parts:
                found[state.source.name] = pa.concat_tables(parts)
        return found

    def unreached(self, keys: np.ndarray) -> np.ndarray:
        """The registry IDs of `keys` that no staged row of the passes so far
        links to, sorted, which `pass_rows` would give nothing."""
        wanted = np.unique(self._object_root(keys))
        regions = sorted(
            {
                near
                for region in np.unique(key_region(wanted)).tolist()
                for near in self._hood(region)
            }
        )
        reached = np.zeros(wanted.size, bool)
        for state in self.passes:
            for region in regions:
                if region in state.regions:
                    roots = self._object_root(self._read_keys(state.number, region))
                    at = find_sorted(wanted, roots)
                    reached[at[at >= 0]] = True
        return wanted[~reached & (wanted > 0)]

    def unreached_in(self, region: int, keys: np.ndarray) -> np.ndarray:
        """The objects of `keys` that no staged row of `region` in the passes
        so far links to, sorted: a first cut of `unreached` while the links
        of `region` are read. Nearly every key is reached here, so the sky's
        keys are never held at once."""
        wanted = np.unique(self._object_root(keys))
        reached = np.zeros(wanted.size, bool)
        for state in self.passes:
            if region in state.regions:
                roots = self._object_root(self._read_keys(state.number, region))
                at = find_sorted(wanted, roots)
                reached[at[at >= 0]] = True
        return wanted[~reached]

    def drop_unreached(self, keys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The IDs of `keys` that are `unreached`: those dropped, and those
        that wait for later passes, each sorted.

        Those of a table that a pass so far is the home of are dropped. Like
        superseded IDs, they are dead to the passes that follow: no id, claim
        or position of a later row reaches them, so they have no row, and a
        complete ingest retires them. A later row that never mints, such as a
        paper's, then cannot keep with no position an ID that the rows before
        it left. An ID of another table waits for the passes of its table,
        such as a galaxy that a SIMBAD oid links, which the galaxy passes
        reach after the star systems."""
        gone = self.unreached(keys)
        homes = np.array(sorted({s.home for s in self.sources.values()}), np.int64)
        ours = np.isin(table_of(gone), homes)
        dropped, waiting = gone[ours], gone[~ours]
        logger.info(
            "%d registry IDs that no row so far reaches: %d dropped, %d of"
            " tables that later passes mint wait for them",
            gone.size,
            dropped.size,
            waiting.size,
        )
        self._dropped = np.union1d(self._dropped, dropped)
        return dropped, waiting

    def merged(self, table: TableDef, rows_of: dict[str, pa.Table]) -> pa.Table:
        """The rows of `table` from the rows of each source that `pass_rows`
        gives, merged by source order. `id` holds the key."""
        found = _merge_table(table, rows_of)
        return (
            found
            if found is not None
            else merge_by_source_order(
                table, pa.table({"id": pa.array([], pa.int64())})
            )
        )

    def links(
        self, region: int, catalogues: Sequence[tuple[str, str]], exclude: bool = False
    ) -> pa.Table:
        """The catalogue ids of `region` in the registry and the passes so far,
        with the key of their object (`catalogue`, `release`, `catalogue_id`,
        `key`, and `registry`, true for a link of the registry), oldest first.
        Only these catalogue releases, or all others when `exclude`. A dead ID
        (`dead`) holds none."""

        def keep(xids: pa.Table) -> pa.Table:
            hit = of_releases(xids, catalogues)
            return xids.filter(pc.invert(hit) if exclude else hit)

        def flagged(xids: pa.Table, registry: bool) -> pa.Table:
            return xids.append_column(
                "registry", pa.array(np.full(xids.num_rows, registry))
            )

        names = VIEW_XIDS.names[:4]
        stored, dead = self._registry_xids(region)
        xids = keep(stored.select(names))
        alive = pc.invert(pc.is_in(xids[KEY], value_set=pa.array(dead, pa.int64())))
        parts = [flagged(xids.filter(alive), True)]
        for state in self.passes:
            directory = self._pass_dir(state.number) / "xids" / f"{region:03d}"
            files = sorted(directory.glob("*.parquet"))
            parts.append(flagged(keep(read_parquet(files, RUN_XIDS, names)), False))
        found = pa.concat_tables(parts)
        roots = self._object_root(found[KEY].to_numpy())
        return found.set_column(3, KEY, pa.array(roots, pa.int64()))

    def row_keys(self, name: str) -> pa.Table:
        """The rows of the pass of source `name`: `catalogue_id`, `key` (as
        `objects` gives it) and `new`, true where the row made a new object."""
        (state,) = [s for s in self.passes if s.source.name == name]
        parts = []
        for region in sorted(state.regions):
            keys = self._read_keys(state.number, region)
            ids = self._staged(state.number, region, ["catalogue_id"])
            made = (keys < 0) & (((-1 - keys) >> _PASS_SHIFT) == state.number)
            parts.append(
                ids.append_column(KEY, pa.array(self._object_root(keys))).append_column(
                    "new", pa.array(made)
                )
            )
        if not parts:
            return pa.table(
                {
                    "catalogue_id": pa.array([], pa.string()),
                    KEY: pa.array([], pa.int64()),
                    "new": pa.array([], pa.bool_()),
                }
            )
        return pa.concat_tables(parts)

    def unreached_claims(self, name: str) -> dict[str, list[str]]:
        """The rows of the pass of source `name` with a claim or a link that
        linked nothing: `catalogue_id` → each as `catalogue/release/id`.
        Nothing held the id near the row, or the claim or link was a conflict."""
        (state,) = [s for s in self.passes if s.source.name == name]
        found: dict[str, list[str]] = defaultdict(list)
        for row_id, claim in state.refused:
            found[row_id].append(claim)
        for region, kind in itertools.product(
            sorted(state.regions), (CLAIM_DIR, LINK_DIR)
        ):
            path = region_file(self._pass_dir(state.number) / kind, region)
            if not path.exists():
                continue
            misses = pq.read_table(path)
            ids = self._staged(state.number, region, ["catalogue_id"])["catalogue_id"]
            claims = pc.binary_join_element_wise(
                misses["catalogue"], misses["release"], misses["catalogue_id"], "/"
            )
            for row_id, claim in zip(
                ids.take(misses["row"]).to_pylist(), claims.to_pylist()
            ):
                found[row_id].append(claim)
        return dict(found)

    def positions(self, keys: np.ndarray) -> pa.Table:
        """The position of each object: `key`, `ra`, `dec`, `pmra`, `pmdec`,
        `mag`. A minted ID has its registry position, at `sky.GAIA_EPOCH`. A
        new object has the position of the row that made it."""
        columns = [KEY, "ra", "dec", "pmra", "pmdec", "mag"]
        schema = pa.schema([PENDING.field(name) for name in columns])
        keys = np.unique(np.asarray(keys, np.int64))
        regions = key_region(keys)
        parts = [schema.empty_table()]
        for region in np.unique(regions).tolist():
            here = pa.array(keys[regions == region])
            if pc.any(pc.greater(here, 0)).as_py():
                found = self.registry.positions(region)
                found = found.select(["id", *columns[1:]]).rename_columns(columns)
                parts.append(found.filter(pc.is_in(found[KEY], here)).cast(schema))
            if pc.any(pc.less(here, 0)).as_py():
                for state in self.passes:
                    base = self._pass_dir(state.number) / "pending" / f"{region:03d}"
                    found = read_parquet(
                        sorted(base.glob("*.parquet")), PENDING, columns
                    )
                    parts.append(found.filter(pc.is_in(found[KEY], here)))
        return pa.concat_tables(parts)

    def mint(self, keys: Iterable[int]) -> None:
        """Give the objects of `keys` an ID at the commit, as a minting row
        that joins them does. A source uses it for an object that a pass
        before its own reads as an ID."""
        self.mintable_joins.update(keys)

    def unminted(self) -> np.ndarray:
        """The objects so far, as `objects` gives them, that no minting row
        made or joined, sorted. The commit gives them no ID unless a later
        minting row joins them."""
        joins = np.array(sorted(self.mintable_joins), np.int64)
        self._object_root(np.zeros(0, np.int64))
        assert self._roots is not None
        grouped, roots = self._roots.keys, self._roots.values
        alone, minting = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)]
        for state in self.passes:
            for region in sorted(state.regions):
                directory = self._pass_dir(state.number) / "pending" / f"{region:03d}"
                files = sorted(directory.glob("*.parquet"))
                pending = read_parquet(files, PENDING, [KEY, "mintable"])
                keys = pending[KEY].to_numpy()
                mints = _bools(pending, "mintable") | (find_sorted(joins, keys) >= 0)
                joined = find_sorted(grouped, keys) >= 0
                alone.append(keys[~joined & ~mints])
                minting.append(keys[joined & mints])
        # An object of several keys mints when one of them mints or is an ID.
        minted = np.concatenate(
            [roots[grouped > 0], self._roots(np.concatenate(minting))]
        )
        groups = np.unique(roots)
        lost = groups[(groups < 0) & ~np.isin(groups, minted)]
        return np.unique(np.concatenate([*alone, lost]))

    # Resolving

    def _resolve_claims(self, state: PassState, region: int) -> None:
        """Link the rows of a region by catalogue id and by claim.

        Writes the keys, the xids of the claims, and the claimed ids that
        nothing holds or that move.
        """
        source = state.source
        rows, order = self._match_rows(
            state.number,
            region,
            ["catalogue_id", "mint", "match_exclude", "claims", "twins", "match_z"],
        )
        ids = rows["catalogue_id"].combine_chunks()
        if pc.count(ids).as_py() != pc.count_distinct(ids).as_py():
            raise ValueError(f"{source.name}: a catalogue id is in the input twice")
        # A source that is not permanent looked up its claims in `_settle`.
        view = (
            self._view(state, self._hood(region), matching=False)
            if source.permanent
            else None
        )

        claimed = np.zeros(len(ids), bool)
        if view is not None and not source.labels:
            keys, dead, claimed = view.lookup(source.catalogue, source.release, ids)
            linked = np.flatnonzero(keys)
            excluded = linked[
                self._excluded(
                    linked, keys[linked], rows["match_exclude"].combine_chunks()
                )
            ]
            if excluded.size:
                state.counts["excluded_links"] += excluded.size
                keys[excluded] = 0
            released = self._released(state, region, rows, keys)
            if released.size:
                state.counts["released_links"] += released.size
                keys[released] = 0
        else:
            keys, dead = np.zeros(len(ids), np.int64), np.zeros(len(ids), bool)
        if dead.any():
            state.counts["retired_hits"] += int(dead.sum())
        state.counts["by_id"] += int((keys != 0).sum())
        mints = _bools(rows, "mint")
        self.mintable_joins.update(keys[(keys < 0) & mints].tolist())

        claim_hit, misses, moves = self._claims(
            state, region, view, rows, keys, mints, claimed
        )
        if view is not None:
            claim_hit |= self._twins(state, region, view, rows, keys, mints)
        state.counts["by_claim"] += int(claim_hit.sum())
        for kind, found in ((CLAIM_DIR, misses), (MOVE_DIR, moves)):
            if found is not None:
                self._write_misses(state, region, kind, found, order)
        named = ids.is_valid().to_numpy(zero_copy_only=False) & (not source.labels)
        by_claim = np.flatnonzero(claim_hit & named)
        self._write_xids(
            state, region, [self._xids(source, ids, keys, by_claim, CLAIM)], "0a"
        )
        self._write_keys(state.number, region, keys, order)

    def _released(
        self, state: PassState, region: int, rows: pa.Table, keys: np.ndarray
    ) -> np.ndarray:
        """The rows that their id links to an object that the matcher does
        not keep them in (`Matcher.keeps`), by the redshift limit of the
        object (`best_limits`). An object is the root of its keys, so a
        claim of an earlier pass that joined it to a limited galaxy counts."""
        matcher = state.source.matcher
        z = floats(rows, "match_z")
        at = np.flatnonzero((keys != 0) & np.isfinite(z))
        if matcher is None or not at.size:
            return np.zeros(0, np.int64)
        limits = pa.concat_tables(
            [self._region_limits(state, near) for near in self._hood(region)]
        )
        if not limits.num_rows:
            return np.zeros(0, np.int64)
        sorted_keys, values = best_limits(
            self._object_root(limits[KEY].to_numpy()),
            floats(limits, "z_limit_rank"),
            floats(limits, "z_limit"),
            limits["pass"].to_numpy(),
        )
        limit = map_sorted(sorted_keys, values, self._object_root(keys[at]), np.nan)
        return at[~matcher.keeps(z[at], limit)]

    def _region_limits(self, state: PassState, region: int) -> pa.Table:
        """The keys of a region that the earlier passes give a ranked
        distance, with the pass, the redshift limit and the rank."""
        if region not in self._limits:
            paths = [
                path
                for p in self.passes[: state.number]
                if (
                    path := region_file(self._pass_dir(p.number) / SHAPE_DIR, region)
                ).exists()
            ]
            shapes = read_parquet(
                paths, SHAPES, [KEY, "pass", "z_limit", "z_limit_rank"]
            )
            given = pc.is_finite(shapes["z_limit_rank"]).fill_null(False)
            self._limits[region] = shapes.filter(given)
        return self._limits[region]

    def _resolve(self, state: PassState, region: int) -> None:
        """Link the other rows of a region by link and by position, and make
        new objects of the rest. Runs after `_resolve_claims` of every region."""
        source = state.source
        rows, order = self._match_rows(state.number, region)
        ids = rows["catalogue_id"].combine_chunks()
        keys = self._read_keys(state.number, region)[order]
        mints = _bools(rows, "mint")
        misses, moves = (
            self._read_misses(state, region, kind, order)
            for kind in (CLAIM_DIR, MOVE_DIR)
        )
        has_links = bool(pc.sum(pc.list_value_length(rows["links"])).as_py())
        matching = source.matcher is not None
        # `_resolve_claims` read the view of every region already, so it is
        # read again only where a link or a free row needs it.
        view = None
        if source.permanent and has_links:
            view = self._view(state, self._hood(region), matching)

        link_hit = np.zeros(rows.num_rows, bool)
        if view is not None:
            link_hit, link_misses = self._links(state, region, view, rows, keys, mints)
            state.counts["by_link"] += int(link_hit.sum())
            if link_misses is not None:
                self._write_misses(state, region, LINK_DIR, link_misses, order)
                found = [table for table in (misses, link_misses) if table is not None]
                misses = pa.concat_tables(found)
        free = np.flatnonzero(keys == 0)
        deferred = np.zeros(0, np.int64)
        if free.size and source.permanent and matching:
            if view is None:
                view = self._view(state, self._hood(region), matching)
            if view.candidates.num_rows:
                found = [table for table in (misses, moves) if table is not None]
                deferred = self._pairs(
                    state,
                    region,
                    view,
                    rows,
                    free,
                    pa.concat_tables(found) if found else None,
                )
        fresh = np.setdiff1d(free, deferred)
        keys[fresh] = self._new_objects(state, region, rows, fresh, "0")

        named = ids.is_valid().to_numpy(zero_copy_only=False) & (not source.labels)
        by_link = np.flatnonzero(link_hit & named)
        new = fresh[named[fresh]]
        self._write_xids(
            state,
            region,
            [
                self._xids(source, ids, keys, by_link, CLAIM),
                self._xids(source, ids, keys, new, MINT),
            ],
            "0b",
        )
        self._write_keys(state.number, region, keys, order)

    def _write_misses(
        self,
        state: PassState,
        region: int,
        kind: str,
        found: pa.Table,
        order: np.ndarray,
    ) -> None:
        """Write claimed ids by sorted row, in the staged row order."""
        found = found.set_column(
            0, "row", pa.array(order[found["row"].to_numpy()], pa.int64())
        )
        write_parquet(found, region_file(self._pass_dir(state.number) / kind, region))

    def _read_misses(
        self, state: PassState, region: int, kind: str, order: np.ndarray
    ) -> pa.Table | None:
        """The claimed ids that `_write_misses` wrote, by sorted row."""
        path = region_file(self._pass_dir(state.number) / kind, region)
        if not path.exists():
            return None
        found = pq.read_table(path)
        sorted_row = np.empty_like(order)
        sorted_row[order] = np.arange(order.size)
        return found.set_column(
            0, "row", pa.array(sorted_row[found["row"].to_numpy()], pa.int64())
        )

    def _claims(
        self,
        state: PassState,
        region: int,
        view: _View | None,
        rows: pa.Table,
        keys: np.ndarray,
        mints: np.ndarray,
        claimed: np.ndarray,
    ) -> tuple[np.ndarray, pa.Table | None, pa.Table | None]:
        """Link rows through their claims; `keys` is updated in place.

        Without a view, the claims take the keys that `_settle` found. A
        `_loose` row leaves its object for the objects that its claims link.
        Returns the rows that a claim alone linked, the claimed ids that
        nothing holds yet, and the claimed ids that move, each with its
        sorted row.
        """
        source = state.source
        own = (source.catalogue, source.release)
        claim_hit = np.zeros(rows.num_rows, bool)
        claims = rows["claims"].combine_chunks()
        if not pc.sum(pc.list_value_length(claims)).as_py():
            return claim_hit, None, None
        flat, parent, hit, usable = self._claim_hits(source, view, claims)
        if view is None:
            hit = state.hits.pop(region)
        catalogue, release = flat.field("catalogue"), flat.field("release")
        claimed_id = flat.field("catalogue_id")
        if state.lost:
            lost = pc.is_in(rows["catalogue_id"], pa.array(sorted(state.lost)))
            lost = lost.fill_null(False).to_numpy(zero_copy_only=False)[parent]
            hit[lost] = 0
            usable[lost] = False

        claim_texts = pc.binary_join_element_wise(catalogue, release, claimed_id, "/")
        # No old link of a source that is not permanent holds.
        holders: set[int] = set()
        outranked: dict[int, str] = {}
        # (row, key) of the objects that the row's twins hold: `_twins` joins
        # them, so a claim of one is no conflict.
        twin_held: set[tuple[int, int]] = set()
        if view is not None:
            targets = np.unique(hit[hit != 0])
            near = view.with_keys(targets)
            holders = set(targets[near.holds([own], targets)].tolist())
            twins = rows["twins"].combine_chunks()
            if pc.sum(pc.list_value_length(twins)).as_py():
                twin_hit = view.lookup(*own, pc.list_flatten(twins)).key
                twin_rows = pc.list_parent_indices(twins).to_numpy()
                twin_held = set(zip(twin_rows.tolist(), twin_hit.tolist()))
            if source.supersedes:
                outranked = self._outranked(state, near, parent, hit, claim_texts, keys)
        starts = np.flatnonzero(np.r_[True, parent[1:] != parent[:-1]])
        ends = np.r_[starts[1:], parent.size]
        # Only a row with a claim of another object than its own does
        # anything below, which few rows of a large pass have.
        reaching = (hit != 0) & (hit != keys[parent])
        busy = np.add.reduceat(reaching.astype(np.int64), starts) > 0
        loose = (
            self._loose(state, region, view, keys, claimed, parent, hit, twin_held)
            if view is not None and claimed.any()
            else np.zeros(rows.num_rows, bool)
        )
        of_busy = np.flatnonzero(np.repeat(busy, ends - starts))
        texts = dict(zip(of_busy.tolist(), claim_texts.take(of_busy).to_pylist()))
        starts, ends = starts[busy], ends[busy]
        row_ids = rows["catalogue_id"].take(parent[starts]).to_pylist()
        before = state.claimed.rows(hit)
        # The keys that rows of this region take, by sorted row.
        here: dict[int, int] = {}

        def taker(c: int) -> str:
            target = int(hit[c])
            if target in here:
                return _row_name(source, rows["catalogue_id"][here[target]].as_py())
            return self._claimant(state, int(before[c]))

        moves = source.labels and source.permanent
        # Only the claims of a minting row in the source's own catalogue move:
        # those of other catalogues name objects that are not the source's.
        movable = (
            moves
            & pc.equal(catalogue, source.catalogue)
            .fill_null(False)
            .to_numpy(zero_copy_only=False)
            & mints[parent]
        )
        moved: list[int] = []
        # The claims in the source's own catalogue that reach the row's object.
        found: list[int] = []
        for start, end, row_id in zip(starts, ends, row_ids):
            at = int(parent[start])
            own_key = int(keys[at])
            name = _row_name(source, row_id)
            # A rejected link is a conflict. It never joins two objects.
            links: dict[int, str] = {}
            # The claims of each object that another row took, if they can
            # move, by text.
            taken: dict[int, dict[str, int]] = defaultdict(dict)
            for c in range(start, end):
                target = int(hit[c])
                if not target or target == own_key or target in links:
                    continue
                if c in outranked:
                    self._conflict(
                        source,
                        "a claim reaches an object that another row claims by"
                        " the id that minted it",
                        name,
                        f"{name} claims {texts[c]} → {target}, which"
                        f" {outranked[c]} claims by the id that minted it",
                    )
                    state.counts["outranked"] += 1
                elif target in here or before[c] >= 0:
                    if movable[c]:
                        taken[target].setdefault(texts[c], c)
                        continue
                    self._conflict(
                        source,
                        "a claim reaches an object that another row took in this pass",
                        name,
                        f"{name} claims {texts[c]} → {target}, which"
                        f" {taker(c)} took in this pass",
                    )
                elif (at, target) in twin_held:
                    continue
                elif target in holders:
                    self._conflict(
                        source,
                        "a claim reaches an object that holds an id of the row's"
                        " catalogue",
                        name,
                        f"{name} claims {texts[c]} → {target}, which already holds"
                        f" an id of {source.catalogue} {source.release}",
                    )
                else:
                    links[target] = texts[c]
                    continue
                state.refused.append((row_id, texts[c]))
            for target, by_text in taken.items():
                # Rows that share a claim cannot be told apart, and a move
                # would make one of them join the two objects at the next
                # ingest.
                sharing = [
                    state.took[target, t] for t in by_text if (target, t) in state.took
                ]
                for text in by_text:
                    if sharing:
                        self._conflict(
                            source,
                            "a claim reaches an object that another row also"
                            " claims in this pass",
                            name,
                            f"{name} claims {text} → {target}, which"
                            f" {sharing[0]} also claims in this pass",
                        )
                        state.refused.append((row_id, text))
                    else:
                        self.moved.add(
                            f"{source.name}: a claim moves to the object of the"
                            " row that makes it",
                            name,
                            f"{name} claims {text} → {target}, which"
                            f" {taker(by_text[text])} took in this pass; it moves"
                            " to the claiming row's object",
                        )
                        state.took[target, text] = name
                if not sharing:
                    moved += by_text.values()
                    state.counts["moved_claims"] += len(by_text)
            if own_key and links and loose[at]:
                target = next(iter(links))
                self.moved.add(
                    f"{source.name}: a catalogue id moves with its claims",
                    name,
                    f"{name} leaves {own_key} for {target}: claims"
                    f" {links[target]}{self._cited(links[target])}",
                )
                state.counts["moved_ids"] += 1
                state.counts["by_id"] -= 1
                assert view is not None
                self.moved_ids.add((*own, row_id, own_key))
                # A join recorded before the move took the old object's
                # catalogues with the id.
                if (
                    own_key in self.union_catalogues
                    and not view.with_keys(np.array([own_key])).holds(
                        [own], np.array([own_key])
                    )[0]
                ):
                    self.union_catalogues[own_key].discard(own)
                own_key = 0
            found += [
                c
                for c in range(start, end)
                if movable[c] and int(hit[c]) in (own_key, *links) and hit[c]
            ]
            if not own_key and not links:
                continue
            primary = own_key or next(iter(links))
            if not own_key:
                keys[at] = primary
                claim_hit[at] = True
                if mints[at] and primary < 0:
                    self.mintable_joins.add(primary)
            for target in links:
                here[target] = at
            if moves:
                state.took.update(
                    ((int(hit[c]), texts[c]), name)
                    for c in range(start, end)
                    if int(hit[c]) in links
                )
            evidence = "; ".join(
                ([f"{name} → {own_key}"] if own_key else [name])
                + [
                    f"claims {text} → {target}{self._cited(text)}"
                    for target, text in links.items()
                ]
            )
            for target in links:
                if target != primary:
                    # Without a view, `_settle` left one target per row.
                    assert view is not None
                    self._union(
                        view,
                        _Union(primary, target, source.name, name, evidence, False),
                        None if source.labels else own,
                    )
        state.claimed.add(
            np.fromiter(here, np.int64, len(here)),
            (region << _ROW_BITS) | np.fromiter(here.values(), np.int64, len(here)),
        )
        at = np.array(found, np.int64)
        self._write_found(
            state,
            region,
            "claims",
            pa.table(
                [catalogue.take(at), release.take(at), claimed_id.take(at), hit[at]],
                schema=FOUND,
            ),
        )

        def of(at: np.ndarray) -> pa.Table | None:
            if not at.size:
                return None
            return pa.table(
                [
                    pa.array(parent[at], pa.int64()),
                    catalogue.take(at),
                    release.take(at),
                    claimed_id.take(at),
                ],
                schema=CLAIM_MISSES,
            )

        # A row that never mints has no use for the ids that nothing holds.
        if not source.permanent:
            return claim_hit, None, None
        missed = np.flatnonzero((hit == 0) & usable)
        return claim_hit, of(missed), of(np.array(moved, np.int64))

    def _loose(
        self,
        state: PassState,
        region: int,
        view: _View,
        keys: np.ndarray,
        claimed: np.ndarray,
        parent: np.ndarray,
        hit: np.ndarray,
        twin_held: set[tuple[int, int]],
    ) -> np.ndarray:
        """The `claimed` rows whose claims reach another object, and whose
        claims, links and twins do not reach their own. An earlier pass can
        have joined the row's object to the key that one of them reaches."""
        roots = self._object_root(keys)
        hit_roots = np.where(hit != 0, self._object_root(hit), 0)
        home = (hit != 0) & (hit_roots == roots[parent])
        loose = np.zeros(keys.size, bool)
        loose[parent[(hit != 0) & ~home]] = True
        loose &= claimed & (keys != 0)
        loose[parent[home]] = False
        for row, key in twin_held:
            if loose[row] and self._object_root(np.array([key]))[0] == roots[row]:
                loose[row] = False
        at = np.flatnonzero(loose)
        if not at.size:
            return loose
        rows, _ = self._match_rows(state.number, region, ["catalogue_id", "links"])
        links = rows["links"].take(at).combine_chunks()
        if pc.sum(pc.list_value_length(links)).as_py():
            _, of_link, link_hit, _ = self._claim_hits(state.source, view, links)
            reached = (link_hit != 0) & (
                self._object_root(link_hit) == roots[at[of_link]]
            )
            loose[at[of_link[reached]]] = False
        return loose

    def _twins(
        self,
        state: PassState,
        region: int,
        view: _View,
        rows: pa.Table,
        keys: np.ndarray,
        mints: np.ndarray,
    ) -> np.ndarray:
        """Join the object of each twin to its row's object; `keys` is
        updated in place. A row with no object takes its twin's. Returns the
        rows that a twin alone linked."""
        source = state.source
        own = (source.catalogue, source.release)
        linked = np.zeros(rows.num_rows, bool)
        twins = rows["twins"].combine_chunks()
        if not pc.sum(pc.list_value_length(twins)).as_py():
            return linked
        flat = pc.list_flatten(twins)
        parent = pc.list_parent_indices(twins).to_numpy()
        hit = view.lookup(*own, flat).key
        held_xids = view.with_keys(hit[hit != 0]).of(*own)
        held: defaultdict[int, set[str]] = defaultdict(set)
        for key, held_id in zip(
            held_xids[KEY].to_pylist(), held_xids["catalogue_id"].to_pylist()
        ):
            held[key].add(held_id)
        names = flat.to_pylist()
        of_row: defaultdict[int, set[str]] = defaultdict(set)
        for at, name in zip(parent.tolist(), names):
            of_row[at].add(name)
        row_ids = rows["catalogue_id"].to_pylist()
        before = state.claimed.rows(hit)
        # The keys that rows of this region take, by sorted row.
        here: dict[int, int] = {}
        # The twins that stay on or join the row's object.
        found: list[int] = []
        for c in np.flatnonzero(hit).tolist():
            at, target = int(parent[c]), int(hit[c])
            row_key = int(keys[at])
            # Two twins of the row on one object join it once.
            if target == row_key or here.get(target) == at:
                found.append(c)
                continue
            name = _row_name(source, row_ids[at])
            twin = f"{source.catalogue}/{source.release}/{names[c]}"
            text = f"{name} has the twin {twin} → {target}"
            if target in here or before[c] >= 0:
                taker = (
                    _row_name(source, row_ids[here[target]])
                    if target in here
                    else self._claimant(state, int(before[c]))
                )
                self._conflict(
                    source,
                    "a twin's object is one that another row took in this pass",
                    name,
                    f"{text}, which {taker} took in this pass",
                )
                continue
            others = sorted(held[target] - of_row[at])
            if others:
                self._conflict(
                    source,
                    "a twin's object holds another id of the row's catalogue",
                    name,
                    f"{text}, which also holds {source.catalogue}/{source.release}"
                    f"/{others[0]}; not joined",
                )
                continue
            found.append(c)
            here[target] = at
            if not row_key:
                keys[at] = target
                linked[at] = True
                if mints[at] and target < 0:
                    self.mintable_joins.add(target)
                continue
            evidence = f"{name} → {row_key}; twin {twin} → {target}"
            self._union(
                view, _Union(row_key, target, source.name, name, evidence, True), own
            )
        state.claimed.add(
            np.fromiter(here, np.int64, len(here)),
            (region << _ROW_BITS) | np.fromiter(here.values(), np.int64, len(here)),
        )
        at = np.array(found, np.int64)
        self._write_found(
            state,
            region,
            "twins",
            pa.table(
                [
                    pa.array([source.catalogue] * at.size, pa.string()),
                    pa.array([source.release] * at.size, pa.string()),
                    flat.take(at),
                    hit[at],
                ],
                schema=FOUND,
            ),
        )
        return linked

    def _write_found(
        self, state: PassState, region: int, kind: str, found: pa.Table
    ) -> None:
        if found.num_rows:
            directory = self._pass_dir(state.number) / FOUND_DIR / kind
            write_parquet(found, region_file(directory, region))

    def _outranked(
        self,
        state: PassState,
        near: _View,
        parent: np.ndarray,
        hit: np.ndarray,
        texts: pa.Array,
        keys: np.ndarray,
    ) -> dict[int, str]:
        """The claims that a claim of another row of the pass outranks, with
        that row's name.

        An ID follows the star it was minted for: a claim of the id of a
        superseded release that minted an ID outranks a claim of its other
        ids, whatever the row order.
        """
        source = state.source
        minting = near.xids.filter(near.xids["mint"])
        released = pc.binary_join_element_wise(
            minting["catalogue"], minting["release"], "/"
        )
        old = pa.array([f"{c}/{r}" for c, r in source.supersedes], pa.string())
        minting = minting.filter(pc.is_in(released, value_set=old))
        if not minting.num_rows:
            return {}
        minted = pc.binary_join_element_wise(
            minting["catalogue"], minting["release"], minting["catalogue_id"], "/"
        )
        strong = pc.is_in(texts, value_set=minted).fill_null(False)
        strong = strong.to_numpy(zero_copy_only=False)
        mint_keys = minting[KEY].to_numpy()
        # Only claims of other objects can link: see `_claims`.
        maybe = np.isin(hit, mint_keys) & ~strong & (hit != keys[parent])
        weak: list[int] = []
        for c in np.flatnonzero(maybe).tolist():
            lo, hi = (
                np.searchsorted(parent, parent[c], side="left"),
                np.searchsorted(parent, parent[c], side="right"),
            )
            if not (strong[lo:hi] & (hit[lo:hi] == hit[c])).any():
                weak.append(c)
        if not weak:
            return {}
        texts_of: dict[int, list[str]] = defaultdict(list)
        for key, text in zip(mint_keys.tolist(), minted.to_pylist()):
            texts_of[key].append(text)
        wanted = {text for c in weak for text in texts_of[int(hit[c])]}
        # A row whose claim reaches the ID's xids sits in their neighbourhood.
        regions = {
            neighbour
            for region in np.unique(key_region(hit[weak])).tolist()
            for neighbour in self._hood(region)
        } & state.regions
        by: dict[str, str] = {}
        for region in sorted(regions):
            rows = self._staged(state.number, region, ["catalogue_id", "claims"])
            claims = rows["claims"].combine_chunks()
            flat = pc.list_flatten(claims)
            named = pc.binary_join_element_wise(
                flat.field("catalogue"),
                flat.field("release"),
                flat.field("catalogue_id"),
                "/",
            )
            at = pc.is_in(named, value_set=pa.array(sorted(wanted), pa.string()))
            at = np.flatnonzero(at.fill_null(False).to_numpy(zero_copy_only=False))
            row_ids = rows["catalogue_id"].take(pc.list_parent_indices(claims).take(at))
            for text, row_id in zip(named.take(at).to_pylist(), row_ids.to_pylist()):
                by.setdefault(text, _row_name(source, row_id))
        found = {}
        for c in weak:
            claimants = [by[t] for t in texts_of[int(hit[c])] if t in by]
            if claimants:
                found[c] = claimants[0]
        return found

    def _claimant(self, state: PassState, row: int) -> str:
        """The name of a row of the pass, given as (region << _ROW_BITS |
        sorted row)."""
        rows, _ = self._match_rows(state.number, row >> _ROW_BITS, ["catalogue_id"])
        row_id = rows["catalogue_id"][row & ((1 << _ROW_BITS) - 1)].as_py()
        return _row_name(state.source, row_id)

    def _links(
        self,
        state: PassState,
        region: int,
        view: _View,
        rows: pa.Table,
        keys: np.ndarray,
        mints: np.ndarray,
    ) -> tuple[np.ndarray, pa.Table | None]:
        """Link rows through their links; `keys` is updated in place.

        A link never overrides a certain id: a row whose claims give other
        ids of a catalogue of its links keeps no link. A link also adds no id
        to a catalogue that the row claims (SIMBAD gives some objects two PGC
        numbers). A row keeps its other links when they reach at most one
        object, and that object is the row's own, or no row of the pass took
        it and it holds no id of the source's catalogue. Else the row drops
        every link and the conflict is logged. Returns the rows that a link
        alone linked, and the kept link ids that nothing holds, each with its
        sorted row.
        """
        source = state.source
        link_hit = np.zeros(rows.num_rows, bool)
        links = rows["links"].combine_chunks()
        if not pc.sum(pc.list_value_length(links)).as_py():
            return link_hit, None
        flat, parent, hit, usable = self._claim_hits(source, view, links)
        # The xids of the view are by key, not by root.
        targets = np.unique(hit[hit != 0])
        held = view.with_keys(targets).holds(
            [(source.catalogue, source.release)], targets
        )
        holders = set(self._object_root(targets[held]).tolist())
        hit = np.where(hit != 0, self._object_root(hit), 0)
        assert self._roots is not None
        # A key that this run joins to the object can hold the id.
        holders.update(
            root
            for root in np.unique(hit[hit != 0]).tolist()
            if (source.catalogue, source.release)
            in self._roots.catalogues.get(root, ())
        )
        own_keys = np.where(keys != 0, self._object_root(keys), 0)
        claimed = _claimed_ids(rows["claims"].combine_chunks())
        texts = pc.binary_join_element_wise(
            flat.field("catalogue"),
            flat.field("release"),
            flat.field("catalogue_id"),
            "/",
        ).to_pylist()
        groups = pc.binary_join_element_wise(
            flat.field("catalogue"), flat.field("release"), "/"
        ).to_pylist()
        link_ids = flat.field("catalogue_id").to_pylist()
        row_ids = rows["catalogue_id"].to_pylist()
        before = dict(zip(hit.tolist(), state.claimed.rows(hit).tolist()))
        # The keys that rows of this region take, by sorted row.
        here: dict[int, int] = {}

        def taker(key: int) -> str | None:
            if key in here:
                return _row_name(source, row_ids[here[key]])
            if before.get(key, -1) >= 0:
                return self._claimant(state, before[key])
            return None

        starts = np.flatnonzero(np.r_[True, parent[1:] != parent[:-1]])
        for start, end in zip(starts.tolist(), np.r_[starts[1:], parent.size].tolist()):
            at = int(parent[start])
            name = _row_name(source, row_ids[at])
            own = int(own_keys[at])
            why = None
            given: defaultdict[str, set[str]] = defaultdict(set)
            for group, link in zip(groups[start:end], link_ids[start:end]):
                if group is not None and link is not None:
                    given[group].add(link)
            disagree = sorted(
                group
                for group, ids in given.items()
                if claimed[at].get(group) and not claimed[at][group] & ids
            )
            if not disagree:
                # A link adds no id to a catalogue that the row claims.
                for offset, (group, link) in enumerate(
                    zip(groups[start:end], link_ids[start:end])
                ):
                    if claimed[at].get(group) and link not in claimed[at][group]:
                        usable[start + offset] = False
                        hit[start + offset] = 0
            reached = sorted(set(hit[start:end][hit[start:end] != 0].tolist()))
            if disagree:
                kind = "links of a catalogue that the row claims other ids of"
                why = f"the row claims other ids of {', '.join(disagree)}"
            elif len(reached) > 1:
                kind = "links reach two or more objects"
                why = f"they reach {len(reached)} objects"
            elif reached and own and reached[0] != own:
                kind = "links reach an object that is not the row's"
                why = f"they reach {reached[0]}, and the row is {own}"
            elif reached and not own and (took := taker(reached[0])) is not None:
                kind = "links reach an object that another row took in this pass"
                why = f"{took} took {reached[0]} in this pass"
            elif reached and not own and reached[0] in holders:
                kind = "links reach an object that holds an id of the row's catalogue"
                why = f"{reached[0]} holds an id of {source.catalogue} {source.release}"
            if why is not None:
                self._conflict(
                    source,
                    kind,
                    name,
                    f"{name} links {', '.join(texts[start:end])}, and {why};"
                    " it keeps no link",
                )
                usable[start:end] = False
                state.counts["link_conflicts"] += 1
                state.refused += [(row_ids[at], text) for text in texts[start:end]]
                if row_ids[at] is not None:
                    state.unlinked.add(row_ids[at])
                continue
            if reached and not own:
                keys[at] = reached[0]
                link_hit[at] = True
                here[reached[0]] = at
                if mints[at] and reached[0] < 0:
                    self.mintable_joins.add(reached[0])
        state.claimed.add(
            np.fromiter(here, np.int64, len(here)),
            (region << _ROW_BITS) | np.fromiter(here.values(), np.int64, len(here)),
        )
        missed = np.flatnonzero((hit == 0) & usable)
        if not missed.size:
            return link_hit, None
        return link_hit, pa.table(
            [
                pa.array(parent[missed], pa.int64()),
                flat.field("catalogue").take(missed),
                flat.field("release").take(missed),
                flat.field("catalogue_id").take(missed),
            ],
            schema=CLAIM_MISSES,
        )

    def _cited(self, claim: str) -> str:
        work = self.citations.get(claim)
        return f" ({work})" if work else ""

    def _claim_hits(
        self, source: Source, view: _View | None, claims: pa.ListArray
    ) -> tuple[pa.StructArray, np.ndarray, np.ndarray, np.ndarray]:
        """The claims, flat, with the row of each, the key that holds its id
        (0 for none, and for all without a view) and whether it can link."""
        own = (source.catalogue, source.release)
        flat = pc.list_flatten(claims)
        parent = pc.list_parent_indices(claims).to_numpy()
        catalogue, release = flat.field("catalogue"), flat.field("release")
        claimed_id = flat.field("catalogue_id")
        hit = np.zeros(len(flat), np.int64)
        usable = claimed_id.is_valid().to_numpy(zero_copy_only=False)
        pairs = pa.table({"c": catalogue, "r": release}).group_by(["c", "r"])
        pairs = pairs.aggregate([])
        for pair in sorted(zip(pairs["c"].to_pylist(), pairs["r"].to_pylist())):
            picked = np.flatnonzero(
                pc.and_(pc.equal(catalogue, pair[0]), pc.equal(release, pair[1]))
                .fill_null(False)
                .to_numpy(zero_copy_only=False)
            )
            if pair == own or None in pair:
                logger.debug(
                    "%s: %d claims to %s ignored", source.name, picked.size, pair
                )
                usable[picked] = False
                continue
            if view is not None:
                hit[picked] = view.lookup(pair[0], pair[1], claimed_id.take(picked)).key
        return flat, parent, hit, usable

    def _settle(self, state: PassState) -> None:
        """Give each object that rows of the pass claim to the first such row.

        For a source that is not permanent. The other rows lose their claims.
        A row whose claims reach two keys loses them too, because such a
        source never joins objects. Keys that the earlier passes join are one
        object. The keys that the claims reach are kept for `_claims`.
        """
        source = state.source
        roots = self._join()[0]
        claimants: dict[int, list[tuple[int, str, int]]] = defaultdict(list)
        for region in self._sweep(state.regions):
            rows, _ = self._match_rows(
                state.number, region, ["catalogue_id", "claims", SEQ]
            )
            claims = rows["claims"].combine_chunks()
            if not pc.sum(pc.list_value_length(claims)).as_py():
                continue
            view = self._view(state, self._hood(region), matching=False)
            _, parent, hit, _ = self._claim_hits(source, view, claims)
            state.hits[region] = hit
            targets: dict[int, set[int]] = defaultdict(set)
            for row, key in zip(parent.tolist(), hit.tolist()):
                if key:
                    targets[row].add(key)
            ids = rows["catalogue_id"].to_pylist()
            seqs = rows[SEQ].to_pylist()
            for row in sorted(targets, key=seqs.__getitem__):
                keys = targets[row]
                name = f"{source.catalogue}/{source.release}/{ids[row]}"
                if len(keys) > 1:
                    self._conflict(
                        source,
                        "claims reach two or more objects, and a row of the source"
                        " never joins objects",
                        name,
                        f"{name} claims {len(keys)} objects, and a {source.name}"
                        " row never joins objects",
                    )
                    state.lost.add(ids[row])
                    continue
                key = keys.pop()
                claimants[roots.get(key, key)].append((seqs[row], ids[row], key))
        prefix = f"{source.catalogue}/{source.release}"
        for rows_of in claimants.values():
            (_, first, kept), *others = sorted(rows_of)
            for _, other, key in others:
                logger.warning(
                    "%s: %s/%s keeps %d, which %s/%s also claims%s",
                    source.name,
                    prefix,
                    first,
                    kept,
                    prefix,
                    other,
                    ""
                    if key == kept
                    else f" through {key}, which this ingest joins to it",
                )
                state.lost.add(other)
                state.counts["outranked"] += 1

    def _union(self, view: _View, union: _Union, own: tuple[str, str] | None) -> None:
        """Record a join of `union.target` to `union.primary`. Of a twin, the
        ids of `own` that the target holds are twins of the row, so they do
        not keep the two apart."""
        found = view.catalogues([union.primary, union.target])
        if own is not None:
            found[union.primary].add(own)
            if union.twin:
                found[union.target].discard(own)
        for key, catalogues in found.items():
            self.union_catalogues.setdefault(key, set()).update(catalogues)
        self.unions.append(union)

    def _conflict(self, source: Source, kind: str, name: str, text: str) -> None:
        """A conflict of a row of `source` named `name`, of the kind `kind`.
        The pass logs a count of each kind at its end."""
        self.conflicts.add(f"{source.name}: {kind}", name, text)

    def _pairs(
        self,
        state: PassState,
        region: int,
        view: _View,
        rows: pa.Table,
        free: np.ndarray,
        misses: pa.Table | None,
    ) -> np.ndarray:
        """Score the candidates of the free rows; returns the rows with a pair
        or a part.

        `misses` are the claimed ids that nothing holds or that move, by sorted
        row. A candidate with an extent also finds the rows inside it
        (`Matcher.key_radius`), from the regions of the view.
        """
        source = state.source
        matcher = source.matcher
        assert matcher is not None
        sub = rows.take(free)
        ra, dec = floats(sub, "match_ra"), floats(sub, "match_dec")
        error, size = floats(sub, "match_error"), floats(sub, "match_size")
        radius = matcher.radius(error, size)
        row, low, high = sky.disc_ranges(ra, dec, radius)
        hood = self._hood(region)
        reach = set(sky.regions_of_ranges(low, high))
        if not reach <= set(hood):
            view = self._view(state, sorted(reach | set(hood)), matching=True)
        candidates = view.candidates
        cells = candidates["fine"].to_numpy()
        pair_row, pair_cand = _in_ranges(row, low, high, cells, np.arange(cells.size))
        key_ra, key_dec = floats(candidates, "ra"), floats(candidates, "dec")
        key_reach = matcher.key_radius(
            floats(candidates, "pos_error"), floats(candidates, "size")
        )
        big = np.flatnonzero(key_reach > 0)
        if big.size:
            fine = sky.cells(ra, dec, sky.MATCH_LEVEL)
            by_fine = np.argsort(fine, kind="stable")
            at, low, high = sky.disc_ranges(key_ra[big], key_dec[big], key_reach[big])
            inside_cand, inside_row = _in_ranges(
                big[at], low, high, fine[by_fine], by_fine
            )
            both = np.unique(
                np.concatenate([pair_row, inside_row]) * cells.size
                + np.concatenate([pair_cand, inside_cand])
            )
            pair_row, pair_cand = both // cells.size, both % cells.size

        keys = candidates[KEY].to_numpy()
        pair_keys = keys[pair_cand]
        near = view.with_keys(pair_keys)
        own = (source.catalogue, source.release)
        # A row never matches these keys, but it can be a part of one.
        taken = near.holds([own, *self._claim_only(source)], pair_keys) | (
            state.claimed.rows(pair_keys) >= 0
        )
        keep = np.ones(pair_keys.size, bool)
        if misses is not None:
            missed_row = misses["row"].to_numpy()
            catalogues = misses["catalogue"].to_pylist()
            releases = misses["release"].to_pylist()
            subsets = {
                (s.catalogue, s.release) for s in self.sources.values() if s.subset
            }
            # A superseding source holds the old release's ids of its certain
            # matches only.
            subsets.update(p for s in self.sources.values() for p in s.supersedes)
            for catalogue, release in sorted(set(zip(catalogues, releases)) - subsets):
                picked = [
                    c == catalogue and r == release
                    for c, r in zip(catalogues, releases)
                ]
                # The claim names another object of that catalogue.
                keep &= ~(
                    np.isin(free[pair_row], missed_row[picked])
                    & near.holds([(catalogue, release)], pair_keys)
                )
        pair_row, pair_cand, taken = pair_row[keep], pair_cand[keep], taken[keep]
        separation = sky.separation(
            ra[pair_row], dec[pair_row], key_ra[pair_cand], key_dec[pair_cand]
        )
        inside = (separation <= radius[pair_row]) | (separation <= key_reach[pair_cand])
        pair_row, pair_cand = pair_row[inside], pair_cand[inside]
        taken = taken[inside]
        pairs = Pairs(
            separation=separation[inside],
            row_error=error[pair_row],
            row_size=size[pair_row],
            row_mag=floats(sub, "match_mag")[pair_row],
            row_kind=sub["match_kind"].combine_chunks().take(pair_row),
            key_error=floats(candidates, "pos_error")[pair_cand],
            key_size=floats(candidates, "size")[pair_cand],
            key_mag=floats(candidates, "mag")[pair_cand],
            key_kind=candidates["kind"].combine_chunks().take(pair_cand),
            row_z=floats(sub, "match_z")[pair_row],
            key_z=floats(candidates, "z")[pair_cand],
            row_z_limit=floats(sub, "match_z_limit")[pair_row],
            key_z_limit=floats(candidates, "z_limit")[pair_cand],
            key_axis_ratio=floats(candidates, "axis_ratio")[pair_cand],
            key_position_angle=floats(candidates, "position_angle")[pair_cand],
            bearing=sky.position_angle(
                key_ra[pair_cand], key_dec[pair_cand], ra[pair_row], dec[pair_row]
            ),
        )
        score = matcher.score(pairs)
        score[taken] = np.nan
        part = matcher.parts(pairs)
        if part.any():
            # A row that SIMBAD links is a galaxy of its own, so it is no part.
            unlinked = pa.array(sorted(state.unlinked), pa.string())
            linked = pc.list_value_length(sub["links"]).fill_null(0).to_numpy() > 0
            linked &= ~pc.is_in(sub["catalogue_id"], value_set=unlinked).to_numpy(
                zero_copy_only=False
            )
            part &= ~linked[pair_row]
        banned = self._excluded(
            pair_row, keys[pair_cand], sub["match_exclude"].combine_chunks()
        )
        state.counts["excluded"] += int(
            np.unique(pair_row[banned & np.isfinite(score)]).size
        )
        score[banned] = np.nan
        part &= ~banned
        ok = np.isfinite(score)
        state.pair_rows.append((region << _ROW_BITS) | free[pair_row[ok]])
        state.pair_keys.append(keys[pair_cand[ok]])
        state.pair_scores.append(score[ok])
        state.part_rows.append((region << _ROW_BITS) | free[pair_row[part]])
        return np.unique(free[pair_row[ok | part]])

    def _excluded(
        self, rows: np.ndarray, keys: np.ndarray, exclude: pa.ListArray
    ) -> np.ndarray:
        """Whether the object of each key is in the `exclude` list of its row."""
        if not pc.sum(pc.list_value_length(exclude)).as_py():
            return np.zeros(rows.size, bool)
        return excluded_pairs(rows, self._object_root(keys), exclude)

    def _new_objects(
        self, state: PassState, region: int, rows: pa.Table, at: np.ndarray, part: str
    ) -> np.ndarray:
        """Make new objects of the sorted rows `at`; returns their keys."""
        if not at.size:
            return np.zeros(0, np.int64)
        start = state.next_seq.get(region, 0)
        keys = pending_key(state.number, region, np.arange(start, start + at.size))
        state.next_seq[region] = start + at.size
        sub = rows.take(at)
        source = state.source
        pending = pa.table(
            [
                pa.array(keys, pa.int64()),
                sub[CELL],
                *(sub[column] for column in _PLACE_COLUMNS),
                pa.array([source.name] * at.size, pa.string()),
                pa.array([source.catalogue] * at.size, pa.string()),
                sub["catalogue_id"],
                sub["mint"],
            ],
            schema=PENDING,
        )
        directory = self._pass_dir(state.number) / "pending" / f"{region:03d}"
        write_parquet(pending, directory / f"{part}.parquet")
        state.counts["new"] += at.size
        return keys

    def _xids(
        self,
        source: Source,
        ids: pa.Array,
        keys: np.ndarray,
        at: np.ndarray,
        link: str,
        score: np.ndarray | None = None,
    ) -> pa.Table:
        return pa.table(
            [
                pa.array([source.catalogue] * at.size, pa.string()),
                pa.array([source.release] * at.size, pa.string()),
                ids.take(at),
                pa.array(keys[at], pa.int64()),
                pa.array([link] * at.size, pa.string()),
                pa.nulls(at.size, pa.float32())
                if score is None
                else pa.array(score, pa.float32()),
                pa.array(np.ones(at.size, bool)),
            ],
            schema=RUN_XIDS,
        )

    def _write_xids(
        self, state: PassState, region: int, tables: list[pa.Table], part: str
    ) -> None:
        tables = [table for table in tables if table.num_rows]
        if tables:
            directory = self._pass_dir(state.number) / "xids" / f"{region:03d}"
            write_parquet(pa.concat_tables(tables), directory / f"{part}.parquet")

    def _finish_pass(self, state: PassState) -> None:
        """Assign the position pairs of the pass, record the claimed and linked
        ids and the shapes.

        An id that rows of the pass give to two objects goes to the first of
        them. Claims and moves come before links, then the regions in order.
        An id that a row gives twice, as a claim and as a link, is kept once.
        A source of _ACROSS_REGIONS is checked over the whole pass. Any other
        source is checked region by region, so a Gaia release switch, with
        tens of millions of claimed ids, holds one region's ids at a time.
        """
        if state.pair_rows:
            self._assign_pairs(state)
        # The pass state stays for the commit, and these hold a key per row.
        state.claimed.clear()
        state.took.clear()
        regions = sorted(state.regions)
        if state.source.kind in _ACROSS_REGIONS:
            self._write_given(state, regions)
        else:
            for region in regions:
                self._write_given(state, [region])
        if state.shaped:
            self._write_shapes(state)

    def _write_given(self, state: PassState, regions: list[int]) -> None:
        """Record the ids that the rows of `regions` give, each id once."""
        source = state.source
        groups = (("2", (CLAIM_DIR, MOVE_DIR)), ("3", (LINK_DIR,)))
        names, keys = [], []
        for _, kinds in groups:
            for region in regions:
                xids = self._given_ids(state, region, kinds, log=True)
                if xids is not None:
                    names.append(_named(xids))
                    keys.append(xids[KEY].to_numpy())
        if sum(map(len, names)):
            codes = pc.dictionary_encode(pa.concat_arrays(names)).indices.to_numpy()
            given_keys = np.concatenate(keys)
            first_at = np.full(codes.max() + 1, codes.size)
            np.minimum.at(first_at, codes, np.arange(codes.size))
            first = np.sort(first_at)
            # True where a claim gives the id to the object of its first claim.
            same = given_keys == given_keys[first_at[codes]]
            start = 0
            for part, kinds in groups:
                for region in regions:
                    xids = self._given_ids(state, region, kinds)
                    if xids is None:
                        continue
                    at = np.arange(start, start + xids.num_rows)
                    start += xids.num_rows
                    kept = find_sorted(first, at) >= 0
                    twice = np.flatnonzero(~kept & ~same[at])
                    for name, key, first_key in zip(
                        _named(xids.take(twice)).to_pylist(),
                        given_keys[at[twice]].tolist(),
                        given_keys[first_at[codes[at[twice]]]].tolist(),
                    ):
                        self._conflict(
                            source,
                            "an id that the pass gives to two objects; the first"
                            " keeps it",
                            name,
                            f"{name} → {key}, which the pass gave to {first_key} first",
                        )
                    if not kept.all():
                        xids = xids.filter(pa.array(kept))
                    self._write_xids(state, region, [xids], part)

    def _given_ids(
        self, state: PassState, region: int, kinds: tuple[str, ...], log: bool = False
    ) -> pa.Table | None:
        """The xids of the ids in the `kinds` directories that a region's rows
        give to their objects. A part has no object and gives none. A claim
        of a source of labels in its own catalogue by a minting row gives the
        row's own id (`_claims`)."""
        source = state.source
        paths = [
            region_file(self._pass_dir(state.number) / kind, region) for kind in kinds
        ]
        found = [pq.read_table(path) for path in paths if path.exists()]
        if not found:
            return None
        misses = pa.concat_tables(found)
        rows = misses["row"].to_numpy()
        keys = self._read_keys(state.number, region)[rows]
        own = np.zeros(rows.size, bool)
        if source.labels and source.permanent:
            mints = _bools(self._staged(state.number, region, ["mint"]), "mint")
            ours = pc.equal(misses["catalogue"], source.catalogue).fill_null(False)
            own = mints[rows] & ours.to_numpy(zero_copy_only=False)
        parts = keys == 0
        if parts.any():
            if log:
                logger.debug(
                    "%s: %d claimed ids of parts in region %d dropped",
                    state.source.name,
                    int(parts.sum()),
                    region,
                )
            misses, keys, own = (
                misses.filter(pa.array(~parts)),
                keys[~parts],
                own[~parts],
            )
        return pa.table(
            [
                misses["catalogue"],
                misses["release"],
                misses["catalogue_id"],
                pa.array(keys, pa.int64()),
                pa.array([CLAIM] * misses.num_rows, pa.string()),
                pa.nulls(misses.num_rows, pa.float32()),
                pa.array(own),
            ],
            schema=RUN_XIDS,
        )

    def _write_shapes(self, state: PassState) -> None:
        """The redshift, shape and extent of each row's object, for the later
        passes."""
        names = list(SHAPE_COLUMNS)
        for region in sorted(state.regions):
            rows = self._staged(state.number, region, names)
            keys = self._read_keys(state.number, region)
            given = [np.isfinite(floats(rows, n)) for n in names]
            at = np.flatnonzero((keys != 0) & np.any(given, axis=0))
            if not at.size:
                continue
            shapes = pa.table(
                [
                    pa.array(keys[at], pa.int64()),
                    pa.array(np.full(at.size, state.number), pa.int64()),
                    *(rows[n].take(at) for n in names),
                ],
                schema=SHAPES,
            )
            directory = self._pass_dir(state.number) / SHAPE_DIR
            write_parquet(shapes, region_file(directory, region))

    def _assign_pairs(self, state: PassState) -> None:
        """Keep the best pairs. A row with no pair kept is a part when it is
        inside a candidate, else a new object."""
        source = state.source
        refs = np.concatenate(state.pair_rows)
        keys = np.concatenate(state.pair_keys)
        scores = np.concatenate(state.pair_scores)
        part_refs = np.unique(np.concatenate(state.part_rows))
        all_refs = np.union1d(refs, part_refs)
        keep = state.claimed.rows(keys) < 0
        refs, keys, scores = refs[keep], keys[keep], scores[keep]
        kept = assign(refs, keys, scores)
        order = np.argsort(refs[kept])
        won_refs = refs[kept][order]
        won_keys, won_scores = keys[kept][order], scores[kept][order]
        state.pair_rows.clear()
        state.pair_keys.clear()
        state.pair_scores.clear()
        state.part_rows.clear()

        regions = all_refs >> _ROW_BITS
        for region in np.unique(regions).tolist():
            positions = all_refs[regions == region] & ((1 << _ROW_BITS) - 1)
            rows, order = self._match_rows(state.number, region)
            ids = rows["catalogue_id"].combine_chunks()
            mints = _bools(rows, "mint")
            keys_here = self._read_keys(state.number, region)[order]
            won = find_sorted(won_refs, (region << _ROW_BITS) | positions)
            got = positions[won >= 0]
            keys_here[got] = won_keys[won[won >= 0]]
            state.counts["by_position"] += got.size
            joined = keys_here[got]
            self.mintable_joins.update(joined[mints[got] & (joined < 0)].tolist())
            fresh = positions[won < 0]
            part = np.isin((region << _ROW_BITS) | fresh, part_refs)
            state.counts["parts"] += int(part.sum())
            fresh = fresh[~part]
            keys_here[fresh] = self._new_objects(state, region, rows, fresh, "1")
            named = ids.is_valid().to_numpy(zero_copy_only=False) & (not source.labels)
            matched = got[named[got]]
            self._write_xids(
                state,
                region,
                [
                    self._xids(
                        source,
                        ids,
                        keys_here,
                        matched,
                        POSITION,
                        won_scores[won[won >= 0]][named[got]],
                    ),
                    self._xids(source, ids, keys_here, fresh[named[fresh]], MINT),
                ],
                "1",
            )
            self._write_keys(state.number, region, keys_here, order)

    # Commit

    def commit(
        self,
        max_retired: int | None = None,
        examples: int = REPORT_EXAMPLES,
        max_deleted: int | None = None,
    ) -> IngestResult:
        """Mint, rebuild the tables, retire, delete links, commit, then back up.

        `max_retired` caps the IDs the ingest may retire, by default 1% of the
        live IDs, and `max_deleted` the older links it may delete, by default
        0.1% of the live IDs and at least MIN_DELETED. Both are final, so a
        run over a cap stops before its commit. A failed backup leaves the
        ingest committed. The result and its report then give the error and
        the command that copies it.
        """
        try:
            result = self._commit(max_retired, examples, max_deleted)
        except BaseException:
            self.abort()
            raise
        self._release()
        return result

    def _commit(
        self, max_retired: int | None, examples: int, max_deleted: int | None
    ) -> IngestResult:
        complete = all(state.complete for state in self.passes)
        kept, merges = self._groups()
        self._kept = _Kept(kept)
        self._route(merges)
        # A loser is a minted ID, so it sits in the region of its own cell.
        losers: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for loser, survivor in sorted(
            (loser, survivor) for survivor, loser, _ in merges
        ):
            losers[region_of(cell_of(loser))].append((loser, survivor))
        joins = np.array(sorted(self.mintable_joins), np.int64)
        totals: dict[str, int] = defaultdict(int)
        retired: list[int] = []
        regions = self._commit_regions()
        # The results go in region order, so the report and the extensions do
        # not depend on the threads.
        for built in in_order(
            lambda region: self._build_region(
                region, losers.get(region, []), joins, complete
            ),
            regions,
            [
                min(SLICE_ROWS, sum(s.staged.get(region, 0) for s in self.passes))
                for region in regions
            ],
            COMMIT_THREADS,
            COMMIT_ROWS,
        ):
            for name, count in built.counts.items():
                totals[name] += count
            retired += built.retired.tolist()
            for name, rows in built.row_ids.items():
                self._row_ids[name].append(rows)
        if totals["unreferenced"]:
            logger.warning(
                "%d IDs were reached only by rows of a superseding source that"
                " never mint, and retire",
                totals["unreferenced"],
            )
        if not complete and totals["without_data"]:
            logger.warning(
                "partial ingest: %d live IDs have no row and are not retired",
                totals["without_data"],
            )
        cap = (
            max_retired
            if max_retired is not None
            else int(totals["live_before"] * MAX_RETIRED_SHARE)
        )
        if len(retired) > cap:
            logger.warning("would retire %s", retired[:examples])
            raise RegistryError(
                f"the ingest would retire {len(retired)} IDs, over the cap of {cap};"
                " pass max_retired to allow it"
            )
        deleted = self._record_deletes(
            max_deleted
            if max_deleted is not None
            else max(MIN_DELETED, int(totals["live_before"] * MAX_DELETED_SHARE))
        )

        segment = self.registry.segment_dir(self.ingest)
        segment.mkdir(parents=True, exist_ok=True)
        built = [
            self._build_extension(extension, complete) for extension in self.extensions
        ]
        for extension, result in zip(self.extensions, built):
            for slug, rows in result.patches.items():
                self._patch(extension.name, slug, rows)
            for slug, (groups, ids) in result.cleared.items():
                self._clear(extension.name, slug, groups, ids)
        if merges:
            write_parquet(
                pa.table(
                    [
                        pa.array([m[0] for m in merges], pa.int64()),
                        pa.array([m[1] for m in merges], pa.int64()),
                        pa.array([m[2] for m in merges], pa.string()),
                    ],
                    schema=MERGES,
                ),
                segment / MERGES_FILE,
                sync=True,
            )
        commit, dirty = code_version()
        entry = {
            "ingest": self.ingest,
            "date": datetime.now(UTC).isoformat(),
            "commit": commit,
            "dirty": dirty,
            "complete": complete,
            "epoch": sky.GAIA_EPOCH,
            "sources": [
                {
                    "source": state.source.name,
                    "catalogue": state.source.catalogue,
                    "release": state.source.release,
                    "permanent": state.source.permanent,
                    "complete": state.complete,
                    **dict(state.counts),
                }
                for state in self.passes
            ],
            "counts": {
                "minted": totals["minted"],
                "matched": sum(
                    state.counts["by_claim"]
                    + state.counts["by_link"]
                    + state.counts["by_position"]
                    for state in self.passes
                ),
                "absorbed": totals["absorbed"],
                "repositioned": totals["repositioned"],
                "joined": len(self.joins),
                "merged": len(merges),
                "retired": len(retired),
                "unminted": totals["unminted"],
                "conflicts": len(self.conflicts),
                "deleted": sum(deleted.values()),
                "live": totals["live_before"]
                + totals["minted"]
                - len(merges)
                - len(retired),
            },
            "deleted": deleted,
            # The ingest records the links it deletes (`record_deletes`); an
            # export of an unmarked ingest may serve any deleted link.
            "deletes": True,
            "reviewed": None,
        }
        if built:
            entry["extensions"] = {
                extension.name: {**result.counts, "unreviewed": result.unreviewed}
                for extension, result in zip(self.extensions, built)
            }
        report = render_report(
            entry,
            merges,
            retired,
            self.conflicts,
            examples,
            self.joins,
            self.moved,
            self.deleted,
        )
        report += "".join(result.report for result in built)
        (segment / REPORT_FILE).write_text(
            report
            + render_events(
                self.joins, self.conflicts, self.moved, self.deleted, *self.events
            )
        )
        self.registry.commit(entry, {slug: self.ingest for slug in self._slugs()})
        self._committed = True
        self._remove_old_tables()
        shutil.rmtree(self.staging, ignore_errors=True)
        unreviewed = any(result.unreviewed for result in built)
        level = (
            logging.WARNING if merges or self.conflicts or unreviewed else logging.INFO
        )
        logger.log(
            level,
            "extrasolar ingest %d: %s; its report is in %s",
            self.ingest,
            " · ".join(f"{name} {value:,}" for name, value in entry["counts"].items()),
            segment / REPORT_FILE,
        )
        backup_error = self._backup()
        if backup_error is not None:
            report += (
                f"backup: FAILED ({backup_error}). The ingest is committed."
                f" Copy it with `{self._backup_command()}`.\n"
            )
        return IngestResult(self.ingest, entry, report, backup_error)

    def _backup(self) -> str | None:
        """Back up the committed ingest. Returns why it failed, None when done."""
        try:
            self.registry.backup(self.backup_root)
        except Exception as error:
            # The ingest is committed, so a failed copy does not fail it.
            message = f"{type(error).__name__}: {error}"
            logger.error(
                "ingest %d is committed, but its backup to %s failed (%s)."
                " Copy it with `%s`.",
                self.ingest,
                self.backup_root,
                message,
                self._backup_command(),
            )
            return message
        return None

    def _backup_command(self) -> str:
        command = ["space-map-extrasolar"]
        if self.registry.root != REGISTRY_ROOT:
            command += ["--root", str(self.registry.root)]
        if self.backup_root != REGISTRY_BACKUP_DIR:
            command += ["--backup-root", str(self.backup_root)]
        return " ".join([*command, "backup"])

    def _remove_old_tables(self) -> None:
        for slug in self._slugs():
            for version in sorted((self.registry.tables_dir / slug).glob("*")):
                if version.name != ingest_name(self.ingest):
                    shutil.rmtree(version)

    def _build_extension(self, extension: Extension, complete: bool) -> ExtensionResult:
        """Build an extension and write its parts and tables by region."""
        ids = {
            name: pa.concat_tables(self._row_ids[name])
            if self._row_ids[name]
            else ROW_IDS.empty_table()
            for name in extension.sources
        }
        result = extension.build(self.registry, ids, self.ingest, complete)
        segment = self.registry.segment_dir(self.ingest)
        outputs = [(segment / part, rows) for part, rows in result.parts.items()]
        for slug, rows in result.tables.items():
            if slug in self._slugs():
                raise ValueError(f"{extension.name}: table {slug} exists")
            self._extension_slugs.append(slug)
            directory = self.registry.tables_dir / slug / ingest_name(self.ingest)
            directory.mkdir(parents=True, exist_ok=True)
            outputs.append((directory, rows))
        for directory, rows in outputs:
            if not rows.num_rows:
                continue
            regions = region_of(cell_of(rows[result.key].to_numpy()))
            for region in np.unique(regions).tolist():
                write_parquet(
                    rows.filter(pa.array(regions == region)),
                    region_file(directory, region),
                    sync=True,
                )
        return result

    def _patch(self, name: str, slug: str, rows: pa.Table) -> None:
        """Set computed columns of a table of this ingest, region by region."""
        (table,) = [t for t in self.all_tables if t.slug == slug]
        computed = {field.name for field in table.computed}
        columns = [c for c in rows.column_names if c != "id"]
        if not set(columns) <= computed:
            raise ValueError(
                f"{name}: {slug} has no computed columns {set(columns) - computed}"
            )
        self._rewrite(name, table, rows, columns)

    def _clear(
        self, name: str, slug: str, groups: tuple[str, ...], ids: np.ndarray
    ) -> None:
        """Null the column `groups` of a table of this ingest, with their
        source columns, on the rows of `ids`."""
        (table,) = [t for t in self.all_tables if t.slug == slug]
        columns = [
            column
            for group in map(table.group, groups)
            for column in (*group.names, group.source_column)
        ]
        self._rewrite(name, table, pa.table({"id": pa.array(ids, pa.int64())}), columns)

    def _rewrite(
        self, name: str, table: TableDef, rows: pa.Table, columns: list[str]
    ) -> None:
        """Set `columns` of the stored rows of `table` with an ID of `rows` to
        their values in `rows`, region by region. A column that `rows` does
        not have becomes null."""
        regions = region_of(cell_of(rows["id"].to_numpy()))
        missing = 0
        for region in np.unique(regions).tolist():
            here = rows.filter(pa.array(regions == region))
            path = region_file(self._table_dir(table), region)
            if not path.exists():
                missing += here.num_rows
                continue
            stored = pq.read_table(path)
            at = pc.index_in(
                stored["id"].combine_chunks(), value_set=here["id"].combine_chunks()
            )
            found = at.is_valid()
            missing += here.num_rows - int(pc.sum(found).as_py() or 0)
            for column in columns:
                old = stored[column].combine_chunks()
                new = (
                    here[column].combine_chunks().take(at)
                    if column in here.column_names
                    else pa.nulls(len(old), old.type)
                )
                stored = stored.set_column(
                    stored.schema.get_field_index(column),
                    column,
                    pc.if_else(found, new, old),
                )
            write_parquet(stored.cast(table.schema), path, sync=True)
        if missing:
            logger.warning(
                "%s: %d rows of %s have no ID in it", name, missing, table.slug
            )

    def _join(
        self,
    ) -> tuple[
        dict[int, int],
        dict[int, list[str]],
        list[tuple[_Union, list[tuple[str, str]]]],
        list[_Union],
        dict[int, set[tuple[str, str]]],
    ]:
        """Join the keys that rows link, in the order of the links.

        Returns each joined key → the root of its object, the evidence of each
        root, the links refused because both objects hold an id of one
        catalogue release, with those releases, the links that join, and the
        catalogue releases of each root. It records nothing. Each pass calls
        it again.
        """
        parent: dict[int, int] = {}

        def find(key: int) -> int:
            while parent.get(key, key) != key:
                key = parent[key]
            return key

        catalogues = {key: set(found) for key, found in self.union_catalogues.items()}
        evidence: dict[int, list[str]] = defaultdict(list)
        refused: list[tuple[_Union, list[tuple[str, str]]]] = []
        joined: list[_Union] = []
        for union in self.unions:
            root_a, root_b = find(union.primary), find(union.target)
            if root_a == root_b:
                continue
            shared = catalogues.get(root_a, set()) & catalogues.get(root_b, set())
            if shared:
                refused.append((union, sorted(shared)))
                continue
            parent[root_b] = root_a
            parent.setdefault(root_a, root_a)
            joined.append(union)
            catalogues[root_a] = catalogues.get(root_a, set()) | catalogues.pop(
                root_b, set()
            )
            evidence[root_a] += evidence.pop(root_b, []) + [union.evidence]
        return {key: find(key) for key in parent}, evidence, refused, joined, catalogues

    def _groups(self) -> tuple[dict[int, int], list[tuple[int, int, str]]]:
        """Join the keys that rows link, and record each join and conflict.

        Returns each joined key → the key kept for its object, and the merges
        as (survivor, loser, evidence).
        """
        roots, evidence, refused, joined, _ = self._join()
        how = {False: "claims", True: "a twin"}
        for union in joined:
            self.joins.add(
                f"{union.source}: {how[union.twin]} of a row join two objects",
                union.name,
                union.evidence,
            )
        for union, shared in refused:
            self.conflicts.add(
                f"{union.source}: {how[union.twin]} of a row would join two objects"
                " that hold ids of one catalogue release",
                union.name,
                f"{union.evidence}: both objects hold {shared}, not joined",
            )
        self.joins.log(logger)
        self.conflicts.log(logger)
        members: dict[int, list[int]] = defaultdict(list)
        for key, root in roots.items():
            members[root].append(key)

        kept: dict[int, int] = {}
        merges: list[tuple[int, int, str]] = []
        merged = Tally("merges")
        for root, keys in sorted(members.items()):
            minted = sorted(key for key in keys if key > 0)
            if len(minted) > 1:
                regions = np.unique(key_region(np.array(minted))).tolist()
                states = self.registry.id_states(regions)
                first = states.first_ingest[states.find(np.array(minted))]
                survivor = min(zip(first.tolist(), minted))[1]
                why = " | ".join(evidence[root])
                for loser in minted:
                    if loser != survivor:
                        merges.append((survivor, loser, why))
                        merged.add("an ID becomes an alias", f"{loser} → {survivor}")
                rep = survivor
            elif minted:
                rep = minted[0]
            else:
                rep = max(keys)
            for key in keys:
                kept[key] = rep
            pending = [key for key in keys if key < 0]
            if rep < 0 and (
                self.mintable_joins.intersection(pending)
                or self._created_mintable(pending)
            ):
                self.mintable_joins.add(rep)
        merged.log(logger)
        return kept, merges

    def _created_mintable(self, keys: list[int]) -> bool:
        """Whether a minting row made any of these run objects."""
        wanted = pa.array(keys, pa.int64())
        for region in np.unique(key_region(np.array(keys))).tolist():
            for state in self.passes:
                directory = self._pass_dir(state.number) / "pending" / f"{region:03d}"
                files = sorted(directory.glob("*.parquet"))
                pending = read_parquet(files, PENDING, [KEY, "mintable"])
                pending = pending.filter(pc.is_in(pending[KEY], wanted))
                if pc.any(pending["mintable"]).as_py():
                    return True
        return False

    def _route(self, merges: list[tuple[int, int, str]]) -> None:
        """Move the rows and xids whose kept key is in another region."""
        for state in self.passes:
            base = self._pass_dir(state.number)
            for region in sorted(state.regions):
                kept = self._kept(self._read_keys(state.number, region))
                target = key_region(kept)
                # A part has no object, so it has no region.
                moving = np.flatnonzero((target != region) & (kept != 0))
                if moving.size:
                    wanted = np.zeros(kept.size, bool)
                    wanted[moving] = True
                    files = self._staged_files("in", region, state.number)
                    rows = _read_rows(files, wanted)
                    rows = rows.append_column(KEY, pa.array(kept[moving]))
                    self._write_routed(
                        "rows", state.number, region, rows, target[moving]
                    )
                files = sorted((base / "xids" / f"{region:03d}").glob("*.parquet"))
                xids = read_parquet(files, RUN_XIDS)
                kept = self._kept(xids[KEY].to_numpy())
                target = key_region(kept)
                moving = np.flatnonzero(target != region)
                if moving.size:
                    xids = xids.set_column(3, KEY, pa.array(kept)).take(moving)
                    self._write_routed(
                        "xids", state.number, region, xids, target[moving]
                    )

        # Metadata lists the catalogue ids of an alias under its live ID.
        aliases = dict(self.registry.aliases())
        aliases.update({loser: survivor for survivor, loser, _ in merges})
        losers = np.array(sorted(aliases), np.int64)
        for region in np.unique(key_region(losers)).tolist():
            xids = self.registry.read_xids(region, XIDS.names[:4], rebuild=True)
            xids = xids.filter(pc.is_in(xids["id"], pa.array(losers)))
            ends = self._kept(self.registry.live_end(xids["id"].to_numpy()))
            target = key_region(ends)
            moving = np.flatnonzero(target != region)
            if moving.size:
                inherited = pa.table(
                    [
                        xids["catalogue"],
                        xids["release"],
                        xids["catalogue_id"],
                        pa.array(ends, pa.int64()),
                    ],
                    schema=INHERITED,
                ).take(moving)
                self._write_routed("inherited", 0, region, inherited, target[moving])

    def _write_routed(
        self, kind: str, number: int, region: int, table: pa.Table, target: np.ndarray
    ) -> None:
        for to in np.unique(target).tolist():
            directory = self.staging / "routed" / kind / f"{to:03d}"
            write_parquet(
                table.filter(pa.array(target == to)),
                directory / f"p{number:02d}-{region:03d}.parquet",
            )

    def _routed(self, kind: str, region: int, number: int | None = None) -> list[Path]:
        """The files that `_write_routed` moved to a region."""
        directory = self.staging / "routed" / kind / f"{region:03d}"
        prefix = "" if number is None else f"p{number:02d}-"
        return sorted(directory.glob(f"{prefix}*.parquet"))

    def _commit_regions(self) -> list[int]:
        found = set(self.registry.part_regions("ids"))
        for state in self.passes:
            found |= state.regions
        for kind in ("rows", "xids", "inherited"):
            directory = self.staging / "routed" / kind
            if directory.is_dir():
                found.update(int(path.name) for path in directory.iterdir())
        return sorted(found)

    def _without_unreferenced(
        self, rows_of: dict[str, pa.Table]
    ) -> tuple[dict[str, pa.Table], np.ndarray]:
        """`rows_of` without the rows of the registry IDs that only rows of a
        superseding source that never mint reach at the switch, and those IDs.

        Such a row claims an old id so that another pass can keep its ID, as
        a row that never mints gets a new ID only by a minting row.
        """
        replaced = self._replaced()
        switching = {
            name
            for name, source in self.sources.items()
            if set(source.supersedes) & replaced
        }
        weak = [np.zeros(0, np.int64)]
        others = [np.zeros(0, np.int64)]
        for name, rows in rows_of.items():
            keys = rows[KEY].to_numpy()
            if name in switching:
                mints = _bools(rows, "mint")
                weak.append(keys[~mints])
                others.append(keys[mints])
            else:
                others.append(keys)
        alone = np.setdiff1d(np.concatenate(weak), np.concatenate(others))
        alone = alone[alone > 0]
        if not alone.size:
            return rows_of, alone
        return {
            name: rows.filter(pa.array(~np.isin(rows[KEY].to_numpy(), alone)))
            for name, rows in rows_of.items()
        }, alone

    def _merge_tables(self, rows_of: dict[str, pa.Table]) -> dict[str, pa.Table]:
        """Each table's rows of `region`, merged by source order, by kept key.

        Each column leaves `rows_of` once the last table that reads it is
        merged, so the rows and the tables are not held whole together.
        """
        last = {
            f.name: table.slug for table in self.all_tables for f in table.group_fields
        }
        merged: dict[str, pa.Table] = {}
        for table in self.all_tables:
            found = _merge_table(table, rows_of)
            if found is not None:
                merged[table.slug] = found
            done = {name for name, slug in last.items() if slug == table.slug}
            for name, rows in rows_of.items():
                rows_of[name] = rows.drop_columns(
                    [c for c in rows.column_names if c in done]
                )
        return merged

    def _build_region(
        self,
        region: int,
        losers: list[tuple[int, int]],
        joins: np.ndarray,
        complete: bool,
    ) -> _Built:
        """Mint, build the tables and write the segment of one region, a slice
        of its cells at a time.

        `losers` are the merges of the region as (loser, survivor), sorted.
        `joins` are the run keys that a minting row joined. It runs on a
        thread beside other regions, so it changes nothing on the run.
        """
        slices = _RegionSlices(self, region)
        records = self.registry.read_part("ids", region)
        record_slices = slices.of(records["id"].to_numpy())
        places = self.registry.positions(region, list(POSITIONS.names[:-2]))
        places = places.take(pc.sort_indices(places["id"]))
        place_slices = slices.of(places["id"].to_numpy())
        loser_slices = slices.of(np.array([loser for loser, _ in losers], np.int64))
        counts: dict[str, int] = defaultdict(int)
        built: list[_BuiltSlice] = []
        with ParquetFiles() as files:
            for number in range(slices.count):
                done = self._build_slice(
                    slices,
                    number,
                    records.filter(pa.array(record_slices == number)),
                    places.filter(pa.array(place_slices == number)),
                    [losers[n] for n in np.flatnonzero(loser_slices == number)],
                    joins,
                    complete,
                    files,
                )
                for name, count in done.counts.items():
                    counts[name] += count
                built.append(done)

        keys = np.concatenate([b.keys for b in built])
        order = np.argsort(keys)
        keys, ids = keys[order], np.concatenate([b.ids for b in built])[order]
        unreferenced = np.concatenate([b.unreferenced for b in built])
        row_ids = {}
        for name in sorted({name for e in self.extensions for name in e.sources}):
            rows = slices.row_keys(name)
            if rows is not None:
                kept = rows["id"].to_numpy()
                here = ~np.isin(kept, unreferenced)
                rows = rows.set_column(
                    1, "id", pa.array(map_sorted(keys, ids, kept, 0))
                )
                row_ids[name] = rows if here.all() else rows.filter(pa.array(here))
        retired = np.sort(np.concatenate([b.retired for b in built]))
        return _Built(counts, retired, row_ids)

    def _build_slice(
        self,
        slices: _RegionSlices,
        number: int,
        records: pa.Table,
        places: pa.Table,
        losers: list[tuple[int, int]],
        joins: np.ndarray,
        complete: bool,
        files: ParquetFiles,
    ) -> _BuiltSlice:
        """`_build_region` for the objects of one slice, whose ID records are
        `records` and registry positions `places`, sorted by ID. It adds their
        rows to the `files` of the region."""
        region = slices.region
        states = IdStates.build(records)
        old_live = states.id[states.status == STATUS_CODES[LIVE]]
        counts = {"live_before": old_live.size}

        rows_of, unreferenced = self._without_unreferenced(slices.rows(number))
        counts["unreferenced"] = unreferenced.size
        shifted = self._shifted(rows_of, places)
        merged = self._merge_tables(rows_of)
        del rows_of
        with_data = np.unique(
            np.concatenate(
                [np.zeros(0, np.int64)]
                + [
                    merged[t.slug]["id"].to_numpy()
                    for t in self.tables
                    if t.slug in merged
                ]
            )
        )

        # The new objects kept in this slice, minted when they have a row.
        pending = slices.pending(number)
        keys = pending[KEY].to_numpy()
        kept = self._kept(keys)
        is_kept = kept == keys
        mintable = _bools(pending, "mintable") | np.isin(keys, joins)
        to_mint = is_kept & mintable & np.isin(keys, with_data)
        counts["unminted"] = int((is_kept & ~to_mint).sum())
        counts["absorbed"] = int((~is_kept & (kept > 0)).sum())
        new = pending.filter(pa.array(to_mint))
        new_ids = self._serials(new, records)
        counts["minted"] = new_ids.size

        minted_keys = new[KEY].to_numpy()
        known = with_data[with_data > 0]
        final_keys = np.concatenate([minted_keys, known])
        order = np.argsort(final_keys)
        final_keys = final_keys[order]
        final_ids = np.concatenate([new_ids, known])[order]

        def to_ids(keys: np.ndarray) -> np.ndarray:
            return map_sorted(final_keys, final_ids, keys, 0)

        # Each table is held once: merged, then with its IDs.
        out: dict[str, pa.Table] = {}
        for slug in list(merged):
            rows = merged.pop(slug)
            ids = to_ids(rows["id"].to_numpy())
            rows = rows.set_column(0, "id", pa.array(ids))
            out[slug] = rows if (ids > 0).all() else rows.filter(pa.array(ids > 0))
        live_ids = np.unique(
            np.concatenate(
                [np.zeros(0, np.int64)]
                + [out[t.slug]["id"].to_numpy() for t in self.tables if t.slug in out]
            )
        )
        mask = np.zeros(live_ids.size, np.uint32)
        for table in self.tables:
            if table.slug in out and table.number is not None:
                has = np.isin(live_ids, out[table.slug]["id"].to_numpy())
                mask[has] |= np.uint32(1 << table.number)

        loser_ids = np.array([loser for loser, _ in losers], np.int64)
        gone = old_live[~np.isin(old_live, live_ids) & ~np.isin(old_live, loser_ids)]
        counts["without_data"] = gone.size
        retiring = gone if complete else np.zeros(0, np.int64)

        statuses = (
            [LIVE] * new_ids.size + [ALIAS] * len(losers) + [RETIRED] * retiring.size
        )
        id_records = pa.table(
            [
                pa.array(np.concatenate([new_ids, loser_ids, retiring]), pa.int64()),
                pa.array(statuses, pa.string()),
                pa.array(
                    [None] * new_ids.size
                    + [survivor for _, survivor in losers]
                    + [None] * retiring.size,
                    pa.int64(),
                ),
                pa.array(np.full(len(statuses), self.ingest), pa.uint32()),
            ],
            schema=IDS,
        )
        run_xids = slices.xids(number)
        xid_ids = to_ids(run_xids[KEY].to_numpy())
        keep = xid_ids > 0
        run_xids = run_xids.filter(pa.array(keep))
        xid_records = pa.table(
            [
                run_xids["catalogue"],
                run_xids["release"],
                run_xids["catalogue_id"],
                pa.array(xid_ids[keep], pa.int64()),
                run_xids["link"],
                run_xids["score"],
                pa.array(np.full(run_xids.num_rows, self.ingest), pa.uint32()),
            ],
            schema=XIDS,
        )
        shifted = shifted.filter(pa.array(np.isin(shifted["id"].to_numpy(), live_ids)))
        counts["repositioned"] = shifted.num_rows
        position_records = pa.table(
            [
                pa.array(new_ids, pa.int64()),
                *(new[name] for name in POSITIONS.names[1:-1]),
                pa.array(np.full(new_ids.size, self.ingest), pa.uint32()),
            ],
            schema=POSITIONS,
        )
        position_records = pa.concat_tables([position_records, shifted])
        segment = self.registry.segment_dir(self.ingest)
        # `record_deletes` reads the own flags by the rows of the segment.
        ordered = sort_by_cell(xid_records.append_column("own", run_xids["own"]))
        xid_records = ordered.select(XIDS.names)
        for part, records_of in (
            ("ids", sort_by_cell(id_records)),
            ("xids", xid_records),
            ("positions", sort_by_cell(position_records)),
        ):
            if records_of.num_rows:
                path = region_file(segment / part, region)
                files.write(records_of, path, sync=True)
        if xid_records.num_rows:
            path = region_file(self.staging / OWN_DIR, region)
            files.write(ordered.select(["own"]), path)

        out[self.metadata.slug] = self._metadata(
            region,
            out.get(self.metadata.slug),
            live_ids,
            mask,
            states,
            losers,
            xid_records,
        )
        for table in self.all_tables:
            rows = out.pop(table.slug, None)
            if rows is not None and rows.num_rows:
                path = region_file(self._table_dir(table), region)
                rows = _with_computed(table, rows)
                files.write(sort_by_cell(rows.cast(table.schema)), path, sync=True)
        return _BuiltSlice(counts, retiring, unreferenced, final_keys, final_ids)

    def _shifted(self, rows_of: dict[str, pa.Table], places: pa.Table) -> pa.Table:
        """The position records of the registry IDs whose row lies off their
        place (SHIFT_SHARE, MIN_SHIFT), from `places`, their records sorted by
        ID. As a new ID does, an ID takes the row of the first permanent
        source that reaches it: of several rows, the nearest, so a source that
        lists an object twice moves nothing. A value that the row lacks stays
        the record's."""
        ids = places["id"].to_numpy()
        ra, dec = floats(places, "ra"), floats(places, "dec")
        error = floats(places, "pos_error")
        scale = np.hypot(np.nan_to_num(error), np.nan_to_num(floats(places, "size")))
        tolerance = np.fmax(MIN_SHIFT, SHIFT_SHARE * scale)
        placed = np.zeros(ids.size, bool)
        parts = [POSITIONS.empty_table()]
        # In pass order, the source order.
        for name, rows in rows_of.items():
            if not self.sources[name].permanent:
                continue
            at = find_sorted(ids, rows[KEY].to_numpy())
            row = np.flatnonzero(at >= 0)
            row = row[~placed[at[row]]]
            if not row.size:
                continue
            at = at[row]
            apart = sky.separation(
                ra[at],
                dec[at],
                floats(rows, "match_ra")[row],
                floats(rows, "match_dec")[row],
            )
            order = np.lexsort((apart, at))
            nearest = order[np.r_[True, at[order][1:] != at[order][:-1]]]
            placed[at[nearest]] = True
            # A row less certain than the record leaves it, as a weak Gaia
            # solution that claims a star does, unless the record lies beyond
            # the row's own error: catalogues give errors of their own scale.
            row_error = floats(rows, "match_error")[row[nearest]]
            within = (row_error > error[at[nearest]]) & (apart[nearest] <= row_error)
            off = nearest[(apart[nearest] > tolerance[at[nearest]]) & ~within]
            if not off.size:
                continue
            moved = rows.take(row[off])
            old = places.take(at[off])
            parts.append(
                pa.table(
                    [
                        old["id"],
                        *(
                            pc.coalesce(moved[column], old[field])
                            for column, field in zip(
                                _PLACE_COLUMNS, POSITIONS.names[1:-2], strict=True
                            )
                        ),
                        pa.array([name] * off.size, pa.string()),
                        pa.array(np.full(off.size, self.ingest), pa.uint32()),
                    ],
                    schema=POSITIONS,
                )
            )
        return pa.concat_tables(parts)

    def _serials(self, new: pa.Table, records: pa.Table) -> np.ndarray:
        """IDs of new objects: the next free serials, brightest first, or
        largest first in a `largest_first` table."""
        if not new.num_rows:
            return np.zeros(0, np.int64)
        names = list(self.sources)
        homes = np.array([self.sources[name].home for name in names], np.int64)[
            pc.index_in(new["source"], value_set=pa.array(names)).to_numpy()
        ]
        cells = new["cell"].to_numpy()
        slot = (homes << CELL_BITS) | cells
        largest = np.array([t.number for t in self.tables if t.largest_first], np.int64)
        keyed = pa.table(
            {
                "slot": slot,
                # Null outside a largest-first table, so there mag decides.
                "extent": pa.array(
                    np.where(np.isin(homes, largest), -floats(new, "size"), np.nan),
                    pa.float64(),
                    from_pandas=True,
                ),
                "mag": new["mag"],
                "catalogue": new["catalogue"],
                # Ids of equal length sort as numbers when they are numbers.
                "length": pc.utf8_length(new["catalogue_id"]),
                "catalogue_id": new["catalogue_id"],
            }
        )
        order = pc.sort_indices(
            keyed,
            sort_keys=[(name, "ascending", "at_end") for name in keyed.column_names],
        ).to_numpy()
        slot_sorted = slot[order]
        starts = np.flatnonzero(np.r_[True, slot_sorted[1:] != slot_sorted[:-1]])
        rank = np.arange(slot.size) - np.repeat(
            starts, np.diff(np.r_[starts, slot.size])
        )

        # Serials are never reused, so retired and alias IDs count.
        ids = records["id"].to_numpy()
        used = (table_of(ids) << CELL_BITS) | cell_of(ids)
        base = np.zeros(slot.size, np.int64)
        if ids.size:
            by_slot = np.lexsort((serial_of(ids), used))
            used, serials = used[by_slot], serial_of(ids)[by_slot]
            last = np.r_[np.flatnonzero(used[1:] != used[:-1]), used.size - 1]
            base = map_sorted(used[last], serials[last] + 1, slot_sorted, 0)
        serial = np.empty(slot.size, np.int64)
        serial[order] = base + rank
        return encode(serial, homes, cells)

    def _metadata(
        self,
        region: int,
        named: pa.Table | None,
        live_ids: np.ndarray,
        mask: np.ndarray,
        states: IdStates,
        losers: list[tuple[int, int]],
        new_xids: pa.Table,
    ) -> pa.Table:
        """A row for each live ID with data, and one for each alias."""
        schema = self.metadata.schema
        n = live_ids.size
        ids = pa.array(live_ids, pa.int64())
        columns: dict[str, pa.Array] = {"id": ids}
        at = None
        if named is not None:
            at = pc.index_in(ids, value_set=named["id"].combine_chunks())
        for group in self.metadata.groups:
            for name in (*group.names, group.source_column):
                if at is None or named is None:
                    columns[name] = pa.nulls(n, schema.field(name).type)
                else:
                    columns[name] = named[name].take(at)
        columns["cross_ids"] = self._cross_ids(region, live_ids, new_xids)
        columns["mask"] = pa.array(mask, pa.uint32())
        columns["object"] = _has_catalogue(columns["cross_ids"], OBJECT_CATALOGUES)
        columns["alias_target"] = pa.nulls(n, pa.int64())
        live = _with_computed(self.metadata, pa.table(columns)).cast(schema)

        old = states.status == STATUS_CODES[ALIAS]
        alias_ids = np.concatenate(
            [states.id[old], np.array([loser for loser, _ in losers], np.int64)]
        )
        targets = np.concatenate(
            [states.target[old], np.array([target for _, target in losers], np.int64)]
        )
        m = alias_ids.size
        aliases = pa.table(
            {
                name: pa.nulls(m, schema.field(name).type)
                for name in schema.names
                if name not in ("id", "mask", "alias_target")
            }
            | {
                "id": pa.array(alias_ids, pa.int64()),
                "mask": pa.array(np.zeros(m, np.uint32)),
                "alias_target": pa.array(targets, pa.int64()),
            }
        ).select(schema.names)
        return pa.concat_tables([live, aliases.cast(schema)])

    def _record_deletes(self, cap: int) -> dict[str, int]:
        """Record the older links that the run's own links delete and the
        links of other catalogues that it refuses (`Registry.record_deletes`),
        and take their ids off the cross-ids of the objects they no longer
        reach: each region built its cross-ids before. Returns the deleted
        older links of live IDs by release; over `cap`, refuses the run."""
        temporary = [
            (s.catalogue, s.release) for s in self.sources.values() if not s.permanent
        ]
        deleted = self.registry.record_deletes(
            self.ingest,
            lambda region: _bools(
                pq.read_table(region_file(self.staging / OWN_DIR, region)), "own"
            ),
            self._found(),
            lambda ids: self._kept(self.registry.live_end(ids)),
            temporary,
        )
        names = _named(deleted).to_pylist()
        releases = pc.binary_join_element_wise(
            deleted["catalogue"], deleted["release"], "/"
        ).to_pylist()
        counts: dict[str, int] = defaultdict(int)
        dead = 0
        for name, release, ingest, end, live in zip(
            names,
            releases,
            deleted["ingest"].to_pylist(),
            deleted["end_id"].to_pylist(),
            deleted["live"].to_pylist(),
        ):
            if ingest == self.ingest:
                self.conflicts.add(
                    f"{release}: a claim or link reaches an id that an object holds"
                    " elsewhere",
                    name,
                    f"{name} → {end}, which another object that stays live holds;"
                    " not linked",
                )
            elif not live:
                # Recorded all the same, so that no read finds the link; it
                # changes no object that is served.
                dead += 1
            else:
                counts[release] += 1
                self.deleted.add(
                    f"{release}: the id's own catalogue links it elsewhere",
                    name,
                    f"{name} leaves {end}",
                )
        self.conflicts.log(logger)
        self.deleted.log(logger, logging.INFO)
        logger.info("deleted links of retired or superseded IDs: %d", dead)
        if sum(counts.values()) > cap:
            raise RegistryError(
                f"the ingest would delete {sum(counts.values())} links, over the cap"
                f" of {cap}; pass max_deleted to allow it"
            )
        self._drop_cross_ids(
            deleted.filter(deleted["off"]).select(
                ["end_id", "catalogue", "release", "catalogue_id"]
            )
        )
        return dict(sorted(counts.items()))

    def _found(self) -> pa.Table:
        """Where rows of an id's own catalogue found the id (FOUND, the key
        as its live end `id`): its twins, the claims of a source of labels in
        its own catalogue, and each row of a release that runs as several
        passes, as one pass can find an id where another leaves it."""
        tables = [FOUND.empty_table()]
        for state in self.passes:
            directory = self._pass_dir(state.number) / FOUND_DIR
            tables += [pq.read_table(p) for p in sorted(directory.rglob("*.parquet"))]
        runs = Counter((s.source.catalogue, s.source.release) for s in self.passes)
        for state in self.passes:
            source = state.source
            if runs[source.catalogue, source.release] < 2 or source.labels:
                continue
            for region in sorted(state.regions):
                ids = self._staged(state.number, region, ["catalogue_id"])
                keys = self._read_keys(state.number, region)
                at = np.flatnonzero(
                    ids["catalogue_id"].is_valid().to_numpy(zero_copy_only=False)
                    & (keys != 0)
                )
                tables.append(
                    pa.table(
                        [
                            pa.repeat(pa.scalar(source.catalogue), at.size),
                            pa.repeat(pa.scalar(source.release), at.size),
                            ids["catalogue_id"].take(at),
                            keys[at],
                        ],
                        schema=FOUND,
                    )
                )
        found = pa.concat_tables(tables)
        ends = self._kept(found[KEY].to_numpy())
        found = found.set_column(3, "id", pa.array(ends, pa.int64()))
        # A new object is no older link's end.
        return found.filter(pa.array(ends > 0))

    def _drop_cross_ids(self, gone: pa.Table) -> None:
        """Take each (end_id, catalogue, release, catalogue_id) of `gone` off
        the cross-ids of the Metadata row of its live ID."""
        gone = gone.rename_columns(["id", *CROSS_ID.names])
        regions = region_of(cell_of(gone["id"].to_numpy()))
        dropped = 0
        for region in np.unique(regions).tolist():
            path = region_file(self._table_dir(self.metadata), region)
            if not path.exists():
                continue
            stored = pq.read_table(path)
            lists = stored["cross_ids"].combine_chunks()
            parents = pc.list_parent_indices(lists).to_numpy()
            flat = pc.list_flatten(lists)
            elements = pa.table(
                {
                    "id": stored["id"].combine_chunks().take(parents),
                    **{name: flat.field(name) for name in CROSS_ID.names},
                    "at": np.arange(len(flat)),
                }
            )
            off = elements.join(
                gone.filter(pa.array(regions == region)),
                ["id", *CROSS_ID.names],
                join_type="left semi",
            )["at"].to_numpy()
            if not off.size:
                continue
            keep = np.ones(len(flat), bool)
            keep[off] = False
            sizes = np.bincount(parents[keep], minlength=len(lists)).astype(np.int32)
            kept = pa.ListArray.from_arrays(
                pa.array(np.r_[0, np.cumsum(sizes)], pa.int32()),
                flat.filter(pa.array(keep)),
                type=lists.type,
                mask=lists.is_null(),
            )
            changed = np.zeros(len(lists), bool)
            changed[parents[off]] = True
            for name, values in (
                ("cross_ids", kept),
                ("object", _has_catalogue(kept, OBJECT_CATALOGUES)),
            ):
                at = stored.schema.get_field_index(name)
                stored = stored.set_column(
                    at,
                    name,
                    pc.if_else(
                        pa.array(changed), values, stored[name].combine_chunks()
                    ),
                )
            write_parquet(stored.cast(self.metadata.schema), path, sync=True)
            dropped += off.size
        logger.info("%d catalogue ids left the cross-ids of their objects", dropped)

    def _cross_ids(
        self, region: int, live_ids: np.ndarray, new_xids: pa.Table
    ) -> pa.Array:
        """The catalogue ids of each live ID, as a list per ID."""
        old = self.registry.read_xids(
            region, ["catalogue", "release", "catalogue_id", "id"], rebuild=True
        )
        ends = self._kept(self.registry.live_end(old["id"].to_numpy()))
        parts = [
            old.set_column(3, "id", pa.array(ends, pa.int64())),
            new_xids.select(["catalogue", "release", "catalogue_id", "id"]),
        ]
        inherited = read_parquet(self._routed("inherited", region), INHERITED)
        parts.append(
            inherited.rename_columns(["catalogue", "release", "catalogue_id", "id"])
        )
        xids = pa.concat_tables(parts)
        xids = xids.filter(pc.is_in(xids["id"], pa.array(live_ids, pa.int64())))
        keys = ["id", "catalogue", "release", "catalogue_id"]
        # Sorted, then each row once: ~2.5x faster than a group_by.
        xids = xids.sort_by([(k, "ascending") for k in keys])
        if xids.num_rows > 1:
            repeat = np.ones(xids.num_rows - 1, bool)
            for name in keys:
                after, before = xids[name].slice(1), xids[name][:-1]
                both_null = pc.and_(pc.is_null(after), pc.is_null(before))
                same = pc.or_(pc.equal(after, before).fill_null(False), both_null)
                repeat &= same.to_numpy(zero_copy_only=False)
            xids = xids.filter(pa.array(np.r_[True, ~repeat]))
        cross = pa.StructArray.from_arrays(
            [xids[name].combine_chunks() for name in keys[1:]], fields=list(CROSS_ID)
        )
        ids = xids["id"].to_numpy()
        starts = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]]) if ids.size else ids
        lists = pa.ListArray.from_arrays(
            pa.array(np.r_[starts, ids.size], pa.int32()),
            cross,
            type=pa.list_(CROSS_ID),
        )
        at = find_sorted(ids[starts], live_ids)
        return lists.take(pa.array(at, mask=at < 0))
