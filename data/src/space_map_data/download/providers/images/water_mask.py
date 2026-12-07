"""Render an equirectangular water mask from coastlines and surface water.

The output is a grey cylindrical map with land at 0 and water at 255. It is
written twice: in full as a tiled TIFF for the tile pyramid, where it becomes
the alpha of the colour tiles, and reduced as a PNG for the whole-globe tiers.

Two layers stack. Each one only adds water:

* OSM coastline water polygons: every ocean, sea and tidal water body, also
  shallow banks (the Bahamas, the Florida shelf) that a bathymetry threshold
  reads as land.
* JRC Global Surface Water (Pekel et al. 2016): where Landsat saw water in at
  least half of its looks, 1984–2024, at 30 m. Lakes, reservoirs, rivers and
  braided channels as they look from orbit, and the estuaries and deltas that
  the OSM coastline closes off at the mouth (the Amazon and Pará, the Orinoco,
  the Mekong). Spread over 1984–2024, it spans the 2004 Blue Marble colour
  map and comes close to the 2025–26 Sentinel-2 mosaics.

Both are area-averaged to the output grid, so a texel holds the fraction of
its area under water: the polygons drawn supersampled and box-averaged down,
the 30 m pixels weighed by their share of each texel. The two meet as the
larger fraction of each texel.

The supersampled globe does not fit in memory, so it is drawn in bands of
rows. Each band draws only the polygons whose bounding box reaches it.
"""

import itertools
import logging
import math
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapefile
import tifffile
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None

# The grid of the Blue Marble 500 m maps, so a mask texel is a colour texel.
OUT_WIDTH = 86400
OUT_HEIGHT = 43200
# 17 coverage levels per output texel.
SUPERSAMPLE = 4
# Output rows per band, and the side of a TIFF tile. A band's canvas is
# 86400·480·4² bytes, 663 MB.
BAND_ROWS = 480
# The tier PNG is this many times narrower than the full mask.
TIER_REDUCTION = 4

# Records whose boxes are read at a time.
_BOX_CHUNK = 1 << 18

# Global Surface Water occurrence tiles: 10° squares named by their north-west
# corner, from 80°N to 60°S. Occurrence is the percent of valid looks that saw
# water; 255 is no data (open ocean, outside the Landsat footprint).
SURFACE_WATER_TILE_DEG = 10
SURFACE_WATER_NORTH = 80
SURFACE_WATER_SOUTH = -60
SURFACE_WATER_MIN_OCCURRENCE = 50
# Source rows reduced at a time, to bound the strip's copies.
_SURFACE_WATER_CHUNK_ROWS = 600


# A polygon ring, as pyshp gives it.
Ring = shapefile.PointsT


def surface_water_tiles() -> list[tuple[int, int]]:
    """West and north edge of every Global Surface Water tile, in degrees."""
    step = SURFACE_WATER_TILE_DEG
    return [
        (west, north)
        for north in range(SURFACE_WATER_NORTH, SURFACE_WATER_SOUTH, -step)
        for west in range(-180, 180, step)
    ]


def surface_water_tile_name(west: int, north: int) -> str:
    """The occurrence file of the tile at ``west``, ``north``, as the JRC names it."""
    lon = f"{abs(west)}{'W' if west < 0 else 'E'}"
    lat = f"{abs(north)}{'S' if north < 0 else 'N'}"
    return f"occurrence_{lon}_{lat}_v1_5_2024.tif"


def _occurrence_fraction(occurrence: np.ndarray, out: int) -> np.ndarray:
    """Fraction of each texel of an ``out``² grid where water is seen often
    enough, from a square occurrence tile, as 0–255. A pixel split by a texel
    edge counts for its share on each side."""
    src = occurrence.shape[0]
    step = math.gcd(src, out)
    up, down = out // step, src // step
    chunk = down * max(1, _SURFACE_WATER_CHUNK_ROWS // down)
    parts = []
    for top in range(0, src, chunk):
        strip = occurrence[top : top + chunk]
        water = (strip >= SURFACE_WATER_MIN_OCCURRENCE) & (strip <= 100)
        columns = (
            np.repeat(water, up, axis=1)
            .reshape(water.shape[0], out, down)
            .sum(axis=2, dtype=np.uint32)
        )
        parts.append(np.repeat(columns, up, axis=0).reshape(-1, down, out).sum(axis=1))
    block = down * down
    return ((np.concatenate(parts) * 255 + block // 2) // block).astype(np.uint8)


class _SurfaceWater:
    """The Global Surface Water fraction on the output grid, by rows.

    A row of tiles is reduced once, when a band first reaches it; bands come
    in order, so only the latest row is kept.
    """

    def __init__(self, directory: Path, width: int, height: int) -> None:
        tiles_x = 360 // SURFACE_WATER_TILE_DEG
        self.texels = width // tiles_x
        if width % tiles_x or width != 2 * height:
            raise ValueError(f"{width}×{height} does not cut into whole tiles")
        self.directory = directory
        self.width = width
        self._row: int | None = None
        self._pixels = np.zeros((self.texels, width), np.uint8)

    def rows(self, top: int, count: int) -> np.ndarray:
        """Output rows ``top`` to ``top + count``."""
        out = np.zeros((count, self.width), np.uint8)
        t = self.texels
        for row in range(top // t, (top + count - 1) // t + 1):
            north = 90 - row * SURFACE_WATER_TILE_DEG
            if not SURFACE_WATER_SOUTH < north <= SURFACE_WATER_NORTH:
                continue
            pixels = self._tile_row(row, north)
            start, end = max(top, row * t), min(top + count, (row + 1) * t)
            out[start - top : end - top] = pixels[start - row * t : end - row * t]
        return out

    def _tile_row(self, row: int, north: int) -> np.ndarray:
        if self._row != row:
            started = time.monotonic()
            t = self.texels
            for i, west in enumerate(range(-180, 180, SURFACE_WATER_TILE_DEG)):
                path = self.directory / surface_water_tile_name(west, north)
                # Not bound to a name, so a 1.6 GB tile is freed before the next loads.
                self._pixels[:, i * t : (i + 1) * t] = _occurrence_fraction(
                    tifffile.imread(path), t
                )
            self._row = row
            log.info(
                "surface water: tiles at %d°N reduced, %.0f s",
                north,
                time.monotonic() - started,
            )
        return self._pixels


@dataclass(frozen=True)
class Canvas:
    """The supersampled pixels of one band: ``width`` × ``height`` for the
    whole globe, from row ``top``."""

    width: int
    height: int
    top: int

    def project(self, ring: Ring) -> list[tuple[float, float]]:
        """Lon/lat degrees to pixels, east-positive with -180° at the left edge."""
        sx, sy = self.width / 360.0, self.height / 180.0
        # Pillow truncates a row towards zero. Floored here, a band draws the
        # same rows as the whole canvas.
        return [
            ((point[0] + 180.0) * sx, math.floor((90.0 - point[1]) * sy) - self.top)
            for point in ring
        ]


@dataclass
class _Features:
    """The polygons of a shapefile and the bands that each one reaches."""

    reader: shapefile.Reader
    ids: np.ndarray
    first: np.ndarray
    last: np.ndarray

    def in_band(self, band: int) -> np.ndarray:
        pick = (self.first <= band) & (self.last >= band)
        return np.flatnonzero(pick)


def _ring_is_outer(ring: Ring) -> bool:
    """True for an outer ring. Shapefiles wind those clockwise (negative
    shoelace) and holes the other way."""
    area = 0.0
    for start, end in zip(ring, list(ring[1:]) + [ring[0]]):
        area += start[0] * end[1] - end[0] * start[1]
    return area < 0.0


def _record_boxes(path: Path) -> np.ndarray:
    """West, south, east, north of each record of a polygon shapefile, as
    (N, 4). NaN for a null record. Read from the record headers
    without the points."""
    index = np.fromfile(path.with_suffix(".shx"), dtype=">i4", offset=100)
    # Offsets are in 16-bit words. A record has an 8-byte header, then its
    # type as int32 and its box as four doubles.
    starts = index[0::2].astype(np.int64) * 2 + 8
    shp = np.memmap(path, dtype=np.uint8, mode="r")
    boxes = np.empty((starts.size, 4))
    for lo in range(0, starts.size, _BOX_CHUNK):
        part = starts[lo : lo + _BOX_CHUNK]
        # A null record has only its type: the last one can end the file.
        raw = shp[np.minimum(part[:, None] + np.arange(36), shp.size - 1)]
        kind = raw[:, :4].copy().view("<i4").ravel()
        box = raw[:, 4:].copy().view("<f8")
        box[kind == 0] = np.nan
        boxes[lo : lo + part.size] = box
    return boxes


def _polygons(path: Path, height: int, band_rows: int) -> _Features:
    boxes = _record_boxes(path)
    # A box across ±180° has parts on both sides and would be drawn across
    # the whole map.
    drawable = np.isfinite(boxes).all(axis=1) & (boxes[:, 2] - boxes[:, 0] <= 180.0)
    (ids,) = np.nonzero(drawable)
    # One output pixel of margin on each side.
    top = (90.0 - boxes[ids, 3]) / 180.0 * height - 1.0
    bottom = (90.0 - boxes[ids, 1]) / 180.0 * height + 1.0
    first = np.clip(np.floor(top / band_rows), 0, None).astype(np.int32)
    last = np.floor(bottom / band_rows).astype(np.int32)
    return _Features(shapefile.Reader(str(path)), ids, first, last)


def _draw_polygons(
    draw: ImageDraw.ImageDraw, canvas: Canvas, layer: _Features, picks: np.ndarray
) -> None:
    """Fill each polygon with water, then cut its holes back out.

    Holes are cut per feature: the features do not overlap, so only a feature
    with the same hole can cover one again.
    """
    for i in layer.ids[picks].tolist():
        shape = layer.reader.shape(i)
        if shape is None:
            continue
        bounds = [*shape.parts, len(shape.points)]
        outers, holes = [], []
        for start, end in itertools.pairwise(bounds):
            ring = shape.points[start:end]
            if len(ring) >= 3:
                (outers if _ring_is_outer(ring) else holes).append(canvas.project(ring))
        for ring in outers:
            draw.polygon(ring, fill=255)
        for ring in holes:
            draw.polygon(ring, fill=0)


def _reduce(pixels: np.ndarray, factor: int) -> np.ndarray:
    """Mean of each ``factor``² block, rounded."""
    rows, columns = pixels.shape[0] // factor, pixels.shape[1] // factor
    blocks = pixels.reshape(rows, factor, columns, factor)
    total = blocks.sum(axis=(1, 3), dtype=np.uint32)
    block = factor * factor
    return ((total + block // 2) // block).astype(np.uint8)


def _bands(
    ocean: _Features,
    surface_water: _SurfaceWater,
    width: int,
    height: int,
    band_rows: int,
) -> Iterator[np.ndarray]:
    """The mask, one band of output rows at a time."""
    canvas_width = width * SUPERSAMPLE
    count = -(-height // band_rows)
    started = time.monotonic()
    for band in range(count):
        rows = min(band_rows, height - band * band_rows)
        canvas = Canvas(
            canvas_width, height * SUPERSAMPLE, band * band_rows * SUPERSAMPLE
        )
        image = Image.new("L", (canvas_width, rows * SUPERSAMPLE), 0)
        draw = ImageDraw.Draw(image)
        _draw_polygons(draw, canvas, ocean, ocean.in_band(band))
        yield np.maximum(
            _reduce(np.asarray(image), SUPERSAMPLE),
            surface_water.rows(band * band_rows, rows),
        )
        if (band + 1) % 10 == 0 or band + 1 == count:
            log.info(
                "water mask: band %d of %d, %.0f s",
                band + 1,
                count,
                time.monotonic() - started,
            )


def render_water_mask(
    *,
    ocean: Path,
    surface_water: Path,
    tiles_path: Path,
    tier_path: Path,
    width: int = OUT_WIDTH,
    height: int = OUT_HEIGHT,
    band_rows: int = BAND_ROWS,
) -> None:
    """Rasterise the coastline polygons in ``ocean`` and the surface-water
    tiles in ``surface_water`` into the full mask and the tier mask."""
    log.info(
        "Rasterising water mask at %d×%d, %d× supersampled", width, height, SUPERSAMPLE
    )
    polygons = _polygons(ocean, height, band_rows)
    water = _SurfaceWater(surface_water, width, height)
    tier = np.empty((height // TIER_REDUCTION, width // TIER_REDUCTION), np.uint8)

    def tiles() -> Iterator[np.ndarray]:
        for band, rows in enumerate(_bands(polygons, water, width, height, band_rows)):
            top = band * band_rows // TIER_REDUCTION
            tier[top : top + rows.shape[0] // TIER_REDUCTION] = _reduce(
                rows, TIER_REDUCTION
            )
            padded = np.zeros((band_rows, width), np.uint8)
            padded[: rows.shape[0]] = rows
            for x in range(0, width, band_rows):
                tile = np.zeros((band_rows, band_rows), np.uint8)
                part = padded[:, x : x + band_rows]
                tile[:, : part.shape[1]] = part
                yield tile

    tiles_path.parent.mkdir(parents=True, exist_ok=True)
    # Each file is named once whole, so a stopped run leaves no cut-off file.
    partial = tiles_path.with_name(f".{tiles_path.name}")
    tifffile.imwrite(
        partial,
        data=tiles(),
        shape=(height, width),
        dtype=np.uint8,
        tile=(band_rows, band_rows),
        compression="zlib",
        photometric="minisblack",
    )
    partial.replace(tiles_path)
    partial = tier_path.with_name(f".{tier_path.name}")
    Image.fromarray(tier).save(partial)
    partial.replace(tier_path)
    log.info("Wrote %s (%d×%d) and %s", tiles_path.name, width, height, tier_path.name)
