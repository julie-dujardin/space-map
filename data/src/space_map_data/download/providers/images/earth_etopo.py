"""Download NOAA ETOPO elevation for the Earth colour pyramid's open-ocean mask."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
import tifffile

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError, transient_wait
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from .texture_files import write_synced

logger = logging.getLogger(__name__)

SOURCE_URL = (
    "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/15s/"
    "15s_surface_elev_gtif/"
)
DOI = "10.25921/fd45-gt74"
TILE_DEGREES = 15
ARC_SECONDS = 15
TILE_PIXELS = TILE_DEGREES * 3600 // ARC_SECONDS
ATTEMPTS = 4
WORKERS = 6


def tile_names() -> list[str]:
    return [
        f"ETOPO_2022_v1_15s_{'S' if north < 0 else 'N'}{abs(north):02d}"
        f"{'W' if west < 0 else 'E'}{abs(west):03d}_surface.tif"
        for north in range(-90 + TILE_DEGREES, 91, TILE_DEGREES)
        for west in range(-180, 180, TILE_DEGREES)
    ]


class EarthEtopoDownloader(Downloader):
    name = PROVIDERS.EARTH_ETOPO

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = SOURCES_TEXTURES_DIR / "surfaces" / "etopo-2022"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        return super().is_complete(limit) and all(
            (self.out_dir / name).is_file() for name in tile_names()[:limit]
        )

    def _fetch(self, path: Path) -> None:
        partial = path.with_name(f".{path.name}")
        delay = 0.0
        for attempt in range(ATTEMPTS):
            time.sleep(delay)
            delay = 8.0
            try:
                with self.client.stream(
                    "GET", SOURCE_URL + path.name, timeout=120
                ) as response:
                    retry = transient_wait(response, delay)
                    if retry is not None and attempt < ATTEMPTS - 1:
                        delay = retry
                        continue
                    response.raise_for_status()
                    with partial.open("wb") as file:
                        write_synced(response.iter_bytes(1 << 20), file)
            except httpx.TransportError:
                if attempt < ATTEMPTS - 1:
                    continue
                raise

            try:
                with tifffile.TiffFile(partial) as tiff:
                    if tiff.pages.first.shape != (TILE_PIXELS, TILE_PIXELS):
                        raise DownloadError(
                            f"Unexpected ETOPO tile dimensions: {path.name}"
                        )
            except (tifffile.TiffFileError, IndexError) as error:
                raise DownloadError(f"Invalid ETOPO GeoTIFF: {path.name}") from error
            partial.replace(path)
            return

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        names = tile_names()
        selected = [self.out_dir / name for name in names[:limit]]
        pending = [path for path in selected if force or not path.is_file()]
        logger.info(
            "%s: %d of %d tiles to fetch", self.name, len(pending), len(selected)
        )
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            fetched = pool.map(self._fetch, pending, buffersize=WORKERS)
            for index, _ in enumerate(fetched, 1):
                if index % 20 == 0 or index == len(pending):
                    logger.info("%s: %d of %d fetched", self.name, index, len(pending))
        self._save_metadata(
            SOURCE_URL,
            record_count=len(selected),
            complete=len(selected) == len(names),
            resolution_arc_seconds=ARC_SECONDS,
            doi=DOI,
            credit="NOAA National Centers for Environmental Information",
        )
