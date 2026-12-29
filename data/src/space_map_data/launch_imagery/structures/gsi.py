"""The buildings of the vector map of the Geospatial Information Authority of
Japan, which has many that Overture lacks.

Only its vector tiles are free to use so: a map made from its survey, which has
the same outlines, needs an application under the Survey Act.
"""

import json
import logging
import math
import time
from collections.abc import Iterator
from typing import Any

import httpx
import shapely

from space_map_data.download.downloader import DownloadError

from ..grid import Box
from .fetch import fetched

log = logging.getLogger(__name__)

SOURCE = "https://github.com/gsi-cyberjapan/gsimaps-vector-experiment"
_TILES = "https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap"
_ZOOM, _EXTENT = 16, 4096
# Seconds between two tiles.
_PACE = 0.3
# Its code for a solid building of three floors, or as high. Then those for what
# has no walls: many of them are gone from the photo.
_SOLID, _FLOORS = 3102, 3
_OPEN = 3111, 3112
# The share of a building that another map has from which both have the same one:
# neighbours can touch.
_SAME = 0.2
# Degrees that close the cut between two tiles.
_CUT_DEG = 2e-7


def fetch(client: httpx.Client, box: Box) -> bytes:
    """The buildings that touch ``box``, as GeoJSON, with the ``code`` of each."""
    west, south, east, north = box.bounds
    (x0, y0), (x1, y1) = _tile(west, north), _tile(east, south)
    pieces: dict[int, list[shapely.Polygon]] = {}
    for y in range(int(y0), int(y1) + 1):
        for x in range(int(x0), int(x1) + 1):
            time.sleep(_PACE)
            try:
                content = fetched(client, f"{_TILES}/{_ZOOM}/{x}/{y}.pbf")
            except httpx.HTTPStatusError as error:
                # The open sea has none.
                if error.response.status_code != httpx.codes.NOT_FOUND:
                    raise
                continue
            for code, shape in buildings(content, x, y):
                pieces.setdefault(code, []).append(shape)
    if not pieces:
        raise DownloadError(f"{_TILES} has no building on {box}")
    features = [
        {
            "type": "Feature",
            "geometry": json.loads(shapely.to_geojson(shape)),
            "properties": {"code": code},
        }
        for code, shapes in sorted(pieces.items())
        for shape in _joined(shapes)
    ]
    log.info("%d buildings of the GSI", len(features))
    return json.dumps({"type": "FeatureCollection", "features": features}).encode()


def read(content: bytes) -> list[dict]:
    """The rows of `fetch` with walls, as Overture has them."""
    return [
        {
            "id": "gsi-{:.6f}-{:.6f}".format(*shape.centroid.coords[0]),
            "geometry": shape,
            "names": None,
            "class": None,
            "height": None,
            "num_floors": (
                _FLOORS if feature["properties"]["code"] == _SOLID else None
            ),
            "is_underground": False,
            "sources": [],
        }
        for feature in json.loads(content)["features"]
        if feature["properties"]["code"] not in _OPEN
        for shape in (shapely.geometry.shape(feature["geometry"]),)
    ]


def merged(rows: list[dict], own: list[dict]) -> list[dict]:
    """``rows`` with the floors that ``own`` knows, then those of ``own`` where
    ``rows`` have none."""
    tree = shapely.STRtree([row["geometry"] for row in own])
    out = []
    for row in rows:
        shape = row["geometry"]
        touched = tree.query(shape, predicate="intersects").tolist()
        floors = [
            own[number]["num_floors"]
            for number in touched
            if own[number]["num_floors"]
            and own[number]["geometry"].intersection(shape).area > shape.area / 2
        ]
        if floors and not row["num_floors"]:
            row = row | {"num_floors": max(floors)}
        out.append(row)
    mapped = shapely.STRtree([row["geometry"] for row in rows])
    for row in own:
        shape = row["geometry"]
        # The union of a whole city would take hours.
        near = mapped.geometries.take(mapped.query(shape, predicate="intersects"))
        if shape.intersection(shapely.union_all(near)).area < _SAME * shape.area:
            out.append(row)
    return out


def _tile(lon: float, lat: float) -> tuple[float, float]:
    """Columns and rows of tiles from the corner of the web map."""
    up = math.asinh(math.tan(math.radians(lat))) / math.pi
    return (lon + 180) / 360 * (1 << _ZOOM), (1 - up) / 2 * (1 << _ZOOM)


def _place(x: float, y: float) -> tuple[float, float]:
    side = 1 << _ZOOM
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / side))))
    return x / side * 360 - 180, lat


def _joined(shapes: list[shapely.Polygon]) -> list[shapely.Polygon]:
    """The shapes that tiles cut, whole again."""
    wide = shapely.buffer(shapes, _CUT_DEG, join_style="mitre")
    # One by one: all at once takes most of an hour in a city.
    parts = shapely.get_parts(shapely.union_all(wide))
    whole = shapely.buffer(parts, -_CUT_DEG, join_style="mitre")
    return [part for part in shapely.get_parts(whole).tolist() if part.area]


def buildings(tile: bytes, x: int, y: int) -> Iterator[tuple[int, shapely.Polygon]]:
    """The code and the outline of each building on a vector tile."""
    for layer in (value for field, value in _fields(tile) if field == 3):
        parts = list(_fields(layer))
        if dict(parts)[1] != b"building":
            continue
        extent = dict(parts).get(5, _EXTENT)
        keys = [value.decode() for field, value in parts if field == 3]
        values = [next(_fields(value))[1] for field, value in parts if field == 4]
        for feature in (dict(_fields(value)) for field, value in parts if field == 2):
            tags = _numbers(feature.get(2, b""))
            said = {
                keys[key]: values[value]
                for key, value in zip(tags[::2], tags[1::2], strict=True)
            }
            for ring in _rings(_numbers(feature[4])):
                places = [_place(x + a / extent, y + b / extent) for a, b in ring]
                shape = shapely.Polygon(places) if len(places) > 2 else None
                if shape and shape.is_valid:
                    yield int(said["ftCode"]), shape


def _varint(content: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = content[at]
        at += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, at


def _numbers(content: bytes) -> list[int]:
    out, at = [], 0
    while at < len(content):
        value, at = _varint(content, at)
        out.append(value)
    return out


def _fields(content: bytes) -> Iterator[tuple[int, Any]]:
    """The number and the value of each field of a protocol buffer."""
    at = 0
    while at < len(content):
        key, at = _varint(content, at)
        if key & 7 == 0:
            value, at = _varint(content, at)
        else:
            size, at = (
                _varint(content, at) if key & 7 == 2 else (8 if key & 7 == 1 else 4, at)
            )
            value, at = content[at : at + size], at + size
        yield key >> 3, value


def _rings(commands: list[int]) -> list[list[tuple[int, int]]]:
    """The outer and inner rings of a shape: a move, lines, and a close each."""
    rings, ring, x, y, at = [], [], 0, 0, 0
    while at < len(commands):
        kind, count = commands[at] & 7, commands[at] >> 3
        at += 1
        if kind == 7:
            rings.append(ring)
            ring = []
            continue
        for east, south in zip(
            commands[at : at + 2 * count : 2],
            commands[at + 1 : at + 2 * count : 2],
            strict=True,
        ):
            x += east >> 1 ^ -(east & 1)
            y += south >> 1 ^ -(south & 1)
            ring.append((x, y))
        at += 2 * count
    return rings
