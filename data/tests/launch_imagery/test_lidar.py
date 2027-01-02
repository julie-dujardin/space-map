"""The points of a cloud on a small part of a box."""

from dataclasses import replace
from pathlib import Path

import laspy
import numpy as np
import pytest
import shapely

from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import lidar

_BOX = Box.of_tiles(14, 16785, 3439, 16785, 3439)


@pytest.fixture
def files(tmp_path: Path) -> list[Path]:
    """Two files of web Mercator, whose points go past the box."""
    folder = tmp_path / "lidar-test"
    folder.mkdir()
    west, south, east, north = (
        lidar._tree([shapely.box(*_BOX.bounds)]).geometries[0].bounds
    )
    random = np.random.default_rng(1)
    paths = []
    for name in ("one", "two"):
        header = laspy.LasHeader(version="1.2", point_format=1)
        header.scales = np.full(3, 0.01)
        header.offsets = np.array([west, south, 0])
        cloud = laspy.LasData(header)
        cloud.x = random.uniform(west - 50, east + 50, 50_000)
        cloud.y = random.uniform(south - 50, north + 50, 50_000)
        cloud.z = random.uniform(0, 40, 50_000)
        paths.append(folder / f"{name}.las")
        cloud.write(str(paths[-1]))
    return paths


@pytest.mark.parametrize(
    "part",
    [
        pytest.param(_BOX, id="all of it"),
        pytest.param(
            Box(14, _BOX.x0 + 7, _BOX.y0 + 300, _BOX.x0 + 90, _BOX.y0 + 333),
            id="within",
        ),
        pytest.param(
            Box(14, _BOX.x1 - 40, _BOX.y1 - 30, _BOX.x1, _BOX.y1), id="at the edge"
        ),
        pytest.param(
            Box(14, _BOX.x0 - 9, _BOX.y0 + 5, _BOX.x0 + 20, _BOX.y0 + 50),
            id="past the edge",
        ),
    ],
)
@pytest.mark.parametrize("asked", [True, False])
def test_a_cloud_has_the_points_of_its_files(files: list[Path], part: Box, asked: bool):
    beside = replace(part, x0=part.x1, x1=part.x1 + 1)
    cloud = lidar.Cloud(_BOX, [part] if asked else [beside])
    for order in (files, files[::-1]):
        expected = [np.concatenate(v) for v in zip(*lidar.points(order, part))]
        found = [np.concatenate(v) for v in zip(*cloud.points(order, part))]
        assert len(found[0]) > 0
        for ours, theirs in zip(found, expected[:3], strict=True):
            np.testing.assert_array_equal(ours, theirs)


def test_a_cloud_keeps_only_the_points_around_its_parts(files: list[Path]):
    part = Box(14, _BOX.x0 + 7, _BOX.y0 + 30, _BOX.x0 + 20, _BOX.y0 + 50)
    cloud = lidar.Cloud(_BOX, [part])
    assert sum(len(x) for x, _, _ in cloud.points(files, part)) > 0
    assert sum(len(x) for x, *_ in cloud._files.values()) < 3000
