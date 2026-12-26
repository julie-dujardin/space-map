"""Flights of a made-up mosaic, for the tests of what they see."""

import json
from pathlib import Path

import numpy as np
import shapely

from space_map_data.launch_imagery.grid import DEGREE_M
from space_map_data.launch_imagery.structures.config import Flight, Seams

HEIGHT_KM = 5


def flight(year: int, clock: str = "UTC", **settings) -> Flight:
    return Flight(year, Seams(f"mosaic-{year}", clock), height_km=HEIGHT_KM, **settings)


def strip(
    lon: float,
    lat: float,
    lean: float,
    first: str = "06/21/2025 17:24",
    last: str | None = None,
    half_deg: tuple[float, float] = (0.05, 0.1),
) -> dict:
    """A strip whose flight sees ``lean`` at a place, near its middle from north
    to south. The sun is then nearly overhead at the Cape."""
    aside = lean * HEIGHT_KM * 1000 / DEGREE_M / np.cos(np.radians(lat))
    across, along = half_deg
    middle = lon - aside
    outline = shapely.box(middle - across, lat - along, middle + across, lat + along)
    return {
        "type": "Feature",
        "geometry": json.loads(shapely.to_geojson(outline)),
        "properties": {"SDATE": first, "EDATE": last or first},
    }


def write_seams(path: Path, *strips: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "FeatureCollection", "features": strips}))
