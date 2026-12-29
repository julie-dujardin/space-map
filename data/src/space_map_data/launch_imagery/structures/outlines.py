"""The mapped buildings, parts of buildings and works, from Overture Maps."""

import io
import math
import re
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import shapely
from shapely.affinity import scale, translate

from ..grid import DEGREE_M, Box
from .fetch import fetched

KINDS = ("building", "building_part", "infrastructure")

# Only the releases of the last two months are there.
_RELEASES = (
    "https://overturemaps-us-west-2.s3.amazonaws.com/"
    "?list-type=2&prefix=release/&delimiter=/"
)


# What a source gives where it does not give the whole row.
_HEIGHT = "/properties/height"
# Half the metres across of the least roof beside a dome.
_THIN_M = 1


def fetch(client: httpx.Client, box: Box) -> dict[str, bytes]:
    """For each kind, a parquet file of all that touches ``box`` in the newest
    release, which its metadata name."""
    listing = fetched(client, _RELEASES).decode()
    release = max(
        re.findall(r"<Prefix>release/([^/<]+)/</Prefix>", listing),
        key=lambda name: [int(part) for part in re.split(r"[-.]", name)],
    )
    url = f"https://stac.overturemaps.org/{release}/collections.parquet"
    index = pq.read_table(pa.BufferReader(fetched(client, url))).to_pylist()
    out = {}
    for kind in KINDS:
        files = [part for part in index if part["collection"] == kind]
        near = [part for part in files if _touches(box, **part["bbox"])]
        # Of a kind with none there, one file gives the columns.
        parts = [
            _rows(client, part["assets"]["aws"], box) for part in near or files[:1]
        ]
        table = pa.concat_tables(parts).sort_by("id")
        table = table.replace_schema_metadata(
            {**(table.schema.metadata or {}), "release": release}
        )
        sink = io.BytesIO()
        pq.write_table(table, sink)
        out[kind] = sink.getvalue()
    return out


def read(path: Path) -> list[dict]:
    """The rows of a file, with their ``geometry`` in shapely, in degrees."""
    rows = pq.read_table(path).to_pylist()
    shapes = shapely.from_wkb([row["geometry"] for row in rows])
    return [row | {"geometry": shape} for row, shape in zip(rows, shapes, strict=True)]


def moved(row: dict, east: float, north: float, across: float = 0) -> dict:
    """``row`` with its outline some metres away, or a circle ``across`` metres wide
    there, which is `domed`."""
    shape = row["geometry"]
    shrink = math.cos(math.radians(shape.centroid.y))
    if across:
        circle = shape.centroid.buffer(across / DEGREE_M / 2, quad_segs=12)
        row, shape = row | {"domed": True}, scale(circle, 1 / shrink)
    east, north = east / shrink / DEGREE_M, north / DEGREE_M
    return row | {"geometry": translate(shape, east, north)}


def domed(row: dict) -> bool:
    """Whether a dome is on all of its outline, though the lidar has it roughly."""
    return row.get("domed", False)


def beside(row: dict, dome: dict) -> dict:
    """What the outline of ``row`` has past its ``dome``, as a building. The map can
    have the dome too small, which leaves slivers."""
    rest = row["geometry"].difference(dome["geometry"])
    thin = _THIN_M / DEGREE_M
    rest = rest.buffer(-thin).buffer(thin).intersection(rest)
    return row | {
        "id": f"{row['id']} beside",
        "geometry": rest,
        "names": None,
        "sources": [],
    }


def around(row: dict, dome: dict, unit_m: float) -> dict:
    """``row`` with a hole for the ``dome``, without the slivers past its rim. A unit
    of the shapes is ``unit_m`` metres."""
    parts = shapely.get_parts(row["geometry"].difference(dome["geometry"]))
    thick = parts[~shapely.is_empty(shapely.buffer(parts, -_THIN_M / unit_m))]
    # With nothing left, both are the roof of the dome.
    return row | {"geometry": shapely.MultiPolygon([*thick])} if len(thick) else row


def unmapped(
    name: str, height: float | None, lon: float, lat: float, across: float
) -> dict:
    """The row of a square building that the map lacks, ``across`` metres
    wide."""
    north = across / DEGREE_M / 2
    east = north / math.cos(math.radians(lat))
    return {
        "id": name,
        "geometry": shapely.box(lon - east, lat - north, lon + east, lat + north),
        "names": {"primary": name},
        "class": None,
        "height": height,
        "num_floors": None,
        "is_underground": False,
        "sources": [],
    }


def measured(row: dict) -> datetime | None:
    """When a person gave a row its height, or None for a machine."""
    own = [part for part in row["sources"] if part["property"] == _HEIGHT]
    times = [part["update_time"] for part in own or row["sources"]]
    return max(map(datetime.fromisoformat, filter(None, times)), default=None)


def _touches(box: Box, xmin: float, ymin: float, xmax: float, ymax: float) -> bool:
    west, south, east, north = box.edges
    return xmin < east and xmax > west and ymin < north and ymax > south


def _rows(client: httpx.Client, asset: dict, box: Box) -> pa.Table:
    """The rows of a file of some hundred MB that touch ``box``. Arrow can
    hang on exit after its threads read a Python file, so it gets a true one
    with only the bytes it needs."""
    url, size = asset["href"], asset["file:size"]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "part.parquet"
        with path.open("wb") as file:
            file.truncate(size)

            def fill(start: int, end: int) -> bytes:
                values = fetched(client, url, (start, end))
                file.seek(start)
                file.write(values)
                file.flush()
                return values

            # The length of the footer, before the last four bytes.
            tail = fill(size - 8, size)
            fill(size - 8 - int.from_bytes(tail[:4], "little"), size - 8)
            with pq.ParquetFile(path) as part:
                groups = [
                    number
                    for number in range(part.num_row_groups)
                    if _touches(box, **_reach(part.metadata.row_group(number)))
                ]
                for number in groups:
                    fill(*_span(part.metadata.row_group(number)))
                table = part.read_row_groups(groups)
    keep = [_touches(box, **bounds) for bounds in table["bbox"].to_pylist()]
    return table.filter(pa.array(keep, pa.bool_()))


def _columns(group: pq.RowGroupMetaData) -> list[pq.ColumnChunkMetaData]:
    return [group.column(number) for number in range(group.num_columns)]


def _reach(group: pq.RowGroupMetaData) -> dict[str, float]:
    """The box around the rows of a group, from its statistics."""
    of = {column.path_in_schema: column.statistics for column in _columns(group)}
    return {
        side: getattr(of[f"bbox.{side}"], side[1:])
        for side in ("xmin", "ymin", "xmax", "ymax")
    }


def _span(group: pq.RowGroupMetaData) -> tuple[int, int]:
    spans = [
        (start, start + column.total_compressed_size)
        for column in _columns(group)
        for start in (column.dictionary_page_offset or column.data_page_offset,)
    ]
    return min(start for start, _ in spans), max(end for _, end in spans)
