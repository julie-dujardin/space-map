"""Windows of a polar cap of the pyramid, where Earth's globe draws its caps."""

import math
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np
from rasterio.transform import Affine

from .grid import CAP_LAT, DEGREE_M, TILE, Box

# A cap's sides touch latitude 45°: the tangent of half that colatitude.
_EDGE = math.tan(math.pi / 8)
_RADIUS_M = math.degrees(DEGREE_M)
# From the pole to the middle of a side, on the plane of `crs`.
_HALF_M = 2 * _RADIUS_M * _EDGE


@dataclass(frozen=True)
class CapBox(Box):
    """A pixel window of a level of a cap, which is 512 * 2**level wide."""

    north: bool = True

    @classmethod
    def around(
        cls, places: Iterable[tuple[float, float]], metres: float, level: int
    ) -> CapBox:
        """The whole tiles with the ground up to ``metres`` from each place,
        on the cap of their hemisphere."""
        lon, lat = np.radians(np.array(list(places))).T
        north = bool(lat[0] > 0)
        turn = 1 if north else -1
        half = cls(level, 0, 0, 0, 0, north)._half
        # A place's distance from the pole, and the pixels in a metre there.
        reach = np.tan(np.pi / 4 - turn * lat / 2) / _EDGE * half
        per_metre = half / _HALF_M * 2 / (1 + np.abs(np.sin(lat)))
        x, y = half + reach * np.cos(lon), half - turn * reach * np.sin(lon)
        # The scale changes by less than 1% on the way.
        away = metres * per_metre * 1.01
        first = [int((v - away).min() // TILE) for v in (x, y)]
        last = [int((v + away).max() // TILE) for v in (x, y)]
        return replace(cls.of_tiles(level, *first, *last), north=north)

    @property
    def chart(self) -> str:
        return "north" if self.north else "south"

    @property
    def crs(self) -> str:
        # The pyramid takes the geodetic latitudes as those of a sphere. The
        # prime meridian is to the right.
        pole = 90 if self.north else -90
        return f"+proj=stere +lat_0={pole} +lon_0=-90 +R={_RADIUS_M} +no_defs"

    @property
    def _plane_m(self) -> float:
        """Size of a pixel on the plane of ``crs``, and on the ground at the
        pole."""
        return _HALF_M / self._half

    @property
    def transform(self) -> Affine:
        size = self._plane_m
        return Affine(
            size, 0, self.x0 * size - _HALF_M, 0, -size, _HALF_M - self.y0 * size
        )

    @property
    def shrink(self) -> float:
        # The projection keeps shapes.
        return 1.0

    @property
    def metres(self) -> float:
        """Ground size of a pixel, in the middle."""
        _, lat = self._degrees_at(
            np.array((self.x0 + self.x1) / 2), np.array((self.y0 + self.y1) / 2)
        )
        return self._plane_m * (1 + math.sin(math.radians(abs(float(lat))))) / 2

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """West, south, east, north of the ground along its edge."""
        x = np.linspace(self.x0, self.x1, 65)
        y = np.linspace(self.y0, self.y1, 65)
        lon, lat = self._degrees_at(
            np.concatenate([x, x, np.full(65, self.x0), np.full(65, self.x1)]),
            np.concatenate([np.full(65, self.y0), np.full(65, self.y1), y, y]),
        )
        return float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())

    @property
    def whole(self) -> bool:
        west, south, east, north = self.bounds
        # Only past the pole or the 180° meridian is it this wide.
        return min(abs(south), abs(north)) >= CAP_LAT and east - west < 180

    def km_from(self, lon: float, lat: float) -> np.ndarray:
        turn = 1 if self.north else -1
        reach = math.tan(math.radians(90 - turn * lat) / 2) / _EDGE * self._half
        angle = math.radians(lon)
        x = self._half + reach * math.cos(angle) - self.x0
        y = self._half - turn * reach * math.sin(angle) - self.y0
        rows, columns = np.ogrid[: self.shape[0], : self.shape[1]]
        return np.hypot(columns + 0.5 - x, rows + 0.5 - y) * self.metres / 1000

    @property
    def _half(self) -> float:
        """Pixels from the pole to a side of the cap."""
        return (TILE << (self.level - 1)) / 2

    def _degrees_at(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, ...]:
        right, up = x / self._half - 1, 1 - y / self._half
        turn = 1 if self.north else -1
        away = np.degrees(2 * np.arctan(np.hypot(right, up) * _EDGE))
        return np.degrees(np.arctan2(turn * up, right)), turn * (90 - away)
