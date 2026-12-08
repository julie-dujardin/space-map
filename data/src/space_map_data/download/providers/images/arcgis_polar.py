"""Fetch a polar-stereographic ring from a USGS ArcGIS ``export`` endpoint.

The server draws at most 4096² pixels per request. The ring is cut into
square windows of that size on a grid that has the pole at a corner. Each
window is saved as a GeoTIFF in EPSG:3031, named by its upper-left corner.
"""

import io
import logging
import math
import os
import time
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import tifffile
from PIL import Image

from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    transient_wait,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

TILE_PIXELS = 4096
ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 30.0
REQUEST_TIMEOUT_S = 600.0

# WGS 84 and the EPSG:3031 true-scale latitude.
_A, _E = 6378137.0, 0.0818191908426
_LAT_TS = 71.0


def _t(lat: float) -> float:
    s = math.sin(math.radians(lat))
    return math.tan(math.pi / 4 - math.radians(lat) / 2) / (
        ((1 - _E * s) / (1 + _E * s)) ** (_E / 2)
    )


def _m(lat: float) -> float:
    s = math.sin(math.radians(lat))
    return math.cos(math.radians(lat)) / math.sqrt(1 - _E**2 * s**2)


def pole_distance(south_lat: float) -> float:
    """Metres from the South Pole in EPSG:3031 of a parallel, given as
    degrees south (positive)."""
    if south_lat >= 90:
        return 0.0
    return _A * _m(_LAT_TS) * _t(south_lat) / _t(_LAT_TS)


def window_origins(
    outer_lat: float, inner_lat: float, span: float
) -> list[tuple[int, int]]:
    """Upper-left corners (x, y) of the grid windows that touch the band
    between two parallels (degrees south, ``outer_lat`` nearer the equator).
    """
    r_out, r_in = pole_distance(outer_lat), pole_distance(inner_lat)
    n = math.ceil(r_out / span)
    origins = []
    for i in range(-n, n):
        for j in range(-n, n):
            x0, y0 = i * span, j * span
            xs, ys = (x0, x0 + span), (y0, y0 + span)
            near = math.hypot(
                0.0 if xs[0] <= 0 <= xs[1] else min(map(abs, xs)),
                0.0 if ys[0] <= 0 <= ys[1] else min(map(abs, ys)),
            )
            far = math.hypot(max(map(abs, xs)), max(map(abs, ys)))
            if near < r_out and far > r_in:
                origins.append((int(x0), int(y0 + span)))
    return origins


def write_window(
    path: Path, pixels: np.ndarray, x0: float, y1: float, resolution: float
) -> None:
    """Write (rows, columns, samples) uint8 pixels as a GeoTIFF in EPSG:3031,
    named once whole. The last sample is alpha."""
    geo = [
        (33550, 12, 3, (resolution, resolution, 0.0), True),
        (33922, 12, 6, (0.0, 0.0, 0.0, float(x0), float(y1), 0.0), True),
        # Projected CRS, pixel is area, EPSG 3031.
        (
            34735,
            3,
            16,
            (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 3031),
            True,
        ),
    ]
    partial = path.with_name(f".{path.name}")
    with partial.open("wb") as fh:
        tifffile.imwrite(
            fh,
            pixels,
            photometric="rgb" if pixels.shape[2] == 4 else "minisblack",
            extrasamples=("unassalpha",),
            tile=(512, 512),
            compression="zlib",
            predictor=True,
            extratags=geo,
            maxworkers=1,
        )
        # Unwritten NFS pages count against a capped run's memory.
        fh.flush()
        os.fsync(fh.fileno())
    partial.replace(path)


class PolarExportDownloader(Downloader):
    """Fetch the windows of a band around the South Pole from one layer set.

    A subclass names the service, layers, resolution, band and credit.
    """

    service: str
    layers: str
    resolution: float
    # Parallels in degrees south: the band is outer (equatorward) to inner.
    outer_lat: float
    inner_lat: float
    subdir: str
    credit: str
    # Channels kept from the RGBA answer: all four, or grey plus alpha.
    grey: bool = False

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_TEXTURES_DIR / "surfaces" / self.subdir
        self.out_dir.mkdir(parents=True, exist_ok=True)

    @property
    def span(self) -> int:
        span = TILE_PIXELS * self.resolution
        assert span == int(span), f"{self.name}: window span {span} m is not whole"
        return int(span)

    def _get(self, x0: int, y1: int) -> bytes:
        params = {
            "bbox": f"{x0},{y1 - self.span},{x0 + self.span},{y1}",
            "bboxSR": "3031",
            "imageSR": "3031",
            "size": f"{TILE_PIXELS},{TILE_PIXELS}",
            "layers": f"show:{self.layers}",
            "format": "png32",
            "f": "image",
        }
        reason, wait = "", RETRY_PAUSE_SECONDS
        for attempt in range(1, ATTEMPTS + 1):
            if attempt > 1:
                time.sleep(wait)
            wait = RETRY_PAUSE_SECONDS
            try:
                resp = self.client.get(
                    f"{self.service}/export", params=params, timeout=REQUEST_TIMEOUT_S
                )
            except httpx.TransportError as exc:
                reason = type(exc).__name__
            else:
                if (pause := transient_wait(resp, wait)) is not None:
                    reason, wait = f"HTTP {resp.status_code}", pause
                    logger.warning("%s at %d,%d: %s", self.name, x0, y1, reason)
                    continue
                resp.raise_for_status()
                kind = resp.headers.get("content-type", "")
                if kind.startswith("image/png"):
                    return resp.content
                # An ArcGIS error comes as JSON or HTML with status 200. A
                # 5xx code or an HTML page means the server is busy.
                if kind.startswith("text/html") or self._json_error_code(resp) >= 500:
                    reason = "busy"
                else:
                    raise DownloadError(
                        f"{self.service}: expected a PNG, got {kind}: {resp.text[:200]}"
                    )
            logger.warning("%s at %d,%d: %s", self.name, x0, y1, reason)
        raise DownloadError(f"{self.service} did not answer: {reason}")

    @staticmethod
    def _json_error_code(resp: httpx.Response) -> int:
        try:
            return int(resp.json()["error"]["code"])
        except ValueError, KeyError, TypeError:
            return 0

    def _in_band(self, alpha: np.ndarray, x0: int, y1: int) -> bool:
        """Whether an opaque pixel centre lies inside the band."""
        r_out, r_in = pole_distance(self.outer_lat), pole_distance(self.inner_lat)
        xs = x0 + (np.arange(TILE_PIXELS) + 0.5) * self.resolution
        for r in range(0, TILE_PIXELS, 256):
            rows = np.arange(r, min(r + 256, TILE_PIXELS))
            ys = y1 - (rows + 0.5) * self.resolution
            dist = np.hypot(xs[None, :], ys[:, None])
            if np.any((alpha[rows] > 0) & (dist >= r_in) & (dist <= r_out)):
                return True
        return False

    def _fetch(self, x0: int, y1: int, path: Path) -> bool:
        """Write the window. False, with no file, if the band part is empty."""
        image = Image.open(io.BytesIO(self._get(x0, y1)))
        # A tRNS colour key would turn matching (white) pixels transparent.
        image.info.pop("transparency", None)
        pixels = np.asarray(image.convert("RGBA"))
        if pixels.shape[:2] != (TILE_PIXELS, TILE_PIXELS):
            raise DownloadError(f"{path.name}: got {pixels.shape[:2]} pixels")
        if not self._in_band(pixels[..., 3], x0, y1):
            logger.warning("%s: %s has no opaque pixel in the band", self.name, path)
            return False
        if self.grey:
            pixels = pixels[..., [0, 3]]
        write_window(path, pixels, x0, y1, self.resolution)
        return True

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        origins = window_origins(self.outer_lat, self.inner_lat, self.span)
        if limit is not None:
            origins = origins[:limit]
        todo = []
        for x0, y1 in origins:
            path = self.out_dir / f"x{x0}_y{y1}.tif"
            if force or not path.exists():
                todo.append((x0, y1, path))
        logger.info("%s: %d windows, %d to fetch", self.name, len(origins), len(todo))
        empty = []
        for i, (x0, y1, path) in enumerate(todo, 1):
            if not self._fetch(x0, y1, path):
                empty.append(path.name)
            if i % 10 == 0 or i == len(todo):
                logger.info("%s: %d of %d windows", self.name, i, len(todo))
        self._save_metadata(
            self.service,
            record_count=len(origins),
            complete=limit is None and not empty,
            empty_windows=empty,
            layers=self.layers,
            resolution_m=self.resolution,
            window_pixels=TILE_PIXELS,
            band_south_lat=[self.outer_lat, self.inner_lat],
            credit=self.credit,
        )
