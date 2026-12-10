"""Build the quarterly Earth pyramid in a staging directory."""

import argparse
import fcntl
import json
import logging
import time
from datetime import UTC, datetime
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


def build(output: Path, level: int, metadata: dict) -> None:
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    specular = SOURCES_TEXTURES_DIR / "specular" / "earth" / "water-mask.tif"
    cache = CACHE_DIR / "earth-sentinel2"
    version = tiles.signature_version(
        {
            "recipe": 1,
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
    if descriptor.is_file():
        existing = json.loads(descriptor.read_text())
        if existing.get("version") == version:
            if "layers" not in existing or "processed_at" not in existing:
                alpha = _water_alpha(LandMask(specular))
                _write_descriptor(
                    descriptor,
                    _describe_sources(
                        existing, alpha, metadata["water-mask"]["source_url"]
                    ),
                )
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

    indexes = tuple(
        SentinelIndex(
            indexed_rasters(
                surfaces / "sentinel2-mosaics" / quarter,
                cache / "raster-index" / f"{quarter}.json",
            )
        )
        for quarter in QUARTERS
    )
    bathymetry = Bathymetry(surfaces / "etopo-2022", cache / "etopo-ocean-masks.npy")
    land = LandMask(specular)
    antarctica = AntarcticFill(surfaces)
    alpha = _water_alpha(land)
    combined = tiles.PyramidStats.empty(level)
    polar = tiles.PyramidStats.empty(level)
    parts = []
    for index, quarter in enumerate(QUARTERS):
        order = tuple(indexes[(index + offset) % 4] for offset in (0, -1, 1, 2))
        source = QuarterlyEarth(
            order,
            bathymetry,
            land,
            antarctica,
            (
                IceField.from_quarter(surfaces / "sea-ice" / "north", quarter),
                IceField.from_quarter(surfaces / "sea-ice" / "south", quarter),
            ),
        )
        folder = output / f"{index + 1:02d}"
        combined.add(
            tiles.PyramidBuilder(
                quarter,
                [],
                folder,
                level,
                checkpoint=version,
                alpha=alpha,
                ocean=OCEAN,
                base=source,
                block_levels=_BLOCK_LEVELS,
                block_workers=_BLOCK_WORKERS,
            ).build()
        )
        parts.append(folder)
        if level >= tiles.CapBuilder.min_level:
            for name, north in tiles.CAP_FOLDERS.items():
                polar.add(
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
                        block_workers=_BLOCK_WORKERS,
                    ).build()
                )
                parts.append(folder / name)
        source.release()

    info = {
        "id": "naif-399",
        "source": "https://dataspace.copernicus.eu/",
        "organisation": "Copernicus Sentinel-2",
        "attribution": (
            "Copernicus Sentinel-2 quarterly mosaics; NOAA NCEI ETOPO 2022; "
            "USGS LIMA and MODIS Mosaic of Antarctica; University of Bremen AMSR2 "
            "(Spreen, Kaleschke and Heygster 2008); OpenStreetMap and JRC Global Surface Water."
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
        _describe_sources(info, alpha, metadata["water-mask"]["source_url"]),
    )
    for folder in parts:
        tiles.clear_state(folder)
    log.info("Built the level %d Earth pyramid in %s", level, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-level", type=int, choices=range(10), default=9)
    parser.add_argument("--wait-for-sources", action="store_true")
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
        build(args.output, args.max_level, metadata)


if __name__ == "__main__":
    main()
