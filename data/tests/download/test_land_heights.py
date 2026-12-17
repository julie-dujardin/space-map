"""Tests for the merge of the GLO-90 tiles into Earth's land heights."""

from pathlib import Path

import numpy as np
import pytest
import shapefile
import tifffile

from space_map_data.download.providers.images import land_heights
from space_map_data.download.providers.images.land_heights import (
    render_land_heights,
    tile_cell,
    to_columns,
)

# 16 px cells keep the global grid small; 4 px tier pixels.
CELL, REDUCTION = 16, 4


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.setattr(land_heights, "CELL", CELL)
    monkeypatch.setattr(land_heights, "TIER_REDUCTION", REDUCTION)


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


def _box(west: float, south: float, east: float, north: float) -> shapefile.PointsT:
    """A clockwise ring."""
    return [(west, south), (west, north), (east, north), (east, south), (west, south)]


def _tile(directory: Path, south: int, west: int, pixels: np.ndarray) -> Path:
    ns, ew = ("S" if south < 0 else "N"), ("W" if west < 0 else "E")
    name = f"Copernicus_DSM_COG_30_{ns}{abs(south):02d}_00_{ew}{abs(west):03d}_00_DEM"
    path = directory / f"{name}.tif"
    tifffile.imwrite(path, pixels.astype(np.float32))
    return path


def _render(tmp_path: Path, tiles: dict, sea: list) -> tuple[np.ndarray, np.ndarray]:
    render_land_heights(
        tiles=tiles,
        water=_polygons(tmp_path / "water", sea),
        full_path=tmp_path / "full.tif",
        tier_path=tmp_path / "tier.tif",
    )
    return tifffile.imread(tmp_path / "full.tif"), tifffile.imread(
        tmp_path / "tier.tif"
    )


def _cell(full: np.ndarray, south: int, west: int) -> np.ndarray:
    row, column = (89 - south) * CELL, (west + 180) * CELL
    return full[row : row + CELL, column : column + CELL]


class TestTileCell:
    """A tile name gives its south and west edge."""

    @pytest.mark.parametrize(
        ("name", "cell"),
        [
            ("Copernicus_DSM_COG_30_N47_00_E008_00_DEM", (47, 8)),
            ("Copernicus_DSM_COG_30_S90_00_W180_00_DEM", (-90, -180)),
            ("Copernicus_DSM_COG_30_N00_00_W001_00_DEM", (0, -1)),
        ],
    )
    def test_cells(self, name, cell):
        assert tile_cell(name) == cell

    def test_other_names_fail(self):
        with pytest.raises(ValueError):
            tile_cell("Copernicus_DSM_COG_30_N47_00_E008_00_WBM")


class TestToColumns:
    """Columns lie between the points, the first beside the west tile's."""

    def test_full_width_takes_the_mean_of_two_points(self):
        points = np.tile(np.arange(CELL, dtype=np.float32), (CELL, 1))
        out = to_columns(points, np.full(CELL, -1.0, np.float32))
        assert out[0, 0] == pytest.approx(-0.5)
        assert out[0, 1:] == pytest.approx(np.arange(CELL - 1) + 0.5)

    def test_narrow_tile_is_interpolated(self):
        # A point every fourth column of the grid.
        points = np.tile(np.arange(CELL // 4, dtype=np.float32), (CELL, 1))
        out = to_columns(points, np.full(CELL, -1.0, np.float32))
        # Column j lies (j - 0.5) / 4 points east of the first.
        expected = np.minimum((np.arange(CELL) - 0.5) / 4, CELL // 4 - 1)
        assert out[0] == pytest.approx(expected)


class TestRenderLandHeights:
    """Land keeps its heights; the sea and the cells with no tile are 0."""

    def test_sea_polygon_is_flat_and_land_keeps_its_height(self, tmp_path):
        land = np.full((CELL, CELL), 120.0)
        tiles = {(47, 8): _tile(tmp_path, 47, 8, land)}
        # The southern half of the cell is sea.
        full, tier = _render(tmp_path, tiles, [[_box(8, 47, 9, 47.5)]])
        cell = _cell(full, 47, 8)
        # Rows are points from the north edge: row i at 48 - i/CELL degrees.
        assert (cell[: CELL // 2 - 1, 1:] == 120.0).all()
        assert (cell[CELL // 2 + 1 :, 1:] == 0.0).all()
        side = CELL // REDUCTION
        top = (89 - 47) * side
        assert tier[top, (8 + 180) * side + 1] == pytest.approx(120.0)
        assert tier[top + side - 1, (8 + 180) * side + 1] == 0.0

    def test_missing_tiles_and_their_edges_are_zero(self, tmp_path):
        land = np.full((CELL, CELL), 50.0)
        tiles = {(10, 20): _tile(tmp_path, 10, 20, land)}
        full, _ = _render(tmp_path, tiles, [])
        cell = _cell(full, 10, 20)
        # Its first column is halfway to the empty tile west of it.
        assert cell[:, 0] == pytest.approx(25.0)
        assert (cell[:, 1:] == 50.0).all()
        assert np.count_nonzero(full) == CELL * CELL
        with tifffile.TiffFile(tmp_path / "full.tif") as tif:
            counts = tif.pages[0].databytecounts
            # The land cell, and the first one that tifffile needs.
            assert sum(1 for count in counts if count) == 2

    def test_land_below_sea_level_and_the_caspian_keep_their_heights(self, tmp_path):
        low = np.full((CELL, CELL), -28.0)
        tiles = {
            (40, 50): _tile(tmp_path, 40, 50, low),
            (52, 4): _tile(tmp_path, 52, 4, low),
        }
        full, _ = _render(tmp_path, tiles, [[_box(50, 40, 51, 41)]])
        assert (_cell(full, 40, 50)[:, 1:] == -28.0).all()
        assert (_cell(full, 52, 4)[:, 1:] == -28.0).all()

    def test_west_neighbour_across_the_antimeridian(self, tmp_path):
        tiles = {
            (-17, 179): _tile(tmp_path, -17, 179, np.full((CELL, CELL), 10.0)),
            (-17, -180): _tile(tmp_path, -17, -180, np.full((CELL, CELL), 30.0)),
        }
        full, _ = _render(tmp_path, tiles, [])
        assert _cell(full, -17, -180)[:, 0] == pytest.approx(20.0)

    def test_heights_are_rounded_to_the_quantum(self, tmp_path):
        land = np.full((CELL, CELL), 100.0 + 1 / 100)
        full, _ = _render(tmp_path, {(0, 0): _tile(tmp_path, 0, 0, land)}, [])
        assert _cell(full, 0, 0)[0, 1] == 100.0

    def test_grid_is_placed_by_its_geotiff_tags(self, tmp_path):
        land = np.full((CELL, CELL), 1.0)
        _render(tmp_path, {(0, 0): _tile(tmp_path, 0, 0, land)}, [])
        with tifffile.TiffFile(tmp_path / "full.tif") as tif:
            tags = tif.pages.first.geotiff_tags
            assert tags is not None
            west, north = tags["ModelTiepoint"][3:5]
            assert west == pytest.approx(-180 - 1 / CELL)
            assert north == pytest.approx(90 + 0.5 / CELL)
