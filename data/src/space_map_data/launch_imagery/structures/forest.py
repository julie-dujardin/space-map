"""The shadows of buildings on forest, and its colours.

Forest looks different from year to year, so its shadows are lightened. A crown
is nearer to the sun than the ground is, so a shadow ends sooner on forest. Its
rim follows the crowns, and only the photo shows where it is.
"""

from dataclasses import dataclass
from typing import Self

import cv2
import numpy as np

from ..grid import Box, blur, enlarged, shrunk

# Metres of height of a tree at least, and how far around a cell most of the
# ground must have some.
_LEAST_M, _AROUND_M = 1, 3
# How far around to look for leaves, and the least share of the trees there
# that show some: shadow hides them.
_LEAVES_M, _LEAVES = 20, 0.35
# Metres that a rim can be off, metres of the crowns that do not count, and how
# much darker a shadow is at least, as a log of light.
_OFF_M, _CROWN_M, _DARKER = 8, 1.5, 0.2
# Metres of forest that give its colours, and of a patch of one colour; the most
# that patches are stretched, and the share of them that counts.
_COLOUR_M, _PATCH_M, _STRETCH, _HUE = 40, 1.5, 4, 0.5
# Metres of the rim of a shadow, and how much it counts for its colours.
_RIM_M, _RIM = 2, 0.02
# The cells as far from a rim that say how light they are.
_RIM_CELLS = 100
# Cells that the grain of a picture blurs.
_GRAIN = 0.7
# The share of the finest detail that counts, and the most spreads that a light
# can be from the middle.
_DETAIL, _MOST = 0.5, 2.5
# Levels from the cells to those of a tone.
_TONE_LEVELS = 3


@dataclass(frozen=True)
class Forest:
    box: Box
    # Where it is, and the metres of its crowns over the ground.
    there: np.ndarray
    height: np.ndarray

    @classmethod
    def of(
        cls,
        heights: np.ndarray,
        most: float,
        built: np.ndarray,
        leaves: np.ndarray,
        box: Box,
    ) -> Self:
        """The forest in ``heights``, metres over the ground, whose trees have
        ``most`` of them. ``leaves`` says where the photo shows some."""
        trees = (heights > _LEAST_M) & (heights < most) & ~built
        trees = trees.astype(np.float32)
        near = _AROUND_M / box.metres
        share = blur(trees, near)
        height = blur(heights * trees, near) / np.maximum(share, 0.05)
        wide = _LEAVES_M / box.metres
        green = blur(trees * leaves, wide) > _LEAVES * blur(trees, wide)
        # The ground that shows between them is not forest.
        crown = _CROWN_M / box.metres
        gaps = _grown(_shrunken(trees == 0, crown), crown)
        return cls(box, (share > 0.35) & green & ~built & ~gaps, height)

    def shaded(
        self,
        cover: np.ndarray,
        lean: np.ndarray,
        shadow: np.ndarray,
        light: np.ndarray,
    ) -> np.ndarray:
        """The forest in the shadow of buildings, in a picture with a log of
        ``light``. ``cover`` is the greatest height whose shadow falls on each
        cell of the ground. What stands on a cell leans ``lean`` metres east and
        north for a metre of height, and its shadow falls ``shadow`` metres."""
        size = self.box.metres * self.box.shrink, -self.box.metres
        rows, columns = np.indices(self.there.shape, np.float32)
        east, south = np.moveaxis((shadow - lean) / size, -1, 0).astype(np.float32)
        lies = cv2.remap(
            cover,
            columns + east * self.height,
            rows + south * self.height,
            cv2.INTER_LINEAR,
        )
        expected = self.there & (lies > self.height + 1)
        if not expected.any():
            return expected
        core = _shrunken(expected, _OFF_M / 2 / self.box.metres)
        may = _grown(expected, _OFF_M / self.box.metres) & self.there
        cells = light[..., None]
        dark, _ = _around(cells, cells, core, self.box)
        sun, _ = _around(cells, cells, self.there & ~may, self.box)
        # False where one of them is not known.
        known = (sun - dark > _DARKER)[..., 0]
        crown = _CROWN_M / self.box.metres
        found = blur(light, crown) < ((dark + sun) / 2)[..., 0]
        found = _shrunken(_grown(found & may, crown), crown) & may
        found = _grown(_shrunken(found, crown), crown) & may
        # What is dark apart from the shadow is a crown's own.
        _, parts = cv2.connectedComponents(found.astype(np.uint8))
        found &= np.isin(parts, np.unique(parts[expected & found]))
        return np.where(known, found, expected)

    def tone(
        self,
        colours: np.ndarray,
        shown: np.ndarray,
        goal: np.ndarray,
        sunny: np.ndarray,
    ) -> Tone:
        """What makes the forest in ``colours`` look as that in ``goal``. Each
        counts only where ``shown`` and ``sunny`` say."""
        shown, sunny = shown & self.there, sunny & self.there
        inside = shown
        # The rim of a shadow is lighter than its crowns, but can be all of it.
        shown = np.where(_shrunken(shown, _RIM_M / self.box.metres), 1, _RIM * shown)
        light, bright = (
            values.mean(-1, keepdims=True).astype(np.float32)
            for values in (colours, goal)
        )
        light = blur(light, _GRAIN)[..., None]
        middle, spread = _around(light, light, shown, self.box)
        lighter, wider = _rim(light[..., 0], inside, self.box)
        wanted, swing = _around(goal, bright, sunny, self.box)
        spread, usual = (
            np.sqrt(np.maximum(values, 1e-6))
            for values in (spread, _around(bright, bright, sunny, self.box)[1])
        )
        known = np.isfinite(np.dstack([middle, wanted]).sum(-1, keepdims=True))
        (hue, size), (_, usual_size) = (
            _hue(values, where, self.box)
            for values, where in ((colours, shown), (goal, sunny))
        )
        hue *= _HUE * min(usual_size / max(size, 1e-4), _STRETCH)

        def coarser(values: np.ndarray, levels: int) -> tuple[Box, np.ndarray]:
            step = slice(None, None, 1 << levels)
            values = np.where(known[step, step], values[step, step], 0)
            return self.box.at(self.box.level - levels), values.astype(np.float16)

        return Tone(
            (self.box, light.astype(np.float16)),
            (self.box.at(self.box.level - 1), hue.astype(np.float16)),
            coarser(known, _TONE_LEVELS),
            coarser(middle + lighter, 1),
            coarser(1 / (spread * wider), 1),
            coarser(wanted, _TONE_LEVELS),
            coarser(swing / usual, _TONE_LEVELS),
        )


@dataclass(frozen=True)
class Tone:
    """The colours of sunlit forest for the crowns of a picture. Noise is much
    of what a shadow shows, so of its colours only the wide patches count, and
    little of its finest detail. Each value has the box that it is on."""

    # The light of the crowns without grain.
    light: tuple[Box, np.ndarray]
    # What the patches add to the colours.
    hue: tuple[Box, np.ndarray]
    # Where the rest is known, the mean light, and the spreads in a light of 1.
    known: tuple[Box, np.ndarray]
    middle: tuple[Box, np.ndarray]
    sharp: tuple[Box, np.ndarray]
    # The mean of the colours wanted, and what a spread of light adds to it.
    wanted: tuple[Box, np.ndarray]
    swing: tuple[Box, np.ndarray]

    def known_on(self, box: Box) -> np.ndarray:
        """Whether the colours wanted are known at each pixel of ``box``."""
        source, known = self.known
        return enlarged(known, source, box) > 0.99

    def of(self, colours: np.ndarray, box: Box) -> np.ndarray:
        """``colours``, 0..1 on ``box``, as sunlit forest."""
        light, hue, middle, sharp, wanted, swing = (
            enlarged(values, source, box).reshape(*box.shape, -1)
            for source, values in (
                self.light,
                self.hue,
                self.middle,
                self.sharp,
                self.wanted,
                self.swing,
            )
        )
        detail = colours.mean(-1, keepdims=True) - light
        apart = (light - middle + _DETAIL * detail) * sharp
        crowns = wanted + hue + swing * _MOST * np.tanh(apart / _MOST)
        return colours + (crowns - colours) * self.known_on(box)


def _hue(colours: np.ndarray, where: np.ndarray, box: Box) -> tuple[np.ndarray, float]:
    """How the colours of wide patches differ from those around them, a level
    coarser than ``box``, and by how much on average."""
    half = box.at(box.level - 1)
    apart = colours - colours.mean(-1, keepdims=True)
    apart *= np.asarray(where, np.float32)[..., None]
    apart = shrunk(apart, half.shape).reshape(*half.shape, -1)
    weight = shrunk(where, half.shape)
    cells = _PATCH_M / half.metres
    share = np.maximum(blur(weight, cells), 1e-3)[..., None]
    patches = blur(apart, cells).reshape(apart.shape) / share
    middle, _ = _around(patches, weight[..., None], weight, half)
    hue = np.where(weight[..., None] > 0, np.nan_to_num(patches - middle), 0)
    if not weight.any():
        return hue, 1
    return hue, float(np.sqrt(np.average((hue**2).mean(-1), weights=weight)))


def _rim(
    light: np.ndarray, where: np.ndarray, box: Box
) -> tuple[np.ndarray, np.ndarray]:
    """How much lighter the cells near the rim of ``where`` are than those
    further in, and how many times as much they vary."""
    cells = round(_RIM_M / box.metres) + 1
    depth = cv2.distanceTransform(where.astype(np.uint8), cv2.DIST_L2, 5)
    depth = np.rint(depth).clip(0, cells).astype(np.uint8)
    numbers, light = depth[where], light[where]
    count = np.bincount(numbers, minlength=cells + 1)
    count, enough = np.maximum(count, 1), count >= _RIM_CELLS
    mean = np.bincount(numbers, light, cells + 1) / count
    spread = np.bincount(numbers, light**2, cells + 1) / count - mean**2
    spread = np.sqrt(spread.clip(0))
    lighter = np.where(enough & enough[-1], mean - mean[-1], 0)
    wider = np.where(enough & enough[-1], spread / max(spread[-1], 1e-3), 1)
    # What is just outside goes with the outermost cells.
    near = np.maximum(depth, 1)
    return lighter[near][..., None], wider[near][..., None]


def _around(
    values: np.ndarray, light: np.ndarray, where: np.ndarray, box: Box
) -> tuple[np.ndarray, np.ndarray]:
    """The mean of ``values`` around each cell, channels last, and how they
    vary with ``light``, from the cells that ``where`` says, each as much
    as it says. NaN where it has none."""
    weight = np.asarray(where, np.float32)[..., None]

    def mean(layer: np.ndarray) -> np.ndarray:
        return blur(layer, _COLOUR_M / box.metres).reshape(values.shape)

    share = blur(weight, _COLOUR_M / box.metres).reshape(*where.shape, 1)
    share = np.where(share > 1e-5, share, np.nan)
    middle = mean(values * weight) / share
    bright = blur(light * weight, _COLOUR_M / box.metres).reshape(light.shape) / share
    return middle, mean(values * light * weight) / share - middle * bright


def _grown(mask: np.ndarray, cells: float) -> np.ndarray:
    side = 2 * round(cells) + 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (side, side))
    return cv2.dilate(mask.astype(np.uint8), disc) > 0


def _shrunken(mask: np.ndarray, cells: float) -> np.ndarray:
    return ~_grown(~mask, cells)
