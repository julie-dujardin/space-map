"""Build the quarterly Earth pyramid in a staging directory, then put it in
place of the served one."""

import argparse
import fcntl
import json
import logging
import multiprocessing
import shutil
import time
from collections.abc import Generator, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from space_map_data.download.providers.images.earth_water import (
    MASK_FILE,
    QUARTER_MASK_FILE,
)
from space_map_data.export.sidecar_io import mirror_path
from space_map_data.utils.paths import CACHE_DIR, SOURCES_TEXTURES_DIR

from . import config, earth_deband, earth_tiers, tiles
from .earth_ocean import Bathymetry, LandMask
from .earth_quarterly import (
    OCEAN,
    QUARTERS,
    AntarcticFill,
    ArcticFill,
    IceField,
    QuarterlyEarth,
)
from .earth_rasters import SentinelIndex, indexed_rasters

log = logging.getLogger(__name__)

# Smaller blocks leave space for reprojection and the separate water alpha.
_BLOCK_LEVELS = 3
_BLOCK_WORKERS = 2
# Quarters built at once, one process each: a process's block workers share
# one GIL.
_QUARTER_WORKERS = 2
_DEBAND_WORKERS = 4
_SPECULAR = SOURCES_TEXTURES_DIR / "specular" / "earth"
_DEBAND = CACHE_DIR / "earth-sentinel2" / "deband"


def _water_mask(quarter: str) -> Path:
    return _SPECULAR / QUARTER_MASK_FILE.format(quarter=quarter)


def prerequisites() -> tuple[dict, list[str]]:
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    markers = {
        source: surfaces / source / "metadata.json"
        for source in (
            "sentinel2-mosaics",
            "sentinel2-observations",
            "etopo-2022",
            "lima-ring",
            "moa-pole",
            "modis-arctic",
            "sea-ice",
        )
    }
    markers["water-mask"] = _SPECULAR / "metadata.json"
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
                metadata.get("masks", {}).keys() != set(QUARTERS)
                or not all(_water_mask(quarter).is_file() for quarter in QUARTERS)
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
    """``info`` with the layers: the mosaics, and one water mask per frame,
    in frame order, of the size of ``alpha``."""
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
                "files": [_water_mask(quarter).name for quarter in QUARTERS],
                "source": source,
                "dimensions": alpha.dimensions,
                "full_width": alpha.width,
                "role": "alpha",
            },
        ],
        "processed_at": datetime.now(UTC).isoformat(),
    }


def _deband_key(metadata: dict, quarter: str) -> str:
    return earth_deband.cache_key(
        {
            "quarter": quarter,
            **{
                source: metadata[source]
                for source in (
                    "sentinel2-mosaics",
                    "sentinel2-observations",
                    "etopo-2022",
                    "water-mask",
                )
            },
        }
    )


def _rasters(quarter: str) -> list:
    return indexed_rasters(
        SOURCES_TEXTURES_DIR / "surfaces" / "sentinel2-mosaics" / quarter,
        CACHE_DIR / "earth-sentinel2" / "raster-index" / f"{quarter}.json",
    )


def _deband(metadata: dict, workers: int) -> None:
    """Measure and solve each quarter's seams, unless done already. Hosts
    sharing the cache take turns."""
    _DEBAND.mkdir(parents=True, exist_ok=True)
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    bathymetry = Bathymetry(
        surfaces / "etopo-2022", CACHE_DIR / "earth-sentinel2" / "etopo-ocean-masks.npy"
    )
    for quarter in QUARTERS:
        with _exclusive(_DEBAND / f".{quarter}.lock"):
            earth_deband.prepare(
                quarter,
                _rasters(quarter),
                surfaces / "sentinel2-observations" / quarter,
                LandMask(_water_mask(quarter)),
                bathymetry,
                _DEBAND,
                _deband_key(metadata, quarter),
                workers,
            )


def _frame(output: Path, index: int) -> Path:
    return output / f"{index + 1:02d}"


def _done(output: Path, index: int) -> Path:
    return output / f".{index + 1:02d}.done"


@contextmanager
def _exclusive(path: Path) -> Generator[None]:
    """Hold an flock on ``path``, which NFS shares between hosts."""
    with path.open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def _finished(output: Path, index: int, version: str) -> dict | None:
    """The stats a frame of this build recorded once complete."""
    try:
        done = json.loads(_done(output, index).read_text())
    except FileNotFoundError:
        return None
    return done if done["version"] == version else None


def _build_quarter(
    output: Path,
    level: int,
    version: str,
    block_workers: int,
    metadata: dict,
    index: int,
) -> None:
    """Build one frame and record its stats, unless another process, on any
    host, holds it."""
    with (output / f".{index + 1:02d}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("%s: built elsewhere", QUARTERS[index])
            return
        if _finished(output, index, version):
            return
        frame, caps = _build_frame(
            output, level, version, block_workers, metadata, index
        )
        _write_descriptor(
            _done(output, index),
            {"version": version, "map": asdict(frame), "caps": asdict(caps)},
        )


def _shared(metadata: dict) -> tuple[list[SentinelIndex], Bathymetry]:
    """What every frame reads: each quarter's mosaics with their seam
    corrections, and the bathymetry."""
    indexes = []
    for quarter in QUARTERS:
        deband = earth_deband.Deband.load(
            _DEBAND / f"{quarter}.npz", _deband_key(metadata, quarter)
        )
        if deband is None:
            raise ValueError(f"{quarter} has no seam corrections for these sources")
        indexes.append(SentinelIndex(_rasters(quarter), deband))
    bathymetry = Bathymetry(
        SOURCES_TEXTURES_DIR / "surfaces" / "etopo-2022",
        CACHE_DIR / "earth-sentinel2" / "etopo-ocean-masks.npy",
        _SPECULAR / MASK_FILE,
    )
    return indexes, bathymetry


# ``_shared`` as the parent of the quarter processes loaded it.
_inherited: tuple[list[SentinelIndex], Bathymetry] | None = None


def _inherit(shared: tuple[list[SentinelIndex], Bathymetry]) -> None:
    """Pool initializer. A forked process gets its arguments without
    pickling, so the quarter processes share the parent's pages."""
    global _inherited
    _inherited = shared


def _build_frame(
    output: Path,
    level: int,
    version: str,
    block_workers: int,
    metadata: dict,
    index: int,
) -> tuple[tiles.PyramidStats, tiles.PyramidStats]:
    """Build one quarter's map and caps; return their stats."""
    surfaces = SOURCES_TEXTURES_DIR / "surfaces"
    assert _inherited is not None
    indexes, bathymetry = _inherited
    quarter = QUARTERS[index]
    land = LandMask(_water_mask(quarter))
    alpha = _water_alpha(land)
    order = [(index + offset) % 4 for offset in (0, -1, 1, 2)]
    source = QuarterlyEarth(
        tuple(indexes[i] for i in order),
        bathymetry,
        land,
        AntarcticFill(surfaces),
        ArcticFill(surfaces / "modis-arctic", [QUARTERS[i] for i in order]),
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
        alpha_quality=config.EARTH_ALPHA_QUALITY,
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
                    alpha_quality=config.EARTH_ALPHA_QUALITY,
                ).build()
            )
    source.release()
    return frame, caps


def build(
    output: Path,
    level: int,
    metadata: dict,
    quarters: Sequence[int] = range(len(QUARTERS)),
    quarter_workers: int = _QUARTER_WORKERS,
    block_workers: int = _BLOCK_WORKERS,
    deband_workers: int = _DEBAND_WORKERS,
) -> None:
    """Build the frames ``quarters`` (indexes into ``QUARTERS``). Hosts may
    share ``output``: the last to complete a frame writes the descriptor."""
    version = tiles.signature_version(
        {
            "recipe": 9,
            "deband": earth_deband.RECIPE,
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
    lock = output.with_name(f".{output.name}.lock")

    def built() -> bool:
        return (
            descriptor.is_file()
            and json.loads(descriptor.read_text()).get("version") == version
        )

    output.mkdir(parents=True, exist_ok=True)
    with _exclusive(lock):
        if built():
            log.info("The %s pyramid is already built", output)
            return
        if any(output.iterdir()) and (
            not signature.is_file() or signature.read_text() != version
        ):
            raise ValueError(
                f"{output} contains a different build; use a new staging directory"
            )
        signature.write_text(version)

    pending = [index for index in quarters if not _finished(output, index, version)]
    if pending:
        _deband(metadata, deband_workers)
        with ProcessPoolExecutor(
            min(quarter_workers, len(pending)),
            mp_context=multiprocessing.get_context("fork"),
            initializer=_inherit,
            initargs=(_shared(metadata),),
        ) as pool:
            list(
                pool.map(
                    partial(
                        _build_quarter, output, level, version, block_workers, metadata
                    ),
                    pending,
                )
            )

    with _exclusive(lock):
        if built():
            return
        done = [_finished(output, index, version) for index in range(len(QUARTERS))]
        waiting = [QUARTERS[i] for i, frame in enumerate(done) if frame is None]
        if waiting:
            log.info("Left for other runs: %s", ", ".join(waiting))
            return
        _finish(output, level, metadata, version, [f for f in done if f])


def _finish(
    output: Path, level: int, metadata: dict, version: str, frames: list[dict]
) -> None:
    """Write the descriptor from every frame's stats and drop the saved
    progress."""
    combined = tiles.PyramidStats.empty(level)
    polar = tiles.PyramidStats.empty(level)
    for frame in frames:
        combined.add(tiles.PyramidStats(**frame["map"]))
        polar.add(tiles.PyramidStats(**frame["caps"]))
    info = {
        "id": "naif-399",
        "source": "https://dataspace.copernicus.eu/",
        "organisation": "Copernicus Sentinel-2",
        "attribution": (
            "Contains modified Copernicus Sentinel data 2025–2026 (Sentinel-2 "
            "quarterly mosaics); NASA MODIS MCD43A4 (Schaaf and Wang 2021) north "
            "of 82.8°N; NOAA NCEI ETOPO 2022; USGS LIMA and MODIS Mosaic of "
            "Antarctica; University of Bremen AMSR2 (Spreen, Kaleschke and "
            "Heygster 2008); © OpenStreetMap contributors (ODbL); contains "
            "modified Copernicus Land Monitoring Service information 2025–2026 "
            "(Water Bodies); GSHHG shorelines (Wessel and Smith 1996)."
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
        output / "metadata.json",
        _describe_sources(
            info,
            _water_alpha(LandMask(_water_mask(QUARTERS[0]))),
            metadata["water-mask"]["source_url"],
        ),
    )
    for index in range(len(QUARTERS)):
        folder = _frame(output, index)
        tiles.clear_state(folder)
        for name in tiles.CAP_FOLDERS:
            tiles.clear_state(folder / name)
        _done(output, index).unlink()
    log.info("Built the level %d Earth pyramid in %s", level, output)


def install(output: Path) -> None:
    """Serve the finished build in ``output``: it takes the place of the
    pyramid in the tile tree, its descriptor goes to the metadata mirror, and
    its frames become the sources of the tiers."""
    descriptor = output / "metadata.json"
    if not descriptor.is_file():
        raise ValueError(f"{output} holds no finished build")
    info = json.loads(descriptor.read_text())
    served = config.TILES_PROCESSED_DIR / info["id"]
    meta_path = mirror_path(config.TILES_METADATA_DIR / info["id"] / "metadata.json")
    for state in (output / ".earth-build", *output.glob(".*.lock")):
        state.unlink(missing_ok=True)
    # The old pyramid serves until the new one takes its place. The sweep of
    # the next tiles ingest deletes it.
    retired = served.with_name(f"{served.name}.retired")
    if served.exists():
        if retired.exists():
            shutil.rmtree(retired)
        served.rename(retired)
    output.rename(served)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    _write_descriptor(meta_path, info)
    (served / descriptor.name).unlink()
    log.info("Serving %s version %s from %s", info["id"], info["version"], served)
    earth_tiers.write_sources(served, info)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-level", type=int, choices=range(10), default=9)
    parser.add_argument("--wait-for-sources", action="store_true")
    parser.add_argument(
        "--quarters",
        type=int,
        nargs="+",
        choices=range(1, len(QUARTERS) + 1),
        default=range(1, len(QUARTERS) + 1),
        help="frames to build, 1 for the first quarter",
    )
    parser.add_argument("--quarter-workers", type=int, default=_QUARTER_WORKERS)
    parser.add_argument("--block-workers", type=int, default=_BLOCK_WORKERS)
    parser.add_argument("--deband-workers", type=int, default=_DEBAND_WORKERS)
    parser.add_argument(
        "--install",
        action="store_true",
        help="serve the finished build in --output in place of the current one",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.install:
        install(args.output)
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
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
        [quarter - 1 for quarter in args.quarters],
        args.quarter_workers,
        args.block_workers,
        args.deband_workers,
    )


if __name__ == "__main__":
    main()
