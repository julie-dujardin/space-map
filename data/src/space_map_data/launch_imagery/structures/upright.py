"""The photo with its buildings upright.

A roof goes back onto its building, and the ground that it hid comes from the
flights that see it, in the colours of the photo. Forest in shadow is made
lighter. What the photo does not show of the lidar's buildings changes nothing.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..grid import TILE, Box, blur, enlarged, shrunk
from ..sources import write_block
from .files import Block, block_box
from .forest import Tone
from .site import Site
from .survey import Grade, Survey, View

log = logging.getLogger(__name__)

# What it costs to take a cell from a flight without data there, from one that
# does not see it or has not the building that the photo has there, from one
# that shows a building on it, and from one that has it in shadow.
_ABSENT, _HIDDEN, _COVERED, _SHADED = 100, 10, 5, 1.5
# The same from one that has other ground around it: more than a shadow. Then the
# difference of light, 0..1, that says so, of metres of ground each, and the
# metres around that count.
_CHANGED, _OTHER, _GROUND_M, _AROUND_M = 2, 0.055, 2, 30
# Metres of the sunlit ground around a shadow that say how light it was: that
# beside it, and what counts where there is none. Then metres over which a shadow
# is as dark, and the light added to all against noise.
_BESIDE_M, _SUN_M, _SAME_M, _FLOOR = 8, 40, 25, 0.02
# The share of the usual light of the ground from which it is no shadow.
_DIM = 0.7
# The weight of what is known from farther away, and the cells of shadow that say
# how dark one is in a window.
_FEW, _CELLS = 0.02, 500
# The share of the usual darkness that a shadow has at least, and how much
# lighter than the ground around it can get, as a log of light.
_DARK, _LIGHTER = 0.6, 0.05
# How much darker a shadow is, as a log of light, from which it is black, and the
# most that one cell of another says.
_BLACK, _MOST = 1.1, 1.5


@dataclass(frozen=True)
class _Layer:
    """What a flight gives, on the cells of the survey."""

    view: View
    grade: Grade
    # What goes on top for its forest, and the share of each cell that takes it.
    crowns: Tone
    forest: np.ndarray
    # The two for the near infrared, if the photo has it.
    infrared: tuple[Grade, Tone] | None
    # The gain of each colour that takes a shadow out.
    lift: np.ndarray
    share: np.ndarray


def straighten(site: Site) -> None:
    """Write the blocks that ``site.sources`` reads in place of those of the
    photo, where there are buildings."""
    todo = [
        block
        for block in site.built
        if not all(path.exists() for path in _paths(site, block))
    ]
    if todo:
        # The windows take it with the site.
        _ = site.found
        site.each(_straighten, todo)


def _paths(site: Site, block: Block) -> list[Path]:
    folder = site.sources.upright
    assert folder is not None
    return [
        folder / kind / "{}_{}.tif".format(*block) for kind in site.sources.photo_levels
    ]


def _straighten(survey: Survey) -> None:
    first = survey.views[0]
    photo = first.sources
    pick = _best(survey)
    changed = (pick > 0) | (first.solid > 0) | ~first.lit | survey.repainted
    changed = cv2.dilate(changed.astype(np.uint8), np.ones((7, 7))) > 0
    block = block_box(survey.area, survey.block, survey.area.level)
    coarse = block.at(photo.photo.edge_level)
    colours = photo.block(*survey.block)
    has_infrared = photo.photo.has_infrared
    infrared = photo.read_infrared(coarse)[0] if has_infrared else None
    if changed[survey.inner].any():
        layers = _layers(survey, pick)
        ground = _ground(survey)
        x0, y0, x1, y1 = block.tiles()
        tiles = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
        for x, y in tiles:
            box = block.of_tiles(block.level, x, y, x, y)
            cells = box.at(survey.box.level)
            new = changed[cells.within(survey.box)]
            if not new.any():
                continue
            part = colours[box.within(block)]
            fine = np.repeat(np.repeat(new, 2, 0), 2, 1)
            colour = _filled(survey, layers, box)
            if ground is not None:
                near, share = (enlarged(part, survey.box, box) for part in ground)
                colour += (near - colour) * share[..., None]
            part[fine, :3] = np.rint(colour).clip(0, 255)[fine]
            if infrared is None:
                continue
            # The infrared can be coarser than the cells.
            there = box.at(coarse.level)
            part = infrared[there.within(coarse)]
            near = shrunk(_filled_infrared(survey, layers, cells), there.shape)
            touched = shrunk(new.astype(np.float32), there.shape) > 0
            part[touched] = near[touched]
    path, *infrared_path = _paths(survey.site, survey.block)
    write_block(path, colours.transpose(2, 0, 1), block)
    if infrared is not None:
        green = shrunk(colours[..., 1], coarse.shape)
        bands = np.rint(np.stack([green, infrared])).clip(0, 255).astype(np.uint8)
        write_block(infrared_path[0], bands, coarse)


def _best(survey: Survey) -> np.ndarray:
    """The index of the flight that each cell is best taken from."""
    first = survey.views[0]
    # The photo's own forest is better in shadow than that of another year.
    crowns = [survey.forest.there & (view is first) for view in survey.views]
    cost = np.stack(
        [
            np.float32(view.flight.cost)
            + _ABSENT * ~view.there
            + _HIDDEN * (~view.seen | ((view.solid > 0) != (first.solid > 0)))
            + _COVERED * (~view.seen & (view.cover > view.solid))
            + _SHADED * ~(view.lit | own)
            + _CHANGED * _is_changed(survey, view)
            for view, own in zip(survey.views, crowns, strict=True)
        ]
    ).astype(np.float32)
    pick = cost.argmin(0)
    log.info(
        "%s: ground and roofs from %s, and %.3f%% that no flight shows",
        survey.block,
        ", ".join(
            f"{view.flight.year} {100 * (pick == index).mean():.2f}%"
            for index, view in enumerate(survey.views)
        ),
        100 * (cost.min(0) >= _HIDDEN).mean(),
    )
    return pick


def _is_changed(survey: Survey, view: View) -> np.ndarray:
    """Where the ground around is not as the photo has it: something was built
    or cleared in between, so ``view`` says nothing of what is in shadow now."""
    first = survey.views[0]
    both = (first.seen & first.lit & view.seen & view.lit).astype(np.float32)
    apart = np.zeros(survey.box.shape, np.float32)
    if view is not first and not survey.site.structures.steady:
        colours = survey.grade(view, "colour").of(
            survey.light(view, "colour"), survey.box
        )
        colours -= survey.light(first, "colour")
        near = _GROUND_M / survey.box.metres
        known = np.maximum(blur(both, near), 1e-2)[..., None]
        apart = np.abs(blur(colours * both[..., None], near) / known).mean(-1)
    around = _AROUND_M / survey.box.metres
    share = np.maximum(blur(both, around), 1e-2)
    return blur(apart * both, around) / share > _OTHER


def _layers(survey: Survey, pick: np.ndarray) -> list[_Layer]:
    """What each view gives."""
    layers = []
    for index, view in enumerate(survey.views):
        grade = survey.grade(view, "colour")
        crowns, forest = survey.crowns(view, "colour")
        infrared = None
        if survey.sources.photo.has_infrared:
            tone, _ = survey.crowns(view, "infrared")
            infrared = survey.grade(view, "infrared"), tone
        layers.append(
            _Layer(
                view,
                grade,
                crowns,
                forest,
                infrared,
                _lift(grade.of(survey.light(view, "colour"), survey.box), view, survey),
                (blur((pick == index).astype(np.float32), 1.2) * view.there).astype(
                    np.float16
                ),
            )
        )
    return layers


def _lift(colours: np.ndarray, view: View, survey: Survey) -> np.ndarray:
    """The gain of each colour that gives the shadows of ``view`` the light of
    the sunlit ground around them. The sky lights them, so each colour has its
    own."""
    light = np.log(np.maximum(blur(colours, 1), 0) + _FLOOR)
    ground = view.seen & (view.solid == 0)
    sunny = (ground & view.lit).astype(np.float32)[..., None]

    def around(values: np.ndarray, metres: float) -> np.ndarray:
        found = blur(values, metres / survey.box.metres)
        return found.reshape(values.shape)

    def of_sun(values: np.ndarray) -> np.ndarray:
        """The ground beside a cell says it, or that farther away."""
        return around(values, _BESIDE_M) + _FEW * around(values, _SUN_M)

    darker = of_sun(light * sunny) / np.maximum(of_sun(sunny), 1e-4) - light
    known = ground & ~view.lit & ~survey.forest.there
    known &= around(sunny, _BESIDE_M)[..., 0] > _FEW
    # Red goes the darkest in a black shadow, so a limit would leave it blue, and
    # the light cells around it would make it look less dark than it is.
    black = view.dark > _BLACK
    known &= ~black | (darker.mean(-1) > _DARK * view.dark)
    most = np.where(black, np.inf, _MOST).astype(np.float32)[..., None]
    usual = np.repeat(view.dark[..., None], 3, -1)
    if known.sum() > _CELLS:
        middle = np.maximum(np.median(darker[known], 0), 0)
        usual = np.broadcast_to(middle, light.shape)
    if (shade := survey.shade(view)).any():
        # The colour of the others, and its own darkness.
        own = usual * (shade / np.maximum(usual.mean(-1), 1e-2))[..., None]
        usual = np.where(shade[..., None] > 0, own, usual)
    # The sun comes through a frame of steel: those cells say nothing.
    in_it = darker.mean(-1) > _DARK * usual.mean(-1)
    weight = (known & in_it).astype(np.float32)[..., None]
    by = around(darker.clip(0, most) * weight, _SAME_M) + _FEW * usual
    by /= around(weight, _SAME_M) + _FEW
    # No lighter than the ground around.
    by = np.minimum(by, np.maximum(darker + _LIGHTER, 0))
    shadow = blur((~view.lit).astype(np.float32), 1.5)[..., None]
    return np.exp(by * shadow).astype(np.float16)


def _lighter(light: np.ndarray, lift: np.ndarray) -> np.ndarray:
    return (light + _FLOOR) * lift - _FLOOR


def _filled(survey: Survey, layers: list[_Layer], box: Box) -> np.ndarray:
    """The colours on a tile, 0..255."""
    out = np.zeros((TILE, TILE, 3), np.float32)
    total = np.zeros((TILE, TILE, 1), np.float32)
    part = box.within(survey.area)
    for layer in layers:
        share, forest = (
            enlarged(values, survey.box, box)[..., None]
            for values in (layer.share, layer.forest)
        )
        if not (share := share.clip(0, 1)).any():
            continue
        colours = survey.upright(layer.view, "colour")[part].astype(np.float32) / 255
        colours = layer.grade.of(colours, box)
        crowns = layer.crowns.of(colours, box)
        colours = _lighter(colours, enlarged(layer.lift, survey.box, box))
        out += (colours + (crowns - colours) * forest).clip(0, 1) * share
        total += share
    return 255 * out / np.maximum(total, 1e-3)


def _ground(survey: Survey) -> tuple[np.ndarray, np.ndarray] | None:
    """The colours of the ground that is ``repainted``, 0..255, from that around it,
    and the share of each cell that takes them."""
    under, first = survey.repainted, survey.views[0]
    if not under.any():
        return None
    shown = first.seen & first.lit & (first.solid == 0) & ~survey.forest.there & ~under
    colours = 255 * survey.light(first, "colour")
    # What stands there has a shadow, which nothing else knows.
    bright = colours.mean(-1)
    beside = shown & (
        blur(under.astype(np.float32), _BESIDE_M / survey.box.metres) > _FEW
    )
    if beside.any():
        shown &= bright > _DIM * np.median(bright[beside])
    known = shown.astype(np.float32)[..., None]
    values = np.dstack([colours * known, known])
    near = blur(values, _BESIDE_M / survey.box.metres)
    near += _FEW * blur(values, _SUN_M / survey.box.metres)
    share = blur(under.astype(np.float32), 1.2)
    return near[..., :3] / np.maximum(near[..., 3:], 1e-4), share


def _filled_infrared(survey: Survey, layers: list[_Layer], box: Box) -> np.ndarray:
    """The near infrared on some cells, 0..255."""
    part = box.within(survey.box)
    out = np.zeros(box.shape, np.float32)
    total = np.zeros(box.shape, np.float32)
    for layer in layers:
        share = layer.share[part]
        if not share.any() or not layer.infrared:
            continue
        grade, tone = layer.infrared
        near = survey.upright(layer.view, "infrared")[part].astype(np.float32) / 255
        near = grade.of(near[..., None], box)
        crowns = tone.of(near, box)[..., 0]
        near = _lighter(near[..., 0], layer.lift[part].mean(-1))
        near += (crowns - near) * layer.forest[part]
        out += near.clip(0, 1) * share
        total += share
    return 255 * out / np.maximum(total, 1e-3)
