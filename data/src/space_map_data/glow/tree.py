"""Read the stars of the Milky Way render tree as it was exported, one node at
a time. The rows of other classes, the star clusters, are left out: their
member stars carry their light."""

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.export.extrasolar import container
from space_map_data.export.extrasolar.render import CLASS_STAR, MW, NODE_INFO
from space_map_data.utils.paths import TILES_DIR

NODE_DIR = TILES_DIR / "v1" / "x" / MW.name / "node"
ID_DIR = TILES_DIR / "v1" / "x" / MW.name / "id"
SUFFIX = ".bin.gz"
_CENTRE = struct.Struct("<3d")


@dataclass(frozen=True)
class NodeRows:
    """The rows of a node. `position` is ICRS in pc, shape (n, 3)."""

    name: str
    position: np.ndarray
    mag: np.ndarray
    colour: np.ndarray


def node_names(directory: Path = NODE_DIR) -> list[str]:
    """Every node, sorted, so a run visits them in the same order."""
    return sorted(path.name.removesuffix(SUFFIX) for path in directory.iterdir())


def read_node(name: str, directory: Path = NODE_DIR) -> NodeRows:
    node = container.read(directory / f"{name}{SUFFIX}")
    if len(node.info) != NODE_INFO.size:
        raise container.FormatError(f"{name}: not a tree node")
    centre = np.array(_CENTRE.unpack_from(node.info), np.float64)
    star = node.numpy("class") == CLASS_STAR
    position = np.stack([node.numpy(axis) for axis in "xyz"], axis=1).astype(np.float64)
    return NodeRows(
        name,
        position[star] + centre,
        node.numpy("mag")[star].astype(np.float64),
        node.numpy("colour")[star].astype(np.float64),
    )


def read_ids(
    name: str, directory: Path = ID_DIR, node_directory: Path = NODE_DIR
) -> np.ndarray:
    """The IDs of the rows of `read_node`, in its order."""
    node = container.read(node_directory / f"{name}{SUFFIX}")
    ids = container.read(directory / f"{name}{SUFFIX}").numpy("id")
    return ids[node.numpy("class") == CLASS_STAR]


def rows_of(names: list[str], directory: Path = NODE_DIR) -> Iterator[NodeRows]:
    for name in names:
        yield read_node(name, directory)
