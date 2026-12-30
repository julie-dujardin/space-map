"""Reduce the polar VIIRS cloud passes to opacity grids, with daily sea ice.

NOAA publishes the JPSS Enterprise cloud products of NOAA-20 and NOAA-21 in
public buckets, about 40 minutes after each 85-second granule. Google's copy
is read, since the one on AWS ends after three months. Three products are
read: the cloud mask, and the daytime and night optical depth.
Every granule is read only as far as needed (about 15 MB of 80) and stored as
a window of the polar grid of ``earth_cloud_mask``.

Sea ice comes from the University of Bremen, as in ``earth_sea_ice``, one file
per pole and day. It tells where the optical depth can include floes.

Licence: NOAA data is public domain. Sea ice: CC BY 4.0.

On-disk layout::

    sources/textures/polar-clouds/<YYYYMMDD>/<n20|n21>_<YYYYMMDDHHMMSS>.npz
    sources/textures/polar-clouds/<YYYYMMDD>/elsewhere.txt
    sources/textures/polar-clouds/sea-ice/<north|south>/asi-AMSR2-*.tif
    sources/textures/polar-clouds/metadata.json

A granule file holds ``north`` (bool), ``row``, ``col`` and ``cells``.
``elsewhere.txt`` lists the granules that miss both grids.
"""

import io
import json
import logging
import re
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from xml.etree import ElementTree

import h5py
import httpx
import numpy as np

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    transient_wait,
)
from space_map_data.download.providers.images.earth_cloud_mask import (
    REACH_DEG,
    Granule,
    reduce_granule,
)
from space_map_data.download.providers.images.earth_sea_ice import (
    HEMISPHERES,
    VERSION,
    fetch_tiff,
    file_url,
    write_whole,
)
from space_map_data.utils.heap import release_free_memory
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

BUCKETS = {
    "n20": "https://storage.googleapis.com/gcp-noaa-nesdis-n20",
    "n21": "https://storage.googleapis.com/gcp-noaa-nesdis-n21",
}
MASK, DAY, NIGHT = "VIIRS-JRR-CloudMask", "VIIRS-JRR-CloudDCOMP", "VIIRS-JRR-CloudNCOMP"
PRODUCTS = (MASK, DAY, NIGHT)
DEPTH_FIELD = "CloudMicroVisOD"
CORNERS = [
    f"geospatial_{i}_scanline_{j}_fov_lat"
    for i in ("first", "last")
    for j in ("first", "last")
]
# The ground tracks repeat every 16 days, after 227 orbits.
ORBIT_SECONDS = 16 * 86400 / 227
# When each satellite crosses the equator southbound, in seconds into an orbit
# counted from the epoch. NOAA-20 drifted by 390 s over 2026.
SOUTHBOUND = {"n20": 5800.0, "n21": 2550.0}
# A granule of the grids starts at most 600 s from a pole. The rest is for drift.
_NEAR_POLE_SECONDS = 900.0
_DRIFT_WARNING_SECONDS = 850.0
WINDOW = timedelta(days=8)
# A granule is complete on the bucket after this time, with its depth products.
LATENCY = timedelta(hours=1, minutes=30)
# After this time a granule is stored with its cloud mask alone.
DEPTH_WAIT = timedelta(days=1)
WORKERS = 2
_TRIM_EVERY = 50
ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 10.0
# Most headers and attributes of a file are in its first bytes.
_HEAD_BYTES = 1 << 16
_MORE_BYTES = 1 << 13
# Ranges closer than this are read as one.
_GAP_BYTES = 1 << 19
_START = re.compile(r"_s(\d{14})\d_")
ICE_MAX_AGE_DAYS = 10
CREDITS = [
    {
        "organisation": "NOAA",
        "source": "https://www.star.nesdis.noaa.gov/jpss/clouds.php",
        "license": "Public domain",
        "attribution": "Polar clouds: NOAA JPSS VIIRS Enterprise cloud products",
    },
    {
        "organisation": "University of Bremen",
        "source": "https://data.seaice.uni-bremen.de/",
        "license": "CC BY 4.0",
        "attribution": "Sea ice: Spreen, Kaleschke and Heygster 2008, University of Bremen, CC BY 4.0",
    },
]


def _get(client: httpx.Client, url: str, **kwargs: object) -> httpx.Response:
    """GET with retries. A 404 is returned, any other failure raises."""
    reason, wait = "", RETRY_PAUSE_SECONDS
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(wait)
        try:
            response = client.get(url, timeout=120.0, **kwargs)  # ty: ignore[invalid-argument-type] -- request options passed through
        except httpx.TransportError as exc:
            reason, wait = type(exc).__name__, RETRY_PAUSE_SECONDS
            continue
        if response.status_code == 404:
            return response
        pause = transient_wait(response, RETRY_PAUSE_SECONDS)
        if pause is None:
            response.raise_for_status()
            return response
        reason, wait = f"HTTP {response.status_code}", pause
    raise DownloadError(f"{url} did not answer: {reason}")


class _RemoteFile(io.RawIOBase):
    """An HDF5 file over HTTP range requests.

    h5py holds one lock for the whole process while it reads. So a read that
    lacks bytes fails at once, and runs again when they are in.
    """

    def __init__(self, client: httpx.Client, url: str, size: int) -> None:
        self._client, self._url, self._size = client, url, size
        self._at = 0
        self._parts: list[tuple[int, bytes]] = []
        self._lacking: tuple[int, int] | None = None
        self._load(0, _HEAD_BYTES)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._at

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self._size}
        self._at = base[whence] + offset
        return self._at

    def readinto(self, buffer) -> int:
        want = min(len(buffer), self._size - self._at)
        for first, data in self._parts:
            start = self._at - first
            if 0 <= start and start + want <= len(data):
                buffer[:want] = memoryview(data)[start : start + want]
                self._at += want
                return want
        self._lacking = (self._at, self._at + max(want, _MORE_BYTES))
        raise OSError("bytes not fetched yet")

    def _load(self, first: int, end: int) -> None:
        last = min(end, self._size) - 1
        response = _get(
            self._client, self._url, headers={"Range": f"bytes={first}-{last}"}
        )
        if response.status_code != 206:
            raise DownloadError(f"{self._url}: HTTP {response.status_code}")
        self._parts.append((first, response.content))

    def _ask[T](self, question: Callable[[h5py.File], T]) -> T:
        while True:
            self._lacking = None
            self._at = 0
            try:
                with h5py.File(self, "r") as file:
                    return question(file)
            except Exception:  # h5py gives the failed read many types
                if self._lacking is None:
                    raise
            self._load(*self._lacking)

    def attributes(self, names: Sequence[str]) -> list[float]:
        return self._ask(
            lambda file: [float(np.ravel(file.attrs[n])[0]) for n in names]
        )

    def fields(self, names: Sequence[str]) -> list[np.ndarray]:
        """Whole datasets, and the end of this file: its bytes are let go."""

        def ranges(file: h5py.File) -> list[tuple[int, int]]:
            found = []
            for name in names:
                dataset = file[name].id
                for i in range(dataset.get_num_chunks()):
                    chunk = dataset.get_chunk_info(i)
                    found.append((chunk.byte_offset, chunk.byte_offset + chunk.size))
            return sorted(found)

        runs: list[list[int]] = []
        for first, end in self._ask(ranges):
            if runs and first - runs[-1][1] <= _GAP_BYTES:
                runs[-1][1] = max(runs[-1][1], end)
            else:
                runs.append([first, end])
        for first, end in runs:
            self._load(first, end)
        values = self._ask(lambda file: [file[name][:] for name in names])
        self._parts.clear()
        return values


@dataclass
class _Remote:
    satellite: str
    start: datetime
    # Product to (URL, size).
    files: dict[str, tuple[str, int]] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return f"{self.satellite}_{self.start:%Y%m%d%H%M%S}"

    @property
    def pole_seconds(self) -> float:
        """Time between the start and the satellite's nearest pass of a pole."""
        half = ORBIT_SECONDS / 2
        since = self.start.timestamp() - SOUTHBOUND[self.satellite]
        return abs(since % half - half / 2)


def polar_dir() -> Path:
    return SOURCES_TEXTURES_DIR / "polar-clouds"


def _cells(path: Path) -> np.ndarray:
    with np.load(path) as stored:
        return stored["cells"]


def load_granules(
    first: datetime, last: datetime
) -> tuple[list[Granule], list[Granule]]:
    """The stored granules that start in the span, north and south."""
    north: list[Granule] = []
    south: list[Granule] = []
    day = first.date()
    while day <= last.date():
        for path in sorted((polar_dir() / f"{day:%Y%m%d}").glob("n2?_*.npz")):
            satellite, stamp = path.stem.split("_")
            start = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
            if not first <= start <= last:
                continue
            with np.load(path) as stored:
                granule = Granule(
                    satellite,
                    start,
                    int(stored["row"]),
                    int(stored["col"]),
                    partial(_cells, path),
                )
                (north if stored["north"] else south).append(granule)
        day += timedelta(days=1)
    return north, south


def ice_file(hemisphere: str, day: date) -> Path | None:
    """The newest stored sea-ice file up to ``day``, if it is recent enough."""
    for age in range(ICE_MAX_AGE_DAYS + 1):
        stamp = f"{day - timedelta(days=age):%Y%m%d}"
        folder = polar_dir() / "sea-ice" / hemisphere
        for path in folder.glob(f"asi-AMSR2-*-{stamp}-{VERSION}.tif"):
            return path
    return None


def fetched_until() -> datetime | None:
    """The end of the span that the last run fetched."""
    record = polar_dir() / "metadata.json"
    if not record.exists():
        return None
    return datetime.fromisoformat(json.loads(record.read_text())["until"])


class EarthPolarCloudsDownloader(Downloader):
    """Fetch the polar cloud passes and sea ice of a span of time."""

    name = PROVIDERS.EARTH_POLAR_CLOUDS
    title = "Polar clouds of Earth"
    page_url = "https://registry.opendata.aws/noaa-jpss/"
    observers = (
        Observer(id=spacecraft_ids.NOAA_20, instrument="VIIRS"),
        Observer(id=spacecraft_ids.NOAA_21, instrument="VIIRS"),
        Observer(id=spacecraft_ids.GCOM_W1, instrument="AMSR2", partial=True),
    )

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = polar_dir()
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        return False

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> None:
        """Fetch what is missing between ``since`` and ``until``, by default the
        last ``WINDOW``. ``limit`` keeps the newest granules only."""
        until = min(until or datetime.now(UTC), datetime.now(UTC) - LATENCY)
        since = since or until - WINDOW
        wanted = []
        for remote in self._list(since, until):
            folder = self.out_dir / f"{remote.start:%Y%m%d}"
            if force or not (
                (folder / f"{remote.name}.npz").exists()
                or remote.name in self._elsewhere(folder)
            ):
                wanted.append(remote)
        wanted.sort(key=lambda r: r.start, reverse=True)
        wanted = wanted[:limit]
        logger.info("%s: %d granules to read", self.name, len(wanted))
        failures: list[str] = []
        stored = 0
        with ThreadPoolExecutor(WORKERS) as pool:
            for number, (remote, outcome) in enumerate(
                zip(wanted, pool.map(self._reduce, wanted), strict=True), 1
            ):
                # Arrays of many sizes leave holes in the heap.
                if number % _TRIM_EVERY == 0:
                    release_free_memory(f"{number} of {len(wanted)} granules")
                folder = self.out_dir / f"{remote.start:%Y%m%d}"
                if outcome == "elsewhere":
                    folder.mkdir(exist_ok=True)
                    with (folder / "elsewhere.txt").open("a") as listing:
                        listing.write(f"{remote.name}\n")
                elif outcome == "stored":
                    stored += 1
                else:
                    failures.append(f"{remote.name}: {outcome}")
        logger.info(
            "%s: %d stored, %d not over a pole, %d failed",
            self.name,
            stored,
            len(wanted) - stored - len(failures),
            len(failures),
        )
        failures += self._fetch_ice(since.date(), until.date())
        self._save_metadata(
            BUCKETS["n21"],
            record_count=stored,
            complete=False,
            until=until.isoformat(),
            credits=CREDITS,
        )
        if failures:
            raise DownloadError(
                f"{len(failures)} files failed of {len(wanted)} granules and the "
                f"sea ice, for example {failures[0]}"
            )

    @staticmethod
    def _elsewhere(folder: Path) -> set[str]:
        listing = folder / "elsewhere.txt"
        return set(listing.read_text().split()) if listing.exists() else set()

    def _list(self, since: datetime, until: datetime) -> list[_Remote]:
        """Granules of the span that have a cloud mask and can be over a pole."""
        found: dict[str, _Remote] = {}
        day = since.date()
        while day <= until.date():
            for satellite, bucket in BUCKETS.items():
                for product in PRODUCTS:
                    for key, size in self._keys(bucket, f"{product}/{day:%Y/%m/%d}/"):
                        match = _START.search(key)
                        if match is None:
                            continue
                        start = datetime.strptime(match[1], "%Y%m%d%H%M%S")
                        start = start.replace(tzinfo=UTC)
                        if since <= start <= until:
                            remote = _Remote(satellite, start)
                            remote = found.setdefault(remote.name, remote)
                            remote.files[product] = (f"{bucket}/{key}", size)
            day += timedelta(days=1)
        masks = [r for r in found.values() if MASK in r.files]
        if not masks:
            raise DownloadError(f"no granules between {since} and {until}")
        return [r for r in masks if r.pole_seconds < _NEAR_POLE_SECONDS]

    def _keys(self, bucket: str, prefix: str) -> Iterator[tuple[str, int]]:
        token = None
        while True:
            params = {"list-type": "2", "prefix": prefix}
            if token:
                params["continuation-token"] = token
            page = ElementTree.fromstring(
                _get(self.client, f"{bucket}/", params=params).content
            )
            for item in page.iterfind("{*}Contents"):
                yield (
                    item.findtext("{*}Key", ""),
                    int(item.findtext("{*}Size", "0")),
                )
            token = page.findtext("{*}NextContinuationToken")
            if not token:
                return

    def _reduce(self, remote: _Remote) -> str:
        """Store one granule. Returns what came of it, or the failure."""
        recent = datetime.now(UTC) - remote.start < DEPTH_WAIT
        if recent and not {DAY, NIGHT} & remote.files.keys():
            return "no optical depth yet"
        try:
            file = _RemoteFile(self.client, *remote.files[MASK])
            corners = file.attributes(CORNERS)
            if max(abs(lat) for lat in corners) < 90 - REACH_DEG:
                return "elsewhere"
            mask, lat, lon = file.fields(("CloudMask", "Latitude", "Longitude"))
            depths = [
                _RemoteFile(self.client, *remote.files[product]).fields((DEPTH_FIELD,))[
                    0
                ]
                if product in remote.files
                else None
                for product in (DAY, NIGHT)
            ]
            reduced = reduce_granule(mask, lat, lon, *depths)
        except (DownloadError, httpx.HTTPError, OSError, KeyError) as exc:
            return f"{type(exc).__name__}: {exc}"
        if reduced is None:
            return "elsewhere"
        row, col, cells = reduced
        if remote.pole_seconds > _DRIFT_WARNING_SECONDS:
            logger.warning("%s: the orbit drifted, correct SOUTHBOUND", remote.name)
        path = self.out_dir / f"{remote.start:%Y%m%d}" / f"{remote.name}.npz"
        path.parent.mkdir(exist_ok=True)
        partial = path.with_name(f".{path.name}")
        with partial.open("wb") as handle:
            np.savez_compressed(
                handle, north=corners[0] > 0, row=row, col=col, cells=cells
            )
        partial.replace(path)
        return "stored"

    def _fetch_ice(self, first: date, last: date) -> list[str]:
        """Fetch the daily files, and return the failures."""
        # The newest day comes out the next morning, so start one day early.
        day, missing, failures = first - timedelta(days=1), 0, []
        while day <= last:
            for hemisphere, grid, region in HEMISPHERES:
                folder = self.out_dir / "sea-ice" / hemisphere
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"asi-AMSR2-{grid}-{day:%Y%m%d}-{VERSION}.tif"
                if path.exists():
                    continue
                try:
                    body = fetch_tiff(self.client, file_url(grid, region, day))
                except (DownloadError, httpx.HTTPError) as exc:
                    failures.append(str(exc))
                    continue
                if body is None:
                    missing += 1
                else:
                    write_whole(path, body)
            day += timedelta(days=1)
        if missing:
            logger.info("%s: %d sea-ice files not out yet", self.name, missing)
        return failures
