"""Tests of the models from files for 3D printers."""

import json
import struct
from collections.abc import Sequence

import numpy as np
import pytest

from space_map_data.launch_imagery.structures import prints
from space_map_data.launch_imagery.structures.prints import Print

# In units of 2 m, with z up and the dish facing y.
MODEL = Print(
    "Dish",
    "https://example.org/dish.stl",
    "https://example.org/dish",
    "someone",
    "CC BY 4.0",
    up=(0, 0, 1),
    ahead=(0, 1, 0),
    foot=(5, 5, 1),
    metres=2,
    axis=10,
)


def _stl(*triangles: Sequence[tuple[float, float, float]]) -> bytes:
    rows = [struct.pack("<12f2x", 0, 0, 0, *sum(corners, ())) for corners in triangles]
    return bytes(80) + struct.pack("<I", len(rows)) + b"".join(rows)


def _read(content: bytes) -> tuple[dict, list[np.ndarray]]:
    """The document, and the positions of each mesh."""
    (length,) = struct.unpack("<I", content[12:16])
    document = json.loads(content[20 : 20 + length])
    out = []
    for mesh in document["meshes"]:
        accessor = document["accessors"][
            mesh["primitives"][0]["attributes"]["POSITION"]
        ]
        start = document["bufferViews"][accessor["bufferView"]]["byteOffset"]
        out.append(
            np.frombuffer(
                content, "<f4", 3 * accessor["count"], 28 + length + start
            ).reshape(-1, 3)
        )
    return document, out


class TestConverted:
    def test_stands_on_its_foot_and_what_is_high_tips(self):
        mount = [(5, 5, 1), (6, 5, 1), (5, 5, 4)]
        dish = [(5, 5, 7), (6, 5, 7), (5, 9, 9)]
        sliver = [(5, 5, 1), (5, 5, 1), (6, 5, 1)]
        document, (low, high) = _read(
            prints.converted(_stl(mount, dish, sliver), MODEL)
        )
        azimuth, elevation = document["nodes"]
        assert "name" not in azimuth
        assert elevation["name"] == "elevation"
        assert elevation["translation"] == [0, 10, 0]
        # Metres to the side, up, and to where it faces.
        assert sorted(map(tuple, low.round(3).tolist())) == [
            (-2, 0, 0),
            (0, 0, 0),
            (0, 6, 0),
        ]
        assert high[:, 1].max() == pytest.approx(16 - 10)
        assert high[:, 2].max() == pytest.approx(8)
