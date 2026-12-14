"""Tests for the quarterly Earth build's processes."""

import json
import os
import time
from pathlib import Path

import numpy as np
import pytest

from space_map_data.ingest.providers.textures import build_earth, tiles

_LEVEL = 2
_METADATA = {"water-mask": {"source_url": "https://example.test/water"}}


class _Land:
    def __init__(self, path: Path) -> None:
        self.raster = np.zeros((2, 4), dtype=np.uint8)


def _quarter(
    output: Path, level: int, version: str, block_workers: int, index: int
) -> tuple[tiles.PyramidStats, tiles.PyramidStats]:
    # Long enough that the pool starts its second process.
    time.sleep(0.3)
    folder = build_earth._frame(output, index)
    for part in (folder, folder / "north", folder / "south"):
        (part / ".build").mkdir(parents=True)
    (folder / "worker").write_text(f"{os.getpid()} {block_workers} {version}")
    frame = tiles.PyramidStats.empty(level)
    frame.tiles[level] = index + 1
    caps = tiles.PyramidStats.empty(level)
    caps.tiles[level] = 10 * (index + 1)
    return frame, caps


def _unbuilt(*args) -> None:
    raise AssertionError("a finished build ran again")


def test_quarters_build_in_parallel_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(build_earth, "_build_quarter", _quarter)
    monkeypatch.setattr(build_earth, "LandMask", _Land)

    build_earth.build(tmp_path, _LEVEL, _METADATA, quarter_workers=2, block_workers=3)

    version = (tmp_path / ".earth-build").read_text()
    workers = [
        (build_earth._frame(tmp_path, index) / "worker").read_text().split()
        for index in range(4)
    ]
    pids = {pid for pid, _, _ in workers}
    assert len(pids) == 2
    assert str(os.getpid()) not in pids
    assert {(blocks, token) for _, blocks, token in workers} == {("3", version)}
    descriptor = json.loads((tmp_path / "metadata.json").read_text())
    assert descriptor["version"] == version
    assert descriptor["levels"][_LEVEL]["tiles"] == 1 + 2 + 3 + 4
    assert descriptor["cap_levels"][-1]["tiles"] == 10 + 20 + 30 + 40
    assert not list(tmp_path.glob("*/.build")) + list(tmp_path.glob("*/*/.build"))

    monkeypatch.setattr(build_earth, "_build_quarter", _unbuilt)
    build_earth.build(tmp_path, _LEVEL, _METADATA)


def test_a_different_build_is_not_resumed(tmp_path, monkeypatch):
    monkeypatch.setattr(build_earth, "_build_quarter", _unbuilt)
    (tmp_path / ".earth-build").write_text("other")

    with pytest.raises(ValueError, match="different build"):
        build_earth.build(tmp_path, _LEVEL, _METADATA)
