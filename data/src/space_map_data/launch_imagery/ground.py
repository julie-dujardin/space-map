"""Sentinel-2 at 10 m as the ground of a site: its holes and cloud specks
filled, and its sea in the tone of the map."""

import warnings
from collections.abc import Mapping

import cv2
import numpy as np
from scipy import ndimage

from space_map_data.download.providers.images.earth_sentinel2 import NODATA

from .grid import Box, blur, enlarged, grey, ramp, shrunk, smooth, to_srgb

# Sides of the blocks the repair runs in, and the pixels read around each.
_BLOCK, _MARGIN = 2560, 128
# A pixel this much brighter than its neighbours and than the other seasons, as
# a log, is cloud. A dark one is a pond.
_SPECK = 0.25
# Metres off the shore where the sea starts to lose its 10 m detail, and over
# which it goes. The map paints its ocean.
_SHORE_M, _DEEP_M = 300, 500
# Metres over which the ground fades into the map at the edge of the box.
RIM_M = 3000
# Least area of water that is taken as sea.
_SEA_KM2 = 25


def is_water(colour: np.ndarray, infrared: np.ndarray) -> np.ndarray:
    """Open water, from green against near infrared."""
    green = colour[..., 1].astype(np.float32)
    near = infrared[..., 0].astype(np.float32)
    return green - near > 0.05 * np.maximum(green + near, 1)


def find_sea(water: np.ndarray, box: Box) -> np.ndarray:
    """The widest of ``water`` that goes past the edge of the box, at the
    finest level of the map. A lagoon can reach the edge too."""
    coarse = box.at(9)
    labels, _ = ndimage.label(shrunk(water, coarse.shape) > 0.5)
    edge = np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    at_edge = np.unique(edge[edge > 0])
    sizes = np.bincount(labels.ravel())
    least = _SEA_KM2 * 1e6 / (coarse.metres**2 * coarse.shrink)
    if not len(at_edge) or sizes[at_edge].max() < least:
        return np.zeros(coarse.shape, bool)
    return labels == at_edge[sizes[at_edge].argmax()]


def rim(box: Box) -> np.ndarray:
    """1 at the edge of ``box``, 0 from ``RIM_M`` in."""
    height, width = box.shape
    rows, columns = np.mgrid[0:height, 0:width]
    inside = np.minimum(
        np.minimum(rows, height - 1 - rows), np.minimum(columns, width - 1 - columns)
    )
    return smooth(ramp(inside * box.metres, RIM_M, 0))


def _median(values: np.ndarray, size: int, middle: float = 0.0) -> np.ndarray:
    # OpenCV's wide median takes bytes only: hundredths of a log around `middle`.
    steps = np.clip(np.rint((values - middle) * 100) + 128, 0, 255).astype(np.uint8)
    return cv2.medianBlur(steps, size).astype(np.float32) / 100 - 1.28 + middle


def repaired(
    seasons: Mapping[str, np.ndarray], quarter: str
) -> tuple[np.ndarray, np.ndarray]:
    """The reflectance of ``quarter`` with its holes and cloud specks taken
    from the other quarters, in its own tone, and what no quarter saw."""
    looks = {
        name: np.where(
            (values == NODATA).any(-1, keepdims=True),
            np.nan,
            np.maximum(values, 1).astype(np.float32),
        )
        for name, values in seasons.items()
    }
    light = {
        name: np.log(values.mean(-1) + 100).astype(np.float32)
        for name, values in looks.items()
    }

    def flagged(name: str) -> np.ndarray:
        hole = np.isnan(light[name])
        own = np.where(hole, 0, light[name])
        middle = float(np.median(own))
        around = _median(own, 7, middle)
        own = np.clip(own, middle - 1.27, middle + 1.27)
        apart = np.full(own.shape, np.inf, np.float32)
        for other, theirs in light.items():
            if other == name:
                continue
            offset = _median(np.nan_to_num(light[name] - theirs), 15)
            difference = np.abs(own - theirs - offset)
            apart = np.fmin(apart, np.where(np.isnan(theirs), 9, difference))
        speck = (own - around > _SPECK) & (apart > _SPECK)
        return ndimage.binary_dilation(hole | speck)

    flags = {name: flagged(name) for name in seasons}
    bad, own = flags[quarter], looks[quarter]
    others = np.stack(
        [
            np.where(flags[name][..., None], np.nan, looks[name])
            for name in seasons
            if name != quarter
        ]
    )
    with warnings.catch_warnings():
        # What no other season saw is NaN, as it should be.
        warnings.simplefilter("ignore", RuntimeWarning)
        fill = np.nanmedian(others, 0)
    known = np.isfinite(fill[..., 0])
    fill = np.where(known[..., None], fill, 0).astype(np.float32)
    good = (~bad & known).astype(np.float32)[..., None]
    share = np.maximum(blur(good[..., 0], 8), 1e-3)[..., None]
    mine = blur(np.where(good > 0, own, 0).astype(np.float32), 8) / share
    theirs = blur(fill * good, 8) / share
    tone = np.clip((mine + 60) / (theirs + 60), 0.4, 2.5)
    out = np.where((bad & known)[..., None], fill * tone, np.nan_to_num(own))
    return out.astype(np.float32), bad & ~known


def ground(
    seasons: Mapping[str, np.ndarray],
    quarter: str,
    sea: np.ndarray,
    served: np.ndarray,
    box: Box,
) -> np.ndarray:
    """The colours of ``quarter`` on ``box``, as sRGB 0..255. ``served`` is
    the map on the box at its finest level, with its water in alpha."""
    height, width = box.shape
    out = np.zeros((height, width, 3), np.float16)
    coarse = box.at(9)
    for top in range(0, height, _BLOCK):
        for left in range(0, width, _BLOCK):
            y0, x0 = max(top - _MARGIN, 0), max(left - _MARGIN, 0)
            y1 = min(top + _BLOCK + _MARGIN, height)
            x1 = min(left + _BLOCK + _MARGIN, width)
            values, unseen = repaired(
                {
                    name: np.asarray(season[y0:y1, x0:x1])
                    for name, season in seasons.items()
                },
                quarter,
            )
            colours = to_srgb(values / 10000)
            if unseen.any():
                part = Box(
                    box.level, box.x0 + x0, box.y0 + y0, box.x0 + x1, box.y0 + y1
                )
                colours[unseen] = enlarged(served[..., :3], coarse, part)[unseen]
            inner = np.s_[top - y0 : top - y0 + _BLOCK, left - x0 : left - x0 + _BLOCK]
            out[top : top + _BLOCK, left : left + _BLOCK] = colours[inner]
    return _in_tone(out, sea, served, box)


def _in_tone(
    colours: np.ndarray, sea: np.ndarray, served: np.ndarray, box: Box
) -> np.ndarray:
    """``colours`` with the sea in the map's tone and the map at the rim.
    Lagoons and ponds keep their own: the map paints those too wide."""
    coarse = box.at(9)
    water = served[..., 3].astype(np.float32) / 255
    water *= cv2.dilate(sea.astype(np.uint8), np.ones((7, 7)))
    apart = served[..., :3].astype(np.float32) - shrunk(colours, coarse.shape)
    share = np.maximum(blur(water, 3), 1e-3)[..., None]
    tone = blur(apart * water[..., None], 3) / share
    away = ndimage.distance_transform_edt(sea) * coarse.metres
    flat = np.maximum(ramp(away, _SHORE_M, _SHORE_M + _DEEP_M), rim(coarse))

    def up(field: np.ndarray) -> np.ndarray:
        return cv2.resize(field, box.shape[::-1], interpolation=cv2.INTER_CUBIC)

    painted = up(np.clip(water * 1.3 - 0.15, 0, 1)).clip(0, 1)
    plain = up(flat).clip(0, 1)
    out = np.empty_like(colours)
    for channel in range(3):
        own = colours[..., channel] + up(tone[..., channel]) * painted
        of_map = up(served[..., channel].astype(np.float32))
        out[..., channel] = (own * (1 - plain) + of_map * plain).clip(0, 255)
    return out


def brightness(grounds: Mapping[str, np.ndarray]) -> np.ndarray:
    """The median brightness of the year, 0..255."""
    first = next(iter(grounds.values()))
    out = np.empty(first.shape[:2], np.uint8)
    for top in range(0, len(first), 1024):
        rows = slice(top, top + 1024)
        out[rows] = np.median([grey(season[rows]) for season in grounds.values()], 0)
    return out
