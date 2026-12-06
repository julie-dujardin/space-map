"""Tests for the banded water mask renderer."""

from pathlib import Path

import numpy as np
import shapefile
import tifffile
from PIL import Image

from space_map_data.download.providers.images.water_mask import (
    render_water_mask,
    surface_water_tile_name,
    surface_water_tiles,
)

# 2 texels per 10° surface-water tile.
WIDTH, HEIGHT, BAND = 72, 36, 16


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


def _surface_water(
    path: Path, tiles: dict[tuple[int, int], np.ndarray] | None = None
) -> Path:
    """Every occurrence tile, dry at 2×2 pixels unless given in ``tiles``."""
    path.mkdir()
    tiles = tiles or {}
    dry = np.zeros((2, 2), np.uint8)
    for west, north in surface_water_tiles():
        name = surface_water_tile_name(west, north)
        tifffile.imwrite(path / name, tiles.get((west, north), dry))
    return path


def _box(west: float, south: float, east: float, north: float) -> shapefile.PointsT:
    """A clockwise ring."""
    return [(west, south), (west, north), (east, north), (east, south), (west, south)]


def _render(
    tmp_path: Path, ocean, surface_water=None, band_rows: int = BAND
) -> tuple[np.ndarray, np.ndarray]:
    render_water_mask(
        ocean=_polygons(tmp_path / "ocean", ocean),
        surface_water=_surface_water(tmp_path / "surface-water", surface_water),
        tiles_path=tmp_path / "mask.tif",
        tier_path=tmp_path / "mask.png",
        width=WIDTH,
        height=HEIGHT,
        band_rows=band_rows,
    )
    return tifffile.imread(tmp_path / "mask.tif"), np.asarray(
        Image.open(tmp_path / "mask.png")
    )


class TestRenderWaterMask:
    """The mask is drawn in bands and written in full and reduced."""

    def test_polygon_across_bands_fills_both(self, tmp_path):
        """The eastern hemisphere, from 60°N to 60°S: rows 6 to 29 of 36."""
        full, _ = _render(tmp_path, [[_box(0, -60, 180, 60)]])
        assert full.shape == (HEIGHT, WIDTH)
        assert full[7:29, 37:].min() == 255
        assert full[:, :35].max() == 0
        assert full[:5].max() == 0 and full[31:].max() == 0

    def test_hole_stays_land(self, tmp_path):
        sea = [_box(-90, -45, 0, 45), _box(-60, -20, -30, 20)[::-1]]
        full, _ = _render(tmp_path, [sea])
        assert full[11, 20] == 255
        assert full[18, 27] == 0

    def test_edge_texel_holds_the_water_fraction(self, tmp_path):
        """A box edge at the middle of a texel covers half of it."""
        half = 360.0 / WIDTH / 2
        full, _ = _render(tmp_path, [[_box(half, -60, 180, 60)]])
        assert 100 < full[18, 36] < 156

    def test_bands_draw_as_one_canvas(self, tmp_path):
        """Vertices off the texel grid, on both sides of the band edge."""
        triangle: shapefile.PointsT = [
            (-170.3, 79.1),
            (171.1, 67.7),
            (3.7, -81.3),
            (-170.3, 79.1),
        ]
        seen = {(-50, 0): np.full((2, 2), 100, np.uint8)}
        masks = []
        # 48 rows hold the whole map in one band. TIFF tiles are multiples of 16.
        for band in (BAND, 48):
            out = tmp_path / str(band)
            out.mkdir()
            masks.append(_render(out, [[triangle]], seen, band)[0])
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
        render_water_mask(
            ocean=tmp_path / "ocean.shp",
            surface_water=_surface_water(tmp_path / "surface-water"),
            tiles_path=tmp_path / "mask.tif",
            tier_path=tmp_path / "mask.png",
            width=WIDTH,
            height=HEIGHT,
            band_rows=BAND,
        )
        assert tifffile.imread(tmp_path / "mask.tif")[7:29, 37:].min() == 255

    def test_tier_is_the_full_mask_reduced(self, tmp_path):
        full, tier = _render(tmp_path, [[_box(0, -60, 180, 60)]])
        assert tier.shape == (HEIGHT // 4, WIDTH // 4)
        mean = full.reshape(HEIGHT // 4, 4, WIDTH // 4, 4).mean(axis=(1, 3))
        assert np.abs(tier - mean).max() <= 1

    def test_surface_water_counts_water_seen_half_the_time(self, tmp_path):
        """The tile at 50°W, 0°N: one texel at 50%, one at 49%, one no data."""
        occurrence = np.array([[50, 49], [255, 0]], np.uint8)
        full, _ = _render(tmp_path, [], {(-50, 0): occurrence})
        assert full[18, 26] == 255
        assert full[18, 27] == 0 and full[19, 26] == 0
        assert full.sum() == 255

    def test_surface_water_splits_a_pixel_across_texels(self, tmp_path):
        """3×3 pixels on 2×2 texels: the middle pixel is a ninth of each."""
        occurrence = np.zeros((3, 3), np.uint8)
        occurrence[1, 1] = 100
        full, _ = _render(tmp_path, [], {(-50, 0): occurrence})
        np.testing.assert_array_equal(full[18:20, 26:28], 28)

    def test_surface_water_adds_to_the_coastlines(self, tmp_path):
        """A texel half under a coastline edge and fully seen as water is water."""
        half = 360.0 / WIDTH / 2
        seen = np.full((2, 2), 100, np.uint8)
        full, _ = _render(tmp_path, [[_box(half, -60, 180, 60)]], {(0, 10): seen})
        assert full[16, 36] == 255
        assert 100 < full[18, 36] < 156
