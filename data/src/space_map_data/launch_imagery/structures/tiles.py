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
import pickle
import shutil
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from space_map_data.export.sidecar_io import write_atomic

from ..grid import TILE, Box
from ..sites import BLOCK_LEVEL
from ..store import name_of
from . import pack, prints
from .buildings import Buildings
from .config import Model
from .files import Block
from .glb import Mesh, write
from .shapes import Draped, Painted, Thing
from .site import Site
from .survey import Survey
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


def cut(site: Site, out: Path) -> dict:
    """Write the tiles of a site to ``out``, and return their ``version``, their
    number and their size. The photo must be on the map, in its colours."""
    if not (out / "site.json").exists():
        _write(site, out)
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


def _write(site: Site, out: Path) -> None:
    # What a stopped run left can have half a file.
    shutil.rmtree(out, ignore_errors=True)
    folder = site.store.folder / "structures"
    folder.mkdir(exist_ok=True)
    blocks = site.surveyed | site.mapped
    todo = [
        block for block in sorted(blocks) if not _path(site, "things", block).exists()
    ]
    if todo:
        # The windows take it with the site.
        _ = site.found
        site.each(_keep, todo)
    top = min(_LEVELS)
    ways = max(_LEVELS) - top
    # A part of a building can be past the edge of its block.
    tops = {
        (x + i >> BLOCK_LEVEL - top, y + j >> BLOCK_LEVEL - top)
        for x, y in blocks
        for i in (-1, 0, 1)
        for j in (-1, 0, 1)
    }
    models = [_placed(model, site) for model in site.structures.models]
    for model in models:
        if (model["tile"][1] >> ways, model["tile"][2] >> ways) not in tops:
            raise ValueError(f"{model['path']} stands past the site")
    packed = {}
    for x, y in sorted(tops):
        done = folder / f"{top}-{x}-{y}.json"
        if not done.exists():
            own = [
                model
                for model in models
                if (model["tile"][1] >> ways, model["tile"][2] >> ways) == (x, y)
            ]
            tiles = _joined_tiles(site, (x, y), own, done.with_suffix(""))
            write_atomic(done, json.dumps(tiles).encode())
        packed |= json.loads(done.read_text())
        if done.with_suffix("").exists():
            shutil.copytree(done.with_suffix("") / "packed", out, dirs_exist_ok=True)
    tiles = with_parents(packed)
    lon, lat = site.terrain.origin
    whole = {
        "lat": lat,
        "lon": lon,
        "top": top,
        **({"cap": chart} if (chart := site.structures.mapped.chart) else {}),
        "error": {str(level): rule.error for level, rule in _LEVELS.items()},
        "tiles": tiles,
    }
    content = json.dumps(whole, separators=(",", ":")).encode()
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


def _path(site: Site, kind: str, block: Block) -> Path:
    return site.store.folder / "structures" / name_of(kind, block)


def _kept(site: Site, kind: str, block: Block) -> list:
    """The ``things`` or the ``trees`` of a block, as `_keep` left them."""
    path = _path(site, kind, block)
    return pickle.loads(path.read_bytes()) if path.exists() else []


def _keep(survey: Survey) -> None:
    """Keep the shapes of a block until its neighbours have theirs."""
    site = survey.site
    trees = []
    if survey.block in site.surveyed:
        grown = Trees(survey, site.terrain)
        trees = [
            ((level, *tile), surface)
            for level, rule in _LEVELS.items()
            if rule.trees
            for tile, surface in grown.tiles(level)
        ]
    things = []
    if survey.block in site.mapped:
        things = Buildings(survey, site.terrain).things()
    # The last says that both are there.
    for kind, shapes in (("trees", trees), ("things", things)):
        write_atomic(_path(site, kind, survey.block), pickle.dumps(shapes))


def _joined_tiles(
    site: Site, top: tuple[int, int], models: list[dict], folder: Path
) -> dict[str, dict]:
    """Write a tile of the coarsest level and those under it to ``folder``, and
    return what `pack.pack` says of them."""
    shutil.rmtree(folder, ignore_errors=True)
    chart = site.structures.mapped
    ground = chart.of_tiles(min(_LEVELS), *top, *top).at(BLOCK_LEVEL)
    x0, y0, x1, y1 = ground.tiles()
    things, surfaces = [], {}
    for y in range(y0 - 1, y1 + 2):
        for x in range(x0 - 1, x1 + 2):
            things += [
                thing
                for thing in _kept(site, "things", (x, y))
                if tile_of(chart, min(_LEVELS), *thing.place) == top
            ]
            if x0 <= x <= x1 and y0 <= y <= y1:
                surfaces |= dict(_kept(site, "trees", (x, y)))
    placed = [tuple(model["tile"]) for model in models]
    standing = standing_on(chart, things, surfaces, placed)
    if not standing:
        return {}
    for (level, x, y), there in standing.items():
        write(
            folder / "raw" / str(level) / str(x) / f"{y}.glb",
            _meshes(
                chart.of_tiles(level, x, y, x, y),
                surfaces.get((level, x, y)),
                there,
            ),
        )
    tiles = pack.pack(folder / "raw", folder / "packed", models)
    shutil.rmtree(folder / "raw")
    return tiles


def standing_on(
    chart: Box, things: list[Thing], grown: Collection[Tile], placed: Collection[Tile]
) -> dict[Tile, list[Thing]]:
    """The things on each tile to write: every one that has things or a model or is
    of ``grown``, but none under a tile that already has all as the finest level
    does. The trees of the tiles ``grown`` and the models on those ``placed``
    differ at every level."""

    def above(tiles: Collection[Tile]) -> set[Tile]:
        """Those and all over them."""
        return {
            (over, x >> level - over, y >> level - over)
            for level, x, y in tiles
            for over in range(min(_LEVELS), level + 1)
        }

    modelled = above(placed)
    differ = above(grown) | modelled
    out, whole = {}, set()
    for level, rule in sorted(_LEVELS.items()):
        there = defaultdict(list)
        for thing in things:
            there[level, *tile_of(chart, level, *thing.place)].append(thing)
        shown = {tile for tile in (*grown, *modelled) if tile[0] == level}
        for tile in there.keys() | shown:
            _, x, y = tile
            if (level - 1, x >> 1, y >> 1) in whole:
                whole.add(tile)
                continue
            found = [thing for thing in there[tile] if rule.has(thing)]
            if found or tile in shown:
                out[tile] = found
            if tile not in differ and all(map(rule.whole, there[tile])):
                whole.add(tile)
    return out


def tile_of(chart: Box, level: int, x: float, y: float) -> tuple[int, int]:
    """The tile of a level with a place on the ``chart`` of some box."""
    column, row = chart.of_tiles(level, 0, 0, 0, 0).pixels(np.array(x), np.array(y))
    return int(column // TILE), int(row // TILE)


def photo_places(tile: Box, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Where the photo shows places on the chart, in tiles from the corner of
    ``tile``: from -1 to 2, packed in 0 to 1."""
    places = (np.stack(tile.pixels(x, y), -1) / TILE - tile.tiles()[:2] + 1) / 3
    if places.min() < 0 or places.max() > 1:
        raise ValueError(f"{tile} reaches past its neighbour")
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


def _placed(model: Model, site: Site) -> dict:
    """A model for ``pack``."""
    terrain = site.terrain
    spot = terrain.at(np.array(model.lon), np.array(model.lat))
    angle = math.radians(model.heading)
    east, north = math.sin(angle), math.cos(angle)
    matrix = np.eye(4)
    matrix[:3, 0] = np.array((east, 0, -north)) * model.scale
    matrix[:3, 1] = np.array((0, 1, 0)) * model.scale
    matrix[:3, 2] = np.array((north, 0, east)) * model.scale
    height = model.height
    if height is None:
        height = terrain.ground(spot[None])[0] + model.raised
    matrix[:3, 3] = terrain.placed(spot, height)
    finest = max(_LEVELS)
    x, y = terrain.shown(spot)
    return {
        "path": str(site.sources.structures.model(model.file)),
        "tile": [finest, *tile_of(terrain.box, finest, float(x), float(y))],
        "matrix": matrix.T.ravel().tolist(),
        "tip": model.tip,
        "alone": model.alone,
        "faceted": model.file in prints.PRINTS,
    }


def _meshes(tile: Box, trees: Draped | None, things: list[Thing]) -> list[Mesh]:
    roofs = [part for thing in things for part in thing.draped]
    out = [
        _draped(name, tile, parts)
        for name, parts in (("trees", [trees] if trees else []), ("photo", roofs))
        if parts
    ]
    # The viewer casts shadows from walls, and none from frames.
    for name, casts in (("walls", True), ("frames", False)):
        painted = [
            part for thing in things if thing.casts == casts for part in thing.painted
        ]
        if painted:
            out.append(_painted(name, painted, _LEVELS[tile.level].pictures))
    return out


def _draped(name: str, tile: Box, parts: list[Draped]) -> Mesh:
    x, y = (np.concatenate([getattr(p, at) for p in parts]) for at in ("x", "y"))
    return Mesh(
        name,
        {
            "POSITION": np.concatenate([part.points for part in parts]),
            "NORMAL": np.concatenate([part.normals for part in parts]),
            "TEXCOORD_0": photo_places(tile, x, y),
        },
        _joined(parts),
    )


def _joined(parts: list[Draped] | list[Painted]) -> np.ndarray:
    """The triangles of ``parts`` as one mesh."""
    starts = np.cumsum([0, *(len(part.points) for part in parts)])
    return np.concatenate(
        [part.triangles + start for part, start in zip(parts, starts, strict=False)]
    )


def _painted(name: str, parts: list[Painted], scale: float) -> Mesh:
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
    return Mesh(name, attributes, _joined(parts), sheet)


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
