"""The dome of a building, from the points of the lidar on it.

A dome is a part of a ball. Of the points over an outline, the ball is looked for
that has the most of those over its own ground. Its rim can be anywhere on the
upper half of the ball.
"""

import math
from dataclasses import dataclass
from typing import Self

import numpy as np
from shapely import Point, Polygon
from shapely.affinity import translate

# Metres that a point can be off the ball, and more for a large one: its share of
# the radius.
_OFF_M, _OFF = 0.2, 0.02
# Metres of the least and the greatest radius of a ball, and of the least height
# of a dome.
_RADIUS_M, _HIGH_M = (1.5, 40), 1.4
# What a point off the ball counts beside one on it. None can be over a dome, but
# through its open slot the lidar sees what is in it.
_OVER, _IN = 3, 0.75
# The shutters of a dome with at least so many metres of radius can stand this share
# of it over the ball. Its own rim is this near to the middle of the ball at least: a
# lower one can be a roof with many sides.
_LARGE_M, _SHUTTERS, _DEEP = 8, 0.17, 0.95
# Only the highest point counts on each square of so many metres: others are on
# the walls, or on what is inside.
_CELL_M = 0.5
# The balls to try, the points that they are tried on, and the balls that are
# fitted again to their own points.
_TRIES, _SOME, _FITS = 4000, 2000, 8
# The least points on a dome, less those off it, and their share of all. One that
# is not so high can be the ridge of a roof, and needs more.
_POINTS, _SHARE, _LOW_M, _LOW_SHARE = 30, 0.4, 3, 0.6
# Metres that a rim can be past the outline.
_PAST_M = 1
# The least share of the radius of an outline that a dome on the whole of it has.
_WHOLE = 0.93
# The rims to try, as shares of the radius of the ball. Within the first a dome
# is too flat to be told from a roof.
_RIMS = np.linspace(0.75, 1, 11)


@dataclass(frozen=True)
class Dome:
    """The top of a ball, on the plane, in metres."""

    middle: tuple[float, float]
    # Of its rim.
    radius: float
    # The heights of its rim and of its top.
    spring: float
    top: float

    @property
    def ball(self) -> float:
        """The radius of the ball."""
        height = self.top - self.spring
        return (self.radius**2 + height**2) / (2 * height)

    @property
    def ground(self) -> Polygon:
        return Point(self.middle).buffer(self.radius, quad_segs=8)

    @classmethod
    def of(
        cls,
        outline: Polygon,
        places: np.ndarray,
        heights: np.ndarray,
        *,
        whole: bool = False,
    ) -> Self | None:
        """The dome among the points of a building, if there is one. ``places``
        and the ``outline`` are on the plane. ``whole`` says that there is one, as
        wide as the outline: its shutters can stand far off the ball."""
        radius = math.sqrt(outline.area / math.pi)
        if whole:
            return cls._found(outline, places, heights, least=_WHOLE * radius)
        found = cls._found(outline, places, heights)
        if found or radius < _LARGE_M:
            return found
        found = cls._found(outline, places, heights, over=_SHUTTERS)
        if not found or found.radius < max(_LARGE_M, _DEEP * found.ball):
            return None
        return found

    @classmethod
    def _found(
        cls,
        outline: Polygon,
        places: np.ndarray,
        heights: np.ndarray,
        *,
        over: float = 0,
        least: float = 0,
    ) -> Self | None:
        """The dome, if points can be ``over`` it by this share of its radius. With a
        ``least`` radius, there is one."""
        down = np.argsort(-heights)
        cells = np.floor(places[down] / _CELL_M)
        points = np.column_stack([places, heights])
        points = points[down[np.unique(cells, axis=0, return_index=True)[1]]]
        if len(points) < _POINTS:
            return None
        start = points.mean(0)
        points = points - start
        room = translate(outline.buffer(_PAST_M), *-start[:2])
        chance = np.random.default_rng(0)
        some = points[chance.permutation(len(points))[:_SOME]]
        balls = _balls(some[_groups(some[:, :2], chance)])
        worth = np.array([_worth(ball, some, room, over, least)[0] for ball in balls])
        found = [
            (*_worth(ball, points, room, over, least), ball)
            for first in balls[np.argsort(-worth)[:_FITS]]
            for ball in _again(first, points, room, over, least)
        ]
        if not found:
            return None
        worth, rim, (*middle, radius) = max(found, key=lambda one: one[0])
        under = np.hypot(*(points[:, :2] - middle[:2]).T) < rim * radius
        rise = radius * np.sqrt(1 - rim**2)
        share = _LOW_SHARE if radius - rise < _LOW_M else _SHARE
        enough = -np.inf if least else max(_POINTS, share * under.sum())
        if worth < enough or not np.isfinite(worth):
            return None
        x, y, up = start + middle
        return cls(
            (float(x), float(y)),
            float(rim * radius),
            float(up + rise),
            float(up + radius),
        )


def _groups(places: np.ndarray, chance: np.random.Generator) -> np.ndarray:
    """Fours of points to try a ball on, from close ones to those far apart: a dome
    can be small on its building."""
    count = len(places)
    apart = np.linalg.norm(places[:, None] - places, axis=2)
    nearest = apart.argsort(1)
    first = chance.integers(count, size=(_TRIES, 1))
    reach = np.exp(
        chance.uniform(np.log(min(_POINTS, count)), np.log(count), first.shape)
    )
    others = (chance.random((_TRIES, 3)) * reach).astype(int)
    return np.hstack([first, nearest[first, others]])


def _off(ball: np.ndarray, points: np.ndarray) -> np.ndarray:
    """How far points are over the ball: its middle, then its radius. In units of
    what they can be."""
    apart = np.linalg.norm(points - ball[:3], axis=1) - ball[3]
    return apart / (_OFF_M + _OFF * ball[3])


def _worth(
    ball: np.ndarray, points: np.ndarray, room: Polygon, over: float, least: float
) -> tuple[float, float]:
    """How many points are on the dome of a ball, less those off it, with the rim
    in the ``room`` that is best for it, of the ``least`` radius or more. Those
    ``over`` it by up to this share of its radius say nothing."""
    off, radius = _off(ball, points), ball[3]
    counts = np.where(off > 1, -_OVER, np.where(off < -1, -_IN, 1))
    shutters = over * radius / (_OFF_M + _OFF * radius)
    counts = np.where((off > 1) & (off < shutters), 0, counts)
    # The wall under a rim that hangs over it says nothing. On a dome that is known,
    # it would let a ball float over all points.
    wall = -_IN if least else 0
    counts = np.where(points[:, 2] < ball[2] - _OFF_M, wall, counts)
    far = np.hypot(*(points[:, :2] - ball[:2]).T) / radius
    sums = (counts * (far < _RIMS[:, None])).sum(1)
    middle = Point(ball[:2])
    free = room.exterior.distance(middle) if room.contains(middle) else 0
    flat = radius * (1 - np.sqrt(1 - _RIMS**2)) < _HIGH_M
    sums[flat | (_RIMS * radius > free) | (_RIMS * radius < least)] = -np.inf
    best = int(sums.argmax())
    return float(sums[best]), float(_RIMS[best])


def _again(
    ball: np.ndarray, points: np.ndarray, room: Polygon, over: float, least: float
) -> list[np.ndarray]:
    """``ball``, and what fits its own points better and better."""
    out = [ball]
    for _ in range(4):
        rim = _worth(ball, points, room, over, least)[1]
        far = np.hypot(*(points[:, :2] - ball[:2]).T)
        own = (np.abs(_off(ball, points)) < 1) & (far < rim * ball[3])
        if own.sum() < _POINTS:
            break
        better = _balls(points[own][None])
        if not len(better):
            break
        ball = better[0]
        out.append(ball)
    return out


def _balls(groups: np.ndarray) -> np.ndarray:
    """The ball that fits each group of points best, for those that have one of a
    usual size."""
    ones = np.ones((*groups.shape[:2], 1))
    found = np.linalg.pinv(np.concatenate([2 * groups, ones], 2)) @ (
        (groups**2).sum(2, keepdims=True)
    )
    middles, rest = found[:, :3, 0], found[:, 3, 0]
    radius = np.sqrt(np.maximum(rest + (middles**2).sum(1), 0))
    least, most = _RADIUS_M
    usual = (radius > least) & (radius < most)
    return np.column_stack([middles, radius])[usual]
