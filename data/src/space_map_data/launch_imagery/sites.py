"""The launch sites with imagery of their own, and the ground each one shows."""

import csv
import math
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property

import cv2
import numpy as np
from scipy import ndimage

from space_map_data.constants.earth_sats.launch_sites import LAUNCH_SITES
from space_map_data.utils.paths import SOURCES_POSITION_DIR

from .grid import DEGREE_M, TILE, Box, shrunk

# Levels of the two patches of a site, and the last levels of the map that
# show them.
WIDE_LEVELS = (10, 11)
PHOTO_LEVEL = 12
MAP_LEVELS = 3
# The level the photo is matched and cut at.
WORK_LEVEL = 13
# The photo is cut to tiles in blocks of one tile of this level.
BLOCK_LEVEL = 14

# Ground that Sentinel-2 shows past each pad.
_WIDE_KM = 25.0
# The photo goes this far from a pad, always shows this much around it, and
# stops this far off the shore.
_NEAR_KM, _MUST_KM, _SEA_KM = 3.0, 1.5, 1.0
# The globe shows its caps past this latitude, where patches of the map are not.
_MAX_LAT = 58.0
# Tiles of the first level of the 10 m patch. Every step holds a season of a
# site in memory: the Cape has 100.
_MAX_TILES = 200
# Pads that GCAT places worse than this are left out.
_PAD_ERROR_DEG = 0.01


@dataclass(frozen=True)
class Photo:
    """An aerial photo of a site: the items of a year in a collection of the
    Planetary Computer, whose bands are red, green, blue and near infrared."""

    collection: str
    year: int
    # Finest level of its tiles, and the ground size of its pixels.
    level: int
    metres: float
    # Quarters of the year that it can be from.
    seasons: tuple[str, ...]
    source: str
    organisation: str
    license: str
    attribution: str


@dataclass(frozen=True)
class ImagerySite:
    slug: str
    name: str
    # Slugs of the launch ranges whose pads it shows.
    ranges: tuple[str, ...]
    photo: Photo | None = None
    # Places to show beside the pads: longitude, latitude.
    also: tuple[tuple[float, float], ...] = ()

    @property
    def wide_id(self) -> str:
        """The id of its 10 m patch. That of its photo is its slug."""
        return f"{self.slug}-10m"


def _naip(year: int, level: int, metres: float, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection="naip",
        year=year,
        level=level,
        metres=metres,
        seasons=seasons,
        source="https://naip-usdaonline.hub.arcgis.com/",
        organisation="USDA",
        license="Public domain",
        attribution=f"Imagery: USDA Farm Service Agency, NAIP {year}.",
    )


SITES: dict[str, ImagerySite] = {
    site.slug: site
    for site in (
        ImagerySite(
            "cape-canaveral",
            "Cape Canaveral",
            ("cape-canaveral",),
            _naip(2025, 16, 0.3, ("Q2", "Q3")),
            # The Vehicle Assembly Building: rockets roll out from it.
            also=((-80.6509, 28.5861),),
        ),
        ImagerySite(
            "wallops",
            "Wallops Island",
            ("wallops",),
            _naip(2025, 16, 0.3, ("Q2",)),
        ),
        ImagerySite(
            "starbase",
            "Starbase",
            ("starbase",),
            _naip(2024, 15, 0.6, ("Q4",)),
        ),
    )
}


def _pads(ranges: tuple[str, ...]) -> list[tuple[float, float]]:
    places = {
        place
        for site in LAUNCH_SITES
        if site.slug in ranges
        for place in site.gcat_sites
    }
    found = set()
    with (SOURCES_POSITION_DIR / "gcat" / "lp.tsv").open(encoding="utf-8") as file:
        for row in csv.reader(file, delimiter="\t"):
            if row[0] not in places:
                continue
            try:
                lon, lat, error = (float(row[column]) for column in (10, 11, 12))
            except ValueError:
                continue
            if error <= _PAD_ERROR_DEG:
                found.add((lon, lat))
    return sorted(found)


def _past(mask: np.ndarray, km: float, pixel_km: float) -> np.ndarray:
    """Ground of ``mask`` further than ``km`` from its edge."""
    return ndimage.distance_transform_edt(mask) * pixel_km > km


@dataclass(frozen=True)
class Plan:
    """What a site shows, and at which tiles."""

    site: ImagerySite

    @cached_property
    def places(self) -> list[tuple[float, float]]:
        return sorted({*_pads(self.site.ranges), *self.site.also})

    @cached_property
    def wide(self) -> Box:
        """The ground of the Sentinel-2 patch, at its finest level: whole
        tiles of its first."""
        coarse, fine = WIDE_LEVELS
        degrees = Box(coarse, 0, 0, 1, 1).degrees * TILE
        north_south = _WIDE_KM * 1000 / DEGREE_M
        columns, rows = [], []
        for lon, lat in self.places:
            east_west = north_south / math.cos(math.radians(lat))
            columns += [lon + 180 - east_west, lon + 180 + east_west]
            rows += [90 - lat - north_south, 90 - lat + north_south]
        box = Box.of_tiles(
            coarse,
            int(min(columns) / degrees),
            int(min(rows) / degrees),
            int(max(columns) / degrees),
            int(max(rows) / degrees),
        )
        west, south, east, north = box.bounds
        if max(-south, north) > _MAX_LAT or west < -180 or east > 180:
            raise ValueError(f"{self.site.slug} is not whole on the map: {box.bounds}")
        x0, y0, x1, y1 = box.tiles()
        if (count := (x1 - x0 + 1) * (y1 - y0 + 1)) > _MAX_TILES:
            raise ValueError(f"{self.site.slug} is too wide for one site: {count}")
        return box.at(fine)

    def footprint(self, sea: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Ground that the photo may show, and that it must, on ``wide`` at
        the finest level of the map: the discs around the pads joined, with
        the ground between them, and no far sea."""
        box = self.wide.at(9)
        pixel_km = box.metres / 1000
        west, _, _, north = box.bounds
        lon = west + (np.arange(box.shape[1]) + 0.5) * box.degrees
        lat = north - (np.arange(box.shape[0]) + 0.5) * box.degrees
        near = np.full(box.shape, np.inf, np.float32)
        for x, y in self.places:
            away = np.hypot((lon - x)[None] * box.shrink, (lat - y)[:, None])
            np.minimum(near, away * DEGREE_M / 1000, out=near)

        def joined(km: float) -> np.ndarray:
            around = near < km
            return _past(~_past(~around, _NEAR_KM, pixel_km), _NEAR_KM, pixel_km) | (
                around
            )

        may = joined(_NEAR_KM)
        must = joined(_MUST_KM) & may
        may &= ndimage.distance_transform_edt(sea) * pixel_km < _SEA_KM
        return may, must & may

    def blocks(self, may: np.ndarray) -> PhotoBlocks:
        """The tiles of the photo, with room for it to move some metres."""
        wide = self.wide
        side = TILE >> (BLOCK_LEVEL - wide.level)
        fine = cv2.resize(
            may.astype(np.uint8), wide.shape[::-1], interpolation=cv2.INTER_NEAREST
        )
        grid = (wide.shape[0] // side, wide.shape[1] // side)

        def touched(mask: np.ndarray) -> np.ndarray:
            """Columns and rows of the blocks that ``mask`` touches."""
            rows, columns = np.nonzero(shrunk(mask, grid) > 0)
            return np.stack([columns + wide.x0 // side, rows + wide.y0 // side])

        step = BLOCK_LEVEL - PHOTO_LEVEL
        x, y = touched(fine) >> step
        box = Box.of_tiles(PHOTO_LEVEL, x.min(), y.min(), x.max(), y.max())
        spans: dict[int, tuple[int, int]] = {}
        for column, row in touched(cv2.dilate(fine, np.ones((5, 5)))).T.tolist():
            if x.min() <= column >> step <= x.max() and (
                y.min() <= row >> step <= y.max()
            ):
                first, last = spans.get(row, (column, column))
                spans[row] = min(first, column), max(last, column)
        # `rows` of a patch has no gaps: between pads far apart, the rows show
        # Sentinel-2 under the span above them.
        for row in range(min(spans), max(spans)):
            spans.setdefault(row + 1, spans[row])
        return PhotoBlocks(box.at(WORK_LEVEL), dict(sorted(spans.items())))


def coarser(spans: Mapping[int, tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """The first and last column of each row of tiles, one level up."""
    out: dict[int, tuple[int, int]] = {}
    for row, (first, last) in spans.items():
        a, b = out.get(row >> 1, (first >> 1, last >> 1))
        out[row >> 1] = min(a, first >> 1), max(b, last >> 1)
    return out


@dataclass(frozen=True)
class PhotoBlocks:
    """The tiles of a photo: whole tiles of its first level, and the first and
    last column of each row of blocks."""

    box: Box
    spans: dict[int, tuple[int, int]]

    @property
    def all(self) -> list[tuple[int, int]]:
        return [
            (column, row)
            for row, (first, last) in self.spans.items()
            for column in range(first, last + 1)
        ]
