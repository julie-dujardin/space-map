"""Tiles and tiers of Earth's cloud snapshots, in two sets.

A snapshot has a tile pyramid in each set, in a folder named by its
``YYYYMMDDHH`` id, on the grid of every other pyramid (see ``tiles``). The caps
come from the caps of the mask, and of the height in the stacked set. Their
finest level is past the pyramid's own, as a patch of each cap.

The older set (``RECIPE``, ``VERSION``) has grey tiles that hold the opacity
alone, and the processor's usual tiers. Deployed readers decode it, and it is
written for them only.

The stacked set (``STACK_RECIPE``, ``STACK_VERSION``) has one layout for a tile
and a tier (``stack``): a grey picture with the opacity on top, ``GUTTER``
rows, and the height of the cloud tops below, at the same size as the
opacity. The upper half of the gutter repeats the last row of the opacity, the
lower half the first row of the height. Lossy WebP filters across the edges of
its 16-pixel blocks, about 3 rows deep. The gutter keeps the step between the
halves 16 rows away from each half, so each half keeps its own values. A
height that is shrunk is weighted by the opacity: it is the mean height of the
cloud.
"""

import itertools
import os
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from space_map_data.download.providers.images.earth_cloud_height import (
    RECIPE as HEIGHT_RECIPE,
)
from space_map_data.download.providers.images.earth_cloud_mask import (
    RECIPE as MASK_RECIPE,
)

from . import config, tiles
from .encoding import save_webp, tier_for_size, webp_kwargs

RECIPE = 1
STACK_RECIPE = 1
MAX_LEVEL = 3
CAP_LEVEL = 4
# Tiles of the caps' finest level, along both axes: the ground past 60°.
CAP_TILES = (1, 6)
# Two blocks of the encoder.
GUTTER = 32
# Rows of the shrink of the height per pass, to hold the memory down.
_BAND = 512

VERSION = tiles.signature_version({"recipe": RECIPE, "mask": MASK_RECIPE})
STACK_VERSION = tiles.signature_version(
    {"recipe": STACK_RECIPE, "mask": MASK_RECIPE, "height": HEIGHT_RECIPE}
)


def patches(credit: dict, version: str) -> list[dict]:
    """The caps' finest level as patches of a pyramid of ``version``."""
    return [
        {
            "id": cap,
            "cap": cap,
            "max_level": CAP_LEVEL,
            "map_levels": 0,
            "x": list(CAP_TILES),
            "y": list(CAP_TILES),
            "version": version,
            **credit,
        }
        for cap in tiles.CAP_FOLDERS
    ]


def stack(*fields: np.ndarray) -> np.ndarray:
    """The fields one over the other, with the gutter between each two."""
    half = GUTTER // 2
    rows = [fields[0]]
    for above, below in itertools.pairwise(fields):
        rows += (
            np.repeat(above[-1:], half, axis=0),
            np.repeat(below[:1], GUTTER - half, axis=0),
            below,
        )
    return np.vstack(rows)


def shrink_height(height: np.ndarray, opacity: np.ndarray, factor: int) -> np.ndarray:
    """``height`` over blocks of ``factor`` × ``factor``, weighted by
    ``opacity`` of the same size. A clear block takes the plain mean."""
    rows, cols = height.shape[0] // factor, height.shape[1] // factor
    result = np.empty((rows, cols), dtype=np.uint8)
    count = factor * factor
    for top in range(0, rows, _BAND):
        band = slice(top * factor, min(top + _BAND, rows) * factor)
        shape = (band.stop // factor - top, cols)
        weighted, weight, plain = (np.zeros(shape, dtype=np.uint32) for _ in range(3))
        for y in range(factor):
            for x in range(factor):
                h = height[band][y::factor, x::factor]
                o = opacity[band][y::factor, x::factor]
                weighted += h.astype(np.uint32) * o
                weight += o
                plain += h
        result[top : top + shape[0]] = np.where(
            weight > 0,
            (weighted + weight // 2) // np.maximum(weight, 1),
            (plain + count // 2) // count,
        )
    return result


def _enlarged(height: Image.Image, size: tuple[int, int], wrap: bool) -> np.ndarray:
    """``height`` enlarged bilinear by a whole factor to ``size``, across the
    date line when ``wrap``."""
    scale = size[0] // height.width
    if (height.width * scale, height.height * scale) != size:
        raise ValueError(f"height {height.size} does not scale to {size}")
    if scale == 1:
        return np.asarray(height)
    if not wrap:
        return np.asarray(height.resize(size, Image.Resampling.BILINEAR))
    grey = np.asarray(height)
    padded = Image.fromarray(np.hstack((grey[:, -1:], grey, grey[:, :1])))
    wide = padded.resize((size[0] + 2 * scale, size[1]), Image.Resampling.BILINEAR)
    return np.asarray(wide)[:, scale:-scale]


def _levels(
    opacity: np.ndarray,
    height: np.ndarray | None,
    folder: Path,
    finest: int,
    coarsest: int,
) -> Iterator[tuple[Path, np.ndarray]]:
    size = config.TILE_SIZE
    for level in range(finest, coarsest - 1, -1):
        if level < finest:
            if height is not None:
                height = shrink_height(height, opacity, 2)
            opacity = tiles._halve(opacity)
        for y in range(opacity.shape[0] // size):
            for x in range(opacity.shape[1] // size):
                if level > MAX_LEVEL and not (
                    CAP_TILES[0] <= x <= CAP_TILES[1]
                    and CAP_TILES[0] <= y <= CAP_TILES[1]
                ):
                    continue
                part = (
                    slice(y * size, (y + 1) * size),
                    slice(x * size, (x + 1) * size),
                )
                tile = (
                    opacity[part]
                    if height is None
                    else stack(opacity[part], height[part])
                )
                yield folder / str(level) / str(x) / f"{y}.webp", tile


def _height(path: Path, size: tuple[int, int], wrap: bool) -> np.ndarray:
    """The grey height at ``path``, enlarged to ``size``."""
    with Image.open(path) as picture:
        grey = picture.convert("L")
    return _enlarged(grey, size, wrap)


def build(
    mask: Path,
    caps: dict[str, Path],
    out_dir: Path,
    heights: dict[str, Path] | None = None,
) -> tuple[int, int]:
    """Write one snapshot's pyramid, and return its tiles and bytes. ``mask``
    has the opacity in its alpha, ``caps`` are grey. With ``heights``, the grey
    height of the ``map`` and of each cap at a whole fraction of their size,
    the tiles are stacked; without, they hold the opacity alone."""
    building = out_dir.with_name(f"{out_dir.name}.building")
    if building.exists():
        shutil.rmtree(building)
    kwargs = webp_kwargs(lossless=False)

    def save(job: tuple[Path, np.ndarray]) -> int:
        path, tile = job
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(tile).save(path, "webp", **kwargs)
        return path.stat().st_size

    sizes: list[int] = []
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for part, path in {"map": mask, **caps}.items():
            with Image.open(path) as picture:
                grey = picture.getchannel("A") if part == "map" else picture
                opacity = np.asarray(grey)
            height = None
            if heights is not None:
                height = _height(heights[part], grey.size, wrap=part == "map")
            folder, finest, coarsest = (
                (building, MAX_LEVEL, 0)
                if part == "map"
                else (building / part, CAP_LEVEL, 1)
            )
            levels = _levels(opacity, height, folder, finest, coarsest)
            sizes += pool.map(save, levels)
            del opacity, height
    if out_dir.exists():
        shutil.rmtree(out_dir)
    building.rename(out_dir)
    return len(sizes), sum(sizes)


def write_tiers(mask: Path, height: Path, out_dir: Path, suffix: str) -> list[str]:
    """Write the tiers of one snapshot as ``{tier}{suffix}.webp``, and return
    their names. ``mask`` has the opacity in its alpha, ``height`` is the grey
    height map at a whole fraction of the widest tier."""
    with Image.open(mask) as picture:
        alpha = picture.getchannel("A")
    alpha = alpha.reduce(max(alpha.width // config.CLOUDS_TIER_WIDTH, 1))
    opacity = np.asarray(alpha)
    km = _height(height, alpha.size, wrap=True)
    widths = [w for w in config.EXPORT_SIZES if w < alpha.width] + [alpha.width]
    names = []
    for width in widths:
        factor = alpha.width // width
        if factor * width != alpha.width:
            raise ValueError(f"tier {width} is no whole fraction of {alpha.width}")
        size = (width, alpha.height // factor)
        tier_opacity = (
            alpha if factor == 1 else alpha.resize(size, Image.Resampling.LANCZOS)
        )
        tier_km = km if factor == 1 else shrink_height(km, opacity, factor)
        name = tier_for_size(width)
        path = out_dir / f"{name}{suffix}.webp"
        picture = Image.fromarray(stack(np.asarray(tier_opacity), tier_km))
        # A shrink to fit a size cap would move the halves.
        record = save_webp(picture, path, lossless=False, max_bytes=None)
        if record["size_bytes"] > config.MAX_FILE_BYTES:
            raise ValueError(f"{path.name}: {record['size_bytes']} bytes over the cap")
        names.append(name)
    return names
