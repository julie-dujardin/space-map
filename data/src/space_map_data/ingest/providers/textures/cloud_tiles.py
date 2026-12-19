"""Tile pyramids of Earth's cloud masks: one per snapshot, in a folder named by
its ``YYYYMMDDHH`` id, on the grid of every other pyramid (see ``tiles``).

A tile is grey, and its value is the opacity. The caps come from the caps of the
mask. Their finest level is past the pyramid's own, as a patch of each cap.
"""

import os
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from space_map_data.download.providers.images.earth_cloud_mask import (
    RECIPE as MASK_RECIPE,
)

from . import config, tiles
from .encoding import webp_kwargs

RECIPE = 1
MAX_LEVEL = 3
CAP_LEVEL = 4
# Tiles of the caps' finest level, along both axes: the ground past 60°.
CAP_TILES = (1, 6)

VERSION = tiles.signature_version({"recipe": RECIPE, "mask": MASK_RECIPE})


def patches(credit: dict) -> list[dict]:
    """The caps' finest level as patches of the pyramid."""
    return [
        {
            "id": cap,
            "cap": cap,
            "max_level": CAP_LEVEL,
            "map_levels": 0,
            "x": list(CAP_TILES),
            "y": list(CAP_TILES),
            "version": VERSION,
            **credit,
        }
        for cap in tiles.CAP_FOLDERS
    ]


def _levels(
    picture: np.ndarray, folder: Path, finest: int, coarsest: int
) -> Iterator[tuple[Path, np.ndarray]]:
    size = config.TILE_SIZE
    for level in range(finest, coarsest - 1, -1):
        if level < finest:
            picture = tiles._halve(picture)
        for y in range(picture.shape[0] // size):
            for x in range(picture.shape[1] // size):
                if level > MAX_LEVEL and not (
                    CAP_TILES[0] <= x <= CAP_TILES[1]
                    and CAP_TILES[0] <= y <= CAP_TILES[1]
                ):
                    continue
                tile = picture[y * size : (y + 1) * size, x * size : (x + 1) * size]
                yield folder / str(level) / str(x) / f"{y}.webp", tile


def build(mask: Path, caps: dict[str, Path], out_dir: Path) -> tuple[int, int]:
    """Write one snapshot's pyramid, and return its tiles and bytes. ``mask``
    has the opacity in its alpha, ``caps`` are grey."""
    building = out_dir.with_name(f"{out_dir.name}.building")
    if building.exists():
        shutil.rmtree(building)
    kwargs = webp_kwargs(lossless=False)

    def save(job: tuple[Path, np.ndarray]) -> int:
        path, tile = job
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(tile).save(path, "webp", **kwargs)
        return path.stat().st_size

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        with Image.open(mask) as image:
            whole = np.asarray(image.getchannel("A"))
        sizes = list(pool.map(save, _levels(whole, building, MAX_LEVEL, 0)))
        del whole
        for cap, path in caps.items():
            with Image.open(path) as image:
                picture = np.asarray(image)
            sizes += pool.map(save, _levels(picture, building / cap, CAP_LEVEL, 1))
    if out_dir.exists():
        shutil.rmtree(out_dir)
    building.rename(out_dir)
    return len(sizes), sum(sizes)
