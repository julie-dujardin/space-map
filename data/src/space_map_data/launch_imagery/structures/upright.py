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

from ..grid import TILE, Box, blur, enlarged, ramp, shrunk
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
# Metres of sunlit ground that say how light a shadow can become.
_SUN_M = 40


@dataclass(frozen=True)
class _Layer:
    """What a flight gives, on the cells of the survey."""

    view: View
    grade: Grade
    infrared: Grade
    # What goes on top for its forest, and the share of each cell that takes it.
    crowns: Tone
    infrared_crowns: Tone
    forest: np.ndarray
    # The gain that takes a shadow out, and how much of its blue goes.
    lift: np.ndarray
    fade: np.ndarray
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
        folder / kind / "{}_{}.tif".format(*block) for kind in ("colour", "infrared")
    ]


def _straighten(survey: Survey) -> None:
    first = survey.views[0]
    photo = first.sources
    pick = _best(survey)
    changed = (pick > 0) | (first.solid > 0) | ~first.lit
    changed = cv2.dilate(changed.astype(np.uint8), np.ones((7, 7))) > 0
    block = block_box(survey.block, survey.area.level)
    coarse = block.at(photo.photo.edge_level)
    colours = photo.block(*survey.block)
    infrared, _ = photo.read_infrared(coarse)
    if changed[survey.inner].any():
        tint, layers = _layers(survey, pick)
        x0, y0, x1, y1 = block.tiles()
        tiles = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
        for x, y in tiles:
            box = Box.of_tiles(block.level, x, y, x, y)
            cells = box.at(survey.box.level)
            new = changed[cells.within(survey.box)]
            if not new.any():
                continue
            part = colours[box.within(block)]
            fine = np.repeat(np.repeat(new, 2, 0), 2, 1)
            part[fine, :3] = _filled(survey, layers, tint, box)[fine]
            # The infrared can be coarser than the cells.
            there = box.at(coarse.level)
            part = infrared[there.within(coarse)]
            near = shrunk(_filled_infrared(survey, layers, cells), there.shape)
            touched = shrunk(new.astype(np.float32), there.shape) > 0
            part[touched] = near[touched]
    green = shrunk(colours[..., 1], coarse.shape)
    bands = np.rint(np.stack([green, infrared])).clip(0, 255).astype(np.uint8)
    path, infrared_path = _paths(survey.site, survey.block)
    write_block(path, colours.transpose(2, 0, 1), block)
    write_block(infrared_path, bands, coarse)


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


def _layers(survey: Survey, pick: np.ndarray) -> tuple[np.ndarray, list[_Layer]]:
    """The hue of sunlit ground around each cell, and the layer of each view."""
    first = survey.views[0]
    clear = (first.seen & first.lit).astype(np.float32)
    sigma = _SUN_M / survey.box.metres
    share = np.maximum(blur(clear, sigma), 1e-2)[..., None]
    sun = blur(survey.light(first, "colour") * clear[..., None], sigma) / share
    goal = np.maximum(sun.mean(-1), 0.02)
    layers = []
    for index, view in enumerate(survey.views):
        grade = survey.grade(view, "colour")
        light = grade.of(survey.light(view, "colour"), survey.box).mean(-1)
        dark = blur((~view.lit).astype(np.float32), 1.5)
        # To the light of the sunlit ground around it, and no further.
        gain = 0.95 * goal / np.maximum(blur(light, 3), 0.02)
        gain = np.clip(gain, 1, np.exp(1.3 * view.dark))
        crowns, forest = survey.crowns(view, "colour")
        infrared_crowns, _ = survey.crowns(view, "infrared")
        layers.append(
            _Layer(
                view,
                grade,
                survey.grade(view, "infrared"),
                crowns,
                infrared_crowns,
                forest,
                (1 + (gain - 1) * dark).astype(np.float16),
                (0.7 * dark * ramp(gain, 1, 1.4)).astype(np.float16),
                (blur((pick == index).astype(np.float32), 1.2) * view.there).astype(
                    np.float16
                ),
            )
        )
    return sun / goal[..., None], layers


def _filled(
    survey: Survey, layers: list[_Layer], tint: np.ndarray, box: Box
) -> np.ndarray:
    """The colours on a tile, 0..255."""
    out = np.zeros((TILE, TILE, 3), np.float32)
    total = np.zeros((TILE, TILE, 1), np.float32)
    part = box.within(survey.area)
    hue = enlarged(tint, survey.box, box)
    for layer in layers:
        lift, fade, share, forest = (
            enlarged(values, survey.box, box)[..., None]
            for values in (layer.lift, layer.fade, layer.share, layer.forest)
        )
        if not (share := share.clip(0, 1)).any():
            continue
        colours = survey.upright(layer.view, "colour")[part].astype(np.float32) / 255
        colours = layer.grade.of(colours, box)
        crowns = layer.crowns.of(colours, box)
        colours *= lift
        plain = colours.mean(-1, keepdims=True) * hue
        colours += (plain - colours) * fade
        out += (colours + (crowns - colours) * forest).clip(0, 1) * share
        total += share
    return np.rint(255 * out / np.maximum(total, 1e-3)).clip(0, 255).astype(np.uint8)


def _filled_infrared(survey: Survey, layers: list[_Layer], box: Box) -> np.ndarray:
    """The near infrared on some cells, 0..255."""
    part = box.within(survey.box)
    out = np.zeros(box.shape, np.float32)
    total = np.zeros(box.shape, np.float32)
    for layer in layers:
        share = layer.share[part]
        if not share.any():
            continue
        near = survey.upright(layer.view, "infrared")[part].astype(np.float32) / 255
        near = layer.infrared.of(near[..., None], box)
        crowns = layer.infrared_crowns.of(near, box)[..., 0]
        near = near[..., 0] * layer.lift[part]
        near += (crowns - near) * layer.forest[part]
        out += near.clip(0, 1) * share
        total += share
    return 255 * out / np.maximum(total, 1e-3)
