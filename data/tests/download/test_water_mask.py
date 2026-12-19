"""Tests for the banded quarterly water mask renderer."""

from pathlib import Path

import numpy as np
import pytest
import shapefile
import tifffile
from PIL import Image
from scipy import ndimage

from space_map_data.download.providers.images import water_mask
from space_map_data.download.providers.images.water_mask import (
    _open,
    render_water_masks,
)

# A 5° grid. The Water Bodies cover 80°N to 60°S: rows 2 to 29 of 36.
WIDTH, HEIGHT, BAND, TIER = 72, 36, 16, 4
WATER_TOP, WATER_ROWS = 2, 28
WATER, DRY, CLOUD, SEA = 70, 255, 251, 0


def _polygons(path: Path, rings: list[list[shapefile.PointsT]]) -> Path:
    """One feature per entry, each a list of rings (outer clockwise)."""
    writer = shapefile.Writer(str(path), shapeType=shapefile.POLYGON)
    # pyshp types its field decorator as taking the writer.
    writer.field("id", "N")  # ty: ignore[invalid-argument-type]
    for i, parts in enumerate(rings):
        writer.poly(parts)
        writer.record(i)
    writer.close()
    return path.with_suffix(".shp")


def _ground(path: Path, high: tuple[tuple[int, int], ...] = ()) -> Path:
    """ETOPO tiles of one pixel: 5 m below the sea, or 5 m above it in the
    tiles of ``high``, by north and west edge."""
    path.mkdir(exist_ok=True)
    for north in range(-75, 91, 15):
        for west in range(-180, 180, 15):
            name = (
                f"ETOPO_2022_v1_15s_{'S' if north < 0 else 'N'}{abs(north):02d}"
                f"{'W' if west < 0 else 'E'}{abs(west):03d}_surface.tif"
            )
            level = 5.0 if (north, west) in high else -5.0
            tifffile.imwrite(path / name, np.full((1, 1), level, np.float32))
    return path


def _month(path: Path, values: np.ndarray | None = None) -> Path:
    """A Water Bodies GeoTIFF, dry unless given ``values``."""
    if values is None:
        values = np.full((WATER_ROWS, WIDTH), DRY, np.uint8)
    geo = [
        (33550, 12, 3, (5.0, 5.0, 0.0), True),
        (33922, 12, 6, (0.0, 0.0, 0.0, -180.0, 80.0, 0.0), True),
    ]
    tifffile.imwrite(path, values, tile=(16, 16), compression="zlib", extratags=geo)
    return path


def _seen(*pixels: tuple[int, int], value: int = WATER) -> np.ndarray:
    """A month that saw ``value`` at the global (row, column) ``pixels``."""
    values = np.full((WATER_ROWS, WIDTH), DRY, np.uint8)
    for row, column in pixels:
        values[row - WATER_TOP, column] = value
    return values


def _box(west: float, south: float, east: float, north: float) -> shapefile.PointsT:
    """A clockwise ring."""
    return [(west, south), (west, north), (east, north), (east, south), (west, south)]


# GSHHG land over the whole globe: no ocean beyond OSM's.
GLOBE = [_box(-180, -90, 180, 90)]


def _render(
    tmp_path: Path,
    ocean,
    months: dict[str, list[np.ndarray | None]] | None = None,
    band_rows: int = BAND,
    land: list[list[shapefile.PointsT]] | None = None,
    high: tuple[tuple[int, int], ...] = (),
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    months = months or {"2026-Q1": [None]}
    files = {
        quarter: [
            _month(tmp_path / f"{quarter}-{i}.tif", values)
            for i, values in enumerate(seen)
        ]
        for quarter, seen in months.items()
    }
    masks = {quarter: tmp_path / f"mask-{quarter}.tif" for quarter in months}
    render_water_masks(
        ocean=_polygons(tmp_path / "ocean", ocean),
        shorelines=_polygons(tmp_path / "land", land or [GLOBE]),
        elevation=_ground(tmp_path / "etopo", high),
        months=files,
        masks=masks,
        tier_path=tmp_path / "mask.png",
        band_rows=band_rows,
        tier_reduction=TIER,
        opening=1,
    )
    assert not list(tmp_path.glob(".*"))
    return (
        {quarter: tifffile.imread(path) for quarter, path in masks.items()},
        np.asarray(Image.open(tmp_path / "mask.png")),
    )


def _one(tmp_path: Path, ocean, **kwargs) -> np.ndarray:
    masks, _ = _render(tmp_path, ocean, **kwargs)
    (mask,) = masks.values()
    return mask


class TestCoastlines:
    """The polygons are drawn in bands, area-averaged."""

    def test_polygon_across_bands_fills_both(self, tmp_path):
        """The eastern hemisphere, from 60°N to 60°S: rows 6 to 29 of 36."""
        full = _one(tmp_path, [[_box(0, -60, 180, 60)]])
        assert full.shape == (HEIGHT, WIDTH)
        assert full[7:29, 37:].min() == 255
        assert full[:, :35].max() == 0
        assert full[:5].max() == 0 and full[31:].max() == 0

    def test_hole_stays_land(self, tmp_path):
        sea = [_box(-90, -45, 0, 45), _box(-60, -20, -30, 20)[::-1]]
        full = _one(tmp_path, [sea])
        assert full[11, 20] == 255
        assert full[18, 27] == 0

    def test_edge_texel_holds_the_water_fraction(self, tmp_path):
        """A box edge at the middle of a texel covers half of it."""
        half = 360.0 / WIDTH / 2
        full = _one(tmp_path, [[_box(half, -60, 180, 60)]])
        assert 100 < full[18, 36] < 156

    def test_bands_draw_as_one_canvas(self, tmp_path):
        """Vertices off the texel grid, on both sides of the band edge."""
        triangle: shapefile.PointsT = [
            (-170.3, 79.1),
            (171.1, 67.7),
            (3.7, -81.3),
            (-170.3, 79.1),
        ]
        seen = _seen((18, 26), (18, 27), (19, 26), (19, 27))
        masks = []
        # 48 rows hold the whole map in one band. TIFF tiles are multiples of 16.
        for band in (BAND, 48):
            out = tmp_path / str(band)
            out.mkdir()
            masks.append(
                _one(out, [[triangle]], months={"2026-Q1": [seen]}, band_rows=band)
            )
        assert masks[0][18:20, 26:28].min() == 255
        np.testing.assert_array_equal(masks[0], masks[1])

    def test_null_record_at_the_end_is_skipped(self, tmp_path):
        writer = shapefile.Writer(str(tmp_path / "ocean"), shapeType=shapefile.POLYGON)
        writer.field("id", "N")  # ty: ignore[invalid-argument-type]
        writer.poly([_box(0, -60, 180, 60)])
        writer.record(0)
        writer.null()
        writer.record(1)
        writer.close()
        render_water_masks(
            ocean=tmp_path / "ocean.shp",
            shorelines=_polygons(tmp_path / "land", [GLOBE]),
            elevation=tmp_path,
            months={"2026-Q1": [_month(tmp_path / "month.tif")]},
            masks={"2026-Q1": tmp_path / "mask.tif"},
            tier_path=tmp_path / "mask.png",
            band_rows=BAND,
            tier_reduction=TIER,
        )
        assert tifffile.imread(tmp_path / "mask.tif")[7:29, 37:].min() == 255


class TestWaterBodies:
    """Inland water is the share of the quarter's months that saw it."""

    def test_only_water_counts(self, tmp_path):
        months = [
            _seen((18, 26)),
            _seen((18, 27), value=CLOUD),
            _seen((19, 26), value=SEA),
        ]
        full = _one(tmp_path, [], months={"2026-Q1": months})
        assert full[18, 26] == 85
        assert full.sum() == 85

    def test_rows_follow_the_80th_parallel(self, tmp_path):
        """The first and last rows the product covers."""
        full = _one(tmp_path, [], months={"2026-Q1": [_seen((2, 0), (29, 71))]})
        assert full[2, 0] == 255 and full[29, 71] == 255
        assert full.sum() == 2 * 255

    def test_share_of_the_months_of_the_quarter(self, tmp_path):
        """Two quarters of three months: water seen in one month of six is a
        third water in its quarter, and in three of six all water in both."""
        masks, _ = _render(
            tmp_path,
            [],
            months={
                "2026-Q1": [_seen((10, 3), (20, 50)), _seen((10, 3)), None],
                "2026-Q2": [_seen((10, 3)), None, _seen((25, 70))],
            },
        )
        q1, q2 = masks["2026-Q1"], masks["2026-Q2"]
        assert (q1[10, 3], q1[20, 50], q1[25, 70]) == (255, 85, 0)
        assert (q2[10, 3], q2[20, 50], q2[25, 70]) == (255, 0, 85)
        assert np.count_nonzero(q1) == np.count_nonzero(q2) == 2

    def test_each_quarter_has_its_own_months(self, tmp_path):
        masks, _ = _render(
            tmp_path,
            [],
            months={
                "2025-Q4": [_seen((10, 3)), None],
                "2026-Q1": [_seen((20, 50)), None],
            },
        )
        assert np.argwhere(masks["2025-Q4"]).tolist() == [[10, 3]]
        assert np.argwhere(masks["2026-Q1"]).tolist() == [[20, 50]]

    def test_water_adds_to_the_coastlines(self, tmp_path):
        """A texel half under a coastline edge and seen as water is water."""
        half = 360.0 / WIDTH / 2
        full = _one(
            tmp_path,
            [[_box(half, -60, 180, 60)]],
            months={"2026-Q1": [_seen((16, 36))]},
        )
        assert full[16, 36] == 255
        assert 100 < full[18, 36] < 156


def test_tier_is_the_mean_of_the_quarters_reduced(tmp_path):
    """A 4×4 block under the sea in both quarters, and one under inland water
    for one month of two in one quarter of two."""
    block = [(row, column) for row in range(8, 12) for column in range(16, 20)]
    masks, tier = _render(
        tmp_path,
        [[_box(-160, 30, -140, 50)]],
        months={"2025-Q4": [_seen(*block), None], "2026-Q1": [None, None]},
    )
    assert tier.shape == (HEIGHT // TIER, WIDTH // TIER)
    assert tier[2, 1] == 255
    assert tier[2, 4] == 64
    mean = (masks["2025-Q4"].astype(int) + masks["2026-Q1"]) / 2
    reduced = mean.reshape(HEIGHT // TIER, TIER, WIDTH // TIER, TIER).mean(axis=(1, 3))
    assert np.abs(tier - reduced).max() <= 1


class TestSharedWater:
    """What every quarter has: the GSHHG ocean beyond OSM's, and lasting water."""

    @staticmethod
    def _inlet(west: float, east: float) -> list[list[shapefile.PointsT]]:
        """GSHHG land around an inlet from 10°S to 10°N, which OSM closes.
        Pillow fills the edges of the land, so the inlet is the texels
        strictly inside."""
        return [
            [_box(-180, 10, 180, 90)],
            [_box(-180, -90, 180, -10)],
            [_box(-180, -10, west, 10)],
            [_box(east, -10, 180, 10)],
        ]

    def test_wide_gshhg_ocean_beyond_osm_is_water(self, tmp_path):
        full = _one(tmp_path, [], land=self._inlet(-150, -130))
        assert full[17:20, 7:10].min() == 255
        assert full.sum() == 9 * 255

    def test_narrow_gshhg_ocean_is_not(self, tmp_path):
        """One texel wide: where the lines disagree along a coast."""
        assert _one(tmp_path, [], land=self._inlet(-150, -140)).sum() == 0

    @staticmethod
    def _bay(south: float, north: float) -> list[list[shapefile.PointsT]]:
        """GSHHG land around a bay from 150°W to 90°W, which OSM closes."""
        return [
            [_box(-180, north, 180, 90)],
            [_box(-180, -90, 180, south)],
            [_box(-180, south, -150, north)],
            [_box(-90, south, 180, north)],
        ]

    def test_a_piece_mostly_low_is_water_whole(self, tmp_path):
        """No notch where ETOPO's cells read high: 3 of its 11 columns."""
        (tmp_path / "low").mkdir()
        (tmp_path / "part").mkdir()
        land = self._bay(-15, 15)
        flat = _one(tmp_path / "low", [], land=land)
        assert flat.sum() > 0
        part = _one(tmp_path / "part", [], land=land, high=((15, -120), (0, -120)))
        assert np.array_equal(part, flat)

    def test_a_piece_mostly_high_is_dropped_whole(self, tmp_path):
        """Land reclaimed since GSHHG: ETOPO puts most of it above the sea."""
        high = tuple((north, west) for north in (15, 0) for west in (-150, -135, -120))
        full = _one(tmp_path, [], land=self._bay(-15, 15), high=high)
        assert full.sum() == 0

    def test_a_piece_across_bands_is_decided_as_one(self, tmp_path):
        """The bay's rows above 16 are all high, 4 of its 10 rows in all."""
        (tmp_path / "low").mkdir()
        (tmp_path / "part").mkdir()
        land = self._bay(-30, 25)
        flat = _one(tmp_path / "low", [], land=land)
        assert flat[:16].sum() > 0 and flat[16:].sum() > 0
        high = tuple(
            (north, west) for north in (30, 15) for west in range(-150, -90, 15)
        )
        part = _one(tmp_path / "part", [], land=land, high=high)
        assert np.array_equal(part, flat)

    def test_gshhg_counts_only_where_the_water_bodies_left_the_sea_out(self, tmp_path):
        """North of 80°N the product has no data, so GSHHG adds nothing."""
        land = [[_box(-180, -90, 180, 80)]]
        assert _one(tmp_path, [], land=land).sum() == 0

    def test_osm_sea_stays_as_drawn(self, tmp_path):
        """GSHHG ocean under OSM's partial coast texel does not fill it."""
        half = 360.0 / WIDTH / 2
        land = [[*GLOBE, _box(-180, -60, 180, 60)[::-1]]]
        full = _one(tmp_path, [[_box(half, -60, 180, 60)]], land=land)
        assert 100 < full[18, 36] < 156
        assert full[18, 30] == 255

    def test_water_seen_half_the_months_is_in_every_quarter(self, tmp_path):
        masks, _ = _render(
            tmp_path,
            [],
            months={
                "2025-Q4": [_seen((10, 3), (20, 50)), None],
                "2026-Q1": [_seen((10, 3)), None],
            },
        )
        assert np.argwhere(masks["2026-Q1"]).tolist() == [[10, 3]]
        assert np.argwhere(masks["2025-Q4"]).tolist() == [[10, 3], [20, 50]]


def test_opening_by_spans_matches_the_whole_width():
    rng = np.random.default_rng(1)
    mask = np.zeros((40, 400), bool)
    mask[:, 30:90] = rng.random((40, 60)) < 0.8
    mask[:, 200:260] = rng.random((40, 60)) < 0.8
    whole = mask.view(np.uint8)
    for filter1d in (ndimage.minimum_filter1d, ndimage.maximum_filter1d):
        whole = filter1d(whole, 5, axis=1, mode="wrap")
        whole = filter1d(whole, 5, axis=0, mode="nearest")
    assert np.array_equal(_open(mask, 2), whole.view(bool))
    mask[:, :3] = mask[:, -3:] = True
    assert _open(mask, 2)[:, 0].all()


def test_a_failed_run_leaves_no_files(tmp_path, monkeypatch):
    calls = []

    def fail_late(pixels, factor, layers=1):
        calls.append(factor)
        if len(calls) > 4:
            raise RuntimeError("stop")
        return reduce(pixels, factor, layers)

    reduce = water_mask._reduce
    monkeypatch.setattr(water_mask, "_reduce", fail_late)
    with pytest.raises(RuntimeError, match="stop"):
        _render(tmp_path, [[_box(0, -60, 180, 60)]])
    assert not list(tmp_path.glob("mask*")) and not list(tmp_path.glob(".*"))


def test_chunks_of_rows_draw_as_one_canvas(tmp_path, monkeypatch):
    """A slanted coast and an island, drawn 3 rows at a time and whole."""
    ocean = [
        [[(-170, -70), (-170, 70), (100, 70), (-20, -70), (-170, -70)]],
        [_box(120, -40, 170, 40), _box(130, -20, 160, 20)[::-1]],
    ]
    (tmp_path / "whole").mkdir()
    (tmp_path / "chunked").mkdir()
    whole = _one(tmp_path / "whole", ocean)
    monkeypatch.setattr(water_mask, "DRAW_ROWS", 3)
    assert np.array_equal(_one(tmp_path / "chunked", ocean), whole)
