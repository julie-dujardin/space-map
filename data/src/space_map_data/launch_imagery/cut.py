"""The tiles of one block of the photo.

What a block needs is read first, and its tiles are drawn from that alone. A
hash of it names their folder, so a later build of the site links the tiles of
a block where nothing changed.
"""

import hashlib
import logging
import os
import shutil
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

import cv2
import numpy as np

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS

from . import water
from .grid import TILE, Box, blur, enlarged, needed, shrunk, smooth, to_linear, to_srgb
from .served import ENCODER, frame, save_tile
from .sites import BLOCK_LEVEL, WORK_LEVEL
from .sources import Sources
from .store import Store

log = logging.getLogger(__name__)

# Light added to both sides of a ratio, so that black is not noise.
_FLOOR = 0.01
# The water of a block at the work level, beside its tiles.
_WATER = "water.npy"
# Another version of these can round a pixel or pack a tile differently.
_TOOLS = (cv2.__version__, np.__version__, ENCODER)


def _digest(parts: Iterable[object]) -> str:
    digest = hashlib.blake2b(digest_size=16)
    for part in parts:
        if isinstance(part, np.ndarray):
            digest.update(f"{part.dtype}{part.shape}".encode())
            digest.update(np.ascontiguousarray(part))
        else:
            digest.update(repr(part).encode())
    return digest.hexdigest()


@dataclass(frozen=True)
class _Picture:
    """The photo on a block, the same for each quarter."""

    colours: np.ndarray
    seen: np.ndarray
    infrared: np.ndarray
    has_infrared: np.ndarray

    @cached_property
    def digest(self) -> str:
        return _digest([self.colours, self.seen, self.infrared, self.has_infrared])

    @cached_property
    def light(self) -> np.ndarray:
        return to_linear(self.colours)

    @cached_property
    def broad(self) -> np.ndarray:
        """``light`` at the work level."""
        side = TILE >> (BLOCK_LEVEL - WORK_LEVEL)
        return shrunk(self.light, (side, side))


@dataclass(frozen=True)
class _Ground:
    """A quarter on a block, and some pixels around it."""

    work: Box
    joined: np.ndarray
    matched: np.ndarray
    depth: np.ndarray
    wide: Box
    mask: np.ndarray
    levels_box: Box
    levels: np.ndarray


@dataclass(frozen=True)
class Cutter:
    """Cuts a block for each quarter, and returns the count of its tiles and
    the names of their folders in ``kept``."""

    sources: Sources
    store: Store
    out: Path
    kept: Path
    # What the tiles are made with. Another one shares no folder.
    recipe: int

    def __call__(
        self, block: tuple[int, int]
    ) -> tuple[Counter[tuple[int, str]], list[str]]:
        cv2.setNumThreads(1)
        tile = self.sources.wide.of_tiles(BLOCK_LEVEL, *block, *block)
        box = tile.at(self.sources.photo.level)
        edge = tile.at(self.sources.photo.edge_level).grown(water.SHARP_MARGIN)
        picture = None
        counts: Counter[tuple[int, str]] = Counter()
        names = []
        for quarter in QUARTERS:
            ground = self._ground(quarter, box, edge)
            shows = ground.depth.any()
            if shows and picture is None:
                picture = self._picture(box, edge)
            name = _digest(
                [
                    self.recipe,
                    _TOOLS,
                    box,
                    *vars(ground).values(),
                    picture.digest if picture and shows else None,
                ]
            )
            folder = self.kept / name
            if not folder.exists():
                # Not in a variable: it would stay while the next one is drawn.
                _keep(
                    folder,
                    block,
                    _drawn(ground, picture if shows else None, box, edge),
                )
            counts += self._place(folder, quarter, tile)
            names.append(name)
        return counts, names

    def _ground(self, quarter: str, box: Box, edge: Box) -> _Ground:
        work, wide = self.sources.blocks.box, self.sources.wide
        (joined, part), (matched, _), (depth, _) = (
            needed(self.store.get(name), work, box)
            for name in (f"joined-{quarter}", f"matched-{quarter}", "depth")
        )
        mask, mask_box = needed(self.store.get(f"water-{quarter}"), wide, edge)
        levels, levels_box = needed(self.store.get("levels"), work.at(wide.level), edge)
        return _Ground(part, joined, matched, depth, mask_box, mask, levels_box, levels)

    def _picture(self, box: Box, edge: Box) -> _Picture:
        # The near infrared can be that of another photo.
        shore = tuple(int(v) for v in self.store.get("shore-shift"))
        colours, seen = self.sources.read_photo(_before(box, self.store.get("shift")))
        if self.sources.shore != self.sources:
            colours, seen = self._filled(colours, seen, box, shore)
        return _Picture(colours, seen, *self.sources.read_moved_infrared(edge, *shore))

    def _filled(
        self,
        colours: np.ndarray,
        seen: np.ndarray,
        box: Box,
        shift: Iterable[int],
    ) -> tuple[np.ndarray, np.ndarray]:
        """The photo on ``box``, and the older one where the work level has that."""
        part, around = needed(self.store.get("seen"), self.sources.blocks.box, box)
        gap = enlarged(part.astype(np.float32), around, box) < 0.5
        if not gap.any():
            return colours, seen
        older, has = self.sources.shore.read_photo(_before(box, shift))
        gap &= has
        return np.where(gap[..., None], older, colours), seen | gap

    def _place(self, folder: Path, quarter: str, tile: Box) -> Counter[tuple[int, str]]:
        """Put the tiles of ``folder`` in the build."""
        counts: Counter[tuple[int, str]] = Counter()
        for path in folder.glob("*/*/*.webp"):
            name = path.relative_to(folder)
            target = frame(self.out, quarter, tile.chart) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            # A stopped build can have left one.
            target.unlink(missing_ok=True)
            target.hardlink_to(path)
            level = int(name.parts[0])
            counts[level, "tiles"] += 1
            counts[level, "size_bytes"] += path.stat().st_size
        whole = np.load(self.store.path(f"fine-water-{quarter}"), mmap_mode="r+")
        whole[tile.at(WORK_LEVEL).within(self.sources.blocks.box)] = np.load(
            folder / _WATER
        )
        whole.flush()
        return counts


def _before(box: Box, shift: Iterable[int]) -> Box:
    """Where ``box`` was before a photo moved."""
    east, south = (int(v) for v in shift)
    return replace(
        box,
        x0=box.x0 - east,
        y0=box.y0 - south,
        x1=box.x1 - east,
        y1=box.y1 - south,
    )


def _drawn(
    ground: _Ground, picture: _Picture | None, box: Box, edge: Box
) -> np.ndarray:
    """The colours and the water of a block: the photo's own detail on what was
    matched at the work level."""
    colours = enlarged(ground.joined, ground.work, box)
    wet = enlarged(ground.mask, ground.wide, box).clip(0, 255)
    if picture:
        inside = enlarged(ground.depth, ground.work, box)
        here = box.at(ground.work.level).within(ground.work)
        wanted = to_linear(ground.matched[here])
        gain = (wanted + _FLOOR) / (picture.broad + _FLOOR)
        gain = cv2.resize(
            blur(np.clip(gain, 0.05, 8), 0.7),
            box.shape[::-1],
            interpolation=cv2.INTER_LINEAR,
        )
        fine = to_srgb((picture.light + _FLOOR) * gain - _FLOOR)
        share = smooth(np.clip(inside, 0, 1)) * picture.seen
        fine -= enlarged(ground.matched, ground.work, box)
        colours = colours + fine * share[..., None]
        del fine
        sharp = water.sharpened(
            ground.mask,
            ground.wide,
            picture.infrared,
            picture.has_infrared,
            ground.levels,
            ground.levels_box,
            edge,
        )
        sharp = cv2.resize(sharp * 255, box.shape[::-1], interpolation=cv2.INTER_LINEAR)
        wet = wet + (sharp - wet) * share
    return np.dstack([colours, wet])


def _partial(folder: Path) -> Path:
    return folder.with_name(f".{folder.name}.partial")


def discard(folder: Path) -> None:
    """Delete kept tiles. Renamed first, so that a stop halfway leaves no
    folder that looks whole."""
    try:
        if not folder.name.startswith("."):
            folder = folder.rename(_partial(folder))
        shutil.rmtree(folder)
    except OSError as error:
        # It takes only space.
        log.warning("%s is not deleted: %s", folder, error)


def _keep(folder: Path, block: tuple[int, int], picture: np.ndarray) -> None:
    """Write the tiles of a block. ``folder`` is there only when all are."""
    partial = _partial(folder)
    shutil.rmtree(partial, ignore_errors=True)
    column, row = block
    while (side := len(picture) // TILE) > 0:
        level = BLOCK_LEVEL + side.bit_length() - 1
        for j in range(side):
            for i in range(side):
                part = picture[j * TILE : (j + 1) * TILE, i * TILE : (i + 1) * TILE]
                save_tile(partial, level, column * side + i, row * side + j, part)
        picture = shrunk(picture, (len(picture) // 2, len(picture) // 2))
    np.save(partial / _WATER, np.rint(picture[..., 3]).astype(np.uint8))
    for path in partial.rglob("*.*"):
        # Or a crash of the machine leaves a named folder of empty files.
        with path.open("rb") as file:
            os.fsync(file.fileno())
    partial.rename(folder)
