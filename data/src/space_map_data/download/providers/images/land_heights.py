"""Merge the Copernicus DEM GLO-90 tiles into Earth's land heights.

The output is one global grid at the tiles' 3″, in metres above the EGM2008
geoid, with the sea flat at 0 m: where GLO-90 has no tile, and where an
OpenStreetMap water polygon covers the pixel. Land below sea level and lakes
keep the DEM's heights. It is written twice: in full as a tiled TIFF for the
tile pyramid, one TIFF tile per 1° cell, and as 1′ means for the whole-globe
tiers.

A GLO-90 tile is 1200 rows of points, row 0 on its north edge and column 0 on
its west edge, and narrower than 1200 columns from 50° towards the poles. The
rows are kept as they are, so the grid reaches half a row past 90°N and stops
half a row short of 90°S (the manifest's ``lat_range``). Each column is moved
half a column west, onto the middle between two points, and the narrow tiles
are interpolated to 1200 columns: the grid then starts a whole column west of
180°W (the manifest's ``lon_at_left_deg``).
"""

import itertools
import logging
import math
import os
import re
import threading
import time
from collections import defaultdict
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

import numpy as np
import shapefile
import tifffile
from PIL import Image, ImageDraw

from space_map_data.utils.files import flush_to_disk

log = logging.getLogger(__name__)

CELL = 1200
# The tiers' grid, 1′.
TIER_REDUCTION = 20
# Heights are stored rounded to this: far below the pyramid's 0.14 m step,
# and a third smaller compressed than all the bits of a float.
QUANTUM_M = 1 / 32
# Lon/lat box of the Caspian Sea. OSM maps its shore as coastline, but it
# lies 28 m below the sea, so the DEM keeps its surface as it keeps a lake's.
CASPIAN = (46.0, 36.0, 56.0, 48.0)
WORKERS = 4
# Cells written between two flushes: unwritten data on a network mount counts
# against a memory cap.
FLUSH_CELLS = 16

_NAME = re.compile(r"_([NS])(\d\d)_00_([EW])(\d\d\d)_00_DEM$")


def tile_cell(name: str) -> tuple[int, int]:
    """South and west edge in degrees of the GLO-90 tile ``name``."""
    match = _NAME.search(name)
    if match is None:
        raise ValueError(f"not a GLO-90 tile name: {name}")
    ns, lat, ew, lon = match.groups()
    return (-int(lat) if ns == "S" else int(lat)), (
        -int(lon) if ew == "W" else int(lon)
    )


def _record_boxes(path: Path) -> np.ndarray:
    """West, south, east, north of each record of a polygon shapefile, read
    from the record headers without the points. NaN for a null record."""
    index = np.fromfile(path.with_suffix(".shx"), dtype=">i4", offset=100)
    # Offsets are in 16-bit words. A record has an 8-byte header, then its
    # type as int32 and its box as four doubles.
    starts = index[0::2].astype(np.int64) * 2 + 8
    shp = np.memmap(path, dtype=np.uint8, mode="r")
    raw = shp[np.minimum(starts[:, None] + np.arange(36), shp.size - 1)]
    boxes = raw[:, 4:].copy().view("<f8")
    boxes[raw[:, :4].copy().view("<i4").ravel() == 0] = np.nan
    return boxes


def _ring_is_outer(ring: list) -> bool:
    """Shapefiles wind outer rings clockwise (negative shoelace), holes the
    other way."""
    xy = np.asarray(ring)
    return float(np.sum(xy[:-1, 0] * xy[1:, 1] - xy[1:, 0] * xy[:-1, 1])) < 0.0


class Sea:
    """Which pixels of a cell lie under an OSM water polygon."""

    def __init__(self, water: Path) -> None:
        boxes = _record_boxes(water)
        west, south, east, north = boxes.T
        middle_lon, middle_lat = (west + east) / 2, (south + north) / 2
        caspian = (
            (middle_lon > CASPIAN[0])
            & (middle_lat > CASPIAN[1])
            & (middle_lon < CASPIAN[2])
            & (middle_lat < CASPIAN[3])
        )
        # A box across ±180° has parts on both sides of the map.
        keep = np.isfinite(boxes).all(axis=1) & (east - west <= 180.0) & ~caspian
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        # A pixel's point reaches a column past the cell's west edge.
        margin = 2 / CELL
        for i in np.flatnonzero(keep).tolist():
            for lat in range(math.floor(south[i] - margin), math.ceil(north[i])):
                for lon in range(
                    math.floor(west[i] - margin), math.ceil(east[i] + margin)
                ):
                    self._cells[lat, (lon + 180) % 360 - 180].append(i)
        self._reader = shapefile.Reader(str(water))
        self._lock = threading.Lock()

    def mask(self, south: int, west: int) -> np.ndarray:
        """True where the cell's pixel points lie in the sea."""
        image = Image.new("1", (CELL, CELL), 0)
        draw = ImageDraw.Draw(image)
        north = south + 1
        for i in self._cells.get((south, west), ()):
            with self._lock:
                shape = self._reader.shape(i)
            if shape is None:
                continue
            bounds = [*shape.parts, len(shape.points)]
            rings = [shape.points[a:b] for a, b in itertools.pairwise(bounds)]
            outers, holes = [], []
            for ring in rings:
                if len(ring) < 3:
                    continue
                xy = np.asarray(ring)
                # Pillow fills the pixels whose index lies inside, edges
                # included: pixel j is the point (j - ½)/CELL° east of the
                # cell's edge, row i the point i/CELL° south of it. A polygon
                # across the antimeridian from the cell is moved beside it.
                lon = (xy[:, 0] - west + 180.0) % 360.0 - 180.0
                points = list(
                    zip(
                        (lon * CELL + 0.5).tolist(),
                        ((north - xy[:, 1]) * CELL).tolist(),
                        strict=True,
                    )
                )
                (outers if _ring_is_outer(ring) else holes).append(points)
            for points in outers:
                draw.polygon(points, fill=1)
            for points in holes:
                draw.polygon(points, fill=0)
        return np.asarray(image, dtype=bool)


def _read_tile(path: Path) -> np.ndarray:
    pixels = tifffile.imread(path).astype(np.float32, copy=False)
    if pixels.ndim != 2 or pixels.shape[0] != CELL:
        raise ValueError(f"{path.name}: unexpected shape {pixels.shape}")
    return pixels


def to_columns(points: np.ndarray, west_edge: np.ndarray) -> np.ndarray:
    """A tile on the grid's columns: column j at (j - ½)/CELL° east of its
    west edge, linear between its points and the last column of the tile
    west of it (``west_edge``). Past the last point of a tile narrower than
    ``CELL`` columns, the point itself."""
    width = points.shape[1]
    extended = np.concatenate([west_edge[:, None], points], axis=1)
    at = np.minimum((np.arange(CELL) - 0.5) * (width / CELL) + 1.0, width)
    first = np.minimum(np.floor(at).astype(np.intp), width - 1)
    share = (at - first).astype(np.float32)
    return extended[:, first] * (1 - share) + extended[:, first + 1] * share


def land_cell(
    tiles: Mapping[tuple[int, int], Path], sea: Sea, south: int, west: int
) -> np.ndarray | None:
    """One cell of the grid in metres, or None where it is all sea."""
    path = tiles.get((south, west))
    if path is None:
        return None
    points = _read_tile(path)
    neighbour = tiles.get((south, (west + 179) % 360 - 180))
    west_edge = (
        _read_tile(neighbour)[:, -1]
        if neighbour is not None
        else np.zeros(CELL, np.float32)
    )
    heights = to_columns(points, west_edge)
    heights[sea.mask(south, west) | ~np.isfinite(heights)] = 0.0
    heights = np.round(heights / QUANTUM_M) * QUANTUM_M
    return heights if heights.any() else None


def _geo_tags(step_deg: float) -> list[tuple]:
    """GeoTIFF tags of a WGS 84 grid of ``step_deg`` pixels, as placed above."""
    west, north = -180.0 - 1 / CELL, 90.0 + 0.5 / CELL
    keys = [1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 1, 2048, 0, 1, 4326]
    return [
        (33550, "d", 3, (step_deg, step_deg, 0.0), True),
        (33922, "d", 6, (0.0, 0.0, 0.0, west, north, 0.0), True),
        (34735, "H", len(keys), keys, True),
    ]


def render_land_heights(
    *,
    tiles: Mapping[tuple[int, int], Path],
    water: Path,
    full_path: Path,
    tier_path: Path,
) -> None:
    """Merge the GLO-90 ``tiles`` (by south and west edge) into the full grid
    and the tier grid, with the sea from the polygons in ``water``."""
    log.info("Land heights: %d GLO-90 tiles, sea from %s", len(tiles), water.name)
    sea = Sea(water)
    side = CELL // TIER_REDUCTION
    tier = np.zeros((180 * side, 360 * side), np.float32)
    started = time.monotonic()

    def cells(out: BinaryIO) -> Iterator[np.ndarray | None]:
        written = 0
        with ThreadPoolExecutor(WORKERS) as pool:
            for row, south in enumerate(range(89, -91, -1)):

                def cell(west: int, south: int = south) -> np.ndarray | None:
                    return land_cell(tiles, sea, south, west)

                for column, heights in enumerate(
                    pool.map(cell, range(-180, 180), buffersize=2 * WORKERS)
                ):
                    if heights is not None:
                        tier[
                            row * side : (row + 1) * side,
                            column * side : (column + 1) * side,
                        ] = heights.reshape(
                            side, TIER_REDUCTION, side, TIER_REDUCTION
                        ).mean(axis=(1, 3))
                        written += 1
                        if written % FLUSH_CELLS == 0:
                            flush_to_disk(out)
                    elif row == column == 0:
                        # tifffile takes the tile shape from the first tile;
                        # the others may be None, which it leaves out.
                        heights = np.zeros((CELL, CELL), np.float32)
                    yield heights
                if (row + 1) % 10 == 0:
                    log.info(
                        "Land heights: %d of 180 rows, %d cells, %.0f s",
                        row + 1,
                        written,
                        time.monotonic() - started,
                    )

    full_path.parent.mkdir(parents=True, exist_ok=True)
    # Each file is named once whole, so a stopped run leaves no cut-off file.
    partial = full_path.with_name(f".{full_path.name}")
    with partial.open("wb") as out:
        tifffile.imwrite(
            out,
            data=cells(out),
            shape=(180 * CELL, 360 * CELL),
            dtype=np.float32,
            tile=(CELL, CELL),
            compression="zstd",
            predictor=3,
            bigtiff=True,
            photometric="minisblack",
            extratags=_geo_tags(1 / CELL),
        )
        flush_to_disk(out)
    os.replace(partial, full_path)
    partial = tier_path.with_name(f".{tier_path.name}")
    with partial.open("wb") as out:
        # Uncompressed, so the tier build maps it in place.
        tifffile.imwrite(
            out,
            tier,
            photometric="minisblack",
            extratags=_geo_tags(TIER_REDUCTION / CELL),
        )
        flush_to_disk(out)
    os.replace(partial, tier_path)
    log.info(
        "Wrote %s and %s in %.0f s",
        full_path.name,
        tier_path.name,
        time.monotonic() - started,
    )
