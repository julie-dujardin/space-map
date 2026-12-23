"""Tests for the quarterly Earth build's processes and hosts."""

import fcntl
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


def _frame(
    output: Path,
    level: int,
    version: str,
    block_workers: int,
    metadata: dict,
    index: int,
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
    raise AssertionError("a finished frame ran again")


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(build_earth, "_build_frame", _frame)
    monkeypatch.setattr(build_earth, "LandMask", _Land)
    monkeypatch.setattr(build_earth, "_deband", lambda metadata, workers: None)
    monkeypatch.setattr(build_earth, "_shared", lambda metadata: None)


def _built(output: Path) -> list[int]:
    return [i for i in range(4) if (build_earth._frame(output, i) / "worker").exists()]


def _descriptor(output: Path) -> dict:
    return json.loads((output / "metadata.json").read_text())


def test_quarters_build_in_parallel_processes(tmp_path, fake, monkeypatch):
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
    descriptor = _descriptor(tmp_path)
    assert descriptor["version"] == version
    assert descriptor["levels"][_LEVEL]["tiles"] == 1 + 2 + 3 + 4
    assert descriptor["cap_levels"][-1]["tiles"] == 10 + 20 + 30 + 40
    assert not list(tmp_path.glob("*/.build")) + list(tmp_path.glob("*/*/.build"))
    assert not list(tmp_path.glob(".*.done"))

    monkeypatch.setattr(build_earth, "_build_frame", _unbuilt)
    build_earth.build(tmp_path, _LEVEL, _METADATA)


def test_each_frame_has_its_water_mask_as_alpha(tmp_path, fake):
    build_earth.build(tmp_path, _LEVEL, _METADATA)

    (alpha,) = [layer for layer in _descriptor(tmp_path)["layers"] if layer.get("role")]
    assert alpha["role"] == "alpha"
    assert alpha["files"] == [
        "water-mask-2026-Q1.tif",
        "water-mask-2026-Q2.tif",
        "water-mask-2026-Q3.tif",
        "water-mask-2025-Q4.tif",
    ]
    assert "Copernicus Land Monitoring Service" in _descriptor(tmp_path)["attribution"]


def test_the_water_mask_waits_for_every_quarter(tmp_path, monkeypatch):
    monkeypatch.setattr(build_earth, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(build_earth, "_SPECULAR", tmp_path / "specular" / "earth")
    for source in (
        "sentinel2-mosaics",
        "sentinel2-observations",
        "etopo-2022",
        "lima-ring",
        "moa-pole",
        "modis-arctic",
        "sea-ice",
    ):
        folder = tmp_path / "surfaces" / source
        folder.mkdir(parents=True)
        (folder / "metadata.json").write_text('{"complete": true}')
    specular = tmp_path / "specular" / "earth"
    specular.mkdir(parents=True)
    masks = {quarter: {"file": "", "sha256": ""} for quarter in build_earth.QUARTERS}
    (specular / "metadata.json").write_text(
        json.dumps({"complete": True, "masks": masks})
    )
    for quarter in build_earth.QUARTERS[1:]:
        build_earth._water_mask(quarter).touch()

    assert build_earth.prerequisites()[1] == ["water-mask"]

    build_earth._water_mask(build_earth.QUARTERS[0]).touch()

    ready, pending = build_earth.prerequisites()
    assert not pending
    assert ready["water-mask"]["masks"] == masks


def test_the_last_run_to_complete_a_frame_finishes_the_build(tmp_path, fake):
    build_earth.build(tmp_path, _LEVEL, _METADATA, quarters=[0, 2])

    assert _built(tmp_path) == [0, 2]
    assert not (tmp_path / "metadata.json").exists()
    assert list(tmp_path.glob("*/.build"))

    build_earth.build(tmp_path, _LEVEL, _METADATA, quarters=[1, 3])

    assert _built(tmp_path) == [0, 1, 2, 3]
    assert _descriptor(tmp_path)["levels"][_LEVEL]["tiles"] == 1 + 2 + 3 + 4
    assert not list(tmp_path.glob("*/.build"))


def test_a_frame_another_host_holds_is_left_to_it(tmp_path, fake):
    build_earth.build(tmp_path, _LEVEL, _METADATA, quarters=[0, 2, 3])
    with (tmp_path / ".02.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        build_earth.build(tmp_path, _LEVEL, _METADATA, quarters=[1])

        assert _built(tmp_path) == [0, 2, 3]
        assert not (tmp_path / "metadata.json").exists()

    build_earth.build(tmp_path, _LEVEL, _METADATA, quarters=[1])

    assert _built(tmp_path) == [0, 1, 2, 3]
    assert (tmp_path / "metadata.json").exists()


def test_a_different_build_is_not_resumed(tmp_path, monkeypatch):
    monkeypatch.setattr(build_earth, "_build_frame", _unbuilt)
    (tmp_path / ".earth-build").write_text("other")

    with pytest.raises(ValueError, match="different build"):
        build_earth.build(tmp_path, _LEVEL, _METADATA)


@pytest.fixture
def tile_tree(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(build_earth.config, "TILES_PROCESSED_DIR", tmp_path / "tiles")
    monkeypatch.setattr(build_earth.config, "TILES_METADATA_DIR", tmp_path / "meta")
    served = tmp_path / "tiles" / "naif-399" / "01"
    served.mkdir(parents=True)
    (served / "old").write_text("")
    monkeypatch.setattr(
        build_earth.earth_tiers,
        "write_sources",
        lambda pyramid, info: (tmp_path / "tier-sources").write_text(
            f"{pyramid} {info['version']}"
        ),
    )
    return tmp_path / "tiles"


def test_install_serves_the_finished_build(tmp_path, fake, tile_tree):
    staging = tmp_path / "staging"
    build_earth.build(staging, _LEVEL, _METADATA)
    version = _descriptor(staging)["version"]

    build_earth.install(staging)

    served = tile_tree / "naif-399"
    assert not staging.exists()
    assert (tile_tree / "naif-399.retired" / "01" / "old").exists()
    assert _built(served) == [0, 1, 2, 3]
    assert not list(served.glob(".*")) and not (served / "metadata.json").exists()
    meta = json.loads((tmp_path / "meta" / "naif-399" / "metadata.json").read_text())
    assert (meta["id"], meta["version"]) == ("naif-399", version)
    assert (tmp_path / "tier-sources").read_text() == f"{served} {version}"


def test_an_unfinished_build_is_not_installed(tmp_path, fake, tile_tree):
    staging = tmp_path / "staging"
    build_earth.build(staging, _LEVEL, _METADATA, quarters=[0])

    with pytest.raises(ValueError, match="no finished build"):
        build_earth.install(staging)

    assert (tile_tree / "naif-399" / "01" / "old").exists()
    assert not (tmp_path / "meta").exists()
    assert not (tmp_path / "tier-sources").exists()


class _Unpicklable:
    """Sources that reach a worker only by fork."""

    def __init__(self, pid: int) -> None:
        self.pid = pid

    def __repr__(self) -> str:
        return f"sources of {self.pid}"

    def __reduce__(self):
        raise TypeError("the sources were pickled, not inherited")


def test_the_quarter_processes_share_the_sources_the_parent_loads(
    tmp_path, fake, monkeypatch
):
    loads = []

    def shared(metadata: dict) -> _Unpicklable:
        loads.append(os.getpid())
        return _Unpicklable(os.getpid())

    def frame(output: Path, *args) -> tuple[tiles.PyramidStats, tiles.PyramidStats]:
        stats = _frame(output, *args)
        seen = build_earth._frame(output, args[-1]) / "sources"
        seen.write_text(repr(build_earth._inherited))
        return stats

    monkeypatch.setattr(build_earth, "_shared", shared)
    monkeypatch.setattr(build_earth, "_build_frame", frame)
    build_earth.build(tmp_path, _LEVEL, _METADATA, quarter_workers=2)

    assert loads == [os.getpid()]
    assert {
        (build_earth._frame(tmp_path, index) / "sources").read_text()
        for index in range(4)
    } == {repr(_Unpicklable(os.getpid()))}
