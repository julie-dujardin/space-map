"""The meshes of what stands: roofs that show the photo, walls and beams."""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np
import shapely
from PIL import Image
from shapely import Point, Polygon
from shapely.affinity import rotate, translate

from ..grid import to_linear
from .config import Cone, Cross, SolarTelescope, Tower, WaterTower
from .domes import Dome
from .terrain import Terrain

# Walls go this far under the lowest ground at their ends, which is not level
# between them.
_SUNK_M = 6
# The frame of a mast has no more: they would be too low to see.
_MOST_STAGES = 60
_QUAD = np.array([(0, 1, 2), (0, 2, 3)])
# Where on its picture each corner of a wall is.
_CORNERS = np.array([(0, 1), (1, 1), (1, 0), (0, 0)], np.float64)

# Metres over the sea at places on the plane.
Heights = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True)
class Draped:
    """A mesh that shows the photo of the ground."""

    points: np.ndarray
    normals: np.ndarray
    # The longitudes and the latitudes that its points show.
    lon: np.ndarray
    lat: np.ndarray
    triangles: np.ndarray


@dataclass(frozen=True)
class Painted:
    """A mesh of one linear colour, or of a picture."""

    points: np.ndarray
    normals: np.ndarray
    colour: np.ndarray
    triangles: np.ndarray
    picture: Image.Image | None = None
    # Where on the picture its points are, from 0 to 1.
    spots: np.ndarray | None = None


@dataclass
class Thing:
    """What a tile has whole or not at all."""

    # Its longitude and latitude on the map.
    place: tuple[float, float]
    # Square metres of ground, and metres of height.
    area: float
    height: float
    # Whether it casts a live shadow: the photo has none of it.
    casts: bool = True
    draped: list[Draped] = field(default_factory=list)
    painted: list[Painted] = field(default_factory=list)


def paint(red: float, green: float, blue: float) -> np.ndarray:
    """The linear colour of an sRGB one, 0..1."""
    return to_linear(255 * np.array((red, green, blue)))


STEEL, WHITE = paint(0.55, 0.55, 0.55), paint(0.82, 0.82, 0.8)
CONCRETE = paint(0.8, 0.78, 0.74)
_MAST = paint(0.8, 0.8, 0.8)


def polygons(shape: shapely.Geometry) -> list[Polygon]:
    parts = shapely.get_parts(shape)
    return [part for part in parts if isinstance(part, Polygon) and not part.is_empty]


def roof(terrain: Terrain, outline: Polygon, heights: Heights) -> Draped:
    """A face on ``outline``, seen from above."""
    faces = shapely.constrained_delaunay_triangles(outline)
    corners = shapely.get_coordinates(
        [shapely.geometry.polygon.orient(face) for face in polygons(faces)]
    )
    points, triangles = np.unique(
        corners.reshape(-1, 4, 2)[:, :3].reshape(-1, 2), axis=0, return_inverse=True
    )
    return Draped(
        terrain.placed(points, heights(points)),
        np.tile((0.0, 1.0, 0.0), (len(points), 1)),
        *terrain.shown(points),
        triangles.reshape(-1, 3),
    )


def sides(
    terrain: Terrain,
    outline: Polygon,
    foot: float,
    heights: Heights,
    colour: np.ndarray,
    picture: Callable[[np.ndarray, np.ndarray], Image.Image | None] | None = None,
) -> list[Painted]:
    """The walls of ``outline``, whose outer ring is anticlockwise, with the
    ``picture`` of each outer one from a corner to the next."""
    out, plain = [], []
    for number, ring in enumerate((outline.exterior, *outline.interiors)):
        corners = np.asarray(ring.coords)
        for start, end in pairwise(corners):
            edge = np.stack([start, end])
            tops = heights(edge)
            shown = picture(start, end) if picture and number == 0 else None
            if shown:
                wall = _wall(terrain, edge, np.full(2, foot), tops)
                out.append(Painted(*wall, np.ones(3), _QUAD, shown, _CORNERS))
                tops = np.full(2, foot)
            low = np.minimum(terrain.ground(edge), foot) - _SUNK_M
            plain.append(_wall(terrain, edge, low, tops))
    points, normals = (np.concatenate(part) for part in zip(*plain, strict=True))
    return [*out, Painted(points, normals, colour, _quads(len(plain)))]


def _wall(
    terrain: Terrain, edge: np.ndarray, low: np.ndarray, high: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The points of a quad and their normals."""
    east, north = edge[1] - edge[0]
    normal = np.array([north, 0, east]) / math.hypot(east, north)
    points = terrain.placed(
        np.concatenate([edge, edge[::-1]]), np.concatenate([low, high[::-1]])
    )
    return points, np.tile(normal, (4, 1))


def _quads(count: int) -> np.ndarray:
    return (np.arange(count)[:, None, None] * 4 + _QUAD).reshape(-1, 3)


def beams(
    terrain: Terrain,
    starts: np.ndarray,
    ends: np.ndarray,
    width: float,
    colour: np.ndarray,
) -> Painted:
    """Square bars between places in metres east, north and over the sea."""
    starts, ends = np.atleast_2d(starts), np.atleast_2d(ends)
    along = ends - starts
    along /= np.linalg.norm(along, axis=1)[:, None]
    side = np.cross(along, (0, 0, 1))
    length = np.linalg.norm(side, axis=1)[:, None]
    side = np.where(length < 1e-3, (1, 0, 0), side / np.maximum(length, 1e-3))
    other = np.cross(along, side)
    points, normals = [], []
    for out, across in (
        (side, other),
        (other, -side),
        (-side, -other),
        (-other, side),
    ):
        near, far = (out - across) * width / 2, (out + across) * width / 2
        points.append(
            np.stack([starts + near, starts + far, ends + far, ends + near], 1)
        )
        normals.append(np.repeat(out[:, None], 4, 1))
    corners = np.concatenate(points).reshape(-1, 3)
    east, north, up = np.concatenate(normals).reshape(-1, 3).T
    return Painted(
        terrain.placed(corners[:, :2], corners[:, 2]),
        np.stack([east, up, -north], 1),
        colour,
        _quads(len(corners) // 4),
    )


def framework(
    terrain: Terrain, outline: Polygon, foot: float, height: float, tower: Tower
) -> list[Painted]:
    """A square tower of beams on the box around ``outline``."""
    corners = np.asarray(shapely.minimum_rotated_rectangle(outline).exterior.coords)[:4]
    middle = corners.mean(0)
    side = math.dist(corners[0], corners[1])
    tapers = tower.taper < 1
    stages = max(6, round(height / (side * (0.55 if tapers else 0.9))))
    stages = min(stages, _MOST_STAGES)
    share = np.arange(stages + 1) / stages
    if tapers:
        share = np.sort(1 - (1 - share) ** 1.5)
    width = min(0.9 if tapers else 1.1, side / 3)

    def leg(number: int, share: np.ndarray) -> np.ndarray:
        """Places on a leg, from its foot at 0 to its top at 1."""
        out = corners[number % 4] - middle
        flat = middle + out * (1 - share[:, None] * (1 - tower.taper))
        return np.column_stack([flat, foot + share * height])

    legs, rails, braces = [], [], []
    for number in range(4):
        here, there = leg(number, share), leg(number + 1, share)
        legs.append((here[0] - (0, 0, _SUNK_M), here[-1]))
        rails += zip(here[1:], there[1:], strict=True)
        braces += zip(here[:-1], there[1:], strict=True)
        braces += zip(there[:-1], here[1:], strict=True)
    out = [
        beams(terrain, *np.array(bars).transpose(1, 0, 2), width * scale, STEEL)
        for bars, scale in ((legs, 1), (rails, 0.6), (braces, 0.5))
    ]
    if tower.mast:
        top = np.array([*middle, foot + height])
        out.append(beams(terrain, top, top + (0, 0, tower.mast), 1.5, _MAST))
    return out


def crossed(
    terrain: Terrain, middle: np.ndarray, foot: float, cross: Cross
) -> list[Painted]:
    """A tower of concrete with four arms, on its slab."""
    across, low = cross.slab
    octagon = Point(middle).buffer(across / 2 / math.cos(math.pi / 8), quad_segs=2)
    parts = [(rotate(octagon, 22.5), -_SUNK_M, low)]
    for reach, top in cross.steps:
        arm = shapely.box(-reach, -cross.arm / 2, reach, cross.arm / 2)
        arms = arm | rotate(arm, 90, origin=(0, 0))
        parts.append((translate(arms, *middle), low, top))
        low = top
    out = []
    for shape, low, top in parts:
        turned = rotate(shape, -cross.heading, origin=tuple(middle))
        outline = shapely.geometry.polygon.orient(turned)
        walls = [
            _wall(
                terrain, np.stack(edge), np.full(2, foot + low), np.full(2, foot + top)
            )
            for edge in pairwise(shapely.get_coordinates(outline))
        ]
        points, normals = (np.concatenate(part) for part in zip(*walls, strict=True))
        out.append(Painted(points, normals, CONCRETE, _quads(len(walls))))
        lid = roof(terrain, outline, lambda at, up=foot + top: np.full(len(at), up))
        out.append(Painted(lid.points, lid.normals, CONCRETE, lid.triangles))
    return out


def solar_tower(terrain: Terrain, shape: SolarTelescope) -> Polygon:
    """The outline of the tower of a solar telescope."""
    middle = Point(terrain.plane(*np.array(shape.place)))
    square = middle.buffer(shape.width / math.sqrt(2), quad_segs=1)
    return rotate(square, -shape.heading)


def solar_tube(terrain: Terrain, foot: float, shape: SolarTelescope) -> list[Painted]:
    """The tube of a solar telescope, and its mirror on the tower."""
    foot_at = np.array([*terrain.plane(*np.array(shape.place)), foot])
    heading, slope = math.radians(shape.heading), math.radians(shape.slope)
    way = np.array([math.sin(heading), math.cos(heading), 0])
    along = way * math.cos(slope) - (0, 0, math.sin(slope))
    over = way * math.sin(slope) + (0, 0, math.cos(slope))
    # Half the way from edge to edge.
    half = shape.tube / math.sqrt(2)
    over, across = half * over, half * np.cross(along, over)
    ridge = foot_at + shape.start * way + (0, 0, shape.top)
    near = ridge - over + np.stack([over, -across, -over, across])
    # Its upper edge comes down to the foot of the tower there. The ground can be
    # lower, so the end is upright.
    last = shape.start + shape.top / math.tan(slope)
    reach = (last - (near - foot_at) @ way) / math.cos(slope)
    far = near + reach[:, None] * along
    faces = [
        np.stack([near[i], far[i], far[i - 3], near[i - 3]]) for i in range(len(near))
    ]
    corner = foot_at - (shape.width / math.sqrt(2) - 1.5) * way
    return [
        *(_face(terrain, face, WHITE) for face in (*faces, near, far[::-1])),
        beams(
            terrain,
            corner + (0, 0, shape.height),
            corner + (0, 0, shape.mirror),
            2.5,
            WHITE,
        ),
    ]


def _face(terrain: Terrain, corners: np.ndarray, colour: np.ndarray) -> Painted:
    """A flat face, its corners anticlockwise from outside, in metres east, north
    and over the sea."""
    out = np.cross(corners[1] - corners[0], corners[2] - corners[0])
    east, north, up = out / np.linalg.norm(out)
    return Painted(
        terrain.placed(corners[:, :2], corners[:, 2]),
        np.tile((east, up, -north), (4, 1)),
        colour,
        _QUAD,
    )


def water_tower(
    terrain: Terrain, middle: np.ndarray, foot: float, height: float, tower: WaterTower
) -> list[Painted]:
    """A tank, 13 m wide if nothing says it, on a pillar or on eight legs and a
    pipe."""
    size = (tower.tank or 13) / 13
    up = foot + height - 5 * size
    tank = _tank(terrain, middle, up, size)
    pipe = np.array([(*middle, foot - _SUNK_M), (*middle, up)])
    if tower.pillar:
        return [beams(terrain, *pipe, 3, WHITE), tank]
    angles = np.arange(9) * math.pi / 4
    around = np.stack([np.cos(angles), np.sin(angles)], 1) * size

    def ring(radius: float, up: float) -> np.ndarray:
        return np.column_stack([middle + around * radius, np.full(9, foot + up)])

    low, high = ring(9, -_SUNK_M), ring(6, height - 5 * size)
    rails = [ring(9 - 3 * share, height * share) for share in (0.33, 0.66)]
    return [
        beams(terrain, low[:-1], high[:-1], 0.8, WHITE),
        beams(
            terrain,
            np.concatenate([rail[:-1] for rail in rails]),
            np.concatenate([rail[1:] for rail in rails]),
            0.4,
            WHITE,
        ),
        beams(terrain, *pipe, 2.4, WHITE),
        tank,
    ]


def _tank(terrain: Terrain, middle: np.ndarray, up: float, size: float) -> Painted:
    """An ellipsoid whose middle is ``up`` over the sea, ``size`` times one of
    13 m."""
    ball, triangles = _ball(20, 10, math.pi)
    normals = ball[:, [0, 2, 1]] / (6.5, 5, -6.5)
    return Painted(
        terrain.placed(middle + 6.5 * size * ball[:, :2], up + 5 * size * ball[:, 2]),
        normals / np.linalg.norm(normals, axis=1)[:, None],
        WHITE,
        triangles,
    )


def cupola(
    terrain: Terrain,
    dome: Dome,
    foot: float,
    walls: int,
    colour: np.ndarray,
    rows: int = 8,
) -> Painted:
    """The ``dome`` of a building, on a drum with so many ``walls``, in ``rows`` from
    its top to its rim."""
    end = math.acos(1 - (dome.top - dome.spring) / dome.ball)
    ball, triangles = _ball(walls, rows, end)
    points = dome.ball * ball + (*dome.middle, foot + dome.top - dome.ball)
    return Painted(
        terrain.placed(points[:, :2], points[:, 2]),
        ball[:, [0, 2, 1]] * (1, 1, -1),
        colour,
        triangles,
    )


def cone_ring(terrain: Terrain, cone: Cone, share: float) -> np.ndarray:
    """The corners of a cone on the plane, a ``share`` of the way from where it starts
    to its top, clockwise."""
    turn = (np.arange(cone.sides) + 0.5) * 2 * math.pi / cone.sides
    turn += math.radians(cone.turn)
    across = cone.foot + share * (cone.top - cone.foot)
    radius = across / 2 / math.cos(math.pi / cone.sides)
    middle = terrain.plane(*np.array(cone.place)) + share * np.array(cone.over)
    return middle + radius * np.column_stack([np.sin(turn), np.cos(turn)])


def cone_faces(
    terrain: Terrain, foot: float, cone: Cone, colour: np.ndarray
) -> list[Painted]:
    """The sides of a cone and its flat top."""
    low, high = (
        np.column_stack([cone_ring(terrain, cone, share), np.full(cone.sides, up)])
        for share, up in ((0, foot + cone.start), (1, foot + cone.height))
    )
    after = np.roll(np.arange(cone.sides), -1)
    faces = np.stack([low[after], low, high, high[after]], 1)
    count = np.arange(1, cone.sides - 1)
    lid = Painted(
        terrain.placed(high[:, :2], high[:, 2]),
        np.tile((0.0, 1.0, 0.0), (cone.sides, 1)),
        colour,
        np.column_stack([np.zeros_like(count), count + 1, count]),
    )
    return [*(_face(terrain, face, colour) for face in faces), lid]


def _ball(columns: int, rows: int, end: float) -> tuple[np.ndarray, np.ndarray]:
    """The points of a ball of radius 1, from its top down to the angle ``end``, and
    its triangles."""
    down, turn = np.meshgrid(
        np.linspace(0, end, rows + 1),
        np.linspace(0, 2 * math.pi, columns + 1),
        indexing="ij",
    )
    points = np.stack(
        [np.cos(turn) * np.sin(down), np.sin(turn) * np.sin(down), np.cos(down)], -1
    )
    first = (np.arange(rows)[:, None] * (columns + 1) + np.arange(columns)).ravel()
    under = first + columns + 1
    triangles = np.concatenate(
        [
            np.column_stack([first, under, under + 1]),
            np.column_stack([first, under + 1, first + 1]),
        ]
    )
    return points.reshape(-1, 3), triangles
