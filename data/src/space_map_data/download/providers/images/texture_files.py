"""Fetch the texture source files that the manifests give a link for.

Most maps are staged by hand from a browser. The multi-gigabyte mosaics carry
their direct link instead, so a fresh machine can rebuild the tile pyramids
and a dropped connection resumes rather than restarts. A link may also be a zip
archive that holds the file, as for the 3,960 quads of the Mars CTX mosaic, or
a JPEG 2000 image that the builds cannot read in parts, made into a tiled
GeoTIFF once. Of a TIFF of values far larger than any map drawn from it, a
`reduced` entry fetches some rows only.

Writes to the entry's own source directory:
    sources/textures/<manifest dir>/<file>
    sources/textures/files-metadata.json
"""

import io
import json
import logging
import math
import threading
import time
import uuid
import zipfile
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, BinaryIO

import glymur
import httpx
import numpy as np
import tifffile

from space_map_data.constants.manifests.textures import (
    MANIFESTS_DIR,
    layer_files,
    load_entries,
    source_layers,
)
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    transient_wait,
    user_agent_without_bot,
)
from space_map_data.download.providers.three_d.resumable import AS_STORED
from space_map_data.utils.files import SYNC_BYTES, flush_to_disk
from space_map_data.utils.paths import CACHE_DIR, SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

CHUNK_BYTES = 8 << 20
MAX_ATTEMPTS = 8
RETRY_DELAY_SECONDS = 10.0
# Each host tried so far serves about 25 MB/s per connection, whatever the
# count, so this is the speed-up; more would lean on one university server.
WORKERS = 4
# Files between two saves of the record, so a long run killed midway keeps it.
SAVE_EVERY = 25

# Archives land on local disk first. On the downloads mount each one would
# cross the network three times: written, read back to unpack, written again.
ARCHIVE_DIR = CACHE_DIR / "texture-archives"

# The box of a JPEG 2000 file that holds its GeoTIFF tags.
GEOJP2_UUID = uuid.UUID("b14bf8bd-083d-4b43-a5ae-8cd7d5a6ce03")
# The tags that place a GeoTIFF on its body: pixel scale, tiepoint, keys.
_GEO_TAGS = (33550, 33922, 34735, 34736, 34737)
GEOTIFF_TILE = 512
# Rows of a JPEG 2000 image decoded at a time. Each decode reads the headers of
# the whole image again, so a short band is slow. A band of 2048 rows of the
# Opportunity mosaic takes about 3 GB.
JPEG2000_BAND_ROWS = 2048
JPEG2000_THREADS = 8

# The connections for a reduced file, and the bytes a second of each: a map
# takes thousands of requests from one public server.
REDUCED_WORKERS = 2
REDUCED_RATE = 2e6
# A block of samples has a gap in it unless more than this share have a value.
WHOLE_SHARE = 0.9
# Rows between two flushes of a partial file to disk.
REDUCED_SYNC_ROWS = 256
# Enough of the start of a TIFF for the offsets of 50,000 rows.
TIFF_HEAD_BYTES = 1 << 20


def write_synced(chunks: Iterable[bytes], out: BinaryIO) -> int:
    """Write ``chunks``, flushing to disk as it goes; return the byte count."""
    written = pending = 0
    for chunk in chunks:
        out.write(chunk)
        written += len(chunk)
        pending += len(chunk)
        if pending >= SYNC_BYTES:
            flush_to_disk(out)
            pending = 0
    return written


def _geotiff_tags(jp2: glymur.Jp2k, name: str) -> list[tuple]:
    """The GeoTIFF tags of a JPEG 2000 image, as its GeoJP2 box holds them."""
    box = next(
        (b for b in jp2.box if b.box_id == "uuid" and b.uuid == GEOJP2_UUID), None
    )
    if box is None:
        raise ValueError(f"{name}: no GeoJP2 box places the image")
    with tifffile.TiffFile(io.BytesIO(box.raw_data)) as tif:
        page = tif.pages[0]
        assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
        tags = page.tags
        return [
            (code, tags[code].dtype, tags[code].count, tags[code].value, True)
            for code in _GEO_TAGS
            if code in tags
        ]


def jpeg2000_to_geotiff(src: Path, dst: Path) -> None:
    """Write the JPEG 2000 image ``src`` as a tiled, compressed GeoTIFF.

    The image is decoded a band of rows at a time: a mosaic of tens of
    gigapixels cannot be held whole, and the builds read it by window.
    """
    glymur.set_option("lib.num_threads", JPEG2000_THREADS)
    jp2 = glymur.Jp2k(str(src))
    height, width = jp2.shape[:2]
    size = GEOTIFF_TILE

    def tiles(out: BinaryIO) -> Iterator[np.ndarray]:
        for top in range(0, height, JPEG2000_BAND_ROWS):
            band = jp2[top : min(top + JPEG2000_BAND_ROWS, height), :]
            for y in range(0, band.shape[0], size):
                for x in range(0, width, size):
                    tile = band[y : y + size, x : x + size]
                    if tile.shape[:2] != (size, size):
                        pad = [(0, size - tile.shape[0]), (0, size - tile.shape[1])]
                        tile = np.pad(tile, pad + [(0, 0)] * (tile.ndim - 2))
                    yield tile
            flush_to_disk(out)
            logger.info(
                "%s: %d of %d rows", dst.name, min(top + band.shape[0], height), height
            )

    with dst.open("wb") as out, tifffile.TiffWriter(out, bigtiff=True) as writer:
        writer.write(
            tiles(out),
            shape=jp2.shape,
            dtype=jp2.dtype,
            photometric="rgb" if jp2.ndim == 3 else "minisblack",
            tile=(size, size),
            compression="zlib",
            predictor=True,
            extratags=_geotiff_tags(jp2, src.name),
            metadata=None,
            maxworkers=4,
        )


def tiff_rows(head: bytes, name: str) -> tuple[tuple[int, ...], int, np.dtype]:
    """Where each row of a TIFF is, its columns and its sample type, from the
    first bytes of the file."""
    with tifffile.TiffFile(io.BytesIO(head)) as tif:
        page = tif.pages[0]
        assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
        if (
            page.dtype is None
            or page.axes != "YX"
            or page.compression != tifffile.COMPRESSION.NONE
            or len(page.dataoffsets) != page.imagelength
        ):
            raise DownloadError(f"{name}: not one plain strip for each row")
        dtype = page.dtype.newbyteorder(tif.byteorder)
        return page.dataoffsets, page.imagewidth, dtype


def average_columns(row: np.ndarray, spec: dict[str, Any]) -> np.ndarray:
    """A row around the globe in blocks of `step` columns, each the mean of its
    samples that have a value. A block with a gap in it is NaN, and so are the
    two beside it, as samples next to a gap are often spoilt."""
    low, high = spec.get("valid", (-math.inf, math.inf))
    blocks = row.astype(np.float32).reshape(-1, spec["step"])
    known = (blocks != np.float32(spec["nodata"])) & (blocks >= low) & (blocks <= high)
    count = known.sum(1)
    total = np.where(known, blocks, 0).sum(1, dtype=np.float64)
    whole = count > WHOLE_SHARE * spec["step"]
    whole = whole & np.roll(whole, 1) & np.roll(whole, -1)
    return np.where(whole, total / np.maximum(count, 1), np.nan).astype("<f4")


class TextureFilesDownloader(Downloader):
    name = PROVIDERS.TEXTURE_FILES
    # sources/textures/ also holds the hand-staged trees; keep clear of them.
    metadata_name = "files-metadata.json"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_TEXTURES_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)
        # NASA's PDS file host answers 403 to a User-Agent that contains "bot".
        # NASA's asset host gzips a file for a client that accepts it, and then
        # states no size.
        self._headers = {**AS_STORED, "User-Agent": user_agent_without_bot(client)}

    def _targets(self) -> list[tuple[str, Path, dict | None]]:
        # Keyed on the file: two maps of a body can share a detail layer, and
        # two writers on one partial file corrupt it.
        targets = {
            entry["_source_dir"] / name: (url, layer.get("reduced"))
            for entry in load_entries(self.out_dir)
            if not entry.get("skip")
            for layer in source_layers(entry)
            for name, url in layer_files(layer)
            if url
        }
        return [(url, path, reduced) for path, (url, reduced) in targets.items()]

    def _key(self, path: Path) -> str:
        return str(path.relative_to(self.out_dir))

    def _recorded(self) -> dict[str, int]:
        if not self.metadata_file.exists():
            return {}
        return json.loads(self.metadata_file.read_text()).get("files") or {}

    def is_complete(self, limit: int | None) -> bool:
        # Keyed on the manifest rather than a past run's flag, so a link added
        # later is still fetched.
        sizes = self._recorded()
        return bool(sizes) and all(
            self._key(path) in sizes and path.exists() for _, path, _ in self._targets()
        )

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        targets = self._targets()
        sizes = self._recorded()
        failed: list[str] = []
        lock = threading.Lock()

        def fetch(target: tuple[str, Path, dict | None]) -> None:
            url, path, reduced = target
            key = self._key(path)
            try:
                # A file is only ever renamed into place whole, so one already
                # recorded needs no request.
                if not (key in sizes and path.exists()):
                    size = self._fetch(url, path, reduced)
                    with lock:
                        sizes[key] = size
                        if len(sizes) % SAVE_EVERY == 0:
                            self._save(sizes)
            except (
                httpx.HTTPError,
                DownloadError,
                zipfile.BadZipFile,
                OSError,
                ValueError,
            ) as e:
                logger.error("%s: %s", path.name, e)
                with lock:
                    failed.append(path.name)

        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(fetch, [t for t in targets if not t[2]]))
        # Each has connections of its own to one public server.
        for target in targets:
            if target[2]:
                fetch(target)
        self._save(sizes)
        if failed:
            shown = ", ".join(failed[:10])
            raise DownloadError(
                f"{len(failed)} of {len(targets)} texture files not fetched: {shown}"
            )

    def _save(self, sizes: dict[str, int]) -> None:
        self._save_metadata(str(MANIFESTS_DIR), len(sizes), files=dict(sizes))

    def _fetch(self, url: str, path: Path, reduced: dict | None) -> int:
        """Bring ``path`` up to the remote file; return its size in bytes."""
        if reduced:
            return self._fetch_reduced(url, path, reduced)
        if url.endswith(".zip") and path.suffix != ".zip":
            return self._fetch_from_archive(url, path)
        if url.endswith(".jp2") and path.suffix == ".tif":
            return self._fetch_converted(url, path)
        return self._download(url, path)

    def _fetch_reduced(self, url: str, path: Path, spec: dict[str, Any]) -> int:
        """Write ``path`` as a small float TIFF of the one at ``url``: the middle
        row of every `step`, with its columns averaged by as many."""
        if path.exists():
            return path.stat().st_size
        head = self._head(url)
        # Past the redirect, so that it is not followed for each row.
        url = str(head.url)
        validator = head.headers.get("ETag") or head.headers.get("Last-Modified")
        first = self._read_range(url, 0, TIFF_HEAD_BYTES, validator)
        offsets, width, dtype = tiff_rows(first, path.name)
        step = spec["step"]
        if width % step or len(offsets) % step:
            raise DownloadError(
                f"{path.name}: {width} x {len(offsets)} is no multiple of {step}"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        part, stamp = self._partial(path, validator and f"{validator} {spec}")

        def fetch_row(offset: int) -> np.ndarray:
            data = self._read_range(url, offset, width * dtype.itemsize, validator)
            return average_columns(np.frombuffer(data, dtype), spec)

        columns = width // step
        middles = offsets[step // 2 :: step]
        done = part.stat().st_size // (columns * 4) if part.exists() else 0
        pool = ThreadPoolExecutor(REDUCED_WORKERS)
        try:
            with part.open("ab") as out:
                # A stopped run can leave half a row.
                out.truncate(done * columns * 4)
                rows = pool.map(fetch_row, middles[done:])
                for count, row in enumerate(rows, done + 1):
                    out.write(row.tobytes())
                    if count % REDUCED_SYNC_ROWS == 0:
                        flush_to_disk(out)
                        logger.info("%s: %d of %d rows", path.name, count, len(middles))
        finally:
            pool.shutdown(cancel_futures=True)
        values = np.fromfile(part, "<f4").reshape(len(middles), columns)
        whole = path.with_name(path.name + ".whole")
        tifffile.imwrite(whole, values, compression="zlib", predictor=True)
        whole.rename(path)
        part.unlink()
        stamp.unlink(missing_ok=True)
        logger.info("Reduced %s (%.2f GiB)", path.name, path.stat().st_size / 2**30)
        return path.stat().st_size

    def _read_range(
        self, url: str, start: int, size: int, validator: str | None
    ) -> bytes:
        """``size`` bytes of a file from ``start``, at `REDUCED_RATE` at most."""
        headers = {**self._headers, "Range": f"bytes={start}-{start + size - 1}"}
        if validator:
            headers["If-Range"] = validator
        for attempt in range(1, MAX_ATTEMPTS + 1):
            begun = time.monotonic()
            try:
                with self.client.stream("GET", url, headers=headers) as resp:
                    wait = transient_wait(resp, RETRY_DELAY_SECONDS)
                    if wait is None or attempt == MAX_ATTEMPTS:
                        resp.raise_for_status()
                        # Any other answer is the whole file, not to be read.
                        if resp.status_code != 206:
                            raise DownloadError(f"{url}: no range, or a new version")
                        sent = resp.headers.get("Content-Range", "no range")
                        if not sent.startswith(f"bytes {start}-"):
                            raise DownloadError(f"{url}: {sent}, not from {start}")
                        data = resp.read()
                        if len(data) != size:
                            raise DownloadError(f"{url}: {len(data)} of {size} bytes")
                        spent = time.monotonic() - begun
                        time.sleep(max(0.0, size / REDUCED_RATE - spent))
                        return data
            except httpx.TransportError:
                if attempt == MAX_ATTEMPTS:
                    raise
                wait = RETRY_DELAY_SECONDS
            time.sleep(wait)
        raise AssertionError("unreachable")

    @staticmethod
    def _partial(path: Path, validator: str | None) -> tuple[Path, Path]:
        """The partial file of ``path``, and the stamp with the version it is of.
        One of another version cannot be resumed, so it is dropped."""
        part = path.with_name(path.name + ".part")
        stamp = path.with_name(path.name + ".part.validator")
        if part.exists() and (
            not validator or not stamp.exists() or stamp.read_text() != validator
        ):
            part.unlink()
        if validator:
            stamp.write_text(validator)
        return part, stamp

    def _fetch_converted(self, url: str, path: Path) -> int:
        """Convert ``path`` from the JPEG 2000 image at ``url``, then drop the
        image."""
        if path.exists():
            return path.stat().st_size
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        source = ARCHIVE_DIR / url.rsplit("/", 1)[-1]
        self._download(url, source)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        jpeg2000_to_geotiff(source, part)
        part.rename(path)
        source.unlink()
        logger.info("Converted %s (%.2f GiB)", path.name, path.stat().st_size / 2**30)
        return path.stat().st_size

    def _fetch_from_archive(self, url: str, path: Path) -> int:
        """Unpack ``path`` from the zip archive at ``url``, then drop the
        archive."""
        if path.exists():
            return path.stat().st_size
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        archive_path = ARCHIVE_DIR / url.rsplit("/", 1)[-1]
        self._download(url, archive_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        with zipfile.ZipFile(archive_path) as archive:
            member = next(
                (m for m in archive.namelist() if m.rsplit("/", 1)[-1] == path.name),
                None,
            )
            if member is None:
                raise DownloadError(f"{archive_path.name} holds no {path.name}")
            with archive.open(member) as src, part.open("wb") as dst:
                write_synced(iter(lambda: src.read(CHUNK_BYTES), b""), dst)
        part.rename(path)
        archive_path.unlink()
        logger.info("Unpacked %s (%.2f GiB)", path.name, path.stat().st_size / 2**30)
        return path.stat().st_size

    def _download(self, url: str, path: Path) -> int:
        """Fetch ``url`` to ``path``, resuming a partial file."""
        head = self._head(url)
        length = head.headers.get("Content-Length")
        if length is None:
            # Without a size a cut-off file cannot be told from a whole one.
            raise DownloadError(f"{path.name}: the host states no size")
        total = int(length)
        validator = head.headers.get("ETag") or head.headers.get("Last-Modified")

        if path.exists():
            if path.stat().st_size != total:
                # Never overwrite gigabytes on a size mismatch alone.
                logger.warning(
                    "%s is %d bytes locally, %d upstream; delete it to re-fetch",
                    path.name,
                    path.stat().st_size,
                    total,
                )
            return path.stat().st_size

        path.parent.mkdir(parents=True, exist_ok=True)
        part, stamp = self._partial(path, validator)

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                self._stream(url, part, total, validator)
            except httpx.TransportError as e:
                if attempt == MAX_ATTEMPTS:
                    raise
                logger.warning(
                    "%s: %s, resuming (attempt %d)", path.name, e, attempt + 1
                )
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            break

        if part.stat().st_size != total:
            raise DownloadError(
                f"{path.name}: got {part.stat().st_size} of {total} bytes"
            )
        part.rename(path)
        stamp.unlink(missing_ok=True)
        logger.info("Fetched %s (%.2f GiB)", path.name, total / 2**30)
        return total

    def _head(self, url: str) -> httpx.Response:
        """A dropped connection on this one request must not cost the file its
        turn: over thousands of files a few always drop."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                head = self.client.head(url, headers=self._headers)
                head.raise_for_status()
                return head
            except httpx.TransportError:
                if attempt == MAX_ATTEMPTS:
                    raise
                time.sleep(RETRY_DELAY_SECONDS)
        raise AssertionError("unreachable")

    def _stream(self, url: str, part: Path, total: int, validator: str | None) -> None:
        have = part.stat().st_size if part.exists() else 0
        if have >= total:
            return
        headers = dict(self._headers)
        if have:
            headers["Range"] = f"bytes={have}-"
            if validator:
                headers["If-Range"] = validator
        with self.client.stream("GET", url, headers=headers) as resp:
            resp.raise_for_status()
            # A 200 answers the whole file: the range was refused or stale.
            resumed = resp.status_code == 206
            if have:
                logger.info(
                    "%s: %s at %.2f of %.2f GiB",
                    part.name,
                    "resuming" if resumed else "restarting",
                    have / 2**30 if resumed else 0.0,
                    total / 2**30,
                )
            with part.open("ab" if resumed else "wb") as f:
                write_synced(resp.iter_bytes(CHUNK_BYTES), f)
