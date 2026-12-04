"""The rows of a large catalogue in batches by sky region, read lazily.

A reader gives the positions of every row first, which are small. It then
reads the rows region by region, at most `max_rows` at a time, so that
`IngestRun.add` never holds the whole catalogue. The rows without a valid
position come last, in one batch, so that the engine counts them.

`RegionBatches` holds such batches unread until a pass iterates them, with
the centres of all their rows for the nuclei.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar import sky

# Rows of one batch: the engine stages 2 M rows before it writes them.
MAX_ROWS = 1_000_000
# The region of a row without a valid position.
NO_REGION = sky.REGION_COUNT


@dataclass(frozen=True)
class RegionBatches:
    """Batches that `read` gives region by region when a pass iterates
    them, and the centres of their rows in deg. The rows carry no SIMBAD
    links."""

    ra: np.ndarray
    dec: np.ndarray
    read: Callable[[], Iterator[pa.Table]]

    def __iter__(self) -> Iterator[pa.Table]:
        return self.read()


def region_order(ra: np.ndarray, dec: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The row indexes in sky-region order and the region of each, NO_REGION
    for a row without a valid position."""
    valid = np.isfinite(ra) & np.isfinite(dec) & (np.abs(dec) <= 90)
    region = np.full(ra.size, NO_REGION, np.int64)
    region[valid] = sky.region_of(sky.cells(ra[valid], dec[valid]))
    order = np.argsort(region, kind="stable")
    return order, region[order]


def groups(region: np.ndarray, max_rows: int = MAX_ROWS) -> Iterator[np.ndarray]:
    """The positions of each batch in `region`, which is sorted. A batch
    holds whole regions, unless one region alone has more than `max_rows`.
    The rows of NO_REGION come last, in one batch."""
    valid = int(np.searchsorted(region, NO_REGION))
    head = region[:valid]
    starts = np.flatnonzero(np.r_[True, head[1:] != head[:-1]]) if valid else head
    ends = np.r_[starts[1:], valid]
    batch: list[np.ndarray] = []
    held = 0
    for start, end in zip(starts.tolist(), ends.tolist()):
        for first in range(start, end, max_rows):
            part = np.arange(first, min(first + max_rows, end))
            if held and held + part.size > max_rows:
                yield np.concatenate(batch)
                batch, held = [], 0
            batch.append(part)
            held += part.size
    if batch:
        yield np.concatenate(batch)
    if valid < region.size:
        yield np.arange(valid, region.size)


def by_region(
    ra: np.ndarray,
    dec: np.ndarray,
    take: Callable[[np.ndarray], pa.Table],
    max_rows: int = MAX_ROWS,
) -> Iterator[pa.Table]:
    """`take` of the row indexes of each batch, in sky-region order. The
    indexes of a batch are sorted."""
    order, region = region_order(ra, dec)
    for at in groups(region, max_rows):
        yield take(np.sort(order[at]))
