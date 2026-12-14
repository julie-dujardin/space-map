"""Build the quarterly Earth pyramid in a staging directory."""

import argparse
import fcntl
import json
import logging
import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from space_map_data.download.providers.images.earth_water import SURFACE_WATER_URL
from space_map_data.utils.paths import CACHE_DIR, SOURCES_TEXTURES_DIR

from . import config, tiles
from .earth_ocean import Bathymetry, LandMask
from .earth_quarterly import OCEAN, QUARTERS, AntarcticFill, IceField, QuarterlyEarth
from .earth_rasters import SentinelIndex, indexed_rasters

log = logging.getLogger(__name__)

# Smaller blocks leave space for reprojection and the separate water alpha.
_BLOCK_LEVELS = 3
_BLOCK_WORKERS = 2
# Quarters built at once, one process each: a process's block workers share
# one GIL.
_QUARTER_WORKERS = 2


def prerequisites() -> tuple[dict, list[str]]:
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    specular = SOURCES_TEXTURES_DIR / "specular" / "earth"
    markers = {
        source: surfaces / source / "metadata.json"
        for source in (
            "sentinel2-mosaics",
            "etopo-2022",
            "lima-ring",
            "moa-pole",
            "sea-ice",
        )
    }
    markers["water-mask"] = specular / "metadata.json"
    ready = {}
    pending = []
    for source, path in markers.items():
        if not path.is_file():
            pending.append(source)
            continue
        try:
            metadata = json.loads(path.read_text())
        except FileNotFoundError, json.JSONDecodeError:
            pending.append(source)
            continue
        if not metadata.get("complete") or (
            source == "water-mask"
            and (
                metadata.get("surface_water_source") != SURFACE_WATER_URL
                or not (specular / "water-mask.tif").is_file()
            )
        ):
            pending.append(source)
            continue
        ready[source] = metadata
    return ready, pending


def _write_descriptor(path: Path, info: dict) -> None:
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(info, indent=2))
    partial.replace(path)


def _water_alpha(land: LandMask) -> tiles.Layer:
    return tiles.Layer(land.raster, tiles.Placement(lat_top=90, lat_bottom=-90))


def _describe_sources(info: dict, alpha: tiles.Layer, source: str) -> dict:
    return {
        **info,
        "layers": [
            {
                "file": "sentinel2-mosaics",
                "source": info["source"],
                "dimensions": [QuarterlyEarth.width, QuarterlyEarth.width // 2],
                "full_width": QuarterlyEarth.width,
                "lat_range": [-80, 84],
            },
            {
                "file": "water-mask.tif",
                "source": source,
                "dimensions": alpha.dimensions,
                "full_width": alpha.width,
                "role": "alpha",
            },
        ],
        "processed_at": datetime.now(UTC).isoformat(),
    }


def _frame(output: Path, index: int) -> Path:
    return output / f"{index + 1:02d}"


def _build_quarter(
    output: Path, level: int, version: str, block_workers: int, index: int
) -> tuple[tiles.PyramidStats, tiles.PyramidStats]:
    """Build one quarter's map and caps; return their stats."""
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    cache = CACHE_DIR / "earth-sentinel2"
    indexes = tuple(
        SentinelIndex(
            indexed_rasters(
                surfaces / "sentinel2-mosaics" / quarter,
                cache / "raster-index" / f"{quarter}.json",
            )
        )
        for quarter in QUARTERS
    )
    land = LandMask(SOURCES_TEXTURES_DIR / "specular" / "earth" / "water-mask.tif")
    alpha = _water_alpha(land)
    quarter = QUARTERS[index]
    source = QuarterlyEarth(
        tuple(indexes[(index + offset) % 4] for offset in (0, -1, 1, 2)),
        Bathymetry(surfaces / "etopo-2022", cache / "etopo-ocean-masks.npy"),
        land,
        AntarcticFill(surfaces),
        (
            IceField.from_quarter(surfaces / "sea-ice" / "north", quarter),
            IceField.from_quarter(surfaces / "sea-ice" / "south", quarter),
        ),
    )
    folder = _frame(output, index)
    frame = tiles.PyramidBuilder(
        quarter,
        [],
        folder,
        level,
        checkpoint=version,
        alpha=alpha,
        ocean=OCEAN,
        base=source,
        block_levels=_BLOCK_LEVELS,
        block_workers=block_workers,
    ).build()
    caps = tiles.PyramidStats.empty(level)
    if level >= tiles.CapBuilder.min_level:
        for name, north in tiles.CAP_FOLDERS.items():
            caps.add(
                tiles.CapBuilder(
                    f"{quarter} {name}",
                    north,
                    [],
                    folder / name,
                    level,
                    checkpoint=version,
                    alpha=alpha,
                    ocean=OCEAN,
                    base=source,
                    block_levels=_BLOCK_LEVELS,
                    block_workers=block_workers,
                ).build()
            )
    source.release()
    return frame, caps


def build(
    output: Path,
    level: int,
    metadata: dict,
    quarter_workers: int = _QUARTER_WORKERS,
    block_workers: int = _BLOCK_WORKERS,
) -> None:
    specular = SOURCES_TEXTURES_DIR / "specular" / "earth" / "water-mask.tif"
    version = tiles.signature_version(
        {
            "recipe": 3,
            "sources": metadata,
            "level": level,
            "quarters": QUARTERS,
            "ocean": OCEAN,
            "tile_recipe": tiles.RECIPE,
            "ocean_recipe": tiles.OCEAN_RECIPE,
            "block_levels": _BLOCK_LEVELS,
        }
    )
    descriptor = output / "metadata.json"
    signature = output / ".earth-build"
    if (
        descriptor.is_file()
        and json.loads(descriptor.read_text()).get("version") == version
    ):
        log.info("The %s pyramid is already built", output)
        return
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()) and (
        not signature.is_file() or signature.read_text() != version
    ):
        raise ValueError(
            f"{output} contains a different build; use a new staging directory"
        )
    signature.write_text(version)

    # Forked children share the lock: no new run starts while one survives.
    with ProcessPoolExecutor(
        quarter_workers, mp_context=multiprocessing.get_context("fork")
    ) as pool:
        built = list(
            pool.map(
                partial(_build_quarter, output, level, version, block_workers),
                range(len(QUARTERS)),
            )
        )
    combined = tiles.PyramidStats.empty(level)
    polar = tiles.PyramidStats.empty(level)
    for frame, caps in built:
        combined.add(frame)
        polar.add(caps)

    info = {
        "id": "naif-399",
        "source": "https://dataspace.copernicus.eu/",
        "organisation": "Copernicus Sentinel-2",
        "attribution": (
            "Contains modified Copernicus Sentinel data 2025–2026 (Sentinel-2 "
            "quarterly mosaics); NOAA NCEI ETOPO 2022; USGS LIMA and MODIS Mosaic "
            "of Antarctica; University of Bremen AMSR2 (Spreen, Kaleschke and "
            "Heygster 2008); © OpenStreetMap contributors (ODbL) and JRC Global "
            "Surface Water."
        ),
        "type": "cylindrical_monthly",
        "version": version,
        "tile_size": config.TILE_SIZE,
        "max_level": level,
        "frames": len(QUARTERS),
        "alpha": "specular",
        "ocean": list(OCEAN),
        "levels": combined.levels(),
        "cap_levels": polar.levels(tiles.CapBuilder.min_level),
    }
    _write_descriptor(
        descriptor,
        _describe_sources(
            info, _water_alpha(LandMask(specular)), metadata["water-mask"]["source_url"]
        ),
    )
    for index in range(len(QUARTERS)):
        folder = _frame(output, index)
        tiles.clear_state(folder)
        for name in tiles.CAP_FOLDERS:
            tiles.clear_state(folder / name)
    log.info("Built the level %d Earth pyramid in %s", level, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-level", type=int, choices=range(10), default=9)
    parser.add_argument("--wait-for-sources", action="store_true")
    parser.add_argument("--quarter-workers", type=int, default=_QUARTER_WORKERS)
    parser.add_argument("--block-workers", type=int, default=_BLOCK_WORKERS)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    lock = args.output.with_name(f".{args.output.name}.lock")
    with lock.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, f"An Earth build already holds {lock}\n")
        previous = []
        while True:
            metadata, pending = prerequisites()
            if not pending:
                break
            if not args.wait_for_sources:
                parser.exit(1, f"Waiting for source data: {', '.join(pending)}\n")
            if pending != previous:
                log.info("Waiting for source data: %s", ", ".join(pending))
            previous = pending
            time.sleep(60)
        build(
            args.output,
            args.max_level,
            metadata,
            args.quarter_workers,
            args.block_workers,
        )


if __name__ == "__main__":
    main()
