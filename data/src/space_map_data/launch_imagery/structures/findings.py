"""What must be the same in every window of a site.

How a building leans, where its shadow falls and how dark a flight has it come
from the pictures. Each window counts its own cells and buildings
(``measure``), and all of them together decide (``settled``).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np
from scipy import ndimage

from ..grid import blur, grey, shrunk
from . import shadows
from .config import Flight
from .files import MARGIN_M
from .leans import Edges, sure_leans
from .shade import covered, is_free, log_light

if TYPE_CHECKING:
    from .site import Site
    from .survey import Survey

log = logging.getLogger(__name__)

# Metres over the ground of a tree or a car, and metres that say how light the
# ground around a shadow is.
_GROWN_M, _SUN_M = 1, 40
# The cells of shadow that say how dark one is, and how dark most are.
_DARK_CELLS, _USUAL_DARK = 2000, 0.7
# Metres of height and cells of shadow that show whether a building was there,
# fewer where its edges leave no trace; and the share of the usual darkness
# under which that shadow is missing.
_TALL_M, _SHADOW_CELLS, _FEW_CELLS, _MISSING = 6, 100, 20, 0.3
# Metres beside a shadow that are likely the same kind of ground.
_BESIDE_M = 8
# The cells, and the log of light, that say which way a frame was flown.
_HEADING_CELLS, _HEADING_LIGHT = 500, 0.1
# The ways to fly a strip, as `Frames.shadow` takes them.
_WAYS = 1, -1, 0
# The steps that logs of light are counted in.
_STEPS = np.arange(-4, 4.01, 0.04)


@dataclass(frozen=True)
class Finding:
    """What is known of a flight."""

    # Metres east and north that each building leans for a metre of height, and
    # that its shadow falls.
    lean: np.ndarray
    shadow: np.ndarray
    # The buildings of the lidar that it does not show.
    gone: np.ndarray
    # How much darker a shadow is in each frame, as a log of light.
    dark: np.ndarray
    # The buildings whose lean is that of their own edges, or known by eye.
    sure: np.ndarray
    # How each frame was flown, as `Frames.shadow` takes it.
    heading: np.ndarray


def measure(survey: Survey) -> dict[str, np.ndarray]:
    """What a window says of its own cells and buildings, to add to that of the
    others."""
    count = len(survey.site.buildings)
    seen = shadows.Shadows.of(survey)
    raised = shadows.raised(survey, seen)
    solid = survey.standing(raised)
    edges = Edges.of(solid, survey.owner, count, survey.box)
    own = survey.site.homes == survey.site.built.index(survey.block)
    high = ndimage.maximum(solid, survey.owner, np.arange(count))
    rim = np.zeros(count, np.float32)
    for number in np.flatnonzero(own & (edges.tall > _TALL_M)):
        outline = survey.site.buildings[number]["geometry"]
        rim[number] = seen.rim(number, outline, max(shadows.RIM_M, high[number]))
    out = {
        "tall": edges.tall * own,
        "high": high * own,
        "raised": raised * own,
        "rim": rim,
    }
    for flight in survey.site.structures.flights:
        for name, values in _measured(survey, solid, edges, flight, own).items():
            out[f"{name}-{flight.year}"] = values
    return out


def _measured(
    survey: Survey,
    solid: np.ndarray,
    edges: Edges,
    flight: Flight,
    own: np.ndarray,
) -> dict[str, np.ndarray]:
    """The same of a flight. ``own`` says which buildings the window measures."""
    box, owner = survey.box, survey.owner
    sources, frames = survey.sources.flight(flight.year), survey.site.frames(flight)
    places = survey.site.places
    light = grey(shrunk(sources.read_photo(survey.area)[0], box.shape))
    _, there = sources.read_photo(box)
    lean, clear, steep = edges.fitted(
        light,
        there,
        frames.lean(*places).astype(np.float32),
        both=flight.seams is None,
    )
    out = {
        "lean": lean * own[:, None],
        "clear": clear & own,
        "steep": steep * own,
    }
    cover, _ = covered(solid, owner, lean, box, survey.relief)
    ground = there & is_free(cover, solid, owner, lean, box, 5)
    ground &= survey.heights < _GROWN_M
    light = log_light(light)
    inner = np.zeros(box.shape, bool)
    inner[survey.inner] = True

    fallen, found = [], []
    for way in _WAYS:
        shadow = frames.shadow(*places, np.full(len(frames.days), way))
        shadow = shadow.astype(np.float32)
        cover, whose = covered(solid, owner, shadow, box, survey.relief)
        lit = is_free(cover, solid, owner, shadow, box, 7)
        fallen.append(cover > 0)
        found.append(_shadows(survey, light, ground, lit, cover, whose, inner, own))
    out["dark"], out["shown"], out["cells"] = map(np.stack, zip(*found, strict=True))
    north, south, _ = fallen
    frame, inner = survey.frame(frames), inner & ground
    out["headings"] = np.stack(
        [
            _counted(light, frame, inner & one & ~other, len(frames.days))
            for one, other in ((north, south), (south, north))
        ]
    )
    return out


def _shadows(
    survey: Survey,
    light: np.ndarray,
    ground: np.ndarray,
    lit: np.ndarray,
    cover: np.ndarray,
    whose: np.ndarray,
    inner: np.ndarray,
    own: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """How much darker the shadow of each building is than sunlit ground around
    it: the cells of ``inner`` by ``_STEPS``, then the median beside the shadow
    and its cells, for the buildings of ``own`` alone."""
    sunny = (ground & lit).astype(np.float32)

    def darker(metres: float) -> tuple[np.ndarray, np.ndarray]:
        sigma = metres / survey.box.metres
        share = blur(sunny, sigma)
        sun = blur(light * sunny, sigma) / np.maximum(share, 1e-3)
        return sun - light, ground & (share > 0.02) & (whose >= 0)

    def inside(shadow: np.ndarray, cells: int) -> np.ndarray:
        return cv2.erode(shadow.astype(np.uint8), np.ones((cells, cells))) > 0

    count = len(own)
    # ``lit`` is some cells short, and the rim of a shadow is not all dark.
    wide, known = darker(_SUN_M)
    counts = _counted(wide, whose, known & inside(~lit, 11) & inner, count)
    near, known = darker(_BESIDE_M)
    known &= inside(cover > 0, 5) & (survey.owner < 0)
    known &= own[whose]
    shown, cells = np.zeros(count, np.float32), np.bincount(whose[known], None, count)
    numbers = np.flatnonzero(cells)
    if len(numbers):
        shown[numbers] = ndimage.median(near[known], whose[known], numbers)
    return counts, shown, cells


def _counted(
    values: np.ndarray, kind: np.ndarray, where: np.ndarray, kinds: int
) -> np.ndarray:
    """The cells of each kind by the step of their value."""
    steps = len(_STEPS) - 1
    step = ((values[where] - _STEPS[0]) / (_STEPS[1] - _STEPS[0])).astype(np.int64)
    at = kind[where].astype(np.int64) * steps + step.clip(0, steps - 1)
    counts = np.bincount(at, minlength=kinds * steps)
    return counts.reshape(kinds, steps).astype(np.int32)


def _median(counts: np.ndarray) -> float:
    """That of values counted by step."""
    below = np.concatenate([[0], np.cumsum(counts)])
    return float(np.interp(below[-1] / 2, below, _STEPS))


def settled(site: Site, evidence: Callable[[str], np.ndarray]) -> dict[int, Finding]:
    """What all windows say of each flight, by its year. ``evidence`` has the
    sum of what `measure` gave under a name."""
    out = {}
    for flight in site.structures.flights:
        out[flight.year] = _found(site, flight, evidence)
    reach = evidence("high") * np.max(
        [np.hypot(*way.T) for one in out.values() for way in (one.lean, one.shadow)], 0
    )
    if (far := reach > MARGIN_M).any():
        log.warning("windows cut the shadows of buildings %s", np.flatnonzero(far))
    return out


def _found(
    site: Site, flight: Flight, evidence: Callable[[str], np.ndarray]
) -> Finding:
    def of(name: str) -> np.ndarray:
        return evidence(f"{name}-{flight.year}")

    frames = site.frames(flight)
    frame = frames.number(*site.places)
    clear = of("clear") > 0
    if not flight.seams:
        # The pictures do not tell those of frames of steel.
        clear[[*site.towers, *site.by_eye(flight)]] = False
    if flight.orbit:
        clear[:] = False
    lean, trace = sure_leans(
        frames.lean(*site.places).astype(np.float32),
        of("lean"),
        clear,
        of("steep"),
    )
    heading = np.zeros(len(frames.days))
    for number, alone in enumerate(of("headings").swapaxes(0, 1)):
        if alone.sum(1).min() < _HEADING_CELLS:
            continue
        apart = _median(alone[1]) - _median(alone[0])
        if abs(apart) > _HEADING_LIGHT:
            heading[number] = np.sign(apart)
    way = np.array([_WAYS.index(one) for one in heading])[frame]
    at = way, np.arange(len(way))
    shadows, shown, cells = (of(name)[at] for name in ("dark", "shown", "cells"))

    def dark(there: np.ndarray) -> np.ndarray:
        """That of each frame, or of the whole flight where it has too few."""
        every = shadows[there].sum(0)
        few = every.sum() < _DARK_CELLS
        out = np.full(len(heading), _USUAL_DARK if few else _median(every))
        for number in np.unique(frame[there]):
            own = shadows[there & (frame == number)].sum(0)
            if own.sum() >= _DARK_CELLS:
                out[number] = _median(own)
        return np.maximum(out, 0).astype(np.float32)

    # The shadow of a frame of steel is as faint as none, and says nothing.
    walled = np.ones(len(way), bool)
    walled[list(site.towers)] = False
    usual = np.maximum(dark(walled)[frame], 0.2)
    gone = cells >= np.where(trace < 0, _FEW_CELLS, _SHADOW_CELLS)
    gone &= (shown / usual < _MISSING) & (trace < 1) & (evidence("tall") > _TALL_M)
    gone &= not flight.orbit
    for number, tower in site.towers.items():
        gone[number] = flight.year < tower.since
    darker = dark(~gone & walled)
    log.info(
        "%d: frames flown north %s and south %s, shadows %s darker, without the "
        "buildings %s",
        flight.year,
        np.flatnonzero(heading > 0),
        np.flatnonzero(heading < 0),
        ", ".join(f"{value:.2f}" for value in np.unique(darker)),
        np.flatnonzero(gone),
    )
    shadow = frames.shadow(*site.places, heading).astype(np.float32)
    sure = trace > 0
    sure[list(site.by_eye(flight))] = True
    return Finding(lean, shadow, gone, darker, sure, heading)
