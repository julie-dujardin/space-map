"""The mesh tiles of what stands on a site, on the grid of its photo tiles.

A tile has all that its children have, with less detail: fewer things, smaller
pictures and a coarser surface of the trees. One that already has every detail
of its ground has no children. On disk::

    site.json
        ``lat`` and ``lon`` of the origin, the coarsest level ``top``, by level
        the ``error`` in metres that a renderer goes on by, and by
        ``{level}/{x}/{y}`` the ``triangles``, the ``box`` and the ``bytes`` of each tile
    <level>/<x>/<y>.glb
        metres east, up and south of the origin; none for a tile that only has
        others under it
"""

import hashlib
import json
import logging
import math
import shutil
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from space_map_data.export.sidecar_io import write_atomic

from ..grid import TILE
from . import pack
from .buildings import Buildings
from .config import Model
from .glb import Mesh, write
from .shapes import Draped, Painted, Thing
from .survey import Survey
from .terrain import Terrain
from .trees import Trees

log = logging.getLogger(__name__)

# A level, a column and a row.
Tile = tuple[int, int, int]


@dataclass(frozen=True)
class _Level:
    # Metres that a renderer compares with a pixel, to go to the next level.
    error: float
    # A thing is on it from this height or this area on.
    height: float = 0
    area: float = 0
    # The size of its pictures of walls.
    pictures: float = 1
    trees: bool = True

    def has(self, thing: Thing) -> bool:
        return thing.height > self.height or thing.area > self.area

    def whole(self, thing: Thing) -> bool:
        """Whether it has ``thing`` as the finest level does."""
        plain = not any(part.picture for part in thing.painted)
        return self.has(thing) and (self.pictures == 1 or plain)


_LEVELS = {
    13: _Level(8, height=25, area=2500, pictures=0.25, trees=False),
    14: _Level(3.5, height=10, area=300, pictures=0.5),
    15: _Level(1.5),
    16: _Level(0),
}
# The side of the white corner of a sheet, for what has no picture, and the
# space around its pictures.
_WHITE_PX, _GAP_PX = 4, 2


def cut(survey: Survey, out: Path) -> dict:
    """Write the tiles of a site to ``out``, and return their ``version``, their
    number and their size. The photo must be on the map, in its colours."""
    if not (out / "site.json").exists():
        _write(survey, out)
    files = sorted(path for path in out.rglob("*") if path.is_file())
    digest = hashlib.sha256()
    for path in files:
        content = path.read_bytes()
        digest.update(f"{path.relative_to(out)} {len(content)} ".encode() + content)
    return {
        "version": digest.hexdigest()[:10],
        "tiles": sum(path.suffix == ".glb" for path in files),
        "size_bytes": sum(path.stat().st_size for path in files),
    }


def _write(survey: Survey, out: Path) -> None:
    terrain = Terrain(survey.structures.mapped, survey.on_map)
    raw = survey.store.folder / "structures"
    for folder in (raw, out):
        shutil.rmtree(folder, ignore_errors=True)
    things = Buildings(survey, terrain).things()
    trees = Trees(survey, terrain)
    surfaces = {
        (level, *tile): surface
        for level, rule in _LEVELS.items()
        if rule.trees
        for tile, surface in trees.tiles(level)
    }
    models = [_placed(model, survey, terrain) for model in survey.structures.models]
    placed = [tuple(model["tile"]) for model in models]
    for tile, standing in standing_on(things, surfaces, placed).items():
        level, x, y = tile
        write(
            raw / str(level) / str(x) / f"{y}.glb",
            _meshes(level, (x, y), surfaces.get(tile), standing),
        )
    tiles = with_parents(pack.pack(raw, out, models))
    lon, lat = terrain.origin
    site = {
        "lat": lat,
        "lon": lon,
        "top": min(_LEVELS),
        "error": {str(level): rule.error for level, rule in _LEVELS.items()},
        "tiles": tiles,
    }
    content = json.dumps(site, separators=(",", ":")).encode()
    write_atomic(out / "site.json", content)
    for level in _LEVELS:
        own = [
            tile
            for name, tile in tiles.items()
            if name.startswith(f"{level}/") and tile["triangles"]
        ]
        log.info(
            "structures at level %d: %d tiles, %d triangles, %.1f MB",
            level,
            len(own),
            sum(tile["triangles"] for tile in own),
            sum(tile["bytes"] for tile in own) / 1e6,
        )


def standing_on(
    things: list[Thing], grown: Collection[Tile], placed: Collection[Tile]
) -> dict[Tile, list[Thing]]:
    """The things on each tile to write: every one that has things or is of
    ``grown``, but none under a tile that already has all as the finest level
    does. The trees of the tiles ``grown`` and the models on those ``placed``
    differ at every level."""
    differ = {
        (above, x >> level - above, y >> level - above)
        for level, x, y in (*grown, *placed)
        for above in range(min(_LEVELS), level + 1)
    }
    out, whole = {}, set()
    for level, rule in sorted(_LEVELS.items()):
        there = defaultdict(list)
        for thing in things:
            there[level, *tile_of(level, *thing.place)].append(thing)
        for tile in there.keys() | {tile for tile in grown if tile[0] == level}:
            _, x, y = tile
            if (level - 1, x >> 1, y >> 1) in whole:
                whole.add(tile)
                continue
            found = [thing for thing in there[tile] if rule.has(thing)]
            if found or tile in grown:
                out[tile] = found
            if tile not in differ and all(map(rule.whole, there[tile])):
                whole.add(tile)
    return out


def tile_of(level: int, lon: float, lat: float) -> tuple[int, int]:
    x, y = _on_grid(level, np.array(lon), np.array(lat))
    return int(x), int(y)


def _on_grid(level: int, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Columns and rows of tiles from the corner of the map."""
    return np.stack([(lon + 180) / 180, (90 - lat) / 180]) * 2**level


def photo_places(
    level: int, tile: tuple[int, int], lon: np.ndarray, lat: np.ndarray
) -> np.ndarray:
    """Where the photo shows a place, in tiles from the corner of ``tile``: from
    -1 to 2, packed in 0 to 1."""
    places = (_on_grid(level, lon, lat).T - tile + 1) / 3
    if places.min() < 0 or places.max() > 1:
        raise ValueError(f"tile {level}/{tile[0]}/{tile[1]} reaches past its neighbour")
    return places


def with_parents(tiles: dict[str, dict]) -> dict[str, dict]:
    """``tiles`` with every tile above them, whose boxes hold those under it."""
    out = {name: dict(tile) for name, tile in tiles.items()}
    top = min(_LEVELS)
    for level in range(max(_LEVELS), top, -1):
        for name, tile in list(out.items()):
            own, x, y = map(int, name.split("/"))
            if own != level:
                continue
            above = out.setdefault(
                f"{level - 1}/{x >> 1}/{y >> 1}",
                {"triangles": 0, "box": tile["box"], "bytes": 0},
            )
            above["box"] = [
                *map(min, above["box"][:3], tile["box"][:3]),
                *map(max, above["box"][3:], tile["box"][3:]),
            ]
    # Outwards, so that a box holds its tile.
    for tile in out.values():
        tile["box"] = [
            *(math.floor(value * 10) / 10 for value in tile["box"][:3]),
            *(math.ceil(value * 10) / 10 for value in tile["box"][3:]),
        ]
    return dict(sorted(out.items()))


def _placed(model: Model, survey: Survey, terrain: Terrain) -> dict:
    """A model for ``pack``."""
    spot = terrain.plane(np.array(model.lon), np.array(model.lat))
    angle = math.radians(model.heading)
    east, north = math.sin(angle), math.cos(angle)
    matrix = np.eye(4)
    matrix[:3, 0] = np.array((east, 0, -north)) * model.scale
    matrix[:3, 1] = np.array((0, 1, 0)) * model.scale
    matrix[:3, 2] = np.array((north, 0, east)) * model.scale
    matrix[:3, 3] = terrain.placed(spot, model.height)
    finest = max(_LEVELS)
    lon, lat = terrain.shown(spot)
    return {
        "path": str(survey.sources.structures.model(model)),
        "tile": [finest, *tile_of(finest, float(lon), float(lat))],
        "matrix": matrix.T.ravel().tolist(),
    }


def _meshes(
    level: int, tile: tuple[int, int], trees: Draped | None, things: list[Thing]
) -> list[Mesh]:
    roofs = [part for thing in things for part in thing.draped]
    painted = [part for thing in things for part in thing.painted]
    out = [
        _draped(name, level, tile, parts)
        for name, parts in (("trees", [trees] if trees else []), ("photo", roofs))
        if parts
    ]
    if painted:
        out.append(_painted(painted, _LEVELS[level].pictures))
    return out


def _draped(name: str, level: int, tile: tuple[int, int], parts: list[Draped]) -> Mesh:
    lon, lat = (
        np.concatenate([getattr(p, at) for p in parts]) for at in ("lon", "lat")
    )
    return Mesh(
        name,
        {
            "POSITION": np.concatenate([part.points for part in parts]),
            "NORMAL": np.concatenate([part.normals for part in parts]),
            "TEXCOORD_0": photo_places(level, tile, lon, lat),
        },
        _joined(parts),
    )


def _joined(parts: list[Draped] | list[Painted]) -> np.ndarray:
    """The triangles of ``parts`` as one mesh."""
    starts = np.cumsum([0, *(len(part.points) for part in parts)])
    return np.concatenate(
        [part.triangles + start for part, start in zip(parts, starts, strict=False)]
    )


def _painted(parts: list[Painted], scale: float) -> Mesh:
    pictures = {
        number: part.picture.resize(
            [max(2, round(side * scale)) for side in part.picture.size],
            Image.Resampling.LANCZOS,
        )
        for number, part in enumerate(parts)
        if part.picture
    }
    attributes = {
        "POSITION": np.concatenate([part.points for part in parts]),
        "NORMAL": np.concatenate([part.normals for part in parts]),
        "COLOR_0": np.concatenate(
            [np.broadcast_to(part.colour, part.points.shape) for part in parts]
        ),
    }
    sheet = None
    if pictures:
        sheet, corners = _sheet(pictures)
        spots = []
        for number, part in enumerate(parts):
            if number in pictures:
                # From the middle of its first pixel to that of its last.
                size = np.array(pictures[number].size) - 1
                place = np.add(corners[number], 0.5) + part.spots * size
            else:
                place = np.full((len(part.points), 2), _WHITE_PX / 2)
            spots.append(place / sheet.width)
        attributes["TEXCOORD_0"] = np.concatenate(spots)
    return Mesh("walls", attributes, _joined(parts), sheet)


def _sheet(
    pictures: dict[int, Image.Image],
) -> tuple[Image.Image, dict[int, tuple[int, int]]]:
    """All pictures on one square, and the corner of each."""
    order = sorted(pictures.items(), key=lambda item: -item[1].height)
    side = TILE // 4
    while (corners := _shelved(order, side)) is None:
        side *= 2
    sheet = Image.new("RGB", (side, side), (255, 255, 255))
    for number, corner in corners.items():
        sheet.paste(pictures[number], corner)
    return sheet, corners


def _shelved(
    order: list[tuple[int, Image.Image]], side: int
) -> dict[int, tuple[int, int]] | None:
    """The corners of pictures in rows, the highest first; None where ``side``
    is too small."""
    x, y, row = _WHITE_PX + _GAP_PX, 0, _WHITE_PX + _GAP_PX
    corners = {}
    for number, picture in order:
        if x + picture.width > side:
            x, y, row = 0, y + row, 0
        if x + picture.width > side or y + picture.height > side:
            return None
        corners[number] = (x, y)
        x += picture.width + _GAP_PX
        row = max(row, picture.height + _GAP_PX)
    return corners
