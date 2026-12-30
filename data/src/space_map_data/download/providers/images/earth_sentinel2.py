"""Download the Sentinel-2 quarterly cloudless mosaics of Earth's land at 40 m.

The Copernicus Data Space Ecosystem serves the mosaics (product
``S2MSI_L3__MCQ``) as one item per MGRS tile and quarter. Each band is a
cloud-optimised GeoTIFF of 10008² int16 reflectances (×10 000) at 10 m in the
tile's UTM zone, with overviews at 20, 40, 80, 160 and 320 m. Earth's colour
pyramid stops at level 9 (38 m at the equator), so only the 40 m overview of
the red, green and blue bands is read, by S3 range requests: about 32 MB per
tile and quarter instead of 500 MB.

Credentials: an S3 key pair from https://eodata-s3keysmanager.dataspace.copernicus.eu/
in ``CDSE_S3_ACCESS_KEY`` / ``CDSE_S3_SECRET_KEY``. CDSE counts S3 transfer
against a rolling 30-day quota (12 TB), and four quarters take about 2.5 TB.

Licence: the Copernicus Sentinel data legal notice, free and open, credited as
"Contains modified Copernicus Sentinel data <year>".

On-disk layout::

    sources/textures/surfaces/sentinel2-mosaics/<quarter>/<tile>.tif
    sources/textures/surfaces/sentinel2-mosaics/metadata.json
    sources/textures/surfaces/sentinel2-observations/<quarter>/<tile>.tif
    sources/textures/surfaces/sentinel2-observations/metadata.json

A mosaics tile file is a GeoTIFF of the three bands (red, green, blue;
int16, -32768 where the quarter has no clear look) in the UTM zone of its
source, with the source's georeferencing. An observations tile file holds
the 40 m overview of the mosaic's ``observations`` band (uint16, the
quarter's clear looks per pixel) on the same grid: where it steps along a
straight line, a pass's swath ends, which the Earth build uses to find the
seams it evens out.
"""

import io
import logging
import os
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import boto3
import httpx
import numpy as np
import tifffile
from botocore.config import Config

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

STAC_SEARCH = "https://stac.dataspace.copernicus.eu/v1/search"
STAC_PAGE = (
    "https://stac.dataspace.copernicus.eu/v1/collections/sentinel-2-global-mosaics"
)
COLLECTION = "sentinel-2-global-mosaics"
S3_ENDPOINT = "https://eodata.dataspace.copernicus.eu"
BUCKET = "eodata"

# The four seasons the colour map shows, each named by a day inside it: the
# search matches the items whose quarter holds that day.
QUARTERS = {
    "2025-Q4": "2025-11-15",
    "2026-Q1": "2026-02-15",
    "2026-Q2": "2026-05-15",
    "2026-Q3": "2026-08-15",
}
BANDS = ("B04", "B03", "B02")
# The 40 m overview: 10 m halved twice.
OVERVIEW = 2
NODATA = -32768
# CDSE allows few connections per account.
WORKERS = 4
STAC_PAGE_SIZE = 1000

# GeoTIFF tags copied from the source.
_PIXEL_SCALE, _TIEPOINT, _GEOKEYS = 33550, 33922, 34735
_GEO_ASCII, _GEO_DOUBLE = 34737, 34736


@dataclass(frozen=True)
class MosaicTile:
    """One MGRS tile of one quarter: its name and the S3 keys of its bands."""

    name: str
    keys: tuple[str, ...]


class Throttle:
    """Holds the reads of every thread to ``rate`` bytes a second on average."""

    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.lock = threading.Lock()
        self.until = time.monotonic()

    def __call__(self, size: int) -> None:
        with self.lock:
            now = time.monotonic()
            self.until = max(self.until, now) + size / self.rate
            wait = self.until - now
        time.sleep(wait)


class RangeFile(io.RawIOBase):
    """A read-only S3 object, fetched in blocks of ``block`` bytes on
    demand, with a prefetch for the spans that a read is known to need."""

    def __init__(
        self, s3, key: str, block: int = 1 << 19, throttle: Throttle | None = None
    ) -> None:
        self.s3 = s3
        self.key = key
        self.block = block
        self.throttle = throttle
        self.pos = 0
        self.spans: list[tuple[int, bytes]] = []
        self.fetched = 0
        # The first block's Content-Range gives the size: no HEAD request.
        self.size = self._get(0, block)

    def _get(self, lo: int, hi: int) -> int:
        """Fetch bytes ``lo`` to ``hi``; return the object's size."""
        body = self.s3.get_object(
            Bucket=BUCKET, Key=self.key, Range=f"bytes={lo}-{hi - 1}"
        )
        data = body["Body"].read()
        if self.throttle:
            self.throttle(len(data))
        self.fetched += len(data)
        self.spans.append((lo, data))
        return int(body["ContentRange"].rsplit("/", 1)[1])

    def prefetch(self, lo: int, hi: int) -> None:
        self._get(lo, min(hi, self.size))

    def _read_at(self, lo: int, n: int) -> bytes:
        for start, data in self.spans:
            if start <= lo and lo + n <= start + len(data):
                return data[lo - start : lo - start + n]
        self._get(lo, min(self.size, max(lo + n, lo + self.block)))
        return self.spans[-1][1][:n]

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = {0: offset, 1: self.pos + offset, 2: self.size + offset}[whence]
        return self.pos

    def readinto(self, buffer) -> int:
        n = min(len(buffer), self.size - self.pos)
        if n <= 0:
            return 0
        buffer[:n] = self._read_at(self.pos, n)
        self.pos += n
        return n


def read_overview(fh: RangeFile, level: int) -> tuple[np.ndarray, dict[int, Any]]:
    """The pixels of overview ``level`` of a COG, and the GeoTIFF tags of its
    full-resolution page with the pixel scale of the overview."""
    try:
        with tifffile.TiffFile(io.BufferedReader(fh)) as tif:
            full = tif.pages.first
            page = tif.series[0].levels[level].keyframe
            # A sparse COG stores no block of an empty area: offset 0.
            offsets = [o for o in page.dataoffsets if o]
            ends = [o + c for o, c in zip(page.dataoffsets, page.databytecounts) if o]
            if offsets:
                fh.prefetch(min(offsets), max(ends))
            pixels = tif.series[0].levels[level].asarray(maxworkers=1)
            tags = {
                code: full.tags[code].value
                for code in (_PIXEL_SCALE, _TIEPOINT, _GEOKEYS, _GEO_ASCII, _GEO_DOUBLE)
                if code in full.tags
            }
    finally:
        # TiffFile keeps reference cycles, so the fetched bytes would otherwise
        # wait for a full collection; across threads that is gigabytes.
        fh.spans.clear()
    factor = full.shape[1] / pixels.shape[1]
    scale = tags[_PIXEL_SCALE]
    tags[_PIXEL_SCALE] = (scale[0] * factor, scale[1] * factor, scale[2])
    return pixels, tags


def _tag_type(value: Any) -> tuple[int, int]:
    """TIFF data type and count of a GeoTIFF tag value: text or numbers."""
    if isinstance(value, str):
        return 2, len(value) + 1
    values = tuple(value)
    return (3 if all(isinstance(v, int) for v in values) else 12), len(values)


def write_tile(path: Path, bands: list[np.ndarray], tags: Mapping[int, Any]) -> None:
    """Write the bands as one GeoTIFF, named once whole."""
    extratags = [(code, *_tag_type(value), value, True) for code, value in tags.items()]
    partial = path.with_name(f".{path.name}")
    with partial.open("wb") as fh:
        tifffile.imwrite(
            fh,
            np.stack(bands) if len(bands) > 1 else bands[0],
            photometric="minisblack",
            planarconfig="separate" if len(bands) > 1 else None,
            tile=(512, 512),
            compression="zlib",
            predictor=True,
            extratags=extratags,
            # Parallel across tiles already; a thread per core per tile makes
            # glibc keep an arena for each.
            maxworkers=1,
        )
        # Unwritten NFS pages count against a capped run's memory.
        fh.flush()
        os.fsync(fh.fileno())
    partial.replace(path)


def cdse_s3(user_agent: str | None = None):
    """An S3 client of the Copernicus Data Space, from the key pair in the
    environment. ``user_agent`` is added to boto's own."""
    access = os.environ.get("CDSE_S3_ACCESS_KEY")
    secret = os.environ.get("CDSE_S3_SECRET_KEY")
    if not access or not secret:
        raise DownloadError(
            "CDSE_S3_ACCESS_KEY/CDSE_S3_SECRET_KEY not set — cannot "
            "read the Copernicus Data Space"
        )
    return boto3.session.Session().client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        region_name="default",
        # Rides out throttling and dropped connections over a run of hours.
        config=Config(
            retries={"max_attempts": 10, "mode": "adaptive"},
            user_agent_extra=user_agent,
        ),
    )


class EarthSentinel2Downloader(Downloader):
    """Fetch the 40 m red, green and blue of every land tile of four quarters."""

    name = PROVIDERS.EARTH_SENTINEL2
    title = "Sentinel-2 global quarterly mosaics"
    page_url = "https://dataspace.copernicus.eu/"
    observers = (
        Observer(id=spacecraft_ids.SENTINEL_2A, instrument="MSI"),
        Observer(id=spacecraft_ids.SENTINEL_2B, instrument="MSI"),
        Observer(id=spacecraft_ids.SENTINEL_2C, instrument="MSI"),
    )
    folder = "sentinel2-mosaics"
    bands = BANDS
    workers = WORKERS
    # The first read of a COG: its header, and with it often the overviews.
    header_bytes = 1 << 19
    bytes_per_second: float | None = None

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_TEXTURES_DIR / "surfaces" / self.folder
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._throttle = (
            Throttle(self.bytes_per_second) if self.bytes_per_second else None
        )

    def _s3(self):
        """A client per thread: boto3 sessions are not thread-safe."""
        if not hasattr(self._local, "s3"):
            agent = str(self.client.headers.get("User-Agent", ""))
            self._local.s3 = cdse_s3(agent or None)
        return self._local.s3

    def tiles(self, day: str) -> list[MosaicTile]:
        """Every item of the quarter that holds ``day``, by paging the STAC search."""
        body: dict[str, object] = {
            "collections": [COLLECTION],
            "datetime": f"{day}T00:00:00Z",
            "limit": STAC_PAGE_SIZE,
        }
        out: list[MosaicTile] = []
        while True:
            resp = self.client.post(STAC_SEARCH, json=body, timeout=120.0)
            resp.raise_for_status()
            page = resp.json()
            for item in page["features"]:
                keys = tuple(
                    item["assets"][band]["href"].removeprefix(f"s3://{BUCKET}/")
                    for band in self.bands
                )
                # "Sentinel-2_mosaic_2026_Q3_22MHD_0_0" → "22MHD_0_0"
                out.append(MosaicTile(item["id"].split("_", 4)[4], keys))
            following = [link for link in page["links"] if link.get("rel") == "next"]
            if not following:
                return out
            body = following[0]["body"]

    def _fetch(self, tile: MosaicTile, path: Path) -> int:
        s3 = self._s3()
        bands, tags = [], {}
        for key in tile.keys:
            fh = RangeFile(s3, key, self.header_bytes, self._throttle)
            pixels, tags = read_overview(fh, OVERVIEW)
            bands.append(pixels)
        write_tile(path, bands, tags)
        return path.stat().st_size

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        counts: dict[str, int] = {}
        for quarter, day in QUARTERS.items():
            tiles = self.tiles(day)
            if limit is not None:
                tiles = tiles[:limit]
            quarter_dir = self.out_dir / quarter
            quarter_dir.mkdir(exist_ok=True)
            todo = [
                t
                for t in tiles
                if force or not (quarter_dir / f"{t.name}.tif").exists()
            ]
            logger.info("%s: %d tiles, %d to fetch", quarter, len(tiles), len(todo))
            written = 0
            with ThreadPoolExecutor(self.workers) as pool:
                results = pool.map(
                    self._fetch, todo, [quarter_dir / f"{t.name}.tif" for t in todo]
                )
                for i, size in enumerate(results, 1):
                    written += size
                    if i % 200 == 0 or i == len(todo):
                        logger.info(
                            "%s: %d of %d tiles, %.1f GB written",
                            quarter,
                            i,
                            len(todo),
                            written / 1e9,
                        )
            counts[quarter] = len(tiles)
        self._save_metadata(
            STAC_PAGE,
            record_count=sum(counts.values()),
            complete=limit is None,
            quarters=counts,
        )


class EarthSentinel2ObservationsDownloader(EarthSentinel2Downloader):
    """Fetch the 40 m observation counts of the same tiles: about 0.6 MB a
    tile and quarter, 80 GB in all."""

    name = PROVIDERS.EARTH_SENTINEL2_OBSERVATIONS
    folder = "sentinel2-observations"
    bands = ("observations",)
    # A day of polite reading rather than an hour of a busy one.
    workers = 2
    # tifffile's first read: the IFDs end within it, under 20 kB in.
    header_bytes = 1 << 17
    bytes_per_second = 3_000_000
