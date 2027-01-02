import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from space_map_data.launch_imagery.cap import NorthCap, SouthCap
from space_map_data.launch_imagery.grid import TILE, Box
from space_map_data.launch_imagery.relief import (
    LEVEL,
    Heights,
    _coding,
    raster,
)
from space_map_data.launch_imagery.served import GROUND, Served
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.structures.config import Structures
from space_map_data.launch_imagery.structures.files import Block, block_box

# Metres over the sea: the map has treetops and no bowl.
MAP_M, LAND_M, BOWL_M = 320.0, 300.0, 70.0
BASE = 8
MAP = Box(0, 0, 0, 0, 0)
BLOCKS = [(x, y) for x in range(10305, 10308) for y in range(6520, 6523)]
# On the same tile of level 9, and of level 12.
BESIDE = [(x + 3, y) for x, y in BLOCKS]


def _lows(blocks: list[Block], middle: Block, chart: Box = MAP) -> list[np.ndarray]:
    """Flat land, with a bowl of 150 m around the middle of a block."""
    box = block_box(chart, middle, 14)
    left, bottom, right, top = box.bounds
    x, y = np.array((left + right) / 2), np.array((bottom + top) / 2)
    lon, lat = (float(at) for at in box.lonlat(x, y))
    lows = []
    for block in blocks:
        away = block_box(chart, block, 14).km_from(lon, lat)
        lows.append((LAND_M - BOWL_M * (away < 0.15)).astype(np.float32))
    return lows


def _patch(heights: Heights, name: str, blocks: list[Block], out: Path) -> dict:
    box, metres = raster(MAP, blocks, _lows(blocks, blocks[4]))
    says = {"id": name, "version": f"{name}-1", "blocks": blocks}
    return says | heights.build(name, metres, box, (0, 0), out)


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """A height pyramid, and the grounds of two neighbours in ``a`` and ``b``."""
    root = tmp_path_factory.mktemp("ground")
    info = {
        "version": "map",
        "max_level": BASE,
        "displacement_bias_km": -0.4,
        "displacement_scale_km": 9.0,
    }
    heights = Heights(
        root / "v1/tiles/naif-399_displacement",
        root / "meta/naif-399_displacement/metadata.json",
    )
    heights.descriptor.parent.mkdir(parents=True)
    heights.descriptor.write_text(json.dumps(info))
    pixels = _coding(info).pack(np.full((TILE, TILE), MAP_M / 1000))
    x, y = (at >> 14 - BASE for at in BLOCKS[4])
    for column in range(x - 1, x + 2):
        for row in range(y - 1, y + 2):
            path = heights.root / str(BASE) / str(column) / f"{row}.webp"
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(pixels).save(path, "webp", lossless=True)
    for name, blocks in (("a", BLOCKS), ("b", BESIDE)):
        patch = _patch(heights, name, blocks, root / name / GROUND)
        (root / name / "ground.json").write_text(json.dumps(patch))
    return root


@pytest.fixture
def served(built, tmp_path) -> Served:
    shutil.copytree(built, tmp_path, dirs_exist_ok=True)
    descriptor = tmp_path / "meta/naif-399/metadata.json"
    descriptor.parent.mkdir()
    descriptor.write_text(json.dumps({"version": "map", "max_level": 9}))
    (tmp_path / "v1/tiles/naif-399").mkdir()
    for name in "ab":
        ground = json.loads((tmp_path / name / "ground.json").read_text())
        photo = {
            "id": name,
            "version": f"{name}-1",
            "min_level": 12,
            "max_level": 12,
            "x": [ord(name)] * 2,
            "y": [0, 0],
        }
        site = {"pyramid": "map", "patches": [photo], GROUND: ground}
        (tmp_path / name / "site.json").write_text(json.dumps(site))
    return Served(tmp_path / "v1/tiles/naif-399", descriptor)


def _site(name: str) -> ImagerySite:
    area = Box.of_tiles(14, 0, 0, 0, 0)
    structures = Structures("cloud", None, area, ())
    return ImagerySite(name, name, (), structures=structures, host="host")


def _install(served: Served, *names: str) -> None:
    for name in names:
        served.install(served.descriptor.parents[2] / name, _site(name))


def _metres(heights: Heights, block: Block, level: int) -> np.ndarray:
    """The served heights on a block."""
    box = block_box(MAP, block, level)
    [x, _, y, _] = np.array(box.tiles())[[0, 2, 1, 3]]
    with Image.open(heights.root / str(level) / str(x) / f"{y}.webp") as tile:
        pixels = np.asarray(tile.convert("RGB"))
    part = box.within(Box.of_tiles(level, x, y, x, y))
    return _coding(heights.info).unpack(pixels)[part] * 1000


def _listed(heights: Heights) -> dict[str, str]:
    patches = heights.info.get("patches", [])
    return {patch["id"]: patch["version"] for patch in patches}


class TestRaster:
    def test_ends_with_the_survey_and_not_at_a_lake_in_it(self):
        lows = _lows(BLOCKS, BLOCKS[4])
        # A lake of 400 m, and a side that was not flown.
        lows[4][300:700, 300:700] = np.inf
        lows[0][:, :600] = np.inf
        box, ground = raster(MAP, BLOCKS, lows)
        lake = ground[block_box(MAP, BLOCKS[4], box.level).within(box)]
        side = ground[block_box(MAP, BLOCKS[0], box.level).within(box)]
        assert np.isfinite(lake).all()
        assert np.isnan(side[:400, :200]).all()
        assert np.isfinite(side[:, 300:]).all()

    def test_has_nothing_past_its_blocks(self):
        blocks = [BLOCKS[0], BLOCKS[4]]
        box, ground = raster(MAP, blocks, _lows(blocks, BLOCKS[4]))
        assert np.isnan(ground[block_box(MAP, BLOCKS[1], box.level).within(box)]).all()


class TestHeights:
    def test_a_bowl_is_a_bowl(self, built):
        heights = Heights(
            built / "v1/tiles/naif-399_displacement",
            built / "meta/naif-399_displacement/metadata.json",
        )
        patch = json.loads((built / "a/ground.json").read_text())
        box, metres = heights.drawn(built / "a" / GROUND, patch)
        middle = metres[block_box(MAP, BLOCKS[4], LEVEL).within(box)]
        # Its land is as high as the map, and the rest is from the lidar but for
        # what the blur has of the bowl.
        assert middle[10, 10] == pytest.approx(MAP_M, abs=2)
        assert middle[10, 10] - middle[128, 128] == pytest.approx(BOWL_M, abs=2)
        # Without a step at the edge.
        edge = metres[block_box(MAP, BLOCKS[0], LEVEL).within(box)]
        assert np.abs(edge[:, 0] - MAP_M).max() < 0.5
        assert np.abs(np.diff(edge, axis=1)).max() < 1

    def test_neighbours_share_a_tile(self, served):
        heights = served.heights
        _install(served, "a")
        alone = {
            path.relative_to(heights.root): path.read_bytes()
            for path in heights.root.glob("[0-9]*/*/*.webp")
        }
        assert _listed(heights) == {"a": "a-1"}
        _install(served, "b")
        for blocks in (BLOCKS, BESIDE):
            for level in (LEVEL, 10):
                here = _metres(heights, blocks[4], level)
                deep = here[here.shape[0] // 2, here.shape[1] // 2]
                assert here[0, 0] - deep == pytest.approx(BOWL_M, abs=4)
        both = _listed(heights)
        assert both["a"] == both["b"] != "a-1"
        assert heights.version("a") == "a-1"
        served.keep([_site("a")])
        assert _listed(heights) == {"a": "a-1"}
        assert alone == {
            path.relative_to(heights.root): path.read_bytes()
            for path in heights.root.glob("[0-9]*/*/*.webp")
        }

    def test_refuses_a_tile_of_another_builder(self, served):
        heights = served.heights
        ground = json.loads(
            (served.descriptor.parents[2] / "a/ground.json").read_text()
        )
        other = {key: ground[key] for key in ("max_level", "x", "y")} | {"id": "other"}
        info = heights.info
        heights.descriptor.write_text(json.dumps(info | {"patches": [other]}))
        with pytest.raises(ValueError, match="shares tiles with other"):
            _install(served, "a")
        heights.descriptor.write_text(json.dumps(info | {"version": "newer"}))
        with pytest.raises(ValueError, match="build it again"):
            _install(served, "a")


@pytest.mark.parametrize("cap", [NorthCap, SouthCap])
def test_a_bowl_on_a_cap_is_in_its_place(cap, tmp_path):
    info = {
        "version": "map",
        "max_level": BASE,
        "displacement_bias_km": -0.4,
        "displacement_scale_km": 9.0,
    }
    heights = Heights(tmp_path / "heights", tmp_path / "metadata.json")
    heights.descriptor.write_text(json.dumps(info))
    middle = cap.around([(20.41, 67.84 * cap.pole)], 1, 14)
    x, y, _, _ = middle.tiles()
    blocks = [(x + i, y + j) for j in (-1, 0, 1) for i in (-1, 0, 1)]
    pixels = _coding(info).pack(np.full((TILE, TILE), MAP_M / 1000))
    left, top, _, _ = middle.at(BASE).tiles()
    for column in range(left - 1, left + 2):
        folder = heights.root / middle.chart / str(BASE) / str(column)
        folder.mkdir(parents=True)
        for row in range(top - 1, top + 2):
            Image.fromarray(pixels).save(folder / f"{row}.webp", lossless=True)
    box, metres = raster(middle, blocks, _lows(blocks, blocks[4], middle))
    # Two pixels to the right and three up, so that a flip shows.
    shift = 2 * box.step, 3 * box.step
    says = heights.build("a", metres, box, shift, tmp_path / "out")
    patch = {"id": "a", "version": "a-1", "blocks": blocks, **says}
    drawn, metres = heights.drawn(tmp_path / "out", patch)
    assert patch["cap"] == drawn.chart == middle.chart
    low = np.argwhere(metres < metres.min() + BOWL_M / 2).mean(0) + 0.5
    wanted = np.array([middle.y0 + middle.y1, middle.x0 + middle.x1]) / 2
    wanted = wanted / 2 ** (14 - LEVEL) - (drawn.y0, drawn.x0) + (-3 / 2, 2 / 2)
    assert np.allclose(low, wanted, atol=0.3)
    aside = heights.aside("a")
    shutil.copytree(tmp_path / "out", aside)
    heights.settle(["a"], patch)
    assert (heights.root / middle.chart / str(LEVEL)).exists()
    assert not (heights.root / str(LEVEL)).exists()
    heights.settle(["a"], None)
    assert not [*(heights.root / middle.chart / str(LEVEL)).rglob("*.webp")]


def test_refuses_ground_on_both_sides_of_the_charts(tmp_path):
    heights = Heights(tmp_path / "heights", tmp_path / "metadata.json")
    info = {
        "version": "map",
        "max_level": BASE,
        "displacement_bias_km": -0.4,
        "displacement_scale_km": 9.0,
    }
    heights.descriptor.write_text(json.dumps(info))
    box = Box.over(13, 20, 59.99, 20.02, 60.01)
    ground = np.zeros(box.shape, np.float32)
    with pytest.raises(ValueError, match="both sides of 60"):
        heights.build("a", ground, box, (0, 0), tmp_path / "out")


class TestServed:
    def test_goes_out_with_its_site(self, served):
        _install(served, "a")
        assert served.version(_site("a")) == "a-1"
        served.keep([])
        root = served.heights.root
        assert "patches" not in served.heights.info
        assert {path.parts[-3] for path in root.rglob("*.webp")} == {str(BASE)}

    def test_goes_out_after_a_new_pyramid_of_the_colours(self, served):
        _install(served, "a")
        info = served.info
        del info["patches"]
        served.descriptor.write_text(json.dumps(info))
        served.keep([])
        assert not served.heights.names
        assert not served.heights._kept("a").exists()

    def test_a_new_height_pyramid_needs_the_site_again(self, served):
        _install(served, "a")
        info = served.heights.info
        del info["patches"]
        served.heights.descriptor.write_text(json.dumps(info))
        assert served.version(_site("a")) is None

    def test_a_stop_is_finished(self, served, monkeypatch):
        with monkeypatch.context() as patched:
            patched.setattr(Heights, "_draw", _stop)
            with pytest.raises(KeyboardInterrupt):
                _install(served, "a")
        served.keep([_site("a")])
        assert served.version(_site("a")) == "a-1"
        assert _metres(served.heights, BLOCKS[4], LEVEL).min() < MAP_M - 60
        assert not served.heights.aside("a").exists()


def _stop(*_args: object) -> None:
    raise KeyboardInterrupt
