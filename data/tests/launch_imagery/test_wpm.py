"""Tests of the scenes of CBERS-4A."""

import math
from functools import partial
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_bounds

from space_map_data.launch_imagery import wpm
from space_map_data.launch_imagery.grid import Box, blur, enlarged, grey
from space_map_data.launch_imagery.sites import _wpm

SCENE = "20260113_232_144"
PHOTO = _wpm(SCENE, ("Q1",))
UTM = "EPSG:32719"
# Four blocks by four.
GROUND = Box.of_tiles(14, 9973, 10430, 9976, 10433)
WIDE = GROUND.at(11).grown(128)
# Metres east and north from the ground to the scene, and from there to its red.
OFF, RED_OFF = (-8, 48), (2, -6)


def _land(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    """Reflectance of hills of many sizes, at places in metres."""
    rng, out = np.random.default_rng(3), np.zeros(east.shape, np.float32)
    for metres in (60, 90, 140, 300, 700):
        for _ in range(8):
            angle, phase = rng.uniform(0, 2 * np.pi, 2)
            way = east * np.cos(angle) + north * np.sin(angle)
            out += np.sin(2 * np.pi * way / metres + phase).astype(np.float32)
    return 0.25 + 0.01 * out


@pytest.fixture
def folder(tmp_path):
    return _written(tmp_path)


def _written(folder: Path, slope: float = 0) -> Path:
    """The bands of a scene that lies off the ground, with a red off the others. Each
    metre from the middle moves it east by ``slope`` more."""
    west, south, east, north = transform_bounds(GROUND.crs, UTM, *GROUND.bounds)
    west, north = west - 200, north + 200
    for band in range(5):
        metres = 8 if band else 2
        columns, rows = (
            np.arange(int(size / metres)) * metres + metres / 2
            for size in (east - west + 200, north - south + 200)
        )
        off = np.add(OFF, RED_OFF) if band == 3 else OFF
        x, y = np.meshgrid(west + columns - off[0], north - rows - off[1])
        x -= slope * (x - (west + east) / 2)
        counts = np.rint(150 + 800 * _land(x, y)).astype(np.int16)
        with rasterio.open(
            folder / f"BAND{band}.tif",
            "w",
            driver="GTiff",
            width=counts.shape[1],
            height=counts.shape[0],
            count=1,
            dtype="int16",
            crs=UTM,
            transform=from_origin(west, north, metres, metres),
            nodata=0,
        ) as file:
            file.write(counts, 1)
    return folder


def _sentinel() -> np.ndarray:
    down, right = np.indices(WIDE.shape) + 0.5
    places = WIDE.spots(WIDE.x0 + right, WIDE.y0 + down)
    east, north = transform(WIDE.crs, UTM, *(at.ravel() for at in places))
    land = _land(np.array(east), np.array(north)).reshape(WIDE.shape)
    return np.repeat((1e4 * land).astype(np.int16)[..., None], 3, -1)


def _refused(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"asked for {request.url}")


def test_a_scene_is_moved_onto_the_ground_with_all_its_colours(folder):
    season = _sentinel()
    client = httpx.Client(transport=httpx.MockTransport(_refused))
    blocks = [(x, y) for x in range(9973, 9977) for y in range(10430, 10434)]
    read = wpm.reader(PHOTO, client, folder, blocks, [season], WIDE, force=False)
    tile = GROUND.of_tiles(14, 9974, 10431, 9974, 10431)
    colour, infrared = read(tile)
    box = tile.at(15)
    assert colour.shape == (4, *box.shape)
    assert infrared.shape == (2, *box.shape)
    assert (colour[3] == 1).all()
    assert 0 < colour[:3].min() and colour[:3].max() < 255
    wanted = enlarged(grey(season.astype(np.float32)), WIDE, box)
    inner = np.s_[32:-32, 32:-32]
    # Red is as far off as the others until it is moved.
    for band in (*colour[:3], infrared[1]):
        like = np.corrcoef(
            blur(band.astype(np.float32), 3)[inner].ravel(), wanted[inner].ravel()
        )
        assert like[0, 1] > 0.98


def test_a_scene_that_knows_no_heights_is_moved_by_places(tmp_path, monkeypatch):
    # By up to 14 m more at the sides of the ground.
    _written(tmp_path, slope=0.008)
    monkeypatch.setitem(wpm._OFF_M, "L2", 150)
    photo = _wpm(SCENE, ("Q1",), level="L2")
    season = _sentinel()
    client = httpx.Client(transport=httpx.MockTransport(_refused))
    blocks = [(x, y) for x in range(9973, 9977) for y in range(10430, 10434)]
    read = wpm.reader(photo, client, tmp_path, blocks, [season], WIDE, force=False)
    for column in (9973, 9976):
        tile = GROUND.of_tiles(14, column, 10431, column, 10431)
        box = tile.at(15)
        green = blur(read(tile)[0][1].astype(np.float32), 3)
        wanted = enlarged(grey(season.astype(np.float32)), WIDE, box)
        (right, down), _ = cv2.phaseCorrelate(green, wanted.astype(np.float32))
        assert math.hypot(right, down) * box.metres < 3


def test_more_blocks_bend_a_scene_as_before(tmp_path):
    _written(tmp_path, slope=0.008)
    paths = [tmp_path / f"BAND{band}.tif" for band in range(5)]
    light = partial(wpm._Scene(*paths, far=40).light, move=(8, -48))
    few = [(x, y) for x in range(9974, 9977) for y in range(10431, 10434)]
    more = [(x, y) for x in range(9973, 9977) for y in range(10430, 10434)]
    small, large = (
        wpm._relief(light, [_sentinel()], WIDE, wpm._bounds(WIDE, blocks).at(13))
        for blocks in (few, more)
    )
    # A block has four windows more; at the edges each box goes by its own.
    assert np.abs(large.moves).max() > 3
    assert np.allclose(
        small.moves[4:-4, 4:-4], large.moves[8:-4, 8:-4], rtol=0, atol=0.05
    )


def _dark(path, part) -> None:
    with rasterio.open(path, "r+") as file:
        values = file.read(1)
        values[part] = 0
        file.write(values, 1)


def test_ground_past_the_end_of_a_colour_is_no_photo(folder):
    _dark(folder / "BAND1.tif", np.s_[:150])
    # A lake.
    _dark(folder / "BAND4.tif", np.s_[220:250, 90:120])
    scene = wpm._Scene(*(folder / f"BAND{band}.tif" for band in range(5)), far=20)
    first = scene.on(Box.of_tiles(14, 9974, 10430, 9974, 10430).at(PHOTO.level))
    colours, seen = first
    assert not seen[:100].any()
    assert seen.any()
    assert colours[:3, seen > 0].min() > 0
    _, seen = scene.on(Box.of_tiles(14, 9973, 10431, 9973, 10431).at(PHOTO.level))
    assert seen.all()


def test_a_later_block_goes_with_those_beside_it(folder):
    client = httpx.Client(transport=httpx.MockTransport(_refused))
    wpm.keep_moves(folder, {(9973, 10430): (3.0, -4.0)})
    blocks = [(9973, 10430), (9974, 10430)]
    # Nothing to compare with: a move that is not kept would not be found.
    wpm.reader(PHOTO, client, folder, blocks, [], WIDE, force=False)
    assert wpm.kept_moves(folder) == dict.fromkeys(blocks, (3.0, -4.0))


def test_a_file_that_ends_before_the_ground_does_not_cover_it(folder):
    path = folder / "BAND0.tif"
    assert wpm._covers(path, GROUND, 150)
    assert not wpm._covers(path, GROUND.at(11).grown(64), 150)


@pytest.mark.parametrize("level", ["L4", "L2"])
def test_only_the_site_is_kept_of_a_scene(folder, tmp_path, monkeypatch, level):
    """The files of the host have the whole scene."""
    content = {f"BAND{n}": (folder / f"BAND{n}.tif").read_bytes() for n in range(5)}
    asked = []

    def host(request: httpx.Request) -> httpx.Response:
        if "/items/" in request.url.path:
            assert request.url.path.endswith(
                f"/CB4A-WPM-{level}-DN-1/items/CBERS_4A_WPM_20260113_232_144_{level}"
            )
            links = {name: {"href": f"https://x.org/{name}.tif"} for name in content}
            return httpx.Response(200, json={"assets": links})
        name = request.url.path[1:].removesuffix(".tif")
        first, last = request.headers["Range"].removeprefix("bytes=").split("-")
        part = content[name][int(first) : int(last) + 1]
        asked.append(len(part))
        size = {"Content-Range": f"bytes {first}-{last}/{len(content[name])}"}
        return httpx.Response(206, content=part, headers=size)

    monkeypatch.setattr(wpm, "_PART", 1 << 14)
    ground = GROUND.of_tiles(14, 9974, 10431, 9974, 10431)
    out = tmp_path / "scene"
    client = httpx.Client(transport=httpx.MockTransport(host))
    photo = _wpm("20260113_232_144", ("Q1",), level)
    wpm._download(photo, client, [out / f"{name}.tif" for name in content], ground)
    assert sum(asked) < 0.7 * sum(map(len, content.values()))
    with (
        rasterio.open(out / "BAND0.tif") as part,
        rasterio.open(folder / "BAND0.tif") as whole,
    ):
        window = whole.window(*part.bounds)
        assert np.array_equal(part.read(1), whole.read(1, window=window))
    assert wpm._covers(out / "BAND4.tif", ground, wpm._OFF_M[level])


def test_blocks_that_touch_are_placed_together():
    near, far = [(1, 1), (2, 2), (2, 3)], [(9, 1)]
    assert wpm._groups([*near, *far]) == [near, far]


def _hue(colours: np.ndarray) -> np.ndarray:
    return colours / colours.mean(-1, keepdims=True)


def test_a_hard_edge_has_the_hue_of_the_ground_around():
    light = np.full((160, 160), 0.1, np.float32)
    light[:, 80:] = 0.7
    # Its red is seen from another side.
    colours = np.dstack([np.roll(light, 3, 1), light, light])[:, 20:-20]
    calm = wpm._calmed(colours, light[:, 20:-20] * wpm._WHITE * wpm._MOST)
    assert np.abs(_hue(colours) - 1).max() > 0.5
    assert np.abs(_hue(calm) - 1).max() < 0.1
    assert np.allclose(calm.mean(-1), colours.mean(-1), atol=1e-4)


def test_a_field_keeps_its_colour():
    colours = np.full((160, 160, 3), 0.1, np.float32)
    colours[40:120, 40:120] = 0.05, 0.2, 0.05
    light = colours.mean(-1) * wpm._WHITE * wpm._MOST
    calm = wpm._calmed(colours, light)
    assert np.abs(_hue(calm) - _hue(colours)).max() < 0.1
