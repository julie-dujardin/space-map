"""Sentinel-2 at 10 m as the ground of a site: its holes and cloud specks
filled, and its sea in the tone of the map."""

import warnings
from collections.abc import Mapping
from dataclasses import replace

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
# Snow is this much brighter than the darkest other season, as a log, and above
# this reflectance * 10 000. Where it covers this share of the ground within
# some hundred metres, bright specks are snow too.
_FRESH, _WHITE, _SNOWY, _SNOWY_PIXELS = 0.7, 2000, 0.05, 40
# Reflectance * 10 000 under which shade is raised, and what the darkest keeps: the
# mosaics have it down to some hundred below zero.
_DIM, _DARKEST = 200, 80
# The mean of the bands from which ground is in the sun.
_LIT = 250
# A cloud too wide for a speck has a core this bright, and this many times brighter
# than all other seasons, and goes to where it is only the last.
_THICK, _CORE, _FRINGE = 3000, 4, 2
# Metres off the shore where the sea starts to lose its 10 m detail, and over
# which it goes. The map paints its ocean.
_SHORE_M, _DEEP_M = 300, 500
# Metres over which the ground fades into the map at the edge of the box.
RIM_M = 3000
# Water that gets this far off its shore is sea. The widest lagoon of a site
# gets to 4 km, the narrowest bay to 5.5.
_OPEN_M = 5000
# The same two limits on sRGB 0..255.
_FRESH_GREY, _WHITE_GREY = 1.4, 122
# Near infrared, in reflectance * 10 000, above which it is snow.
_SNOW = 2000
# Latitude of the sun in the middle of each quarter, and its least height at
# noon, in degrees, without wide shadows on the hills.
_SUN_LAT = {"Q1": -13, "Q2": 19, "Q3": 14, "Q4": -18}
_HIGH_SUN = 20
# Latitude from which the mosaic of a quarter can show snow on the ground.
_SNOW_LAT = 35


def is_water(colour: np.ndarray, infrared: np.ndarray) -> np.ndarray:
    """Open water, from green against near infrared."""
    green = colour[..., 1].astype(np.float32)
    near = infrared[..., 0].astype(np.float32)
    return (green - near > 0.05 * np.maximum(green + near, 1)) & (near < _SNOW)


def noon_sun(quarter: str, box: Box) -> float:
    """Height of the sun at noon over ``box`` in the middle of ``quarter``, in
    degrees."""
    _, south, _, north = box.edges
    return 90 - abs((south + north) / 2 - _SUN_LAT[quarter[-2:]])


def has_high_sun(quarter: str, box: Box) -> bool:
    """Whether ``quarter`` is without the wide shadows of a low sun, which can
    pass for water."""
    return noon_sun(quarter, box) >= _HIGH_SUN


def can_snow(box: Box) -> bool:
    _, south, _, north = box.edges
    return max(-south, north) >= _SNOW_LAT


def find_sea(water: np.ndarray, box: Box) -> np.ndarray:
    """The open ``water`` that goes past the edge of the box, at the finest
    level of the map. A river or a lagoon can reach the edge too."""
    coarse = box.at(9)
    wet = shrunk(water, coarse.shape) > 0.5
    labels, _ = ndimage.label(wet)
    off_shore = ndimage.distance_transform_edt(wet) * coarse.metres > _OPEN_M
    at_edge = np.zeros(coarse.shape, bool)
    at_edge[[0, -1]] = at_edge[:, [0, -1]] = True
    return wet & np.isin(
        labels, np.intersect1d(labels[off_shore], labels[at_edge & wet])
    )


def rim(box: Box, beside: Box | None = None) -> np.ndarray:
    """1 at the edge of ``box`` and on the ground of a patch ``beside`` it, 0 from
    ``RIM_M`` in."""
    height, width = box.shape
    rows, columns = np.mgrid[0:height, 0:width]
    inside = np.minimum(
        np.minimum(rows, height - 1 - rows), np.minimum(columns, width - 1 - columns)
    )
    if beside:
        there = np.ones(box.shape, bool)
        there[beside.at(box.level).overlap(box).within(box)] = False
        inside = np.minimum(inside, ndimage.distance_transform_edt(there) - 1)
    return smooth(ramp(inside * box.metres, RIM_M, 0))


def _median(values: np.ndarray, size: int, middle: float = 0.0) -> np.ndarray:
    # OpenCV's wide median takes bytes only: hundredths of a log around `middle`.
    steps = np.clip(np.rint((values - middle) * 100) + 128, 0, 255).astype(np.uint8)
    return cv2.medianBlur(steps, size).astype(np.float32) / 100 - 1.28 + middle


def _raised(values: np.ndarray) -> np.ndarray:
    """Reflectance with its shade above zero, still in the order it had."""
    span = _DIM - _DARKEST
    dim = np.minimum(values, _DIM).astype(np.float32)
    return np.where(
        values < _DIM, _DARKEST + span * np.exp((dim - _DIM) / span), values
    )


def _wide_cloud(light: Mapping[str, np.ndarray], name: str) -> np.ndarray:
    """Clouds that the mosaic of a season kept. ``light`` is as a log."""
    others = [theirs for other, theirs in light.items() if other != name]
    over = light[name] - np.fmax.reduce(others)
    core = (light[name] > np.log(_THICK)) & (over > np.log(_CORE))
    cloud = ndimage.binary_propagation(core, mask=over > np.log(_FRINGE))
    # Around their sharp edges the mosaic is too dark.
    return ndimage.binary_dilation(cloud, iterations=3)


def repaired(
    seasons: Mapping[str, np.ndarray],
    quarter: str,
    snow: bool,
    *,
    cliffs: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """The reflectance of ``quarter`` with its holes and cloud specks taken
    from the other quarters, in its own tone, and what no quarter saw.
    ``seasons`` is in the order of the year, and ``snow`` says that it can
    lie there. ``cliffs`` says that it has wide, deep shade, and a season in
    shade does not show what is a speck in another."""
    looks = {
        name: np.where(
            (values == NODATA).any(-1, keepdims=True),
            np.nan,
            _raised(values) if cliffs else np.maximum(values, 1).astype(np.float32),
        )
        for name, values in seasons.items()
    }
    light = {
        name: np.log(values.mean(-1) + 100).astype(np.float32)
        for name, values in looks.items()
    }
    if cliffs and not snow:
        clouds = {name: _wide_cloud(light, name) for name in light}
        for name, cloud in clouds.items():
            looks[name][cloud] = light[name][cloud] = np.nan

    def flagged(name: str) -> tuple[np.ndarray, np.ndarray]:
        """What to take from the other quarters, and what can be snow."""
        hole = np.isnan(light[name])
        own = np.where(hole, 0, light[name])
        middle = float(np.median(own))
        around = _median(own, 7, middle)
        own = np.clip(own, middle - 1.27, middle + 1.27)
        apart = np.full(own.shape, np.inf, np.float32)
        darkest = apart.copy()
        for other, theirs in light.items():
            if other == name:
                continue
            offset = _median(np.nan_to_num(light[name] - theirs), 15)
            difference = np.abs(own - theirs - offset)
            apart = np.fmin(apart, np.where(np.isnan(theirs), 9, difference))
            darkest = np.fmin(darkest, theirs)
        # A hole compares as false.
        fresh = snow & (light[name] - darkest > _FRESH)
        white = fresh & (light[name] > np.log(_WHITE))
        snowy = blur(white.astype(np.float32), _SNOWY_PIXELS) > _SNOWY
        speck = (own - around > _SPECK) & (apart > _SPECK) & ~snowy
        taken = ndimage.binary_dilation(hole | speck)
        if cliffs:
            suns = [
                light[other] > np.log(_LIT + 100) for other in light if other != name
            ]
            taken &= hole | (np.sum(suns, 0) > 1)
        return taken, fresh

    flags, fresh = {}, {}
    for name in seasons:
        flags[name], fresh[name] = flagged(name)
    bad, own = flags[quarter], looks[quarter]
    # The map fills a hole from the quarter before, then from those after.
    names = list(seasons)
    at = names.index(quarter)
    order = [names[at - 1], *names[at + 1 :], *names[:at]][: len(names) - 1]
    others = np.stack(
        [np.where(flags[name][..., None], np.nan, looks[name]) for name in order]
    )
    with warnings.catch_warnings():
        # What no other season saw is NaN, as it should be.
        warnings.simplefilter("ignore", RuntimeWarning)
        fill = np.nanmedian(others, 0)
    hole = np.isnan(light[quarter])
    for name in reversed(order):
        there = hole & np.isfinite(light[name])
        fill = np.where(there[..., None], looks[name], fill)
    known = np.isfinite(fill[..., 0])
    fill = np.where(known[..., None], fill, 0).astype(np.float32)
    # Next to snow, its tone would make the ground of another quarter glow.
    good = (~bad & known & ~fresh[quarter]).astype(np.float32)[..., None]
    share = np.maximum(blur(good[..., 0], 8), 1e-3)[..., None]
    mine = blur(np.where(good > 0, own, 0).astype(np.float32), 8) / share
    theirs = blur(fill * good, 8) / share
    tone = np.clip((mine + 60) / (theirs + 60), 0.4, 2.5)
    fill *= tone
    # A road can pass for a speck, and another quarter can have snow on it.
    taken = bad & known & (hole | (fill.sum(-1) < np.nan_to_num(own).sum(-1)))
    out = np.where(taken[..., None], fill, np.nan_to_num(own))
    return out.astype(np.float32), bad & ~known


def ground(
    seasons: Mapping[str, np.ndarray],
    quarter: str,
    sea: np.ndarray,
    served: np.ndarray,
    box: Box,
    *,
    cliffs: bool = False,
    beside: Box | None = None,
) -> np.ndarray:
    """The colours of ``quarter`` on ``box``, as sRGB 0..255. ``served`` is
    the map on the box at its finest level, with its water in alpha. They fade into
    it at the edge of the box and at a patch ``beside`` it."""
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
                can_snow(box),
                cliffs=cliffs,
            )
            colours = to_srgb(values / 10000)
            if unseen.any():
                part = replace(
                    box,
                    x0=box.x0 + x0,
                    y0=box.y0 + y0,
                    x1=box.x0 + x1,
                    y1=box.y0 + y1,
                )
                colours[unseen] = enlarged(served[..., :3], coarse, part)[unseen]
            inner = np.s_[top - y0 : top - y0 + _BLOCK, left - x0 : left - x0 + _BLOCK]
            out[top : top + _BLOCK, left : left + _BLOCK] = colours[inner]
    return _in_tone(out, sea, served, box, rim(box.at(9), beside))


def _in_tone(
    colours: np.ndarray,
    sea: np.ndarray,
    served: np.ndarray,
    box: Box,
    edge: np.ndarray,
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
    flat = np.maximum(ramp(away, _SHORE_M, _SHORE_M + _DEEP_M), edge)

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


def brightness(grounds: Mapping[str, np.ndarray], snow: bool) -> np.ndarray:
    """The median brightness of the year, 0..255, without its snow if there
    can be some."""
    first = next(iter(grounds.values()))
    out = np.empty(first.shape[:2], np.uint8)
    for top in range(0, len(first), 1024):
        rows = slice(top, top + 1024)
        light = np.stack([grey(season[rows]) for season in grounds.values()])
        if snow:
            darkest = light.min(0)
            white = light > np.maximum(_FRESH_GREY * darkest, _WHITE_GREY)
            light = np.where(white, darkest, light)
        out[rows] = np.median(light, 0)
    return out
