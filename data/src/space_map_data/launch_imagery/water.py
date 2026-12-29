"""The water mask of a season, 0..1.

Sentinel-2's near infrared says what is water, at 10 m. That of the photo says
where its edge runs, or in a photo without, red over blue.
"""

from collections.abc import Mapping

import cv2
import numpy as np

from space_map_data.download.providers.images.earth_sentinel2 import NODATA

from .grid import Box, blur, enlarged, ramp, stretched
from .ground import can_snow, has_high_sun, noon_sun, rim

# Brightness from which dry ground is built, or bare.
BUILT_LIGHT = 85
# Metres around built ground where a shadow can pass for water.
_BUILT_M = 60
# Seasons of the year that a water lasts, and those with a high sun it needs where
# ice covers it in the others: a shadow of a low sun is dark too.
_LASTS, _LASTS_ICE = 3, 2
# Reflectance * 10 000 in green and near infrared above which it is ice or snow.
_ICE = 1500
# Near infrared * 10 000 up to which water is sure where snow leaves only one
# season with a high sun to see it: grey rock can pass for water.
_SURE = 300
# Near infrared * 10 000 from which it is land in the sun.
_LIT = 1500
# Metres from the sea where the shore can be.
_SHORE_M = 100
# Least pixels of a water.
_LEAST = 4
# Metres from Sentinel-2's edge of a water where the photo places it.
_EDGE_M = 15


def lasting(seasons: Mapping[str, np.ndarray], level: int) -> np.ndarray:
    """Where a mask 0..255 is above ``level`` in most of the year."""
    return np.sum([s > level for s in seasons.values()], 0) >= _LASTS


def near_built(light: np.ndarray, water: np.ndarray, box: Box) -> np.ndarray:
    """How near each pixel is to ground that is bright all year, 0..1."""
    built = (light > BUILT_LIGHT) & ~water
    return ramp(blur(built.astype(np.float32), _BUILT_M / box.metres), 0.06, 0.2)


def _look(colour: np.ndarray, infrared: np.ndarray) -> np.ndarray:
    """Water of one season: dark in the near infrared. A pond of tannin is
    dark in green too, so the index only has to not say plants."""
    near = infrared[..., 0].astype(np.float32)
    return _dark(near) * ramp(_index(colour, infrared), -0.35, -0.1)


def _index(colour: np.ndarray, infrared: np.ndarray) -> np.ndarray:
    green = colour[..., 1].astype(np.float32)
    near = infrared[..., 0].astype(np.float32)
    return (green - near) / np.maximum(green + near, 150)


def _no_lava(
    colours: Mapping[str, np.ndarray], infrareds: Mapping[str, np.ndarray], box: Box
) -> np.ndarray:
    """Where the index is high in two seasons, which lava never has, and one with a
    high sun is dark, which the shade of a cliff is not."""
    index = np.stack([_index(colours[q], infrareds[q]) for q in infrareds])
    index.partition(-2, axis=0)
    summer = sorted(infrareds, key=lambda quarter: noon_sun(quarter, box))[-2:]
    near = np.stack([infrareds[quarter][..., 0] for quarter in summer])
    # Without data in one, the other says it.
    near = np.where(near == NODATA, _LIT, near).min(0).astype(np.float32)
    return ramp(index[-2], 0.1, 0.18) * ramp(near, _LIT, 1000)


def _inland(sea: np.ndarray, served: Mapping[str, np.ndarray], box: Box) -> np.ndarray:
    """The ground past the shore. Waves leave holes in the ``sea``, which the map
    does not have."""
    water = (sea | lasting(served, 127)).astype(np.uint8)
    _, parts = cv2.connectedComponents(water, connectivity=8)
    side = 2 * round(_SHORE_M / box.at(9).metres) + 1
    shore = np.isin(parts, np.unique(parts[sea])).astype(np.uint8)
    shore = cv2.dilate(shore, np.ones((side, side)))
    return cv2.resize(shore, box.shape[::-1], interpolation=cv2.INTER_NEAREST) == 0


def _dark(near: np.ndarray) -> np.ndarray:
    return ramp(near, _LIT, 500)


def _without_gaps(
    looks: dict[str, np.ndarray],
    gaps: Mapping[str, np.ndarray],
    sunny: list[str],
    box: Box,
) -> None:
    """Fill what a season did not see from around it, else from the ``sunny``
    ones that did."""
    seen = np.zeros(box.shape, np.uint8)
    total = np.zeros(box.shape, np.float32)
    for quarter in sunny:
        seen += ~gaps[quarter]
        total += np.where(gaps[quarter], 0, looks[quarter])
    others = total / np.maximum(seen, 1)
    for quarter, gap in gaps.items():
        if not gap.any():
            continue
        known = (~gap).astype(np.float32)
        sigma = 25 / box.metres
        share = blur(known, sigma)
        around = blur(looks[quarter] * known, sigma) / np.maximum(share, 1e-3)
        looks[quarter][gap] = np.where(share > 0.02, around, others)[gap]


def season_masks(
    colours: Mapping[str, np.ndarray],
    infrareds: Mapping[str, np.ndarray],
    light: np.ndarray,
    sea: np.ndarray,
    served: Mapping[str, np.ndarray],
    box: Box,
    *,
    lava: bool = False,
    beside: Box | None = None,
) -> dict[str, np.ndarray]:
    """The mask of each quarter on ``box``, 0..255. ``light`` is the year's
    brightness, ``sea`` and ``served`` the sea and the masks of the map at its
    finest level. ``lava`` says that the ground can be as dark as water, by itself
    or in the shade of a cliff, and ``beside`` is the ground of a patch at whose edge
    this one ends."""
    looks, gaps = {}, {}
    iced = np.zeros(box.shape, np.uint8)
    bare = np.zeros(box.shape, np.uint8)
    sunny = [quarter for quarter in infrareds if has_high_sun(quarter, box)]
    winter = sorted(infrareds, key=lambda quarter: noon_sun(quarter, box))[:2]
    wet = np.float32(1)
    if lava:
        # The deep sea is as dark as lava too.
        inland = _inland(sea, served, box)
        wet = np.where(inland, _no_lava(colours, infrareds, box), wet)
    for quarter, infrared in infrareds.items():
        look = _look(colours[quarter], infrared) * wet
        looks[quarter] = np.rint(look * 255).astype(np.uint8)
        gap = infrared[..., 0] == NODATA
        gaps[quarter] = cv2.dilate(gap.astype(np.uint8), np.ones((3, 3))) > 0
        if can_snow(box):
            white = np.minimum(colours[quarter][..., 1], infrared[..., 0])
            # Sand and concrete are as bright in summer.
            if quarter in winter:
                iced += white > _ICE
            if quarter in sunny:
                bare += (white <= _ICE) & ~gap
    for quarter in sunny if can_snow(box) else ():
        looks[quarter][(bare < 2) & (infrareds[quarter][..., 0] > _SURE)] = 0
    _without_gaps(looks, gaps, sunny, box)
    sure = np.logical_or.reduce([looks[quarter] > 100 for quarter in sunny])
    for quarter in looks.keys() - set(sunny):
        looks[quarter][~sure] = 0
    often = sum((look > 100).astype(np.uint8) for look in looks.values())
    clear = sum((looks[quarter] > 100).astype(np.uint8) for quarter in sunny)
    lasts = often >= _LASTS
    lasts |= (clear >= _LASTS_ICE) & (iced == len(winter))
    built = near_built(light, lasts, box)
    # A shadow swings through the year and only its foot is always dark. Near
    # buildings, water is what keeps most of its widest extent.
    count, parts = cv2.connectedComponents(
        ((often > 0) & (built > 0.5)).astype(np.uint8), connectivity=8
    )
    size = np.bincount(parts.ravel(), minlength=count)
    kept = np.bincount(parts.ravel(), lasts.ravel(), count)
    lasts &= ~(((kept < 0.4 * size)[parts]) & (parts > 0))

    coarse = box.at(9)
    deep = cv2.erode(sea.astype(np.uint8), np.ones((3, 3)))
    deep = cv2.resize(deep, box.shape[::-1], interpolation=cv2.INTER_NEAREST) > 0
    edge = stretched(rim(coarse, beside), box.shape)
    unseen = np.logical_and.reduce([gaps[quarter] for quarter in sunny])
    masks = {}
    for quarter in list(looks):
        mask = looks.pop(quarter).astype(np.float32) / 255
        mask *= np.where(lasts, np.float32(1), 1 - built)
        # Plants under the surface turn a lagoon green for a season.
        still = lasts & ~gaps[quarter]
        near = infrareds[quarter][..., 0].astype(np.float32)
        mask = np.where(still, np.maximum(mask, _dark(near)), mask)
        mask[deep] = 1
        _, parts, stats, _ = cv2.connectedComponentsWithStats(
            (mask > 0.4).astype(np.uint8), connectivity=8
        )
        small = stats[:, cv2.CC_STAT_AREA] < _LEAST
        mask[small[parts] & (parts > 0)] = 0
        # The map states its mask in few steps: each would be a terrace.
        wide = cv2.resize(
            blur(served[quarter].astype(np.float32), 1.2),
            box.shape[::-1],
            interpolation=cv2.INTER_CUBIC,
        )
        of_map = np.where(unseen, 1, edge)
        mask = mask * (1 - of_map) + wide / 255 * of_map
        masks[quarter] = np.rint(mask.clip(0, 1) * 255).astype(np.uint8)
    return masks


def infrared_levels(
    infrared: np.ndarray, seen: np.ndarray, mask: np.ndarray, box: Box
) -> np.ndarray:
    """What the photo's infrared reads over water and over land around each
    pixel: its exposure and its glint change from place to place. All on
    ``box``, with ``mask`` the season of the photo, 0..1."""
    out = np.zeros((*box.shape, 2), np.float32)
    for index, zone in enumerate((mask > 0.9, mask < 0.05)):
        weight = (zone & seen).astype(np.float32)
        total = share = 0.0
        for metres, part in ((150, 1), (1000, 0.02)):
            sigma = metres / box.metres
            total = total + part * blur(infrared * weight, sigma)
            share = share + part * blur(weight, sigma)
        out[..., index] = total / np.maximum(share, 1e-5)
    return out


# Pixels that `sharpened` needs around its box.
SHARP_MARGIN = 64


def sharpened(
    mask: np.ndarray,
    mask_box: Box,
    infrared: np.ndarray,
    seen: np.ndarray,
    levels: np.ndarray,
    levels_box: Box,
    box: Box,
) -> np.ndarray:
    """The mask, 0..1, on ``box`` without ``SHARP_MARGIN`` on each side.
    ``infrared`` and ``seen`` are on ``box``."""
    wide = enlarged(mask, mask_box, box).clip(0, 255) / 255
    expected = enlarged(levels, levels_box, box)
    span = np.maximum(expected[..., 1] - expected[..., 0], 12)
    says = 1 - ramp((infrared - expected[..., 0]) / span, 0.3, 0.6)
    says = cv2.medianBlur(says, 5)
    side = 2 * round(_EDGE_M / box.metres) + 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (side, side))
    near = ramp(cv2.dilate(wide, disc), 0.25, 0.6)
    surely = ramp(cv2.erode(wide, disc), 0.5, 0.85)
    # The photo is judged on the water and the dry ground beside an edge, not
    # at the edge: its glint hides some ponds, and others were dry that day.
    wrong = np.zeros_like(says)
    for zone, against in ((ramp(wide, 0.6, 0.9), 1 - says), (1 - near, says)):
        sigma = 25 / box.metres
        share = blur(zone, sigma)
        error = blur(zone * against, sigma) / np.maximum(share, 1e-4)
        wrong = np.maximum(wrong, np.clip(share / 0.04, 0, 1) * error)
    trust = (1 - ramp(wrong, 0.35, 0.55)) * seen
    trust = blur(trust.astype(np.float32), 8 / box.metres)
    out = np.maximum(says * near, surely) * trust + wide * (1 - trust)
    inner = slice(SHARP_MARGIN, -SHARP_MARGIN)
    return out[inner, inner]
