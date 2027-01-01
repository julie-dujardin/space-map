"""Where and when the frames of a flight were taken.

The photo of a year is a mosaic of strips, flown north or south. The USDA
publishes the outline of each part of it that shows, with the minutes of its
pictures. The place in the strip gives the lean of what stands there, and the
minute gives its shadow. A long strip takes many minutes, and nothing says
from which of its ends it was flown. Most cameras scan the ground below them
line by line, so nothing leans along the strip; one that takes whole exposures
has a part for each, and what stands leans away from the middle of its own.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Self
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import shapely

from space_map_data.download.downloader import DownloadError

from ..grid import DEGREE_M, Box
from .config import Flight, Seams
from .fetch import fetched

_SERVICES = "https://services.arcgis.com/LLVEmB8Lsae3Um4s/arcgis/rest/services"
_TIME = "%m/%d/%Y %H:%M"
# The middle of a strip is that of its part this many degrees to the north and
# to the south, as its seams wind. Places this near share it.
_REACH_DEG, _NEAR_DEG = 0.027, 0.002
# Metres of shadow for each metre of height that no survey accepts for most of its
# strips. A clock that is an hour or two off can pass.
_LONGEST = 2.5


def days_of(time: datetime) -> float:
    """Days from 2000-01-01 12:00 UTC."""
    return (time - datetime(2000, 1, 1, 12, tzinfo=UTC)) / timedelta(days=1)


def fetch(client: httpx.Client, seams: Seams, box: Box) -> bytes:
    """The parts of a mosaic that touch ``box``, as GeoJSON in degrees."""
    query = {
        "geometry": ",".join(map(str, box.edges)),
        "geometryType": "esriGeometryEnvelope",
        "inSR": 4326,
        "outSR": 4326,
        "outFields": "SDATE,EDATE",
        "geometryPrecision": 6,
        "f": "geojson",
    }
    url = f"{_SERVICES}/{seams.service}/FeatureServer/{seams.layer}/query"
    content = fetched(client, f"{url}?{urlencode(query)}")
    # The host answers 200 to a query that it refuses or cuts short.
    answer = json.loads(content)
    cut = answer.get("properties", {}).get("exceededTransferLimit")
    if cut or answer.get("exceededTransferLimit") or not answer.get("features"):
        raise DownloadError(f"{seams.service} did not send all of its seams")
    return content


@dataclass(frozen=True)
class Frames:
    """How a flight sees what stands at a place, for places in degrees."""

    flight: Flight
    # The parts of the mosaic, and the frame that each is of: one frame is all
    # that was taken at the same time.
    parts: np.ndarray
    frame: np.ndarray
    # The first and the last time of each frame, in days from 2000-01-01 12:00
    # UTC, and its southern and northern ends.
    days: np.ndarray
    ends: np.ndarray

    @classmethod
    def read(cls, path: Path, flight: Flight) -> Self:
        """The frames in a file of ``fetch``."""
        if not flight.seams:
            raise ValueError(f"nobody publishes the seams of {flight.year}")
        rows = json.loads(path.read_text())["features"]
        parts = shapely.from_geojson([json.dumps(row["geometry"]) for row in rows])
        clock = ZoneInfo(flight.seams.clock)
        days = [
            [
                days_of(
                    datetime.strptime(row["properties"][name], _TIME).replace(
                        tzinfo=clock
                    )
                )
                for name in ("SDATE", "EDATE")
            ]
            for row in rows
        ]
        days, frame = np.unique(days, axis=0, return_inverse=True)
        _, south, _, north = shapely.bounds(parts).T
        ends = [
            (south[frame == number].min(), north[frame == number].max())
            for number in range(len(days))
        ]
        shapely.prepare(parts)
        found = cls(flight, parts, frame, days, np.array(ends))
        middles = shapely.get_coordinates(shapely.centroid(parts))
        shadows = found.shadow(*middles.T, np.zeros(len(days)))
        # NaN if one is at night.
        usual = np.median(np.hypot(*shadows.T))
        if not usual < _LONGEST:
            raise ValueError(
                f"{path.name} has its pictures without a high sun: its clock is not "
                f"{flight.seams.clock}"
            )
        return found

    def number(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """The frame that shows each place, from 0."""
        return self.frame[self._part(lon, lat)]

    def lean(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """Metres east and north that the picture has the top of what stands at
        each place from its foot, for a metre of height."""
        part = self._part(lon, lat)
        if self.flight.east_west:
            middle = shapely.get_x(shapely.centroid(self.parts))[part]
        else:
            near = np.rint(lat / _NEAR_DEG).astype(np.int64)
            keys, back = np.unique(np.stack([part, near]), axis=1, return_inverse=True)
            middle = np.array(
                [self._middle(self.parts[at], row * _NEAR_DEG) for at, row in keys.T]
            )[back]
        km = (lon - middle) * np.cos(np.radians(lat)) * DEGREE_M / 1000
        east = (km - self.flight.off_km) / self.flight.height_km
        north = np.zeros_like(east)
        if self.flight.exposures:
            middle = shapely.get_y(shapely.centroid(self.parts))[part]
            north = (lat - middle) * DEGREE_M / 1000 / self.flight.height_km
        return np.stack([east, north], -1)

    def shadow(
        self, lon: np.ndarray, lat: np.ndarray, heading: np.ndarray
    ) -> np.ndarray:
        """Metres east and north that the shadow of a metre of height falls at
        each place. ``heading`` says how each frame was flown: 1 for north, -1
        for south, and 0 for not known, which takes the middle of its time."""
        number = self.number(lon, lat)
        south, north = self.ends[number].T
        first, last = self.days[number].T
        along = np.clip((lat - south) / (north - south), 0, 1) - 0.5
        days = (first + last) / 2 + heading[number] * along * (last - first)
        return _shadow(days, lon, lat)

    def _part(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """The index in ``parts`` of the one on each place, or beside it."""
        out = np.full(lon.shape, -1)
        ground = shapely.box(lon.min(), lat.min(), lon.max(), lat.max())
        for index in np.flatnonzero(shapely.intersects(self.parts, ground)):
            out[shapely.contains_xy(self.parts[index], lon, lat)] = index
        # Most places are on a part, and this is slow.
        beside = out < 0
        if beside.any():
            places = shapely.points(lon[beside], lat[beside])
            out[beside] = shapely.STRtree(self.parts).nearest(places)
        return out

    @staticmethod
    def _middle(part: shapely.Geometry, lat: float) -> float:
        """The longitude of the middle of a strip."""
        reach = shapely.clip_by_rect(
            part, -180, lat - _REACH_DEG, 180, lat + _REACH_DEG
        )
        return shapely.centroid(part if reach.is_empty else reach).x


@dataclass(frozen=True)
class Overhead:
    """The same as ``Frames`` for the scene of a satellite, as one frame."""

    flight: Flight

    @property
    def days(self) -> np.ndarray:
        """The first and the last time of the one frame."""
        time = days_of(datetime.fromisoformat(self.flight.day).replace(tzinfo=UTC))
        return np.array([[time, time]])

    def number(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        return np.zeros(np.broadcast(lon, lat).shape, np.int64)

    def lean(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        return np.zeros((*np.broadcast(lon, lat).shape, 2))

    def shadow(
        self, lon: np.ndarray, lat: np.ndarray, heading: np.ndarray
    ) -> np.ndarray:
        """That of the sun at its time, whatever the ``heading``."""
        return _shadow(np.full(np.shape(lon), self.days[0, 0]), lon, lat)


def _shadow(days: np.ndarray, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Metres east and north of the shadow of a metre, from the short series of
    the Astronomical Almanac: some 0.02 degrees off. NaN at night."""
    anomaly = np.radians(357.529 + 0.98560028 * days)
    around = 280.459 + 0.98564736 * days
    around += 1.915 * np.sin(anomaly) + 0.02 * np.sin(2 * anomaly)
    around, tilt = np.radians(around), np.radians(23.439 - 3.6e-7 * days)
    ascension = np.arctan2(np.cos(tilt) * np.sin(around), np.cos(around))
    declination = np.arcsin(np.sin(tilt) * np.sin(around))
    turned = np.radians(280.46061837 + 360.98564736629 * days + lon) - ascension
    lat = np.radians(lat)
    up = np.sin(lat) * np.sin(declination)
    up += np.cos(lat) * np.cos(declination) * np.cos(turned)
    east = -np.cos(declination) * np.sin(turned)
    north = np.cos(lat) * np.sin(declination)
    north -= np.sin(lat) * np.cos(declination) * np.cos(turned)
    return -np.stack([east, north], -1) / np.where(up > 0, up, np.nan)[..., None]
