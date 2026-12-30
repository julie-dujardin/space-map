"""Download the daily AMSR2 sea-ice concentration of both poles.

University of Bremen, ASI algorithm v5.4 on AMSR2 swaths, gridded daily at
3.125 km. One day in three is read from 2025-10-01 to 2026-09-30, the four
quarters of the Sentinel-2 colour map (122 days, both hemispheres, about
170 MB).

Files come as GeoTIFF from
``https://data.seaice.uni-bremen.de/amsr2/asi_daygrid_swath/<h>3125/<year>/<mon>/<Arctic|Antarctic>3125/``
(checked 2026-12-08). ``<h>`` is ``n`` or ``s``, ``<mon>`` is ``oct``, ``nov`` and so on.

Grid: uint8, NSIDC polar stereographic, 3125 m pixels, upper-left tiepoint in
the file.

- North: EPSG:3413, 2432 columns × 3584 rows, tiepoint (-3850000, 5850000).
- South: EPSG:3976, 2528 columns × 2656 rows, tiepoint (-3950000, 4350000).

Values: 0–100 is the concentration in percent. 120 is land, and in the north
it also fills the small hole around the pole. No other value occurs.

Licence: CC BY 4.0. Credit: Spreen, Kaleschke and Heygster 2008, "Sea ice
remote sensing using AMSR-E 89 GHz channels", J. Geophys. Res. 113, C02S03.

On-disk layout::

    sources/textures/surfaces/sea-ice/<north|south>/asi-AMSR2-<n|s>3125-<YYYYMMDD>-v5.4.tif
    sources/textures/surfaces/sea-ice/metadata.json
"""

import logging
import os
import time
from datetime import date, timedelta
from pathlib import Path

import httpx

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    transient_wait,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

BASE_URL = "https://data.seaice.uni-bremen.de/amsr2/asi_daygrid_swath"
FIRST_DAY = date(2025, 10, 1)
LAST_DAY = date(2026, 9, 30)
STEP_DAYS = 3
VERSION = "v5.4"
# (directory in the output, grid prefix, folder of the region)
HEMISPHERES = (("north", "n3125", "Arctic3125"), ("south", "s3125", "Antarctic3125"))
MONTHS = [
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
]
ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 30.0
CREDIT = (
    "Spreen, Kaleschke and Heygster 2008, University of Bremen (ASI, AMSR2), CC BY 4.0"
)


def days() -> list[date]:
    """Every third day of the span, starting on its first."""
    n = (LAST_DAY - FIRST_DAY).days // STEP_DAYS + 1
    return [FIRST_DAY + timedelta(STEP_DAYS * i) for i in range(n)]


def file_url(grid: str, region: str, day: date) -> str:
    return (
        f"{BASE_URL}/{grid}/{day.year}/{MONTHS[day.month - 1]}/{region}/"
        f"asi-AMSR2-{grid}-{day:%Y%m%d}-{VERSION}.tif"
    )


def write_whole(path: Path, body: bytes) -> None:
    partial = path.with_name(f".{path.name}")
    with partial.open("wb") as fh:
        fh.write(body)
        # Unwritten NFS pages count against a capped run's memory.
        fh.flush()
        os.fsync(fh.fileno())
    partial.replace(path)


def fetch_tiff(client: httpx.Client, url: str) -> bytes | None:
    """The body, or None where the day has no file."""
    reason, wait = "", RETRY_PAUSE_SECONDS
    for attempt in range(1, ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(wait)
        wait = RETRY_PAUSE_SECONDS
        try:
            resp = client.get(url, timeout=120.0)
        except httpx.TransportError as exc:
            reason = type(exc).__name__
        else:
            if resp.status_code == 404:
                return None
            if (pause := transient_wait(resp, wait)) is not None:
                reason, wait = f"HTTP {resp.status_code}", pause
            else:
                resp.raise_for_status()
                # TIFF byte-order mark. A busy server sends an HTML page.
                if resp.content[:2] in (b"II", b"MM"):
                    return resp.content
                if not resp.content.lstrip().startswith(b"<"):
                    raise DownloadError(f"{url} is not a TIFF")
                reason = "busy"
        logger.warning("%s: %s", url, reason)
    raise DownloadError(f"{url} did not answer: {reason}")


class EarthSeaIceDownloader(Downloader):
    """Fetch the ASI concentration GeoTIFF of every third day, per hemisphere."""

    name = PROVIDERS.EARTH_SEA_ICE
    title = "Sea ice concentration of Earth"
    page_url = "https://seaice.uni-bremen.de/sea-ice-concentration/amsre-amsr2/"
    observers = (Observer(id=spacecraft_ids.GCOM_W1, instrument="AMSR2"),)

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_TEXTURES_DIR / "surfaces" / "sea-ice"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        wanted = days() if limit is None else days()[:limit]
        written, missing, present = 0, [], 0
        have: dict[str, set[date]] = {}
        for hemisphere, grid, region in HEMISPHERES:
            folder = self.out_dir / hemisphere
            folder.mkdir(exist_ok=True)
            have[hemisphere] = set()
            for day in wanted:
                path = folder / f"asi-AMSR2-{grid}-{day:%Y%m%d}-{VERSION}.tif"
                if path.exists() and not force:
                    present += 1
                    have[hemisphere].add(day)
                    continue
                body = fetch_tiff(self.client, file_url(grid, region, day))
                if body is None:
                    missing.append(f"{hemisphere}/{day}")
                    continue
                write_whole(path, body)
                written += 1
                have[hemisphere].add(day)
            if len(have[hemisphere]) * 2 < len(wanted):
                raise DownloadError(
                    f"{self.name}: {hemisphere} has {len(have[hemisphere])} of "
                    f"{len(wanted)} days"
                )
        logger.info(
            "%s: %d written, %d present, %d missing",
            self.name,
            written,
            present,
            len(missing),
        )
        self._save_metadata(
            BASE_URL,
            record_count=len(set.intersection(*have.values())),
            complete=limit is None and not missing,
            first_day=FIRST_DAY.isoformat(),
            last_day=LAST_DAY.isoformat(),
            step_days=STEP_DAYS,
            missing=missing,
            credit=CREDIT,
        )
