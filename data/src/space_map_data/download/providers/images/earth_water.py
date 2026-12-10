"""Build Earth's water mask from OpenStreetMap coastlines and JRC Global
Surface Water.

The mask feeds the ``cylindrical_specular`` texture entry. The renderer uses
it as a roughness map. A bathymetry threshold has no inland water and reads
shallow banks (the Bahamas, the Florida shelf, the Persian Gulf) as land.

The coastline archive and the 504 surface-water tiles are pulled and
rasterised locally (see ``water_mask``). Global Surface Water v1.5 is a frozen
release, so only the OSM extract expires.

Licensing: OSM water polygons are ODbL, Global Surface Water free of
restriction with a citation of Pekel et al. 2016. Both are attributed through
the manifest at ``constants/manifests/textures/specular/earth/``, beside
Titan's.

On-disk layout::

    sources/textures/specular/earth/vectors/water-polygons-split-4326/…
    sources/textures/specular/earth/surface-water/*.tif   occurrence tiles
    sources/textures/specular/earth/water-mask.tif        full mask, for the tiles
    sources/textures/specular/earth/water-mask.png        reduced mask, for the tiers
    sources/textures/specular/earth/metadata.json
"""

import json
import logging
import os
import zipfile
from datetime import timedelta

import httpx

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from .water_mask import (
    render_water_mask,
    surface_water_tile_name,
    surface_water_tiles,
)

logger = logging.getLogger(__name__)

MASK_FILE = "water-mask.png"
TILES_MASK_FILE = "water-mask.tif"
ARCHIVE_TIMEOUT_S = 900.0

COASTLINE_KEY = "water-polygons-split-4326"
COASTLINE_URL = (
    "https://osmdata.openstreetmap.de/download/water-polygons-split-4326.zip"
)
# Relative to the extraction root.
COASTLINE_LAYER = "water-polygons-split-4326/water_polygons.shp"
COASTLINE_PAGE = "https://osmdata.openstreetmap.de/data/water-polygons.html"
MIN_ARCHIVE_BYTES = 10 * 1024 * 1024

SURFACE_WATER_URL = (
    "https://s3.waw4-1.cloudferro.com/swift/v1/global-surface-water/"
    "download2024/Aggregated/VER1-5/occurrence/"
)
SURFACE_WATER_PAGE = "https://global-surface-water.appspot.com/download"
# The smallest tiles, open ocean only, are about 11 MB.
MIN_TILE_BYTES = 1024 * 1024


class EarthWaterDownloader(Downloader):
    """Fetch the coastlines and surface-water tiles and rasterise Earth's water mask."""

    name = PROVIDERS.EARTH_WATER
    # A rebuild of the mask takes about an hour, so it runs once a year.
    max_age = timedelta(days=365)

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        # Beside Titan's hand-downloaded specular map — same texture type, same
        # manifest tree. The sources sit under the body dir rather than a
        # sibling: only `file` in the manifest is read, so the subdirectories
        # are invisible to the texture pipeline.
        self.out_dir = SOURCES_TEXTURES_DIR / "specular" / "earth"
        self.vectors_dir = self.out_dir / "vectors"
        self.coastlines = self.vectors_dir / COASTLINE_LAYER
        self.surface_water_dir = self.out_dir / "surface-water"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        if not super().is_complete(limit):
            return False
        metadata = json.loads(self.metadata_file.read_text())
        return (
            metadata.get("surface_water_source") == SURFACE_WATER_URL
            and (self.out_dir / MASK_FILE).is_file()
            and (self.out_dir / TILES_MASK_FILE).is_file()
        )

    def _fetch_coastlines(self) -> None:
        """Download and extract the coastline archive, unless it is on disk and current."""
        if self._is_fresh(self.coastlines):
            logger.info("%s already extracted", COASTLINE_KEY)
            return

        # Written beside the target and moved on success so an interrupted run
        # cannot leave a truncated zip that extracts to a partial layer.
        archive = self.vectors_dir / f"{COASTLINE_KEY}.zip"
        partial = archive.with_suffix(".partial")
        self.vectors_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Downloading %s...", COASTLINE_KEY)
        written = 0
        with self.client.stream(
            "GET", COASTLINE_URL, timeout=ARCHIVE_TIMEOUT_S
        ) as resp:
            if resp.status_code in (403, 404):
                raise DownloadError(f"{COASTLINE_KEY}: HTTP {resp.status_code}")
            resp.raise_for_status()
            with partial.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1 << 20):
                    fh.write(chunk)
                    written += len(chunk)
        if written < MIN_ARCHIVE_BYTES:
            partial.unlink(missing_ok=True)
            raise DownloadError(
                f"{COASTLINE_KEY}: {written} bytes, expected an archive"
            )

        partial.replace(archive)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(self.vectors_dir)
        # Every later run reads the extracted shapefile.
        archive.unlink()
        if not self.coastlines.exists():
            raise DownloadError(
                f"{COASTLINE_KEY}: {COASTLINE_LAYER} missing after extract"
            )
        logger.info("Extracted %s (%.0f MB downloaded)", COASTLINE_KEY, written / 1e6)

    def _fetch_surface_water(self) -> None:
        """Download every Global Surface Water occurrence tile not yet on disk."""
        self.surface_water_dir.mkdir(parents=True, exist_ok=True)
        tiles = surface_water_tiles()
        fetched = 0
        for west, north in tiles:
            name = surface_water_tile_name(west, north)
            path = self.surface_water_dir / name
            if path.exists():
                continue
            partial = path.with_name(f".{name}")
            with self.client.stream(
                "GET", SURFACE_WATER_URL + name, timeout=ARCHIVE_TIMEOUT_S
            ) as resp:
                if resp.status_code in (403, 404):
                    raise DownloadError(f"{name}: HTTP {resp.status_code}")
                resp.raise_for_status()
                with partial.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1 << 20):
                        fh.write(chunk)
                    # Unwritten NFS pages count against a capped run's memory.
                    fh.flush()
                    os.fsync(fh.fileno())
            if partial.stat().st_size < MIN_TILE_BYTES:
                partial.unlink()
                raise DownloadError(f"{name}: too small for an occurrence tile")
            partial.replace(path)
            fetched += 1
            if fetched % 20 == 0:
                logger.info("surface water: %d tiles fetched", fetched)
        logger.info("surface water: %d of %d tiles fetched", fetched, len(tiles))

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        self._fetch_coastlines()
        self._fetch_surface_water()

        render_water_mask(
            ocean=self.coastlines,
            surface_water=self.surface_water_dir,
            tiles_path=self.out_dir / TILES_MASK_FILE,
            tier_path=self.out_dir / MASK_FILE,
        )
        self._save_metadata(
            COASTLINE_PAGE,
            record_count=2,
            complete=True,
            surface_water_source=SURFACE_WATER_URL,
            layers={
                COASTLINE_KEY: COASTLINE_PAGE,
                "global-surface-water-occurrence": SURFACE_WATER_PAGE,
            },
        )
