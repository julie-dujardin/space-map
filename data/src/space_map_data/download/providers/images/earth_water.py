"""Build Earth's water masks, one per quarter of the colour map, from
OpenStreetMap coastlines and the Copernicus Water Bodies.

The masks are the alpha of the quarterly colour tiles, which the renderer
reads as specular. The OSM water polygons give the sea and the coastline. The
Copernicus Land Monitoring Service Water Bodies (global, 100 m, monthly, from
Sentinel-2) give inland water: a frame's mask has water where any month of
its quarter saw it. That product masks the sea out, so the two do not overlap.

Licensing: OSM water polygons are ODbL. The Water Bodies are free and open,
credited as "Contains modified Copernicus Land Monitoring Service
information". Both are attributed through the manifest at
``constants/manifests/textures/specular/earth/``.

Credentials: the CDSE S3 key pair, as for ``earth_sentinel2``.

On-disk layout::

    sources/textures/specular/earth/vectors/water-polygons-split-4326/…
    sources/textures/specular/earth/clms-water/<YYYY-MM>/c_gls_WB100-WB_….tiff
    sources/textures/specular/earth/water-mask-<quarter>.tif   a frame's mask, for the tiles
    sources/textures/specular/earth/water-mask.png             the year's mask, for the tiers
    sources/textures/specular/earth/metadata.json
"""

import hashlib
import json
import logging
import os
import time
import zipfile
from datetime import timedelta
from pathlib import Path

import httpx

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from .earth_sentinel2 import BUCKET, QUARTERS, cdse_s3
from .water_mask import render_water_masks

logger = logging.getLogger(__name__)

MASK_FILE = "water-mask.png"
QUARTER_MASK_FILE = "water-mask-{quarter}.tif"
ARCHIVE_TIMEOUT_S = 900.0

COASTLINE_KEY = "water-polygons-split-4326"
COASTLINE_URL = (
    "https://osmdata.openstreetmap.de/download/water-polygons-split-4326.zip"
)
# Relative to the extraction root.
COASTLINE_LAYER = "water-polygons-split-4326/water_polygons.shp"
COASTLINE_PAGE = "https://osmdata.openstreetmap.de/data/water-polygons.html"
MIN_ARCHIVE_BYTES = 10 * 1024 * 1024

WATER_BODIES_KEY = "clms-water-bodies-100m-monthly"
WATER_BODIES_PAGE = "https://doi.org/10.2909/86c14646-c0b6-4b82-a82f-cbb23b331743"
WATER_BODIES_PREFIX = "CLMS/bio-geophysical/water_bodies/wb_global_100m_monthly_v1/"
# One connection at this rate: CDSE allows few, and the files are not urgent.
WATER_BODIES_BYTES_PER_S = 5 << 20


def quarter_months(quarter: str) -> list[str]:
    """``2026-Q1`` → ``["2026-01", "2026-02", "2026-03"]``."""
    year, number = quarter.split("-Q")
    first = 3 * int(number) - 2
    return [f"{year}-{month:02d}" for month in range(first, first + 3)]


def water_bodies_key(month: str) -> str:
    """The S3 key of the Water Bodies layer of ``YYYY-MM``."""
    stamp = month.replace("-", "") + "010000"
    product = f"c_gls_WB100_{stamp}_GLOBE_S2_V1.0.1"
    return (
        f"{WATER_BODIES_PREFIX}{month.replace('-', '/')}/01/{product}_cog/"
        f"c_gls_WB100-WB_{stamp}_GLOBE_S2_V1.0.1.tiff"
    )


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


class EarthWaterDownloader(Downloader):
    """Fetch the coastlines and the monthly Water Bodies, and rasterise
    Earth's quarterly water masks."""

    name = PROVIDERS.EARTH_WATER
    # The OSM extract changes; a rebuild of the masks takes hours.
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
        self.water_bodies_dir = self.out_dir / "clms-water"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        if not super().is_complete(limit):
            return False
        masks = json.loads(self.metadata_file.read_text()).get("masks", {})
        return (
            masks.keys() == QUARTERS.keys()
            and all((self.out_dir / mask["file"]).is_file() for mask in masks.values())
            and (self.out_dir / MASK_FILE).is_file()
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

    def _fetch_water_bodies(self) -> dict[str, list[Path]]:
        """Download the Water Bodies layer of every month of the quarters that
        is not on disk; return each quarter's files."""
        s3 = None
        files = {}
        for quarter in QUARTERS:
            files[quarter] = []
            for month in quarter_months(quarter):
                key = water_bodies_key(month)
                path = self.water_bodies_dir / month / key.rsplit("/", 1)[1]
                files[quarter].append(path)
                if path.exists():
                    continue
                s3 = s3 or cdse_s3(str(self.client.headers.get("User-Agent", "")))
                self._fetch_object(s3, key, path)
        return files

    def _fetch_object(self, s3, key: str, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(f".{path.name}")
        response = s3.get_object(Bucket=BUCKET, Key=key)
        size = response["ContentLength"]
        started = time.monotonic()
        written = 0
        with partial.open("wb") as fh:
            for chunk in response["Body"].iter_chunks(1 << 20):
                fh.write(chunk)
                written += len(chunk)
                ahead = written / WATER_BODIES_BYTES_PER_S - (
                    time.monotonic() - started
                )
                if ahead > 0:
                    time.sleep(ahead)
            # Unwritten NFS pages count against a capped run's memory.
            fh.flush()
            os.fsync(fh.fileno())
        if written != size:
            partial.unlink()
            raise DownloadError(f"{path.name}: {written} of {size} bytes")
        partial.replace(path)
        logger.info(
            "%s: %.0f MB in %.0f s", path.name, size / 1e6, time.monotonic() - started
        )

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        self._fetch_coastlines()
        months = self._fetch_water_bodies()
        masks = {
            quarter: self.out_dir / QUARTER_MASK_FILE.format(quarter=quarter)
            for quarter in QUARTERS
        }
        render_water_masks(
            ocean=self.coastlines,
            months=months,
            masks=masks,
            tier_path=self.out_dir / MASK_FILE,
        )
        self._save_metadata(
            COASTLINE_PAGE,
            record_count=len(masks),
            complete=True,
            # The build of the colour tiles takes its version from these.
            masks={
                quarter: {"file": path.name, "sha256": _sha256(path)}
                for quarter, path in masks.items()
            },
            layers={
                COASTLINE_KEY: COASTLINE_PAGE,
                WATER_BODIES_KEY: WATER_BODIES_PAGE,
            },
        )
