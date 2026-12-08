"""The binary container of every extrasolar file.

A file is gzip around one payload. The payload is little-endian:

    0   char[4]   magic "SMXS"
    4   uint16    format version
    6   uint8     kind (KIND_*)
    7   uint8     0
    8   char[16]  token of the tree or table, ASCII hex
    24  uint32    row count n
    28  uint16    column count
    30  uint16    info length h, a multiple of 8
    32  info      h bytes that the kind defines
    32+h          column directory, then the buffers

A directory entry is uint8 type, uint8 flags, uint8 buffer count b, uint8
name length, the UTF-8 name, then b pairs of uint32 (offset, length). Offsets
count from the start of the payload, and each buffer starts at a multiple of
8, so a browser reads it as a typed array without a copy. Flag bit 0: the
first buffer is a validity bitmap (bit i of byte i >> 3 is 1 when row i has a
value). A null float is also NaN, and a null integer is 0.

A `list` column holds only the offsets of its items. Its item columns follow
it, named with a dot after its name: `<list>.<field>` for each field of a
struct item, else `<list>.item`. An item column has one row per item, and can
be a list in turn. So nested values keep typed columns that a browser reads
with the readers of the flat types.

The first 32 bytes are a stored deflate block, so the token sits at a fixed
place in the gzip file. A file is written with a zero token, which the
payload hash of the token leaves out, and the token is written in afterwards.
"""

import gzip
import hashlib
import json
import os
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar.ids import MAX_ID
from space_map_data.extrasolar.tables import CROSS_ID

MAGIC = b"SMXS"
VERSION = 1
HEADER = struct.Struct("<4sHBB16sIHH")
TOKEN_AT = 8
TOKEN_SIZE = 16
ZERO_TOKEN = b"\0" * TOKEN_SIZE

KIND_TILE = 1
KIND_SPLIT = 2
KIND_NODE = 3
KIND_IDS = 4
KIND_VOLUME = 5
# A table of rows with no info block, such as the far H II regions of the glow.
KIND_TABLE = 6
# The side file of a render node: a row for each of its rows, no info block.
KIND_SHAPE = 7
# The info block of a volume: uint16 width, height and depth, then uint8 index (the
# level of a nest volume, the texture of a glow volume) and uint8 tier.
VOLUME_INFO = struct.Struct("<HHHBB")
TIER_CODES = {"high": 0, "low": 1}

# Level 6 compresses about 6 times faster than level 9. The files are 0.4%
# larger.
LEVEL = 6
# Gzip header with mtime 0 and no file name, so the bytes are deterministic.
GZIP_HEADER = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff"
# Not the last block, stored, 32 bytes.
STORED_BLOCK = b"\x00" + struct.pack("<HH", HEADER.size, 0xFFFF ^ HEADER.size)
TOKEN_IN_FILE = len(GZIP_HEADER) + len(STORED_BLOCK) + TOKEN_AT

HAS_VALIDITY = 1
# The name of the item column of a list whose items are not structs.
LIST_ITEM = "item"

# Type codes. "id" is an integer ID below 2^53 in a float64, so a browser
# gets an exact number without BigInt. "uint64" holds the integers that can be
# larger, so a browser reads them as BigInt.
TYPES = {
    "bool": 1,
    "int8": 2,
    "int16": 3,
    "int32": 4,
    "uint8": 5,
    "uint16": 6,
    "uint32": 7,
    "float32": 8,
    "float64": 9,
    "id": 10,
    "string": 11,
    "dict": 12,
    "cross_ids": 13,
    "bits": 14,
    "uint64": 15,
    "float32_list": 16,
    "list": 17,
    "float16": 18,
}
TYPE_NAMES = {code: name for name, code in TYPES.items()}
NUMPY = {
    "bool": np.uint8,
    "float16": np.float16,
    "int8": np.int8,
    "int16": np.int16,
    "int32": np.int32,
    "uint8": np.uint8,
    "uint16": np.uint16,
    "uint32": np.uint32,
    "float32": np.float32,
    "float64": np.float64,
    "id": np.float64,
    "uint64": np.uint64,
}
ARROW = {
    "bool": pa.bool_(),
    "int8": pa.int8(),
    "int16": pa.int16(),
    "int32": pa.int32(),
    "uint8": pa.uint8(),
    "uint16": pa.uint16(),
    "uint32": pa.uint32(),
    "float32": pa.float32(),
    "float64": pa.float64(),
    "id": pa.int64(),
    "string": pa.string(),
    "dict": pa.string(),
    "cross_ids": pa.list_(CROSS_ID),
    "bits": pa.bool_(),
    "uint64": pa.uint64(),
    "float32_list": pa.list_(pa.float32()),
    "float16": pa.float16(),
}
_FROM_ARROW = {
    pa.bool_(): "bool",
    pa.int8(): "int8",
    pa.int16(): "int16",
    pa.int32(): "int32",
    pa.uint8(): "uint8",
    pa.uint16(): "uint16",
    pa.uint32(): "uint32",
    pa.float32(): "float32",
    pa.float64(): "float64",
    pa.int64(): "id",
    pa.uint64(): "uint64",
    pa.string(): "string",
    pa.list_(pa.float32()): "float32_list",
    pa.float16(): "float16",
}


class FormatError(Exception):
    pass


def column_type(field: pa.Field, dictionary: frozenset[str] = frozenset()) -> str:
    """The container type of an Arrow field. `dictionary` names string columns
    with few distinct values."""
    kind = _FROM_ARROW.get(field.type)
    if pa.types.is_list(field.type) and kind is None:
        kind = "cross_ids" if field.type.value_type == CROSS_ID else "list"
    if kind is None:
        raise FormatError(f"{field.name}: no container type for {field.type}")
    if kind == "string" and field.name in dictionary:
        return "dict"
    return kind


@dataclass(frozen=True)
class Column:
    name: str
    kind: str
    # The values. Arrow for every type but "bits", which takes a numpy bool array.
    values: pa.Array | np.ndarray


def items(field: pa.Field) -> list[pa.Field]:
    """The item columns of a `list` field."""
    value = field.type.value_type
    if pa.types.is_struct(value):
        return [pa.field(f"{field.name}.{f.name}", f.type) for f in value]
    return [pa.field(f"{field.name}.{LIST_ITEM}", value)]


def column_types(
    field: pa.Field, dictionary: frozenset[str] = frozenset()
) -> list[tuple[str, str]]:
    """The container columns of an Arrow field: its own, then the item columns
    of a list."""
    kind = column_type(field, dictionary)
    out = [(field.name, kind)]
    if kind == "list":
        for item in items(field):
            out += column_types(item, dictionary)
    return out


def columns_of(
    field: pa.Field, values: pa.Array | pa.ChunkedArray, kinds: Mapping[str, str]
) -> list[Column]:
    """The columns of one Arrow field, with the item columns of a list.
    `kinds` gives the container type of each column name."""
    if isinstance(values, pa.ChunkedArray):
        values = values.combine_chunks()
    out = [Column(field.name, kinds[field.name], values)]
    if kinds[field.name] == "list":
        # Without the values of null rows, as the offsets count them.
        flat = values.flatten()
        parts = flat.flatten() if pa.types.is_struct(flat.type) else [flat]
        for item, part in zip(items(field), parts, strict=True):
            out += columns_of(item, part, kinds)
    return out


def _validity(array: pa.Array) -> bytes | None:
    if not array.null_count:
        return None
    valid = array.is_valid().to_numpy(zero_copy_only=False)
    return np.packbits(valid, bitorder="little").tobytes()


def _strings(array: pa.Array) -> list[bytes]:
    """Offsets (uint32, n + 1) and UTF-8 bytes of a string array."""
    array = array.cast(pa.string())
    if not len(array):
        return [np.zeros(1, np.uint32).tobytes(), b""]
    _, offset_buffer, data = array.buffers()
    offsets = np.frombuffer(
        offset_buffer, np.int32, len(array) + 1, 4 * array.offset
    ).astype(np.int64)
    payload = b"" if data is None else data.to_pybytes()[offsets[0] : offsets[-1]]
    return [(offsets - offsets[0]).astype(np.uint32).tobytes(), payload]


def _dictionary(array: pa.Array) -> tuple[np.ndarray, pa.Array]:
    """uint16 codes in order of first use, and the distinct values."""
    encoded = pc.dictionary_encode(array)
    if len(encoded.dictionary) > 0xFFFF:
        raise FormatError("a dictionary column holds over 65,535 values")
    codes = encoded.indices.fill_null(0).to_numpy().astype(np.uint16)
    return codes, encoded.dictionary


def _offsets(array: pa.Array) -> np.ndarray:
    """The uint32 item offsets of a list array, from 0. A null row has none."""
    lengths = pc.list_value_length(array).fill_null(0).to_numpy()
    return np.r_[0, np.cumsum(lengths)].astype(np.uint32)


def _buffers(column: Column, rows: int) -> tuple[int, list[bytes]]:
    """The flags and buffers of one column."""
    if column.kind == "bits":
        values = np.asarray(column.values, bool)
        return 0, [np.packbits(values, bitorder="little").tobytes()]
    array = column.values
    if isinstance(array, pa.ChunkedArray):
        array = array.combine_chunks()
    if len(array) != rows:
        raise FormatError(f"{column.name}: {len(array)} values for {rows} rows")
    validity = _validity(array)
    flags = HAS_VALIDITY if validity is not None else 0
    out = [validity] if validity is not None else []
    kind = column.kind
    if kind in NUMPY:
        if kind == "id":
            ints = array.fill_null(0).to_numpy()
            if ints.size and (ints.min() < 0 or ints.max() > MAX_ID):
                raise FormatError(f"{column.name}: an ID outside 0..2^53")
            data = ints.astype(np.float64)
        elif pa.types.is_floating(array.type):
            data = array.fill_null(np.nan).to_numpy(zero_copy_only=False)
        elif kind == "bool":
            data = array.fill_null(False).to_numpy(zero_copy_only=False)
        else:
            data = array.fill_null(0).to_numpy(zero_copy_only=False)
        out.append(np.ascontiguousarray(data, NUMPY[kind]).tobytes())
    elif kind == "string":
        out += _strings(array)
    elif kind == "dict":
        codes, values = _dictionary(array)
        out += [codes.tobytes(), *_strings(values)]
    elif kind == "float32_list":
        values = pc.list_flatten(array).to_numpy(zero_copy_only=False)
        out += [
            _offsets(array).tobytes(),
            np.ascontiguousarray(values, np.float32).tobytes(),
        ]
    elif kind == "list":
        out.append(_offsets(array).tobytes())
    elif kind == "cross_ids":
        offsets = array.offsets.to_numpy().astype(np.int64)
        items = array.values.slice(offsets[0], offsets[-1] - offsets[0])
        pairs = pc.binary_join_element_wise(
            items.field("catalogue"), items.field("release"), "\0"
        )
        codes, values = _dictionary(pairs)
        split = pc.split_pattern(values, "\0")
        flat = pc.list_flatten(split)
        out += [
            (offsets - offsets[0]).astype(np.uint32).tobytes(),
            codes.tobytes(),
            *_strings(items.field("catalogue_id")),
            *_strings(flat),
        ]
    else:
        raise FormatError(f"{column.name}: unknown type {kind}")
    return flags, out


def _rows_of(name: str, rows: int, items_of: Mapping[str, int]) -> int:
    """The row count of a column: the file's, or the items of its list."""
    parent = name.rpartition(".")[0]
    if not parent:
        return rows
    if parent not in items_of:
        raise FormatError(f"{name}: no list column {parent} before it")
    return items_of[parent]


def _pad(size: int) -> int:
    return -size % 8


def encode(
    kind: int,
    rows: int,
    columns: list[Column],
    info: bytes = b"",
    token: bytes = ZERO_TOKEN,
) -> bytes:
    """The payload of one file."""
    if len(info) % 8:
        raise FormatError("the info block must be a multiple of 8 bytes")
    # The row count of each list column's items.
    items_of: dict[str, int] = {}
    encoded = []
    for column in columns:
        flags, bufs = _buffers(column, _rows_of(column.name, rows, items_of))
        if column.kind == "list":
            items_of[column.name] = int(_offsets(column.values)[-1])
        encoded.append((column, flags, bufs))
    names = [column.name.encode() for column in columns]
    directory = sum(
        4 + len(name) + 8 * len(bufs) for name, (_, _, bufs) in zip(names, encoded)
    )
    at = HEADER.size + len(info) + directory
    at += _pad(at)
    places: list[list[tuple[int, int]]] = []
    for _, _, bufs in encoded:
        place = []
        for buf in bufs:
            place.append((at, len(buf)))
            at += len(buf) + _pad(len(buf))
        places.append(place)

    out = bytearray(
        HEADER.pack(MAGIC, VERSION, kind, 0, token, rows, len(columns), len(info))
    )
    out += info
    for name, (column, flags, bufs), place in zip(names, encoded, places):
        out += struct.pack("<BBBB", TYPES[column.kind], flags, len(bufs), len(name))
        out += name
        for offset, length in place:
            out += struct.pack("<II", offset, length)
    out += b"\0" * _pad(len(out))
    for _, _, bufs in encoded:
        for buf in bufs:
            out += buf
            out += b"\0" * _pad(len(buf))
    return bytes(out)


def volume_payload(
    column: Column, size: tuple[int, int, int], index: int, tier: str
) -> bytes:
    """The payload of one volume file: a single column in the order of `texImage3D`."""
    info = VOLUME_INFO.pack(*size, index, TIER_CODES[tier])
    return encode(KIND_VOLUME, len(column.values), [column], info)


def json_payload(content: dict) -> bytes:
    """The bytes of a JSON file of the export, which its token hashes."""
    return (
        json.dumps(content, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode()


def gzip_payload(payload: bytes, level: int = LEVEL) -> bytes:
    """Gzip with the 32-byte header in a stored block of its own."""
    deflate = zlib.compressobj(level, zlib.DEFLATED, -15, 9)
    body = deflate.compress(payload[HEADER.size :]) + deflate.flush()
    trailer = struct.pack("<II", zlib.crc32(payload), len(payload) & 0xFFFFFFFF)
    return GZIP_HEADER + STORED_BLOCK + payload[: HEADER.size] + body + trailer


@dataclass(frozen=True)
class Written:
    """A file written with a zero token."""

    path: str
    digest: bytes
    rows: int
    size: int
    # CRC-32 and length of the zero-token payload, to write the token in. A file
    # that takes no patch, such as a JSON file, leaves them 0.
    crc: int = 0
    length: int = 0


def write(root: Path, path: str, payload: bytes) -> Written:
    """Write `payload` at `root / path` and return its hash for the token."""
    if payload[TOKEN_AT : TOKEN_AT + TOKEN_SIZE] != ZERO_TOKEN:
        raise FormatError(f"{path}: a payload is written with a zero token")
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    data = gzip_payload(payload)
    target.write_bytes(data)
    rows = HEADER.unpack_from(payload)[5]
    return Written(
        path,
        hashlib.sha256(payload).digest(),
        rows,
        len(data),
        zlib.crc32(payload),
        len(payload),
    )


def token_of(files: list[Written]) -> str:
    """16 hex digits over the paths and payload hashes of a tree or table."""
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda f: f.path):
        digest.update(item.path.encode() + b"\0" + item.digest)
    return digest.hexdigest()[:TOKEN_SIZE]


def _crc_with(item: Written, token: bytes) -> bytes:
    """The gzip CRC of `item` with `token` in its payload.

    CRC-32 is affine, so it is the zero-token CRC that `write` kept xor the
    CRC of the change xor the CRC of zeros of the same length.
    """
    tail = bytes(item.length - TOKEN_AT - TOKEN_SIZE)
    change = zlib.crc32(tail, zlib.crc32(bytes(TOKEN_AT) + token))
    zeros = zlib.crc32(tail, zlib.crc32(bytes(TOKEN_AT + TOKEN_SIZE)))
    return struct.pack("<I", item.crc ^ change ^ zeros)


def patch_token(root: Path, item: Written, token: str) -> None:
    """Write `token` into the file `item` under `root`, which is never read: a
    read-write open over NFS reads the whole file back."""
    new = token.encode()
    handle = os.open(root / item.path, os.O_WRONLY)
    try:
        os.pwrite(handle, new, TOKEN_IN_FILE)
        os.pwrite(handle, _crc_with(item, new), item.size - 8)
    finally:
        os.close(handle)


def place(pending: Path, root: Path, item: Written, token: str) -> None:
    """Write the file `item` of `pending` to `root` with `token` in it. The
    directory it goes in must exist.

    A file patched in place on the NAS costs a read of its cold ZFS records
    there, so the files wait on local disk until their token is known.
    """
    data = bytearray((pending / item.path).read_bytes())
    new = token.encode()
    data[TOKEN_IN_FILE : TOKEN_IN_FILE + TOKEN_SIZE] = new
    data[-8:-4] = _crc_with(item, new)
    (root / item.path).write_bytes(data)


# Reading


@dataclass
class Container:
    kind: int
    token: str
    rows: int
    info: bytes
    columns: dict[str, tuple[str, pa.Array]]

    def column(self, name: str) -> pa.Array:
        return self.columns[name][1]

    def numpy(self, name: str) -> np.ndarray:
        """A column without nulls as numpy, or with NaN for null floats."""
        return np.asarray(self.column(name).to_numpy(zero_copy_only=False))

    def table(self) -> pa.Table:
        return pa.table({name: values for name, (_, values) in self.columns.items()})


def _view(data: bytes, place: tuple[int, int], dtype) -> np.ndarray:
    offset, length = place
    return np.frombuffer(data, dtype, length // np.dtype(dtype).itemsize, offset)


def _string_array(
    data: bytes,
    offsets: tuple[int, int],
    values: tuple[int, int],
    n: int,
    validity: pa.Buffer | None,
) -> pa.Array:
    offs = _view(data, offsets, np.uint32).astype(np.int32)
    raw = data[values[0] : values[0] + values[1]]
    return pa.StringArray.from_buffers(
        n, pa.py_buffer(offs.tobytes()), pa.py_buffer(raw), validity
    )


def _decode(
    data: bytes, kind: str, flags: int, places: list[tuple[int, int]], n: int
) -> pa.Array:
    if kind == "bits":
        bits = _view(data, places[0], np.uint8)
        return pa.array(np.unpackbits(bits, bitorder="little")[:n].astype(bool))
    validity = None
    mask = None
    if flags & HAS_VALIDITY:
        offset, length = places[0]
        validity = pa.py_buffer(data[offset : offset + length])
        bits = np.unpackbits(_view(data, places[0], np.uint8), bitorder="little")[:n]
        mask = bits == 0
        places = places[1:]
    if kind in NUMPY:
        values = _view(data, places[0], NUMPY[kind])
        if kind == "id":
            values = values.astype(np.int64)
        elif kind == "bool":
            values = values.astype(bool)
        return pa.array(values, ARROW[kind], mask=mask)
    if kind == "string":
        return _string_array(data, places[0], places[1], n, validity)
    if kind == "dict":
        codes = _view(data, places[0], np.uint16)
        values = _string_array(
            data,
            places[1],
            places[2],
            int(len(_view(data, places[1], np.uint32)) - 1),
            None,
        )
        return values.take(pa.array(codes.astype(np.int32), mask=mask))
    if kind == "float32_list":
        offsets = _view(data, places[0], np.uint32).astype(np.int32)
        values = pa.array(_view(data, places[1], np.float32), pa.float32())
        return pa.ListArray.from_arrays(
            pa.array(offsets), values, mask=None if mask is None else pa.array(mask)
        )
    if kind == "list":
        # The items come from the item columns, in `_nest`.
        offsets = _view(data, places[0], np.uint32).astype(np.int32)
        return pa.ListArray.from_arrays(
            pa.array(offsets),
            pa.nulls(int(offsets[-1])),
            mask=None if mask is None else pa.array(mask),
        )
    if kind == "cross_ids":
        list_offsets = _view(data, places[0], np.uint32).astype(np.int32)
        codes = _view(data, places[1], np.uint16).astype(np.int32)
        m = len(codes)
        ids = _string_array(data, places[2], places[3], m, None)
        k2 = len(_view(data, places[4], np.uint32)) - 1
        pairs = _string_array(data, places[4], places[5], k2, None)
        catalogue = pairs.take(pa.array(2 * codes))
        release = pairs.take(pa.array(2 * codes + 1))
        items = pa.StructArray.from_arrays(
            [catalogue, release, ids], fields=list(CROSS_ID)
        )
        return pa.ListArray.from_arrays(
            pa.array(list_offsets),
            items,
            type=pa.list_(CROSS_ID),
            mask=None if mask is None else pa.array(mask),
        )
    raise FormatError(f"unknown type {kind}")


def decode(payload: bytes) -> Container:
    magic, version, kind, _, token, rows, count, info_size = HEADER.unpack_from(payload)
    if magic != MAGIC:
        raise FormatError("not an extrasolar file")
    if version != VERSION:
        raise FormatError(f"format version {version}, this code reads {VERSION}")
    at = HEADER.size
    info = payload[at : at + info_size]
    at += info_size
    entries: list[tuple[str, str, pa.Array]] = []
    items_of: dict[str, int] = {}
    for _ in range(count):
        code, flags, nbuf, name_size = struct.unpack_from("<BBBB", payload, at)
        at += 4
        name = payload[at : at + name_size].decode()
        at += name_size
        places = [struct.unpack_from("<II", payload, at + 8 * i) for i in range(nbuf)]
        at += 8 * nbuf
        type_name = TYPE_NAMES[code]
        values = _decode(
            payload, type_name, flags, places, _rows_of(name, rows, items_of)
        )
        if type_name == "list":
            items_of[name] = len(values.values)
        entries.append((name, type_name, values))
    return Container(kind, token.decode(), rows, info, _nest(entries))


def _nest(entries: list[tuple[str, str, pa.Array]]) -> dict[str, tuple[str, pa.Array]]:
    """The columns with the item columns folded into their lists, deepest
    first."""
    columns = {name: (kind, values) for name, kind, values in entries}
    for name, kind, _ in reversed(entries):
        if kind != "list":
            continue
        prefix = f"{name}."
        children = [
            other
            for other in columns
            if other.startswith(prefix) and "." not in other[len(prefix) :]
        ]
        if not children:
            raise FormatError(f"{name}: a list column without item columns")
        if children == [prefix + LIST_ITEM]:
            values = columns.pop(children[0])[1]
        else:
            values = pa.StructArray.from_arrays(
                [columns.pop(child)[1] for child in children],
                names=[child[len(prefix) :] for child in children],
            )
        lists = columns[name][1]
        columns[name] = (
            kind,
            pa.ListArray.from_arrays(lists.offsets, values, mask=lists.is_null()),
        )
    return columns


def read(path: Path) -> Container:
    return decode(gzip.decompress(path.read_bytes()))
