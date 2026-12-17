"""Earth's whole-globe tier sources: each quarter of its colour pyramid as one
equirectangular image, written where the texture manifest's Earth entry reads
them. The textures ingest makes the tiers from these as for any other map.

``build_earth --install`` writes them; ``python -m
space_map_data.ingest.providers.textures.earth_tiers`` writes them from the
served pyramid.
"""

import json
import logging
import os
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image

from space_map_data.constants.manifests.textures import frame_layers, load_entries
from space_map_data.export.sidecar_io import mirror_path
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from . import config, tiles

log = logging.getLogger(__name__)

EARTH = "naif-399"
# 32768 px wide: the high tier (16383 px) is then a 2:1 reduction rather than
# a resample of a grid one pixel wider. The map's rows hold the poles at the
# level's full resolution, so the caps would add a reprojection and no detail.
LEVEL = 4


def assemble(frame: Path, info: dict, level: int = LEVEL) -> np.ndarray:
    """Level ``level`` of one frame of a sparse pyramid as an RGB image: the
    descriptor's ``ocean`` where a tile is absent, and no alpha. A tile that
    ``presence.bin`` lists must be there."""
    size, max_level = info["tile_size"], info["max_level"]
    columns, rows = 2 ** (max_level + 1), 2**max_level
    covered = np.unpackbits(
        np.frombuffer(
            zlib.decompress((frame / tiles.PRESENCE_FILE).read_bytes()), np.uint8
        )
    )[: rows * columns]
    step = 2 ** (max_level - level)
    rows, columns = rows // step, columns // step
    present = covered.reshape(rows, step, columns, step).any(axis=(1, 3))
    image = np.empty((rows * size, columns * size, 3), np.uint8)
    image[:] = info["ocean"]

    def paste(y: int, x: int) -> None:
        with Image.open(frame / str(level) / str(x) / f"{y}.webp") as tile:
            image[y * size : (y + 1) * size, x * size : (x + 1) * size] = np.asarray(
                tile.convert("RGB")
            )

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        list(pool.map(lambda yx: paste(*yx), np.argwhere(present)))
    return image


def write_sources(pyramid: Path, info: dict, level: int = LEVEL) -> None:
    """Write each frame of the pyramid in ``pyramid``, described by ``info``,
    to the file the Earth entry of the manifest names for it."""
    entry = next(
        entry
        for entry in load_entries(SOURCES_TEXTURES_DIR)
        if entry["body"] == EARTH and entry.get("type") == "cylindrical_monthly"
    )
    layers = frame_layers(entry)
    if len(layers) != info["frames"]:
        raise ValueError(
            f"the manifest gives {len(layers)} frames, the pyramid {info['frames']}"
        )
    for frame, layer in enumerate(layers, 1):
        path = entry["_source_dir"] / layer["file"]
        image = assemble(pyramid / f"{frame:02d}", info, level)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(f".{path.name}.partial")
        tifffile.imwrite(
            partial,
            image,
            photometric="rgb",
            tile=(512, 512),
            compression="zlib",
            predictor=True,
            maxworkers=os.cpu_count(),
        )
        partial.replace(path)
        log.info("Wrote %s (%d × %d)", path, image.shape[1], image.shape[0])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    descriptor = mirror_path(config.TILES_METADATA_DIR / EARTH / "metadata.json")
    write_sources(
        config.TILES_PROCESSED_DIR / EARTH, json.loads(descriptor.read_text())
    )


if __name__ == "__main__":
    main()
