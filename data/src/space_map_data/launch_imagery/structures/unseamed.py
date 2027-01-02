"""How a flight sees what stands, where nobody publishes its seams.

The buildings with a height in the lidar or on the map say it: with the right
lean the edges of their roofs lie on edges of the picture, and with the right
shadow the ground inside of them is the darker side. One building fits many
leans by chance, but it shares its own with those around it. A camera that flies
low has a lean that changes over the ground, as fast everywhere.
"""

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Self
from zoneinfo import ZoneInfo

import cv2
import numpy as np
import shapely
from scipy import ndimage, sparse

from ..grid import DEGREE_M, blur, grey, shrunk
from .config import Flight
from .frames import days_of
from .leans import Edges

if TYPE_CHECKING:
    from .survey import Survey

# The leans and the shadows to try, to the east and to the north, in metres for a
# metre of height.
STEP = 0.05
LEANS, SHADOWS = np.arange(-16, 17) * STEP, np.arange(-50, 51) * STEP
# The least shadow: a shorter one is the roof itself.
_LEAST_SHADOW = 0.15
# Metres of height that bound the classes that are blurred alike, as the place of
# a high edge is off by a share of its height.
_CLASSES_M = (4, 12, 35, np.inf)
# Cells of edge that a building needs, and from which more say no more. Then the
# height from which a longer shadow says no more.
_CELLS, _MANY_CELLS, _HIGH_M = 30, 400, 30
# Metres that the lidar has a cell off those around it, and the share of such cells
# from which an outline had trees: the building came later.
_ROUGH_M, _ROUGH = 0.3, 0.18
# The metres of height from which a building says more than others of its lean,
# and from how many times as much it says no more.
_PLAIN_M, _MOST = 10, 10
# How much steeper than usual one edge can count, and how much an edge that is
# dark on the wrong side can count against a shadow.
_STEEPEST, _WRONG = 1.5, -0.5
# How far around it a building listens to others, and a block to other blocks.
# Then how much more it listens to itself, and how much to the wider ground.
_NEAR_KM, _BLOCKS_KM = 0.25, 1.5
_ITSELF, _WIDE, _WIDE_KM, _LEAST = 3, 0.1, 1, 0.01
# How fast a lean can change for each kilometre to the east and to the north. A
# scanner has none along its strip, and a whole exposure as much both ways.
_SLOPES = [
    (step * STEP, step * STEP * both) for both in (0, 1) for step in range(both, 17)
]
# How far apart leans are that are not alike, and how many of those this near a
# lean must be alike to it. Beside a seam most of them can be of the other side.
_ODD, _AROUND_KM, _ALIKE = 0.3, 0.5, 3
# How much better than the best leans away from it the right one must fit.
_CLEAR, _AWAY = 1.15, 3


def scored(survey: Survey, flight: Flight) -> tuple[np.ndarray, np.ndarray]:
    """How well each of ``LEANS`` fits the buildings of the block, building by
    building, and each of ``SHADOWS`` all of them. East is first."""
    site, box = survey.site, survey.box
    own = site.homes == site.built.index(survey.block)
    owner, measured = survey.owner, survey.measured
    mapped = np.array([row["height"] or 0 for row in site.buildings], np.float32)
    mapped[np.unique(owner[(owner >= 0) & (measured > 0)])] = 0
    edges = Edges.of(survey.standing(mapped), owner, len(own), box)
    photo = survey.sources.flight(flight.year)
    light = np.log1p(grey(shrunk(photo.read_photo(survey.area)[0], box.shape)))
    _, there = photo.read_photo(box)
    sure = ndimage.binary_erosion(there, iterations=5, border_value=1)
    leans = np.zeros((len(own), len(LEANS), len(LEANS)), np.float32)
    shadows = np.zeros((len(own), len(SHADOWS), len(SHADOWS)), np.float32)
    enough = own & (edges.count >= _CELLS)
    heights = np.array(survey.heights)
    rough = np.abs(heights - cv2.medianBlur(heights, 5)) > _ROUGH_M
    inside = np.bincount(owner[owner >= 0], minlength=len(own))
    enough &= np.bincount(owner[rough & (owner >= 0)], None, len(own)) < _ROUGH * inside
    # The beams of a tower are too thin, and what is bare has no roof.
    enough[list(site.towers)] = False
    enough &= [row["id"] not in site.structures.bare for row in site.buildings]
    for low, high in pairwise(_CLASSES_M):
        cells = enough[edges.owner] & (edges.height > low) & (edges.height <= high)
        if not cells.any():
            continue
        off = np.median(edges.height[cells]) * STEP / 2 / box.metres
        fit = _Fit.of(edges, cells, light, sure, max(off, 0.7))
        for at in np.ndindex(leans.shape[1:]):
            steep = np.abs(fit.across(LEANS[at[0]], LEANS[at[1]]))
            leans[:, *at] += fit.summed(np.minimum(steep, _STEEPEST), len(own))
        for at in np.ndindex(shadows.shape[1:]):
            east, north = SHADOWS[at[0]], SHADOWS[at[1]]
            if np.hypot(east, north) < _LEAST_SHADOW:
                continue
            darker = np.clip(-fit.across(east, north), _WRONG, _STEEPEST)
            shadows[:, *at] += fit.summed(darker, len(own))
    leans -= np.median(leans, (1, 2), keepdims=True)
    leans /= leans.std((1, 2), keepdims=True).clip(1e-6)
    # A high one says it more exactly, and it is worse to have that one wrong.
    leans *= np.sqrt(np.clip(edges.tall / _PLAIN_M, 1, _MOST))[:, None, None]
    many = np.sqrt(np.minimum(edges.count, _MANY_CELLS))
    tall = many * np.sqrt(np.minimum(edges.tall, _HIGH_M)) / edges.count.clip(1)
    return leans[own].clip(0), np.einsum("i,ijk->jk", tall, shadows.clip(0))


@dataclass(frozen=True)
class _Fit:
    """Edges of roofs on a picture."""

    edges: Edges
    cells: np.ndarray
    # How steep the picture is to the east and to the south.
    slopes: tuple[np.ndarray, np.ndarray]

    @classmethod
    def of(
        cls,
        edges: Edges,
        cells: np.ndarray,
        light: np.ndarray,
        sure: np.ndarray,
        sigma: float,
    ) -> Self:
        picture = blur(light, sigma)
        # A blur makes an edge less steep.
        scale = sure * np.float32(sigma / 0.7)
        slopes = [ndimage.sobel(picture, axis) * scale for axis in (1, 0)]
        return cls(edges, np.flatnonzero(cells), (slopes[0], slopes[1]))

    def across(self, east: float, north: float) -> np.ndarray:
        """How steeply the light rises into each roof, where a top lies so many
        metres off its foot for a metre of height."""
        edges, box, cells = self.edges, self.edges.box, self.cells
        height = edges.height[cells]
        east, north = box.to_chart(np.array([east, north]))
        columns = edges.columns[cells] + height * east / (box.metres * box.shrink)
        rows = edges.rows[cells] - height * north / box.metres
        # OpenCV takes no more than 32767 columns.
        wide = -(-len(cells) // 1000), 1000
        places = [np.resize(at.astype(np.float32), wide) for at in (columns, rows)]
        right, down = (
            cv2.remap(slope, places[0], places[1], cv2.INTER_LINEAR).ravel()[
                : len(cells)
            ]
            for slope in self.slopes
        )
        return right * edges.east[cells] + down * edges.south[cells]

    def summed(self, values: np.ndarray, buildings: int) -> np.ndarray:
        return np.bincount(self.edges.owner[self.cells], values, buildings)


@dataclass(frozen=True)
class Unseamed:
    """The same as ``Frames`` for such a flight, as one frame."""

    flight: Flight
    # The places in degrees that say how things lean around them, with how far
    # east and north, and how fast that changes for each kilometre.
    leans: np.ndarray
    slope: np.ndarray
    # The same for shadows, which do not change around them.
    shadows: np.ndarray

    @classmethod
    def settled(
        cls,
        flight: Flight,
        places: np.ndarray,
        leans: np.ndarray,
        blocks: np.ndarray,
        shadows: np.ndarray,
        known: np.ndarray,
    ) -> Self:
        """From what `scored` gave for the buildings at ``places`` and for the
        blocks with their middles at ``blocks``. ``known`` has places whose lean
        is known, as in ``leans``, whatever the pictures say there."""
        says = leans.any((1, 2))
        places, leans = places[says], leans[says]
        found, sure = np.zeros((0, 2)), np.zeros(0, bool)
        slope = np.zeros(2)
        if len(places):
            west = _west(flight, places)
            pooled = [_pooled(leans, places, _NEAR_KM, one, west) for one in _SLOPES]
            best = int(np.argmax([one.max((1, 2)).sum() for one in pooled]))
            slope = np.array(_SLOPES[best])
            found, sure = _peaks(pooled[best], LEANS)
            sure &= ~_odd(found, sure, places, west)
            if not sure.any():
                slope = np.zeros(2)
        falls, dark = _peaks(_pooled(shadows, blocks, _BLOCKS_KM, (0, 0)), SHADOWS)
        if flight.shadows:
            blocks, falls = np.hsplit(np.array(flight.shadows), 2)
            dark = np.ones(len(falls), bool)
        if not (sure.any() or len(known)) or not dark.any():
            raise ValueError(
                f"the buildings do not say how those of {flight.year} lean"
            )
        sure &= ~(places[:, None] == known[:, :2]).all(-1).any(1)
        return cls(
            flight,
            np.concatenate([known, np.hstack([places, found])[sure]]),
            slope,
            np.hstack([blocks, falls])[dark],
        )

    @property
    def days(self) -> np.ndarray:
        """The first and the last time of the one frame."""
        day = datetime.fromisoformat(self.flight.day).replace(tzinfo=ZoneInfo("UTC"))
        return np.array([[days_of(day), days_of(day) + 1]])

    def number(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        return np.zeros(np.broadcast(lon, lat).shape, np.int64)

    def lean(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        places = np.stack([lon, lat], -1)
        near = np.empty((*places.shape[:-1], 4))
        sides, west = _west(self.flight, self.leans), _west(self.flight, places)
        if missing := set(west.flat) - set(sides):
            side = "west" if missing.pop() else "east"
            raise ValueError(
                f"no building says how those {side} of the seam of "
                f"{self.flight.year} lean"
            )
        for side in np.unique(west):
            known, here = self.leans[sides == side], west == side
            near[here] = known[_nearest(known, *places[here].T)]
        return near[..., 2:] + _apart(near[..., :2], places) * self.slope

    def shadow(
        self, lon: np.ndarray, lat: np.ndarray, heading: np.ndarray
    ) -> np.ndarray:
        """That of the pictures, whatever the ``heading``."""
        return self.shadows[_nearest(self.shadows, lon, lat), 2:]


def _apart(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """Kilometres east and north from one place to another."""
    across = np.cos(np.radians(first[..., 1]))
    return (
        (second - first)
        * np.stack([across, np.ones_like(across)], -1)
        * (DEGREE_M / 1000)
    )


def _west(flight: Flight, places: np.ndarray) -> np.ndarray:
    """Which places in degrees are west of the seam that is known of ``flight``."""
    if not flight.split:
        return np.zeros(places.shape[:-1], bool)
    lon, lat = np.array(flight.split).T
    return places[..., 0] < np.interp(places[..., 1], lat, lon)


def _nearest(known: np.ndarray, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """The index of the place in the first columns of ``known`` that is nearest
    to each."""
    across = np.cos(np.radians(known[0, 1]))
    tree = shapely.STRtree(shapely.points(known[:, 0] * across, known[:, 1]))
    return np.asarray(tree.nearest(shapely.points(lon * across, lat)))


def _pooled(
    scores: np.ndarray,
    places: np.ndarray,
    near_km: float,
    slope: tuple[float, float],
    west: np.ndarray | None = None,
) -> np.ndarray:
    """The scores of each place with those around it on its side of the seam, each of
    them for the lean that it has when the place has the one of the score."""
    side = scores.shape[1]
    flat = scores.reshape(len(scores), -1)
    out = np.empty_like(scores)
    corners = np.array([(0, 0), (0, 1), (1, 0), (1, 1)])
    for number, place in enumerate(places):
        apart = _apart(place, places)
        far = np.hypot(*apart.T)
        weight = np.exp(-((far / near_km) ** 2) / 2)
        weight += _WIDE * np.exp(-((far / _WIDE_KM) ** 2) / 2)
        if west is not None:
            weight[west != west[number]] = 0
        near = np.flatnonzero(weight > _LEAST)
        # Between two steps both have a share. Those as many steps off are summed
        # together: a town has millions of pairs.
        whole, part = np.divmod(apart[near] * np.array(slope) / STEP, 1)
        share = np.where(corners, part[:, None], 1 - part[:, None]).prod(-1)
        share *= weight[near, None]
        off = whole[:, None].astype(int) + corners
        kept = (share > 0) & (np.abs(off) < side).all(-1)
        steps, row = np.unique((off[kept] + side) @ (2 * side, 1), return_inverse=True)
        column = np.broadcast_to(near[:, None], kept.shape)[kept]
        shares = sparse.csr_matrix(
            (share[kept].astype(np.float32), (row, column)), (len(steps), len(flat))
        )
        total = np.zeros((3 * side, 3 * side), np.float32)
        for step, one in zip(
            steps.tolist(), (shares @ flat).reshape(-1, side, side), strict=True
        ):
            down, right = (2 * side - by for by in divmod(step, 2 * side))
            total[down : down + side, right : right + side] += one
        out[number] = _ITSELF * scores[number] + total[side:-side, side:-side]
    return out


def _odd(
    found: np.ndarray, sure: np.ndarray, places: np.ndarray, side: np.ndarray
) -> np.ndarray:
    """The leans with too few alike among the ``sure`` ones around them on their
    ``side``."""
    out = np.zeros(len(found), bool)
    for number, place in enumerate(places):
        near = sure & (np.hypot(*_apart(place, places).T) < _AROUND_KM)
        near &= side == side[number]
        near[number] = False
        alike = np.hypot(*(found[near] - found[number]).T) < _ODD
        out[number] = alike.sum() < min(_ALIKE, len(alike))
    return out


def _peaks(scores: np.ndarray, steps: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where each of the scores is highest, between the steps too, and whether
    that is clear."""
    out, clear = np.zeros((len(scores), 2)), np.zeros(len(scores), bool)
    for number, score in enumerate(scores):
        score = blur(score, 0.7)
        # One that rises up to the edge has its peak past it.
        inside = np.pad(np.ones(np.subtract(score.shape, 4), bool), 2)
        inside &= score == ndimage.maximum_filter(score, 3)
        away = np.where(inside, score, 0)
        at = np.unravel_index(away.argmax(), score.shape)
        away[tuple(slice(max(one - _AWAY, 0), one + _AWAY + 1) for one in at)] = 0
        clear[number] = inside[at] and score[at] > _CLEAR * away.max()
        for axis, one in enumerate(at):
            line = np.moveaxis(score, axis, 0)[:, at[1 - axis]]
            before, there, after = line[one - 1 : one + 2] if inside[at] else line[:3]
            bend = max(2 * there - before - after, 1e-6)
            shift = np.clip((after - before) / (2 * bend), -1, 1)
            out[number, axis] = steps[one] + shift * STEP
    return out, clear
