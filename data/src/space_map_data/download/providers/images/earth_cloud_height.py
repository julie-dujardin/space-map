"""Cloud-top height of one Earth cloud snapshot, from the geostationary infrared.

A level of the EUMETView infrared picture is a brightness temperature: 340.3 K
less ``KELVIN_PER_LEVEL`` per level. This was measured against GOES-19 band 14
(11.2 µm), with 0.5 K of scatter. The deficit is how much colder a pixel is
than the clear sky at that place and hour. ``_CURVE_KELVIN`` and ``_CURVE_KM``
give the height for a deficit: the median cloud-top height of GOES-19 ABI
(ACHA) for that deficit, at 60° S to 60° N, on 19 December 2026 at 06 and 18
UTC. Semi-transparent cloud looks warmer than its top, so a lapse rate alone
puts high cloud kilometres too low. The curve puts it at the usual height of
cloud with that deficit, and low cloud about a kilometre too high.

The opacity of the slot's mask weights the height: a pixel's height is the mean
height of its cloud. Clear sky takes the height of the nearest cloud, so a
filter at the edge of a cloud mixes only cloud heights.

The infrared picture is smeared and then blank towards the poles. There, the
height goes to the median height of the cloud at 62 to 70° of that hemisphere.

The height comes out in bytes, 0 to 255 for 0 to ``HEIGHT_KM``: as a map, and
as one cap per pole on the grid of the mask's caps. Both have half the width of
the mask's. The sizes of the mask are read from ``earth_cloud_mask`` when used.

On-disk layout: ``sources/textures/clouds-height/<part>/YYYYMMDDHH.png``, with
the parts in ``PARTS``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
from scipy import ndimage

from space_map_data.download.providers.images import earth_cloud_mask
from space_map_data.download.providers.images.earth_cloud_mask import (
    CLEAR_PERCENTILE,
    blank_share,
    cap_points,
    infrared_reach,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

# Part of the cache token of the cloud tiles. When the height changes, run the
# height pass on the stored slots again and raise it.
RECIPE = 2
HEIGHT_KM = 20.0
HEIGHT_DIR = SOURCES_TEXTURES_DIR / "clouds-height"
PARTS = ("map", "north", "south")
KELVIN_PER_LEVEL = 0.6755
_CURVE_KELVIN = (0, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96)
_CURVE_KM = (1.5, 2.2, 5.6, 7.5, 9.2, 10.0, 10.3, 11.0, 11.6, 12.2, 13.3, 14.4, 14.9)
_FILL_LAT = (62.0, 70.0)
# The polar fill counts pixels of the mask at least this opaque.
_FILL_OPACITY = 128
_FILL_PIXELS = 10000
# Fill when the band has too little cloud.
_FILL_KM = 3.0
# The height has half the width of the mask.
_SHRINK = 2
# Columns wrapped across the date line for the nearest cloud.
_WRAP = 256


def height_path(part: str, frame: str) -> Path:
    """The height of a ``YYYYMMDDHH`` frame: ``part`` is one of ``PARTS``."""
    return HEIGHT_DIR / part / f"{frame}.png"


def height_of(deficit: np.ndarray) -> np.ndarray:
    """Cloud-top km for a deficit in kelvin under the clear sky."""
    return np.interp(deficit, _CURVE_KELVIN, _CURVE_KM).astype(np.float32)


@dataclass
class Heights:
    """Height in km times validity, and validity, of the infrared picture."""

    height: np.ndarray
    valid: np.ndarray

    @property
    def blank(self) -> float:
        """The blank share of the map up to 60° of latitude."""
        return blank_share(self.valid)

    def fill(self, other: Self) -> None:
        """Show ``other`` where this picture is blank."""

        def work(rows: slice) -> None:
            share = 1 - self.valid[rows]
            self.height[rows] += share * other.height[rows]
            self.valid[rows] += share * other.valid[rows]

        earth_cloud_mask._by_rows(len(self.valid), work)

    def polar_fill(self, opacity: np.ndarray, north: bool) -> float:
        """Median km at ``_FILL_LAT`` in one hemisphere, of the pixels that the
        mask's ``opacity`` calls cloud."""
        size = len(self.valid)
        first, last = (int((90 - lat) / 180 * size) for lat in _FILL_LAT[::-1])
        rows = slice(first, last) if north else slice(size - last, size - first)
        valid = self.valid[rows]
        km = self.height[rows] / np.maximum(valid, 1e-3)
        cloud = km[(valid > 0.5) & (opacity[rows] >= _FILL_OPACITY)]
        return float(np.median(cloud)) if len(cloud) >= _FILL_PIXELS else _FILL_KM


def infrared_height(image: np.ndarray, clear: Sequence[np.ndarray]) -> Heights:
    """The cloud-top height of a full-size infrared ``image``.

    ``clear`` holds the same hour of the days before, at any one smaller size.
    Its low percentile is the ground or sea without cloud.
    """
    ground = np.percentile(np.stack(clear), CLEAR_PERCENTILE, axis=0)
    ground = ground.astype(np.float32)
    reach = infrared_reach(image)
    result = Heights(*(np.empty(image.shape, dtype=np.float32) for _ in range(2)))
    enlarge = earth_cloud_mask._enlarge

    def work(rows: slice) -> None:
        deficit = (image[rows] - enlarge(ground, rows)) * np.float32(KELVIN_PER_LEVEL)
        valid = enlarge(reach, rows)
        result.height[rows] = height_of(deficit) * valid
        result.valid[rows] = valid

    earth_cloud_mask._by_rows(len(image), work)
    return result


def _nearest_cloud(km: np.ndarray, cloud: np.ndarray) -> np.ndarray:
    """``km`` with each pixel outside ``cloud`` set to that of the nearest
    cloud, across the date line."""
    wrap = min(_WRAP, km.shape[1])
    clear = np.pad(~cloud, ((0, 0), (wrap, wrap)), mode="wrap")
    rows, cols = ndimage.distance_transform_edt(
        clear, return_distances=False, return_indices=True
    )
    del clear
    rows, cols = rows[:, wrap:-wrap], (cols[:, wrap:-wrap] - wrap) % km.shape[1]
    return km[rows, cols]


def _as_bytes(km: np.ndarray) -> np.ndarray:
    return np.rint(km.clip(0, HEIGHT_KM) * (255 / HEIGHT_KM)).astype(np.uint8)


def compose_heights(heights: Heights, opacity: np.ndarray) -> dict[str, np.ndarray]:
    """The height in bytes, by part of ``PARTS``. ``opacity`` is the mask's
    map in bytes.

    The map has half the size of the mask, each cap half the size of the
    mask's caps (see ``cap_points``).
    """
    rows, cols = (size // _SHRINK for size in heights.valid.shape)
    fills = {north: heights.polar_fill(opacity, north) for north in (True, False)}
    km, weight, valid = (np.empty((rows, cols), dtype=np.float32) for _ in range(3))

    def shrink(band: slice) -> None:
        full = slice(band.start * _SHRINK, band.stop * _SHRINK)
        share = opacity[full].astype(np.float32) / 255

        def mean(layer: np.ndarray) -> np.ndarray:
            return layer.reshape(-1, _SHRINK, cols, _SHRINK).mean(axis=(1, 3))

        weight[band] = mean(heights.valid[full] * share)
        valid[band] = mean(heights.valid[full])
        km[band] = mean(heights.height[full] * share)
        np.divide(km[band], weight[band], out=km[band], where=weight[band] > 0)

    earth_cloud_mask._by_rows(rows, shrink)
    lat = (90 - (np.arange(rows) + 0.5) * 180 / rows).astype(np.float32)[:, None]
    fill = np.where(lat > 0, np.float32(fills[True]), np.float32(fills[False]))
    cloud = weight > 0
    km = _nearest_cloud(km, cloud) if cloud.any() else np.broadcast_to(fill, km.shape)
    del cloud
    fade = earth_cloud_mask._smoothstep(
        np.abs(lat), *earth_cloud_mask._INFRARED_FADE_LAT
    )
    keep = valid * (1 - fade)
    km = keep * km + (1 - keep) * fill
    del keep
    result = {"map": _as_bytes(km)}
    size = earth_cloud_mask.CAP_SIZE // _SHRINK
    for part in PARTS[1:]:
        cap = result[part] = np.empty((size, size), dtype=np.uint8)

        def work(band: slice, cap: np.ndarray = cap, north: bool = part == "north"):
            _, _, where = cap_points(band, north, size)
            half = tuple((place + 0.5) / _SHRINK - 0.5 for place in where)
            # Past the last column the nearest one stands in for the first.
            cap[band] = _as_bytes(
                ndimage.map_coordinates(km, half, order=1, mode="nearest")
            )

        earth_cloud_mask._by_rows(size, work)
    return result
