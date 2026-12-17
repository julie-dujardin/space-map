"""Tests for the banded quarterly water mask renderer."""

from pathlib import Path

import numpy as np
import shapefile
import tifffile
from PIL import Image

from space_map_data.download.providers.images.water_mask import render_water_masks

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


def _render(
    tmp_path: Path,
    ocean,
    months: dict[str, list[np.ndarray | None]] | None = None,
    band_rows: int = BAND,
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
        months=files,
        masks=masks,
        tier_path=tmp_path / "mask.png",
        band_rows=band_rows,
        tier_reduction=TIER,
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
            months={"2026-Q1": [_month(tmp_path / "month.tif")]},
            masks={"2026-Q1": tmp_path / "mask.tif"},
            tier_path=tmp_path / "mask.png",
            band_rows=BAND,
            tier_reduction=TIER,
        )
        assert tifffile.imread(tmp_path / "mask.tif")[7:29, 37:].min() == 255


class TestWaterBodies:
    """Inland water is where a month of the quarter saw it."""

    def test_only_water_counts(self, tmp_path):
        months = [
            _seen((18, 26)),
            _seen((18, 27), value=CLOUD),
            _seen((19, 26), value=SEA),
        ]
        full = _one(tmp_path, [], months={"2026-Q1": months})
        assert full[18, 26] == 255
        assert full.sum() == 255

    def test_rows_follow_the_80th_parallel(self, tmp_path):
        """The first and last rows the product covers."""
        full = _one(tmp_path, [], months={"2026-Q1": [_seen((2, 0), (29, 71))]})
        assert full[2, 0] == 255 and full[29, 71] == 255
        assert full.sum() == 2 * 255

    def test_any_month_of_the_quarter(self, tmp_path):
        months = [_seen((10, 3)), _seen((20, 50)), _seen((10, 3), (25, 70))]
        full = _one(tmp_path, [], months={"2026-Q1": months})
        assert np.argwhere(full).tolist() == [[10, 3], [20, 50], [25, 70]]

    def test_each_quarter_has_its_own_months(self, tmp_path):
        masks, _ = _render(
            tmp_path,
            [],
            months={"2025-Q4": [_seen((10, 3))], "2026-Q1": [_seen((20, 50))]},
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
    in one quarter of two."""
    block = [(row, column) for row in range(8, 12) for column in range(16, 20)]
    masks, tier = _render(
        tmp_path,
        [[_box(-160, 30, -140, 50)]],
        months={"2025-Q4": [_seen(*block)], "2026-Q1": [None]},
    )
    assert tier.shape == (HEIGHT // TIER, WIDTH // TIER)
    assert tier[2, 1] == 255
    assert tier[2, 4] == 128
    mean = (masks["2025-Q4"].astype(int) + masks["2026-Q1"]) / 2
    reduced = mean.reshape(HEIGHT // TIER, TIER, WIDTH // TIER, TIER).mean(axis=(1, 3))
    assert np.abs(tier - reduced).max() <= 1
