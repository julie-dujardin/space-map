"""The registry of extrasolar IDs, and the tables built beside it.

The registry lists every minted ID and maps each catalogue id to it. Each
ingest reads it and adds to it. It is never served and never rebuilt from the
downloads, so it only grows: a deleted record frees a serial, and an old URL
then shows another object. A status change is a new record, and the latest
record wins.

Layout under REGISTRY_ROOT (<n> is the ingest number in 6 digits, <r> the
region in 3 digits):

    registry/manifest.json                  committed state, replaced atomically
    registry/lock                           flock, by one ingest or shared by readers
    registry/segments/<n>/ids/<r>.parquet   one segment per ingest, never changed
    registry/segments/<n>/xids/<r>.parquet
    registry/segments/<n>/positions/<r>.parquet
    registry/segments/<n>/deleted/<r>.parquet  only when the ingest deleted links
    registry/segments/<n>/merges.parquet    only when the ingest merged IDs
    registry/segments/<n>/report.txt
    registry/staging/<n>/                   scratch of an ingest, kept after a stop
                                            until the next ingest starts
    tables/<slug>/<n>/<r>.parquet           the tables that ingest <n> built

Parts, each sorted by cell and then ID inside a region file:
- ids: (id, status, alias_target, ingest). Status is live, alias or retired.
- xids: (catalogue, release, catalogue_id) → id, with how it was linked
  (mint, claim or position), the match score of a position link and the
  ingest. The links of a source that the ingest log marks as not permanent
  hold until the next ingest, which makes them again. A deleted link no
  longer holds (`record_deletes`). Read xids with `read_xids`, which leaves
  out the links that no longer hold.
- deleted: (ingest, row) of each xid that the ingest deleted, of its own
  segment or an older one, with its catalogue id and ID, filed by the region
  of that xid.
- positions: the ICRS position at the ingest's `epoch` (sky.GAIA_EPOCH),
  proper motion, magnitude, position error, size and kind of each minted ID,
  for matching, and again of a kept ID whose row moves off it
  (`engine.SHIFT_SHARE`). The latest record of an ID is its position.
- planets: (host, number) and the catalogue ids of a planet, filed by the
  cell of its host. The exoplanet ingest writes it.
- the ingest log: the manifest's `ingests`, with each ingest's merges in its
  merges.parquet.

A segment exists only once the manifest names it. The manifest also names the
current version of each table, so the registry and the tables switch together,
and a failed ingest leaves the previous ones in force.

One host mints: the manifest records the host that created the registry, and
a writer refuses on any other. A copy elsewhere is read-only. A reader, such
as the export, shares the lock with other readers on any host, so no ingest
writes while it reads.
"""

import fcntl
import hashlib
import json
import logging
import shutil
import socket
import time
from collections import defaultdict, deque
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.extrasolar.ids import CELL_MASK, cell_of
from space_map_data.extrasolar.report import EVENTS_HEADING
from space_map_data.extrasolar.sky import GAIA_EPOCH, REGION_LEVEL, region_of
from space_map_data.extrasolar.store import (
    copy_synced,
    read_parquet,
    region_file,
    write_json,
)
from space_map_data.utils.arrays import find_sorted, map_sorted
from space_map_data.utils.files import write_parquet
from space_map_data.utils.paths import REGISTRY_BACKUP_DIR, REGISTRY_ROOT

logger = logging.getLogger(__name__)

LIVE, ALIAS, RETIRED = "live", "alias", "retired"
STATUS_CODES = {LIVE: 0, ALIAS: 1, RETIRED: 2}
MINT, CLAIM, POSITION = "mint", "claim", "position"

IDS = pa.schema(
    [
        ("id", pa.int64()),
        ("status", pa.string()),
        ("alias_target", pa.int64()),
        ("ingest", pa.uint32()),
    ]
)
XIDS = pa.schema(
    [
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        ("id", pa.int64()),
        ("link", pa.string()),
        ("score", pa.float32()),
        ("ingest", pa.uint32()),
    ]
)
POSITIONS = pa.schema(
    [
        ("id", pa.int64()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("pmra", pa.float32()),
        ("pmdec", pa.float32()),
        ("mag", pa.float32()),
        ("pos_error", pa.float32()),
        ("size", pa.float32()),
        ("kind", pa.string()),
        ("source", pa.string()),
        ("ingest", pa.uint32()),
    ]
)
# A link (status live, with a catalogue id) or a status change of a planet.
PLANETS = pa.schema(
    [
        ("host", pa.int64()),
        ("number", pa.uint16()),
        ("status", pa.string()),
        # The planet that an alias points to: its number and its host.
        ("alias_target", pa.uint16()),
        ("alias_host", pa.int64()),
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        ("ingest", pa.uint32()),
    ]
)
MERGES = pa.schema(
    [("survivor", pa.int64()), ("loser", pa.int64()), ("evidence", pa.string())]
)
# `row` is the row of the deleted xid in the file of its ingest and region.
DELETED = pa.schema(
    [
        ("ingest", pa.uint32()),
        ("row", pa.int32()),
        ("catalogue", pa.string()),
        ("release", pa.string()),
        ("catalogue_id", pa.string()),
        ("id", pa.int64()),
    ]
)
PARTS = {
    "ids": IDS,
    "xids": XIDS,
    "positions": POSITIONS,
    "planets": PLANETS,
    "deleted": DELETED,
}
MERGES_FILE = "merges.parquet"
REPORT_FILE = "report.txt"


class RegistryError(Exception):
    pass


class RegistryBusy(RegistryError):
    pass


class NoRegistry(RegistryError):
    pass


class WrongHost(RegistryError):
    pass


def ingest_name(ingest: int) -> str:
    return f"{ingest:06d}"


def sort_by_cell(table: pa.Table, *more: str) -> pa.Table:
    """`table` sorted by the cell of its `id`, then by ID and `more`."""
    keyed = table.append_column("_cell", pc.bit_wise_and(table["id"], CELL_MASK))
    keys = [("_cell", "ascending"), ("id", "ascending")]
    order = pc.sort_indices(keyed, sort_keys=keys + [(m, "ascending") for m in more])
    return table.take(order)


@dataclass
class IdStates:
    """The latest status of each ID of some regions, sorted by ID."""

    id: np.ndarray
    status: np.ndarray
    # 0 when there is no target.
    target: np.ndarray
    first_ingest: np.ndarray

    @classmethod
    def build(cls, records: pa.Table) -> IdStates:
        ids = records["id"].to_numpy()
        if not ids.size:
            empty = np.zeros(0, np.int64)
            return cls(empty, np.zeros(0, np.uint8), empty, empty)
        ingest = records["ingest"].to_numpy().astype(np.int64)
        names = pa.array(list(STATUS_CODES))
        status = pc.index_in(records["status"], value_set=names).to_numpy()
        target = records["alias_target"].fill_null(0).to_numpy()
        order = np.lexsort((ingest, ids))
        ids = ids[order]
        first = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]])
        last = np.r_[first[1:], ids.size] - 1
        return cls(
            ids[first],
            status[order][last].astype(np.uint8),
            target[order][last],
            ingest[order][first],
        )

    def find(self, ids: np.ndarray) -> np.ndarray:
        """Positions of `ids` in this table, -1 where missing."""
        return find_sorted(self.id, ids)

    def has_status(self, ids: np.ndarray, status: str) -> np.ndarray:
        if not self.id.size:
            return np.zeros(len(ids), bool)
        at = self.find(ids)
        return (at >= 0) & (self.status[np.maximum(at, 0)] == STATUS_CODES[status])


def _temporary(entry: dict) -> list[tuple[str, str]]:
    """(catalogue, release) of the sources that the ingest ran as not permanent."""
    return [
        (source["catalogue"], source["release"])
        for source in entry["sources"]
        if not source["permanent"]
    ]


def of_releases(
    table: pa.Table, releases: Iterable[tuple[str, str]]
) -> pa.ChunkedArray:
    """Whether each row's (catalogue, release) is one of `releases`; false
    where either is null."""
    # Half the time of joining "catalogue/release" strings to look them up.
    found = pa.chunked_array([np.zeros(table.num_rows, bool)])
    for catalogue, release in releases:
        found = pc.or_(
            found,
            pc.and_(
                pc.equal(table["catalogue"], catalogue),
                pc.equal(table["release"], release),
            ).fill_null(False),
        )
    return found


def latest_index(catalogue_id: pa.Array, value_set: pa.Array) -> np.ndarray:
    """For each catalogue id, the position of its last copy in `value_set`."""
    reverse = pc.index_in(catalogue_id, value_set=value_set[::-1])
    found = reverse.fill_null(-1).to_numpy().astype(np.int64)
    return np.where(found >= 0, len(value_set) - 1 - found, -1)


def in_order[T, R](
    work: Callable[[T], R],
    items: Sequence[T],
    weights: Sequence[int],
    threads: int,
    most: int,
) -> Iterator[R]:
    """Run `work` on each item on `threads` threads; give the results in item
    order. The items in work weigh at most `most` together, or one item runs
    alone. A failed item stops the work."""
    with ThreadPoolExecutor(threads) as pool:
        running: dict[Future[R], int] = {}
        ordered: deque[Future[R]] = deque()
        for item, weight in zip(items, weights, strict=True):
            while running and (
                len(running) >= threads or sum(running.values()) + weight > most
            ):
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    del running[future]
                    future.result()
            future = pool.submit(work, item)
            running[future] = weight
            ordered.append(future)
            while ordered and ordered[0].done():
                yield ordered.popleft().result()
        while ordered:
            yield ordered.popleft().result()


def _id_keys(values: pa.Array) -> tuple[np.ndarray, np.ndarray]:
    """Two numbers per catalogue id. A decimal integer of up to 19 digits is
    its value and 0. Any other id, few, is its 128-bit BLAKE2 hash, the
    second half odd so that it never meets the 0 of a decimal id."""
    length = pc.binary_length(values)
    numeric = pc.and_(
        pc.and_(pc.ascii_is_decimal(values), pc.less_equal(length, 19)),
        pc.or_(pc.equal(length, 1), pc.invert(pc.starts_with(values, "0"))),
    )
    numeric = numeric.fill_null(False).to_numpy(zero_copy_only=False)
    first = np.zeros(len(values), np.uint64)
    second = np.zeros(len(values), np.uint64)
    at = np.flatnonzero(numeric)
    first[at] = pc.cast(values.take(at), pa.uint64()).to_numpy()
    rest = np.flatnonzero(~numeric)
    if rest.size:
        digests = b"".join(
            hashlib.blake2b((value or "").encode(), digest_size=16).digest()
            for value in values.take(rest).to_pylist()
        )
        halves = np.frombuffer(digests, np.uint64).reshape(-1, 2)
        first[rest], second[rest] = halves[:, 0], halves[:, 1] | np.uint64(1)
    return first, second


def _releases(table: pa.Table) -> tuple[np.ndarray, list[tuple[str, str]]]:
    """The (catalogue, release) of each row, as a number, and the pair of
    each number."""
    catalogue, release = (
        column if pa.types.is_dictionary(column.type) else column.dictionary_encode()
        for column in (table[n].combine_chunks() for n in ("catalogue", "release"))
    )
    width = len(release.dictionary)
    pairs = catalogue.indices.to_numpy().astype(np.int64) * width
    pairs += release.indices.to_numpy()
    releases = release.dictionary.to_pylist()
    return pairs, [(c, r) for c in catalogue.dictionary.to_pylist() for r in releases]


def _read_releases(path: Path) -> tuple[np.ndarray, list[tuple[str, str]]]:
    """`_releases` of the xids of a file."""
    columns = ["catalogue", "release"]
    return _releases(pq.read_table(path, columns=columns, read_dictionary=columns))


def _mixed(values: np.ndarray) -> np.ndarray:
    """splitmix64's finalizer: each bit out depends on each bit in."""
    z = values ^ (values >> np.uint64(30))
    z = z * np.uint64(0xBF58476D1CE4E5B9)
    z ^= z >> np.uint64(27)
    z = z * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))


def _hashes(code: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """A 64-bit hash of each (release code, `_id_keys` pair)."""
    return _mixed(a ^ _mixed(b ^ _mixed(code.astype(np.uint64))))


def within(sorted_keys: np.ndarray, keys: np.ndarray) -> np.ndarray:
    """Whether each of `keys` is in `sorted_keys`."""
    # Sorted queries search several times faster.
    order = np.argsort(keys)
    found = np.empty(keys.size, bool)
    found[order] = find_sorted(sorted_keys, keys[order]) >= 0
    return found


# The rows that `record_deletes` compares: a link of an older ingest, a link
# that the ingest writes for its row's own catalogue or for another one, and
# an object where a row of the id's own catalogue found the id.
OLD, OWN, OTHER, FOUND = 0, 1, 2, 3
# Threads of `record_deletes`, each on one region, and the xids of the regions
# in work at one time. An xid takes ~100 bytes there.
DELETE_THREADS = 4
DELETE_ROWS = 20_000_000
# The new links that one pass of `record_deletes` compares, ~5 GB with the
# older links of their ids.
DELETE_PASS_ROWS = 50_000_000


def _pairs_in(left: pa.Table, right: pa.Table) -> np.ndarray:
    """Whether each (g, e) of `left` is one of `right`."""
    hit = left.append_column("at", pa.array(np.arange(left.num_rows))).join(
        right, ["g", "e"], join_type="left semi"
    )
    found = np.zeros(left.num_rows, bool)
    found[hit["at"].to_numpy()] = True
    return found


def _deletions(
    code: np.ndarray,
    hashes: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    kind: np.ndarray,
    ends: np.ndarray,
    live: Callable[[np.ndarray], np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """Whether each OLD link is deleted or each OTHER link refused
    (`Registry.record_deletes`), and whether that takes its id off the cross
    ids of its live end `ends`: no link of the id that stays reaches it. Of
    the rows of one id and end, one is marked. `live` tells whether an end
    stays live after the ingest."""
    if not code.size:
        return np.zeros(0, bool), np.zeros(0, bool)

    def starts(order: np.ndarray) -> np.ndarray:
        c, x, y = code[order], a[order], b[order]
        return np.r_[True, (c[1:] != c[:-1]) | (x[1:] != x[:-1]) | (y[1:] != y[:-1])]

    # One key sorts several times faster than three; two ids of one hash
    # need the three.
    order = np.argsort(hashes)
    first = starts(order)
    sorted_hashes = hashes[order]
    if (first != np.r_[True, sorted_hashes[1:] != sorted_hashes[:-1]]).any():
        order = np.lexsort((b, a, code))
        first = starts(order)
    group = np.cumsum(first) - 1
    heads = np.flatnonzero(first)
    kind, ends = kind[order], ends[order]

    def pairs(at: np.ndarray) -> pa.Table:
        return pa.table({"g": group[at], "e": ends[at]})

    own = kind == OWN
    sure = np.flatnonzero(own | (kind == FOUND))
    old = np.flatnonzero((kind == OLD) & np.logical_or.reduceat(own, heads)[group])
    removed = np.zeros(kind.size, bool)
    removed[old[~_pairs_in(pairs(old), pairs(sure))]] = True

    other = kind == OTHER
    asked = np.logical_or.reduceat(other, heads)[group]
    held = np.flatnonzero((kind == OLD) & ~removed & asked)
    held = np.concatenate([held[live(ends[held])], np.flatnonzero(own & asked)])
    holders = pairs(held).group_by(["g", "e"]).aggregate([])
    count = np.bincount(holders["g"].to_numpy(), minlength=heads.size)
    claims = np.flatnonzero(other)
    removed[claims] = count[group[claims]] > _pairs_in(pairs(claims), holders)

    links = kind != FOUND
    staying = pairs(np.flatnonzero(links & ~removed))
    gone = np.flatnonzero(removed)
    gone = gone[~_pairs_in(pairs(gone), staying)]
    gone = gone[np.lexsort((ends[gone], group[gone]))]
    g, e = group[gone], ends[gone]
    gone = gone[np.r_[True, (g[1:] != g[:-1]) | (e[1:] != e[:-1])][: gone.size]]
    dropped = np.zeros(kind.size, bool)
    dropped[gone] = True
    out, off = np.empty(kind.size, bool), np.empty(kind.size, bool)
    out[order], off[order] = removed, dropped
    return out, off


class Registry:
    def __init__(self, root: Path = REGISTRY_ROOT) -> None:
        self.root = root
        self.dir = root / "registry"
        self.tables_dir = root / "tables"
        self.manifest_path = self.dir / "manifest.json"
        self.manifest = self._read_manifest()
        self._locked = False
        # The aliases, and their losers sorted with the end of each chain.
        self._aliases: tuple[dict[int, int], np.ndarray, np.ndarray] | None = None

    def _read_manifest(self) -> dict:
        if not self.manifest_path.exists():
            return {}
        manifest = json.loads(self.manifest_path.read_text())
        if manifest["region_level"] != REGION_LEVEL:
            raise RegistryError(
                f"{self.manifest_path} is stored by level-{manifest['region_level']}"
                f" regions, the code uses level {REGION_LEVEL}"
            )
        return manifest

    # Reading

    @property
    def ingests(self) -> list[dict]:
        return self.manifest.get("ingests", [])

    @property
    def last_ingest(self) -> int:
        return self.ingests[-1]["ingest"] if self.ingests else 0

    @property
    def temporary_catalogues(self) -> set[tuple[str, str]]:
        """(catalogue, release) of each source that an ingest ran as not
        permanent. Their links can change at each ingest."""
        return {pair for entry in self.ingests for pair in _temporary(entry)}

    def segment_dir(self, ingest: int) -> Path:
        return self.dir / "segments" / ingest_name(ingest)

    def part_files(self, part: str, region: int) -> list[Path]:
        files = [
            region_file(self.segment_dir(entry["ingest"]) / part, region)
            for entry in self.ingests
        ]
        return [path for path in files if path.exists()]

    def part_regions(self, part: str) -> list[int]:
        found: set[int] = set()
        for entry in self.ingests:
            directory = self.segment_dir(entry["ingest"]) / part
            if directory.is_dir():
                found.update(int(path.stem) for path in directory.glob("*.parquet"))
        return sorted(found)

    def read_part(
        self, part: str, region: int, columns: list[str] | None = None
    ) -> pa.Table:
        """Every record of `part` in `region`, oldest ingest first."""
        return read_parquet(self.part_files(part, region), PARTS[part], columns)

    def read_xids(
        self,
        region: int,
        columns: list[str] | None = None,
        *,
        rebuild: bool = False,
        deleted: bool = False,
    ) -> pa.Table:
        """The xids of `region` that hold, oldest ingest first.

        `rebuild` also leaves out the links that the next ingest makes again.
        `deleted` keeps the deleted links, for the history of the IDs.
        """
        wanted = XIDS.names if columns is None else columns
        read = list(dict.fromkeys([*wanted, "catalogue", "release"]))
        gone = {} if deleted else self._deleted_rows(region)
        tables = []
        for entry in self.ingests:
            path = region_file(self.segment_dir(entry["ingest"]) / "xids", region)
            if not path.exists():
                continue
            table = pq.read_table(path, columns=read)
            held = np.ones(table.num_rows, bool)
            temporary = _temporary(entry)
            if temporary and (rebuild or entry["ingest"] != self.last_ingest):
                held &= ~of_releases(table, temporary).to_numpy()
            held[gone.get(entry["ingest"], [])] = False
            if not held.all():
                table = table.filter(pa.array(held))
            tables.append(table.select(wanted))
        if not tables:
            return pa.schema([XIDS.field(name) for name in wanted]).empty_table()
        return pa.concat_tables(tables)

    def _deleted_rows(self, region: int) -> dict[int, np.ndarray]:
        """Per ingest, the rows of its xids file of `region` that are deleted."""
        deleted = self.read_part("deleted", region, ["ingest", "row"])
        ingests, rows = deleted["ingest"].to_numpy(), deleted["row"].to_numpy()
        return {number: rows[ingests == number] for number in np.unique(ingests)}

    def record_deletes(
        self,
        last: int,
        own: Callable[[int], np.ndarray],
        found: pa.Table,
        end: Callable[[np.ndarray], np.ndarray],
        temporary: Iterable[tuple[str, str]] = (),
    ) -> pa.Table:
        """Write the `deleted` part of the written, uncommitted segment of
        ingest `last`, and return its rows (DELETED) with `end_id`, the live
        end of each ID, `off`, true where the id no longer reaches that end by
        any link, and `live`, true where that end is live after the ingest.

        Only a row of an id's own catalogue takes the id off an object. A
        link of ingest `last` that a row wrote for its own id (`own`, by the
        rows of the segment's xids file of each region) deletes each older
        link of the id whose live end (`end`, with the merges of the ingest)
        none of the ingest's own links of the id reaches, unless a row of the
        id's catalogue found the id there (`found`: catalogue, release,
        catalogue_id and the live end `id`). A link that a row wrote for an id
        of another catalogue is deleted at once when an older link or an own
        link of the ingest holds the id on another object that is live after
        the ingest: the row's search missed that holder. The releases that an
        ingest ran as not permanent, and `temporary`, are left out both ways.

        A segment holds only the links that the ingest made new, so this
        compares few ids. Ids reach other regions, so it reads every region,
        in passes of at most DELETE_PASS_ROWS new links, each with the ids of
        one share of `_hashes`.
        """
        self._require_lock()
        started = time.monotonic()
        skipped = self.temporary_catalogues | set(temporary)
        files: defaultdict[int, list[tuple[int, Path]]] = defaultdict(list)
        for number in [*(entry["ingest"] for entry in self.ingests), last]:
            directory = self.segment_dir(number) / "xids"
            for path in sorted(directory.glob("*.parquet")):
                files[int(path.stem)].append((number, path))
        regions = sorted(files)
        # The releases of the new links, numbered in file order; the reads on
        # threads only look them up.
        codes: dict[tuple[str, str], int] = {}
        for region in regions:
            number, path = files[region][-1]
            if number != last:
                continue
            pairs, names = _read_releases(path)
            for pair in np.flatnonzero(np.bincount(pairs, minlength=len(names))):
                if names[pair] not in skipped:
                    codes.setdefault(names[pair], len(codes))

        def coded(region: int, new: bool) -> list[tuple[int, Path, np.ndarray]]:
            """Each new or old xids file of `region` with the release code of
            each xid: -1 where the xid is left out."""
            gone = {} if new else self._deleted_rows(region)
            found = []
            for number, path in files[region]:
                if (number == last) != new:
                    continue
                pairs, names = _read_releases(path)
                code = np.array([codes.get(n, -1) for n in names], np.int32)[pairs]
                code[gone.get(number, [])] = -1
                found.append((number, path, code))
            return found

        def counted(region: int) -> np.ndarray:
            """Per release code, the old links of `region`, then the new."""
            counts = np.zeros((2, len(codes) + 1), np.int64)
            for new in (False, True):
                for _, _, code in coded(region, new):
                    counts[int(new)] += np.bincount(code + 1, minlength=len(codes) + 1)
            return counts[:, 1:]

        counts = np.zeros((len(regions), 2, len(codes)), np.int64)
        for at, found_counts in enumerate(
            in_order(
                counted, regions, [1] * len(regions), DELETE_THREADS, DELETE_THREADS
            )
        ):
            counts[at] = found_counts
        # Each release of the new links, even one that no older ingest holds:
        # a link of another catalogue can meet an own link of the ingest. The
        # last code, -1, is no release.
        wanted = np.zeros(len(codes) + 1, bool)
        wanted[:-1] = counts.sum(axis=0)[1] > 0
        # Of a release that no older ingest holds, such as the first ingest of
        # a new one, only the ids that a link of another catalogue reaches
        # need comparing.
        fresh = np.zeros(len(codes) + 1, bool)
        fresh[:-1] = wanted[:-1] & (counts.sum(axis=0)[0] == 0)
        old_weights, new_weights = counts[:, :, wanted[:-1]].sum(axis=2).T.tolist()
        fresh_weights = counts[:, 1, fresh[:-1]].sum(axis=1).tolist()

        def weighed(weights: list[int]) -> tuple[list[int], list[int]]:
            """The regions with links to read, and their weights."""
            return (
                [r for r, w in zip(regions, weights, strict=True) if w],
                [w for w in weights if w],
            )

        def keyed(
            region: int,
            new: bool,
            keep: Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray],
        ) -> list[np.ndarray] | None:
            """The release code, hash, `_id_keys` pair, kind, ingest, region,
            row and ID of each wanted new or old xid of `region` that `keep`
            keeps by its code, hash and kind."""
            parts = []
            for number, path, code in coded(region, new):
                rows = np.flatnonzero(wanted[code])
                if not rows.size:
                    continue
                xids = pq.read_table(path, columns=["catalogue_id", "id"]).take(rows)
                kind = np.broadcast_to(
                    np.where(own(region)[rows], OWN, OTHER) if new else OLD,
                    rows.shape,
                ).astype(np.int8)
                a, b = _id_keys(xids["catalogue_id"].combine_chunks())
                hashes = _hashes(code[rows], a, b)
                kept = np.flatnonzero(keep(code[rows], hashes, kind))
                parts.append(
                    [
                        code[rows][kept],
                        hashes[kept],
                        a[kept],
                        b[kept],
                        kind[kept],
                        np.full(kept.size, number, np.int64),
                        np.full(kept.size, region, np.int16),
                        rows[kept].astype(np.int32),
                        xids["id"].to_numpy()[kept],
                    ]
                )
            return [np.concatenate(p) for p in zip(*parts)] if parts else None

        pairs, names = _releases(found)
        found_code = np.array([codes.get(n, -1) for n in names], np.int32)[pairs]
        found = found.filter(pa.array(wanted[found_code]))
        found_code = found_code[wanted[found_code]]
        found_a, found_b = _id_keys(found["catalogue_id"].combine_chunks())
        found_hashes = _hashes(found_code, found_a, found_b)

        others = [
            part[1]
            for part in in_order(
                lambda region: keyed(
                    region, True, lambda c, h, k: fresh[c] & (k == OTHER)
                ),
                *weighed(fresh_weights),
                DELETE_THREADS,
                DELETE_ROWS,
            )
            if part is not None
        ]
        reached = (
            np.unique(np.concatenate(others)) if others else np.zeros(0, np.uint64)
        )
        compared_rows = sum(new_weights) - sum(fresh_weights) + reached.size
        passes = max(1, -(-compared_rows // DELETE_PASS_ROWS))

        def compared(share: int) -> tuple[np.ndarray, ...]:
            """(ingest, region, row, end, off) of the links that one share of
            the hashes deletes."""
            new = [
                part
                for part in in_order(
                    lambda region: keyed(
                        region,
                        True,
                        lambda c, h, _: (
                            (h % np.uint64(passes) == share)
                            & (~fresh[c] | within(reached, h))
                        ),
                    ),
                    *weighed(new_weights),
                    DELETE_THREADS,
                    DELETE_ROWS,
                )
                if part is not None
            ]
            nothing = (np.zeros(0, np.int64),) * 4 + (np.zeros(0, bool),)
            if not new:
                return nothing
            new_hashes = np.concatenate([part[1] for part in new])
            new_kinds = np.concatenate([part[4] for part in new])
            known = np.sort(new_hashes)
            old = [
                part
                for part in in_order(
                    lambda region: keyed(
                        region, False, lambda _, h, __: within(known, h)
                    ),
                    *weighed(old_weights),
                    DELETE_THREADS,
                    DELETE_ROWS,
                )
                if part is not None
            ]
            # Most new links have no old one and no own link of the ingest to
            # meet: only the others are compared.
            met = np.intersect1d(
                new_hashes[new_kinds == OWN], new_hashes[new_kinds == OTHER]
            )
            linked = np.union1d(
                np.concatenate([part[1] for part in old]) if old else met[:0], met
            )
            if not linked.size:
                return nothing
            new = [[x[within(linked, part[1])] for x in part] for part in new]
            at = np.flatnonzero(within(linked, found_hashes))
            sure = [
                found_code[at],
                found_hashes[at],
                found_a[at],
                found_b[at],
                np.full(at.size, FOUND, np.int8),
                np.zeros(at.size, np.int64),
                np.full(at.size, -1, np.int16),
                np.full(at.size, -1, np.int32),
                found["id"].to_numpy()[at],
            ]
            code, hashes, a, b, kind, number, region, row, ids = (
                np.concatenate(p) for p in zip(*new, *old, sure)
            )
            ends = ids.copy()
            ends[kind == OLD] = end(ids[kind == OLD])
            removed, off = _deletions(code, hashes, a, b, kind, ends, staying)
            return (
                number[removed],
                region[removed],
                row[removed],
                ends[removed],
                off[removed],
            )

        def staying(ids: np.ndarray) -> np.ndarray:
            """Whether each ID is live after the ingest, by its records with
            those of its segment."""
            live = np.zeros(ids.size, bool)
            at_regions = region_of(cell_of(ids))
            for region in np.unique(at_regions).tolist():
                path = region_file(self.segment_dir(last) / "ids", region)
                records = [self.read_part("ids", region)]
                if path.exists():
                    records.append(pq.read_table(path).cast(IDS))
                states = IdStates.build(pa.concat_tables(records))
                at = at_regions == region
                live[at] = states.has_status(ids[at], LIVE)
            return live

        number, region, row, end_id, off = (
            np.concatenate(p) for p in zip(*(compared(s) for s in range(passes)))
        )
        deleted = self._write_deletes(last, number, region, row, end_id, off)
        deleted = deleted.append_column(
            "live", pa.array(staying(deleted["end_id"].to_numpy()), pa.bool_())
        )
        logger.info(
            "ingest %d deletes %d links of older ingests and %d of its own, in"
            " %.0f s and %d passes",
            last,
            pc.sum(pc.less(deleted["ingest"], last)).as_py() or 0,
            pc.sum(pc.equal(deleted["ingest"], last)).as_py() or 0,
            time.monotonic() - started,
            passes,
        )
        # Arrow's pool keeps the read buffers of the search otherwise.
        pa.default_memory_pool().release_unused()
        return deleted

    def _write_deletes(
        self,
        last: int,
        number: np.ndarray,
        region: np.ndarray,
        row: np.ndarray,
        end_id: np.ndarray,
        off: np.ndarray,
    ) -> pa.Table:
        """Write the deleted xids, by (ingest, region, row), into the `deleted`
        part of the segment of ingest `last`, by region; returns its rows with
        `end_id` and `off`."""
        extra = [("end_id", pa.int64()), ("off", pa.bool_())]
        tables = [pa.schema([*DELETED, *extra]).empty_table()]
        for at in np.unique(region).tolist():
            here = []
            for ingest in np.unique(number[region == at]).tolist():
                picked = np.flatnonzero((region == at) & (number == ingest))
                picked = picked[np.argsort(row[picked])]
                path = region_file(self.segment_dir(ingest) / "xids", at)
                xids = pq.read_table(path, columns=XIDS.names[:4]).take(row[picked])
                here.append(
                    pa.table(
                        {
                            "ingest": np.full(picked.size, ingest, np.uint32),
                            "row": row[picked].astype(np.int32),
                            **{name: xids[name] for name in XIDS.names[:4]},
                            "end_id": end_id[picked],
                            "off": off[picked],
                        },
                        schema=tables[0].schema,
                    )
                )
            write_parquet(
                pa.concat_tables(here).select(DELETED.names),
                region_file(self.segment_dir(last) / "deleted", at),
                sync=True,
            )
            tables += here
        return pa.concat_tables(tables)

    def deleted_off(self, regions: Iterable[int], since: int) -> pa.Table:
        """The catalogue ids that the ingests after `since` deleted from the
        live IDs of `regions`: (id, catalogue, release, catalogue_id), id the
        live end of the deleted link's ID."""
        wanted = sorted(set(regions))
        self.aliases()
        assert self._aliases is not None
        _, losers, ends = self._aliases
        # A loser's links are filed in its own region, its end's may differ.
        merged = losers[np.isin(region_of(cell_of(ends)), wanted)]
        files = sorted(set(wanted) | set(region_of(cell_of(merged)).tolist()))
        columns = ["id", *XIDS.names[:3]]
        paths = [
            path
            for entry in self.ingests
            if entry["ingest"] > since
            for region in files
            if (
                path := region_file(
                    self.segment_dir(entry["ingest"]) / "deleted", region
                )
            ).exists()
        ]
        deleted = read_parquet(paths, DELETED, columns)
        ids = self.live_end(deleted["id"].to_numpy())
        deleted = deleted.set_column(0, "id", pa.array(ids, pa.int64()))
        return deleted.filter(pa.array(np.isin(region_of(cell_of(ids)), wanted)))

    def id_states(self, regions: Iterable[int]) -> IdStates:
        tables = [self.read_part("ids", region) for region in regions]
        return IdStates.build(pa.concat_tables(tables) if tables else IDS.empty_table())

    def retired(self, regions: Iterable[int]) -> np.ndarray:
        """The IDs of `regions` whose latest status is retired, sorted."""
        tables = [self.read_part("ids", region) for region in regions]
        records = pa.concat_tables(tables) if tables else IDS.empty_table()
        # Only the records of IDs that ever retired: few, so cheap to sort.
        ever = records["id"].filter(pc.equal(records["status"], RETIRED))
        states = IdStates.build(records.filter(pc.is_in(records["id"], ever)))
        return states.id[states.status == STATUS_CODES[RETIRED]]

    def positions(self, region: int, columns: list[str] | None = None) -> pa.Table:
        """The latest position of each live ID of `region`: its `columns`, all
        when None."""
        read = (
            None if columns is None else list(dict.fromkeys([*columns, "id", "ingest"]))
        )
        records = self.read_part("positions", region, read)
        if not records.num_rows:
            return records.select(columns or records.column_names)
        ids = records["id"].to_numpy()
        found, last = np.unique(ids[::-1], return_index=True)
        # Sorted IDs make the search of the states many times faster.
        live = self.id_states([region]).has_status(found, LIVE)
        live = records.take(np.sort(ids.size - 1 - last[live]))
        # Matching compares positions at one epoch.
        epochs = {entry["ingest"]: entry.get("epoch") for entry in self.ingests}
        for ingest in pc.unique(live["ingest"]).to_pylist():
            if epochs.get(ingest) != GAIA_EPOCH:
                raise RegistryError(
                    f"region {region} has positions of ingest {ingest} at epoch"
                    f" {epochs.get(ingest)}, not {GAIA_EPOCH}: run"
                    " data/scripts/migrate_registry_epoch_2017_5.py"
                )
        return live.select(columns or live.column_names)

    def aliases(self) -> dict[int, int]:
        """Every alias in the registry: loser → survivor as recorded."""
        if self._aliases is None:
            found: dict[int, int] = {}
            for entry in self.ingests:
                path = self.segment_dir(entry["ingest"]) / MERGES_FILE
                if path.exists():
                    merges = pq.read_table(path, columns=["loser", "survivor"])
                    found.update(
                        zip(merges["loser"].to_pylist(), merges["survivor"].to_pylist())
                    )
            losers = np.array(sorted(found), np.int64)
            ends = losers.copy()
            for at, id_ in enumerate(losers.tolist()):
                while id_ in found:
                    id_ = found[id_]
                ends[at] = id_
            self._aliases = (found, losers, ends)
        return self._aliases[0]

    def live_end(self, ids: np.ndarray) -> np.ndarray:
        """`ids` with each alias followed to the end of its chain."""
        self.aliases()
        assert self._aliases is not None
        _, losers, ends = self._aliases
        if not losers.size:
            return ids
        # A hash lookup: a binary search of millions of IDs is ~5x slower.
        hit = pc.is_in(pa.array(ids, pa.int64()), value_set=pa.array(losers))
        at = np.flatnonzero(hit.to_numpy(zero_copy_only=False))
        out = ids.copy()
        out[at] = map_sorted(losers, ends, ids[at], ids[at])
        return out

    def lookup(
        self,
        catalogue: str,
        release: str,
        catalogue_ids: Iterable[str] | pa.Array,
        regions: Iterable[int] | None = None,
    ) -> np.ndarray:
        """The live ID of each catalogue id, 0 where none.

        Searches `regions`, or every region when None. Aliases are followed;
        a retired ID gives 0.
        """
        query = pa.array(catalogue_ids, pa.string())
        best = np.zeros(len(query), np.int64)
        best_ingest = np.full(len(query), -1, np.int64)
        for region in self.part_regions("xids") if regions is None else regions:
            xids = self.read_xids(region)
            xids = xids.filter(
                pc.and_(
                    pc.equal(xids["catalogue"], catalogue),
                    pc.equal(xids["release"], release),
                )
            )
            if not xids.num_rows:
                continue
            at = latest_index(query, xids["catalogue_id"].combine_chunks())
            hit = at >= 0
            ingest = np.where(hit, xids["ingest"].to_numpy()[np.maximum(at, 0)], -1)
            newer = hit & (ingest > best_ingest)
            best[newer] = xids["id"].to_numpy()[at[newer]]
            best_ingest[newer] = ingest[newer]
        best = self.live_end(best)
        found = best > 0
        if found.any():
            regions = sorted(set(region_of(cell_of(best[found])).tolist()))
            best[self.id_states(regions).has_status(best, RETIRED)] = 0
        return best

    def merges(self, ingest: int) -> pa.Table:
        path = self.segment_dir(ingest) / MERGES_FILE
        return pq.read_table(path) if path.exists() else MERGES.empty_table()

    def unreviewed(self) -> list[int]:
        """The ingests whose merges no one has reviewed yet."""
        return [
            entry["ingest"]
            for entry in self.ingests
            if entry["reviewed"] is None
            and (
                entry["counts"]["merged"]
                or any(
                    extension.get("unreviewed")
                    for extension in entry.get("extensions", {}).values()
                )
            )
        ]

    def report(self, ingest: int, events: bool = False) -> str:
        """The report of `ingest`, with its list of every event only with
        `events`."""
        text = (self.segment_dir(ingest) / REPORT_FILE).read_text()
        return text if events else text.split(f"\n{EVENTS_HEADING}\n", 1)[0]

    # The table store

    def table_dir(self, slug: str) -> Path | None:
        version = self.manifest.get("tables", {}).get(slug)
        if version is None:
            return None
        return self.tables_dir / slug / ingest_name(version)

    def table_regions(self, slug: str) -> list[int]:
        directory = self.table_dir(slug)
        if directory is None:
            return []
        return sorted(int(path.stem) for path in directory.glob("*.parquet"))

    def table_rows(self, slug: str) -> dict[int, int]:
        """The number of rows of each region of the current table, from the
        file footers."""
        directory = self.table_dir(slug)
        if directory is None:
            return {}
        return {
            region: pq.ParquetFile(region_file(directory, region)).metadata.num_rows
            for region in self.table_regions(slug)
        }

    def regions(self) -> list[int]:
        """The regions that hold rows in any current table: the only ones a
        pass over the tables needs to visit."""
        found: set[int] = set()
        for slug in self.manifest.get("tables", {}):
            found.update(self.table_regions(slug))
        return sorted(found)

    def read_table(
        self, slug: str, region: int, columns: list[str] | None = None
    ) -> pa.Table | None:
        """The rows of `region` in the current table, None when it has none.

        `columns` limits the read to these columns, in this order.
        """
        directory = self.table_dir(slug)
        if directory is None:
            return None
        path = region_file(directory, region)
        return pq.read_table(path, columns=columns) if path.exists() else None

    @contextmanager
    def reader(self) -> Generator[Registry]:
        """Hold the lock together with other readers, so no ingest writes.

        The manifest is read again under the lock. The lock handle stays out
        of `self`, so the registry can be pickled while the lock is held.
        """
        if not self.dir.is_dir():
            raise NoRegistry(f"no registry in {self.root}")
        with (self.dir / "lock").open("a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RegistryBusy(
                    f"{self.dir} is locked by an ingest; read it when the ingest ends"
                ) from None
            self.manifest = self._read_manifest()
            self._aliases = None
            if not self.manifest:
                raise NoRegistry(f"no registry in {self.root}")
            yield self

    # Writing

    @contextmanager
    def writer(self) -> Generator[Registry]:
        """Hold the minting lock, on the host that created the registry."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "lock").open("a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RegistryBusy(
                    f"{self.dir} is locked by an ingest or an export"
                ) from None
            self.manifest = self._read_manifest()
            self._aliases = None
            host = socket.gethostname()
            if self.manifest and self.manifest["host"] != host:
                raise WrongHost(
                    f"{self.dir} was created on {self.manifest['host']}; "
                    f"this is {host}, so it is a read-only copy"
                )
            self._locked = True
            try:
                yield self
            finally:
                self._locked = False

    def _require_lock(self) -> None:
        if not self._locked:
            raise RegistryError("write without the registry lock")

    def clean(self) -> None:
        """Remove what a failed ingest left: staging, segments, table versions."""
        self._require_lock()
        committed = {ingest_name(entry["ingest"]) for entry in self.ingests}
        segments = self.dir / "segments"
        for path in sorted(segments.glob("*")) if segments.is_dir() else []:
            if path.name not in committed:
                logger.warning("removing uncommitted segment %s", path)
                shutil.rmtree(path)
        staging = self.dir / "staging"
        for path in sorted(staging.glob("*")):
            logger.warning("removing the staging of a failed ingest: %s", path)
            shutil.rmtree(path)
        current = self.manifest.get("tables", {})
        for table_dir in sorted(self.tables_dir.glob("*")):
            keep = current.get(table_dir.name)
            for version in sorted(table_dir.glob("*")):
                if keep is None or version.name != ingest_name(keep):
                    logger.warning("removing table version %s", version)
                    shutil.rmtree(version)

    def commit(self, entry: dict, tables: dict[str, int]) -> None:
        """Make the segment and tables of `entry["ingest"]` the current state."""
        self._require_lock()
        manifest = {
            "host": self.manifest.get("host", socket.gethostname()),
            "created": self.manifest.get("created", datetime.now(UTC).isoformat()),
            "region_level": REGION_LEVEL,
            "ingests": [*self.ingests, entry],
            "tables": tables,
        }
        write_json(self.manifest_path, manifest)
        self.manifest = manifest
        self._aliases = None

    def mark_reviewed(self, ingest: int) -> None:
        self._require_lock()
        entries = [entry for entry in self.ingests if entry["ingest"] == ingest]
        if not entries:
            raise RegistryError(f"no committed ingest {ingest}")
        entries[0]["reviewed"] = datetime.now(UTC).isoformat()
        write_json(self.manifest_path, self.manifest)

    def backup(self, backup_root: Path = REGISTRY_BACKUP_DIR) -> Path:
        """Copy each segment that the backup lacks, then the manifest."""
        target = backup_root / self.manifest["host"]
        for entry in self.ingests:
            name = ingest_name(entry["ingest"])
            done = target / "segments" / name
            if done.exists():
                continue
            part = done.with_name(name + ".part")
            if part.exists():
                shutil.rmtree(part)
            source = self.segment_dir(entry["ingest"])
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    copy_synced(path, part / path.relative_to(source))
            part.mkdir(parents=True, exist_ok=True)
            part.rename(done)
        manifest_part = target / "manifest.json.part"
        copy_synced(self.manifest_path, manifest_part)
        manifest_part.replace(target / "manifest.json")
        logger.info("registry backed up to %s", target)
        return target
