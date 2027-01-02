"""The 3D models that are placed by hand, but for those of NASA."""

import io
import zipfile
from dataclasses import dataclass
from itertools import pairwise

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
    """A dish or a dome as triangles in no unit: a file for a 3D printer, or an OBJ in
    a zip."""

    name: str
    url: str
    # Its page, who made it, and under which licence.
    source: str
    author: str
    license: str
    # Its axes in the file: up, and to where it faces.
    up: tuple[float, float, float]
    ahead: tuple[float, float, float]
    # The place in the file of the middle of its foot, and the metres of a unit.
    foot: tuple[float, float, float]
    metres: float
    # Metres up to the axis that the dish tips on, or None for what does not tip.
    axis: float | None = None
    # What the names of its groups have that are too fine to see.
    without: tuple[str, ...] = ()
    # Metres of the cells whose corners all go to one of them, for a heavy file.
    cell: float = 0


_ESO, _NOIRLAB = "https://www.eso.org/public", "https://noirlab.edu/public"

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
    ),
    "VLT enclosure.glb": Print(
        "VLT enclosure",
        f"{_ESO}/archives/models3d/model_3d_obj/3dmodel_003.zip",
        f"{_ESO}/products/models3d/3dmodel_003/",
        "ESO",
        "CC BY 4.0",
        up=(0, 1, 0),
        ahead=(0, 0, 1),
        foot=(0, 0, 0),
        # It is 28.5 m high.
        metres=0.0344,
    ),
    "VLT Auxiliary Telescope.glb": Print(
        "VLT Auxiliary Telescope",
        f"{_ESO}/archives/models3d/model_3d_obj/3dmodel_007.zip",
        f"{_ESO}/products/models3d/3dmodel_007/",
        "ESO",
        "CC BY 4.0",
        up=(0, 1, 0),
        ahead=(0, 0, 1),
        foot=(0, 0, 0),
        # Its dome is 3.9 m across.
        metres=97,
        without=("Griff", "Hydraulik", "KABEL", "Dinger", "Lampen", "Leiter"),
        cell=0.1,
    ),
    "ALMA antenna.glb": Print(
        "ALMA antenna",
        f"{_ESO}/archives/models3d/model_3d_obj/3dmodel_010.zip",
        f"{_ESO}/products/models3d/3dmodel_010/",
        "ALMA (ESO/NAOJ/NRAO)/David Chorlton",
        "CC BY 4.0",
        up=(0, 1, 0),
        ahead=(0, 0, 1),
        # The round pad under it is in the photo.
        foot=(0, 0, 0),
        # Its dish is 12 m across.
        metres=12 / 203,
        # A site has dozens.
        cell=0.25,
    ),
    "Gemini South.glb": Print(
        "Gemini South",
        f"{_NOIRLAB}/media/archives/models3d/model_3d_stl/GeminiSouthTelescope.stl",
        f"{_NOIRLAB}/products/models3d/GeminiSouthTelescope/",
        "NOIRLab/NSF/AURA",
        "CC BY 4.0",
        up=(0, 0, 1),
        ahead=(0, 1, 0),
        foot=(214.5, 184.5, 20.2),
        # As wide as its mapped dome and building.
        metres=0.51,
        cell=0.4,
    ),
    "SOAR telescope.glb": Print(
        "SOAR telescope",
        f"{_NOIRLAB}/media/archives/models3d/model_3d_stl/SoarTelescope.stl",
        f"{_NOIRLAB}/products/models3d/SoarTelescope/",
        "NOIRLab/NSF/AURA",
        "CC BY 4.0",
        up=(0, 0, 1),
        ahead=(0, 1, 0),
        foot=(205, 182.3, 29.9),
        # As wide as its mapped dome.
        metres=0.43,
    ),
    "Vera C. Rubin Observatory.glb": Print(
        "Vera C. Rubin Observatory",
        f"{_NOIRLAB}/media/archives/models3d/model_3d_stl/RubinTelescope.stl",
        f"{_NOIRLAB}/products/models3d/RubinTelescope/",
        "NOIRLab/NSF/AURA",
        "CC BY 4.0",
        up=(0, 0, 1),
        ahead=(0, 1, 0),
        foot=(177.5, 276, 106),
        # Its dome is 30 m across. It stands on a terrace over the rest of the building.
        metres=0.46,
    ),
    "Víctor M. Blanco Telescope.glb": Print(
        "Víctor M. Blanco Telescope",
        f"{_NOIRLAB}/media/archives/models3d/model_3d_stl/BlancoTelescope_REVA.stl",
        f"{_NOIRLAB}/products/models3d/BlancoTelescope_REVA/",
        "NOIRLab/NSF/AURA",
        "CC BY 4.0",
        up=(0, 0, 1),
        ahead=(0, 1, 0),
        foot=(184, 185, 33.8),
        # As wide as its mapped foot.
        metres=0.535,
    ),
}


def converted(content: bytes, model: Print) -> bytes:
    """The file of a ``model`` as glTF, in metres from its foot. As in those of NASA,
    the node ``elevation`` has what tips, on the x axis, and faces the z axis."""
    obj = zipfile.is_zipfile(io.BytesIO(content))
    corners = _unzipped(content, model.without) if obj else _printed(content)
    ahead, up = np.array(model.ahead), np.array(model.up)
    axes = np.stack([np.cross(up, ahead), up, ahead])
    corners = (corners - model.foot) @ axes.T * model.metres
    if model.cell:
        cells = np.rint(corners.reshape(-1, 3) / model.cell)
        _, first, at = np.unique(cells, axis=0, return_index=True, return_inverse=True)
        corners = corners.reshape(-1, 3)[first][at].reshape(-1, 3, 3)
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normals, axis=1)
    flat = size > _LEAST_M2
    corners, normals = corners[flat], normals[flat] / size[flat, None]
    if model.axis is None:
        return binary([_painted("azimuth", corners, normals)])
    tips = _parts_over(corners, model.axis + 3)
    hinge = np.array([0, model.axis, 0])
    return binary(
        [
            _painted("azimuth", corners[~tips], normals[~tips]),
            _painted("elevation", corners[tips] - hinge, normals[tips], hinge),
        ]
    )


def _printed(content: bytes) -> np.ndarray:
    """The corners of the triangles of an STL file."""
    count = int.from_bytes(content[_HEAD - 4 : _HEAD], "little")
    rows = np.frombuffer(content, np.uint8, count * _ROW, _HEAD).reshape(count, _ROW)
    return np.frombuffer(rows[:, _CORNERS].tobytes(), "<f4").reshape(-1, 3, 3)


def _unzipped(content: bytes, without: tuple[str, ...]) -> np.ndarray:
    """Those of the OBJ file in a zip, but for the groups named as in ``without``."""
    with zipfile.ZipFile(io.BytesIO(content)) as files:
        name = next(one for one in files.namelist() if one.lower().endswith(".obj"))
        lines = files.read(name).decode("latin1").splitlines()
    places, triangles, kept = [], [], True
    for kind, *words in filter(None, map(str.split, lines)):
        if kind == "v":
            places.append([float(word) for word in words[:3]])
        elif kind in ("g", "o"):
            kept = not any(part in " ".join(words) for part in without)
        elif kind == "f" and kept:
            # From 1, or from the last one back.
            ring = [int(word.partition("/")[0]) for word in words]
            ring = [at - 1 if at > 0 else len(places) + at for at in ring]
            triangles += [(ring[0], *pair) for pair in pairwise(ring[1:])]
    return np.array(places)[np.array(triangles)]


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
