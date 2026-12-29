"""The metres that the meshes of a site are in, and the ground they stand on.

Shapes are drawn on a plane at the origin of the site, in metres east and north
as the lidar and the outlines have them. ``Terrain`` takes them to the globe as
the renderer draws it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import rasterio
import shapely
from scipy import ndimage

from space_map_data.download.providers.images.earth_glo90 import FULL_FILE
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from ..grid import DEGREE_M, Box

# The heights that the renderer displaces the globe by.
HEIGHTS = SOURCES_TEXTURES_DIR / "displacement" / "earth" / FULL_FILE
# The semi-axes of Earth in the PCK, as the renderer has them, in metres.
_EQUATOR_M, _POLE_M = 6_378_136.6, 6_356_751.9


@dataclass(frozen=True)
class Terrain:
    """The ground of ``box``, whose middle is the origin."""

    box: Box
    # Where the map shows a longitude and a latitude.
    on_map: Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]
    # Metres over the sea on the part of the map that has finer heights, if any.
    relief: Callable[[], tuple[Box, np.ndarray] | None] | None = None

    @cached_property
    def origin(self) -> tuple[float, float]:
        """Longitude and latitude."""
        west, south, east, north = self.box.bounds
        return (west + east) / 2, (south + north) / 2

    @property
    def degree(self) -> tuple[float, float]:
        """Metres of a degree, to the east and to the north."""
        return DEGREE_M * self.box.shrink, DEGREE_M

    def plane(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        return (np.stack([lon, lat], -1) - self.origin) * self.degree

    def flat[G: shapely.Geometry](self, shape: G) -> G:
        """``shape``, in degrees, on the plane."""
        return shapely.transform(shape, lambda points: self.plane(*points.T))

    def degrees(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The longitude and latitude of places on the plane."""
        places = np.asarray(points, np.float64) / self.degree + self.origin
        return places[..., 0], places[..., 1]

    def shown(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the map shows them."""
        return self.on_map(*self.degrees(points))

    @cached_property
    def _heights(self) -> tuple[np.ndarray, rasterio.Affine]:
        """The heights around ``box``, and from where they go."""
        west, south, east, north = self.box.bounds
        with rasterio.open(HEIGHTS) as file:
            # Room for what is moved or stands across the edge.
            top, left = (at - 20 for at in file.index(west, north))
            bottom, right = (at + 20 for at in file.index(east, south))
            heights = file.read(1, window=((top, bottom), (left, right)))
            return heights, file.transform @ rasterio.Affine.translation(left, top)

    def ground(self, points: np.ndarray) -> np.ndarray:
        """Metres over the sea of the ground that the renderer draws there."""
        lon, lat = self.shown(points)
        found = _sampled(*self._heights, lon, lat)
        if self._relief:
            box, fine = self._relief
            west, south, east, north = box.bounds
            here = (lon > west) & (lon < east) & (lat > south) & (lat < north)
            found = np.where(here, _sampled(fine, box.transform, lon, lat), found)
        return np.maximum(found, 0)

    @cached_property
    def _relief(self) -> tuple[Box, np.ndarray] | None:
        return self.relief() if self.relief else None

    def placed(self, points: np.ndarray, height: np.ndarray | float) -> np.ndarray:
        """Metres east, up and south from the origin, of places at ``height``
        over the sea."""
        start, axes = self._axes
        return (_fixed(*self.shown(points), height) - start) @ axes.T

    @cached_property
    def _axes(self) -> tuple[np.ndarray, np.ndarray]:
        """The origin on the globe, and east, up and south there."""
        lon, lat = np.array(self.origin)
        up = _direction(lon, lat) / (_EQUATOR_M, _POLE_M, _EQUATOR_M)
        up /= np.linalg.norm(up)
        angle = np.radians(lon)
        east = np.array([-np.sin(angle), 0, -np.cos(angle)])
        return _fixed(lon, lat, 0), np.stack([east, up, np.cross(east, up)])


def _sampled(
    heights: np.ndarray, at: rasterio.Affine, lon: np.ndarray, lat: np.ndarray
) -> np.ndarray:
    # The middle of a cell has its height.
    cells = (lat - at.f) / at.e - 0.5, (lon - at.c) / at.a - 0.5
    return ndimage.map_coordinates(heights, cells, np.float64, order=1, mode="nearest")


def _direction(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    lon, lat = np.radians(lon), np.radians(lat)
    return np.stack(
        [np.cos(lat) * np.cos(lon), np.sin(lat), -np.cos(lat) * np.sin(lon)], -1
    )


def _fixed(lon: np.ndarray, lat: np.ndarray, height: np.ndarray | float) -> np.ndarray:
    """A place in the axes of the globe. A height grows the ellipsoid from its
    middle, as the renderer does."""
    on_globe = _direction(lon, lat) * (_EQUATOR_M, _POLE_M, _EQUATOR_M)
    return on_globe * (1 + np.asarray(height) / _EQUATOR_M)[..., None]
