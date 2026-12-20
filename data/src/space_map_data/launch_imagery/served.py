"""Earth's colour pyramid as it is served, and the sites drawn into it.

The last levels of the map show the sites too, so a view that goes in does not
change one picture for another. There, the tile that the pyramid was built
with stands aside in ``.map/{z}/{x}/{y}.webp`` of its frame, and the served one
is made from it and from the tiles of each site.
"""

import json
import logging
import shutil
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
from PIL import Image

from space_map_data.export.sidecar_io import mirror_path, write_atomic
from space_map_data.ingest.providers.textures import config
from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.ingest.providers.textures.encoding import webp_kwargs
from space_map_data.ingest.providers.textures.patches import own_tile

from .grid import TILE, Box, shrunk
from .sites import MAP_LEVELS, WIDE_LEVELS, ImagerySite, coarser

log = logging.getLogger(__name__)

_EARTH = "naif-399"
_DESCRIPTOR = mirror_path(config.TILES_METADATA_DIR / _EARTH / "metadata.json")
_OWN_DIR = ".map"
# The patches of the install that runs, or that stopped.
_JOURNAL = ".installing.json"
# The mask of a map tile has few steps; that of a site is an edge.
_SITE_ALPHA_QUALITY = 80


def frame(root: Path, quarter: str) -> Path:
    return root / f"{QUARTERS.index(quarter) + 1:02d}"


def save_tile(root: Path, level: int, x: int, y: int, pixels: np.ndarray) -> int:
    """Write a tile of 0..255 colours and water, and return its size. It has
    no alpha where it is all water, as in the rest of the pyramid."""
    path = root / str(level) / str(x) / f"{y}.webp"
    path.parent.mkdir(parents=True, exist_ok=True)
    values = np.rint(np.clip(pixels, 0, 255)).astype(np.uint8)
    if (values[..., 3] == 255).all():
        values = np.ascontiguousarray(values[..., :3])
    alpha = (
        _SITE_ALPHA_QUALITY if level >= WIDE_LEVELS[0] else config.TILE_ALPHA_QUALITY
    )
    partial = path.with_suffix(".partial")
    Image.fromarray(values).save(
        partial, "webp", **webp_kwargs(lossless=False), exact=True, alpha_quality=alpha
    )
    partial.replace(path)
    return path.stat().st_size


def _tile(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


@dataclass(frozen=True)
class Served:
    root: Path = config.TILES_PROCESSED_DIR / _EARTH
    descriptor: Path = _DESCRIPTOR

    @cached_property
    def info(self) -> dict:
        return json.loads(self.descriptor.read_text())

    def read(self, quarter: str, box: Box) -> np.ndarray:
        """The pyramid's own map on ``box``, without the sites: red, green,
        blue and water."""
        out = np.empty((*box.shape, 4), np.uint8)
        # A tile that the pyramid leaves out is open ocean.
        out[:] = (*self.info["ocean"], 255)
        x0, y0, x1, y1 = box.tiles()
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                path = own_tile(frame(self.root, quarter), box.level, x, y)
                if not path.exists():
                    continue
                tile = Box.of_tiles(box.level, x, y, x, y)
                part = tile.overlap(box)
                out[part.within(box)] = _tile(path)[part.within(tile)]
        return out

    def install(self, built: Path, site: ImagerySite) -> None:
        """Serve the patches in ``built`` in place of those of ``site``. One
        that was stopped goes on when it runs again."""
        info = json.loads(self.descriptor.read_text())
        build = json.loads((built / "site.json").read_text())
        if build["pyramid"] != info["version"]:
            raise ValueError(
                f"{built} was made from pyramid {build['pyramid']}, and "
                f"{info['version']} is served: build it again"
            )
        new, others, old = build["patches"], [], []
        for patch in info.get("patches") or []:
            mine = patch["id"] in (site.wide_id, site.slug)
            (old if mine else others).append(patch)
        if shared := _names(new) & _names(others):
            raise ValueError(f"{site.slug} shares {len(shared)} tiles with a neighbour")
        # The descriptor does not know the tiles of an install that stopped.
        journal = self.root / _JOURNAL
        if journal.exists():
            stopped = json.loads(journal.read_text())
            if stopped["site"] != site.slug:
                raise ValueError(f"the install of {stopped['site']} has to end first")
            old += stopped["patches"]
        write_atomic(
            journal, json.dumps({"site": site.slug, "patches": old + new}).encode()
        )
        info["patches"] = others + new
        for quarter in QUARTERS:
            root, source = frame(self.root, quarter), frame(built, quarter)
            for path in sorted(source.rglob("*.webp")):
                _copy(path, root / path.relative_to(source))
            _draw(root, info["patches"], old + new)
        write_atomic(self.descriptor, json.dumps(info, indent=2).encode())
        for name in _names(old) - _names(new):
            for quarter in QUARTERS:
                (frame(self.root, quarter) / name).unlink(missing_ok=True)
        journal.unlink()
        shutil.rmtree(built)
        log.info("serving %s", ", ".join(patch["id"] for patch in new))


def _copy(source: Path, target: Path) -> None:
    """Copy a tile so that a reader never sees half of it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".partial")
    shutil.copyfile(source, part)
    part.replace(target)


def _ranges(patch: dict, level: int) -> list[tuple[int, int, int]]:
    """The tiles of a patch at one of its levels: row, first and last column."""
    top, at = patch["y"][0], patch["max_level"]
    if rows := patch.get("rows"):
        top >>= at - rows["level"]
        at = rows["level"]
        spans = {top + index: (a, b) for index, (a, b) in enumerate(rows["x"])}
    else:
        first, last = patch["x"]
        spans = {row: (first, last) for row in range(top, patch["y"][1] + 1)}
    for _ in range(at - level):
        spans = coarser(spans)
    finer = max(level - at, 0)
    return [
        (y, a << finer, ((b + 1) << finer) - 1)
        for row, (a, b) in sorted(spans.items())
        for y in range(row << finer, (row + 1) << finer)
    ]


def _names(patches: list[dict]) -> set[Path]:
    """The tiles of ``patches``, in the directory of a frame."""
    return {
        Path(str(level), str(x), f"{y}.webp")
        for patch in patches
        for level in range(
            patch.get("min_level", WIDE_LEVELS[0]), patch["max_level"] + 1
        )
        for y, first, last in _ranges(patch, level)
        for x in range(first, last + 1)
    }


def _draw(root: Path, patches: list[dict], touched: list[dict]) -> None:
    """Make the map's tiles under ``touched`` again, from the pyramid's own and
    the first level of every wide patch on them."""
    first = WIDE_LEVELS[0]
    wide = [patch for patch in patches if patch["max_level"] == WIDE_LEVELS[1]]
    for level in range(first - 1, first - 1 - MAP_LEVELS, -1):
        shift = first - level
        side = TILE >> shift
        names = {
            (x >> shift, y >> shift)
            for patch in touched
            if patch["max_level"] == WIDE_LEVELS[1]
            for y, x0, x1 in _ranges(patch, first)
            for x in range(x0, x1 + 1)
        }
        for x, y in sorted(names):
            own = own_tile(root, level, x, y)
            # A tile that the pyramid leaves out is open ocean here too.
            if not own.exists():
                continue
            pixels = _tile(own).copy()
            drawn = False
            for patch in wide:
                for row, x0, x1 in _ranges(patch, first):
                    if row >> shift != y:
                        continue
                    for column in range(x0, x1 + 1):
                        if column >> shift != x:
                            continue
                        tile = _tile(root / str(first) / str(column) / f"{row}.webp")
                        top, left = (
                            (row % (1 << shift)) * side,
                            (column % (1 << shift)) * side,
                        )
                        pixels[top : top + side, left : left + side] = np.rint(
                            shrunk(tile, (side, side))
                        )
                        drawn = True
            name = Path(str(level), str(x), f"{y}.webp")
            shown, aside = root / name, root / _OWN_DIR / name
            if not drawn:
                if aside.exists():
                    aside.replace(shown)
                continue
            if not aside.exists():
                _copy(shown, aside)
            save_tile(root, level, x, y, pixels)
