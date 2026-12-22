"""Cloud layers of one Earth cloud snapshot, from a global weather model.

The satellite picture says where the cloud is and gives its top. The model
gives what the picture cannot see: the base, the layers under the top, and
the type. ``ICON`` makes the slots of the runs that DWD still keeps (a day),
each from the newest run at or before it. Older slots at the run hours come
from their analysis: ``ICON_ARCHIVE`` (the same files, from a public copy)
where the copy has the run, else ``GFS``. Where ICON has a slot, ICON wins.

The model's cloud is not where the satellite's is, so each field except
``ceiling`` and the winds describes the nearest cloud of the model: read
where the model has cloud, filled smoothly from the cloud around elsewhere.

``served`` puts the heights in this order, in bytes, with ``top`` the
smaller of the satellite's top (the height pass's map, lowest over the
pixel) and ``ceiling``:

- ``ground <= base <= top - THIN_KM``. Where both cannot hold, the ground wins.
- ``base <= lower_top <= upper_base <= ceiling``, and ``lower_top`` and
  ``upper_base`` are at most ``top`` where that is above ``base``.
- ``upper_base == lower_top`` marks one layer; any other gap is at least
  ``GAP_KM``.
- ``ceiling >= base + THIN_KM``.

Fields, in the order of ``FIELDS``, each ``WIDTH`` × ``WIDTH / 2`` from 90° N
and 180° W, stacked with the layout of ``cloud_tiles.stack``:

- ``base``, ``lower_top``, ``upper_base``, ``ceiling``: km above sea level,
  0 to ``HEIGHT_KM``.
- ``low``, ``mid``, ``high``: cloud cover from the ground to 800 hPa, 800 to
  400 hPa, above 400 hPa, 0 to 1.
- ``convective``: share of the cloud around where the convection scheme of
  the model is active, 0 to 1.
- ``u700``, ``v700``, ``u300``, ``v300``: wind east and north at 700 and 300
  hPa. Byte ``WIND_ZERO`` is no wind, 0 and 254 are ``-WIND_MS`` and
  ``WIND_MS`` m/s.

What each model gives:

=========== ============================== =====================================
field       ICON                           GFS
=========== ============================== =====================================
profile     ``CLC`` on model levels 39 to  ``TCDC`` on 38 pressure levels, each
            120, bounded by ``HHL``        from halfway to the level below to
                                           halfway to the one above (``HGT``);
                                           made cloudy where the low cloud class,
                                           the boundary layer's cloud or a cloud
                                           ceiling under ``Gfs.ceiling_m`` say so
base where  filled from the cloud around   the lifting condensation level where
no cloud                                   the cloud around is low, else filled
ground      ``HHL`` of the lowest level    ``HGT`` of the surface
low         ``CLCL``                       ``LCDC``
mid, high   ``CLCM``, ``CLCH``             ``TCDC`` of the levels in each band,
                                           maximum-random overlap
convective  ``HBAS_CON``, ``HTOP_CON``     ``TCDC`` of the convective cloud
                                           layer, or ``CAPE`` of the lowest 180
                                           hPa over ``Gfs.cape``
winds       ``U``, ``V`` at 700, 300 hPa   ``UGRD``, ``VGRD`` at 700, 300 mb
=========== ============================== =====================================

GFS's pressure levels miss most thin low cloud, hence the class fields. The
analysis has none of them, so they come from the hour after the slot. ``low``
is GFS's own ``LCDC``, whose band reaches above 800 hPa: on a check slot it
matched ICON's better than the profile did.

On disk, under ``MODEL_DIR``:

- ``YYYYMMDDHH.png``: the stored picture, with its model and that model's
  recipe in text chunks. The ingest exports only current ones.
- ``.fetch/<Model.folder>/YYYYMMDDHH/``: the files of a slot not composed
  yet, one per name of ``Model.files``, and the ``.idx`` indexes they were cut
  by. They wait there across runs.
- ``raw/gfs/YYYYMMDDHH/``: the same for a composed GFS slot, kept, so that a
  new GFS recipe recomposes a year with no download. ICON's files are not
  kept: 222 MB a slot.

Licences: DWD open data, CC BY 4.0 (the archive copies DWD's files
unchanged); NOAA GFS, public domain.
"""

import contextlib
import functools
import itertools
import logging
import os
import shutil
import socket
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import ClassVar, NamedTuple, Self
from xml.etree import ElementTree

import cv2
import httpx
import numpy as np
from PIL import Image, PngImagePlugin
from scipy import ndimage
from scipy.spatial import KDTree

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import (
    Downloader,
    DownloadError,
    transient_wait,
)
from space_map_data.download.providers.images.earth_cloud_height import (
    HEIGHT_KM,
    _as_bytes,
    height_path,
)
from space_map_data.download.providers.images.earth_glo90 import Pace
from space_map_data.download.providers.images.earth_polar_clouds import (
    ATTEMPTS,
    RETRY_PAUSE_SECONDS,
    _get,
)
from space_map_data.ingest.providers.textures.cloud_tiles import GUTTER, stack
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

MODEL_DIR = SOURCES_TEXTURES_DIR / "clouds-model"
WIDTH = 2048
FIELDS = (
    "base",
    "lower_top",
    "upper_base",
    "ceiling",
    "low",
    "mid",
    "high",
    "convective",
    "u700",
    "v700",
    "u300",
    "v300",
)
# The stored picture also holds the ground of the model, in height bytes.
STORED = (*FIELDS, "ground")
WIND_MS = 100.0
WIND_ZERO = 127
CLOUDY = 20.0
GAP_KM = 0.5
# The least thickness of cloud from the base to the top.
THIN_KM = 0.3
CEILING_KM = 50.0
CEILING_MARGIN_KM = 0.5
RUN_HOURS = 6
# DWD keeps the runs of the last day.
KEPT = timedelta(hours=24)
# How far back GFS fills the slots by default.
BACKFILL = timedelta(days=365)
# Bytes per second over the whole run, on all connections.
RATE = 3e6
# A slot is due this long after it at the earliest.
LATENCY = timedelta(hours=3)
FETCH = ".fetch"
RAW = "raw"
_CHUNK = 1 << 16
# The grid of the model is sampled at twice the width, then averaged.
_FINE = 2
_EARTH_KM = 6371.0
# Sigma of the blur of ``convective``, in pixels.
_CONVECTIVE_BLUR = 1.0
# Height of the lifting condensation level over the ground per kelvin of
# dew-point depression (Espy).
_LCL_M_PER_K = 125.0
# The cover of a layer that a cloud class field says is cloudy.
_CLASS_COVER = 50.0
# GFS's condensation level is the base only where the cloud around tops out
# under this: under a higher deck it would make towers from near the ground.
_CLEAR_BASE_TOP_KM = 3.0


def _partial(path: Path) -> Path:
    """Where ``path`` is written before it is renamed into place. Named after
    the writer: collectors on several hosts share the folder over NFS."""
    return path.with_name(f".{path.name}.{socket.gethostname()}.{os.getpid()}.part")


def model_path(frame: str) -> Path:
    """The model picture of a ``YYYYMMDDHH`` frame."""
    return MODEL_DIR / f"{frame}.png"


def run_of(slot: datetime) -> tuple[datetime, int]:
    """The newest run at or before ``slot``, and the step in hours."""
    run = slot.replace(hour=slot.hour // RUN_HOURS * RUN_HOURS)
    return run, (slot - run) // timedelta(hours=1)


def read_grib(path: Path) -> np.ndarray:
    """The values of the first message of a GRIB file, as float32. NaN where
    the message has no value."""
    # Only this source needs the binary of eccodes.
    import eccodes

    with path.open("rb") as file:
        try:
            message = eccodes.codes_grib_new_from_file(file)
            if message is None:
                raise DownloadError(f"{path.name} holds no GRIB message")
            try:
                values = eccodes.codes_get_values(message).astype(np.float32)
                if eccodes.codes_get(message, "bitmapPresent"):
                    missing = eccodes.codes_get(message, "missingValue")
                    values[values == np.float32(missing)] = np.nan
                return values
            finally:
                eccodes.codes_release(message)
        except eccodes.CodesInternalError as error:
            raise DownloadError(f"{path.name}: {error}") from error


class Part(NamedTuple):
    """A file of a slot: a whole file, or one message of a file with an
    ``.idx`` index."""

    url: str
    # The message's line of the index after the date, ``VAR:LEVEL:STEP:``.
    message: str | None = None


@dataclass
class Cells:
    """What ``compose`` takes from a model, per cell of its grid."""

    lat: np.ndarray
    lon: np.ndarray
    # (cover in %, bottom, top in m above sea level) per layer, from the
    # ground up. Read once.
    profile: Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]
    # m above sea level.
    ground: np.ndarray
    # 0 to 1, by field.
    covers: dict[str, np.ndarray]
    # Where the convection scheme is active.
    convective: np.ndarray
    # m/s, by field.
    winds: dict[str, np.ndarray]
    # The base, in m above sea level, where the model has no cloud and the
    # cloud around is low. None fills it from the cloud around everywhere.
    clear_base: np.ndarray | None = None


class Model(ABC):
    """A weather model: the files a slot needs, and the cells they give."""

    # Named in the stored picture, with the recipe. A stored picture of
    # another recipe is not current: it is composed again and not exported.
    name: str
    recipe: int
    source: str
    credit: str
    organisation: str
    # Whether the files of a composed slot are kept (see the module docstring).
    keeps_files: bool
    # Of the files under ``FETCH`` and ``RAW``: one per file source, so that
    # collectors of one model never clear each other's.
    folder: str

    @abstractmethod
    def files(self, slot: datetime) -> dict[str, Part]:
        """The files of ``slot``, by name."""

    @abstractmethod
    def cells(self, read: Callable[[str], np.ndarray]) -> Cells:
        """The cells, from the files that ``read`` gives by name."""


class Icon(Model):
    name = "icon"
    recipe = 2
    credit = "Deutscher Wetterdienst ICON, CC BY 4.0"
    organisation = "DWD"
    keeps_files = False
    # Model levels from about 29 km down to the ground. ``HHL`` level k is the
    # top of layer k, k + 1 its bottom. The last level is the ground.
    levels = range(39, 121)
    ground = f"HHL_{levels[-1] + 1}"
    covers: ClassVar = {"low": "CLCL", "mid": "CLCM", "high": "CLCH"}
    winds: ClassVar = {
        "u700": ("U", 70000),
        "v700": ("V", 70000),
        "u300": ("U", 30000),
        "v300": ("V", 30000),
    }

    def __init__(
        self,
        source: str = "https://opendata.dwd.de/weather/nwp/v1/m/icon/p/",
        folder: str = "icon",
    ) -> None:
        """``source`` holds DWD's tree of files, from ``p/`` down."""
        self.source = source
        self.folder = folder

    def files(self, slot: datetime) -> dict[str, Part]:
        run, step = run_of(slot)
        stamp = f"r/{run:%Y-%m-%dT%H}%3A00/s/PT{{:03d}}H00M.grib2"
        at, first = stamp.format(step), stamp.format(0)
        urls = {name: f"{self.source}{name}/{first}" for name in ("CLAT", "CLON")}
        for name in (*self.covers.values(), "HBAS_CON", "HTOP_CON"):
            urls[name] = f"{self.source}{name}/{at}"
        for field, (name, pascal) in self.winds.items():
            urls[field] = f"{self.source}{name}/lvt1/100/lv1/{pascal}/{at}"
        for level in self.levels:
            urls[f"CLC_{level}"] = f"{self.source}CLC/lvt1/150/lv1/{level}/{at}"
        for level in (*self.levels, self.levels[-1] + 1):
            urls[f"HHL_{level}"] = f"{self.source}HHL/lvt1/150/lv1/{level}/{first}"
        return {name: Part(url) for name, url in urls.items()}

    def cells(self, read: Callable[[str], np.ndarray]) -> Cells:
        def profile() -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
            bottom = read(self.ground)
            for level in reversed(self.levels):
                top = read(f"HHL_{level}")
                yield read(f"CLC_{level}"), bottom, top
                bottom = top

        base, top = read("HBAS_CON"), read("HTOP_CON")
        return Cells(
            lat=read("CLAT"),
            lon=read("CLON"),
            profile=profile(),
            ground=read(self.ground),
            covers={field: read(name) / 100 for field, name in self.covers.items()},
            convective=(base > 0) & (top > base),
            winds={field: read(field) for field in self.winds},
        )


class Gfs(Model):
    name = "gfs"
    recipe = 3
    source = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/"
    credit = "NOAA GFS"
    organisation = "NOAA"
    keeps_files = True
    folder = "gfs"
    # Pressure levels in hPa, from the ground up: those of the main file, and
    # those that only the secondary file (``pgrb2b``) has.
    levels = (
        1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600,
        550, 500, 450, 400, 350, 300, 250, 200, 150, 100, 50,
    )  # fmt: skip
    extra_levels = (
        875, 825, 775, 725, 675, 625, 575, 525, 475, 425, 375, 325, 275, 225, 175, 125,
    )  # fmt: skip
    # The pressures that bound the bands of the covers from the profile, as
    # ICON's.
    bands: ClassVar = {"mid": (400, 800), "high": (0, 400)}
    winds: ClassVar = {
        "u700": "UGRD:700 mb",
        "v700": "VGRD:700 mb",
        "u300": "UGRD:300 mb",
        "v300": "VGRD:300 mb",
    }
    rows, cols = 721, 1440
    # Only a ceiling under this marks a base: higher ones raise the model's
    # tops, and so the cap on the satellite's low cloud read high.
    ceiling_m = 3000.0
    # Above this CAPE of the lowest 180 hPa, in J/kg, convection is active.
    cape = 25.0

    def files(self, slot: datetime) -> dict[str, Part]:
        run, step = run_of(slot)
        if step:
            raise ValueError(f"GFS has no analysis at {slot:%Y-%m-%d %H} UTC")
        stem = f"{self.source}gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run:%H}z"
        analysis = f"{stem}.pgrb2.0p25.f000"
        secondary = f"{stem}.pgrb2b.0p25.f000"
        # 0-1 h means, or the state 1 h on: the analysis lacks these.
        next_hour = f"{stem}.pgrb2.0p25.f001"
        parts = {
            "ground": Part(analysis, "HGT:surface:anl:"),
            "surface": Part(analysis, "PRES:surface:anl:"),
            "low": Part(analysis, "LCDC:low cloud layer:anl:"),
            "ceiling": Part(analysis, "HGT:cloud ceiling:anl:"),
            "t2m": Part(analysis, "TMP:2 m above ground:anl:"),
            "d2m": Part(analysis, "DPT:2 m above ground:anl:"),
            "pbl_height": Part(analysis, "HPBL:surface:anl:"),
            "cape": Part(analysis, "CAPE:180-0 mb above ground:anl:"),
            "pbl_cloud": Part(
                next_hour, "TCDC:boundary layer cloud layer:0-1 hour ave fcst:"
            ),
            "low_bottom": Part(
                next_hour, "PRES:low cloud bottom level:0-1 hour ave fcst:"
            ),
            "low_top": Part(next_hour, "PRES:low cloud top level:0-1 hour ave fcst:"),
            "convective_cloud": Part(
                next_hour, "TCDC:convective cloud layer:1 hour fcst:"
            ),
        }
        for level in (*self.levels, *self.extra_levels):
            url = analysis if level in self.levels else secondary
            parts[f"HGT_{level}"] = Part(url, f"HGT:{level} mb:anl:")
            parts[f"TCDC_{level}"] = Part(url, f"TCDC:{level} mb:anl:")
        for field, message in self.winds.items():
            parts[field] = Part(analysis, f"{message}:anl:")
        return parts

    def cells(self, read: Callable[[str], np.ndarray]) -> Cells:
        lat, lon = np.meshgrid(
            90 - np.arange(self.rows) * 180 / (self.rows - 1),
            np.arange(self.cols) * 360 / self.cols,
            indexing="ij",
        )

        def field(name: str) -> np.ndarray:
            values = read(name)
            if values.size != lat.size:
                raise DownloadError(
                    f"GFS {name} of {values.size} cells, {lat.size} known"
                )
            return values

        ground = field("ground")
        levels = sorted((*self.levels, *self.extra_levels), reverse=True)
        heights = [field(f"HGT_{level}") for level in levels]
        levels_covers = [
            np.where(height >= ground, field(f"TCDC_{level}"), 0)
            for level, height in zip(levels, heights, strict=True)
        ]
        edges = [ground]
        edges += [(a + b) / 2 for a, b in itertools.pairwise(heights)]
        edges.append(heights[-1] + (heights[-1] - heights[-2]) / 2)
        edges = [np.maximum(edge, ground) for edge in edges]
        bands = {"low": field("low") / 100}
        for band_name, (top, bottom) in self.bands.items():
            band = [
                cover
                for level, cover in zip(levels, levels_covers, strict=True)
                if top < level <= bottom
            ]
            bands[band_name] = _overlap(band) / 100

        def height(pascal: np.ndarray) -> np.ndarray:
            return _height_of(pascal, levels, heights, ground, field("surface"))

        condensation = ground + _LCL_M_PER_K * np.maximum(
            field("t2m") - field("d2m"), 0
        )
        pbl_top = ground + field("pbl_height")
        pbl = field("pbl_cloud") >= CLOUDY
        ceiling = field("ceiling")
        ceiling = np.where(ceiling < self.ceiling_m, ceiling, np.nan)
        covers = levels_covers
        for bottom, top in (
            (height(field("low_bottom")), height(field("low_top"))),
            (
                np.where(pbl, np.minimum(condensation, pbl_top - 100), np.nan),
                np.where(pbl, pbl_top, np.nan),
            ),
            (ceiling, ceiling + 1),
        ):
            covers = _with_cloud(covers, edges, bottom, top)
        convective = (np.nan_to_num(field("convective_cloud")) > 0) | (
            field("cape") > self.cape
        )
        return Cells(
            lat=lat.ravel(),
            lon=lon.ravel(),
            profile=zip(covers, edges[:-1], edges[1:], strict=True),
            ground=ground,
            covers=bands,
            convective=convective,
            winds={name: field(name) for name in self.winds},
            clear_base=condensation,
        )


def _height_of(
    pascal: np.ndarray,
    levels: list[int],
    heights: list[np.ndarray],
    ground: np.ndarray,
    surface: np.ndarray,
) -> np.ndarray:
    """The height in m of a pressure in each cell, linear in its log between
    the ``levels`` (hPa, ground up) of ``heights`` and the ground. NaN where
    the pressure is NaN or above the levels."""
    hpa, surface = pascal / 100, surface / 100
    out = np.where(hpa >= surface, ground, np.nan).astype(np.float32)
    # The first pair reaches from the ground to the first level.
    column = [(np.inf, ground), *zip(levels, heights, strict=True)]
    for (a, height_a), (b, height_b) in itertools.pairwise(column):
        low = np.minimum(a, surface)
        low_height = np.where(a <= surface, height_a, ground)
        inside = (hpa <= low) & (hpa > b) & (b < surface)
        share = np.log(low / hpa) / np.maximum(np.log(low / b), 1e-6)
        out = np.where(inside, low_height + (height_b - low_height) * share, out)
    return out


def _with_cloud(
    covers: list[np.ndarray],
    edges: list[np.ndarray],
    bottom: np.ndarray,
    top: np.ndarray,
) -> list[np.ndarray]:
    """``covers`` of the layers between ``edges``, cloudy at least at
    ``_CLASS_COVER`` where they meet the cloud from ``bottom`` to ``top`` (m;
    NaN is none)."""
    known = np.isfinite(bottom) & np.isfinite(top) & (top > bottom)
    return [
        np.where(
            known & (high > bottom) & (low < top) & (high > low),
            np.maximum(cover, _CLASS_COVER),
            cover,
        )
        for cover, low, high in zip(covers, edges[:-1], edges[1:], strict=True)
    ]


def _overlap(covers: list[np.ndarray]) -> np.ndarray:
    """The cover of a column of layers' covers in %, from the ground up:
    adjacent cloudy layers overlap at most, separate ones at random."""
    clear = np.ones_like(covers[0], np.float64)
    below = np.zeros_like(clear)
    for cover in covers:
        share = np.clip(cover, 0, 100) / 100
        clear *= (1 - np.maximum(share, below)) / np.maximum(1 - below, 1e-6)
        below = share
    return (1 - np.clip(clear, 0, 1)).astype(np.float32) * 100


ICON = Icon()
# Most runs since 2026-08-25, as DWD published them (checked byte for byte).
ARCHIVE = "https://data.source.coop/bkr/icon"
ICON_ARCHIVE = Icon(f"{ARCHIVE}/icon/p/", "icon-archive")
GFS = Gfs()
# ICON first: it wins where both have a slot.
MODELS = {model.name: model for model in (ICON, GFS)}


def credit(names: Collection[str]) -> str | None:
    """The credit of pictures of the models ``names``; None for none."""
    credits = [model.credit for model in MODELS.values() if model.name in names]
    return f"Cloud layers: modified from {'; '.join(credits)}" if credits else None


@dataclass
class Layers:
    """The cloud layers of each cell of the model, in km above sea level.

    A cell without cloud has NaN in every field.
    """

    base: np.ndarray
    lower_top: np.ndarray
    upper_base: np.ndarray
    top: np.ndarray

    @classmethod
    def of(cls, profile: Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> Self:
        """Layers of a ``profile`` of (cover in %, bottom, top in m) per model
        layer, from the ground up."""
        first_layer = next(profile)
        shape = first_layer[0].shape
        layers = cls(*(np.full(shape, np.nan, np.float32) for _ in range(4)))
        gap = np.zeros(shape, np.float32)
        closed = np.zeros(shape, bool)
        for cover, bottom, top in itertools.chain([first_layer], profile):
            bottom, top = bottom / 1000, top / 1000
            cloudy = cover >= CLOUDY
            below = ~np.isnan(layers.base)
            closed |= below & (gap >= GAP_KM)
            first = cloudy & ~below
            layers.base[first] = bottom[first]
            lower = cloudy & ~closed
            layers.lower_top[lower] = top[lower]
            upper = cloudy & closed & np.isnan(layers.upper_base)
            layers.upper_base[upper] = bottom[upper]
            layers.top[cloudy] = top[cloudy]
            gap = np.where(cloudy, 0, gap + (top - bottom))
        single = ~np.isnan(layers.base) & np.isnan(layers.upper_base)
        layers.upper_base[single] = layers.lower_top[single]
        return layers


class Grid:
    """Sampling of the model's cells onto the picture's grid."""

    # The last grid built: a model's cells are the same from slot to slot, and
    # the tree takes seconds.
    _last: ClassVar[tuple[np.ndarray, np.ndarray, int, Grid] | None] = None

    @classmethod
    def of(cls, lat: np.ndarray, lon: np.ndarray, width: int = WIDTH) -> Grid:
        """The grid of these cells, the last one when they are its cells."""
        last = cls._last
        if (
            last is not None
            and last[2] == width
            and np.array_equal(last[0], lat)
            and np.array_equal(last[1], lon)
        ):
            return last[3]
        grid = cls(lat, lon, width)
        cls._last = (lat, lon, width, grid)
        return grid

    def __init__(self, lat: np.ndarray, lon: np.ndarray, width: int = WIDTH) -> None:
        tree = KDTree(_unit(lat, lon))
        fine = width * _FINE
        cols = (np.arange(fine) + 0.5) * 360 / fine - 180
        self.index = np.empty((fine // 2, fine), np.int32)
        for top in range(0, fine // 2, 256):
            rows = 90 - (np.arange(top, min(top + 256, fine // 2)) + 0.5) * 180 / (
                fine // 2
            )
            grid_lat, grid_lon = np.meshgrid(rows, cols, indexing="ij")
            _, near = tree.query(_unit(grid_lat, grid_lon), workers=4)
            self.index[top : top + len(rows)] = near

    def mean(self, values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The mean of the cells' ``values`` over each pixel; NaN is no value.

        Returns the mean, and the share of the pixel that has a value.
        """
        fine = values[self.index]
        known = ~np.isnan(fine)
        weight = _box(known.astype(np.float32))
        total = _box(np.where(known, fine, 0))
        return np.where(weight > 0, total / np.maximum(weight, 1e-6), np.nan), weight

    def highest(self, values: np.ndarray) -> np.ndarray:
        """The highest of the cells' ``values`` in each pixel; NaN where none
        has a value."""
        fine = values[self.index]
        fine[np.isnan(fine)] = -np.inf
        rows, cols = fine.shape[0] // _FINE, fine.shape[1] // _FINE
        high = fine.reshape(rows, _FINE, cols, _FINE).max(axis=(1, 3))
        return np.where(np.isfinite(high), high, np.nan).astype(np.float32)


def _unit(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    phi, lam = np.radians(lat), np.radians(lon)
    return np.stack(
        (np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)), axis=-1
    )


def _box(values: np.ndarray) -> np.ndarray:
    rows, cols = values.shape[0] // _FINE, values.shape[1] // _FINE
    return values.reshape(rows, _FINE, cols, _FINE).mean(axis=(1, 3), dtype=np.float32)


def fill(values: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """``values`` where ``weight`` is 1, and a smooth fill from the values
    around where it is less, across the date line.

    Push-pull: each coarser level holds the weighted mean of the one below.
    Going back up, a pixel mixes its own value and the enlarged coarser one
    by its weight.
    """
    cols = values.shape[1]
    pad = cols // 4
    known = np.where(weight > 0, values, 0).astype(np.float32)
    levels = [
        (
            np.pad(known * weight, ((0, 0), (pad, pad)), mode="wrap"),
            np.pad(weight.astype(np.float32), ((0, 0), (pad, pad)), mode="wrap"),
        )
    ]
    while min(levels[-1][1].shape) >= 4 and levels[-1][1].min() == 0:
        total, share = levels[-1]
        levels.append((_halve(total), _halve(share)))
    total, share = levels[-1]
    if share.max() == 0:
        return np.zeros_like(values, dtype=np.float32)
    estimate = np.where(
        share > 0,
        total / np.maximum(share, 1e-6),
        np.average(total / np.maximum(share, 1e-6), weights=share),
    )
    for total, share in reversed(levels[:-1]):
        up = cv2.resize(estimate, share.shape[::-1], interpolation=cv2.INTER_LINEAR)
        own = total / np.maximum(share, 1e-6)
        estimate = np.where(share > 0, share * own + (1 - share) * up, up)
    return estimate[:, pad : pad + cols].astype(np.float32)


def _halve(values: np.ndarray) -> np.ndarray:
    rows, cols = values.shape[0] // 2 * 2, values.shape[1] // 2 * 2
    return values[:rows, :cols].reshape(rows // 2, 2, cols // 2, 2).mean(axis=(1, 3))


def ceiling(top: np.ndarray) -> np.ndarray:
    """The highest ``top`` in a box of about ``CEILING_KM`` around each pixel,
    plus the margin. ``HEIGHT_KM`` where there is none. The reach in columns
    grows towards the poles, up to a quarter of the width. The box does not
    reach across a pole."""
    rows, cols = top.shape
    reach = CEILING_KM / (_EARTH_KM * np.pi / rows)
    high = np.where(np.isnan(top), -1, top).astype(np.float32)
    lat = np.radians(90 - (np.arange(rows) + 0.5) * 180 / rows)
    widths = np.minimum(
        np.ceil(reach / np.maximum(np.cos(lat), 1e-3)), cols // 4
    ).astype(int)
    pad = int(widths.max())
    wide = np.pad(high, ((0, 0), (pad, pad)), mode="wrap")
    across = np.empty_like(high)
    for width in np.unique(widths):
        band = widths == width
        along = ndimage.maximum_filter1d(wide[band], 2 * width + 1, axis=1)
        across[band] = along[:, pad : pad + cols]
    down = int(np.ceil(reach))
    highest = ndimage.maximum_filter1d(across, 2 * down + 1, axis=0, mode="nearest")
    return np.where(highest < 0, HEIGHT_KM, highest + CEILING_MARGIN_KM).astype(
        np.float32
    )


def compose(cells: Cells, width: int = WIDTH) -> dict[str, np.ndarray]:
    """The fields of ``STORED`` in bytes, from the cells of a model."""
    grid = Grid.of(cells.lat, cells.lon, width)
    layers = Layers.of(cells.profile)
    cloud = ~np.isnan(layers.base)
    base, weight = grid.mean(layers.base)
    km = {"base": fill(base, weight)}
    for name in ("lower_top", "upper_base"):
        km[name] = fill(grid.mean(getattr(layers, name))[0], weight)
    if cells.clear_base is not None:
        clear = grid.mean(cells.clear_base)[0] / 1000
        km["base"] = np.where(
            km["lower_top"] < _CLEAR_BASE_TOP_KM,
            weight * np.nan_to_num(base) + (1 - weight) * clear,
            km["base"],
        )
    km["ceiling"] = ceiling(grid.highest(layers.top))
    del layers
    result = {name: _as_bytes(value) for name, value in km.items()}
    ground = grid.mean(cells.ground)[0] / 1000
    # Rounded up, so that no base is under the ground.
    result["ground"] = _levels(ground.clip(0, HEIGHT_KM))
    for field, cover in cells.covers.items():
        cover = np.where(cloud, cover, np.nan)
        result[field] = _share_bytes(fill(grid.mean(cover)[0], weight))
    convective = np.where(cloud, cells.convective, np.nan).astype(np.float32)
    share = fill(grid.mean(convective)[0], weight)
    # The scheme switches on and off from cell to cell.
    share = ndimage.gaussian_filter(share, _CONVECTIVE_BLUR, mode=("nearest", "wrap"))
    result["convective"] = _share_bytes(share)
    for field, wind in cells.winds.items():
        wind = grid.mean(wind)[0] / WIND_MS
        result[field] = np.rint(WIND_ZERO * (1 + wind.clip(-1, 1))).astype(np.uint8)
    return {field: result[field] for field in STORED}


def _share_bytes(share: np.ndarray) -> np.ndarray:
    return np.rint(share.clip(0, 1) * 255).astype(np.uint8)


def _levels(km: float | np.ndarray) -> np.ndarray:
    """``km`` in height bytes, rounded up."""
    return np.ceil(np.asarray(km) * (255 / HEIGHT_KM) - 1e-6).astype(np.uint8)


def satellite_top(height: np.ndarray, width: int = WIDTH) -> np.ndarray:
    """The lowest of the height pass's ``height`` map over each pixel of a
    field ``width`` wide, in bytes."""
    factor = height.shape[1] // width
    if height.shape != (width // 2 * factor, width * factor):
        raise ValueError(f"height {height.shape} does not shrink to {width} wide")
    return height.reshape(width // 2, factor, width, factor).min(axis=(1, 3))


def ordered(
    fields: dict[str, np.ndarray], satellite: np.ndarray
) -> dict[str, np.ndarray]:
    """The fields of ``FIELDS`` from those of ``STORED``, with the heights in
    the order of the module docstring. ``satellite`` is the satellite's top in
    bytes on the same grid."""
    h = {name: fields[name].astype(np.int16) for name in (*FIELDS[:4], "ground")}
    thin, gap = (int(_levels(km)) for km in (THIN_KM, GAP_KM))
    top = np.minimum(satellite.astype(np.int16), h["ceiling"])
    base = np.maximum(np.minimum(h["base"], top - thin), h["ground"])
    lower = np.clip(h["lower_top"], base, np.maximum(top, base))
    upper = np.clip(h["upper_base"], lower, np.maximum(top, lower))
    upper = np.where(upper - lower < gap, lower, upper)
    heights = {
        "base": base,
        "lower_top": lower,
        "upper_base": upper,
        "ceiling": np.maximum(h["ceiling"], np.maximum(upper, base + thin)),
    }
    return {
        name: heights[name].astype(np.uint8) if name in heights else fields[name]
        for name in FIELDS
    }


def model_of(path: Path) -> Model | None:
    """The model named by the stored picture at ``path``, whatever its
    recipe."""
    with Image.open(path) as picture:
        return MODELS.get(picture.info.get("model"))


def is_current(path: Path, model: str | None = None) -> bool:
    """Whether a stored picture of its model's recipe is at ``path``, and
    from ``model`` when given."""
    if not path.exists():
        return False
    with Image.open(path) as picture:
        info = picture.info
    known = MODELS.get(info.get("model"))
    return (
        known is not None
        and info.get("recipe") == str(known.recipe)
        and model in (None, known.name)
    )


def read_model(path: Path) -> dict[str, np.ndarray] | None:
    """The fields of ``STORED`` of a stored picture, or None when it has
    another recipe."""
    if not is_current(path):
        return None
    with Image.open(path) as picture:
        stacked = np.asarray(picture.convert("L"))
    rows = (len(stacked) - (len(STORED) - 1) * GUTTER) // len(STORED)
    return {
        name: stacked[i * (rows + GUTTER) : i * (rows + GUTTER) + rows]
        for i, name in enumerate(STORED)
    }


def served(frame: str) -> np.ndarray | None:
    """The picture of a frame for the export: the fields of ``FIELDS`` in
    order, stacked. None when the stored picture has another recipe."""
    fields = read_model(model_path(frame))
    if fields is None:
        return None
    with Image.open(height_path("map", frame)) as picture:
        satellite = satellite_top(np.asarray(picture), fields["base"].shape[1])
    return stack(*ordered(fields, satellite).values())


def write_model(fields: dict[str, np.ndarray], path: Path, model: Model) -> None:
    """Store the fields of ``STORED`` stacked, with the model's name and
    recipe in text chunks."""
    info = PngImagePlugin.PngInfo()
    info.add_text("recipe", str(model.recipe))
    info.add_text("model", model.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = _partial(path)
    Image.fromarray(stack(*(fields[name] for name in STORED))).save(
        partial, "png", pnginfo=info
    )
    partial.replace(path)


def every_run(first: datetime, last: datetime) -> list[datetime]:
    """The run hours from ``first`` to ``last``, both included, newest
    first."""
    hours = timedelta(hours=RUN_HOURS)
    slot = last.replace(
        hour=last.hour // RUN_HOURS * RUN_HOURS, minute=0, second=0, microsecond=0
    )
    slots = []
    while slot >= first:
        slots.append(slot)
        slot -= hours
    return slots


def _kept(slot: datetime) -> bool:
    """Whether DWD still keeps the ICON run of ``slot``."""
    return run_of(slot)[0] > datetime.now(UTC) - KEPT


def _spans(index: str) -> dict[str, tuple[int, int | None]]:
    """The byte range of each message of a GRIB ``.idx`` index, by its line
    after the date; the last one reaches to the end."""
    lines = [line.split(":", 3) for line in index.splitlines() if line]
    starts = [int(line[1]) for line in lines]
    ends = [start - 1 for start in starts[1:]] + [None]
    return {
        line[3]: (start, end)
        for line, start, end in zip(lines, starts, ends, strict=True)
    }


class EarthCloudModelDownloader(Downloader):
    """Fetch ICON for the slots of the last day that lack its picture.

    DWD keeps a run for a day, so a slot is due only that long. A picture of
    another model there is replaced. One pace holds the whole run to
    ``RATE``.
    """

    name = PROVIDERS.EARTH_CLOUD_MODEL
    model: Model = ICON
    connections = 1

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = MODEL_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._pace = Pace(RATE)

    def _due(
        self, force: bool = False, slots: list[datetime] | None = None
    ) -> list[datetime]:
        """The slots of ``slots``, by default those of the runs that DWD
        keeps, newest first, that have no ICON picture of this recipe, or all
        when ``force``."""
        if slots is None:
            latest = datetime.now(UTC) - LATENCY
            slot = latest.replace(
                hour=latest.hour // 3 * 3, minute=0, second=0, microsecond=0
            )
            slots = []
            while _kept(slot):
                slots.append(slot)
                slot -= timedelta(hours=3)
        return [
            slot
            for slot in slots
            if force or not is_current(model_path(f"{slot:%Y%m%d%H}"), ICON.name)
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
    ) -> None:
        """Compose the pictures of the due slots of ``slots``, by default of
        the model's window.

        A slot that fails is logged and left out; its files wait for the next
        run, apart from one that does not read. Those of slots no longer due
        are deleted.
        """
        wanted = self._due(force, slots)[:limit]
        fetches = self.out_dir / FETCH / self.model.folder
        keep = {f"{slot:%Y%m%d%H}" for slot in (*self._due(), *wanted)}
        for entry in fetches.glob("*"):
            if entry.name not in keep:
                # Another collector may be deleting it too.
                with contextlib.suppress(OSError):
                    if entry.is_dir():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
        done, missing = 0, []
        for slot in wanted:
            frame = f"{slot:%Y%m%d%H}"
            try:
                composed = self._compose(slot)
            except (DownloadError, httpx.HTTPError, OSError) as error:
                logger.warning("%s: slot %s left out: %s", self.name, frame, error)
                composed = False
            if composed:
                done += 1
            else:
                missing.append(frame)
        logger.info(
            "%s: %d pictures, %d slots without %s",
            self.name,
            done,
            len(missing),
            missing[:5],
        )
        self._save_metadata(
            self.model.source,
            done,
            complete=False,
            attribution=credit([self.model.name]),
        )

    def _compose(self, slot: datetime) -> bool:
        """Fetch what ``slot`` lacks and store its picture. False when the
        model lacks a file."""
        frame = f"{slot:%Y%m%d%H}"
        kept = self.out_dir / RAW / self.model.folder / frame
        folder = (
            kept if kept.is_dir() else self.out_dir / FETCH / self.model.folder / frame
        )
        paths = self._fetch(slot, folder)
        if paths is None:
            with contextlib.suppress(OSError):
                folder.rmdir()
            return False

        def read(name: str) -> np.ndarray:
            try:
                return read_grib(paths[name])
            except DownloadError:
                paths[name].unlink(missing_ok=True)
                raise

        fields = compose(self.model.cells(read))
        path = model_path(frame)
        # Only the live source replaces an ICON picture, which may have come
        # since the slot was due.
        if self.model is not ICON and is_current(path, ICON.name):
            logger.info("%s: slot %s has an ICON picture", self.name, frame)
        else:
            write_model(fields, path, self.model)
        for partial in folder.glob("*.part"):
            partial.unlink(missing_ok=True)
        if folder != kept:
            # ``kept`` exists when another collector kept the slot first.
            if self.model.keeps_files and not kept.exists():
                kept.parent.mkdir(parents=True, exist_ok=True)
                folder.replace(kept)
            else:
                shutil.rmtree(folder)
        return True

    def _fetch(self, slot: datetime, folder: Path) -> dict[str, Path] | None:
        """The slot's files in ``folder``, or None when the model lacks one. A
        file already in ``folder`` is kept. Every byte range is found before
        any message is fetched, so a slot whose index lacks a message costs
        only its indexes."""
        folder.mkdir(parents=True, exist_ok=True)
        parts = self.model.files(slot)
        paths = {name: folder / f"{name}.grib2" for name in parts}
        todo = {name: part for name, part in parts.items() if not paths[name].exists()}
        indexes: dict[str, dict[str, tuple[int, int | None]]] = {}
        spans: dict[str, tuple[int, int | None] | None] = {}
        for name, part in todo.items():
            if part.message is None:
                spans[name] = None
                continue
            if part.url not in indexes:
                index = folder / f"{part.url.rsplit('/', 1)[1]}.idx"
                if not index.exists() and not self._fetch_file(
                    f"{part.url}.idx", index
                ):
                    return None
                indexes[part.url] = _spans(index.read_text())
            spans[name] = indexes[part.url].get(part.message)
            if spans[name] is None:
                raise DownloadError(f"{part.url} has no {part.message}")
        stop = threading.Event()

        def fetch(name: str) -> bool:
            done = False
            if not stop.is_set():
                try:
                    done = self._fetch_file(todo[name].url, paths[name], spans[name])
                finally:
                    if not done:
                        stop.set()
            return done

        with ThreadPoolExecutor(self.connections) as pool:
            fetched = list(pool.map(fetch, todo))
        return paths if all(fetched) else None

    def _fetch_file(
        self, url: str, path: Path, span: tuple[int, int | None] | None = None
    ) -> bool:
        """Stream ``url``, or the bytes of ``span`` in it, to ``path`` at the
        pace of the run. False on a 404."""
        partial = _partial(path)
        headers = {}
        if span is not None:
            headers["Range"] = f"bytes={span[0]}-{'' if span[1] is None else span[1]}"
        reason, wait = "", RETRY_PAUSE_SECONDS
        for attempt in range(ATTEMPTS):
            if attempt:
                # Longer each time, so that a struggling server gets room.
                time.sleep(wait * 2 ** (attempt - 1))
            try:
                with self.client.stream(
                    "GET", url, headers=headers, timeout=120.0
                ) as response:
                    if response.status_code == 404:
                        return False
                    pause = transient_wait(response, RETRY_PAUSE_SECONDS)
                    if pause is None:
                        response.raise_for_status()
                        # A server that ignores the range would send the
                        # whole file.
                        if span is not None and response.status_code != 206:
                            raise DownloadError(f"{url} ignored the byte range")
                        with partial.open("wb") as file:
                            for chunk in response.iter_bytes(_CHUNK):
                                self._pace.take(len(chunk))
                                file.write(chunk)
                        partial.replace(path)
                        return True
                    reason, wait = f"HTTP {response.status_code}", pause
            except httpx.TransportError as error:
                reason, wait = type(error).__name__, RETRY_PAUSE_SECONDS
        raise DownloadError(f"{url} did not answer: {reason}")


class EarthCloudModelGfsDownloader(EarthCloudModelDownloader):
    """Fetch GFS for the past slots, every 6 hours, that ICON no longer keeps.

    Explicit only: a year is about 1,460 slots. A slot with an ICON picture
    keeps it.
    """

    name = PROVIDERS.EARTH_CLOUD_MODEL_GFS
    metadata_name = "metadata-gfs.json"
    model = GFS

    def _due(
        self, force: bool = False, slots: list[datetime] | None = None
    ) -> list[datetime]:
        """The slots of ``slots``, by default those of the last ``BACKFILL``,
        that are at a run hour and that ICON neither keeps nor has a picture
        of: those without a picture of this recipe, or all when ``force``."""
        if slots is None:
            now = datetime.now(UTC)
            slots = every_run(now - BACKFILL, now)
        due = []
        for slot in slots:
            path = model_path(f"{slot:%Y%m%d%H}")
            if slot.hour % RUN_HOURS or _kept(slot) or is_current(path, ICON.name):
                continue
            if force or not is_current(path):
                due.append(slot)
        return due


class EarthCloudModelIconArchiveDownloader(EarthCloudModelDownloader):
    """Fetch ICON from the archive for the past slots, every 6 hours, that DWD
    no longer keeps.

    Explicit only: 222 MB a slot. A slot with a current ICON picture keeps
    it; one of GFS is replaced.
    """

    name = PROVIDERS.EARTH_CLOUD_MODEL_ICON_ARCHIVE
    metadata_name = "metadata-icon-archive.json"
    model = ICON_ARCHIVE
    # A slot is 175 files: on one connection, the wait for each answer halves
    # the rate.
    connections = 2

    def _due(
        self, force: bool = False, slots: list[datetime] | None = None
    ) -> list[datetime]:
        """The slots of ``slots``, by default those of the last ``BACKFILL``,
        at a run hour, that DWD no longer keeps, whose run the archive has and
        that have no current ICON picture. ``force`` adds none: the pictures
        would be the same."""
        if slots is None:
            now = datetime.now(UTC)
            slots = every_run(now - BACKFILL, now)
        return [
            slot
            for slot in slots
            if not slot.hour % RUN_HOURS
            and not _kept(slot)
            and slot in self._archived
            and not is_current(model_path(f"{slot:%Y%m%d%H}"), ICON.name)
        ]

    @functools.cached_property
    def _archived(self) -> frozenset[datetime]:
        """The runs of which the archive has the folder of every file of a
        slot."""
        # Any slot: only the folders above the run count.
        parts = self.model.files(datetime(2000, 1, 1, tzinfo=UTC)).values()
        runs: set[datetime] | None = None
        for folder in sorted({part.url.rsplit("/r/", 1)[0] for part in parts}):
            listed = self._runs(folder)
            runs = listed if runs is None else runs & listed
            if not runs:
                break
        return frozenset(runs or ())

    def _runs(self, folder: str) -> set[datetime]:
        """The runs in ``folder``, a URL of the archive up to ``/r/``."""
        # Relative to ``ARCHIVE``; the keys listed start one folder higher.
        prefix = f"{folder.removeprefix(f'{ARCHIVE}/')}/r/"
        runs: set[datetime] = set()
        token = None
        while True:
            params = {"list-type": "2", "prefix": prefix, "delimiter": "/"}
            if token:
                params["continuation-token"] = token
            response = _get(self.client, ARCHIVE, params=params)
            if response.status_code == 404:
                raise DownloadError(f"{ARCHIVE} does not list {prefix}")
            self._pace.take(len(response.content))
            page = ElementTree.fromstring(response.content)
            for entry in page.iterfind("{*}CommonPrefixes/{*}Prefix"):
                run = (entry.text or "").rstrip("/").rsplit("/", 1)[1]
                runs.add(datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=UTC))
            token = page.findtext("{*}NextContinuationToken")
            if not token:
                return runs
