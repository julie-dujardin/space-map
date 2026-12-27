"""File writes that survive a crash and do not fill the memory.

A writer that outruns a network mount keeps the unwritten data in memory,
and a run under a memory cap is then killed. A flush writes the data to disk
and drops its pages from the cache, because nothing reads them back.
"""

import os
from pathlib import Path
from typing import BinaryIO, Self

import pyarrow as pa
import pyarrow.parquet as pq

# Bytes written to a network mount between two flushes to disk.
SYNC_BYTES = 64 << 20


def flush_to_disk(out: BinaryIO) -> None:
    """Write `out` to disk and drop its pages from the cache."""
    out.flush()
    os.fdatasync(out.fileno())
    os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def _part(path: Path) -> Path:
    """The temporary file of `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.with_name(path.name + ".part")


def _finish(part: Path, path: Path, sync: bool) -> None:
    if sync:
        with part.open("rb+") as handle:
            os.fsync(handle.fileno())
    part.replace(path)


def write_parquet(
    table: pa.Table, path: Path, sync: bool = False, level: int | None = None
) -> None:
    """Write `table` through a temporary file, zstd at `level`. `sync` flushes
    it to disk."""
    part = _part(path)
    pq.write_table(table, part, compression="zstd", compression_level=level)
    _finish(part, path, sync)


class ParquetFiles:
    """Parquet files that are open together and grow a table at a time, each
    table in row groups of its own.

    They go through temporary files, and get their names when the block ends.
    After an error, none does. A file of one table is the file that
    `write_parquet` writes.
    """

    def __init__(self) -> None:
        self._open: dict[Path, tuple[pq.ParquetWriter, bool]] = {}

    def __enter__(self) -> Self:
        return self

    def write(self, table: pa.Table, path: Path, sync: bool = False) -> None:
        """Add `table` to `path`. `sync` flushes the file to disk at the end."""
        if path not in self._open:
            writer = pq.ParquetWriter(_part(path), table.schema, compression="zstd")
            self._open[path] = writer, sync
        self._open[path][0].write_table(table)

    def __exit__(self, kind, error, trace) -> None:
        for path, (writer, sync) in self._open.items():
            writer.close()
            if kind is None:
                _finish(_part(path), path, sync)
