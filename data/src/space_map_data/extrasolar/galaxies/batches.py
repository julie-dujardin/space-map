"""The rows of a large catalogue in batches by sky region, read lazily.

A reader gives the positions of every row first, which are small. It then
reads the rows region by region, at most `max_rows` at a time, so that
`IngestRun.add` never holds the whole catalogue. The rows without a valid
position come last, in one batch, so that the engine counts them.
"""

from collections.abc import Callable, Iterator

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar import sky

# Rows of one batch: the engine stages 2 M rows before it writes them.
MAX_ROWS = 1_000_000


def by_region(
    ra: np.ndarray,
    dec: np.ndarray,
    take: Callable[[np.ndarray], pa.Table],
    max_rows: int = MAX_ROWS,
) -> Iterator[pa.Table]:
    """`take` of the row indexes of each batch, in sky-region order. The
    indexes of a batch are sorted. A batch holds whole regions, unless one
    region alone has more than `max_rows`."""
    valid = np.isfinite(ra) & np.isfinite(dec) & (np.abs(dec) <= 90)
    rows = np.flatnonzero(valid)
    region = sky.region_of(sky.cells(ra[rows], dec[rows]))
    order = np.argsort(region, kind="stable")
    rows, region = rows[order], region[order]
    starts = np.flatnonzero(np.r_[True, region[1:] != region[:-1]])
    ends = np.r_[starts[1:], rows.size]
    batch: list[np.ndarray] = []
    held = 0
    for start, end in zip(starts.tolist(), ends.tolist()):
        for first in range(start, end, max_rows):
            part = rows[first : min(first + max_rows, end)]
            if held and held + part.size > max_rows:
                yield take(np.sort(np.concatenate(batch)))
                batch, held = [], 0
            batch.append(part)
            held += part.size
    if batch:
        yield take(np.sort(np.concatenate(batch)))
    if not valid.all():
        yield take(np.flatnonzero(~valid))
