"""Windows of the pyramid's grid, and the image operations on them."""

import math
from dataclasses import dataclass, replace
from typing import ClassVar, Self

import cv2
import numpy as np
from PIL import Image
from rasterio.transform import Affine

from space_map_data.ingest.providers.textures.config import TILE_SIZE as TILE
from space_map_data.ingest.providers.textures.encoding import (
    linear_to_srgb,
    srgb_to_linear,
)

# Metres of a degree of latitude.
DEGREE_M = 111320
# The latitude from which a site is on a cap. Near a site the globe draws its chart
# (`cameraChart` of the frontend), and vertices take their heights by this latitude.
CAP_LAT = 60.0


@dataclass(frozen=True)
class Box:
    """A pixel window of a level of a chart: here of the map, 2048 * 2**level wide.

    Places on a chart are in the units of its ``crs``: longitudes and latitudes on
    the map. Its class is the chart, so `of_tiles` and `over` of a box stay on it."""

    # The place of the corner that the pixels are counted from.
    corner: ClassVar[tuple[float, float]] = (-180, 90)

    level: int
    x0: int
    y0: int
    x1: int
    y1: int

    @classmethod
    def of_tiles(cls, level: int, x0: int, y0: int, x1: int, y1: int) -> Self:
        """The tiles from ``x0``, ``y0`` to ``x1``, ``y1``, both included."""
        return cls(level, x0 * TILE, y0 * TILE, (x1 + 1) * TILE, (y1 + 1) * TILE)

    @classmethod
    def over(
        cls, level: int, left: float, bottom: float, right: float, top: float
    ) -> Self:
        """The whole pixels that some places on the chart touch."""
        columns, rows = cls(level, 0, 0, 0, 0).pixels(
            np.array([left, right]), np.array([top, bottom])
        )
        return cls(
            level,
            math.floor(columns[0]),
            math.floor(rows[0]),
            math.ceil(columns[1]),
            math.ceil(rows[1]),
        )

    @property
    def chart(self) -> str:
        """The folder of its tiles in a frame: the map has none."""
        return ""

    @property
    def crs(self) -> str:
        return "EPSG:4326"

    @property
    def step(self) -> float:
        """Size of a pixel on the chart."""
        return 360 / (2 * TILE << self.level)

    @property
    def unit(self) -> tuple[float, float]:
        """Metres on the ground of a unit of the chart, to the right and up."""
        return DEGREE_M * self.shrink, DEGREE_M

    @property
    def metres(self) -> float:
        """Ground size of a pixel from its top to its foot."""
        return self.step * self.unit[1]

    @property
    def shape(self) -> tuple[int, int]:
        return self.y1 - self.y0, self.x1 - self.x0

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """Left, bottom, right and top on the chart."""
        left, top = self.corner
        return (
            self.x0 * self.step + left,
            top - self.y1 * self.step,
            self.x1 * self.step + left,
            top - self.y0 * self.step,
        )

    @property
    def edges(self) -> tuple[float, float, float, float]:
        """West, south, east and north of its ground, in degrees."""
        return self.bounds

    @property
    def transform(self) -> Affine:
        left, _, _, top = self.bounds
        return Affine(self.step, 0, left, 0, -self.step, top)

    @property
    def shrink(self) -> float:
        """Ground width of a pixel over its height."""
        _, south, _, north = self.bounds
        return math.cos(math.radians((south + north) / 2))

    @property
    def whole(self) -> bool:
        """Whether its chart has all its ground in one piece."""
        west, _, east, _ = self.bounds
        return west >= -180 and east <= 180

    def spots(
        self, columns: np.ndarray, rows: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Where on the chart some pixels of the level are, counted from its corner."""
        left, top = self.corner
        return columns * self.step + left, top - rows * self.step

    def pixels(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The columns and the rows of `spots`."""
        left, top = self.corner
        return (x - left) / self.step, (top - y) / self.step

    def place(self, lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the chart has places in degrees."""
        return lon, lat

    def lonlat(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The longitudes and the latitudes of places on the chart."""
        return x, y

    def to_chart(self, metres: np.ndarray) -> np.ndarray:
        """Metres east and north, as metres to the right and up."""
        return metres

    def to_ground(self, metres: np.ndarray) -> np.ndarray:
        """Metres to the right and up, as metres east and north."""
        return metres

    def cells(self, metres: np.ndarray) -> np.ndarray:
        """Metres east and north, as pixels to the right and down."""
        return self.to_chart(metres) / (self.metres * self.shrink, -self.metres)

    def km_from(self, lon: float, lat: float) -> np.ndarray:
        """How far each pixel is from a place."""
        west, _, _, north = self.bounds
        east = west + (np.arange(self.shape[1]) + 0.5) * self.step - lon
        up = north - (np.arange(self.shape[0]) + 0.5) * self.step - lat
        return np.hypot(east[None] * self.shrink, up[:, None]) * DEGREE_M / 1000

    def at(self, level: int) -> Box:
        """The same ground at another level."""
        scale = 2.0 ** (level - self.level)
        x0, y0, x1, y1 = (
            round(v * scale) for v in (self.x0, self.y0, self.x1, self.y1)
        )
        return replace(self, level=level, x0=x0, y0=y0, x1=x1, y1=y1)

    def grown(self, pixels: int) -> Box:
        return replace(
            self,
            x0=self.x0 - pixels,
            y0=self.y0 - pixels,
            x1=self.x1 + pixels,
            y1=self.y1 + pixels,
        )

    def overlap(self, other: Box) -> Box:
        """The ground of both, of the same level."""
        return replace(
            self,
            x0=max(self.x0, other.x0),
            y0=max(self.y0, other.y0),
            x1=min(self.x1, other.x1),
            y1=min(self.y1, other.y1),
        )

    def within(self, outer: Box) -> tuple[slice, slice]:
        """Where this window is in an array on ``outer``, of the same level."""
        return (
            slice(self.y0 - outer.y0, self.y1 - outer.y0),
            slice(self.x0 - outer.x0, self.x1 - outer.x0),
        )

    def tiles(self) -> tuple[int, int, int, int]:
        """First column and row, then last column and row, of the tiles it
        touches."""
        return (
            self.x0 // TILE,
            self.y0 // TILE,
            (self.x1 - 1) // TILE,
            (self.y1 - 1) // TILE,
        )


def _under(source: Box, box: Box) -> Box:
    """The pixels of the level of ``source`` that `enlarged` reads for
    ``box``."""
    scale, pad = 2 ** (box.level - source.level), 4
    return replace(
        source,
        x0=box.x0 // scale - pad,
        y0=box.y0 // scale - pad,
        x1=-(-box.x1 // scale) + pad,
        y1=-(-box.y1 // scale) + pad,
    )


def needed(image: np.ndarray, source: Box, box: Box) -> tuple[np.ndarray, Box]:
    """The part of ``image`` that `enlarged` reads for ``box``, and its own
    box."""
    part = _under(source, box).overlap(source)
    return np.array(image[part.within(source)]), part


def enlarged(image: np.ndarray, source: Box, box: Box) -> np.ndarray:
    """``image`` on ``source``, resampled to the finer ``box``. Past the edge
    of ``source`` the last pixels repeat."""
    scale, under = 2 ** (box.level - source.level), _under(source, box)
    x0, y0, x1, y1 = under.x0, under.y0, under.x1, under.y1
    height, width = image.shape[:2]
    rows = np.clip(np.arange(y0, y1) - source.y0, 0, height - 1)
    columns = np.clip(np.arange(x0, x1) - source.x0, 0, width - 1)
    part = image[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
    part = np.asarray(part, np.float32)[rows - rows[0]][:, columns - columns[0]]
    crop = (
        box.x0 / scale - x0,
        box.y0 / scale - y0,
        box.x1 / scale - x0,
        box.y1 / scale - y0,
    )
    size = box.shape[::-1]

    def one(channel: np.ndarray) -> np.ndarray:
        picture = Image.fromarray(np.ascontiguousarray(channel))
        return np.asarray(picture.resize(size, Image.Resampling.BICUBIC, box=crop))

    if part.ndim == 2:
        return one(part)
    return np.stack([one(part[..., c]) for c in range(part.shape[2])], -1)


def shrunk(image: np.ndarray, shape: tuple[int, ...]) -> np.ndarray:
    """The mean of the pixels under each pixel of a coarser ``shape``."""
    return cv2.resize(
        np.asarray(image, np.float32), shape[1::-1], interpolation=cv2.INTER_AREA
    )


def stretched(image: np.ndarray, shape: tuple[int, ...]) -> np.ndarray:
    """A slow field at a finer ``shape``."""
    return cv2.resize(
        np.asarray(image, np.float32), shape[1::-1], interpolation=cv2.INTER_LINEAR
    )


def blur(image: np.ndarray, sigma: float) -> np.ndarray:
    if sigma > 16:
        # A wide kernel holds its whole height of rows in every thread.
        factor = int(sigma / 8)
        height, width = image.shape[:2]
        small = shrunk(image, (max(1, height // factor), max(1, width // factor)))
        small = cv2.GaussianBlur(
            small, (0, 0), sigma / factor, borderType=cv2.BORDER_REFLECT
        )
        return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(image, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)


def ramp(values: np.ndarray, start: float, end: float) -> np.ndarray:
    """0 at ``start``, 1 at ``end``, straight between them."""
    return np.clip((values - start) / (end - start), 0, 1).astype(np.float32)


def smooth(values: np.ndarray) -> np.ndarray:
    return values * values * (3 - 2 * values)


def grey(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.asarray(image, np.float32), cv2.COLOR_RGB2GRAY)


def to_linear(image: np.ndarray) -> np.ndarray:
    """Linear light 0..1 from sRGB 0..255."""
    return srgb_to_linear(np.asarray(image, np.float32) / 255).astype(np.float32)


def to_srgb(light: np.ndarray) -> np.ndarray:
    """sRGB 0..255 from linear light 0..1."""
    return (linear_to_srgb(np.clip(light, 0, 1)) * 255).astype(np.float32)
