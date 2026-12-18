"""Shared code for the providers that read the Gaia DR4 bulk files.

DR4 holds each table as Parquet files. A source table is split into sky
regions. A region is a HEALPix tile of level 2 to 6. Its name is a hexadecimal
digit for the level-0 tile, then one digit from 0 to 3 for each level below.
All source tables use the same regions, and a source is in the region of the
level-12 pixel in its source_id. So the files of one region join on source_id.
A region can span several Parquet files (`region=<id>/sector_<n>/...`).

Each file holds a VOTable in its key-value metadata. The VOTable gives the
unit and the description of each column.

`SOURCE`, or the environment variable `SPACE_MAP_GAIA_DR4_SOURCE`, picks
where the files come from:
- `esa`: ESA's CDN. It has no file index, so `list_files` reads the listing
  of the bucket behind it. While ESA uploads a table the listing is partial,
  so a table is complete only when an `_MD5SUM.txt` lists every file, or else
  when its regions number `REGIONS`.
- `dza`: the mirror of the Deutsches Zentrum fuer Astrophysik, which ESA lists
  as an exact mirror. Its manifest names every region of every table with the
  size of a TAR that holds the region's Parquet files. It gives no checksum,
  so a TAR is checked against the manifest's size, and a changed size makes
  the region stale.

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import hashlib
import io
import json
import logging
import os
import re
import struct
import tarfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar
from xml.sax.saxutils import escape, unescape

import httpx
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pcsv
import pyarrow.parquet as pq

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.exoplanets.tap import tap_rows, tap_sync
from space_map_data.download.providers.stars import gaia_bulk, gaia_tap
from space_map_data.download.providers.stars.gaia_bulk import (
    ATTEMPTS,
    BULK_URL,
    ChunkedTableDownloader,
    ChunkJob,
    Column,
    kept_columns,
    write_chunk,
)

logger = logging.getLogger(__name__)

RELEASE = "gdr4"
ESA = "esa"
DZA = "dza"
# DZA's manifest names every region, so its listing is final at the first run.
SOURCE = DZA
SOURCE_ENV = "SPACE_MAP_GAIA_DR4_SOURCE"

# The S3 listing of the bucket that the CDN serves.
LIST_URL = "https://gaia-dr4.eu-1.cdn77-storage.com/"
BUCKET_ROOT = "Gaia"
FILE_SUFFIX = ".parquet"
MD5_FILE = "_MD5SUM.txt"
NOTE_SUFFIX = ".txt"

DZA_MANIFEST_URL = "https://gaia.dzastro.de/manifest.json"
DZA_TILES_URL = "https://xrootd01.desrc.tudastro.de:1095/data-gaia/tiles"
TAR_SUFFIX = ".tar"
# The manifest gives sizes in GiB with three decimals, rounded up or to the
# nearest; one step either way covers both.
GIB = 1 << 30
DZA_SIZE_SLACK = GIB // 1000
STREAM_BYTES = 1 << 20
# The most MB/s that one connection reads, unset for no limit.
RATE_ENV = "SPACE_MAP_GAIA_MB_PER_S"
# Enough for the tar headers before the first member.
TAR_HEADER_BYTES = 1 << 16
TAP_URL = gaia_tap.TAP_URL
TAP_SCHEMA = "gaiadr4"
# A source_id holds its level-12 HEALPix pixel above this bit.
SOURCE_ID_SHIFT = 35

# Enough for the footer of a file with a few hundred columns.
TAIL_BYTES = 1 << 20
# The regions that every source table has (DR4 documentation, 18.5.3).
REGIONS = 1788
# The release notes the credits are written from, by a word of their name.
CREDIT_NOTES = {"citation": "citation", "licence": "licen"}

# A region is a tile of level 2 to 6: a hex digit and 2 to 6 more.
_REGION = re.compile(r"[0-9AB][0-3]{2,6}")
_NAME_REGION = re.compile(rf"(?:^|[_\-=])({_REGION.pattern})$")
_FOLDER_REGION = re.compile(rf"\w+=({_REGION.pattern})")
_DESCRIPTION = re.compile(r"(<DESCRIPTION>)(.*?)(</DESCRIPTION>)", re.DOTALL)
_ETAG_MD5 = re.compile(r'^"?([0-9a-f]{32})"?$')
_ARROW_NAMES = {
    pa.int8(): "int8",
    pa.int16(): "int16",
    pa.int32(): "int32",
    pa.int64(): "int64",
    pa.float32(): "float32",
    pa.float64(): "float64",
    pa.bool_(): "bool",
    pa.string(): "string",
    pa.large_string(): "string",
}


@dataclass(frozen=True)
class RemoteFile:
    """One object of the bucket. `md5` is empty when nothing gives it."""

    key: str
    size: int
    md5: str

    @property
    def url(self) -> str:
        return f"{BULK_URL}/{self.key.removeprefix(BUCKET_ROOT + '/')}"


@dataclass(frozen=True)
class UpstreamFile:
    """A file to fetch: a Parquet file, or a TAR of Parquet files.

    Its length must be within `slack` bytes of `size`, and match `md5` when
    that is known.
    """

    url: str
    size: int
    md5: str = ""
    slack: int = 0

    def fits(self, length: int) -> bool:
        return abs(length - self.size) <= self.slack


@dataclass(frozen=True)
class Upstream:
    """The upstream files of one region of a table.

    A DZA tile can be empty while the archive has rows in its region. Those
    rows come from the archive's TAP service, as `table` with the columns of
    `reference`, a tile of the same table.
    """

    source: str
    files: tuple[UpstreamFile, ...]
    table: str = ""
    reference: UpstreamFile | None = None

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def md5(self) -> str:
        if len(self.files) == 1:
            return self.files[0].md5
        lines = "".join(f"{f.md5} {f.size} {f.url}\n" for f in self.files)
        return hashlib.md5(lines.encode()).hexdigest()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def list_objects(
    client: httpx.Client, prefix: str, delimiter: str | None = None
) -> tuple[list[RemoteFile], list[str]]:
    """The objects below `prefix` and the folders that `delimiter` groups.

    Reads every listing page.
    """
    files: list[RemoteFile] = []
    folders: list[str] = []
    marker = ""
    while True:
        params = {"prefix": prefix, "marker": marker}
        if delimiter is not None:
            params["delimiter"] = delimiter
        response = client.get(LIST_URL, params=params)
        response.raise_for_status()
        root = ET.fromstring(response.content)
        truncated = False
        next_marker = ""
        page: list[str] = []
        for element in root:
            name = _local(element.tag)
            if name == "IsTruncated":
                truncated = (element.text or "").strip() == "true"
            elif name == "NextMarker":
                next_marker = (element.text or "").strip()
            elif name == "Contents":
                fields = {_local(child.tag): child.text or "" for child in element}
                etag = _ETAG_MD5.match(fields.get("ETag", ""))
                files.append(
                    RemoteFile(
                        fields["Key"],
                        int(fields["Size"]),
                        etag[1] if etag else "",
                    )
                )
                page.append(fields["Key"])
            elif name == "CommonPrefixes":
                for child in element:
                    if _local(child.tag) == "Prefix":
                        folders.append(child.text or "")
                        page.append(child.text or "")
        if not truncated:
            return files, folders
        # S3 gives NextMarker only with a delimiter; else the last key is it.
        following = next_marker or max(page, default="")
        if following <= marker:
            raise DownloadError(
                f"{LIST_URL}: the page of {prefix!r} after {marker!r} is "
                "truncated but names no later key"
            )
        marker = following


def list_files(
    client: httpx.Client, prefix: str, delimiter: str | None = None
) -> list[RemoteFile]:
    """The objects whose key starts with `prefix`, over every listing page."""
    return list_objects(client, prefix, delimiter)[0]


def region_of(name: str) -> str:
    """The region of a file of a source table, from its path below the table.

    A Hive-style folder (`region=B302/part-0.parquet`) names it, else the last
    token of the file name does.
    """
    path = PurePosixPath(name)
    folders = {
        match[1]
        for part in path.parts[:-1]
        if (match := _FOLDER_REGION.fullmatch(part))
    }
    if len(folders) > 1:
        raise ValueError(f"{name} names more than one region")
    if folders:
        return folders.pop()
    match = _NAME_REGION.search(path.name.removesuffix(FILE_SUFFIX))
    if match is None:
        raise ValueError(f"{name} names no region")
    return match[1]


def by_region(table: str, names: Iterable[str]) -> dict[str, str]:
    """The file of each region of a table that a provider wrote.

    A provider writes one file per region, so a region with several fails.
    """
    regions: dict[str, str] = {}
    for name in sorted(names):
        region = region_of(name)
        if region in regions:
            raise DownloadError(
                f"{table}: {regions[region]} and {name} are both region {region}"
            )
        regions[region] = name
    return regions


def chunk_name(table: str, region: str) -> str:
    """The name of the file a provider writes for one region of a table."""
    return f"{table}_{region}{FILE_SUFFIX}"


def fetch_release_notes(client: httpx.Client, out_dir: Path) -> None:
    """Save the plain-text notes of the release below `out_dir`.

    They are looked for at the release root, then in its folders. A missing
    citation or licence note is logged, as the credits are written from them.
    """
    root = f"{BUCKET_ROOT}/{RELEASE}/"
    files, folders = list_objects(client, root, delimiter="/")
    notes = [f for f in files if f.key.endswith(NOTE_SUFFIX)]
    if _missing_credit_notes(notes):
        for folder in folders:
            notes += [
                f
                for f in list_files(client, folder, delimiter="/")
                if f.key.endswith(NOTE_SUFFIX)
            ]
    for note in notes:
        out = out_dir / note.key.removeprefix(root)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(gaia_bulk.fetch_note(client, note.url))
    if missing := _missing_credit_notes(notes):
        logger.warning("%s: no %s note found", root, " or ".join(missing))


def _missing_credit_notes(notes: list[RemoteFile]) -> list[str]:
    names = [PurePosixPath(note.key).name.lower() for note in notes]
    return [
        kind
        for kind, word in CREDIT_NOTES.items()
        if not any(word in name for name in names)
    ]


def _retry_or_raise(url: str, attempt: int, error: Exception) -> None:
    """Log a failed attempt, or raise when trying again cannot help."""
    if isinstance(error, httpx.HTTPStatusError) and (
        error.response.status_code in (403, 404)
    ):
        raise DownloadError(f"HTTP {error.response.status_code} for {url}") from error
    logger.warning("%s: attempt %d/%d: %r", url, attempt, ATTEMPTS, error)
    if attempt < ATTEMPTS:
        time.sleep(gaia_bulk.RETRY_WAIT_SECONDS * attempt)


def paced(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """`chunks`, read no faster than `RATE_ENV` sets."""
    rate = float(os.environ.get(RATE_ENV) or 0) * 1e6
    started = time.monotonic()
    count = 0
    for chunk in chunks:
        yield chunk
        count += len(chunk)
        if rate and (ahead := count / rate - (time.monotonic() - started)) > 0:
            time.sleep(ahead)


def fetch_file(client: httpx.Client, url: str, md5: str, size: int) -> bytes:
    """Fetch `url` and check its size, and its MD5 when known.

    A bad transfer is tried again.
    """
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with client.stream("GET", url, timeout=600.0) as response:
                response.raise_for_status()
                content = b"".join(paced(response.iter_bytes(STREAM_BYTES)))
            if len(content) != size or (
                md5 and hashlib.md5(content).hexdigest() != md5
            ):
                raise ValueError(
                    f"{len(content)} bytes, not the {size} listed or a bad MD5"
                )
            return content
        except (httpx.HTTPError, ValueError) as error:
            _retry_or_raise(url, attempt, error)
    raise DownloadError(f"{url}: no valid download after {ATTEMPTS} attempts")


class _Tail:
    """A read-only file of `size` bytes of which only the last ones are known."""

    closed = False

    def __init__(self, size: int, tail: bytes) -> None:
        self.size = size
        self.tail = tail
        self.start = size - len(tail)
        self.position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}
        self.position = base[whence] + offset
        return self.position

    def read(self, count: int = -1) -> bytes:
        if self.position < self.start:
            raise OSError(f"byte {self.position} is before the fetched tail")
        data = self.tail[self.position - self.start :]
        if count >= 0:
            data = data[:count]
        self.position += len(data)
        return data


def parse_votable(value: bytes) -> ET.Element:
    """A VOTable, read with its descriptions taken as plain text.

    Some DR4 descriptions hold a bare `<` (`Fcms / <Fg> flux factor`), which
    is not XML.
    """
    text = _DESCRIPTION.sub(
        lambda m: m[1] + escape(unescape(m[2])) + m[3], value.decode()
    )
    return ET.fromstring(text)


def parse_columns(schema: pa.Schema) -> list[Column]:
    """The columns of a file, with the unit and description of its VOTable."""
    described: dict[str, tuple[str | None, str]] = {}
    for key, value in (schema.metadata or {}).items():
        if not key.endswith(b"VOTable-Parquet.content"):
            continue
        for field in parse_votable(value).iter():
            if _local(field.tag) != "FIELD":
                continue
            text = next((c.text for c in field if _local(c.tag) == "DESCRIPTION"), None)
            described[field.attrib["name"]] = (
                field.attrib.get("unit"),
                (text or "").strip(),
            )
    return [
        Column(
            field.name,
            _ARROW_NAMES.get(field.type, str(field.type)),
            *described.get(field.name, (None, "")),
        )
        for field in schema
    ]


def _footer_schema(url: str, size: int, tail: bytes) -> pa.Schema:
    (footer,) = struct.unpack("<I", tail[-8:-4])
    if footer + 8 > len(tail):
        raise DownloadError(f"{url}: footer is longer than {TAIL_BYTES} bytes")
    return pq.read_schema(_Tail(size, tail))


def fetch_columns(client: httpx.Client, url: str) -> list[Column]:
    """The columns of a remote Parquet file, read from its footer only."""
    response = client.get(url, headers={"Range": f"bytes=-{TAIL_BYTES}"})
    response.raise_for_status()
    tail = response.content
    size = int(response.headers.get("content-range", f"/{len(tail)}").split("/")[1])
    return parse_columns(_footer_schema(url, size, tail))


def fetch_tar_schema(client: httpx.Client, url: str) -> pa.Schema:
    """The schema of the first Parquet file of a remote TAR, from its footer."""
    response = client.get(url, headers={"Range": f"bytes=0-{TAR_HEADER_BYTES - 1}"})
    response.raise_for_status()
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r|") as tar:
        member = next((m for m in tar if m.isfile()), None)
    if member is None or not member.name.endswith(FILE_SUFFIX):
        raise DownloadError(f"{url}: the first member is not a Parquet file")
    end = member.offset_data + member.size
    start = max(member.offset_data, end - TAIL_BYTES)
    response = client.get(url, headers={"Range": f"bytes={start}-{end - 1}"})
    response.raise_for_status()
    return _footer_schema(url, member.size, response.content)


def upstream_source() -> str:
    """Where the DR4 files come from: `SOURCE`, unless the environment says."""
    source = os.environ.get(SOURCE_ENV) or SOURCE
    if source not in (ESA, DZA):
        raise DownloadError(f"{SOURCE_ENV}={source!r}: not {ESA!r} or {DZA!r}")
    return source


def upstream_columns(client: httpx.Client, file: UpstreamFile) -> list[Column]:
    if file.url.endswith(TAR_SUFFIX):
        return parse_columns(fetch_tar_schema(client, file.url))
    return fetch_columns(client, file.url)


def dza_table(table: str) -> str:
    """The name of a table in the DZA manifest: `ap_xp` is `ApXp`."""
    return "".join(word.capitalize() for word in table.split("_"))


@dataclass(frozen=True)
class DzaManifest:
    tables: dict[str, Any]
    # What metadata.json records about the manifest a table came from.
    record: dict[str, object]


def fetch_dza_manifest(client: httpx.Client) -> DzaManifest:
    response = client.get(DZA_MANIFEST_URL)
    response.raise_for_status()
    return DzaManifest(
        response.json(),
        {
            "url": DZA_MANIFEST_URL,
            "etag": response.headers.get("etag"),
            "last_modified": response.headers.get("last-modified"),
            "sha256": hashlib.sha256(response.content).hexdigest(),
        },
    )


def dza_regions(manifest: DzaManifest, table: str) -> dict[str, Upstream]:
    """The TAR of each region of a table, from the DZA manifest."""
    name = dza_table(table)
    entry = manifest.tables.get(name)
    if entry is None:
        raise DownloadError(f"{DZA_MANIFEST_URL}: no table {name}")
    files: dict[str, UpstreamFile] = {}
    for region, gib in entry["tile"].items():
        if not _REGION.fullmatch(region):
            raise DownloadError(f"{DZA_MANIFEST_URL}: {name} has a region {region!r}")
        url = f"{DZA_TILES_URL}/{name}/{name}-{region}{TAR_SUFFIX}"
        files[region] = UpstreamFile(url, round(gib * GIB), "", DZA_SIZE_SLACK)
    # The largest tile is surely not an empty one.
    reference = max(files.values(), key=lambda f: f.size, default=None)
    return {
        region: Upstream(DZA, (file,), table, reference)
        for region, file in files.items()
    }


class _Body(io.RawIOBase):
    """A response body as a file, counting the bytes it gave."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        self.chunks = chunks
        self.pending = memoryview(b"")
        self.count = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self.pending:
            chunk = next(self.chunks, None)
            if chunk is None:
                return 0
            self.pending = memoryview(chunk)
        size = min(len(buffer), len(self.pending))
        buffer[:size] = self.pending[:size]
        self.pending = self.pending[size:]
        self.count += size
        return size


def read_parquet(
    raw: bytes, columns: tuple[str, ...] | None, exclude: tuple[str, ...] = ()
) -> pa.Table:
    """`columns` of a Parquet file, or every column that `exclude` does not name."""
    file = pq.ParquetFile(pa.BufferReader(raw))
    if columns is None:
        columns = tuple(n for n in file.schema_arrow.names if n not in exclude)
    # The parts of a region repeat the VOTable, which no reader needs here.
    return file.read(columns=list(columns)).replace_schema_metadata(None)


class EmptyTile(DownloadError):
    """A DZA tile of 0 bytes."""


def _read_tar_once(
    client: httpx.Client,
    file: UpstreamFile,
    region: str,
    columns: tuple[str, ...] | None,
    exclude: tuple[str, ...],
) -> list[pa.Table]:
    parts: list[pa.Table] = []
    with client.stream("GET", file.url, timeout=600.0) as response:
        response.raise_for_status()
        chunks = paced(response.iter_bytes(STREAM_BYTES))
        # No TAR is empty, not even one of no member: the tile is missing.
        if not (first := next(chunks, b"")):
            raise EmptyTile(f"{file.url} is empty")
        body = _Body(chain((first,), chunks))
        stream = io.BufferedReader(body, STREAM_BYTES)
        # Read member by member, so no TAR or Parquet file touches the disk.
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                if not member.name.endswith(FILE_SUFFIX):
                    raise ValueError(f"{member.name} is not a Parquet file")
                if region_of(member.name) != region:
                    raise ValueError(f"{member.name} is not region {region}")
                extracted = tar.extractfile(member)
                assert extracted is not None
                parts.append(read_parquet(extracted.read(), columns, exclude))
        while stream.read(STREAM_BYTES):
            pass
        announced = response.headers.get("content-length")
        if announced is not None and int(announced) != body.count:
            raise ValueError(f"{body.count} bytes, not the {announced} announced")
    if not file.fits(body.count):
        raise ValueError(f"{body.count} bytes, not about the {file.size} listed")
    if not parts:
        raise ValueError("no Parquet file")
    return parts


def read_tar(
    client: httpx.Client,
    file: UpstreamFile,
    region: str,
    columns: tuple[str, ...] | None,
    exclude: tuple[str, ...] = (),
) -> list[pa.Table]:
    """The Parquet files of a TAR of one region, read as they stream in.

    A bad transfer is tried again.
    """
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return _read_tar_once(client, file, region, columns, exclude)
        except (httpx.HTTPError, tarfile.TarError, OSError, ValueError) as error:
            _retry_or_raise(file.url, attempt, error)
    raise DownloadError(f"{file.url}: no valid download after {ATTEMPTS} attempts")


def read_upstream(
    client: httpx.Client,
    upstream: Upstream,
    region: str,
    columns: tuple[str, ...] | None,
    exclude: tuple[str, ...] = (),
) -> pa.Table:
    """`columns` of every file of one region of a table, as one table."""
    parts: list[pa.Table] = []
    for file in upstream.files:
        if file.url.endswith(TAR_SUFFIX):
            try:
                parts += read_tar(client, file, region, columns, exclude)
            except EmptyTile:
                if upstream.reference is None:
                    raise
                logger.warning("%s is empty: asking the archive's TAP", file.url)
                parts.append(
                    read_tap(
                        client,
                        upstream.table,
                        upstream.reference,
                        region,
                        columns,
                        exclude,
                    )
                )
        else:
            raw = fetch_file(client, file.url, file.md5, file.size)
            parts.append(read_parquet(raw, columns, exclude))
            del raw
    return pa.concat_tables(parts)


def source_id_range(region: str) -> tuple[int, int]:
    """The first source_id of a region, and the first after it."""
    pixel = int(region[0], 16)
    for digit in region[1:]:
        pixel = pixel * 4 + int(digit)
    shift = SOURCE_ID_SHIFT + 2 * (12 - (len(region) - 1))
    return pixel << shift, (pixel + 1) << shift


def read_tap(
    client: httpx.Client,
    table: str,
    reference: UpstreamFile,
    region: str,
    columns: tuple[str, ...] | None,
    exclude: tuple[str, ...] = (),
) -> pa.Table:
    """`columns` of one region of a table from the archive's TAP service, with
    the types of `reference`, a tile of the table."""
    schema = fetch_tar_schema(client, reference.url)
    names = list(columns or (n for n in schema.names if n not in exclude))
    fields = [schema.field(name) for name in names]
    first, end = source_id_range(region)
    where = (
        f"FROM {TAP_SCHEMA}.{table} WHERE source_id >= {first} AND source_id < {end}"
    )
    gaia_tap.login(client)
    _, ((counted,),) = tap_rows(client, TAP_URL, f"SELECT COUNT(*) {where}")
    count = int(counted)
    body = tap_sync(
        client, TAP_URL, f"SELECT {', '.join(names)} {where}", max_rows=count + 1
    )
    lists = {f.name for f in fields if pa.types.is_list(f.type)}
    rows = pcsv.read_csv(
        pa.py_buffer(body.encode()),
        convert_options=pcsv.ConvertOptions(
            column_types={
                f.name: pa.string() if f.name in lists else f.type for f in fields
            },
            include_columns=names,
            null_values=[""],
            strings_can_be_null=True,
        ),
    )
    # A sync answer that ran too long is cut without an error.
    if rows.num_rows != count:
        raise DownloadError(
            f"{table} {region}: TAP gave {rows.num_rows} of {count} rows"
        )
    # TAP writes an array as "(1.0, 2.0)".
    arrays = [
        pc.split_pattern_regex(pc.utf8_trim(rows[f.name], "()"), r",\s*").cast(f.type)
        if f.name in lists
        else rows[f.name]
        for f in fields
    ]
    return pa.Table.from_arrays(arrays, schema=pa.schema(fields))


@dataclass(frozen=True)
class Part:
    """One region of a joined table, and the columns it gives."""

    table: str
    upstream: Upstream
    columns: tuple[str, ...]


@dataclass(frozen=True)
class RegionJob(ChunkJob):
    """One region to reduce, with the same region of each joined table."""

    region: str = ""
    upstream: Upstream = Upstream(ESA, ())
    joins: tuple[Part, ...] = ()


def upstream_record(job: RegionJob) -> dict[str, object]:
    """Where the upstream files of a region came from, and their size and MD5."""
    return {
        "upstream_source": job.upstream.source,
        "md5": job.upstream.md5,
        "size": job.upstream.size,
        "joins": {
            p.table: {"md5": p.upstream.md5, "size": p.upstream.size} for p in job.joins
        },
    }


def reduce_region(client: httpx.Client, job: RegionJob) -> dict[str, object]:
    """Write the selected rows of one region, joined, to `job.out`."""
    table = read_upstream(client, job.upstream, job.region, job.columns, job.exclude)
    kept, detail = job.select(table, job)
    stats: dict[str, object] = {
        "source": [f.url for f in job.upstream.files],
        **upstream_record(job),
        "rows_in": table.num_rows,
        **detail,
    }
    del table
    order = list(job.columns or kept.column_names)
    added = [name for name in kept.column_names if name not in order]
    for part in job.joins:
        joined = read_upstream(client, part.upstream, job.region, part.columns)
        joined = joined.filter(
            pc.is_in(joined["source_id"], value_set=kept["source_id"].combine_chunks())
        )
        stats[f"rows_without_{part.table}"] = kept.num_rows - joined.num_rows
        kept = kept.join(joined, "source_id", join_type="left outer")
        order += [name for name in part.columns if name != "source_id"]
    # The columns that `select` adds come last.
    kept = kept.select(order + added).sort_by("source_id")
    stats["rows_kept"] = kept.num_rows
    write_chunk(kept, stats, job.out)
    return stats


def run_region(job: RegionJob) -> dict[str, object]:
    """Worker entry point: reduce one region."""
    with httpx.Client(
        headers={"User-Agent": job.user_agent}, follow_redirects=True
    ) as client:
        return reduce_region(client, job)


class RegionTableDownloader(ChunkedTableDownloader):
    """Reduce one DR4 table to Parquet, one file per region.

    `joins` names other tables of the release and the columns to take from
    each. A region gets them from the same region of those tables, on
    source_id. A kept row without a match gets nulls. A region that a joined
    table does not list yet waits for a later run.
    """

    joins: ClassVar[dict[str, tuple[str, ...]]] = {}
    # How many regions the table has once ESA has uploaded all of it.
    regions: ClassVar[int] = REGIONS

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.source = upstream_source()
        if self.source == DZA:
            self.table_url = f"{DZA_TILES_URL}/{dza_table(self.table)}/"
        self.dza_manifest: DzaManifest | None = None
        self.files: dict[str, Upstream] = {}
        # The upstream of each joined table, by region.
        self.joined: dict[str, dict[str, Upstream]] = {}
        self.region: dict[str, str] = {}
        # The joined tables that lack the region of a chunk.
        self.unjoined: dict[str, list[str]] = {}
        # The upstream files that a whole table has, None when nothing says.
        self.manifest: set[str] | None = None
        self.listed: set[str] = set()
        # How many regions the whole table lists, before `kept_regions`.
        self.regions_listed = 0

    @property
    def table(self) -> str:
        return self.table_path.removeprefix(f"{RELEASE}/")

    def _esa_table(
        self, table: str
    ) -> tuple[dict[str, Upstream], set[str], set[str] | None]:
        """The Parquet files of a table on ESA's CDN, by region.

        Also the names listed, and the names its `_MD5SUM.txt` gives, None
        without one.
        """
        prefix = f"{BUCKET_ROOT}/{RELEASE}/{table}/"
        listed = list_files(self.client, prefix)
        md5s: dict[str, str] = {}
        manifest = None
        if any(f.key == prefix + MD5_FILE for f in listed):
            md5s = gaia_bulk.fetch_md5sums(
                self.client,
                f"{BULK_URL}/{RELEASE}/{table}/",
                self.out_dir if table == self.table else None,
            )
            manifest = {name for name in md5s if name.endswith(FILE_SUFFIX)}
        parts: dict[str, list[UpstreamFile]] = defaultdict(list)
        names = set()
        for f in sorted(listed, key=lambda f: f.key):
            name = f.key.removeprefix(prefix)
            # A table also holds `_thumbnail.parquet`, which is no region.
            if name.endswith(FILE_SUFFIX) and not name.startswith("_"):
                names.add(name)
                parts[region_of(name)].append(
                    UpstreamFile(f.url, f.size, md5s.get(name, f.md5))
                )
        regions = {region: Upstream(ESA, tuple(f)) for region, f in parts.items()}
        return regions, names, manifest

    def _table_regions(self, table: str) -> dict[str, Upstream]:
        """The upstream of each region of a table of this release."""
        if self.source == DZA:
            if self.dza_manifest is None:
                self.dza_manifest = fetch_dza_manifest(self.client)
            return dza_regions(self.dza_manifest, table)
        return self._esa_table(table)[0]

    def kept_regions(self, regions: Collection[str]) -> set[str]:
        """The regions of the table that this provider reduces."""
        return set(regions)

    def list_chunks(self) -> dict[str, str]:
        self.dza_manifest = None
        if self.source == DZA:
            regions = self._table_regions(self.table)
            listed = {chunk_name(self.table, region) for region in regions}
            # The manifest names every region of the table.
            manifest: set[str] | None = set(listed)
        else:
            regions, listed, manifest = self._esa_table(self.table)
        self.regions_listed = len(regions)
        # A region that only the manifest names is not listed yet.
        named = {region_of(name) for name in manifest or ()}
        kept = self.kept_regions(regions.keys() | named)
        regions = {region: up for region, up in regions.items() if region in kept}
        self.listed = {name for name in listed if region_of(name) in kept}
        self.manifest = (
            None
            if manifest is None
            else {name for name in manifest if region_of(name) in kept}
        )
        self.files = {chunk_name(self.table, r): up for r, up in regions.items()}
        self.region = {chunk_name(self.table, r): r for r in regions}
        self.joined = {}
        for table in self.joins:
            self.joined[table] = self._table_regions(table)
            if not self.joined[table]:
                raise DownloadError(f"{RELEASE}/{table}: no file listed")
        self.unjoined = {}
        for chunk, region in self.region.items():
            missing = [t for t, files in self.joined.items() if region not in files]
            if missing:
                self.unjoined[chunk] = missing
        if not self.listing_is_final():
            logger.warning("%s: not complete yet, %s", self.name, self.listing_record())
        (self.out_dir / "_files.json").write_text(
            json.dumps(
                {name: [f.size, f.md5] for name, f in sorted(self.files.items())},
                indent=1,
            )
            + "\n"
        )
        return {name: f.md5 for name, f in self.files.items()}

    def listing_is_final(self) -> bool:
        if self.manifest is not None:
            return self.manifest <= self.listed
        return self.regions_listed == self.regions

    def listing_record(self) -> dict[str, object]:
        record: dict[str, object] = {
            "upstream_source": self.source,
            "files_listed": len(self.listed),
            "files_expected": self.regions
            if self.manifest is None
            else len(self.manifest),
            "md5_manifest": self.source == ESA and self.manifest is not None,
        }
        if self.dza_manifest is not None:
            record["dza_manifest"] = self.dza_manifest.record
        return record

    def waits(self, chunk: str) -> bool:
        return chunk in self.unjoined

    def described_columns(self, chunk: str) -> list[Column]:
        kept = kept_columns(
            upstream_columns(self.client, self.files[chunk].files[0]),
            self.columns,
            self.exclude,
        )
        # Every file of a table has the same columns.
        for table, columns in self.joins.items():
            other = self.joined[table][min(self.joined[table])]
            kept += kept_columns(
                upstream_columns(self.client, other.files[0]),
                [name for name in columns if name != "source_id"],
                (),
            )
        return kept

    def chunk_path(self, chunk: str) -> Path:
        return self.out_dir / chunk

    def selection(self) -> dict[str, object]:
        return super().selection() | {"joins": self.joins}

    def job(self, chunk: str, md5: str, user_agent: str) -> RegionJob:
        region = self.region[chunk]
        upstream = self.files[chunk]
        parts = tuple(
            Part(table, other, columns)
            for table, columns in self.joins.items()
            if (other := self.joined[table].get(region)) is not None
        )
        return RegionJob(
            url=upstream.files[0].url,
            md5=md5,
            out=self.chunk_path(chunk),
            user_agent=user_agent,
            select=type(self).select,
            columns=self.columns,
            exclude=self.exclude,
            companion=self.companion(chunk),
            region=region,
            upstream=upstream,
            joins=parts,
        )

    def worker(self) -> Callable[..., dict[str, object]]:
        return run_region

    def _written(self, chunks: list[str], names: list[str]) -> dict[str, dict]:
        # A republished upstream file gets the same name, so its record decides.
        done = super()._written(chunks, names)
        for chunk in list(done):
            upstream = upstream_record(self.job(chunk, self.files[chunk].md5, ""))
            if {key: done[chunk].get(key) for key in upstream} != upstream:
                logger.info("%s: the upstream files changed, reducing again", chunk)
                del done[chunk]
        return done

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        super().download(limit, **kwargs)
        if self.unjoined:
            tables = sorted({t for missing in self.unjoined.values() for t in missing})
            raise DownloadError(
                f"{len(self.unjoined)} regions wait for their file of "
                f"{', '.join(tables)}; a later run reduces them"
            )
