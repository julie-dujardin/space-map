"""Render Earth's quarterly water masks from coastlines and monthly water bodies.

Each mask is a grey equirectangular map with land at 0 and water at 255, on
the grid of the Water Bodies: 1/1200° (92 m at the equator). It is the alpha
of the colour tiles of one quarter, so it is written in full as a tiled TIFF.
The whole-globe tiers have one static mask, a PNG.

Four layers stack. Each one only adds water:

* OSM coastline water polygons: every ocean, sea and tidal water body, also
  shallow banks (the Bahamas, the Florida shelf) that a bathymetry threshold
  reads as land. Area-averaged: drawn supersampled and box-averaged down, so
  a texel at the coast holds the fraction of its area under water.
* The GSHHG ocean where OSM has none. The Water Bodies take their sea from
  GSHHG and leave it out, and OSM's coastline closes some estuaries and
  lagoons at the mouth (the Pará, Río de la Plata, Lagoa dos Patos, the
  IJsselmeer): without it they would be land. Its line is looser than OSM's:
  a morphological opening drops the strips narrower than
  ``2·SHORELINE_OPENING`` pixels, where the two lines disagree along a coast.
  GSHHG also predates much reclaimed land (ports, airports, tidal flats
  turned to fields), so a connected piece of what is left counts only if at
  least half of it lies at most ``SHORELINE_MAX_ELEVATION`` in ETOPO 2022,
  whose land is the Copernicus DEM. A piece is taken or dropped whole: its
  edge is GSHHG's or OSM's line, never ETOPO's 15″ grid, whose cells along
  narrow channels read the banks' canopy.
* Copernicus Water Bodies (Sentinel-2, monthly): the share of the quarter's
  months that saw water. Lakes, reservoirs, rivers and wetlands as they were
  that season: a drained reservoir is land, a delta flooded for one month a
  third water.
* Water Bodies seen in at least half of all the months: a quarter under
  cloud throughout keeps its lasting water.

The tier mask is the mean of the four quarterly masks, reduced: the share of
the year that a texel is under water.

The supersampled globe does not fit in memory, so it is drawn in bands of
rows. Each band draws only the polygons whose bounding box reaches it, cut
to its rows, reads each month once, and goes to every quarter's mask. The
GSHHG pieces cross bands, so a first pass finds them, unsupersampled.
"""

import contextlib
import itertools
import logging
import math
import queue
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapefile
import tifffile
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .earth_etopo import TILE_DEGREES

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None

# 5 coverage levels per texel: at 92 m, enough for a smooth coast.
SUPERSAMPLE = 2
# Output rows per band, and the side of a TIFF tile. It divides the rows
# north of the Water Bodies (80°N), so a band never straddles their edge
# on the 1/1200° grid. A band of the supersampled coastlines is 400 MB, and
# four quarters' bands are in flight.
BAND_ROWS = 240
# Output rows drawn at a time: the supersampled image is 220 MB.
DRAW_ROWS = 128
# The tier PNG is this many times narrower than the masks: 21600 px.
TIER_REDUCTION = 20
# GSHHG ocean narrower than twice this many pixels, about 1.2 km at the
# equator, is not taken: estuaries and lagoons are wider, the gaps between
# its line and OSM's mostly narrower.
SHORELINE_OPENING = 6
# Metres. Reclaimed land stands a few metres above the sea; estuaries,
# lagoons and their tidal flats lie at about sea level or below.
SHORELINE_MAX_ELEVATION = 1.0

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
        # Tile row → (first row held, the rows from it on).
        self._kept: dict[int, tuple[int, np.ndarray]] = {}

    def __del__(self) -> None:
        self._tif.close()

    def rows(self, top: int, bottom: int) -> np.ndarray:
        """Rows ``top`` to ``bottom``, as kept."""
        size = self._tile_rows
        first, last = top // size, (bottom - 1) // size
        for row in list(self._kept):
            held, kept = self._kept[row]
            if row < first:
                del self._kept[row]
            elif last not in self._kept and top - row * size > held:
                # Rows above ``top`` are not read again: cut them before the
                # next tile row is decoded, so two are never held whole.
                self._kept[row] = (
                    top - row * size,
                    kept[top - row * size - held :].copy(),
                )
        parts = []
        for row in range(first, last + 1):
            held, kept = self._row(row)
            parts.append(
                kept[max(top - row * size, 0) - held : bottom - row * size - held]
            )
        return np.concatenate(parts)

    def _row(self, row: int) -> tuple[int, np.ndarray]:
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
            self._kept[row] = (0, np.concatenate(parts, axis=1))
        return self._kept[row]


class _Elevation:
    """ETOPO 2022 surface elevation, from its folder of 15° tiles, sampled
    at the nearest pixel onto bands of a finer global grid. A tile missing
    from the folder reads as high ground."""

    def __init__(self, folder: Path) -> None:
        self._paths: dict[tuple[int, int], Path] = {}
        for path in folder.glob("ETOPO_*_surface.tif"):
            match = re.search(r"_([NS])(\d\d)([EW])(\d\d\d)_surface", path.name)
            if match:
                north = int(match[2]) * (1 if match[1] == "N" else -1)
                west = int(match[4]) * (1 if match[3] == "E" else -1)
                self._paths[
                    (90 - north) // TILE_DEGREES, (west + 180) // TILE_DEGREES
                ] = path
        self._tiles: dict[tuple[int, int], np.ndarray] = {}

    def at_most(
        self, level: float, width: int, height: int, top: int, where: np.ndarray
    ) -> np.ndarray:
        """Whether the ground under each pixel of ``where``, rows from ``top``
        of a globe ``width`` × ``height``, is at most ``level``; False off
        ``where``."""
        out = np.zeros(where.shape, bool)
        rows = (
            (np.arange(top, top + where.shape[0]) + 0.5) * (180 / TILE_DEGREES) / height
        )
        columns = (np.arange(width) + 0.5) * (360 / TILE_DEGREES) / width
        tile_rows, tile_columns = rows.astype(int), columns.astype(int)
        for key in [key for key in self._tiles if key[0] < tile_rows[0]]:
            del self._tiles[key]
        for tile_row in np.unique(tile_rows).tolist():
            in_row = tile_rows == tile_row
            occupied = where[in_row].any(axis=0)
            for tile_column in np.unique(tile_columns[occupied]).tolist():
                in_column = tile_columns == tile_column
                key = (tile_row, tile_column)
                if key not in self._paths:
                    continue
                block = where[np.ix_(in_row, in_column)]
                if key not in self._tiles:
                    # Whole metres are enough, at half the size.
                    self._tiles[key] = np.round(
                        tifffile.imread(self._paths[key])
                    ).astype(np.int16)
                tile = self._tiles[key]
                y = ((rows[in_row] - tile_row) * tile.shape[0]).astype(int)
                x = ((columns[in_column] - tile_column) * tile.shape[1]).astype(int)
                out[np.ix_(in_row, in_column)] = block & (tile[np.ix_(y, x)] <= level)
        return out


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
        self.bottom = self.top + self._rows.height

    def bits(self, top: int, bottom: int) -> np.ndarray:
        out = np.zeros((bottom - top, self.width // 8), np.uint8)
        start = max(top, self.top)
        end = min(bottom, self.bottom)
        if start < end:
            out[start - top : end - top] = self._rows.rows(
                start - self.top, end - self.top
            )
        return out


def _project(ring: Ring, width: int, height: int, top: int) -> np.ndarray:
    """Lon/lat degrees to pixels of a globe ``width`` × ``height``, rows
    counted from ``top``: east-positive with -180° at the left edge."""
    points = np.asarray(ring, dtype=np.float64)
    x = (points[:, 0] + 180.0) * (width / 360.0)
    # Pillow truncates a row towards zero. Floored here, a band draws the
    # same rows as the whole canvas.
    y = np.floor((90.0 - points[:, 1]) * (height / 180.0)) - top
    return np.stack((x, y), axis=1)


def _within(points: np.ndarray, rows: int) -> np.ndarray:
    """The vertices of a projected ring that rows 0 to ``rows`` and a row
    beyond them need. A run of vertices on one side is cut to its first and
    last, joined by an edge that stays on that side: Pillow scans every
    edge of a polygon for each row it fills, and the edges that reach the
    rows keep their ends, so they fill as the whole would."""
    side = (points[:, 1] > rows + 1).astype(np.int8) - (points[:, 1] < -1)
    before, after = np.roll(side, 1), np.roll(side, -1)
    return points[(side == 0) | (side != before) | (side != after)]


@dataclass
class _Features:
    """The polygons of a shapefile and the bands that each one reaches."""

    reader: shapefile.Reader
    ids: np.ndarray
    first: np.ndarray
    last: np.ndarray
    # Index → its rings, projected: a large polygon reaches many bands, and
    # reading and projecting it is most of the cost of drawing it.
    _rings: dict[int, list[tuple[bool, np.ndarray]]] = field(default_factory=dict)
    _globe: tuple[int, int] = (0, 0)

    def rings(
        self, band: int, width: int, height: int
    ) -> Iterator[list[tuple[bool, np.ndarray]]]:
        """The rings of each feature that reaches ``band``: whether each is
        outer, and its pixels on a globe ``width`` × ``height``."""
        if self._globe != (width, height):
            self._rings.clear()
            self._globe = (width, height)
        for index in [index for index in self._rings if self.last[index] < band]:
            del self._rings[index]
        picks = (self.first <= band) & (self.last >= band)
        for index in np.flatnonzero(picks).tolist():
            if index not in self._rings:
                shape = self.reader.shape(int(self.ids[index]))
                points = [] if shape is None else shape.points
                parts = [] if shape is None else [*shape.parts, len(points)]
                self._rings[index] = [
                    (_ring_is_outer(ring), _project(ring, width, height, 0))
                    for start, end in itertools.pairwise(parts)
                    if len(ring := points[start:end]) >= 3
                ]
            yield self._rings[index]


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


def _polygons(path: Path, height: int, band_rows: int, margin: int) -> _Features:
    """The polygons of a shapefile and the bands of output rows that each
    one reaches, ``margin`` rows wider on each side."""
    boxes = _record_boxes(path)
    (ids,) = np.nonzero(np.isfinite(boxes).all(axis=1))
    top = (90.0 - boxes[ids, 3]) / 180.0 * height - margin
    bottom = (90.0 - boxes[ids, 1]) / 180.0 * height + margin
    first = np.clip(np.floor(top / band_rows), 0, None).astype(np.int32)
    last = np.floor(bottom / band_rows).astype(np.int32)
    return _Features(shapefile.Reader(str(path)), ids, first, last)


def _draw(
    layer: _Features,
    band: int,
    width: int,
    height: int,
    top: int,
    rows: int,
    supersample: int = 1,
) -> np.ndarray:
    """The polygons of ``layer`` that reach ``band``, at 255 over rows
    ``top`` to ``top + rows`` of a globe ``width`` × ``height``: drawn
    ``supersample`` times finer each way, then box-averaged.

    Each fills, then its holes are cut back out: the features do not
    overlap, so only a feature with the same hole can cover one again. The
    fine image goes ``DRAW_ROWS`` output rows at a time: it and its copy as
    an array are the largest buffers of a run.
    """
    fine = width * supersample
    band_top = np.array([0.0, top * supersample])
    features = []
    for rings in layer.rings(band, fine, height * supersample):
        outers, holes = [], []
        for outer, ring in rings:
            part = _within(ring - band_top, rows * supersample)
            if len(part) >= 3:
                (outers if outer else holes).append(part)
        features.append((outers, holes))
    out = np.empty((rows, width), np.uint8)
    for start in range(0, rows, DRAW_ROWS):
        count = min(DRAW_ROWS, rows - start)
        image = Image.new("L", (fine, count * supersample), 0)
        draw = ImageDraw.Draw(image)
        shift = np.array([0.0, start * supersample])
        for outers, holes in features:
            for fill, rings in ((255, outers), (0, holes)):
                for ring in rings:
                    part = _within(ring - shift, count * supersample)
                    if len(part) >= 3:
                        draw.polygon(part.ravel().tolist(), fill=fill)
        pixels = np.asarray(image)
        del image, draw
        out[start : start + count] = (
            _reduce(pixels, supersample) if supersample > 1 else pixels
        )
    return out


def _reduce(pixels: np.ndarray, factor: int, layers: int = 1) -> np.ndarray:
    """Mean of each ``factor``² block of ``pixels``, the sum of ``layers``
    masks, rounded."""
    rows, columns = pixels.shape[0] // factor, pixels.shape[1] // factor

    def dtype(blocks: int) -> type[np.unsignedinteger]:
        return np.uint16 if 255 * layers * blocks <= 0xFFFF else np.uint32

    # Strided adds: numpy's sum over a short axis is several times slower.
    across = np.zeros((rows * factor, columns), dtype(factor))
    for dx in range(factor):
        across += pixels[: rows * factor, dx : columns * factor : factor]
    block = factor * factor * layers
    total = np.zeros((rows, columns), dtype(factor * factor))
    for dy in range(factor):
        total += across[dy::factor]
    return ((total + block // 2) // block).astype(np.uint8)


def _open(mask: np.ndarray, radius: int) -> np.ndarray:
    """``mask`` without the parts that a square ``2·radius + 1`` wide does
    not fit in. Columns wrap around the globe."""
    size = 2 * radius + 1
    out = np.zeros_like(mask)
    columns = np.flatnonzero(mask.any(axis=0))
    if not len(columns):
        return out
    # Only the spans of columns that hold any, each with a margin of empty
    # columns: the mask is sparse, and the filters cost by width.
    breaks = np.flatnonzero(np.diff(columns) > 2 * size)
    starts = columns[np.r_[0, breaks + 1]] - size
    ends = columns[np.r_[breaks, len(columns) - 1]] + size + 1
    mode = "nearest"
    if starts[0] < 0 or ends[-1] > mask.shape[1]:
        starts, ends, mode = np.array([0]), np.array([mask.shape[1]]), "wrap"
    for start, end in zip(starts.tolist(), ends.tolist(), strict=True):
        part = mask[:, start:end].view(np.uint8)
        for filter1d in (ndimage.minimum_filter1d, ndimage.maximum_filter1d):
            part = filter1d(part, size, axis=1, mode=mode)
            part = filter1d(part, size, axis=0, mode="nearest")
        out[:, start:end] = part.view(bool)
    return out


def _write_tiff(
    path: Path, bands: Iterator[np.ndarray], width: int, height: int, tile: int
) -> None:
    """Write bands of ``tile`` rows as a tiled TIFF, named once whole so a
    stopped run leaves no cut-off file."""

    def tiles() -> Iterator[np.ndarray]:
        for rows in bands:
            for x in range(0, width, tile):
                part = rows[:, x : x + tile]
                if part.shape != (tile, tile):
                    part = np.pad(
                        part, ((0, tile - part.shape[0]), (0, tile - part.shape[1]))
                    )
                yield part

    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}")
    try:
        tifffile.imwrite(
            partial,
            data=tiles(),
            shape=(height, width),
            dtype=np.uint8,
            tile=(tile, tile),
            compression="zlib",
            photometric="minisblack",
        )
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(path)


class _BandWriter:
    """``_write_tiff`` in a thread, fed one band at a time: the quarters'
    masks are written side by side from one pass, and zlib runs off the
    GIL."""

    def __init__(self, path: Path, width: int, height: int, tile: int) -> None:
        # A band is 200 MB at full size, and there is a writer per quarter.
        self._queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=1)
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run, args=(path, width, height, tile), daemon=True
        )
        self._thread.start()

    def _run(self, path: Path, width: int, height: int, tile: int) -> None:
        def bands() -> Iterator[np.ndarray]:
            while (rows := self._queue.get()) is not None:
                yield rows

        try:
            _write_tiff(path, bands(), width, height, tile)
        except BaseException as error:
            self._error = error

    def put(self, rows: np.ndarray | None) -> None:
        """Queue a band; ``None`` ends the file, cut off if bands are missing."""
        while True:
            if self._error is not None:
                raise self._error
            if not self._thread.is_alive():
                return
            try:
                self._queue.put(rows, timeout=1)
                return
            except queue.Full:
                continue

    def close(self) -> None:
        self.put(None)
        self._thread.join()
        if self._error is not None:
            raise self._error


def _shoreline_water(
    sea: _Features,
    land: _Features,
    ground: _Elevation,
    covered: _WaterBodies,
    width: int,
    height: int,
    band_rows: int,
    opening: int,
) -> list[np.ndarray]:
    """The GSHHG ocean that counts, per band of output rows, as flat indices
    into the band.

    Each band is labelled on its own; labels that touch across a band edge
    or the antimeridian are joined into pieces afterwards.
    """
    halo = 2 * opening
    eight = np.ones((3, 3), bool)
    pixels: list[np.ndarray] = []
    labels: list[np.ndarray] = []
    lows: list[np.ndarray] = []
    joins: list[np.ndarray] = []
    labelled = 0
    # The last row of the band above, as labels of the whole run.
    above = np.zeros(width, np.int64)
    started = time.monotonic()
    count = -(-height // band_rows)
    for band in range(count):
        top, bottom = band * band_rows, min((band + 1) * band_rows, height)
        lo, hi = max(top - halo, 0), min(bottom + halo, height)
        found = 0
        if covered.top < hi and lo < covered.bottom:
            beyond = _draw(land, band, width, height, lo, hi - lo) == 0
            beyond &= _draw(sea, band, width, height, lo, hi - lo) < 128
            beyond[: max(covered.top - lo, 0)] = False
            beyond[max(covered.bottom - lo, 0) :] = False
            beyond = _open(beyond, opening)[top - lo : bottom - lo]
            if beyond.any():
                piece, found = ndimage.label(beyond, eight, output=np.int32)
        if not found:
            pixels.append(np.zeros(0, np.int32))
            labels.append(np.zeros(0, np.int64))
            lows.append(np.zeros(0, bool))
            above = np.zeros(width, np.int64)
            continue

        where = np.flatnonzero(piece)
        pixels.append(where.astype(np.int32))
        labels.append(_shifted(piece.ravel()[where], labelled))
        low = ground.at_most(SHORELINE_MAX_ELEVATION, width, height, top, beyond)
        lows.append(low.ravel()[where])
        first, west, east = (
            _shifted(piece[0], labelled),
            _shifted(piece[:, 0], labelled),
            _shifted(piece[:, -1], labelled),
        )
        joins.extend(_touching(above, first))
        joins.extend(_touching(east, west))
        above = _shifted(piece[-1], labelled)
        labelled += found
        del piece, beyond, low
        if (band + 1) % 100 == 0 or band + 1 == count:
            log.info(
                "GSHHG pieces: band %d of %d, %d labels, %.0f s",
                band + 1,
                count,
                labelled,
                time.monotonic() - started,
            )
    pairs = np.concatenate([np.zeros((2, 0), np.int64), *joins], axis=1)
    graph = coo_matrix(
        (np.ones(pairs.shape[1], np.int8), (pairs[0], pairs[1])),
        shape=(labelled + 1, labelled + 1),
    )
    pieces, whole = connected_components(graph, directed=False)
    every = whole[np.concatenate(labels)]
    size = np.bincount(every, minlength=pieces)
    low_size = np.bincount(every, weights=np.concatenate(lows), minlength=pieces)
    keep = (2 * low_size >= size) & (size > 0)
    kept = [
        where[keep[whole[label]]] for where, label in zip(pixels, labels, strict=True)
    ]
    log.info(
        "GSHHG: %d of %d pieces lie low, %d px",
        int(keep.sum()),
        int((size > 0).sum()),
        sum(len(band) for band in kept),
    )
    return kept


def _shifted(local: np.ndarray, by: int) -> np.ndarray:
    """A band's labels as labels of the whole run; 0 stays 0."""
    return np.where(local > 0, local.astype(np.int64) + by, 0)


def _touching(left: np.ndarray, right: np.ndarray) -> list[np.ndarray]:
    """The pairs of labels that touch across an edge, 8-connected: ``left``
    and ``right`` are the pixels on each side of it, in order."""
    pairs = [
        np.stack(
            (
                left[max(-shift, 0) : len(left) - max(shift, 0)],
                right[max(shift, 0) : len(right) - max(-shift, 0)],
            )
        )
        for shift in (-1, 0, 1)
    ]
    return [pair[:, (pair > 0).all(axis=0)] for pair in pairs]


def render_water_masks(
    *,
    ocean: Path,
    shorelines: Path,
    elevation: Path,
    months: Mapping[str, Sequence[Path]],
    masks: Mapping[str, Path],
    tier_path: Path,
    band_rows: int = BAND_ROWS,
    tier_reduction: int = TIER_REDUCTION,
    opening: int = SHORELINE_OPENING,
) -> None:
    """Rasterise the coastline polygons in ``ocean``, the GSHHG level-1
    land in ``shorelines`` (checked against the ETOPO tiles in
    ``elevation``) and the Water Bodies of each quarter's ``months`` into
    the quarter's file in ``masks``, and their mean into the tier mask."""
    water = {
        path: _WaterBodies(path)
        for path in sorted({path for paths in months.values() for path in paths})
    }
    widths = {month.width for month in water.values()}
    if len(widths) != 1:
        raise ValueError(f"Water Bodies on different grids: {sorted(widths)}")
    width = widths.pop()
    height = width // 2
    covered = next(iter(water.values()))
    log.info(
        "Rasterising %d water masks at %d×%d, the coastlines %d× supersampled",
        len(masks),
        width,
        height,
        SUPERSAMPLE,
    )
    # The opening reads this many rows on each side of a band.
    halo = 2 * opening
    sea = _polygons(ocean, height, band_rows, halo + 1)
    land = _polygons(shorelines, height, band_rows, halo + 1)
    shoreline = _shoreline_water(
        sea,
        land,
        _Elevation(elevation),
        covered,
        width,
        height,
        band_rows,
        opening,
    )
    tier = np.zeros((height // tier_reduction, width // tier_reduction), np.uint8)
    writers = {
        quarter: _BandWriter(path, width, height, band_rows)
        for quarter, path in masks.items()
    }
    count = -(-height // band_rows)
    started = time.monotonic()
    try:
        for band in range(count):
            top, bottom = band * band_rows, min((band + 1) * band_rows, height)
            shared = _draw(sea, band, width, height, top, bottom - top, SUPERSAMPLE)
            flat = shared.ravel()
            # Drawn supersampled, OSM's coast texels stay as they are.
            kept = shoreline[band]
            flat[kept[flat[kept] < 128]] = 255
            shoreline[band] = kept[:0]
            bits = {path: month.bits(top, bottom) for path, month in water.items()}
            # Months are counted only in the bytes where any saw water: few.
            lasting = np.bitwise_or.reduce(list(bits.values()))
            held = np.flatnonzero(lasting)
            seen = np.zeros(len(held) * 8, np.uint8)
            for packed in bits.values():
                seen += np.unpackbits(packed.ravel()[held])
            lasting.ravel()[held] = np.packbits(2 * seen >= len(bits))
            summed = np.zeros((bottom - top, width), np.uint16)
            for quarter, writer in writers.items():
                rows = np.unpackbits(lasting, axis=1, count=width)
                rows *= 255
                own = [bits[path] for path in months[quarter]]
                held = np.flatnonzero(np.bitwise_or.reduce(own))
                seen = np.zeros(len(held) * 8, np.uint16)
                for packed in own:
                    seen += np.unpackbits(packed.ravel()[held])
                texels = (held[:, None] * 8 + np.arange(8)).ravel()
                share = (seen * 255 + len(own) // 2) // len(own)
                flat = rows.reshape(-1)
                flat[texels] = np.maximum(flat[texels], share)
                np.maximum(rows, shared, out=rows)
                summed += rows
                writer.put(rows)
            tier[top // tier_reduction : bottom // tier_reduction] = _reduce(
                summed, tier_reduction, len(writers)
            )
            if (band + 1) % 50 == 0 or band + 1 == count:
                log.info(
                    "water masks: band %d of %d, %.0f s",
                    band + 1,
                    count,
                    time.monotonic() - started,
                )
        for writer in writers.values():
            writer.close()
    except BaseException:
        # Cut short, each writer fails and removes its partial file.
        for writer in writers.values():
            with contextlib.suppress(Exception):
                writer.close()
        raise

    partial = tier_path.with_name(f".{tier_path.name}")
    Image.fromarray(tier).save(partial, format="PNG")
    partial.replace(tier_path)
    log.info(
        "Wrote %d water masks (%d×%d) and %s in %.0f s",
        len(masks),
        width,
        height,
        tier_path.name,
        time.monotonic() - started,
    )
