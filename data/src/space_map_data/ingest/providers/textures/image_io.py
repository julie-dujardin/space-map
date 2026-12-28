"""Adapters for raw input images (PIL, tifffile, bathymetry → ocean mask)."""

import logging
import math
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import h5py
import numpy as np
import tifffile
from astropy.io import fits
from PIL import Image, ImageColor
from scipy.spatial import KDTree

from . import config
from .alignment import align_cylindrical, cell_points, sphere_points
from .encoding import linear_to_srgb, resize
from .harmonics import gravity_anomaly, magnetic_field
from .leisa import band_depth

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None

NODATA_THRESHOLD = -1e31  # GDAL nodata for float TIFFs is -1e+32

# Native height unit → kilometres. USGS planetary DEMs are metres; the SVS
# LOLA float map is already km; the SVS uint variant is half-metres.
_HEIGHT_UNIT_KM = {"m": 1e-3, "km": 1.0, "half_m": 5e-4}

# Output rows per streaming band in _box_average — caps the
# per-band working set (~650 MiB float32 at ds=6 on a 100k-wide DEM).
_AVERAGE_BAND_OUT_ROWS = 256

# Bump when a map of values or of a band of latitude is drawn in another way, so
# that every such map is drawn again.
RECIPE = 1
# The same, for the height maps that mark the ground with no height.
NULL_RECIPE = 1

# Rows of a raster of values that are coloured at a time.
_VALUE_BAND_ROWS = 1024

# Neighbour-interpolation passes over nodata; each closes one pixel from either
# side, so 4 repairs slivers up to 8 px wide.
GAP_REPAIR_PASSES = 4

# Decoded bytes a chunked TIFF keeps for the reads beside the last one.
_CHUNK_CACHE_BYTES = 256 << 20


def _has_alpha(img: Image.Image) -> bool:
    return "A" in img.getbands() or "transparency" in img.info


def fill_nodata(pixels: np.ndarray, nodata: int | None) -> np.ndarray:
    """``pixels``, with their bands last, and those with no band over ``nodata``
    in the grey of unmapped ground."""
    if nodata is None:
        return pixels
    blank = (pixels <= nodata).all(-1, keepdims=True)
    return np.where(blank, np.uint8(config.NO_DATA_RGB[0]), pixels)


def _open_large_tiff(path: Path, nodata: int | None = None) -> Image.Image | None:
    """A plain 8-bit TIFF, of colour or one grey band, at least twice as wide
    as the widest tier, box-averaged to just above it. None for any other
    file. PIL would hold the whole image, at up to 4 bytes a pixel."""
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
        factor = page.imagewidth // config.WEBP_MAX
        planar = page.axes == "SYX" and page.shape[0] == 3
        chunky = page.axes == "YXS" and page.shape[2] == 3
        # Not a palette, and not a scan where white is zero.
        grey = page.axes == "YX" and page.photometric == tifffile.PHOTOMETRIC.MINISBLACK
        if factor < 2 or page.dtype != np.uint8 or not (planar or chunky or grey):
            return None
        samples = memmap_page(path, page)
    if samples is None:
        return None
    if planar:
        samples = np.moveaxis(samples, 0, -1)
    if grey:
        samples = samples[..., None]
    bands = samples.shape[2]
    rows, columns = samples.shape[0] // factor, samples.shape[1] // factor
    log.info("%s: averaging %d px blocks to %d px", path.name, factor, columns)
    out = np.empty((rows, columns, bands), np.uint8)
    for top in range(0, rows, _AVERAGE_BAND_OUT_ROWS):
        band = out[top : top + _AVERAGE_BAND_OUT_ROWS]
        raw = samples[top * factor : (top + len(band)) * factor, : columns * factor]
        blocks = fill_nodata(raw, nodata).reshape(
            len(band), factor, columns, factor, bands
        )
        band[:] = np.rint(blocks.mean(axis=(1, 3), dtype=np.float32))
    if grey:
        return Image.fromarray(out[..., 0]).convert("RGB")
    return Image.fromarray(out)


def open_image(
    path: Path, keep_alpha: bool = False, nodata: int | None = None
) -> Image.Image:
    """Open an image as RGB, or as RGBA when ``keep_alpha`` and the source has one.
    ``nodata`` is the highest level of no data, in a TIFF wide enough to average.

    Cloud overlays carry their coverage mask in alpha, so flattening them to
    RGB renders the whole planet under an opaque sheet.
    """
    if path.suffix.lower() in (".tif", ".tiff") and (
        large := _open_large_tiff(path, nodata)
    ):
        return large
    if nodata is not None:
        raise ValueError(f"{path.name}: `nodata` is for a wide plain TIFF")
    try:
        img = Image.open(path)
    except Exception:
        log.debug(
            "PIL could not open %s, falling back to tifffile", path.name, exc_info=True
        )
    else:
        target = "RGBA" if keep_alpha and _has_alpha(img) else "RGB"
        if img.mode != target:
            log.info("converting %s from %s to %s", path.name, img.mode, target)
            img = img.convert(target)
        return img

    arr = tifffile.imread(str(path))
    if arr.dtype.kind != "f":
        raise ValueError(f"tifffile loaded {path.name} as {arr.dtype}, expected float")

    # Promote single-channel (H, W) so the channel-aware logic below works.
    if arr.ndim == 2:
        arr = arr[..., None]

    nodata_mask = arr < NODATA_THRESHOLD
    arr = np.clip(arr, 0.0, None)
    arr[nodata_mask] = 0.0
    arr = arr.astype(np.float32)

    # Joint stretch: single (lo, hi) across all channels preserves color ratios
    valid_mask = ~nodata_mask.any(axis=-1)
    valid_px = arr[valid_mask]
    lo = np.percentile(valid_px, 2) if valid_px.size else 0.0
    hi = np.percentile(valid_px, 98) if valid_px.size else 1.0
    arr = np.clip((arr - lo) / max(hi - lo, 1e-6), 0.0, 1.0)

    arr = linear_to_srgb(arr)

    arr = (arr * 255.0).astype(np.uint8)
    if arr.shape[-1] == 1:
        log.info("broadcasting single-channel %s to RGB", path.name)
        arr = np.repeat(arr, 3, axis=-1)
    if arr.ndim != 3 or arr.shape[-1] != 3:
        raise ValueError(
            f"{path.name}: expected an (H, W, 3) RGB array but got shape {arr.shape}."
        )
    return Image.fromarray(arr, mode="RGB")


def raster_size(path: Path, layout: dict | None = None) -> list[int]:
    """Width and height of a raster as it is stored. ``layout`` is the `values`
    of its manifest entry."""
    if layout is not None and "shape" in layout:
        rows, columns = layout["shape"]
        return [columns, rows]
    if path.suffix.lower() in (".tif", ".tiff"):
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
            return [page.imagewidth, page.imagelength]
    with Image.open(path) as img:
        return list(img.size)


def mean_column(west: np.ndarray, east: np.ndarray) -> np.ndarray:
    """Rounded mean of two 8-bit columns, for a column with no data between
    them."""
    return ((west.astype(np.uint16) + east + 1) >> 1).astype(np.uint8)


def mend_column(img: Image.Image, column: int) -> Image.Image:
    """``img`` with ``column`` as the mean of its neighbours. They wrap around
    the globe, as a dead edge column sits on the ±180° seam."""
    pixels = np.array(img)
    width = pixels.shape[1]
    pixels[:, column] = mean_column(
        pixels[:, (column - 1) % width], pixels[:, (column + 1) % width]
    )
    return Image.fromarray(pixels)


def _gdal_scale_offset(page: tifffile.TiffPage) -> tuple[float, float]:
    """GDAL raw→native (scale, offset) from GDAL_METADATA; identity if absent."""
    tag = page.tags.get("GDAL_METADATA")
    scale, offset = 1.0, 0.0
    if tag and isinstance(tag.value, str):
        if m := re.search(r'role="scale">\s*([-\d.eE+]+)', tag.value):
            scale = float(m.group(1))
        if m := re.search(r'role="offset">\s*([-\d.eE+]+)', tag.value):
            offset = float(m.group(1))
    return scale, offset


def _gdal_nodata(page: tifffile.TiffPage) -> float | None:
    tag = page.tags.get("GDAL_NODATA")
    if tag and tag.value is not None:
        try:
            return float(tag.value)
        except TypeError, ValueError:
            return None
    return None


def _open_dataset(path: Path, name: str, shape: tuple[int, int]) -> np.ndarray:
    """A dataset of a netCDF-4 or HDF5 file."""
    with h5py.File(path) as file:
        dataset = file[name]
        if not isinstance(dataset, h5py.Dataset) or dataset.shape != shape:
            raise ValueError(f"{path.name}: `{name}` is not a dataset of {shape}")
        return np.asarray(dataset, np.float32)


def _open_facets(path: Path, column: str, shape: tuple[int, int]) -> np.ndarray:
    """A value for each facet of a shape model as a map of the globe from
    180° W: a cell takes the facet nearest to its centre."""
    table = fits.getdata(path, 1)
    # A k-d tree takes no big-endian samples.
    lats, lons, values = (
        np.asarray(table[name], np.float64)
        for name in ("LATITUDE", "LONGITUDE", column)
    )
    tree = KDTree(sphere_points(lats, lons))
    return values[tree.query(cell_points(shape))[1]]


def _mean_of_corners(nodes: np.ndarray) -> np.ndarray:
    """The cells of a grid with a value on each corner of them: the first and
    last row are the poles, and the first and last column the same meridian."""
    rows = (nodes[1:] + nodes[:-1]) / 2
    return (rows[:, 1:] + rows[:, :-1]) / 2


def _open_pds_grid(grid: list[list[Path]], shape: tuple[int, int]) -> np.ndarray:
    """Adjoining PDS3 images as one raster of ``shape``, with equal shares of
    its columns. An image can go on for a column past its share."""
    share = shape[1] // len(grid[0])
    joined = np.vstack(
        [np.hstack([open_pds_image(p)[:, :share] for p in row]) for row in grid]
    )
    if joined.shape != shape:
        raise ValueError(f"{grid[0][0].name}: the grid is {joined.shape}, not {shape}")
    return joined


def _open_values(
    path: Path, layout: dict | None, grid: list[list[Path]] | None = None
) -> tuple[np.ndarray, float, float, float | None]:
    """The samples of a raster of values, with their scale, offset and value
    for no data. ``layout`` is the `values` of its manifest entry, with a
    `shape` for a file that does not say how it is stored, and ``grid`` its files
    if it has more than one."""
    if layout is not None and "shape" in layout:
        rows, columns = layout["shape"]
        scale, nodata = layout.get("scale", 1.0), layout.get("nodata")
        if "column" in layout:
            with path.open() as lines:
                cells = np.loadtxt(
                    (line.replace(",", " ") for line in lines),
                    np.float32,
                    usecols=layout["column"],
                )
            samples = cells.reshape(rows, columns)
        elif "harmonics" in layout:
            samples = magnetic_field(path, (rows, columns), **layout["harmonics"])
        elif "gravity" in layout:
            samples = gravity_anomaly(path, (rows, columns), **layout["gravity"])
        elif "dataset" in layout:
            samples = _open_dataset(path, layout["dataset"], (rows, columns))
        elif "sum_of" in layout:
            samples = np.sum(
                [
                    _open_dataset(path, name, (rows, columns))
                    for name in layout["sum_of"]
                ],
                axis=0,
            )
        elif "facets" in layout:
            samples = _open_facets(path, layout["facets"], (rows, columns))
        elif "band_depth" in layout:
            samples = band_depth(grid or [], (rows, columns), **layout["band_depth"])
        elif "label" in layout:
            samples = _open_pds_grid(grid or [[path]], (rows, columns))
        else:
            samples = np.memmap(
                path,
                dtype=layout["sample"],
                mode="r",
                offset=layout.get("header_bytes", 0),
                shape=(rows, columns),
            )
        if "dataset" in layout or layout.get("corners"):
            samples = _mean_of_corners(samples)
        if "max" in layout:
            samples = np.where(samples > layout["max"], np.nan, samples)
        if layout.get("south_first"):
            samples = samples[::-1]
        return samples, scale, 0.0, nodata
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
        samples = memmap_page(path, page)
        if samples is None:
            samples = page.asarray()
        scale, offset = _gdal_scale_offset(page)
        factor = (layout or {}).get("scale", 1.0)
        return samples, scale * factor, offset * factor, _gdal_nodata(page)


def place_on_globe(img: Image.Image, lat_range: list[float]) -> Image.Image:
    """An RGB equirectangular map of a band of latitude as a map of the whole
    globe, grey outside ``lat_range``."""
    south, north = lat_range
    source = np.asarray(img)
    height = img.width // 2
    first, last = (round((90 - lat) / 180 * height) for lat in (north, south))
    lats = np.clip(90 - np.arange(first, last + 1) * 180 / height, south, north)
    edges = (north - lats) / (north - south) * len(source)
    out = np.full((height, img.width, 3), config.NO_DATA_RGB, np.uint8)
    for row, (top, bottom) in enumerate(pairwise(edges), first):
        rows = np.arange(int(top), min(math.ceil(bottom), len(source)))
        share = np.minimum(rows + 1, bottom) - np.maximum(rows, top)
        out[row] = np.rint(np.average(source[rows], axis=0, weights=share))
    return Image.fromarray(out)


def _enlarge(values: np.ndarray, width: int) -> np.ndarray:
    """``values`` resampled smoothly to ``width``, with gaps as NaN that keep
    their size. The columns wrap around the globe."""
    rows, columns = values.shape
    pad = 4

    def resized(cells: np.ndarray) -> np.ndarray:
        wrapped = Image.fromarray(np.pad(cells, ((0, 0), (pad, pad)), "wrap"))
        return np.asarray(
            wrapped.resize(
                (width, round(rows * width / columns)),
                Image.Resampling.BICUBIC,
                box=(pad, 0, pad + columns, rows),
            )
        )

    known = np.isfinite(values)
    if known.all():
        return resized(values)
    share = resized(known.astype(np.float32))
    filled = resized(np.where(known, values, 0).astype(np.float32))
    return filled / np.where(share < 0.5, np.nan, share)


def scale_stops(scale: dict, layout: dict | None = None) -> list[list]:
    """The `stops` of a layer's scale, ascending. The colours of a scale with
    `ends` are spread evenly between the values that ``layout`` gives its two
    ends, else over the 256 levels of an 8-bit raster."""
    if "stops" in scale:
        return scale["stops"]
    first, last = (layout or {}).get("ends", (0, 255))
    colours = scale["colours"]
    steps = len(colours) - 1
    return sorted(
        [first + (last - first) * i / steps, c] for i, c in enumerate(colours)
    )


def colour_ramp(
    scale: dict, layout: dict | None = None
) -> Callable[[np.ndarray], np.ndarray]:
    """What gives values their RGB on a layer's ``scale``, and the grey of
    unmapped ground where they are NaN. ``layout`` is the `values` of its
    manifest entry."""
    stops = scale_stops(scale, layout)
    at = np.array([value for value, _ in stops], float)
    if log_scale := scale.get("log"):
        at = np.log(at)
    ramp = np.array([ImageColor.getrgb(colour) for _, colour in stops])

    def paint(values: np.ndarray) -> np.ndarray:
        out = np.full((*values.shape, 3), config.NO_DATA_RGB, np.uint8)
        known = np.isfinite(values)
        held = values[known]
        if log_scale:
            held = np.log(np.maximum(held, stops[0][0]))
        for channel in range(3):
            out[..., channel][known] = np.rint(np.interp(held, at, ramp[:, channel]))
        return out

    return paint


def open_value_raster(path: Path, layout: dict | None) -> HeightRaster:
    """A raster of values mapped in place, to be read in parts. ``layout`` is
    the `values` of its manifest entry."""
    samples, scale, offset, nodata = _open_values(path, layout)
    if not isinstance(samples, np.memmap):
        raise ValueError(  # noqa: TRY004  # the file is wrong, not an argument
            f"{path.name}: a map of values with a pyramid is stored as plain "
            "samples, such as an uncompressed TIFF"
        )
    return HeightRaster(samples, scale, offset, unit_km=1.0, nodata=nodata)


def colour_values(
    path: Path,
    scale: dict,
    layout: dict | None = None,
    lat_range: list[float] | None = None,
    dead_columns: list[list[int]] | None = None,
    grid: list[list[Path]] | None = None,
    masks: list[Path] | None = None,
) -> Image.Image:
    """A single-band raster of values as RGB over the whole globe, coloured
    with a layer's ``scale``. ``grid`` has its files if it has more than one.
    Its ``dead_columns`` take the values around them. Ground with no value in one
    of the ``masks``, rasters of the same size, has none here.
    Gaps are grey, and so are the `blank_lats` of ``layout`` and the ground
    outside ``lat_range``. A raster larger or smaller than the tiers is resampled
    before it is coloured, so that values are averaged and not colours."""
    samples, factor, offset, nodata = _open_values(path, layout, grid)
    values, _ = _box_average(
        samples, path.name, scale=factor, offset=offset, nodata=nodata
    )
    for mask in masks or []:
        other, _, _, blank = _open_values(mask, None)
        if other.shape != samples.shape:
            raise ValueError(
                f"{mask.name}: a mask of {other.shape}, but the map is {samples.shape}"
            )
        there, _ = _box_average(other, mask.name, scale=1, offset=0, nodata=blank)
        values[~np.isfinite(there)] = np.nan
    gaps = ~np.isfinite(values)
    block = samples.shape[1] // values.shape[1]
    for first, last in dead_columns or []:
        count = (last - first) % samples.shape[1] + 1
        dead = (first + np.arange(count)) % samples.shape[1] // block
        values[:, dead[dead < values.shape[1]]] = np.nan
    if dead_columns:
        repair_thin_gaps(values, np.isfinite(values))
        values[gaps] = np.nan
    south, north = lat_range or (-90, 90)
    lats = north - (np.arange(len(values)) + 0.5) * (north - south) / len(values)
    for bottom, top in (layout or {}).get("blank_lats", []):
        values[(lats > bottom) & (lats < top)] = np.nan
    if values.shape[1] < config.EXPORT_SIZES[0]:
        values = _enlarge(values, config.EXPORT_SIZES[0])
    rows, columns = values.shape
    height = round(rows * 180 / (north - south))
    first = round((90 - north) / 180 * height)
    paint = colour_ramp(scale, layout)
    out = np.full((height, columns, 3), config.NO_DATA_RGB, np.uint8)
    for top in range(0, rows, _VALUE_BAND_ROWS):
        band = values[top : top + _VALUE_BAND_ROWS]
        out[first + top : first + top + len(band)] = paint(band)
    return Image.fromarray(out)


# PDS3/ISIS2 CORE_ITEM_TYPE → numpy dtype (big/little-endian IEEE reals). ISIS
# special pixels (nulls, saturations) live near -3.4e38 and fall to the shared
# NODATA_THRESHOLD guard, so no explicit nodata is needed.
_ISIS_REAL_DTYPE = {
    ("SUN_REAL", 4): ">f4",
    ("MSB_IEEE_REAL", 4): ">f4",
    ("IEEE_REAL", 4): ">f4",
    ("PC_REAL", 4): "<f4",
    ("LSB_IEEE_REAL", 4): "<f4",
}


def _isis_label_value(label: str, key: str) -> str | None:
    m = re.search(rf"^\s*{re.escape(key)}\s*=\s*(.+?)\s*$", label, re.MULTILINE)
    return m.group(1) if m else None


def _open_isis_cube(src: Path) -> tuple[np.ndarray, float, float, float | None]:
    """Memory-map a single-band ISIS2/PDS3 QUBE cube as a 2-D height array.

    Reads the ASCII PVL label to locate the raw core (``^QUBE`` record,
    ``RECORD_BYTES``), its dtype (``CORE_ITEM_TYPE``/``CORE_ITEM_BYTES``), and
    the raw→native ``CORE_BASE``/``CORE_MULTIPLIER``. Returns (memmap, scale,
    offset, nodata=None) mirroring the GeoTIFF path.
    """
    with src.open("rb") as fh:
        label = fh.read(1 << 16).decode("latin-1", "replace")

    def need(key: str) -> str:
        val = _isis_label_value(label, key)
        if val is None:
            raise ValueError(f"{src.name}: missing ISIS label key {key}")
        return val

    record_bytes = int(need("RECORD_BYTES"))
    qube_record = int(need("^QUBE"))
    item_type = need("CORE_ITEM_TYPE").strip().strip('"')
    item_bytes = int(need("CORE_ITEM_BYTES"))
    samples, lines, bands = (
        int(x) for x in re.findall(r"-?\d+", need("CORE_ITEMS"))[:3]
    )
    if bands != 1:
        raise ValueError(f"{src.name}: expected 1-band cube, got {bands}")
    dtype = _ISIS_REAL_DTYPE.get((item_type, item_bytes))
    if dtype is None:
        raise ValueError(f"{src.name}: unsupported CORE_ITEM_TYPE {item_type!r}")

    base = float(_isis_label_value(label, "CORE_BASE") or 0.0)
    multiplier = float(_isis_label_value(label, "CORE_MULTIPLIER") or 1.0)
    offset_bytes = (qube_record - 1) * record_bytes
    mm = np.memmap(
        src, dtype=dtype, mode="r", offset=offset_bytes, shape=(lines, samples)
    )
    return mm, multiplier, base, None


# PDS3 SAMPLE_TYPE and SAMPLE_BITS → numpy dtype.
_PDS_SAMPLE_DTYPE = {
    ("PC_REAL", 32): "<f4",
    ("IEEE_REAL", 32): ">f4",
    ("LSB_INTEGER", 16): "<i2",
    ("MSB_INTEGER", 16): ">i2",
    ("LSB_UNSIGNED_INTEGER", 16): "<u2",
    ("MSB_UNSIGNED_INTEGER", 16): ">u2",
    ("UNSIGNED_INTEGER", 8): "u1",
    ("MSB_UNSIGNED_INTEGER", 8): "u1",
    ("LSB_UNSIGNED_INTEGER", 8): "u1",
}


def read_pds_label(src: Path) -> dict[str, str]:
    """``KEY = value`` pairs of a PDS3 attached label, units stripped."""
    with src.open("rb") as fh:
        text = fh.read(1 << 16).decode("latin-1", "replace")
    label: dict[str, str] = {}
    for line in text.split("END\r\n")[0].splitlines():
        key, sep, value = line.partition("=")
        if sep:
            label.setdefault(
                key.strip(), re.sub(r"<[^>]*>", "", value).strip().strip('"')
            )
    return label


def open_pds_image(src: Path) -> np.ndarray:
    """Memory-map the samples of a single-band PDS3 image with an attached
    label, such as the LROC mosaic tiles."""
    label = read_pds_label(src)
    try:
        key = (label["SAMPLE_TYPE"], int(label["SAMPLE_BITS"]))
        offset = (int(label["^IMAGE"]) - 1) * int(label["RECORD_BYTES"])
        shape = (int(label["LINES"]), int(label["LINE_SAMPLES"]))
    except KeyError as e:
        raise ValueError(f"{src.name}: PDS label lacks {e}") from None
    if key not in _PDS_SAMPLE_DTYPE:
        raise ValueError(f"{src.name}: unsupported PDS sample type {key}")
    return np.memmap(
        src, dtype=_PDS_SAMPLE_DTYPE[key], mode="r", offset=offset, shape=shape
    )


def memmap_page(src: Path, page: tifffile.TiffPage) -> np.ndarray | None:
    """The page's samples mapped in place, or None when the file does not
    store them as one plain block.

    tifffile's own memmap refuses data at an odd byte offset and copies it to
    a temporary file instead, which a 20 GB DEM cannot afford.
    """
    if not page.is_final or page.dtype is None:
        return None
    return np.memmap(
        src,
        dtype=page.dtype.newbyteorder(page.parent.byteorder),
        mode="r",
        offset=page.dataoffsets[0],
        shape=page.shape,
    )


def _stored_as_grey(page: tifffile.TiffPage) -> bool:
    """Whether a page's samples are brightness as stored: black at zero, or
    a palette that is the same grey ramp."""
    if page.photometric == tifffile.PHOTOMETRIC.MINISBLACK:
        return True
    table = page.colormap
    if page.photometric != tifffile.PHOTOMETRIC.PALETTE or table is None:
        return False
    # 16-bit entries, the grey in the high byte.
    return bool(np.array_equal(table >> 8, np.broadcast_to(np.arange(256), (3, 256))))


def _stored_as_rgb(page: tifffile.TiffPage) -> bool:
    """Whether a page holds 8-bit colour, the three samples of a pixel side by
    side."""
    return (
        page.photometric == tifffile.PHOTOMETRIC.RGB
        and page.samplesperpixel == 3
        and page.planarconfig == tifffile.PLANARCONFIG.CONTIG
        and page.dtype == np.uint8
    )


class ChunkedTiff:
    """A TIFF stored as compressed tiles or strips, read by window like an
    array: one band, or 8-bit colour as (H, W, 3).

    Such a file can be tens of gigapixels: it cannot be mapped in place like
    plain samples, nor decoded whole. A read decodes the chunks under it, and
    the last ones stay decoded for the reads beside it.

    The samples are given as they are stored, so one band must be a grey
    scale that starts at black.
    """

    def __init__(self, src: Path) -> None:
        self._tif = tifffile.TiffFile(str(src))
        self._fd = os.open(src, os.O_RDONLY)
        page = self._tif.pages[0]
        assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
        colour = _stored_as_rgb(page)
        if page.dtype is None or not (colour or _stored_as_grey(page)):
            raise ValueError(
                f"{src.name}: samples are not a grey scale from black or 8-bit RGB"
            )
        self._page = page
        self._bands: tuple[int, ...] = (3,) if colour else ()
        self.shape: tuple[int, ...] = (page.shape[0], page.shape[1], *self._bands)
        self.dtype: np.dtype = page.dtype
        self._chunk_rows, self._chunk_columns = page.chunks[:2]
        self._across = page.chunked[1]
        # What a chunk the writer left out reads as: black, or for heights
        # their value for no data.
        self.blank: float = 0
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._held = 0
        self._lock = threading.Lock()

    def __del__(self) -> None:
        os.close(self._fd)
        self._tif.close()

    def _chunk(self, index: int) -> np.ndarray:
        with self._lock:
            chunk = self._cache.get(index)
            if chunk is not None:
                self._cache.move_to_end(index)
                return chunk
        count = self._page.databytecounts[index]
        if count:
            data = os.pread(self._fd, count, self._page.dataoffsets[index])
            # A JPEG chunk can keep its tables in a tag of the page.
            decoded = self._page.decode(data, index, jpegtables=self._page.jpegtables)[
                0
            ]
            assert decoded is not None
            chunk = decoded.reshape(decoded.shape[1], decoded.shape[2], *self._bands)
        else:
            # A chunk the writer left out holds no data.
            chunk = np.full(
                (self._chunk_rows, self._chunk_columns, *self._bands),
                self.blank,
                self.dtype,
            )
        with self._lock:
            # Two reads can decode one chunk at the same time: it counts once.
            if index not in self._cache:
                self._cache[index] = chunk
                self._held += chunk.nbytes
                while self._held > _CHUNK_CACHE_BYTES and len(self._cache) > 1:
                    self._held -= self._cache.popitem(last=False)[1].nbytes
        return chunk

    def __getitem__(self, key: tuple[slice, slice]) -> np.ndarray:
        y0, y1, _ = key[0].indices(self.shape[0])
        x0, x1, _ = key[1].indices(self.shape[1])
        out = np.empty(
            (max(y1 - y0, 0), max(x1 - x0, 0), *self._bands), dtype=self.dtype
        )
        rows, columns = self._chunk_rows, self._chunk_columns
        for cy in range(y0 // rows, -(-y1 // rows)):
            for cx in range(x0 // columns, -(-x1 // columns)):
                chunk = self._chunk(cy * self._across + cx)
                top, left = max(y0, cy * rows), max(x0, cx * columns)
                bottom = min(y1, cy * rows + chunk.shape[0])
                right = min(x1, cx * columns + chunk.shape[1])
                out[top - y0 : bottom - y0, left - x0 : right - x0] = chunk[
                    top - cy * rows : bottom - cy * rows,
                    left - cx * columns : right - cx * columns,
                ]
        return out


@dataclass(frozen=True)
class HeightRaster:
    """A height grid and how its raw samples map to kilometres:
    ``km = (raw·scale + offset)·unit_km``."""

    samples: np.ndarray | ChunkedTiff
    scale: float
    offset: float
    unit_km: float
    nodata: float | None


def open_height_raster(
    src: Path,
    *,
    unit: str = "m",
    scale: float | None = None,
    offset: float | None = None,
    nodata: float | None = None,
    chunked: bool = False,
) -> HeightRaster:
    """Open a DEM without reading it: a GeoTIFF (GDAL tags) or a single-band
    ISIS2/PDS3 cube, memory-mapped when the file is stored contiguously.

    scale, offset and nodata default to the file's own tags, overridable per
    manifest entry. ``chunked`` reads a compressed GeoTIFF by window: whole,
    a site DTM is gigabytes.
    """
    if unit not in _HEIGHT_UNIT_KM:
        raise ValueError(f"{src.name}: unknown height_unit {unit!r}")
    unit_km = _HEIGHT_UNIT_KM[unit]

    if src.suffix.lower() in (".cub", ".cube"):
        mm, f_scale, f_offset, f_nodata = _open_isis_cube(src)
    else:
        with tifffile.TiffFile(str(src)) as tif:
            page = tif.pages[0]
            assert isinstance(page, tifffile.TiffPage)  # page 0 is always full
            f_scale, f_offset = _gdal_scale_offset(page)
            f_nodata = _gdal_nodata(page)
            mm = ChunkedTiff(src) if chunked else memmap_page(src, page)
            if mm is None:
                # Only memmappable sources stream; the rest are small enough.
                log.info(
                    "%s not contiguous; full-loading instead of streaming", src.name
                )
                mm = page.asarray()
    return HeightRaster(
        samples=mm,
        scale=f_scale if scale is None else scale,
        offset=f_offset if offset is None else offset,
        unit_km=unit_km,
        nodata=f_nodata if nodata is None else nodata,
    )


def open_pds_height_raster(src: Path, *, unit: str = "m") -> HeightRaster:
    """Open a DEM stored as a single-band PDS3 image with an attached label,
    such as the LROC stereo DTMs. Its scale, offset and value for no data are
    those of the label."""
    if unit not in _HEIGHT_UNIT_KM:
        raise ValueError(f"{src.name}: unknown height_unit {unit!r}")
    label = read_pds_label(src)
    missing = label.get("MISSING_CONSTANT")
    return HeightRaster(
        samples=open_pds_image(src),
        scale=float(label.get("SCALING_FACTOR", 1.0)),
        offset=float(label.get("OFFSET", 0.0)),
        unit_km=_HEIGHT_UNIT_KM[unit],
        # A real is also written as its bits in hex, which states nothing new:
        # the special pixels of a real image are far below any height.
        nodata=float(missing) if missing and "#" not in missing else None,
    )


@dataclass(frozen=True)
class HeightMap:
    """A height map with ground that nobody measured.

    It holds [km · share, share] as float images, where share is the part of a
    pixel that has a height, so a smaller map averages measured ground only.
    """

    total: Image.Image
    share: Image.Image
    # The heights of grey 0 and 255.
    lo_km: float
    hi_km: float
    # Where the globe stands without a height.
    null_km: float

    @property
    def size(self) -> tuple[int, int]:
        return self.total.size

    def resized(self, max_dim: int) -> Image.Image:
        """The map at a tier's size: grey, with alpha 0 where there is no
        height."""
        km = measured_mean(
            *(np.asarray(resize(field, max_dim)) for field in (self.total, self.share))
        )
        known = np.isfinite(km)
        km = np.where(known, km, self.null_km)
        level = (km - self.lo_km) / max(self.hi_km - self.lo_km, 1e-6)
        grey = np.rint(np.clip(level, 0.0, 1.0) * 255.0).astype(np.uint8)
        return Image.fromarray(np.stack([grey, grey, grey, known * np.uint8(255)], -1))


def measured_mean(total: np.ndarray, share: np.ndarray) -> np.ndarray:
    """The mean of the measured part of each pixel, from [value · share] and
    share. NaN where less than half of the pixel has a value."""
    gaps = np.full(share.shape, np.nan, np.float32)
    return np.divide(total, share, out=gaps, where=share >= 0.5)


def open_displacement_source(
    src: Path,
    alignment: dict,
    *,
    unit: str = "m",
    scale: float | None = None,
    offset: float | None = None,
    nodata: float | None = None,
    null_km: float | None = None,
) -> tuple[Image.Image | HeightMap, float, float]:
    """DEM/height source → 8-bit grayscale map in the renderer's alignment +
    the km range it encodes.

    Value km is elevation for most DEMs, or absolute radius for those that
    store it (the renderer subtracts its sphere radius then). A source with
    gaps needs ``null_km``, the height the globe stands at there. Returns the
    map + the km at texel 0 and 255 so the renderer scales displacement to true
    relief.
    """
    raster = open_height_raster(
        src, unit=unit, scale=scale, offset=offset, nodata=nodata
    )
    assert isinstance(raster.samples, np.ndarray)  # not asked for in chunks
    return _bake_displacement(
        raster.samples,
        src.name,
        alignment,
        scale=raster.scale,
        offset=raster.offset,
        nodata=raster.nodata,
        unit_km=raster.unit_km,
        null_km=null_km,
    )


def _gap_front(known: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Coordinates of the unknown pixels that touch a known 4-neighbour.

    Longitude wraps (u=0 and u=1 are the same meridian); latitude clamps, since
    there is no row beyond a pole.
    """
    touching = np.roll(known, 1, axis=1)
    touching |= np.roll(known, -1, axis=1)
    touching[1:] |= known[:-1]
    touching[:-1] |= known[1:]
    touching &= ~known
    ys, xs = np.nonzero(touching)
    return ys, xs


def repair_thin_gaps(elev: np.ndarray, finite: np.ndarray) -> int:
    """Fill narrow nodata slivers from their neighbours in place; return px fixed.

    Only the advancing front is materialised as coordinates, so the extra
    working set stays proportional to gap perimeter, not gap area.
    """
    h, w = elev.shape
    known = finite.copy()
    repaired = 0
    for _ in range(GAP_REPAIR_PASSES):
        ys, xs = _gap_front(known)
        if ys.size == 0:
            break
        total = np.zeros(ys.size, dtype=np.float32)
        count = np.zeros(ys.size, dtype=np.float32)
        for yy, xx in (
            (np.maximum(ys - 1, 0), xs),
            (np.minimum(ys + 1, h - 1), xs),
            (ys, (xs - 1) % w),
            (ys, (xs + 1) % w),
        ):
            valid = known[yy, xx]
            total += np.where(valid, elev[yy, xx], 0.0)
            count += valid
        # Every read above sees the pre-pass `known`, so the whole front
        # advances at once and the result does not depend on visit order.
        elev[ys, xs] = (total / count).astype(elev.dtype)
        known[ys, xs] = True
        repaired += int(ys.size)
    return repaired


def _box_average(
    mm: np.ndarray,
    src_name: str,
    *,
    scale: float,
    offset: float,
    nodata: float | None,
    unit: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """The values ``(raw·scale + offset)·unit`` of a raster, box-averaged to
    just above the widest tier, and the share of each block that has data. A
    block with none is NaN.

    Read in row-bands so peak RAM stays near one band: the Mars blend is
    10.6 GiB int16 and a whole-image float64 expansion would need ~43 GiB.
    """
    if mm.ndim != 2:
        raise ValueError(f"{src_name}: expected one band but got shape {mm.shape}")
    src_h, src_w = mm.shape

    # ds=1 keeps full res but still streams band-wise.
    ds = max(1, max(src_w, src_h) // config.WEBP_MAX)
    out_w, out_h = src_w // ds, src_h // ds
    if ds > 1:
        log.info(
            "%s: streaming %dx%d → %dx%d (%dx box-average)",
            src_name,
            src_w,
            src_h,
            out_w,
            out_h,
            ds,
        )

    out = np.empty((out_h, out_w), dtype=np.float32)
    share = np.empty_like(out)
    crop_w = out_w * ds  # drop the ≤ds-1 ragged edge cols
    for oy0 in range(0, out_h, _AVERAGE_BAND_OUT_ROWS):
        oy1 = min(oy0 + _AVERAGE_BAND_OUT_ROWS, out_h)
        raw = np.asarray(mm[oy0 * ds : oy1 * ds, :crop_w]).astype(np.float32)
        valid = np.isfinite(raw) & (raw > NODATA_THRESHOLD)
        if nodata is not None:
            valid &= raw != nodata
        value = (raw * scale + offset) * unit
        value[~valid] = 0.0
        blocks = (oy1 - oy0, ds, out_w, ds)
        sums = value.reshape(blocks).sum(axis=(1, 3))
        counts = valid.reshape(blocks).sum(axis=(1, 3))
        out[oy0:oy1] = np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)
        share[oy0:oy1] = counts / ds**2
    return out, share


def _bake_displacement(
    mm: np.ndarray,
    src_name: str,
    alignment: dict,
    *,
    scale: float,
    offset: float,
    nodata: float | None,
    unit_km: float,
    null_km: float | None,
) -> tuple[Image.Image | HeightMap, float, float]:
    """A height array as an 8-bit map + its km range."""
    km, share = _box_average(
        mm, src_name, scale=scale, offset=offset, nodata=nodata, unit=unit_km
    )
    del mm

    known = np.isfinite(km)
    if not known.any():
        raise ValueError(f"{src_name}: no valid height samples")
    lo, hi = float(km[known].min()), float(km[known].max())
    if null_km is not None:
        fields = (np.where(known, km * share, 0), share)
        total, part = (
            align_cylindrical(Image.fromarray(field), **alignment) for field in fields
        )
        return HeightMap(total, part, lo, hi, null_km), lo, hi
    if not known.all():
        raise ValueError(
            f"{src_name}: {int((~known).sum())} px have no height, and the entry "
            "has no `null_km`"
        )
    norm = np.clip((km - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    grey = Image.fromarray((norm * 255.0).astype(np.uint8))
    return align_cylindrical(grey, **alignment).convert("RGB"), lo, hi


def open_specular_source(src: Path) -> Image.Image:
    """Load a specular/roughness mask as-is (grayscale → RGB).

    The source is already a mask where bright = specular — Earth's rendered
    water mask, Titan's hydrocarbon seas — so it feeds the renderer's
    roughness slot directly.
    """
    return Image.open(src).convert("L").convert("RGB")
