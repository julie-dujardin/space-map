"""Download MODIS colour of Earth's land beyond Sentinel-2's northern reach.

Sentinel-2's swath ends near 82.8°N, short of northern Greenland and
Ellesmere Island (about 23 000 km² of land up to 83.7°N). MODIS sees them
every day. MCD43A4 v061 is its daily nadir BRDF-adjusted surface reflectance
at 500 m, each day from the 16 days around it; the Planetary Computer serves
it as cloud-optimised GeoTIFFs per sinusoidal tile and band, no account
needed (a SAS token from its API signs the reads). Tiles h16v00 and h17v00
hold the land north of 82°N from 95°W to 0°.

For each quarter of the Sentinel-2 map, every eighth day is read: red,
green and blue (bands 1, 4 and 3, about 3 MB each a tile) and their
mandatory quality. Each cell keeps its colour on the day of median brightness
among those with a full or magnitude inversion in all three bands, on a
500 m EPSG:3413 grid, and the hue of the cells around it. About
120 MB a quarter are read.

Licence: NASA EOSDIS data, free of restrictions. Credit: Schaaf and Wang
2021, MCD43A4 v061, NASA EOSDIS LP DAAC, doi:10.5067/MODIS/MCD43A4.061.

On-disk layout::

    sources/textures/surfaces/modis-arctic/<quarter>.tif
    sources/textures/surfaces/modis-arctic/metadata.json

A quarter file is int16 red, green and blue reflectance ×10 000, planar,
-32768 where no day qualifies, in EPSG:3413 with the upper-left corner as
tiepoint.
"""

import io
import logging
import os
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import tifffile
from pyproj import Transformer
from scipy import ndimage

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


class _FillTag(logging.Filter):
    """Drops tifffile's warning on every MCD43A4 band: its GDAL_NODATA,
    32767, does not fit int16. FILL stands for it."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "GDAL_NODATA" not in record.getMessage()


logging.getLogger("tifffile").addFilter(_FillTag())

STAC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_TOKEN = (
    "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/"
    "modis-061-cogs"
)
COLLECTION = "modis-43A4-061"
# The first day of each quarter of the Sentinel-2 map, and the day after it.
QUARTERS = {
    "2025-Q4": (date(2025, 10, 1), date(2026, 1, 1)),
    "2026-Q1": (date(2026, 1, 1), date(2026, 4, 1)),
    "2026-Q2": (date(2026, 4, 1), date(2026, 7, 1)),
    "2026-Q3": (date(2026, 7, 1), date(2026, 10, 1)),
}
TILES = (16, 17)
STEP_DAYS = 8
# Red, green, blue.
BANDS = (1, 4, 3)
# Full and magnitude inversions.
GOOD_QUALITY = 1
# Cells over which each band's share of the brightness is averaged.
HUE_SIGMA_CELLS = 1.5
FILL = 32767
NODATA = -32768
# The sinusoidal grid of MODIS land tiles.
SINUSOIDAL = "+proj=sinu +R=6371007.181 +units=m"
TILE_M = 1111950.519667
TILE_PIXELS = 2400
WEST_M, NORTH_M = -20015109.354, 10007554.677
# 500 m EPSG:3413 cells over 82–84°N from 95°W to 0°.
STEP_M = 500.0
GRID = (-700_000.0, -400_000.0, 650_000.0, -900_000.0)  # west, north, east, south
ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 30.0
# One connection; Azure would serve tens of MB/s.
BYTES_PER_SECOND = 4_000_000
CREDIT = "Schaaf and Wang 2021, MODIS MCD43A4 v061, NASA EOSDIS LP DAAC"


def quarter_days(quarter: str) -> list[date]:
    first, after = QUARTERS[quarter]
    return [
        first + timedelta(days) for days in range(0, (after - first).days, STEP_DAYS)
    ]


def grid_cells() -> tuple[np.ndarray, np.ndarray]:
    """Longitude and latitude of the centres of the output grid."""
    west, north, east, south = GRID
    x = west + (np.arange(round((east - west) / STEP_M)) + 0.5) * STEP_M
    y = north - (np.arange(round((north - south) / STEP_M)) + 0.5) * STEP_M
    xs, ys = np.meshgrid(x, y)
    return Transformer.from_crs(3413, 4326, always_xy=True).transform(xs, ys)


def tile_pixels(
    lon: np.ndarray, lat: np.ndarray, h: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rows and columns of tile ``h`` of row 0 under each point, and which
    points it holds."""
    x, y = Transformer.from_crs(4326, SINUSOIDAL, always_xy=True).transform(lon, lat)
    size = TILE_M / TILE_PIXELS
    cols = np.floor((x - WEST_M - h * TILE_M) / size).astype(np.int32)
    rows = np.floor((NORTH_M - y) / size).astype(np.int32)
    inside = (cols >= 0) & (cols < TILE_PIXELS) & (rows >= 0) & (rows < TILE_PIXELS)
    return rows.clip(0, TILE_PIXELS - 1), cols.clip(0, TILE_PIXELS - 1), inside


def composite(days: list[np.ndarray]) -> np.ndarray:
    """Each cell's colour on its day of median brightness among the days that
    have it, from per-day arrays of (band, row, column) with NODATA where a
    day does not qualify. A median per band would mix days into colours no
    day had."""
    stack = np.stack(days)
    seen = (stack != NODATA).all(axis=1)
    brightness = np.where(seen, stack.sum(axis=1, dtype=np.float32), np.inf)
    order = np.argsort(brightness, axis=0)
    middle = (np.maximum(seen.sum(axis=0), 1) - 1) // 2
    day = np.take_along_axis(order, middle[None], axis=0)[0]
    out = np.take_along_axis(stack, day[None, None], axis=0)[0]
    return _smooth_hue(out, seen.any(axis=0))


def _smooth_hue(colour: np.ndarray, seen: np.ndarray) -> np.ndarray:
    """``colour`` with each cell's brightness and its neighbourhood's share of
    each band: inversions under a low sun leave the bands of single cells
    noisy against one another."""
    values = np.where(seen, colour, 0).astype(np.float32)
    brightness = values.sum(axis=0)
    total = ndimage.gaussian_filter(brightness, HUE_SIGMA_CELLS)
    out = np.full(colour.shape, NODATA, dtype=np.int16)
    for band in range(colour.shape[0]):
        share = np.divide(
            ndimage.gaussian_filter(values[band], HUE_SIGMA_CELLS),
            total,
            out=np.zeros_like(total),
            where=total > 0,
        )
        out[band][seen] = np.rint(share * brightness)[seen].clip(0, 10000)
    return out


def write_quarter(path: Path, pixels: np.ndarray) -> None:
    west, north, _, _ = GRID
    keys = (1, 1, 0, 2) + (1024, 0, 1, 1) + (3072, 0, 1, 3413)
    partial = path.with_name(f".{path.name}")
    with partial.open("wb") as fh:
        tifffile.imwrite(
            fh,
            pixels,
            photometric="minisblack",
            planarconfig="separate",
            tile=(512, 512),
            compression="zlib",
            predictor=True,
            extratags=[
                (33550, "d", 3, (STEP_M, STEP_M, 0.0), True),
                (33922, "d", 6, (0.0, 0.0, 0.0, west, north, 0.0), True),
                (34735, "H", len(keys), keys, True),
            ],
        )
        fh.flush()
        os.fsync(fh.fileno())
    partial.replace(path)


class EarthModisDownloader(Downloader):
    """Fetch MCD43A4 days of each quarter and keep their median colour per cell."""

    name = PROVIDERS.EARTH_MODIS
    title = "MODIS surface reflectance (MCD43A4 v061)"
    page_url = "https://doi.org/10.5067/MODIS/MCD43A4.061"
    observers = (
        Observer(id=spacecraft_ids.TERRA, instrument="MODIS"),
        Observer(id=spacecraft_ids.AQUA, instrument="MODIS"),
    )

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_TEXTURES_DIR / "surfaces" / "modis-arctic"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        reason, wait = "", RETRY_PAUSE_SECONDS
        for attempt in range(1, ATTEMPTS + 1):
            if attempt > 1:
                time.sleep(wait)
            wait = RETRY_PAUSE_SECONDS
            try:
                resp = self.client.request(method, url, timeout=120.0, **kwargs)
            except httpx.TransportError as exc:
                reason = type(exc).__name__
            else:
                if (pause := transient_wait(resp, wait)) is None:
                    return resp.raise_for_status()
                reason, wait = f"HTTP {resp.status_code}", pause
            logger.warning("%s: %s", url, reason)
        raise DownloadError(f"{url} did not answer: {reason}")

    def _items(self, quarter: str, h: int) -> dict[date, dict]:
        """The quarter's items of tile ``h``, by day."""
        first, after = QUARTERS[quarter]
        body = {
            "collections": [COLLECTION],
            # Items whose 16-day window overlaps the quarter: about 106.
            "limit": 1000,
            "datetime": f"{first}T00:00:00Z/{after - timedelta(1)}T23:59:59Z",
            "filter-lang": "cql2-json",
            "filter": {
                "op": "and",
                "args": [
                    {"op": "=", "args": [{"property": "modis:horizontal-tile"}, h]},
                    {"op": "=", "args": [{"property": "modis:vertical-tile"}, 0]},
                ],
            },
        }
        features = self._request("POST", STAC_SEARCH, json=body).json()["features"]
        # "MCD43A4.A2026201.h17v00.061.…": year and day of the year.
        return {
            date(int(f["id"][9:13]), 1, 1) + timedelta(int(f["id"][13:16]) - 1): f
            for f in features
        }

    def _band(self, item: dict, asset: str, token: str) -> np.ndarray:
        href = item["assets"][asset]["href"]
        start = time.monotonic()
        body = self._request("GET", f"{href}?{token}").content
        time.sleep(max(0.0, len(body) / BYTES_PER_SECOND - time.monotonic() + start))
        with tifffile.TiffFile(io.BytesIO(body)) as tif:
            return tif.pages.first.asarray()

    def _day(
        self,
        items: dict[int, dict],
        token: str,
        pixels: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]],
        shape: tuple[int, int],
    ) -> np.ndarray:
        """The day's colour on the grid, NODATA where it does not qualify."""
        out = np.full((len(BANDS), *shape), NODATA, dtype=np.int16)
        for h, item in items.items():
            rows, cols, inside = pixels[h]
            good = np.ones((TILE_PIXELS, TILE_PIXELS), dtype=bool)
            bands = []
            for band in BANDS:
                reflectance = self._band(item, f"Nadir_Reflectance_Band{band}", token)
                quality = self._band(
                    item, f"BRDF_Albedo_Band_Mandatory_Quality_Band{band}", token
                )
                good &= (quality <= GOOD_QUALITY) & (reflectance != FILL)
                good &= reflectance > 0
                bands.append(reflectance)
            use = inside & good[rows, cols]
            for i, reflectance in enumerate(bands):
                out[i][use] = reflectance[rows[use], cols[use]]
        return out

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        lon, lat = grid_cells()
        pixels = {h: tile_pixels(lon, lat, h) for h in TILES}
        quarters = list(QUARTERS)[:limit]
        for quarter in quarters:
            path = self.out_dir / f"{quarter}.tif"
            if path.exists() and not force:
                continue
            items = {h: self._items(quarter, h) for h in TILES}
            token = self._request("GET", SAS_TOKEN).json()["token"]
            days = []
            for day in quarter_days(quarter):
                found = {h: items[h][day] for h in TILES if day in items[h]}
                if found:
                    days.append(self._day(found, token, pixels, lon.shape))
            # Polar night leaves a quarter with no items: all of it NODATA.
            write_quarter(
                path,
                composite(days)
                if days
                else np.full((len(BANDS), *lon.shape), NODATA, dtype=np.int16),
            )
            logger.info("%s: %s from %d days", self.name, quarter, len(days))
        self._save_metadata(
            STAC_SEARCH,
            record_count=len(quarters),
            complete=limit is None,
            step_days=STEP_DAYS,
            credit=CREDIT,
        )
