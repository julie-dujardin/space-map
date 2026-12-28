"""The 3D models that are placed by hand, but for those of NASA."""

from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components

from .glb import Mesh, binary

# White paint, as light.
_PAINT = 0.8
# Bytes of the head of an STL file, and of a triangle: its normal, its three
# corners, and two more.
_HEAD, _ROW = 84, 50
_CORNERS = slice(12, 48)
# Triangles under this size are slivers without a side.
_LEAST_M2 = 1e-5


@dataclass(frozen=True)
class Print:
    """A dish as a file for a 3D printer: triangles alone, in no unit."""

    name: str
    url: str
    # Its page, who made it, and under which licence.
    source: str
    author: str
    license: str
    # Its axes in the file: up, and to where the dish faces.
    up: tuple[float, float, float]
    ahead: tuple[float, float, float]
    # The place in the file of the middle of its foot, and the metres of a unit.
    foot: tuple[float, float, float]
    metres: float
    # Metres up to the axis that the dish tips on.
    axis: float


PRINTS = {
    "Green Bank Telescope.glb": Print(
        "Green Bank Telescope",
        "https://upload.wikimedia.org/wikipedia/commons/8/8e/Green_Bank_Telescope.stl",
        "https://commons.wikimedia.org/wiki/File:Green_Bank_Telescope.stl",
        "somnbody",
        "CC BY 4.0",
        up=(-0.02001, 0.01633, 0.99967),
        ahead=(-0.97795, 0.20759, -0.02297),
        foot=(1.37341e-4, -6.3082e-5, 1.21943e-4),
        metres=68_500,
        axis=50.6,
    )
}


def converted(content: bytes, model: Print) -> bytes:
    """The file of a ``model`` as glTF, in metres from its foot. As in those of NASA,
    the node ``elevation`` has what tips, on the x axis, and faces the z axis."""
    count = int.from_bytes(content[_HEAD - 4 : _HEAD], "little")
    rows = np.frombuffer(content, np.uint8, count * _ROW, _HEAD).reshape(count, _ROW)
    corners = np.frombuffer(rows[:, _CORNERS].tobytes(), "<f4").reshape(-1, 3, 3)
    ahead, up = np.array(model.ahead), np.array(model.up)
    axes = np.stack([np.cross(up, ahead), up, ahead])
    corners = (corners - model.foot) @ axes.T * model.metres
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normals, axis=1)
    flat = size > _LEAST_M2
    corners, normals = corners[flat], normals[flat] / size[flat, None]
    tips = _parts_over(corners, model.axis + 3)
    hinge = np.array([0, model.axis, 0])
    return binary(
        [
            _painted("azimuth", corners[~tips], normals[~tips]),
            _painted("elevation", corners[tips] - hinge, normals[tips], hinge),
        ]
    )


def _parts_over(corners: np.ndarray, height: float) -> np.ndarray:
    """Which triangles belong to a part with its top over ``height``: what shares a
    corner is one part."""
    places, at = np.unique(corners.reshape(-1, 3), axis=0, return_inverse=True)
    at = at.reshape(-1, 3)
    pairs = np.concatenate([at[:, :2], at[:, 1:]])
    links = coo_array((np.ones(len(pairs)), pairs.T), (len(places),) * 2)
    count, part = connected_components(links, directed=False)
    top = np.full(count, -np.inf)
    np.maximum.at(top, part, places[:, 1])
    return top[part[at[:, 0]]] > height


def _painted(
    name: str,
    corners: np.ndarray,
    normals: np.ndarray,
    hinge: np.ndarray | None = None,
) -> Mesh:
    """Flat triangles in white. Those on one plane share their corners."""
    points = np.hstack([corners.reshape(-1, 3), np.repeat(normals, 3, 0).round(2)])
    points, triangles = np.unique(points.round(4), axis=0, return_inverse=True)
    return Mesh(
        name,
        {
            "POSITION": points[:, :3],
            "NORMAL": points[:, 3:] / np.linalg.norm(points[:, 3:], axis=1)[:, None],
            "COLOR_0": np.full((len(points), 3), _PAINT),
        },
        triangles.reshape(-1, 3),
        hinge=None if hinge is None else tuple(hinge.tolist()),
    )
