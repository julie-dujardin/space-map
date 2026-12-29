"""Windows of a polar cap of the pyramid, where Earth's globe draws its caps."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar, Self

import numpy as np

from .grid import DEGREE_M, TILE, Box

# A cap's sides touch latitude 45°: the tangent of half that colatitude.
_EDGE = math.tan(math.pi / 8)
RADIUS_M = math.degrees(DEGREE_M)
# From the pole to the middle of a side, on the plane of `crs`.
_HALF_M = 2 * RADIUS_M * _EDGE


@dataclass(frozen=True)
class CapBox(Box):
    """A pixel window of a level of a cap, which is 512 * 2**level wide. Places on it
    are in metres of the ground at its pole."""

    corner: ClassVar[tuple[float, float]] = (-_HALF_M, _HALF_M)
    # 1 at the north pole, -1 at the south pole.
    pole: ClassVar[int]

    @classmethod
    def around(
        cls, places: Iterable[tuple[float, float]], metres: float, level: int
    ) -> Self:
        """The whole tiles with the ground up to ``metres`` from each place."""
        lon, lat = np.array(list(places)).T
        plane = cls(level, 0, 0, 0, 0)
        x, y = plane.pixels(*plane.place(lon, lat))
        per_metre = 2 / (1 + np.abs(np.sin(np.radians(lat)))) / plane.step
        # The scale changes by less than 1% on the way.
        away = metres * per_metre * 1.01
        first = [int((v - away).min() // TILE) for v in (x, y)]
        last = [int((v + away).max() // TILE) for v in (x, y)]
        return cls.of_tiles(level, first[0], first[1], last[0], last[1])

    @property
    def chart(self) -> str:
        return "north" if self.pole > 0 else "south"

    @property
    def crs(self) -> str:
        # The pyramid takes the geodetic latitudes as those of a sphere. The
        # prime meridian is to the right.
        return f"+proj=stere +lat_0={90 * self.pole} +lon_0=-90 +R={RADIUS_M} +no_defs"

    @property
    def step(self) -> float:
        return 4 * _HALF_M / (TILE << self.level)

    @property
    def shrink(self) -> float:
        # The projection keeps shapes.
        return 1.0

    @property
    def unit(self) -> tuple[float, float]:
        _, lat = self._middle
        metres = (1 + math.sin(math.radians(abs(lat)))) / 2
        return metres, metres

    @property
    def edges(self) -> tuple[float, float, float, float]:
        x = np.linspace(self.x0, self.x1, 65)
        y = np.linspace(self.y0, self.y1, 65)
        lon, lat = self.lonlat(
            *self.spots(
                np.concatenate([x, x, np.full(65, self.x0), np.full(65, self.x1)]),
                np.concatenate([np.full(65, self.y0), np.full(65, self.y1), y, y]),
            )
        )
        return float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())

    @property
    def whole(self) -> bool:
        west, _, east, _ = self.edges
        # Only past the pole or the 180° meridian is it this wide.
        return east - west < 180

    def place(self, lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        away = 2 * RADIUS_M * np.tan(np.radians(90 - self.pole * lat) / 2)
        angle = np.radians(lon)
        return away * np.cos(angle), self.pole * away * np.sin(angle)

    def lonlat(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        away = np.degrees(2 * np.arctan(np.hypot(x, y) / (2 * RADIUS_M)))
        return np.degrees(np.arctan2(self.pole * y, x)), self.pole * (90 - away)

    def to_chart(self, metres: np.ndarray) -> np.ndarray:
        return metres @ self._axes

    def to_ground(self, metres: np.ndarray) -> np.ndarray:
        return metres @ self._axes.T

    def km_from(self, lon: float, lat: float) -> np.ndarray:
        x, y = self.pixels(*self.place(np.array(lon), np.array(lat)))
        rows, columns = np.ogrid[: self.shape[0], : self.shape[1]]
        away = np.hypot(columns + 0.5 - (x - self.x0), rows + 0.5 - (y - self.y0))
        return away * self.metres / 1000

    @property
    def _middle(self) -> tuple[float, float]:
        """The longitude and the latitude."""
        left, bottom, right, top = self.bounds
        lon, lat = self.lonlat(
            np.array((left + right) / 2), np.array((bottom + top) / 2)
        )
        return float(lon), float(lat)

    @property
    def _axes(self) -> np.ndarray:
        """East and north in its middle, each to the right and up."""
        angle = math.radians(self._middle[0])
        cos, sin = math.cos(angle), math.sin(angle)
        return np.array([[-sin, self.pole * cos], [-self.pole * cos, -sin]])


@dataclass(frozen=True)
class NorthCap(CapBox):
    pole: ClassVar[int] = 1


@dataclass(frozen=True)
class SouthCap(CapBox):
    pole: ClassVar[int] = -1
