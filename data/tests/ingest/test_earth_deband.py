"""Tests for the seam corrections of the Sentinel-2 quarterly mosaics."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from space_map_data.ingest.providers.textures import earth_deband as d

_SIZE_M = 20_000
_LINE_M = 10_000


def _geometry() -> d.Geometry:
    """A 20 km tile split by one granule edge, north-south at 10 km."""
    return d.Geometry(
        "T",
        32633,
        0.0,
        float(_SIZE_M),
        10.0,
        10.0,
        _SIZE_M // 10,
        _SIZE_M // 10,
        np.array([[1.0, 0.0]]),
        np.array([float(_LINE_M)]),
        np.zeros((1, 3)),
        np.array([False]),
        np.zeros((1, d._PROFILE_T.size), dtype=np.float32),
        np.array([[0, -1, -1, -1]], dtype=np.int32),
        np.array([[1, 0, 0, 0]], dtype=np.int8),
        np.array([[False], [True]]),
    )


def _grid(reflectance: np.ndarray, elevation: np.ndarray | None = None) -> Any:
    """A coarse grid over the tile, all land."""
    grid = object.__new__(d._Grid)
    grid.step = 40.0
    n = reflectance.shape[0]
    grid.x = np.arange(n) * grid.step + grid.step / 2
    grid.y = _SIZE_M - grid.x
    grid.xx, grid.yy = np.meshgrid(grid.x, grid.y)
    grid.valid = np.ones((n, n), dtype=bool)
    grid.reflectance = reflectance
    grid.elevation = np.zeros((n, n, 1)) if elevation is None else elevation[..., None]
    grid.surface = {"land": grid.valid, "water": np.zeros((n, n), dtype=bool)}
    grid.bright = reflectance.min(axis=-1) > d._BRIGHT
    grid.luminance = reflectance.mean(axis=-1)
    return grid


def _ground(seed: int = 1) -> np.ndarray:
    n = _SIZE_M // 40
    rng = np.random.default_rng(seed)
    return 0.15 + rng.normal(0, 0.004, (n, n, 3)) + np.array([0.0, 0.01, 0.02])


def _plus(grid_like: np.ndarray) -> np.ndarray:
    n = grid_like.shape[0]
    return np.broadcast_to(np.arange(n) * 40 + 20 > _LINE_M, (n, n))


def _land(grid: Any) -> tuple[np.ndarray, np.ndarray]:
    measured = d._measure_line(grid, _geometry(), 0, d._GRANULE_NEAR_M)
    steps = np.array([step[0] for step, _, _ in measured.values()])
    trust = np.array([trust[0] for _, trust, _ in measured.values()])
    return steps, trust


def test_a_colour_step_on_flat_ground_is_measured_and_trusted():
    ground = _ground()
    ground[_plus(ground)] += (0.01, 0.006, 0.004)

    steps, trust = _land(_grid(ground))

    assert len(steps) >= 5
    assert np.allclose(np.median(steps, axis=0), (0.01, 0.006, 0.004), atol=1e-3)
    assert np.median(trust) > 0.5


def test_more_snow_on_one_side_is_not_a_step():
    ground = _ground()
    rng = np.random.default_rng(2)
    snow = _plus(ground) & (rng.random(ground.shape[:2]) < 0.3)
    ground[snow] = 0.7

    _, trust = _land(_grid(ground))

    assert trust.max() < 0.05


def test_a_step_along_a_cliff_is_not_trusted():
    ground = _ground()
    ground[_plus(ground)] += 0.01
    elevation = np.where(_plus(ground), 150.0, 0.0)

    _, trust = _land(_grid(ground, elevation))

    assert trust.max() < 0.05


def _seams(steps: np.ndarray) -> d.Seams:
    """Bins along the edge, each measuring ``steps[i]`` on land."""
    n = len(steps)
    y = np.linspace(2000, _SIZE_M - 2000, n)
    point = np.column_stack((np.full(n, float(_LINE_M)), y))
    step = np.zeros((n, 2, 3))
    step[:, 0] = steps[:, None]
    trust = np.zeros((n, 2))
    trust[:, 0] = 1
    return d.Seams(
        _geometry(),
        point,
        point + (200, 0),
        point - (200, 0),
        step,
        trust,
        np.full((n, 2), 20.0),
        np.zeros((0, 2)),
        np.zeros(n, dtype=np.int16),
        np.zeros(0, dtype=np.int16),
        np.zeros(0),
        np.zeros((0, d._PROFILE_T.size, 3), dtype=np.float32),
    )


def test_a_bad_bin_is_outvoted():
    steps = np.array([100.0] * 6 + [800.0])

    solved = d.solve({"T": _seams(steps)}, cast(Any, None))["T"]

    pieces = solved.coefficients
    assert pieces[1, 0, 0] - pieces[0, 0, 0] == pytest.approx(-100, abs=15)
    assert np.abs(pieces[:, 1]).max() < 1
    # What is left near the bad bin stays small: it is outvoted there too.
    assert np.abs(solved.local[:, 0]).max() < 60
    assert np.abs(solved.local[:, 1]).max() < 1


def test_what_the_pieces_leave_is_taken_off_along_the_line():
    # The step grows along the line, which one offset per side cannot follow.
    steps = np.linspace(50, 250, 9)
    seams = _seams(steps)
    solved = d.solve({"T": seams}, cast(Any, None))
    deband = d.Deband.pack({"T": seams}, solved)
    raster = cast(Any, SimpleNamespace(path=Path("T.tif")))
    rows = ((_SIZE_M - seams.point[:, 1]) / 10).astype(int)
    left = (_LINE_M - 300) // 10
    right = (_LINE_M + 300) // 10
    land = np.ones(len(rows))

    west = deband.offsets(raster, rows, np.full(len(rows), left), land)
    east = deband.offsets(raster, rows, np.full(len(rows), right), land)

    assert west is not None and east is not None
    remaining = steps + (east - west)[:, 0]
    assert np.abs(remaining[1:-1]).max() < 0.25 * steps.max()


def test_corrections_round_trip_and_blend_land_and_water(tmp_path: Path):
    coefficients = np.zeros((2, 2, 3, 3), dtype=np.float32)
    coefficients[0, 0, 0] = (10, 20, 30)
    coefficients[1, 0, 0] = (-10, -20, -30)
    coefficients[1, 1, 0] = (40, 40, 40)
    seams = _seams(np.zeros(3))
    correction = d.Correction(coefficients, np.zeros((3, 2, 3), dtype=np.float32))
    path = tmp_path / "2026-Q1.npz"
    d.Deband.pack({"T": seams}, {"T": correction}).save(path, "k")

    assert d.Deband.load(path, "other") is None
    deband = d.Deband.load(path, "k")
    assert deband is not None
    raster = cast(Any, SimpleNamespace(path=Path("T.tif")))
    rows = np.array([1000, 1000, 1000])
    cols = np.array([100, 1900, 1900])
    offsets = deband.offsets(raster, rows, cols, np.array([1.0, 1.0, 0.5]))

    assert offsets is not None
    assert offsets.tolist() == [[10, 20, 30], [-10, -20, -30], [15, 10, 5]]
    other = cast(Any, SimpleNamespace(path=Path("U.tif")))
    assert deband.offsets(other, rows, cols, np.ones(3)) is None


def test_the_staircase_is_flattened_over_water_only():
    seams = _seams(np.zeros(3))
    seams.band_line = np.zeros(2, dtype=np.int16)
    seams.band_s = np.array([-6000.0, 6000.0])
    seams.band = np.zeros((2, d._PROFILE_T.size, 3), dtype=np.float32)
    seams.band[:, np.abs(d._PROFILE_T) < 500, 0] = 50
    seams.trust[:, 1] = 1
    correction = d.Correction(
        np.zeros((2, 2, 3, 3), dtype=np.float32), np.zeros((3, 2, 3), np.float32)
    )
    deband = d.Deband.pack({"T": seams}, {"T": correction})
    raster = cast(Any, SimpleNamespace(path=Path("T.tif")))
    rows = np.full(3, _SIZE_M // 20)
    cols = np.array([_LINE_M // 10, _LINE_M // 10, (_LINE_M + 3000) // 10])

    offsets = deband.offsets(raster, rows, cols, np.array([0.0, 1.0, 0.0]))

    assert offsets is not None
    assert offsets.tolist() == [[-50, 0, 0], [0, 0, 0], [0, 0, 0]]


def test_offsets_skip_no_pixel_that_a_line_reaches(monkeypatch: pytest.MonkeyPatch):
    # A granule edge and a bent swath edge, with what the pieces leave along
    # both and a staircase over water. One block over the whole tile works out
    # every point; the usual blocks must give the same offsets.
    rng = np.random.default_rng(3)
    g = _geometry()
    g.normal = np.array([[1.0, 0.0], [0.0, 1.0]])
    g.offset = np.array([float(_LINE_M), float(_LINE_M)])
    g.bend = np.array([[0.0, 0.0, 0.0], [2e5, 5000.0, 0.0]])
    g.swath = np.array([False, True])
    rise = d._smoothstep(d._PROFILE_T, (-1500.0, 1500.0))
    g.profile = np.stack([np.zeros_like(rise), rise]).astype(np.float32)
    g.bit_lines = np.array([[0, -1, -1, -1], [1, -1, -1, -1]], dtype=np.int32)
    g.bit_signs = np.array([[1, 0, 0, 0], [1, 0, 0, 0]], dtype=np.int8)
    g.pieces = np.array([[0, 0], [0, 1], [1, 0], [1, 1]], dtype=bool)
    along = np.linspace(-9000, 9000, 7)
    point = np.concatenate(
        [np.column_stack((np.full(7, float(_LINE_M)), _LINE_M + along))]
        + [np.array([g.on(1, s) for s in along])]
    )
    seams = d.Seams(
        g,
        point,
        point,
        point,
        np.zeros((14, 2, 3)),
        np.ones((14, 2)),
        np.ones((14, 2)),
        np.zeros((0, 2)),
        np.repeat(np.arange(2), 7).astype(np.int16),
        np.ones(2, dtype=np.int16),
        np.array([-5000.0, 5000.0]),
        rng.normal(0, 30, (2, d._PROFILE_T.size, 3)).astype(np.float32),
    )
    correction = d.Correction(
        rng.normal(0, 30, (4, 2, 3, 3)).astype(np.float32),
        rng.normal(0, 30, (14, 2, 3)).astype(np.float32),
    )
    raster = cast(Any, SimpleNamespace(path=Path("T.tif")))
    rows, cols = (
        a.ravel() for a in np.mgrid[0 : _SIZE_M // 10 : 3, 0 : _SIZE_M // 10 : 3]
    )
    order = rng.permutation(rows.size)
    rows, cols, land = rows[order], cols[order], rng.uniform(0, 1, rows.size)

    blocks = d.Deband.pack({"T": seams}, {"T": correction}).offsets(
        raster, rows, cols, land
    )
    monkeypatch.setattr(d, "_BLOCK", 1 << 20)
    points = d.Deband.pack({"T": seams}, {"T": correction}).offsets(
        raster, rows, cols, land
    )

    assert blocks is not None and points is not None
    assert np.abs(points).max() > 0
    assert np.array_equal(blocks, points)
