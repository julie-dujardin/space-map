"""The downloads of a site, on the grid of the pyramid.

On disk, under ``sources/textures/launch-sites/<site>/``::

    sentinel2-<tiles>/<quarter>-<bands>.npy
        int16 reflectance * 10 000 on those tiles of level 11, with the name
        of the cap before them where they are on one
    <collection>-<year>-<level>/colour/<column>_<row>.tif
        one tile of level 14 of the photo at its finest level: red, green,
        blue, and 0 where no item has data
    <collection>-<year>-<level>/infrared/<column>_<row>.tif
        the same block in green and near infrared, at level 15 at the finest

Sentinel-2 comes from the quarterly mosaics that the pyramid is made from, at
their full 10 m. The photos come from the Planetary Computer, which signs its
links with a token for each collection.
"""

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import cv2
import httpx
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.session import AWSSession
from rasterio.vrt import WarpedVRT

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.images.earth_sentinel2 import (
    COLLECTION,
    NODATA,
    QUARTERS,
    S3_ENDPOINT,
    STAC_SEARCH,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from .grid import Box
from .ground import find_sea, has_high_sun, is_water
from .sites import BLOCK_LEVEL, ImagerySite, Photo, PhotoBlocks, Plan

log = logging.getLogger(__name__)

COLOUR, INFRARED = ("B04", "B03", "B02"), ("B08",)

_PLANETARY = "https://planetarycomputer.microsoft.com/api"
# The photo hosts get two connections at most.
_WORKERS = 2
# Seconds a token is used for: it is good for longer.
_TOKEN_AGE = 1200
_INFRARED_LEVEL = 15
_GDAL = {
    # In MB. The default is a twentieth of the memory.
    "GDAL_CACHEMAX": 512,
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    # A read asks for all its parts at once otherwise, and Copernicus then
    # refuses them.
    "GDAL_HTTP_MAX_TOTAL_CONNECTIONS": 2,
    "GDAL_HTTP_MULTIPLEX": "NO",
    "GDAL_HTTP_VERSION": "1.1",
    "GDAL_HTTP_MAX_RETRY": 5,
    "GDAL_HTTP_RETRY_DELAY": 5,
}


def _warped(
    source: rasterio.DatasetReader, box: Box, resampling: Resampling, alpha: bool
) -> WarpedVRT:
    height, width = box.shape
    return WarpedVRT(
        source,
        crs=box.crs,
        transform=box.transform,
        width=width,
        height=height,
        resampling=resampling,
        add_alpha=alpha,
    )


def _write(path: Path, bands: np.ndarray, box: Box) -> None:
    partial = path.with_suffix(".partial")
    count, height, width = bands.shape
    with rasterio.open(
        partial,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=count,
        dtype="uint8",
        crs="EPSG:4326",
        transform=box.transform,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="deflate",
        predictor=2,
        photometric="MINISBLACK",
    ) as file:
        file.write(bands)
    partial.rename(path)


@dataclass(frozen=True)
class Sources:
    site: ImagerySite

    @cached_property
    def plan(self) -> Plan:
        return Plan(self.site)

    @property
    def wide(self) -> Box:
        return self.plan.wide

    @cached_property
    def sea(self) -> np.ndarray:
        # Shadows of a low sun can pass for water, and the mud off a coast for
        # land in some quarters.
        often = np.zeros(self.wide.shape, np.uint8)
        for quarter in QUARTERS:
            if has_high_sun(quarter, self.wide):
                often += is_water(
                    self.sentinel(quarter), self.sentinel(quarter, INFRARED)
                )
        return find_sea(often >= 2, self.wide)

    @cached_property
    def blocks(self) -> PhotoBlocks:
        """The blocks of the photo. The sea that bounds them is read from
        Sentinel-2."""
        may, _ = self.plan.footprint(self.sea)
        return self.plan.blocks(may)

    @property
    def complete(self) -> bool:
        return not self._missing_sentinel() and not (
            self.site.photo and self._missing_blocks()
        )

    def download(self, client: httpx.Client, *, force: bool) -> None:
        """Fetch what is missing, or everything."""
        self._download_sentinel(
            client, self._mosaics if force else self._missing_sentinel()
        )
        if self.site.photo:
            self._download_photo(
                client, self.blocks.all if force else self._missing_blocks()
            )

    @property
    def _mosaics(self) -> list[tuple[str, tuple[str, ...]]]:
        return [
            (quarter, bands) for quarter in QUARTERS for bands in (COLOUR, INFRARED)
        ]

    @property
    def _folder(self) -> Path:
        return SOURCES_TEXTURES_DIR / "launch-sites" / self.site.slug

    @property
    def photo(self) -> Photo:
        assert self.site.photo is not None
        return self.site.photo

    def _block_path(self, kind: str, column: int, row: int) -> Path:
        photo = self.photo
        name = f"{photo.collection}-{photo.year}-{photo.level}"
        return self._folder / name / kind / f"{column}_{row}.tif"

    @property
    def infrared_level(self) -> int:
        return min(_INFRARED_LEVEL, self.photo.level)

    def sentinel(self, quarter: str, bands: tuple[str, ...] = COLOUR) -> np.ndarray:
        return np.load(self._sentinel_path(quarter, bands), mmap_mode="r")

    def _sentinel_path(self, quarter: str, bands: tuple[str, ...]) -> Path:
        chart = f"{self.wide.chart}-" if self.wide.chart else ""
        tiles = chart + "-".join(map(str, self.wide.tiles()))
        name = f"{quarter}-{'-'.join(bands)}.npy"
        return self._folder / f"sentinel2-{tiles}" / name

    def signature(self) -> list:
        """What tells the files of the site from any other download of them."""
        files = [self._sentinel_path(*mosaic) for mosaic in self._mosaics]
        if self.site.photo:
            for kind in ("colour", "infrared"):
                files += sorted(self._block_path(kind, 0, 0).parent.glob("*.tif"))
        return [
            [str(path.relative_to(self._folder)), stat.st_size, stat.st_mtime_ns]
            for path in files
            if path.exists()
            for stat in (path.stat(),)
        ]

    def _missing_sentinel(self) -> list[tuple[str, tuple[str, ...]]]:
        return [
            mosaic
            for mosaic in self._mosaics
            if not self._sentinel_path(*mosaic).exists()
        ]

    def _missing_blocks(self) -> list[tuple[int, int]]:
        # The infrared of a block is written last.
        return [
            block
            for block in self.blocks.all
            if not self._block_path("infrared", *block).exists()
        ]

    def block(self, column: int, row: int) -> np.ndarray:
        """One block of the photo, its bands last."""
        with rasterio.open(self._block_path("colour", column, row)) as file:
            return file.read().transpose(1, 2, 0)

    def read_photo(self, box: Box) -> tuple[np.ndarray, np.ndarray]:
        """The colours of the photo on ``box``, and where it has data."""
        bands = self._read("colour", box, (1, 2, 3, 4), self.photo.level)
        return bands[..., :3], bands[..., 3] > 0

    def read_infrared(self, box: Box) -> tuple[np.ndarray, np.ndarray]:
        """The near infrared on ``box``, and where it has data."""
        infrared = self._read("infrared", box, (2,), box.level)
        items = self._read("colour", box, (4,), self.photo.level)
        return infrared[..., 0].astype(np.float32), items[..., 0] > 0

    def _read(
        self, kind: str, box: Box, bands: tuple[int, ...], level: int
    ) -> np.ndarray:
        """``bands`` of the files of ``level`` on ``box``, which can be
        coarser."""
        height, width = box.shape
        out = np.zeros((height, width, len(bands)), np.uint8)
        side = Box.of_tiles(BLOCK_LEVEL, 0, 0, 0, 0).at(box.level).x1
        step = 1 << (level - box.level)
        for row in range(box.y0 // side, (box.y1 - 1) // side + 1):
            for column in range(box.x0 // side, (box.x1 - 1) // side + 1):
                path = self._block_path(kind, column, row)
                if not path.exists():
                    continue
                block = Box.of_tiles(BLOCK_LEVEL, column, row, column, row).at(
                    box.level
                )
                part = block.overlap(box)
                window = tuple(
                    (span.start * step, span.stop * step) for span in part.within(block)
                )
                with rasterio.open(path) as file:
                    values = file.read(
                        bands, window=window, out_shape=(len(bands), *part.shape)
                    )
                out[part.within(box)] = values.transpose(1, 2, 0)
        return out

    def _download_sentinel(
        self, client: httpx.Client, todo: list[tuple[str, tuple[str, ...]]]
    ) -> None:
        box = self.wide
        if not todo:
            return
        key, secret = (
            os.environ.get(name)
            for name in ("CDSE_S3_ACCESS_KEY", "CDSE_S3_SECRET_KEY")
        )
        if not key or not secret:
            raise DownloadError("CDSE_S3_ACCESS_KEY/CDSE_S3_SECRET_KEY not set")
        session = AWSSession(
            aws_access_key_id=key,
            aws_secret_access_key=secret,
            region_name="default",
            endpoint_url=S3_ENDPOINT.removeprefix("https://"),
        )
        agent = client.headers["User-Agent"]
        for quarter, bands in todo:
            path = self._sentinel_path(quarter, bands)
            response = client.post(
                STAC_SEARCH,
                json={
                    "collections": [COLLECTION],
                    "datetime": f"{QUARTERS[quarter]}T00:00:00Z",
                    "bbox": box.bounds,
                    "limit": 100,
                },
                timeout=120,
            )
            response.raise_for_status()
            items = response.json()["features"]
            out = np.full((*box.shape, len(bands)), NODATA, np.int16)
            with rasterio.Env(
                session, AWS_VIRTUAL_HOSTING=False, GDAL_HTTP_USERAGENT=agent, **_GDAL
            ):
                for item in items:
                    for index, band in enumerate(bands):
                        link = item["assets"][band]["href"]
                        with (
                            rasterio.open(link) as source,
                            _warped(source, box, Resampling.cubic, False) as view,
                        ):
                            # Its `dataset_mask` would fetch all of it again.
                            values = view.read(1)
                        missing = out[..., index] == NODATA
                        out[missing, index] = values[missing]
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".partial.npy")
            np.save(partial, out)
            partial.rename(path)
            log.info(
                "%s %s %s: %d items, %.1f%% without data",
                self.site.slug,
                quarter,
                "+".join(bands),
                len(items),
                100 * float((out[..., 0] == NODATA).mean()),
            )

    def _download_photo(
        self, client: httpx.Client, todo: list[tuple[int, int]]
    ) -> None:
        log.info(
            "%s: %d of %d blocks to fetch",
            self.site.slug,
            len(todo),
            len(self.blocks.all),
        )
        if not todo:
            return
        for kind in ("colour", "infrared"):
            self._block_path(kind, 0, 0).parent.mkdir(parents=True, exist_ok=True)
        items = self._items(client, todo)
        token = _Token(client, self.photo.collection)
        with ThreadPoolExecutor(_WORKERS) as pool:
            list(pool.map(lambda block: self._fetch(block, items, token), todo))

    def _items(self, client: httpx.Client, blocks: list[tuple[int, int]]) -> list[dict]:
        """The items of the photo on ``blocks``."""
        columns, rows = zip(*blocks, strict=True)
        box = Box.of_tiles(
            BLOCK_LEVEL, min(columns), min(rows), max(columns), max(rows)
        )
        response = client.post(
            f"{_PLANETARY}/stac/v1/search",
            json={
                "collections": [self.photo.collection],
                "datetime": f"{self.photo.year}-01-01/{self.photo.year}-12-31",
                "bbox": box.bounds,
                "limit": 250,
            },
            timeout=120,
        )
        response.raise_for_status()
        found = response.json()
        items = sorted(found["features"], key=lambda item: item["id"])
        if not items:
            raise DownloadError(f"{self.site.slug}: no {self.photo.collection} items")
        if len(items) > 255 or any(link["rel"] == "next" for link in found["links"]):
            raise DownloadError(f"{self.site.slug}: more items than one page")
        return items

    def _fetch(self, block: tuple[int, int], items: list[dict], token: _Token) -> None:
        """One block: where items overlap the first one with data shows."""
        column, row = block
        tile = Box.of_tiles(BLOCK_LEVEL, column, row, column, row)
        box, coarse = tile.at(self.photo.level), tile.at(self.infrared_level)
        west, south, east, north = box.bounds
        colour = np.zeros((4, *box.shape), np.uint8)
        infrared = np.zeros((2, *coarse.shape), np.uint8)
        step = box.shape[0] // coarse.shape[0]
        for number, item in enumerate(items, 1):
            left, bottom, right, top = item["bbox"]
            if left > east or right < west or bottom > north or top < south:
                continue
            if colour[3].all():
                break
            with (
                rasterio.Env(
                    GDAL_HTTP_USERAGENT=token.agent,
                    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                    # Each of the workers has its own.
                    **{**_GDAL, "GDAL_HTTP_MAX_TOTAL_CONNECTIONS": 1},
                ),
                rasterio.open(
                    f"/vsicurl/{item['assets']['image']['href']}?{token.value()}"
                ) as source,
            ):
                with _warped(source, box, Resampling.cubic, True) as view:
                    values = view.read([1, 2, 3, 5])
                take = (values[3] >= 128) & (colour[3] == 0)
                if not take.any():
                    continue
                colour[:3, take] = values[:3, take]
                colour[3, take] = number
                with _warped(source, coarse, Resampling.average, False) as view:
                    values = view.read([2, 4])
                take = colour[3, ::step, ::step] == number
                infrared[:, take] = values[:, take]
        _write(self._block_path("colour", *block), colour, box)
        # Written last: its presence says that the block is whole.
        _write(self._block_path("infrared", *block), infrared, coarse)


class _Token:
    """The signature of the links of a collection, renewed as it ages."""

    def __init__(self, client: httpx.Client, collection: str) -> None:
        self.agent = client.headers["User-Agent"]
        self._client = client
        self._url = f"{_PLANETARY}/sas/v1/token/{collection}"
        self._lock = threading.Lock()
        self._token, self._at = "", -float("inf")

    def value(self) -> str:
        with self._lock:
            if time.monotonic() - self._at > _TOKEN_AGE:
                response = self._client.get(self._url, timeout=60)
                response.raise_for_status()
                self._token, self._at = response.json()["token"], time.monotonic()
            return self._token


def moved(image: np.ndarray, east: float, south: float, how: int) -> np.ndarray:
    """``image`` moved by pixels."""
    matrix = np.array([[1, 0, east], [0, 1, south]], np.float32)
    return cv2.warpAffine(image, matrix, image.shape[1::-1], flags=how)
