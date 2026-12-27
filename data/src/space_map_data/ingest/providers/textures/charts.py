"""Scanned sheets brought to the equirectangular grid of a map.

A chart entry gives, as manifest values, where its map is on the scan and which
projection it is drawn in. More ``sheets`` fill the ground that the entry's own
one leaves blank, and what no sheet shows is grey. With ``match_tones`` they
take the paper and ink colours of the sheets before them.
"""

import hashlib
import json
import logging
import math
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import cv2
import numpy as np
import tifffile
from PIL import Image

from . import config

log = logging.getLogger(__name__)

# Bump when the drawing changes, so that every chart is drawn again.
RECIPE = 1
# The manifest values that place a sheet.
_PLACEMENT = (
    "file",
    "crop",
    "projection",
    "lat_range",
    "lon_range",
    "turn",
    "centre",
    "reach",
    "pole_lines",
)
# Pixels drawn at once, along each axis. OpenCV takes no 32768 samples.
_BLOCK = 1024
# Samples of the scan for each pixel of the map, along each axis.
_SAMPLES = 2
# Tones are compared on a map this wide, from scans reduced by the factor.
_TONE_WIDTH = 1440
_TONE_REDUCTION = 8
# Blur of the compared maps, in degrees: names and grid lines differ by sheet.
_TONE_BLUR = 1.5
# Cell of the map of what gain and offset leave, and the distance under which
# the differences are averaged, in degrees.
_DRIFT_CELL = 2
_DRIFT_REACH = 3
# Places compared at most, as each one weighs on every cell.
_DRIFT_PLACES = 2000
# Grid lines of a polar sheet, in pixels of the scan: how far a line and a tick
# reach on each side, how much darker than the ground they are, the gaps of a
# worn line, and the shortest line.
_LINE_REACH = 5
_TICK_REACH = 26
_LINE_CONTRAST = 10
_LINE_GAP = 3
_LINE_LENGTH = 60


def is_chart(entry: dict) -> bool:
    return "crop" in entry


def chart_sheets(entry: dict) -> list[dict]:
    """The sheets of a chart, each with the values that place it."""
    return [
        {key: sheet[key] for key in _PLACEMENT if key in sheet}
        for sheet in (entry, *(entry.get("sheets") or []))
    ]


def drawing(entry: dict) -> dict:
    """Everything but the scans that decides the pixels of a chart."""
    return {
        "recipe": RECIPE,
        "blank": config.NO_DATA_RGB,
        "sheets": chart_sheets(entry),
        "match_tones": entry.get("match_tones", False),
    }


def _cylinder_up(sheet: dict, lat: np.ndarray | float) -> np.ndarray:
    """How far up a cylindrical map a latitude is."""
    if sheet.get("projection") == "mercator":
        return np.arcsinh(np.tan(np.radians(lat)))
    return np.asarray(lat, float)


def _edge_radius(sheet: dict) -> float:
    """Distance from the centre to the edge of a round map, in radii of the
    globe."""
    if sheet["projection"] == "orthographic":
        return 1.0
    south, north = sheet["lat_range"]
    return 2 * math.tan(math.radians(north - south) / 2)


def native_width(sheet: dict) -> int:
    """Width of a map of the whole globe with the detail that the sheet has at
    its centre, or along its equator."""
    left, _, right, _ = sheet["crop"]
    if "centre" in sheet:
        width = math.pi * (right - left) / _edge_radius(sheet)
    else:
        west, east = sheet.get("lon_range", (-180, 180))
        width = (right - left) * 360 / (east - west)
    return 2 * round(width / 2)


def sheet_pixels(
    sheet: dict, lats: np.ndarray, lons: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where each place is on the scan, as ``x`` and ``y`` in pixels, and
    whether the sheet shows it. ``lats`` is a column and ``lons`` a row."""
    if "centre" in sheet:
        lon0, lat0 = np.radians(sheet["centre"])
        lat, lon = np.radians(lats), np.radians(lons) - lon0
        # The place on the plane that touches the globe at the centre.
        x = np.cos(lat) * np.sin(lon)
        y = math.cos(lat0) * np.sin(lat) - math.sin(lat0) * np.cos(lat) * np.cos(lon)
        towards = math.sin(lat0) * np.sin(lat) + math.cos(lat0) * np.cos(lat) * np.cos(
            lon
        )
        inside = towards > math.cos(math.radians(sheet.get("reach", 90)))
        if sheet["projection"] == "stereographic":
            scale = 2 / (1 + np.maximum(towards, 0))
            x, y = x * scale, y * scale
        edge = _edge_radius(sheet)
        x, y = x / edge, y / edge
        inside = inside & (x * x + y * y <= 1)
        across, up = (x + 1) / 2, (y + 1) / 2
    else:
        south, north = sheet["lat_range"]
        west, east = sheet.get("lon_range", (-180, 180))
        # The poles are at infinity on a Mercator map.
        bottom, top = _cylinder_up(sheet, south), _cylinder_up(sheet, north)
        up = _cylinder_up(sheet, np.clip(lats, south, north))
        up = (up - bottom) / (top - bottom)
        across = (lons - west) % 360 / (east - west)
        inside = (lats >= south) & (lats <= north) & (across <= 1)
        across, up = np.broadcast_arrays(across, up)
    # The map is turned clockwise on the sheet by `turn`.
    angle = math.radians(sheet.get("turn", 0))
    cos, sin = math.cos(angle), math.sin(angle)
    x, y = across - 0.5, up - 0.5
    left, top, right, bottom = sheet["crop"]
    return (
        left + (0.5 + x * cos + y * sin) * (right - left),
        top + (0.5 + x * sin - y * cos) * (bottom - top),
        inside,
    )


def _erase_pole_lines(sheet: dict, scan: np.ndarray) -> None:
    """Fill the meridians near the pole, and their ticks at each degree, from
    the ground beside them. On the equirectangular grid a thin line that meets
    the pole gets as wide as the map."""
    every, within = sheet["pole_lines"]["every"], sheet["pole_lines"]["within"]
    pole = sheet["centre"][1]
    lons = np.arange(-180.0, 180.0, every)

    def places(out: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        lats = (pole - math.copysign(1, pole) * out)[:, None]
        x, y, _ = sheet_pixels(sheet, lats, lons[None])
        return x, y

    x, y = places(np.array([0, within], float))
    x0, y0 = x[0, 0], y[0, 0]
    reach = math.hypot(x[1, 0] - x0, y[1, 0] - y0)
    out = np.linspace(0, within, math.ceil(reach))
    x, y = places(out)
    left, top = (math.floor(v - reach - 2 * _TICK_REACH) for v in (x0, y0))
    size = math.ceil(2 * reach + 4 * _TICK_REACH)
    box = scan[top : top + size, left : left + size]
    hat = cv2.morphologyEx(box.min(2), cv2.MORPH_BLACKHAT, np.ones((13, 13), np.uint8))

    aside = np.arange(-_TICK_REACH, _TICK_REACH + 1)
    on_line = abs(aside) <= _LINE_REACH
    from_degree = abs(out - np.rint(out)) * reach / within
    at_degree = (from_degree < _LINE_REACH) & (out > 0.5)
    # A tick is on one side of its line or on both.
    sides = aside < -_LINE_REACH, aside > _LINE_REACH
    beside = abs(aside) <= 2 * _LINE_REACH
    mask = np.zeros(hat.shape, np.uint8)
    for column, lon in enumerate(lons):
        along_x, along_y = (x[-1, column] - x0) / reach, (y[-1, column] - y0) / reach
        columns = (x[:, column, None] - along_y * aside - left).astype(int)
        rows = (y[:, column, None] + along_x * aside - top).astype(int)
        dark = hat[rows, columns] > _LINE_CONTRAST
        # Letters that cross a line have no stroke this long beside it.
        line = (dark & on_line).astype(np.uint8)
        line = cv2.morphologyEx(line, cv2.MORPH_CLOSE, np.ones((_LINE_GAP, 1)))
        line = cv2.morphologyEx(line, cv2.MORPH_OPEN, np.ones((_LINE_LENGTH, 1)))
        erased = line > 0
        if lon % 90 == 0:
            for side in sides:
                tick = at_degree & line.any(1) & (dark[:, side & beside].mean(1) > 0.7)
                tick = cv2.dilate(tick.astype(np.uint8)[:, None], np.ones((5, 1)))
                erased |= dark & (side | on_line) & (tick > 0)
        mask[rows[erased], columns[erased]] = 1
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
    box[:] = cv2.inpaint(box, mask, 3, cv2.INPAINT_TELEA)


@dataclass(frozen=True)
class _Tone:
    """Colours of one sheet as another one prints them: a ``gain`` and an
    ``offset`` for each channel. ``drift`` is what to add after them, for paper
    and scans that are not even, on cells of ``_DRIFT_CELL`` degrees."""

    gain: np.ndarray
    offset: np.ndarray
    drift: np.ndarray

    @classmethod
    def between(cls, sheet: np.ndarray, target: np.ndarray, both: np.ndarray) -> _Tone:
        """The tone that turns ``sheet`` into ``target``, two small maps of the
        globe, from the ground that ``both`` show."""
        have, want = (image[both].astype(np.float32) for image in (sheet, target))
        gain = want.std(0) / np.maximum(have.std(0), 1)
        offset = want.mean(0) - have.mean(0) * gain
        left = np.zeros((*both.shape, 3), np.float32)
        left[both] = want - (have * gain + offset)
        left = _blur(left)[both] / _blur(both.astype(np.float32))[both][:, None]

        height, width = both.shape
        rows, columns = np.nonzero(both)
        thin = slice(None, None, math.ceil(len(rows) / _DRIFT_PLACES))
        lats, lons = 90 - (rows + 0.5) * 180 / height, (columns + 0.5) * 360 / width
        places = _directions(lats[thin], lons[thin] - 180)
        cells = _directions(
            *(
                axis.ravel()
                for axis in np.meshgrid(
                    np.arange(90 - _DRIFT_CELL / 2, -90, -_DRIFT_CELL),
                    np.arange(-180 + _DRIFT_CELL / 2, 180, _DRIFT_CELL),
                    indexing="ij",
                )
            )
        )
        apart = 2 - 2 * cells @ places.T
        near = (apart + math.radians(_DRIFT_REACH) ** 2) ** -2
        near *= np.cos(np.radians(lats[thin]))
        drift = near @ left[thin] / near.sum(1, keepdims=True)
        shape = 180 // _DRIFT_CELL, 360 // _DRIFT_CELL, 3
        return cls(gain, offset, drift.reshape(shape).astype(np.float32))

    def apply(
        self, pixels: np.ndarray, lats: np.ndarray, lons: np.ndarray
    ) -> np.ndarray:
        """``pixels`` at a column of ``lats`` and a row of ``lons``."""
        around = np.pad(self.drift, ((0, 0), (1, 1), (0, 0)), mode="wrap")
        x, y = np.meshgrid(
            ((lons + 180) / _DRIFT_CELL + 0.5).astype(np.float32),
            ((90 - lats) / _DRIFT_CELL - 0.5).astype(np.float32),
        )
        drift = cv2.remap(
            around, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )
        toned = pixels * self.gain + self.offset + drift
        return np.rint(toned).clip(0, 255).astype(np.uint8)


def _blur(image: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(image, (0, 0), _TONE_BLUR * _TONE_WIDTH / 360)


def _directions(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    lat, lon = np.radians(lats), np.radians(lons)
    return np.stack(
        [np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=1
    )


def _small_map(sheet: dict, scan: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A sheet alone on a map ``_TONE_WIDTH`` wide, and where it is drawn."""
    left, top, right, bottom = (round(edge) for edge in sheet["crop"])
    size = (right - left) // _TONE_REDUCTION, (bottom - top) // _TONE_REDUCTION
    box = cv2.resize(scan[top:bottom, left:right], size, interpolation=cv2.INTER_AREA)
    out = np.zeros((_TONE_WIDTH // 2, _TONE_WIDTH, 3), np.uint8)
    drawn = np.zeros(out.shape[:2], bool)
    _draw(sheet | {"crop": [0, 0, *size]}, box, out, drawn)
    return out, drawn


def _draw(
    sheet: dict,
    scan: np.ndarray,
    out: np.ndarray,
    drawn: np.ndarray,
    tone: _Tone | None = None,
) -> None:
    """Draw a sheet on the pixels of ``out`` that nothing is ``drawn`` on."""
    height, width = drawn.shape
    step = 360 / width / _SAMPLES
    lons = -180 + (np.arange(width * _SAMPLES) + 0.5) * step
    left, top, right, bottom = (round(edge) for edge in sheet["crop"])
    # The filter reads past the edge, where the scan has the frame of the map.
    box = scan[top:bottom, left:right]
    south, north = sheet.get("lat_range", (-90, 90))
    first = max(0, math.floor((90 - north) / 180 * height))
    last = min(height, math.ceil((90 - south) / 180 * height))
    for row, col in product(range(first, last, _BLOCK), range(0, width, _BLOCK)):
        block = slice(row, min(row + _BLOCK, last)), slice(col, col + _BLOCK)
        free = ~drawn[block]
        rows, columns = free.shape
        lats = 90 - (np.arange(rows * _SAMPLES) + 0.5 + row * _SAMPLES) * step
        x, y, inside = sheet_pixels(
            sheet, lats[:, None], lons[None, col * _SAMPLES :][:, : columns * _SAMPLES]
        )
        # A pixel counts when all of its samples are on the map.
        whole = free & inside.reshape(rows, _SAMPLES, columns, _SAMPLES).all((1, 3))
        if not whole.any():
            continue
        # The centre of the first pixel is at 0 for OpenCV.
        samples = cv2.remap(
            box,
            (x - left - 0.5).astype(np.float32),
            (y - top - 0.5).astype(np.float32),
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )
        pixels = cv2.resize(samples, (columns, rows), interpolation=cv2.INTER_AREA)
        if tone is not None:
            pixels = tone.apply(
                pixels,
                lats.reshape(rows, _SAMPLES).mean(1),
                lons[col * _SAMPLES :][: columns * _SAMPLES]
                .reshape(columns, _SAMPLES)
                .mean(1),
            )
        out[block][whole] = pixels[whole]
        drawn[block] |= whole


def compose(entry: dict, source_dir: Path) -> Path:
    """The equirectangular map of a chart, as a plain RGB TIFF. Its name holds
    a digest of the scans and of how they are drawn, so a change makes a new
    file, which replaces the older one."""
    sheets = chart_sheets(entry)
    matching = entry.get("match_tones", False)
    sizes = [(source_dir / sheet["file"]).stat().st_size for sheet in sheets]
    signature = json.dumps(drawing(entry) | {"sizes": sizes}, sort_keys=True)
    digest = hashlib.sha256(signature.encode()).hexdigest()[:10]
    stem = Path(entry["file"]).stem
    path = config.CHARTS_DIR / f"{stem}.{digest}.tif"
    if path.exists():
        return path
    config.CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    width = native_width(sheets[0])
    building = path.with_suffix(".building")
    out = tifffile.memmap(
        building, shape=(width // 2, width, 3), dtype=np.uint8, photometric="rgb"
    )
    out[:] = config.NO_DATA_RGB
    drawn = np.zeros(out.shape[:2], bool)
    small = np.zeros((_TONE_WIDTH // 2, _TONE_WIDTH, 3), np.uint8)
    known = np.zeros(small.shape[:2], bool)
    name, scan = None, np.empty(0)
    for sheet in sheets:
        if sheet["file"] != name:
            name = sheet["file"]
            with Image.open(source_dir / name) as img:
                scan = np.array(img if img.mode == "RGB" else img.convert("RGB"))
        if "pole_lines" in sheet:
            _erase_pole_lines(sheet, scan)
        tone = None
        if matching:
            image, shown = _small_map(sheet, scan)
            both = shown & known
            if both.any():
                tone = _Tone.between(image, small, both)
                step = 360 / _TONE_WIDTH
                image = tone.apply(
                    image,
                    90 - (np.arange(_TONE_WIDTH // 2) + 0.5) * step,
                    -180 + (np.arange(_TONE_WIDTH) + 0.5) * step,
                )
            new = shown & ~known
            small[new] = image[new]
            known |= shown
        _draw(sheet, scan, out, drawn, tone)
    out.flush()
    del out
    # A stopped build leaves its `.building` file.
    for old in config.CHARTS_DIR.iterdir():
        if old != building and old.name.rsplit(".", 2)[0] == stem:
            old.unlink()
    building.rename(path)
    log.info(
        "drew %s: %d px wide, %.0f %% blank", path.name, width, 100 - drawn.mean() * 100
    )
    return path
