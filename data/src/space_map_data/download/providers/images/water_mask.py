"""Render Earth's quarterly water masks from coastlines and monthly water bodies.

Each mask is a grey equirectangular map with land at 0 and water at 255, on
the grid of the Water Bodies: 1/1200° (92 m at the equator). It is the alpha
of the colour tiles of one quarter, so it is written in full as a tiled TIFF.
The whole-globe tiers have one static mask, a PNG.

Two layers stack. Each one only adds water:

* OSM coastline water polygons: every ocean, sea and tidal water body, also
  shallow banks (the Bahamas, the Florida shelf) that a bathymetry threshold
  reads as land. Area-averaged: drawn supersampled and box-averaged down, so
  a texel at the coast holds the fraction of its area under water.
* Copernicus Water Bodies (Sentinel-2, monthly): water where any month of the
  quarter saw it, so one clear look in three months is enough. Lakes,
  reservoirs, rivers and wetlands as they were that season: a drained
  reservoir is land, a flooded delta water. The product leaves the sea out
  (a GSHHS mask), which the polygons give.

The tier mask is the mean of the four quarterly masks, reduced: the share of
the year that a texel is under water.

The supersampled globe does not fit in memory, so it is drawn in bands of
rows. Each band draws only the polygons whose bounding box reaches it. The
sea is drawn once, to a temporary TIFF that each quarter reads back.
"""

import itertools
import logging
import math
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapefile
import tifffile
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None

# 5 coverage levels per texel: at 92 m, enough for a smooth coast.
SUPERSAMPLE = 2
# Output rows per band, and the side of a TIFF tile. It divides the rows
# north of the Water Bodies (80°N), so a band never straddles their edge
# on the 1/1200° grid.
BAND_ROWS = 480
# The tier PNG is this many times narrower than the masks: 21600 px.
TIER_REDUCTION = 20

# Records whose boxes are read at a time.
_BOX_CHUNK = 1 << 18

# The Water Bodies value for water. Land, sea, cloud and no data are 251 or
# 255, and the sea 0.
_WATER = 70
# GeoTIFF tags: pixel size and tie point, in degrees.
_PIXEL_SCALE, _TIEPOINT = 33550, 33922


# A polygon ring, as pyshp gives it.
Ring = shapefile.PointsT


class _TiledRows:
    """A tiled one-band TIFF read in bands of rows, top to bottom. Only the
    tile rows under the latest band stay decoded, as ``keep`` stores them."""

    def __init__(
        self,
        path: Path,
        keep: Callable[[np.ndarray], np.ndarray] = lambda tile: tile,
    ) -> None:
        self._tif = tifffile.TiffFile(path)
        page = self._tif.pages.first
        if not page.is_tiled:
            raise ValueError(f"{path.name}: not tiled")
        self.tags = page.tags
        self.height, self.width = page.shape[:2]
        self._page = page
        self._tile_rows, self.tile_columns = page.chunks[:2]
        self._across = page.chunked[1]
        self._keep = keep
        self._kept: dict[int, np.ndarray] = {}

    def __del__(self) -> None:
        self._tif.close()

    def rows(self, top: int, bottom: int) -> np.ndarray:
        """Rows ``top`` to ``bottom``, as kept."""
        size = self._tile_rows
        first, last = top // size, (bottom - 1) // size
        for row in [row for row in self._kept if row < first]:
            del self._kept[row]
        return np.concatenate(
            [
                self._row(row)[max(top - row * size, 0) : bottom - row * size]
                for row in range(first, last + 1)
            ]
        )

    def _row(self, row: int) -> np.ndarray:
        if row not in self._kept:
            parts = []
            fh = self._tif.filehandle
            for column in range(self._across):
                index = row * self._across + column
                count = self._page.databytecounts[index]
                if count:
                    fh.seek(self._page.dataoffsets[index])
                    decoded = self._page.decode(fh.read(count), index)[0]
                    assert decoded is not None
                    tile = decoded.reshape(decoded.shape[1], decoded.shape[2])
                else:
                    # A tile the writer left out holds nothing.
                    tile = np.zeros(
                        (self._tile_rows, self.tile_columns), self._page.dtype
                    )
                parts.append(
                    self._keep(
                        tile[
                            : self.height - row * self._tile_rows,
                            : self.width - column * self.tile_columns,
                        ]
                    )
                )
            self._kept[row] = np.concatenate(parts, axis=1)
        return self._kept[row]


def _water_bits(tile: np.ndarray) -> np.ndarray:
    return np.packbits(tile == _WATER, axis=1)


class _WaterBodies:
    """Where one month of Water Bodies saw water, as bits packed along rows,
    by rows of a global grid at its own pixel size."""

    def __init__(self, path: Path) -> None:
        self._rows = _TiledRows(path, _water_bits)
        scale = self._rows.tags[_PIXEL_SCALE].value
        tiepoint = self._rows.tags[_TIEPOINT].value
        self.width = round(360 / scale[0])
        if (
            tiepoint[3] != -180
            or not math.isclose(scale[0], scale[1])
            or self._rows.width != self.width
            or self.width % 8
            or self._rows.tile_columns % 8
        ):
            raise ValueError(f"{path.name}: not a global grid of whole bytes")
        self.top = round((90 - tiepoint[4]) / scale[1])

    def bits(self, top: int, bottom: int) -> np.ndarray:
        out = np.zeros((bottom - top, self.width // 8), np.uint8)
        start = max(top, self.top)
        end = min(bottom, self.top + self._rows.height)
        if start < end:
            out[start - top : end - top] = self._rows.rows(
                start - self.top, end - self.top
            )
        return out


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
    # Strided adds: numpy's sum over a short axis is several times slower.
    across = np.zeros((rows * factor, columns), np.uint16)
    for dx in range(factor):
        across += pixels[: rows * factor, dx : columns * factor : factor]
    total = np.zeros((rows, columns), np.uint32)
    for dy in range(factor):
        total += across[dy::factor]
    block = factor * factor
    return ((total + block // 2) // block).astype(np.uint8)


def _sea_bands(
    ocean: Path, width: int, height: int, band_rows: int
) -> Iterator[np.ndarray]:
    """The coastline polygons, one band of output rows at a time."""
    polygons = _polygons(ocean, height, band_rows)
    canvas_width = width * SUPERSAMPLE
    count = -(-height // band_rows)
    started = time.monotonic()
    for band in range(count):
        rows = min(band_rows, height - band * band_rows)
        canvas = Canvas(
            canvas_width, height * SUPERSAMPLE, band * band_rows * SUPERSAMPLE
        )
        image = Image.new("L", (canvas_width, rows * SUPERSAMPLE), 0)
        _draw_polygons(ImageDraw.Draw(image), canvas, polygons, polygons.in_band(band))
        # Before the yield: the writer stops pulling after the last tile.
        if (band + 1) % 50 == 0 or band + 1 == count:
            log.info(
                "sea: band %d of %d, %.0f s",
                band + 1,
                count,
                time.monotonic() - started,
            )
        yield _reduce(np.asarray(image), SUPERSAMPLE)


def _write_tiff(
    path: Path, bands: Iterator[np.ndarray], width: int, height: int, tile: int
) -> None:
    """Write bands of ``tile`` rows as a tiled TIFF, named once whole so a
    stopped run leaves no cut-off file."""

    def tiles() -> Iterator[np.ndarray]:
        for rows in bands:
            padded = np.zeros((tile, width), np.uint8)
            padded[: rows.shape[0]] = rows
            for x in range(0, width, tile):
                out = np.zeros((tile, tile), np.uint8)
                part = padded[:, x : x + tile]
                out[:, : part.shape[1]] = part
                yield out

    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}")
    tifffile.imwrite(
        partial,
        data=tiles(),
        shape=(height, width),
        dtype=np.uint8,
        tile=(tile, tile),
        compression="zlib",
        photometric="minisblack",
    )
    partial.replace(path)


def render_water_masks(
    *,
    ocean: Path,
    months: Mapping[str, Sequence[Path]],
    masks: Mapping[str, Path],
    tier_path: Path,
    band_rows: int = BAND_ROWS,
    tier_reduction: int = TIER_REDUCTION,
) -> None:
    """Rasterise the coastline polygons in ``ocean`` with the Water Bodies
    of each quarter's ``months`` into the quarter's file in ``masks``, and
    their mean into the tier mask."""
    widths = {_WaterBodies(path).width for paths in months.values() for path in paths}
    if len(widths) != 1:
        raise ValueError(f"Water Bodies on different grids: {sorted(widths)}")
    width = widths.pop()
    height = width // 2
    log.info(
        "Rasterising %d water masks at %d×%d, the coastlines %d× supersampled",
        len(masks),
        width,
        height,
        SUPERSAMPLE,
    )
    sea_path = tier_path.with_name(".water-sea.tif")
    _write_tiff(
        sea_path, _sea_bands(ocean, width, height, band_rows), width, height, band_rows
    )
    tier = np.zeros((height // tier_reduction, width // tier_reduction), np.uint32)

    def bands(quarter: str) -> Iterator[np.ndarray]:
        sea = _TiledRows(sea_path)
        water = [_WaterBodies(path) for path in months[quarter]]
        for top in range(0, height, band_rows):
            bottom = min(top + band_rows, height)
            seen = water[0].bits(top, bottom)
            for month in water[1:]:
                seen |= month.bits(top, bottom)
            rows = np.maximum(
                sea.rows(top, bottom), np.unpackbits(seen, axis=1, count=width) * 255
            )
            tier[top // tier_reduction : bottom // tier_reduction] += _reduce(
                rows, tier_reduction
            )
            yield rows

    try:
        for quarter, path in masks.items():
            started = time.monotonic()
            _write_tiff(path, bands(quarter), width, height, band_rows)
            log.info("%s: water mask in %.0f s", quarter, time.monotonic() - started)
    finally:
        sea_path.unlink(missing_ok=True)

    partial = tier_path.with_name(f".{tier_path.name}")
    Image.fromarray(((tier + len(masks) // 2) // len(masks)).astype(np.uint8)).save(
        partial, format="PNG"
    )
    partial.replace(tier_path)
    log.info(
        "Wrote %d water masks (%d×%d) and %s", len(masks), width, height, tier_path.name
    )
