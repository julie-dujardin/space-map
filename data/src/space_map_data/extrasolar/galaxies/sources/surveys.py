"""The rows of a redshift survey's FITS table, read by sky region.

DESI DR1 and SDSS DR17 each hold millions of spectra in one binary table of
many columns. `FitsTable` maps the table's rows with numpy and copies one
column at a time, so a read holds that column of the rows it asks for.
Astropy is not used for the rows: it read gigabytes of the DESI file to give
its first five rows.

`Index` is the pre-pass. It reads the selection columns, the position and
the redshift in steps of rows, keeps the rows that the survey selects, drops
twins (`twins`) and sorts the rest by sky region. It writes the row numbers
in that order, their positions and regions to a scratch directory and maps
them back, so the pass holds one batch of rows and the centres. `batches`
then reads the other columns of whole regions.
"""

import logging
import os
import tempfile
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa
from astropy.io import fits
from scipy.spatial import KDTree

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.galaxies import batches
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.match import Z_TOLERANCE
from space_map_data.utils.paths import CACHE_DIR

logger = logging.getLogger(__name__)

# The directory of the pre-pass files. They go once they are mapped.
SCRATCH_DIR = CACHE_DIR / "surveys"
# Rows that the pre-pass reads at a time.
STEP = 1_000_000
# `FitsTable.prefetch` reads through gaps under this many bytes, in requests
# of at most PREFETCH_BYTES, on PREFETCH_THREADS threads.
PREFETCH_GAP = 32 * 1024
PREFETCH_BYTES = 8 * 1024 * 1024
PREFETCH_THREADS = 16
# arcsec. Pairs of DESI rows at one redshift within this radius are one
# galaxy: 26,000 of the 32,900 within 1.5″ sit within 0.05″ (one object under
# two TARGETIDs), and two galaxies 1.5″ apart are 3 kpc apart at z = 0.1.
# DESI and SDSS spectra of one galaxy, and survey rows and NED-LVS galaxies,
# sit within 1.5″; past it, pairs follow the density of neighbours.
TWIN_RADIUS = 1.5
# km/s. A survey galaxy with a cz under this is left out, so every
# blueshifted one goes. In the four regions of the dry run, 587 of 632 such
# rows minted a galaxy of their own, spread over the Coma field like stars
# (−314 to 146 km/s). The cut also loses real blueshifted Virgo members: 133
# of the 50,783 DESI rows cut lie within 8° of M 87.
MIN_VELOCITY = 300.0


def too_slow(z: np.ndarray) -> np.ndarray:
    """Whether each cz is under MIN_VELOCITY, signed: blueshifts are too slow."""
    return z * C < MIN_VELOCITY


LOGICAL = "L"
TRUE = ord("T")


@dataclass(frozen=True)
class FitsTable:
    """The rows of one table extension of a FITS file."""

    path: Path
    records: np.ndarray
    logical: frozenset[str]
    # The raw bytes of these columns are not their values: TSCAL or TZERO
    # scales them, or they point into the heap.
    unread: frozenset[str]
    # The byte offset of the first row in the file.
    offset: int

    @classmethod
    def open(cls, path: Path, extension: int | str = 1) -> FitsTable:
        """The table of `extension`, by number or name."""
        with fits.open(path, memmap=False, lazy_load_hdus=True) as hdul:
            at = hdul.index_of(extension)
            columns = hdul[at].columns
            count = hdul[at].header["NAXIS2"]
            width = hdul[at].header["NAXIS1"]
            offset = hdul.fileinfo(at)["datLoc"]
        dtype = np.dtype(columns.dtype).newbyteorder(">")
        if dtype.itemsize != width:
            raise ValueError(
                f"{path.name}: rows of {width} bytes, columns of {dtype.itemsize}"
            )
        records = np.memmap(path, dtype, "r", offset, (count,))
        logical = frozenset(c.name for c in columns if c.format.format == LOGICAL)
        unread = frozenset(
            c.name
            for c in columns
            if c.bzero or c.bscale not in (None, 1) or c.format.format in "PQ"
        )
        return cls(path, records, logical, unread, offset)

    def __len__(self) -> int:
        return len(self.records)

    def prefetch(self, rows: np.ndarray) -> None:
        """Read the records of `rows`, sorted, into the page cache in large
        requests side by side. A page fault of the map reads a page at a time
        and waits for it: the rows of a DESI batch, spread over its 22 GB file
        on NFS, come at ~20 MB/s that way."""
        if not rows.size:
            return
        width = self.records.dtype.itemsize
        cut = np.flatnonzero(np.diff(rows) * width > PREFETCH_GAP)
        starts = self.offset + rows[np.r_[0, cut + 1]] * width
        ends = self.offset + (rows[np.r_[cut, rows.size - 1]] + 1) * width
        requests = [
            (at, min(end, at + PREFETCH_BYTES))
            for start, end in zip(starts.tolist(), ends.tolist())
            for at in range(start, end, PREFETCH_BYTES)
        ]
        fd = os.open(self.path, os.O_RDONLY)

        def read(request: tuple[int, int]) -> None:
            at, end = request
            buffer = bytearray(end - at)
            while at < end:
                done = os.preadv(fd, [memoryview(buffer)[: end - at]], at)
                if not done:
                    break
                at += done

        try:
            with ThreadPoolExecutor(PREFETCH_THREADS) as pool:
                for _ in pool.map(read, requests):
                    pass
        finally:
            os.close(fd)

    def read(self, name: str, rows: np.ndarray | slice) -> np.ndarray:
        """Column `name` of `rows`, in native byte order. A logical column is
        bool, a text column stripped bytes."""
        if name in self.unread:
            raise ValueError(f"{self.path.name}: {name} is scaled or in the heap")
        values = np.asarray(self.records[name][rows])
        if name in self.logical:
            return values == TRUE
        if values.dtype.kind == "S":
            return np.char.strip(values)
        return values.astype(values.dtype.newbyteorder("="))


class Selection(Protocol):
    """The rows of a survey that it gives as good galaxy redshifts."""

    def __call__(self, table: FitsTable, at: slice) -> np.ndarray:
        """Whether each row of `at` is kept."""
        ...

    def log(self) -> None:
        """Log how many rows were left out, and why."""
        ...


class Layout(NamedTuple):
    """The columns of a survey that the index reads: the position in deg,
    the redshift, and the rank that picks one row of a pair of twins."""

    ra: str
    dec: str
    z: str
    rank: str


def twins(
    ra: np.ndarray,
    dec: np.ndarray,
    z: np.ndarray,
    rank: np.ndarray,
    *,
    radius: float = TWIN_RADIUS,
    objects: np.ndarray | None = None,
    near: float = 0.0,
    among: np.ndarray | None = None,
) -> np.ndarray:
    """The higher-ranked row that stays of which each row is the twin, -1 for
    none: within `radius` arcsec, with a redshift that agrees. A twin is one
    galaxy under two targets, or a shred of it. The higher rank stays, on a
    tie the first row, and a NaN rank comes last. `objects` gives the object
    that a row is known as, 0 for none: such a row is the twin only of a row
    of its object or of one within `near` arcsec. `among` marks the rows of
    which a pair needs one, before any pair takes a row."""
    r, d = np.radians(ra), np.radians(dec)
    points = np.column_stack([np.cos(d) * np.cos(r), np.cos(d) * np.sin(r), np.sin(d)])
    chord = 2 * np.sin(np.radians(radius / 3600) / 2)
    pairs = KDTree(points).query_pairs(chord, output_type="ndarray")
    i, j = pairs[:, 0], pairs[:, 1]
    agree = C * np.abs(z[i] - z[j]) / (1 + (z[i] + z[j]) / 2) <= Z_TOLERANCE
    i, j = i[agree], j[agree]
    close = (near > 0) & (
        np.linalg.norm(points[i] - points[j], axis=1)
        <= 2 * np.sin(np.radians(near / 3600) / 2)
    )
    del points
    priority = np.empty(ra.size, np.int64)
    priority[np.lexsort((np.arange(ra.size), -np.nan_to_num(rank, nan=-np.inf)))] = (
        np.arange(ra.size)
    )
    first = priority[i] < priority[j]
    high, low = np.where(first, i, j), np.where(first, j, i)
    if objects is not None:
        same = (objects[low] == 0) | (objects[low] == objects[high]) | close
        high, low = high[same], low[same]
    if among is not None:
        either = among[high] | among[low]
        high, low = high[either], low[either]
    order = np.argsort(priority[high], kind="stable")
    found = np.full(ra.size, -1, np.int64)
    # Best pair first, so a row is final before it drops its twin. A row whose
    # only twin was dropped is another galaxy, as in a chain of three.
    for keep, drop in zip(high[order].tolist(), low[order].tolist()):
        if found[keep] < 0 and found[drop] < 0:
            found[drop] = keep
    return found


class Index:
    """The selected rows of a survey in sky-region order: their row numbers
    in the file, centres in deg and regions, mapped from a scratch
    directory. Of two twins (`twins`), the lower-ranked row is left out."""

    def __init__(
        self,
        name: str,
        table: FitsTable,
        select: Selection,
        layout: Layout,
        regions: Collection[int] | None = None,
        scratch: Path = SCRATCH_DIR,
        step: int = STEP,
    ) -> None:
        self.table = table
        parts: dict[str, list[np.ndarray]] = {key: [] for key in ("rows", *layout)}
        for start in range(0, len(table), step):
            at = slice(start, min(start + step, len(table)))
            rows = start + np.flatnonzero(select(table, at))
            parts["rows"].append(rows)
            for column in layout:
                parts[column].append(table.read(column, rows).astype(float))
        select.log()
        found = {
            key: np.concatenate([np.zeros(0, np.int64 if key == "rows" else float), *v])
            for key, v in parts.items()
        }
        del parts
        twin = twins(*(found[column] for column in layout)) >= 0
        logger.info(
            "%s: %d rows are twins of a row with a higher %s within %g″ and %g"
            " km/s, so they are left out",
            name,
            int(twin.sum()),
            layout.rank,
            TWIN_RADIUS,
            Z_TOLERANCE,
        )
        found = {key: values[~twin] for key, values in found.items()}
        order, region = batches.region_order(found[layout.ra], found[layout.dec])
        if regions is not None:
            inside = np.isin(region, np.fromiter(regions, np.int64))
            logger.info(
                "%s: %d of %d selected rows are in the %d regions asked for",
                name,
                int(inside.sum()),
                region.size,
                len(regions),
            )
            order, region = order[inside], region[inside]
        arrays = {
            "rows": found["rows"][order],
            "ra": found[layout.ra][order],
            "dec": found[layout.dec][order],
            "region": region.astype(np.int16),
        }
        del found, order, region
        scratch.mkdir(parents=True, exist_ok=True)
        # A map stays valid after its file goes, so a killed ingest leaves no
        # files.
        with tempfile.TemporaryDirectory(prefix=f"{name}-", dir=scratch) as kept:
            directory = Path(kept)
            for key, values in arrays.items():
                np.save(directory / f"{key}.npy", values)
            del arrays
            self.rows = np.load(directory / "rows.npy", mmap_mode="r")
            self.ra = np.load(directory / "ra.npy", mmap_mode="r")
            self.dec = np.load(directory / "dec.npy", mmap_mode="r")
            self.region = np.load(directory / "region.npy", mmap_mode="r")
        logger.info("%s: %d rows selected of %d", name, self.rows.size, len(table))

    def batches(
        self,
        take: Callable[[np.ndarray], pa.Table],
        max_rows: int = batches.MAX_ROWS,
    ) -> RegionBatches:
        """`take` of the file rows of each batch, sorted, when a pass reads
        them."""

        def read() -> Iterator[pa.Table]:
            for at in batches.groups(np.asarray(self.region), max_rows):
                rows = np.sort(self.rows[at])
                self.table.prefetch(rows)
                yield take(rows)

        return RegionBatches(self.ra, self.dec, read)


@dataclass
class Survey:
    """The index of a survey, built at the first call."""

    name: str
    path: Path
    select: Selection
    layout: Layout
    # Only these sky regions, for a scratch ingest; None for all.
    regions: Collection[int] | None = None
    scratch: Path = SCRATCH_DIR
    _table: FitsTable | None = None
    _index: Index | None = field(default=None, repr=False)

    @property
    def table(self) -> FitsTable:
        if self._table is None:
            self._table = FitsTable.open(self.path)
        return self._table

    @property
    def index(self) -> Index:
        if self._index is None:
            self._index = Index(
                self.name,
                self.table,
                self.select,
                self.layout,
                self.regions,
                self.scratch,
            )
        return self._index
