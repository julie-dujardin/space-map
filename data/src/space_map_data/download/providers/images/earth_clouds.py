"""Build the Earth cloud-cover mask of every third hour.

EUMETSAT's EUMETView serves a mosaic of the geostationary satellites in the
10.8 µm infrared, every 3 hours since June 2021, on a 16384 × 8192 grid. It
ends at about 78° of latitude. Each slot takes the full-size picture, and a
small one of the same hour on each of the days before, which give the ground
without cloud. ``earth_cloud_mask`` turns them into a mask, with the VIIRS
passes of ``earth_polar_clouds`` over the poles and the land of ``earth_water``.
``earth_cloud_height`` turns the same pictures and the mask into the height of
the cloud tops. A new mask gets a new height. ``EarthCloudHeightsDownloader``
gives the stored masks that lack one their height: the backfill.

Licence: EUMETSAT Core Data, CC BY 4.0, with the credit in ``metadata.json``.

On-disk layout::

    sources/textures/clouds/earth/yyyy/mm/dd/HH.png     mask, in alpha
    sources/textures/clouds-caps/<north|south>/YYYYMMDDHH.png   its polar caps
    sources/textures/clouds/earth/metadata.json
    sources/textures/clouds-infrared/full/YYYYMMDDHH.png
    sources/textures/clouds-infrared/small/YYYYMMDDHH.png
    sources/textures/clouds-height/<map|north|south>/YYYYMMDDHH.png
"""

import io
import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import cached_property
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    require_inputs,
    transient_wait,
)
from space_map_data.download.providers.images.earth_cloud_height import (
    PARTS,
    Heights,
    compose_heights,
    height_path,
    infrared_height,
)
from space_map_data.download.providers.images.earth_cloud_mask import (
    Infrared,
    PolarMosaics,
    compose_cap,
    compose_map,
    ice_weight,
    infrared_opacity,
)
from space_map_data.download.providers.images.earth_polar_clouds import (
    CREDITS as POLAR_CREDITS,
)
from space_map_data.download.providers.images.earth_polar_clouds import (
    LATENCY,
    fetched_until,
    ice_file,
    load_granules,
)
from space_map_data.download.providers.images.earth_water import MASK_FILE
from space_map_data.utils.heap import release_free_memory
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

WMS_URL = "https://view.eumetsat.int/geoserver/ows"
LAYER = "mumi:worldcloudmap_ir108"
SOURCE_URL = "https://view.eumetsat.int/"
CREDITS = [
    {
        "organisation": "EUMETSAT",
        "source": SOURCE_URL,
        "license": "CC BY 4.0",
        "attribution": "Contains modified EUMETSAT data",
    },
    *POLAR_CREDITS,
]
SLOT = timedelta(hours=3)
WINDOW = timedelta(days=7)
FULL_SIZE = (16384, 8192)
SMALL_SIZE = (2048, 1024)
# The server refuses larger pictures.
PIECE = 4096
CLEAR_DAYS = 20
CLEAR_DAYS_NEEDED = 10
# A picture can lack the sector of a satellite for good.
BLANK_ALLOWED = 0.01
FILL_SLOTS = 4
# The passes of half a day reach every longitude.
PASSES_BEFORE = timedelta(hours=12)
PASSES_AFTER = timedelta(hours=3)
WORKERS = 2
ATTEMPTS = 4
RETRY_PAUSE_SECONDS = 30.0
# The server fails now and then to join a mosaic, and can a moment later.
REPEAT_PAUSE_SECONDS = 3.0
# 16384 × 8192 is over Pillow's limit against decompression bombs.
Image.MAX_IMAGE_PIXELS = None


class SlotMissing(Exception):
    """EUMETView has no picture for the slot."""


class EarthCloudsDownloader(Downloader):
    """Fetch the infrared pictures and compose the missing masks."""

    name = PROVIDERS.EARTH_CLOUDS
    title = "Cloud cover of Earth"
    page_url = SOURCE_URL
    observers = (
        Observer(group="const-meteosat", instrument="SEVIRI", partial=True),
        Observer(group="const-goes", instrument="ABI", partial=True),
        Observer(group="const-himawari", instrument="AHI", partial=True),
        Observer(id=spacecraft_ids.NOAA_20, instrument="VIIRS", partial=True),
        Observer(id=spacecraft_ids.NOAA_21, instrument="VIIRS", partial=True),
        Observer(id=spacecraft_ids.GCOM_W1, instrument="AMSR2", partial=True),
    )

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self._mosaics = {"north": PolarMosaics(), "south": PolarMosaics()}
        self.out_dir = SOURCES_TEXTURES_DIR / "clouds" / "earth"
        self.infrared_dir = SOURCES_TEXTURES_DIR / "clouds-infrared"
        self.caps_dir = SOURCES_TEXTURES_DIR / "clouds-caps"
        for folder in (
            self.out_dir,
            self.caps_dir / "north",
            self.caps_dir / "south",
            self.infrared_dir / "full",
            self.infrared_dir / "small",
        ):
            folder.mkdir(parents=True, exist_ok=True)

    def _mask_path(self, slot: datetime) -> Path:
        return self.out_dir / f"{slot:%Y/%m/%d/%H}.png"

    def _cap_path(self, hemisphere: str, slot: datetime) -> Path:
        return self.caps_dir / hemisphere / f"{slot:%Y%m%d%H}.png"

    def _infrared_path(self, size: str, slot: datetime) -> Path:
        return self.infrared_dir / size / f"{slot:%Y%m%d%H}.png"

    @staticmethod
    def _has_height(slot: datetime) -> bool:
        return height_path("map", f"{slot:%Y%m%d%H}").exists()

    @cached_property
    def _land(self) -> np.ndarray:
        """Share of land on the grid of the small pictures."""
        path = SOURCES_TEXTURES_DIR / "specular" / "earth" / MASK_FILE
        require_inputs([path])
        with Image.open(path) as water:
            small = water.convert("L").resize(SMALL_SIZE, Image.Resampling.BOX)
        return 1 - np.asarray(small, dtype=np.float32) / 255

    def _window(self) -> list[datetime]:
        """The last slots that have all their polar passes, newest first."""
        until = fetched_until()
        if until is None:
            return []
        latest = min(until, datetime.now(UTC) - LATENCY) - PASSES_AFTER
        slot = latest.replace(
            hour=latest.hour // 3 * 3, minute=0, second=0, microsecond=0
        )
        return [slot - SLOT * i for i in range(WINDOW // SLOT)]

    def _due(self) -> list[datetime]:
        return [
            s
            for s in self._window()
            if not self._mask_path(s).exists() or not self._has_height(s)
        ]

    def is_complete(self, limit: int | None) -> bool:
        return not self._due()

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
        slots: list[datetime] | None = None,
        heights_only: bool = False,
    ) -> None:
        """Compose ``slots``, by default those of the window that are due.

        A slot's mask is composed again when it is missing, or when ``slots``
        or ``force`` asks for it, unless ``heights_only``. Its height is made
        with the mask, and else when it is missing or ``force`` asks for it.
        """
        given = slots is not None
        if slots is None:
            slots = self._window() if force else self._due()
        wanted = slots[:limit]
        done, missing, failed = 0, [], []
        for slot in wanted:
            mask = not heights_only and (
                force or given or not self._mask_path(slot).exists()
            )
            try:
                if mask:
                    self._build(slot)
                if mask or force or not self._has_height(slot):
                    self._build_height(slot)
            except SlotMissing:
                missing.append(f"{slot:%Y%m%d%H}")
            # A damaged file of one slot raises many types.
            except Exception as exc:
                failed.append(f"{slot:%Y%m%d%H}: {type(exc).__name__}: {exc}")
            else:
                done += 1
        logger.info(
            "%s: %d masks composed, %d slots without a picture %s",
            self.name,
            done,
            len(missing),
            missing[:5],
        )
        self._save_metadata(SOURCE_URL, done, complete=False, credits=CREDITS)
        if failed:
            raise DownloadError(
                f"{len(failed)} of {len(wanted)} slots failed: {failed[:5]}"
            )

    def _derived[T: (Infrared, Heights)](
        self,
        slot: datetime,
        derive: Callable[[np.ndarray, list[np.ndarray]], T],
    ) -> T:
        """``derive`` of the slot's full picture and the clear-sky pictures."""
        image = self._picture("full", FULL_SIZE, slot)
        clear = []
        for days in range(1, CLEAR_DAYS + 1):
            try:
                clear.append(
                    self._picture("small", SMALL_SIZE, slot - timedelta(days=days))
                )
            except SlotMissing:
                continue
        if len(clear) < CLEAR_DAYS_NEEDED:
            raise DownloadError(
                f"{len(clear)} days of clear-sky pictures, {CLEAR_DAYS_NEEDED} needed"
            )
        return derive(image, clear)

    def _filled[T: (Infrared, Heights)](
        self,
        slot: datetime,
        derive: Callable[[np.ndarray, list[np.ndarray]], T],
    ) -> T:
        """``derive`` of the slot's picture. The sector of a satellite that it
        lacks comes from the nearest slots that have it."""
        infrared = self._derived(slot, derive)
        for step in range(1, FILL_SLOTS + 1):
            for other in (slot - SLOT * step, slot + SLOT * step):
                if infrared.blank < BLANK_ALLOWED:
                    return infrared
                logger.info(
                    "%s: %.0f%% blank, filled from %s",
                    f"{slot:%Y%m%d%H}",
                    infrared.blank * 100,
                    f"{other:%Y%m%d%H}",
                )
                try:
                    infrared.fill(self._derived(other, derive))
                except SlotMissing:
                    continue
        if infrared.blank >= BLANK_ALLOWED:
            raise DownloadError(
                f"{infrared.blank:.0%} of the infrared picture is blank"
            )
        return infrared

    def _build(self, slot: datetime) -> None:
        mosaics = []
        for hemisphere, granules in zip(
            ("north", "south"),
            load_granules(slot - PASSES_BEFORE, slot + PASSES_AFTER),
            strict=True,
        ):
            if not granules:
                raise DownloadError(f"no passes over the {hemisphere} pole")
            ice = ice_file(hemisphere, slot.date())
            if ice is None:
                logger.warning("%s %s: no sea ice", f"{slot:%Y%m%d%H}", hemisphere)
            mosaics.append(
                self._mosaics[hemisphere].compose(
                    granules, slot, None if ice is None else ice_weight(ice)
                )
            )
        release_free_memory("polar mosaics")
        infrared = self._filled(
            slot, lambda image, clear: infrared_opacity(image, clear, self._land)
        )
        # The map comes last: it marks the slot as done.
        path = self._mask_path(slot)
        path.unlink(missing_ok=True)
        for hemisphere, mosaic in zip(("north", "south"), mosaics, strict=True):
            cap = compose_cap(infrared, mosaic, hemisphere == "north")
            self._write(Image.fromarray(cap), self._cap_path(hemisphere, slot))
        mask = compose_map(infrared, *mosaics)
        path.parent.mkdir(parents=True, exist_ok=True)
        picture = Image.merge(
            "LA",
            (Image.new("L", mask.shape[::-1], 255), Image.fromarray(mask)),
        )
        self._write(picture, path)

    def _build_height(self, slot: datetime) -> None:
        with Image.open(self._mask_path(slot)) as mask:
            opacity = np.asarray(mask.getchannel("A"))
        parts = compose_heights(self._filled(slot, infrared_height), opacity)
        del opacity
        frame = f"{slot:%Y%m%d%H}"
        # The map comes last: it marks the slot as done.
        height_path("map", frame).unlink(missing_ok=True)
        for part in (*PARTS[1:], PARTS[0]):
            path = height_path(part, frame)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._write(Image.fromarray(parts[part]), path)

    @staticmethod
    def _write(picture: Image.Image, path: Path) -> None:
        partial = path.with_name(f".{path.stem}.{os.getpid()}.partial")
        picture.save(partial, "png")
        partial.replace(path)

    def _picture(self, name: str, size: tuple[int, int], slot: datetime) -> np.ndarray:
        """The infrared picture of a slot, from disk or from EUMETView."""
        path = self._infrared_path(name, slot)
        if path.exists():
            with Image.open(path) as stored:
                return np.asarray(stored)
        if size == SMALL_SIZE and (full := self._infrared_path("full", slot)).exists():
            with Image.open(full) as stored:
                picture = stored.reduce(FULL_SIZE[0] // SMALL_SIZE[0])
            self._write(picture, path)
            return np.asarray(picture)
        width, height = size
        step = 360 / width
        corners = [
            (top, left)
            for top in range(0, height, PIECE)
            for left in range(0, width, PIECE)
        ]

        def fetch(corner: tuple[int, int]) -> np.ndarray:
            top, left = corner
            rows, cols = min(PIECE, height - top), min(PIECE, width - left)
            north, west = 90 - top * step, left * step - 180
            bounds = (north - rows * step, west, north, west + cols * step)
            return self._piece(slot, bounds, cols, rows)

        picture = np.empty((height, width), dtype=np.uint8)
        with ThreadPoolExecutor(WORKERS) as pool:
            for (top, left), piece in zip(
                corners, pool.map(fetch, corners), strict=True
            ):
                rows, cols = piece.shape
                picture[top : top + rows, left : left + cols] = piece
        self._write(Image.fromarray(picture), path)
        return picture

    def _piece(
        self,
        slot: datetime,
        bounds: tuple[float, float, float, float],
        width: int,
        height: int,
    ) -> np.ndarray:
        params = {
            "service": "WMS",
            "version": "1.3.0",
            "request": "GetMap",
            "layers": LAYER,
            "styles": "",
            "crs": "EPSG:4326",
            "bbox": ",".join(str(b) for b in bounds),
            "width": width,
            "height": height,
            # Palette PNG: half the size of the RGB one, with the same greys.
            "format": "image/png8",
            "time": f"{slot:%Y-%m-%dT%H}:00:00.000Z",
        }
        reason, wait = "", RETRY_PAUSE_SECONDS
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(wait)
            wait = RETRY_PAUSE_SECONDS
            try:
                response = self.client.get(WMS_URL, params=params, timeout=300.0)
            except httpx.TransportError as exc:
                reason = type(exc).__name__
                continue
            if (pause := transient_wait(response, wait)) is not None:
                reason, wait = f"HTTP {response.status_code}", pause
                continue
            response.raise_for_status()
            if "Nearest value used" in response.headers.get("warning", ""):
                raise SlotMissing
            if not response.headers.get("content-type", "").startswith("image/png"):
                if "InvalidDimensionValue" in response.text:
                    raise SlotMissing
                reason, wait = response.text[:200], REPEAT_PAUSE_SECONDS
                continue
            with Image.open(io.BytesIO(response.content)) as piece:
                return np.asarray(piece.convert("L"))
        raise DownloadError(f"EUMETView did not answer for {slot:%Y%m%d%H}: {reason}")


class EarthCloudHeightsDownloader(EarthCloudsDownloader):
    """Give every stored mask that lacks one its height: the backfill.

    A slot waits until its full infrared picture is on disk, so the backfill
    fetches no full picture again.
    """

    name = PROVIDERS.EARTH_CLOUD_HEIGHTS
    metadata_name = "heights-metadata.json"

    def _window(self) -> list[datetime]:
        """The stored masks with their full picture, newest first."""
        slots = (
            datetime.strptime(
                "".join(path.relative_to(self.out_dir).with_suffix("").parts),
                "%Y%m%d%H",
            ).replace(tzinfo=UTC)
            for path in self.out_dir.glob("*/*/*/*.png")
        )
        return sorted(
            (s for s in slots if self._infrared_path("full", s).exists()),
            reverse=True,
        )

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
        slots: list[datetime] | None = None,
        heights_only: bool = True,
    ) -> None:
        super().download(
            limit, epoch=epoch, force=force, slots=slots, heights_only=True
        )
