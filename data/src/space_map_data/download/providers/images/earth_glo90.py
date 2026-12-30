"""Download the Copernicus DEM GLO-90 tiles and merge them into Earth's land
heights (see ``land_heights``), with the sea from the OSM water polygons that
``earth_water`` fetches.

Only the height layer of each 1° tile; the bucket's auxiliary masks stay
behind. Writes:
    sources/textures/displacement/earth/glo90/<tile>.tif
    sources/textures/displacement/earth/glo90/tileList.txt
    sources/textures/displacement/earth/earth-land-heights.tif     for the tiles
    sources/textures/displacement/earth/earth-land-heights-1m.tif  for the tiers
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
import tifffile

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    require_inputs,
    transient_wait,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from .earth_water import COASTLINE_LAYER
from .land_heights import render_land_heights, tile_cell
from .texture_files import write_synced

logger = logging.getLogger(__name__)

BUCKET_URL = "https://copernicus-dem-90m.s3.amazonaws.com/"
TILE_LIST = "tileList.txt"
FULL_FILE = "earth-land-heights.tif"
TIER_FILE = "earth-land-heights-1m.tif"
WATER_POLYGONS = (
    SOURCES_TEXTURES_DIR / "specular" / "earth" / "vectors" / COASTLINE_LAYER
)
TILE_ROWS = 1200
# A public bucket: two connections and about 4 MB/s between them.
WORKERS = 2
BYTES_PER_SECOND = 4_000_000
CHUNK_BYTES = 1 << 16
ATTEMPTS = 6
RETRY_PAUSE_SECONDS = 30.0
CREDIT = (
    "Produced using Copernicus WorldDEM-90 © DLR e.V. 2010-2014 and © Airbus "
    "Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European "
    "Union and ESA; all rights reserved"
)


class Pace:
    """Spaces byte counts shared by several threads to ``rate`` per second."""

    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.lock = threading.Lock()
        self.due = time.monotonic()

    def take(self, count: int) -> None:
        with self.lock:
            now = time.monotonic()
            # No credit for idle time, so a pause is never followed by a burst.
            self.due = max(self.due, now) + count / self.rate
            wait = self.due - now
        time.sleep(wait)


def _check_tile(path: Path, name: str) -> None:
    try:
        with tifffile.TiffFile(path) as tiff:
            rows = tiff.pages.first.shape[0]
    except (tifffile.TiffFileError, IndexError) as error:
        raise DownloadError(f"Invalid GLO-90 GeoTIFF: {name}") from error
    if rows != TILE_ROWS:
        raise DownloadError(f"Unexpected GLO-90 tile rows: {name}")


class EarthGlo90Downloader(Downloader):
    name = PROVIDERS.EARTH_GLO90
    title = "Copernicus DEM GLO-90"
    page_url = "https://registry.opendata.aws/copernicus-dem/"
    observers = (Observer(id=spacecraft_ids.TANDEM_X, instrument="X-band SAR"),)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = SOURCES_TEXTURES_DIR / "displacement" / "earth" / "glo90"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.pace = Pace(BYTES_PER_SECOND)

    @property
    def merged(self) -> tuple[Path, Path]:
        """The full and the tier grid of land heights."""
        return self.out_dir.parent / FULL_FILE, self.out_dir.parent / TIER_FILE

    def is_complete(self, limit: int | None) -> bool:
        return super().is_complete(limit) and all(p.is_file() for p in self.merged)

    def tile_names(self) -> list[str]:
        path = self.out_dir / TILE_LIST
        if not path.is_file():
            response = self.client.get(BUCKET_URL + TILE_LIST, timeout=120)
            response.raise_for_status()
            part = path.with_name(f".{path.name}")
            part.write_text(response.text)
            part.replace(path)
        return path.read_text().split()

    def _fetch(self, path: Path) -> bool:
        """Fetch one tile; a tile that keeps failing is logged and left for the
        next run, so one bad file does not stop hours of others."""
        try:
            self._fetch_once(path)
        except (DownloadError, httpx.HTTPError) as error:
            logger.error("%s: %s", path.name, error)
            return False
        return True

    def _fetch_once(self, path: Path) -> None:
        partial = path.with_name(f".{path.name}.part")
        for attempt in range(ATTEMPTS):
            try:
                with self.client.stream(
                    "GET", f"{BUCKET_URL}{path.stem}/{path.stem}.tif", timeout=120
                ) as r:
                    wait = transient_wait(r, RETRY_PAUSE_SECONDS)
                    if wait is not None and attempt < ATTEMPTS - 1:
                        logger.warning("%s: HTTP %d, waiting", path.name, r.status_code)
                        time.sleep(wait * (attempt + 1))
                        continue
                    r.raise_for_status()
                    expected = int(r.headers["content-length"])
                    with partial.open("wb") as file:
                        written = write_synced(self._paced(r), file)
            except httpx.TransportError as error:
                if attempt == ATTEMPTS - 1:
                    raise
                logger.warning("%s: %s, retrying", path.name, error)
                time.sleep(RETRY_PAUSE_SECONDS * (attempt + 1))
                continue
            try:
                if written != expected:
                    raise DownloadError(f"{path.name}: {written} of {expected} bytes")
                _check_tile(partial, path.name)
            except DownloadError:
                partial.unlink()
                raise
            partial.replace(path)
            return

    def _paced(self, response: httpx.Response):
        for chunk in response.iter_bytes(CHUNK_BYTES):
            self.pace.take(len(chunk))
            yield chunk

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        names = self.tile_names()
        selected = [self.out_dir / f"{name}.tif" for name in names[:limit]]
        pending = [path for path in selected if force or not path.is_file()]
        failed = 0
        logger.info(
            "%s: %d of %d tiles to fetch", self.name, len(pending), len(selected)
        )
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            fetched = pool.map(self._fetch, pending, buffersize=WORKERS)
            for index, ok in enumerate(fetched, 1):
                failed += not ok
                if index % 200 == 0 or index == len(pending):
                    logger.info(
                        "%s: %d of %d fetched, %d failed",
                        self.name,
                        index,
                        len(pending),
                        failed,
                    )
        complete = failed == 0 and len(selected) == len(names)
        if complete:
            require_inputs([WATER_POLYGONS])
            full, tier = self.merged
            render_land_heights(
                tiles={tile_cell(path.stem): path for path in selected},
                water=WATER_POLYGONS,
                full_path=full,
                tier_path=tier,
            )
        self._save_metadata(
            BUCKET_URL,
            record_count=len(selected),
            complete=complete,
            credit=CREDIT,
        )
