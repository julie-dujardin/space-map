"""Tests for the tile pyramid builder and its place in the texture processor."""

import json
import os
import shutil
import time
import zlib
from dataclasses import replace
from pathlib import Path
from typing import ClassVar, cast

import Imath
import numpy as np
import OpenEXR  # ty: ignore[unresolved-import]  # C extension, no stubs
import pytest
import tifffile
from PIL import Image
from scipy import ndimage

from space_map_data.ingest.providers.textures import (
    TextureProcessor,
    config,
    image_io,
    processor,
    save_webp,
    skybox,
    tiles,
)
from space_map_data.ingest.providers.textures.image_io import (
    HeightRaster,
    colour_ramp,
    colour_values,
    open_height_raster,
)
from space_map_data.ingest.providers.textures.metadata import drawing_digest

TILE = 16


@pytest.fixture(autouse=True)
def _small_tiles(monkeypatch):
    monkeypatch.setattr(config, "TILE_SIZE", TILE)


def _stitch(root, level: int, mode: str | None = None) -> np.ndarray:
    """A whole level read back from its tiles, in ``mode`` when given."""
    rows = []
    for y in range(1 << level):
        row = [
            np.asarray(
                Image.open(root / str(level) / str(x) / f"{y}.webp").convert(mode)
            )
            for x in range(2 << level)
        ]
        rows.append(np.concatenate(row, axis=1))
    return np.concatenate(rows, axis=0)


def _decode_km(rgb: np.ndarray, coding: tiles.HeightCoding) -> np.ndarray:
    code = rgb[..., 0].astype(np.uint32) * 256 + rgb[..., 1]
    return coding.bias_km + coding.step_km * code


def _height_layer(metres: np.ndarray, **placement) -> tiles.Layer:
    raster = HeightRaster(metres, scale=1.0, offset=0.0, unit_km=1e-3, nodata=-32768)
    return tiles.height_layer(raster, tiles.Placement(**placement))


def _terrain(width: int, height: int) -> np.ndarray:
    rng = np.random.default_rng(seed=7)
    return rng.integers(-8000, 21000, size=(height, width)).astype(np.int16)


class TestFinestLevel:
    """The finest level is the first one wide enough for the source."""

    def test_level_holds_the_source(self):
        assert tiles.finest_level(2 * TILE) == 0
        assert tiles.finest_level(4 * TILE) == 1
        assert tiles.finest_level(5 * TILE) == 2

    def test_barely_wider_source_stays_a_level_down(self):
        """Four times the tiles for a few percent of detail is a bad trade."""
        assert tiles.finest_level(int(4 * TILE * 1.05)) == 1


class TestColourPyramid:
    """Lossy colour tiles at every level, in the renderer's alignment."""

    @staticmethod
    def _build(tmp_path, pixels: np.ndarray, **placement) -> tiles.PyramidStats:
        layer = tiles.Layer(pixels, tiles.Placement(**placement))
        return tiles.PyramidBuilder("test", [layer], tmp_path / "out", 1).build()

    @staticmethod
    def _halves() -> np.ndarray:
        """Red over the western half, blue over the eastern."""
        pixels = np.zeros((2 * TILE, 4 * TILE, 3), dtype=np.uint8)
        pixels[:, : 2 * TILE, 0] = 255
        pixels[:, 2 * TILE :, 2] = 255
        return pixels

    def test_every_level_is_fully_tiled(self, tmp_path):
        stats = self._build(tmp_path, self._halves())
        assert stats.tiles == [2, 8]
        assert _stitch(tmp_path / "out", 0).shape == (TILE, 2 * TILE, 3)
        assert _stitch(tmp_path / "out", 1).shape == (2 * TILE, 4 * TILE, 3)

    def test_coarser_level_averages_the_finer_one(self, tmp_path):
        self._build(tmp_path, self._halves())
        west = _stitch(tmp_path / "out", 0)[:, : TILE // 2]
        assert west[..., 0].mean() > 240
        assert west[..., 2].mean() < 15

    def test_source_starting_at_the_prime_meridian_is_shifted(self, tmp_path):
        """The renderer expects 180°W at the left edge."""
        self._build(tmp_path, self._halves(), lon_at_left_deg=0.0)
        west = _stitch(tmp_path / "out", 1)[:, : TILE // 2]
        assert west[..., 2].mean() > 240

    def test_planar_source_reads_like_a_chunky_one(self, tmp_path):
        planar = np.moveaxis(self._halves(), -1, 0)
        layer = tiles.Layer(planar, tiles.Placement(), planar=True)
        tiles.PyramidBuilder("test", [layer], tmp_path / "out", 1).build()
        west = _stitch(tmp_path / "out", 1)[:, : TILE // 2]
        assert west[..., 0].mean() > 240


class TestAlphaPyramid:
    """A grey layer rides in the alpha of the colour tiles."""

    @staticmethod
    def _layers() -> tuple[tiles.Layer, tiles.Layer]:
        """Green land with water over the eastern half."""
        colour = np.zeros((4 * TILE, 8 * TILE, 3), dtype=np.uint8)
        colour[..., 1] = 160
        water = np.zeros((4 * TILE, 8 * TILE), dtype=np.uint8)
        water[:, 4 * TILE :] = 255
        return tiles.Layer(colour, tiles.Placement()), tiles.Layer(
            water, tiles.Placement()
        )

    def test_tiles_hold_the_mask_and_keep_the_colour_under_it(self, tmp_path):
        colour, water = self._layers()
        tiles.PyramidBuilder("test", [colour], tmp_path / "out", 2, alpha=water).build()
        fine = _stitch(tmp_path / "out", 2, "RGBA")
        assert fine[:, : 3 * TILE, 3].max() == 0
        assert fine[:, 5 * TILE :, 3].min() == 255
        # Clear pixels keep their colour.
        assert np.abs(fine[:, : 3 * TILE, 1].astype(int) - 160).max() < 8

    def test_coarser_levels_average_the_mask(self, tmp_path):
        colour, water = self._layers()
        tiles.PyramidBuilder("test", [colour], tmp_path / "out", 2, alpha=water).build()
        fine = _stitch(tmp_path / "out", 2, "RGBA")[..., 3].astype(float)
        coarse = _stitch(tmp_path / "out", 1, "RGBA")[..., 3].astype(float)
        mean = fine.reshape(2 * TILE, 2, 4 * TILE, 2).mean(axis=(1, 3))
        assert np.abs(coarse - mean).max() <= 1

    @pytest.mark.parametrize("quality", [None, 80])
    def test_alpha_quality_sets_how_finely_the_mask_grades(self, tmp_path, quality):
        colour, _ = self._layers()
        # Sixteen levels across each tile.
        ramp = np.tile(np.arange(8 * TILE) % TILE * 17, (4 * TILE, 1)).astype(np.uint8)
        water = tiles.Layer(ramp, tiles.Placement())
        options = {} if quality is None else {"alpha_quality": quality}
        tiles.PyramidBuilder(
            "test", [colour], tmp_path / "out", 2, alpha=water, **options
        ).build()
        fine = _stitch(tmp_path / "out", 2, "RGBA")[..., 3].astype(int)

        assert (np.abs(fine - ramp).max() <= 2) == (quality is not None)

    def test_caps_hold_the_mask(self, tmp_path):
        colour, water = self._layers()
        tiles.CapBuilder(
            "test", True, [colour], tmp_path / "out", 2, alpha=water
        ).build()
        cap = _stitch_cap(tmp_path / "out", 2, "RGBA")
        # East longitudes are water, west ones land: the cap holds both.
        assert cap[..., 3].min() == 0 and cap[..., 3].max() == 255


class TestMemmapPage:
    """Sources are mapped in place: a 20 GB DEM must never be copied."""

    @pytest.mark.parametrize("byteorder", ["<", ">"])
    def test_height_raster_is_mapped_whatever_its_byte_order(self, tmp_path, byteorder):
        metres = _terrain(4 * TILE, 2 * TILE)
        tifffile.imwrite(tmp_path / "dem.tif", metres, byteorder=byteorder)
        raster = open_height_raster(tmp_path / "dem.tif")
        assert isinstance(raster.samples, np.memmap)
        assert np.array_equal(raster.samples, metres)

    def test_planar_colour_is_mapped_as_planes(self, tmp_path):
        planes = np.arange(3 * 8 * 16, dtype=np.uint8).reshape(3, 8, 16)
        tifffile.imwrite(
            tmp_path / "map.tif", planes, photometric="rgb", planarconfig="separate"
        )
        layer = tiles.open_colour_layer(tmp_path / "map.tif", tiles.Placement())
        assert isinstance(layer.pixels, np.memmap) and layer.planar
        assert (layer.width, layer.height) == (16, 8)
        colour = np.moveaxis(planes, 0, -1)
        assert np.array_equal(layer.rows(0, 8), colour)
        # The first pixel is [0, 128, 0], and the next ones are brighter.
        gaps = replace(layer, nodata=128).rows(0, 8)
        assert gaps[0, 0].tolist() == [72] * 3
        assert np.array_equal(gaps[0, 1:], colour[0, 1:])

    def test_grey_band_is_mapped_and_read_as_colour(self, tmp_path):
        """A greyscale mosaic of a whole planet must not be decoded to RGB at
        once: Mercury's is 4 GiB as stored and 13 GiB as RGB."""
        grey = np.arange(8 * 16, dtype=np.uint8).reshape(8, 16)
        tifffile.imwrite(tmp_path / "map.tif", grey)
        layer = tiles.open_colour_layer(tmp_path / "map.tif", tiles.Placement())
        assert isinstance(layer.pixels, np.memmap) and layer.grey
        band = layer.rows(2, 5)
        assert band.shape == (3, 16, 3)
        assert all(np.array_equal(band[..., c], grey[2:5]) for c in range(3))
        gaps = replace(layer, nodata=40).rows(2, 3)[0, :, 0]
        assert gaps.tolist() == [72] * 9 + [*range(41, 48)]

    def test_source_too_large_to_decode_whole_is_refused(self, tmp_path, monkeypatch):
        Image.new("RGB", (64, 32)).save(tmp_path / "map.png")
        monkeypatch.setattr(config, "TILE_MAX_LOAD_BYTES", 1000)
        with pytest.raises(ValueError, match="uncompressed TIFF"):
            tiles.open_colour_layer(tmp_path / "map.png", tiles.Placement())

    def test_compressed_colour_is_read_whole(self, tmp_path):
        Image.new("RGB", (16, 8), color=(1, 2, 3)).save(tmp_path / "map.png")
        layer = tiles.open_colour_layer(tmp_path / "map.png", tiles.Placement())
        assert not isinstance(layer.pixels, np.memmap)
        assert layer.rows(0, 8)[0, 0].tolist() == [1, 2, 3]


class TestHeightCoding:
    """Sixteen-bit heights split over the red and green bytes."""

    def test_step_is_the_source_quantum_when_the_range_fits(self):
        coding = tiles.HeightCoding.for_range(-8.2, 21.2, 1e-3, None)
        assert coding.step_km == 1e-3
        assert coding.bias_km == -8.2

    def test_float_source_spreads_sixteen_bits_over_the_range(self):
        coding = tiles.HeightCoding.for_range(0.0, 6.5535, 0.0, None)
        assert coding.step_km == pytest.approx(1e-4)

    def test_range_too_wide_for_the_quantum_coarsens_the_step(self):
        coding = tiles.HeightCoding.for_range(0.0, 131.07, 1e-3, None)
        assert coding.step_km == pytest.approx(2e-3)

    def test_a_gap_reads_as_the_lowest_terrain_unless_told(self):
        assert tiles.HeightCoding.for_range(-3.0, 4.0, 1e-3, None).fill_km == -3.0
        assert tiles.HeightCoding.for_range(-3.0, 4.0, 1e-3, 0.0).fill_km == 0.0

    def test_a_pixel_half_measured_has_the_mean_of_that_half(self):
        coding = tiles.HeightCoding.for_range(-3.0, 4.0, 1e-3, 0.0, nulls=True)
        fields = np.array([[[1.0, 0.5], [1.0, 0.49], [0, 0], [-3, 1]]], np.float32)
        rgb = coding.pack(fields)
        assert rgb[0, :, 2].tolist() == [0, 255, 255, 0]
        assert _decode_km(rgb, coding)[0] == pytest.approx([2.0, 0.0, 0.0, -3.0])
        assert coding.unpack(rgb)[0] == pytest.approx(
            np.array([[2, 1], [0, 0], [0, 0], [-3, 1]])
        )


class TestHeightPyramid:
    """Lossless height tiles that decode back to the source's own values."""

    def test_native_level_reproduces_every_sample(self, tmp_path):
        metres = _terrain(4 * TILE, 2 * TILE)
        layer = _height_layer(metres)
        lo, hi, gaps = tiles.height_range_km([layer])
        coding = tiles.HeightCoding.for_range(lo, hi, 1e-3, None)
        tiles.PyramidBuilder("test", [layer], tmp_path / "out", 1, coding).build()

        decoded = _decode_km(_stitch(tmp_path / "out", 1), coding)
        assert gaps == 0
        assert np.abs(decoded * 1000 - metres).max() < 0.01

    def test_coarser_level_is_the_mean_of_four(self, tmp_path):
        metres = _terrain(4 * TILE, 2 * TILE)
        layer = _height_layer(metres)
        coding = tiles.HeightCoding.for_range(-8.0, 21.0, 1e-3, None)
        tiles.PyramidBuilder("test", [layer], tmp_path / "out", 1, coding).build()

        decoded = _decode_km(_stitch(tmp_path / "out", 0), coding) * 1000
        mean = metres.reshape(TILE, 2, 2 * TILE, 2).mean(axis=(1, 3))
        assert np.abs(decoded - mean).max() <= 0.51

    def test_inset_replaces_the_base_inside_its_band(self, tmp_path):
        base = _height_layer(np.zeros((2 * TILE, 4 * TILE), dtype=np.int16))
        inset = _height_layer(
            np.full((2 * TILE, 8 * TILE), 1000, dtype=np.int16),
            lat_top=45.0,
            lat_bottom=-45.0,
        )
        coding = tiles.HeightCoding.for_range(0.0, 1.0, 1e-3, None)
        tiles.PyramidBuilder("test", [base, inset], tmp_path / "out", 1, coding).build()

        column = _decode_km(_stitch(tmp_path / "out", 1), coding)[:, 0]
        assert column[0] == 0.0 and column[-1] == 0.0
        assert column[TILE] == pytest.approx(1.0)
        # It only ever rises towards the equator: no step back at the join.
        assert (np.diff(column[: TILE + 1]) >= 0).all()

    def test_wider_inset_listed_last_hides_a_narrower_one(self, tmp_path):
        base = _height_layer(np.zeros((4 * TILE, 8 * TILE), dtype=np.int16))
        narrow = _height_layer(
            np.full((TILE, 8 * TILE), 1000, dtype=np.int16),
            lat_top=20.0,
            lat_bottom=-20.0,
        )
        wide = _height_layer(
            np.full((4 * TILE, 8 * TILE), 2000, dtype=np.int16),
            lat_top=80.0,
            lat_bottom=-80.0,
        )
        coding = tiles.HeightCoding.for_range(0.0, 2.0, 1e-3, None)
        layers = [base, narrow, wide]
        tiles.PyramidBuilder("test", layers, tmp_path / "out", 2, coding).build()

        column = _decode_km(_stitch(tmp_path / "out", 2), coding)[:, 0]
        assert column[0] == 0.0
        # 34° and 6° north: beside the narrow inset, and under both.
        assert column[5 * TILE // 4] == pytest.approx(2.0)
        assert column[15 * TILE // 8] == pytest.approx(2.0)

    def test_gap_in_an_inset_shows_the_base(self, tmp_path):
        base = _height_layer(np.full((4 * TILE, 8 * TILE), 500, dtype=np.int16))
        raised = np.full((4 * TILE, 8 * TILE), 1000, dtype=np.int16)
        raised[:, : 4 * TILE] = -32768
        inset = _height_layer(raised, lat_top=60.0, lat_bottom=-60.0)
        coding = tiles.HeightCoding.for_range(0.0, 1.0, 1e-3, None)
        tiles.PyramidBuilder("test", [base, inset], tmp_path / "out", 2, coding).build()

        km = _decode_km(_stitch(tmp_path / "out", 2), coding)
        # 50° north, where the inset only reaches part of the tile row, and
        # 20° north, where it covers the whole row.
        for row in (7 * TILE // 8, 25 * TILE // 16):
            assert km[row, 6 * TILE] == pytest.approx(1.0)
            assert km[row, 2 * TILE] == pytest.approx(0.5)

    def test_inset_fades_in_over_the_feather(self):
        inset = tiles.Layer(np.zeros((4, 8)), tiles.Placement(60.0, -60.0))
        weights = inset.weights(np.array([61.0, 60.0, 59.5, 59.0, 0.0]))
        assert weights.tolist() == [0.0, 0.0, 0.5, 1.0]

    def test_inset_touching_a_pole_does_not_fade_there(self):
        cap = tiles.Layer(np.zeros((4, 8)), tiles.Placement(90.0, 60.0))
        assert cap.weights(np.array([90.0, 89.9, 61.0])).tolist() == [1.0, 1.0]


def _write_pds_image(path, values: np.ndarray, **label) -> None:
    """A PDS3 image with an attached label, as LROC ships them."""
    lines, samples = values.shape
    record = samples * 4
    fields = {
        "RECORD_BYTES": record,
        "LINES": lines,
        "LINE_SAMPLES": samples,
        "SAMPLE_TYPE": "PC_REAL",
        "SAMPLE_BITS": 32,
        **label,
    }
    body = "".join(f"{key} = {value}\r\n" for key, value in fields.items())
    # The label fills whole records, and names the record the image starts at.
    records = -(-(len(body) + 40) // record)
    text = f"LABEL_RECORDS = {records}\r\n^IMAGE = {records + 1}\r\n{body}END\r\n"
    header = text.encode().ljust(records * record, b" ")
    path.write_bytes(header + values.astype("<f4").tobytes())


class TestLayerWindows:
    """A window of the output grid reads only the pixels under it, and wraps
    around the globe like the whole row does."""

    @staticmethod
    def _layer(**placement) -> tiles.Layer:
        rng = np.random.default_rng(seed=3)
        pixels = rng.integers(0, 255, size=(2 * TILE, 8 * TILE, 3), dtype=np.uint8)
        return tiles.Layer(pixels, tiles.Placement(**placement))

    @pytest.mark.parametrize(
        "placement",
        [
            {},
            {"lon_at_left_deg": 0.0},
            {"west_positive": True, "lon_at_left_deg": 90.0},
        ],
    )
    def test_window_equals_the_same_columns_of_the_whole_row(self, placement):
        layer = self._layer(**placement)
        edges = 90.0 - np.arange(TILE + 1) * (180.0 / (2 * TILE))
        whole = layer.resample(8 * TILE, edges)
        for x0, x1 in ((0, 2 * TILE), (3 * TILE, 5 * TILE), (6 * TILE, 8 * TILE)):
            assert np.array_equal(
                layer.window(8 * TILE, edges, x0, x1), whole[:, x0:x1]
            )

    def test_wide_reduction_is_read_in_pieces(self, monkeypatch):
        """A cap near a pole takes thousands of source columns for each of its
        own: read whole, a row of such squares outgrows the build's memory."""
        layer = self._layer()
        edges = 90.0 - np.arange(5) * (180.0 / 4)
        whole = layer.window(TILE, edges, 0, TILE)
        monkeypatch.setattr(tiles, "_WINDOW_COLUMNS", 1)
        monkeypatch.setattr(tiles, "_WINDOW_PIXELS", layer.height * 8 * 4)
        widths = []
        read = tiles.Layer._window

        def spy(self, out_w, lat_edges, x0, x1):
            widths.append(x1 - x0)
            return read(self, out_w, lat_edges, x0, x1)

        monkeypatch.setattr(tiles.Layer, "_window", spy)
        pieces = layer.window(TILE, edges, 0, TILE)
        assert widths == [4, 4, 4, 4]
        assert np.abs(pieces.astype(int) - whole.astype(int)).max() <= 1

    def test_columns_past_the_edge_wrap_around(self):
        layer = self._layer()
        edges = 90.0 - np.arange(TILE + 1) * (180.0 / (2 * TILE))
        whole = layer.resample(8 * TILE, edges)
        wrapped = layer.window(8 * TILE, edges, -TILE, TILE)
        assert np.array_equal(wrapped, np.roll(whole, TILE, axis=1)[:, : 2 * TILE])

    def test_part_of_a_raster_with_gaps_reads_like_the_whole(self):
        """Thin gaps are filled from their neighbours, also from the ones
        outside the part. A wide gap stays a gap at the part's edge."""
        metres = _terrain(8 * TILE, 2 * TILE)
        metres[:, 3 * TILE - 2 : 3 * TILE + 3] = -32768
        metres[TILE - 3 : TILE + 2, : 2 * TILE] = -32768
        metres[:, 5 * TILE : 7 * TILE] = -32768
        layer = _height_layer(metres)
        whole = layer.rows(0, 2 * TILE)
        assert np.isnan(whole).sum() == 2 * TILE * (2 * TILE - 8)
        for y0, y1, c0, c1 in (
            (0, TILE, 0, 3 * TILE),
            (TILE, 2 * TILE, 3 * TILE, 6 * TILE),
            (TILE // 2, TILE, 6 * TILE, 8 * TILE),
        ):
            part = layer.read(y0, y1, c0, c1)
            assert np.array_equal(part, whole[y0:y1, c0:c1], equal_nan=True)

    def test_window_with_an_edge_inside_a_gap_keeps_the_gap(self):
        """The far side of the window is not the ground beside its edge."""
        metres = _terrain(8 * TILE, 2 * TILE)
        metres[:, 2 * TILE : 6 * TILE] = -32768
        layer = _height_layer(metres)
        edges = 90.0 - np.arange(TILE + 1) * (180.0 / (2 * TILE))
        whole = layer.resample(8 * TILE, edges)
        part = layer.window(8 * TILE, edges, 3 * TILE, 7 * TILE)
        assert np.isnan(part[:, 0]).all()
        assert np.array_equal(part, whole[:, 3 * TILE : 7 * TILE], equal_nan=True)

    @pytest.mark.parametrize(
        "placement",
        [
            {},
            {"lon_at_left_deg": 0.0},
            {"west_positive": True, "lon_at_left_deg": 90.0},
        ],
    )
    def test_dead_column_reads_as_the_mean_of_its_neighbours(self, placement):
        """A blank column on the ±180° seam would draw a dark line along it."""
        stored = np.array(self._layer().pixels)
        stored[:, 0] = 0
        dead = tiles.Layer(stored, tiles.Placement(**placement), dead_column=0)
        mended = stored.copy()
        mended[:, 0] = (stored[:, -1].astype(int) + stored[:, 1] + 1) // 2
        expected = tiles.Layer(mended, tiles.Placement(**placement))
        width = 8 * TILE
        for c0, c1 in ((0, width), (-3, 3), (width - 1, width + 1), (5, 2 * width)):
            assert np.array_equal(
                dead.read(0, 2 * TILE, c0, c1), expected.read(0, 2 * TILE, c0, c1)
            )

    def test_read_matches_flip_then_shift_of_the_stored_rows(self):
        layer = self._layer(west_positive=True, lon_at_left_deg=90.0)
        stored = np.asarray(layer.pixels)
        expected = np.roll(stored[:, ::-1], 6 * TILE, axis=1)
        assert np.array_equal(layer.rows(0, 2 * TILE), expected)

    def test_fields_of_a_sample_are_resampled_apart(self):
        """A converter can give several values per sample from one read."""
        rng = np.random.default_rng(seed=4)
        pixels = rng.uniform(0.1, 0.9, size=(2 * TILE, 8 * TILE)).astype(np.float32)

        def both(raw: np.ndarray) -> np.ndarray:
            return np.stack([raw, 1.0 - raw], axis=-1)

        edges = np.linspace(90.0, -90.0, TILE + 1)
        window = tiles.Layer(pixels, tiles.Placement(), to_values=both).window(
            4 * TILE, edges, 3, 3 * TILE
        )
        for field, convert in enumerate((lambda raw: raw, lambda raw: 1.0 - raw)):
            alone = tiles.Layer(pixels, tiles.Placement(), to_values=convert)
            assert (
                window[..., field] == alone.window(4 * TILE, edges, 3, 3 * TILE)
            ).all()


class TestMosaic:
    """Adjoining rasters read as one."""

    def test_rows_span_tiles_in_both_directions(self):
        whole = np.arange(8 * 12, dtype=np.float32).reshape(8, 12)
        grid = [[whole[:4, :6], whole[:4, 6:]], [whole[4:, :6], whole[4:, 6:]]]
        mosaic = tiles.Mosaic(grid)
        assert mosaic.shape == (8, 12)
        assert np.array_equal(mosaic.read(2, 7, 0, 12), whole[2:7])
        assert np.array_equal(mosaic.read(3, 5, 4, 9), whole[3:5, 4:9])

    def test_file_is_opened_only_when_a_read_touches_it(self, tmp_path):
        """A mosaic of thousands of files must not map them all up front."""
        whole = np.arange(8 * 12, dtype=np.float32).reshape(8, 12) + 1
        _write_pds_image(tmp_path / "west.IMG", whole[:, :6])
        mosaic = tiles.Mosaic([[tmp_path / "west.IMG", tmp_path / "absent.IMG"]])
        assert np.array_equal(mosaic.read(1, 3, 2, 6), whole[1:3, 2:6])
        with pytest.raises(FileNotFoundError):
            mosaic.read(1, 3, 2, 8)

    def test_only_the_last_files_read_stay_mapped(self, tmp_path, monkeypatch):
        """Every file of Mars' mosaic held mapped outgrows the build's memory
        in page tables alone."""
        monkeypatch.setattr(tiles, "_MOSAIC_OPEN", 2)
        whole = np.arange(4 * 24, dtype=np.float32).reshape(4, 24) + 1
        paths = [tmp_path / f"{i}.IMG" for i in range(4)]
        for i, path in enumerate(paths):
            _write_pds_image(path, whole[:, i * 6 : (i + 1) * 6])
        mosaic = tiles.Mosaic([paths])
        assert np.array_equal(mosaic.read(0, 4, 0, 24), whole)
        assert list(mosaic._mapped) == [(0, 2), (0, 3)]
        # A file that was let go is mapped again when a read comes back to it.
        assert np.array_equal(mosaic.read(1, 3, 2, 9), whole[1:3, 2:9])
        assert list(mosaic._mapped) == [(0, 0), (0, 1)]

    def test_tiles_of_different_sizes_are_refused(self):
        with pytest.raises(ValueError):
            tiles.Mosaic([[np.zeros((4, 6)), np.zeros((4, 5))]])

    def test_grid_of_compressed_colour_files_reads_as_one(self, tmp_path):
        whole = np.random.default_rng(5).integers(
            0, 256, (2 * TILE, 4 * TILE, 3), np.uint8
        )
        grid = []
        for row in range(2):
            grid.append([])
            for col in range(2):
                path = tmp_path / f"{row}{col}.tif"
                tifffile.imwrite(
                    path,
                    whole[
                        row * TILE : (row + 1) * TILE,
                        col * 2 * TILE : (col + 1) * 2 * TILE,
                    ],
                    photometric="rgb",
                    rowsperstrip=1,
                    compression="deflate",
                )
                grid[-1].append(path)
        layer = tiles.open_colour_grid(grid, tiles.Placement())
        assert layer.dimensions == [4 * TILE, 2 * TILE]
        assert np.array_equal(layer.rows(0, 2 * TILE), whole)

    def test_grey_file_in_a_colour_grid_is_refused(self, tmp_path):
        tifffile.imwrite(
            tmp_path / "grey.tif", np.zeros((4, 6), np.uint8), compression="deflate"
        )
        with pytest.raises(ValueError, match="one band"):
            tiles.open_colour_grid(
                [[tmp_path / "grey.tif", tmp_path / "grey.tif"]], tiles.Placement()
            )


class TestBrightness:
    """A sharper greyscale map adds detail to a colour base without moving
    its tone."""

    def test_calibrated_samples_keep_their_shadows(self):
        """At or below zero is a real sample; the null value is not."""
        raw = np.array([[-0.01, 0.0, 0.2, -3.4028227e38, np.nan]], dtype=np.float32)
        values = tiles.brightness_values(None, shadows=True)(raw)
        assert values[0, :3].tolist() == [0.0, 0.0, pytest.approx(0.2)]
        assert np.isnan(values[0, 3:]).all()
        assert np.isnan(tiles.brightness_values(None)(raw)[0, :2]).all()

    @staticmethod
    def _sharpened(brightness: np.ndarray, colour=(120, 110, 100)) -> np.ndarray:
        base = tiles.Layer(
            np.full((2 * TILE, 4 * TILE, 3), colour, dtype=np.uint8), tiles.Placement()
        )
        fine = tiles.Layer(brightness, tiles.Placement(), to_values=tiles._brightness)
        builder = tiles.PyramidBuilder("test", [base], Path(), 3, brightness=[fine])
        band = np.full((TILE, 16 * TILE, 3), colour, dtype=np.uint8)
        return builder._sharpen(band, 0, TILE)

    @staticmethod
    def _stripes() -> np.ndarray:
        """Bright and dark columns four output pixels wide."""
        columns = np.where(np.arange(16 * TILE) // 4 % 2, 0.2, 0.1)
        return np.tile(columns, (8 * TILE, 1)).astype(np.float32)

    def test_detail_finer_than_the_base_comes_through(self):
        out = self._sharpened(self._stripes())
        assert out[4, 6, 0] > 128 and out[4, 2, 0] < 112

    def test_tone_and_colour_stay_the_bases(self):
        out = self._sharpened(self._stripes()).astype(float)
        linear = tiles._SRGB_TO_LINEAR[np.rint(out).astype(np.uint8)]
        assert linear[..., 0].mean() == pytest.approx(
            tiles._SRGB_TO_LINEAR[120], rel=0.03
        )
        # The same factor on every channel.
        assert (out[..., 0] > out[..., 1]).all() and (out[..., 1] > out[..., 2]).all()

    def test_wide_blur_is_built_in_blocks(self, tmp_path, monkeypatch):
        """On a row of tiles a blur of hundreds of pixels takes minutes."""
        monkeypatch.setattr(tiles, "BLOCK_LEVELS", 2)
        base = tiles.Layer(
            np.full((2 * TILE, 4 * TILE, 3), (120, 110, 100), dtype=np.uint8),
            tiles.Placement(),
        )
        fine = tiles.Layer(
            self._stripes(), tiles.Placement(), to_values=tiles._brightness
        )
        used = []
        monkeypatch.setattr(
            tiles.PyramidBuilder,
            "_build_blocks",
            lambda self, pool, start: used.append(self.sharpen_sigma),
        )
        for sigma in (0.7, 8.0):
            tiles.PyramidBuilder(
                "t",
                [base],
                tmp_path / str(sigma),
                3,
                brightness=[fine],
                sharpen_sigma=sigma,
            ).build()
        # 8 px of a base four times coarser: 32 px of the finest level.
        assert used == [8.0]

    def test_softened_colour_keeps_its_tint_and_loses_its_features(self):
        """For a colour map that sits a few pixels from the brightness map."""
        colour = np.full((2 * TILE, 4 * TILE, 3), (120, 110, 100), dtype=np.uint8)
        colour[:, 2 * TILE] = 255
        soft = tiles.softened(tiles.Layer(colour, tiles.Placement()), 3.0)
        pixels = np.asarray(soft.pixels)
        assert pixels[TILE, 2 * TILE, 0] < 180
        assert pixels[TILE, 2 * TILE + 2, 0] > 125
        assert np.abs(pixels[TILE, 0].astype(int) - (120, 110, 100)).max() <= 1

    def test_uniform_brightness_changes_nothing(self):
        out = self._sharpened(np.full((8 * TILE, 16 * TILE), 0.3, dtype=np.float32))
        assert np.abs(out.astype(int) - (120, 110, 100)).max() <= 1

    def test_unobserved_ground_keeps_the_base(self):
        brightness = self._stripes()
        brightness[:, : 8 * TILE] = 0.0
        out = self._sharpened(brightness)
        # A few pixels in from the gap's edges, which are interpolated across.
        inside = out[:, TILE : 7 * TILE].astype(int)
        assert np.abs(inside - (120, 110, 100)).max() <= 1
        assert out[4, 12 * TILE + 6, 0] > 128

    def test_gap_in_a_later_layer_keeps_the_layer_under_it(self):
        base = tiles.Layer(
            np.zeros((2 * TILE, 4 * TILE, 3), dtype=np.uint8), tiles.Placement()
        )
        under = np.full((8 * TILE, 16 * TILE), 0.2, dtype=np.float32)
        over = np.full((8 * TILE, 16 * TILE), 0.4, dtype=np.float32)
        over[:, : 8 * TILE] = 0.0
        layers = [
            tiles.Layer(values, tiles.Placement(), to_values=tiles._brightness)
            for values in (under, over)
        ]
        builder = tiles.PyramidBuilder("test", [base], Path(), 3, brightness=layers)
        got = builder._brightness_window(0, TILE, 0, 16 * TILE)
        assert got[:, 4 * TILE] == pytest.approx(tiles._brightness(under[:1, :1])[0, 0])
        assert got[:, 12 * TILE] == pytest.approx(
            tiles._brightness(over[:1, -1:])[0, 0]
        )

    def test_grid_of_tiles_and_a_single_file_open_alike(self, tmp_path):
        whole = self._stripes()[: 2 * TILE, : 4 * TILE]
        _write_pds_image(tmp_path / "west.IMG", whole[:, : 2 * TILE])
        _write_pds_image(tmp_path / "east.IMG", whole[:, 2 * TILE :])
        layer = tiles.open_brightness_layer(
            [[tmp_path / "west.IMG", tmp_path / "east.IMG"]], tiles.Placement()
        )
        assert layer.dimensions == [4 * TILE, 2 * TILE]
        assert np.array_equal(layer.rows(0, 2 * TILE), whole)


class TestBlockBuild:
    """A level too wide to hold a tile row of is built in blocks, and gives
    the tiles the row-by-row build gives."""

    LEVEL = 5

    @staticmethod
    def _force_blocks(monkeypatch):
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)

    def _both(self, tmp_path, monkeypatch, make):
        """One pyramid built by rows, the same one by blocks."""
        make(tmp_path / "rows").build()
        self._force_blocks(monkeypatch)
        stats = make(tmp_path / "blocks").build()
        return stats

    def _same_tiles(self, tmp_path, exact: bool) -> None:
        for level in range(self.LEVEL + 1):
            rows = _stitch(tmp_path / "rows", level).astype(int)
            blocks = _stitch(tmp_path / "blocks", level).astype(int)
            assert np.abs(rows - blocks).max() <= (0 if exact else 2), level

    def test_height_tiles_are_identical(self, tmp_path, monkeypatch):
        width = tiles.level_width(self.LEVEL)
        layer = _height_layer(_terrain(width, width // 2))
        coding = tiles.HeightCoding.for_range(-8.0, 21.0, 1e-3, None)
        stats = self._both(
            tmp_path,
            monkeypatch,
            lambda out: tiles.PyramidBuilder("t", [layer], out, self.LEVEL, coding),
        )
        assert stats.tiles == [2 * 4**z for z in range(self.LEVEL + 1)]
        self._same_tiles(tmp_path, exact=True)

    def test_sharpened_colour_tiles_match(self, tmp_path, monkeypatch):
        width = tiles.level_width(self.LEVEL)
        rng = np.random.default_rng(seed=5)
        base = tiles.Layer(
            rng.integers(60, 200, size=(width // 8, width // 4, 3), dtype=np.uint8),
            tiles.Placement(),
        )
        fine = tiles.Layer(
            rng.uniform(0.05, 0.3, size=(width // 2, width)).astype(np.float32),
            tiles.Placement(lat_top=60.0, lat_bottom=-60.0),
            to_values=tiles._brightness,
        )
        self._both(
            tmp_path,
            monkeypatch,
            lambda out: tiles.PyramidBuilder(
                "t", [base], out, self.LEVEL, brightness=[fine]
            ),
        )
        self._same_tiles(tmp_path, exact=False)

    def test_wide_blend_on_a_reduced_copy_matches_the_direct_blur(
        self, tmp_path, monkeypatch
    ):
        """A blur of hundreds of pixels runs on a reduced copy; the result
        must be the one the full-size blur gives."""
        self._force_blocks(monkeypatch)
        width = tiles.level_width(self.LEVEL)
        side = TILE << tiles.BLOCK_LEVELS
        rng = np.random.default_rng(seed=9)
        base = tiles.Layer(
            np.full((TILE, 2 * TILE, 3), 120, dtype=np.uint8), tiles.Placement()
        )
        # Detail on top of a slow swell, so both scales are in play.
        swell = 0.2 + 0.05 * np.sin(np.arange(width) / 40.0)[None, :]
        brightness = (swell + rng.uniform(-0.02, 0.02, (width // 2, width))).astype(
            np.float32
        )
        fine = tiles.Layer(brightness, tiles.Placement(), to_values=tiles._brightness)
        builder = tiles.PyramidBuilder(
            "t", [base], Path(), self.LEVEL, brightness=[fine]
        )
        colour = np.full((side, side, 3), 120, dtype=np.uint8)
        sigma = builder.sharpen_sigma * width / base.width
        assert sigma > 2 * tiles._REDUCED_SIGMA

        got = builder._sharpen_block(colour, side, 2 * side, side, 2 * side)

        margin = int(4 * sigma + 0.5) + 1
        window = builder._brightness_window(
            side - margin, 2 * side + margin, side - margin, 2 * side + margin
        )
        ratio = tiles.detail_ratio(window, sigma)[margin:-margin, margin:-margin]
        expected = tiles.apply_detail(colour, ratio)
        assert np.abs(got.astype(int) - expected.astype(int)).mean() < 0.6
        assert got.std() > 3

    def test_stopped_build_resumes_and_finishes_the_same(self, tmp_path, monkeypatch):
        self._force_blocks(monkeypatch)
        width = tiles.level_width(self.LEVEL)
        layer = _height_layer(_terrain(width, width // 2))
        coding = tiles.HeightCoding.for_range(-8.0, 21.0, 1e-3, None)

        def make(out):
            return tiles.PyramidBuilder(
                "t", [layer], out, self.LEVEL, coding, checkpoint="v1"
            )

        make(tmp_path / "rows").build()

        class Stop(Exception):
            pass

        stopped = make(tmp_path / "blocks")
        save = stopped._save

        def save_then_stop(next_row: int) -> None:
            save(next_row)
            if next_row == 1:
                raise Stop

        monkeypatch.setattr(stopped, "_save", save_then_stop)
        with pytest.raises(Stop):
            stopped.build()
        assert tiles.resumable(tmp_path / "blocks", "v1")
        assert not tiles.resumable(tmp_path / "blocks", "v2")

        resumed = make(tmp_path / "blocks")
        stats = resumed.build()

        assert stats.tiles == [2 * 4**z for z in range(self.LEVEL + 1)]
        self._same_tiles(tmp_path, exact=True)
        # The save stays until the caller has put the output in place.
        assert tiles.resumable(tmp_path / "blocks", "v1")
        tiles.clear_state(tmp_path / "blocks")
        assert not (tmp_path / "blocks" / ".build").exists()


class TestDeletedTiles:
    """A build that picks up a save of the same inputs writes again the tiles
    deleted from it, and leaves the others as they are."""

    LEVEL = 5

    @staticmethod
    def _seam(columns: int) -> list[tuple[int, int]]:
        """The tiles of a level on both sides of the ±180° seam."""
        return [(x, y) for x in (0, columns - 1) for y in range(columns // 2)]

    @staticmethod
    def _delete(out: Path, gone: dict[int, list[tuple[int, int]]]) -> dict:
        kept = {}
        for level, at in gone.items():
            for x, y in at:
                path = out / str(level) / str(x) / f"{y}.webp"
                kept[path] = np.asarray(Image.open(path).convert("RGB")).astype(int)
                path.unlink()
        return kept

    def test_sharpened_colour_comes_back_at_the_seam(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        width = tiles.level_width(self.LEVEL)
        rng = np.random.default_rng(seed=5)
        base = tiles.Layer(
            rng.integers(60, 200, size=(width // 8, width // 4, 3), dtype=np.uint8),
            tiles.Placement(),
        )
        fine = tiles.Layer(
            rng.uniform(0.05, 0.3, size=(width // 2, width)).astype(np.float32),
            tiles.Placement(lat_top=60.0, lat_bottom=-60.0),
            to_values=tiles._brightness,
        )
        out = tmp_path / "out"

        def build() -> tiles.PyramidStats:
            return tiles.PyramidBuilder(
                "t", [base], out, self.LEVEL, brightness=[fine], checkpoint="v1"
            ).build()

        first = build()
        gone = {z: self._seam(2 << z) for z in range(self.LEVEL + 1)}
        kept = self._delete(out, gone)
        # A tile cut short by a stop never took its name.
        (out / "5" / "0" / ".3.webp").write_bytes(b"cut")
        untouched = out / "5" / "1" / "3.webp"
        before = untouched.stat().st_mtime_ns

        assert build().tiles == first.tiles
        for path, values in kept.items():
            again = np.asarray(Image.open(path).convert("RGB")).astype(int)
            # Coarser than a block, a tile comes from the encoded ones under it.
            if path.parts[-3] == "0":
                assert np.abs(again - values).mean() < 2.5, path
            else:
                assert np.array_equal(again, values), path
        assert untouched.stat().st_mtime_ns == before

    def test_heights_come_back_within_a_step(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        width = tiles.level_width(self.LEVEL)
        layer = _height_layer(_terrain(width, width // 2))
        coding = tiles.HeightCoding.for_range(-8.0, 21.0, 1e-3, None)
        out = tmp_path / "out"

        def build() -> tiles.PyramidStats:
            return tiles.PyramidBuilder(
                "t", [layer], out, self.LEVEL, coding, checkpoint="v1"
            ).build()

        build()
        gone = {5: [(7, 3), (8, 3), (63, 31)], 3: [(0, 0), (15, 7)], 0: [(1, 0)]}
        kept = self._delete(out, gone)
        build()
        for path, values in kept.items():
            again = np.asarray(Image.open(path).convert("RGB"))
            km = _decode_km(again, coding) - _decode_km(values, coding)
            assert np.abs(km).max() <= coding.step_km + 1e-9, path

    def test_cap_tiles_come_back(self, tmp_path):
        coding = tiles.HeightCoding.for_range(-5.0, 5.0, 0.001, None)
        out = tmp_path / "out"

        def build() -> tiles.PyramidStats:
            return tiles.CapBuilder(
                "t",
                True,
                [TestCapPyramid._layer()],
                out,
                3,
                coding,
                checkpoint="v1",
            ).build()

        build()
        kept = self._delete(out, {3: [(0, 1), (1, 1)], 2: [(0, 0)], 1: [(0, 0)]})
        build()
        for path, values in kept.items():
            again = np.asarray(Image.open(path).convert("RGB"))
            km = _decode_km(again, coding) - _decode_km(values, coding)
            assert np.abs(km).max() <= coding.step_km + 1e-9, path

    def test_only_the_folders_that_changed_are_listed(self, tmp_path, monkeypatch):
        width = tiles.level_width(3)
        rng = np.random.default_rng(seed=3)
        layer = tiles.Layer(
            rng.integers(0, 256, size=(width // 2, width, 3), dtype=np.uint8),
            tiles.Placement(),
        )
        out = tmp_path / "out"

        def build() -> None:
            tiles.PyramidBuilder("t", [layer], out, 3, checkpoint="v1").build()

        build()
        # A folder that changed in the second before a save is listed again.
        old = time.time_ns() - 100 * 10**9
        for folder in out.glob("[0-9]*/*"):
            os.utime(folder, ns=(old, old))
        build()
        kept = self._delete(out, {3: [(2, 1)]})
        listed = []
        listdir = os.listdir
        monkeypatch.setattr(
            os, "listdir", lambda path: listed.append(path) or listdir(path)
        )
        build()
        assert listed == [out / "3" / "2"]
        for path, values in kept.items():
            again = np.asarray(Image.open(path).convert("RGB")).astype(int)
            assert np.array_equal(again, values), path


class TestPolarLayer:
    """A polar stereographic cap sampled into rows of latitude."""

    SIDE = 201
    # Pixels from the pole to latitude 60°.
    REACH_60 = 100.0

    def _layer(self, tmp_path, north: bool) -> tiles.PolarLayer:
        """An image whose value is ``2 + cos(longitude)`` everywhere."""
        centre = (self.SIDE - 1) / 2
        line, sample = np.mgrid[0 : self.SIDE, 0 : self.SIDE] - centre
        towards_zero = line if north else -line
        values = 2.0 + np.cos(np.arctan2(sample, towards_zero))
        scale = 1000.0
        radius_km = self.REACH_60 / (2 * np.tan(np.radians(15))) * scale / 1000
        _write_pds_image(
            tmp_path / "cap.IMG",
            values,
            MAP_PROJECTION_TYPE='"POLAR STEREOGRAPHIC"',
            MAP_SCALE=f"{scale} <METERS/PIXEL>",
            A_AXIS_RADIUS=f"{radius_km} <KM>",
            CENTER_LONGITUDE="0.0 <DEG>",
            LINE_PROJECTION_OFFSET=f"{self.SIDE / 2} <PIXEL>",
            SAMPLE_PROJECTION_OFFSET=f"{self.SIDE / 2} <PIXEL>",
        )
        lat_range = (60.0, 90.0) if north else (-90.0, -60.0)
        placement = tiles.Placement(lat_top=lat_range[1], lat_bottom=lat_range[0])
        return tiles.open_polar_brightness_layer(tmp_path / "cap.IMG", placement)

    @pytest.mark.parametrize("north", [True, False])
    def test_rows_follow_longitude_from_180_west(self, tmp_path, north):
        layer = self._layer(tmp_path, north)
        edges = np.array([75.0, 70.0, 65.0]) * (1 if north else -1)
        rows = layer.resample(72, np.sort(edges)[::-1])
        lons = np.radians(-180.0 + (np.arange(72) + 0.5) * 5.0)
        assert np.abs(rows - (2.0 + np.cos(lons))).max() < 0.02

    def test_reach_matches_the_stereographic_projection(self, tmp_path):
        layer = self._layer(tmp_path, north=True)
        assert layer.dimensions == [self.SIDE, self.SIDE]
        assert layer.pole == (100.0, 100.0)
        # Latitude 60° lands on the image's edge, 100 px from the pole.
        edge = layer.resample(4, np.array([60.0001, 59.9999]))
        assert np.isfinite(edge).all()

    def test_release_drops_the_image_read_into_memory(self, tmp_path):
        layer = self._layer(tmp_path, north=True)
        layer.resample(4, np.array([80.0, 79.0]))
        assert layer._values is not None
        layer.release()
        assert layer._values is None

    def test_equirectangular_label_is_refused(self, tmp_path):
        _write_pds_image(
            tmp_path / "flat.IMG",
            np.ones((4, 8)),
            MAP_PROJECTION_TYPE="EQUIRECTANGULAR",
        )
        with pytest.raises(ValueError):
            tiles.open_polar_brightness_layer(tmp_path / "flat.IMG", tiles.Placement())


def _globe(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """A height in metres that is smooth over the whole globe, poles included."""
    lat, lon = np.radians(lats), np.radians(lons)
    return 3000.0 * np.sin(lat) + 2000.0 * np.cos(lat) * np.cos(lon - 0.7)


def _cap_lat_lon(cap: tiles.Cap) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and east longitude of every pixel of ``cap``, from its
    definition: the prime meridian to the right, east counter-clockwise seen
    from above the north pole."""
    x, y = cap.plane(0, cap.size, 0, cap.size)
    lats = cap.latitudes(0, cap.size, 0, cap.size)
    lons = np.degrees(np.arctan2(y[:, None], x[None, :]))
    return lats, lons if cap.north else -lons


def _stitch_cap(root, level: int, mode: str | None = None) -> np.ndarray:
    side = 1 << (level - 1)
    rows = []
    for y in range(side):
        row = [
            np.asarray(
                Image.open(root / str(level) / str(x) / f"{y}.webp").convert(mode)
            )
            for x in range(side)
        ]
        rows.append(np.concatenate(row, axis=1))
    return np.concatenate(rows, axis=0)


class TestCap:
    """A polar cap is a stereographic square around its pole."""

    @pytest.mark.parametrize("north", [True, False])
    def test_sides_touch_latitude_45(self, north):
        cap = tiles.Cap(north, 6)
        lats = np.abs(cap.latitudes(0, cap.size, 0, cap.size))
        middle = cap.size // 2
        assert lats[middle, middle] == pytest.approx(90.0, abs=0.2)
        for edge in (lats[0, middle], lats[-1, middle], lats[middle, 0]):
            assert edge == pytest.approx(45.0, abs=0.2)
        # The corners are further from the pole than the sides.
        assert lats[0, 0] < 30.0

    def test_level_one_is_a_single_tile(self):
        assert tiles.Cap(True, 1).size == TILE
        assert tiles.Cap(True, 4).size == 8 * TILE

    @pytest.mark.parametrize("north", [True, False])
    @pytest.mark.parametrize("width", [16 * TILE, 64 * TILE])
    def test_equirectangular_layer_lands_where_the_cap_says(self, north, width):
        """Sources coarser and finer than the cap, read through its patches."""
        edges = 90.0 - np.arange(width // 2 + 1) * (360.0 / width)
        lats = (edges[:-1] + edges[1:]) / 2
        lons = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
        metres = _globe(lats[:, None], lons[None, :]).astype(np.float32)
        raster = HeightRaster(metres, scale=1.0, offset=0.0, unit_km=1e-3, nodata=None)
        layer = tiles.height_layer(raster, tiles.Placement())
        cap = tiles.Cap(north, 4)
        got = layer.cap(cap, 0, cap.size, 0, cap.size)
        expected = _globe(*_cap_lat_lon(cap)) / 1000
        assert got.shape == (cap.size, cap.size)
        assert np.abs(got - expected).max() < 0.02

    def test_detail_finer_than_the_cap_is_averaged_out(self):
        """A raster four times as fine as the cap, in stripes two of its
        pixels wide: nothing of them fits in the cap."""
        width = 128 * TILE
        stripes = (np.arange(width // 2)[:, None] // 2 % 2 * 1000.0).astype(np.float32)
        raster = HeightRaster(
            np.broadcast_to(stripes, (width // 2, width)),
            scale=1.0,
            offset=0.0,
            unit_km=1e-3,
            nodata=None,
        )
        layer = tiles.height_layer(raster, tiles.Placement())
        cap = tiles.Cap(True, 4)
        got = layer.cap(cap, 0, cap.size, 0, cap.size)
        assert abs(float(got.mean()) - 0.5) < 0.01
        assert float(got.std()) < 0.05

    def test_part_of_a_cap_equals_the_same_pixels_of_the_whole(self):
        rng = np.random.default_rng(seed=5)
        pixels = rng.integers(0, 255, size=(16 * TILE, 32 * TILE, 3), dtype=np.uint8)
        layer = tiles.Layer(pixels, tiles.Placement())
        cap = tiles.Cap(True, 4)
        whole = layer.cap(cap, 0, cap.size, 0, cap.size)
        assert whole.dtype == np.uint8 and whole.shape == (cap.size, cap.size, 3)
        y0, y1, x0, x1 = TILE, 3 * TILE, 5 * TILE, 8 * TILE
        part = layer.cap(cap, y0, y1, x0, x1).astype(int)
        # A part picks its own patches, so the two differ by rounding.
        assert np.abs(part - whole[y0:y1, x0:x1]).max() <= 1

    @pytest.mark.parametrize("north", [True, False])
    def test_polar_image_lands_where_the_cap_says(self, tmp_path, north):
        """An image in the cap's own projection, turned and scaled into it."""
        side, scale, radius_m = 401, 1000.0, 300_000.0
        centre = (side - 1) / 2
        line, sample = np.mgrid[0:side, 0:side] - centre
        towards_zero = line if north else -line
        centre_lon = 30.0
        lons = np.degrees(np.arctan2(sample, towards_zero)) + centre_lon
        colat = 2 * np.degrees(
            np.arctan(np.hypot(line, sample) * scale / (2 * radius_m))
        )
        lats = 90.0 - colat if north else colat - 90.0
        _write_pds_image(
            tmp_path / "cap.IMG",
            # Brightness: a sample that is not positive is a gap.
            _globe(lats, lons) + 10_000.0,
            MAP_PROJECTION_TYPE='"POLAR STEREOGRAPHIC"',
            MAP_SCALE=f"{scale} <METERS/PIXEL>",
            A_AXIS_RADIUS=f"{radius_m / 1000} <KM>",
            CENTER_LONGITUDE=f"{centre_lon} <DEG>",
            LINE_PROJECTION_OFFSET=f"{side / 2} <PIXEL>",
            SAMPLE_PROJECTION_OFFSET=f"{side / 2} <PIXEL>",
        )
        placement = tiles.Placement(
            lat_top=90.0 if north else -60.0, lat_bottom=60.0 if north else -90.0
        )
        layer = tiles.open_polar_brightness_layer(tmp_path / "cap.IMG", placement)
        cap = tiles.Cap(north, 4)
        got = layer.cap(cap, 0, cap.size, 0, cap.size)
        cap_lats, cap_lons = _cap_lat_lon(cap)
        inside = np.abs(cap_lats) > 62.0
        expected = _globe(cap_lats, cap_lons) + 10_000.0
        assert np.abs(got - expected)[inside].max() < 5.0


class TestCapPyramid:
    """Each pole's cap is tiled from the finest level down to one tile."""

    @staticmethod
    def _layer(width: int = 32 * TILE) -> tiles.Layer:
        edges = 90.0 - np.arange(width // 2 + 1) * (360.0 / width)
        lats = (edges[:-1] + edges[1:]) / 2
        lons = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
        metres = np.rint(_globe(lats[:, None], lons[None, :])).astype(np.int16)
        return _height_layer(metres)

    def test_every_level_down_to_one_tile_is_written(self, tmp_path):
        coding = tiles.HeightCoding.for_range(-5.0, 5.0, 0.001, None)
        stats = tiles.CapBuilder(
            "test", True, [self._layer()], tmp_path / "out", 3, coding
        ).build()
        assert stats.tiles == [0, 1, 4, 16]
        assert (tmp_path / "out" / "1" / "0" / "0.webp").exists()
        assert not (tmp_path / "out" / "0").exists()

    def test_heights_follow_the_ground_and_coarser_levels_average(self, tmp_path):
        coding = tiles.HeightCoding.for_range(-5.0, 5.0, 0.001, None)
        cap = tiles.Cap(False, 3)
        tiles.CapBuilder(
            "test", False, [self._layer()], tmp_path / "out", 3, coding
        ).build()
        fine = _decode_km(_stitch_cap(tmp_path / "out", 3), coding)
        assert np.abs(fine - _globe(*_cap_lat_lon(cap)) / 1000).max() < 0.02
        coarse = _decode_km(_stitch_cap(tmp_path / "out", 2), coding)
        mean = fine.reshape(2 * TILE, 2, 2 * TILE, 2).mean(axis=(1, 3))
        assert np.abs(coarse - mean).max() <= coding.step_km

    def test_inset_replaces_the_base_inside_its_band(self, tmp_path):
        flat = _height_layer(np.zeros((4 * TILE, 8 * TILE), dtype=np.int16))
        raised = _height_layer(
            np.full((TILE, 8 * TILE), 1000, dtype=np.int16),
            lat_top=90.0,
            lat_bottom=45.0,
        )
        coding = tiles.HeightCoding.for_range(0.0, 1.0, 0.001, None)
        cap = tiles.Cap(True, 3)
        tiles.CapBuilder(
            "test", True, [flat, raised], tmp_path / "out", 3, coding
        ).build()
        km = _decode_km(_stitch_cap(tmp_path / "out", 3), coding)
        lats = cap.latitudes(0, cap.size, 0, cap.size)
        assert np.allclose(km[lats > 47.0], 1.0, atol=0.002)
        assert np.allclose(km[lats < 45.0], 0.0, atol=0.002)

    def test_gap_in_an_inset_shows_the_base(self, tmp_path):
        flat = _height_layer(np.full((4 * TILE, 8 * TILE), 500, dtype=np.int16))
        raised = np.full((TILE, 8 * TILE), 1000, dtype=np.int16)
        raised[:, : 4 * TILE] = -32768
        inset = _height_layer(raised, lat_top=90.0, lat_bottom=45.0)
        coding = tiles.HeightCoding.for_range(0.0, 1.0, 0.001, None)
        cap = tiles.Cap(True, 3)
        tiles.CapBuilder(
            "test", True, [flat, inset], tmp_path / "out", 3, coding
        ).build()
        km = _decode_km(_stitch_cap(tmp_path / "out", 3), coding)
        lats, lons = _cap_lat_lon(cap)
        # Clear of the feather, of the gap's edges, and of the pole, where
        # the columns are wide.
        ring = (lats > 47.0) & (lats < 75.0)
        assert np.allclose(km[ring & (np.abs(lons - 90.0) < 70.0)], 1.0, atol=0.002)
        assert np.allclose(km[ring & (np.abs(lons + 90.0) < 70.0)], 0.5, atol=0.002)

    def test_finished_build_is_not_written_again(self, tmp_path):
        coding = tiles.HeightCoding.for_range(-5.0, 5.0, 0.001, None)

        def build() -> tiles.PyramidStats:
            return tiles.CapBuilder(
                "test",
                True,
                [self._layer()],
                tmp_path / "out",
                2,
                coding,
                checkpoint="same",
            ).build()

        first = build()
        tile = tmp_path / "out" / "2" / "0" / "0.webp"
        tile.write_bytes(b"kept")
        assert build().tiles == first.tiles
        assert tile.read_bytes() == b"kept"

    def test_block_build_gives_the_tiles_of_the_row_build(self, tmp_path, monkeypatch):
        coding = tiles.HeightCoding.for_range(-5.0, 5.0, 0.001, None)

        def build(out) -> tiles.PyramidStats:
            return tiles.CapBuilder(
                "test", True, [self._layer(64 * TILE)], out, 5, coding
            ).build()

        build(tmp_path / "rows")
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        stats = build(tmp_path / "blocks")
        assert stats.tiles == [0, 1, 4, 16, 64, 256]
        for level in range(1, 6):
            rows = _decode_km(_stitch_cap(tmp_path / "rows", level), coding)
            blocks = _decode_km(_stitch_cap(tmp_path / "blocks", level), coding)
            # Each build reads the source in its own patches.
            assert np.abs(rows - blocks).max() <= 1.5 * coding.step_km, level

    def test_brightness_detail_shows_at_the_pole(self, tmp_path):
        """A brightness map as fine as the cap, over a flat colour."""
        colour = np.full((2 * TILE, 4 * TILE, 3), 120, dtype=np.uint8)
        base = tiles.Layer(colour, tiles.Placement())
        rng = np.random.default_rng(seed=11)
        fine = rng.uniform(0.5, 1.5, size=(8 * TILE, 16 * TILE)).astype(np.float32)
        detail = tiles.Layer(fine, tiles.Placement(), to_values=tiles._brightness)
        tiles.CapBuilder(
            "test", True, [base], tmp_path / "out", 3, brightness=[detail]
        ).build()
        sharp = _stitch_cap(tmp_path / "out", 3)[..., 0].astype(float)
        assert sharp.std() > 8.0
        assert abs(sharp.mean() - 120) < 6.0


class TestProcessTiles:
    """The processor builds a pyramid per ``tiles:`` entry and describes it."""

    @staticmethod
    def _processor(monkeypatch, tmp_path, entries: list[dict]) -> TextureProcessor:
        raw = tmp_path / "raw"
        raw.mkdir(exist_ok=True)
        monkeypatch.setattr(config, "TILES_PROCESSED_DIR", tmp_path / "tiles")
        monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "textures")
        monkeypatch.setattr(config, "TILES_METADATA_DIR", tmp_path / "meta")
        proc = TextureProcessor.__new__(TextureProcessor)
        for entry in entries:
            entry["_source_dir"] = raw
        proc._raw_meta = entries
        return proc

    @staticmethod
    def _colour_entry(tmp_path, **extra) -> dict:
        raw = tmp_path / "raw"
        raw.mkdir(exist_ok=True)
        Image.new("RGB", (4 * TILE, 2 * TILE), color=(200, 90, 40)).save(
            raw / "mars.png"
        )
        return {
            "body": "naif-499",
            "source": "https://example.com/mars",
            "organisation": "USGS",
            "license": "Public domain",
            "attribution": "Test credit",
            "file": "mars.png",
            "type": "cylindrical",
            **extra,
        }

    def test_colour_pyramid_and_its_descriptor(self, tmp_path, monkeypatch):
        proc = self._processor(monkeypatch, tmp_path, [self._colour_entry(tmp_path)])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["id"] == "naif-499"
        assert (meta["tile_size"], meta["max_level"]) == (TILE, 1)
        assert [level["tiles"] for level in meta["levels"]] == [2, 8]
        assert meta["cap_levels"] == [
            {"level": 1, "tiles": 2, "size_bytes": meta["cap_levels"][0]["size_bytes"]}
        ]
        assert meta["attribution"] == "Test credit"
        (layer,) = meta["layers"]
        assert (layer["dimensions"], layer["full_width"]) == ([4 * TILE, 2 * TILE], 64)
        assert "displacement_scale_km" not in meta
        out = tmp_path / "tiles" / "naif-499"
        assert (out / "1" / "3" / "1.webp").exists()
        assert (out / "north" / "1" / "0" / "0.webp").exists()
        assert (out / "south" / "1" / "0" / "0.webp").exists()
        assert not list(out.rglob(".build"))

    def test_ground_outside_the_band_of_a_map_is_grey(self, tmp_path, monkeypatch):
        """The edge rows of the map do not repeat to the poles."""
        entry = self._colour_entry(tmp_path, lat_range=[-60, 60])
        self._processor(monkeypatch, tmp_path, [entry]).process_tiles()
        out = tmp_path / "tiles" / "naif-499"
        rows = _stitch(out, 1)[:, TILE].astype(int)
        for row, colour in ((2, (72, 72, 72)), (TILE, (200, 90, 40))):
            assert np.abs(rows[row] - colour).max() < 6
            assert np.abs(rows[-1 - row] - colour).max() < 6
        cap = np.asarray(Image.open(out / "north" / "1" / "0" / "0.webp")).astype(int)
        # A lossy tile this small smears its colours.
        assert cap[TILE // 2, TILE // 2, 0] < 100 and cap[1, 1, 0] > 180

    def test_no_grey_at_a_pole_that_the_band_reaches(self):
        placement = tiles.Placement(lat_top=90.0, lat_bottom=-60.0)
        pixels = np.full((60, 144, 3), 200, np.uint8)
        layer = tiles.Layer(pixels, placement, blank=config.NO_DATA_RGB)
        assert (layer._doubled(144, 72, 0, 4, 0, 8) == 200).all()

    def test_external_pyramid_is_kept_as_it_is(self, tmp_path, monkeypatch):
        entry = self._colour_entry(tmp_path, tiles="external")
        proc = self._processor(monkeypatch, tmp_path, [entry])
        tile = tmp_path / "tiles" / "naif-499" / "0" / "0" / "0.webp"
        tile.parent.mkdir(parents=True)
        tile.write_bytes(b"built elsewhere")
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        meta_path.parent.mkdir(parents=True)
        meta_path.write_text('{"version": "elsewhere"}')

        proc.process_tiles()

        assert tile.read_bytes() == b"built elsewhere"
        assert meta_path.read_text() == '{"version": "elsewhere"}'
        assert sorted(p.name for p in (tmp_path / "tiles").iterdir()) == ["naif-499"]

    def test_dead_column_leaves_no_line_and_names_a_new_version(
        self, tmp_path, monkeypatch
    ):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        proc.process_tiles()
        before = json.loads(meta_path.read_text())["version"]
        pixels = np.asarray(Image.open(tmp_path / "raw" / "mars.png")).copy()
        pixels[:, 0] = 0
        Image.fromarray(pixels).save(tmp_path / "raw" / "mars.png")

        entry["dead_column"] = 0
        proc.process_tiles()

        assert json.loads(meta_path.read_text())["version"] != before
        seam = _stitch(tmp_path / "tiles" / "naif-499", 1)[:, [0, -1]].astype(int)
        assert np.abs(seam - [200, 90, 40]).max() < 12

    def test_ground_with_no_data_is_grey_and_names_a_new_version(
        self, tmp_path, monkeypatch
    ):
        entry = self._colour_entry(tmp_path)
        entry["file"] = "mars.tif"
        pixels = np.full((2 * TILE, 4 * TILE), 200, np.uint8)
        pixels[:, :TILE] = 0
        tifffile.imwrite(tmp_path / "raw" / "mars.tif", pixels)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        proc.process_tiles()
        before = json.loads(meta_path.read_text())["version"]

        entry["nodata"] = 0
        proc.process_tiles()

        assert json.loads(meta_path.read_text())["version"] != before
        row = _stitch(tmp_path / "tiles" / "naif-499", 1)[TILE].astype(int)
        assert np.abs(row[TILE // 2] - 72).max() < 6
        assert np.abs(row[2 * TILE] - 200).max() < 6

    def test_nodata_of_a_chart_is_for_its_own_sheet(self, tmp_path, monkeypatch):
        """Another sheet keeps its ground as dark as the gaps of the first."""
        monkeypatch.setattr(config, "CHARTS_DIR", tmp_path / "charts")
        box = {"crop": [0, 0, 4 * TILE, 2 * TILE]}
        entry = self._colour_entry(
            tmp_path,
            **box,
            lat_range=[0, 90],
            nodata=20,
            sheets=[{"file": "dark.png", **box, "lat_range": [-90, 0]}],
        )
        Image.new("RGB", (4 * TILE, 2 * TILE), color=(10, 10, 10)).save(
            tmp_path / "raw" / "dark.png"
        )
        self._processor(monkeypatch, tmp_path, [entry]).process_tiles()
        rows = _stitch(tmp_path / "tiles" / "naif-499", 1)[:, TILE].astype(int)
        assert np.abs(rows[2] - (200, 90, 40)).max() < 6
        assert np.abs(rows[-3] - 10).max() < 6

    def test_map_of_one_level_has_no_caps(self, tmp_path, monkeypatch):
        entry = self._colour_entry(tmp_path, tiles_max_level=0)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["cap_levels"] == []
        assert not (tmp_path / "tiles" / "naif-499" / "north").exists()

    def test_stop_between_parts_keeps_the_parts_already_built(
        self, tmp_path, monkeypatch
    ):
        proc = self._processor(monkeypatch, tmp_path, [self._colour_entry(tmp_path)])
        built = []
        real = tiles.CapBuilder.build

        def fail_in_the_south(self):
            if not self.cap.north and not built:
                built.append("failed")
                raise RuntimeError("stopped")
            return real(self)

        monkeypatch.setattr(tiles.CapBuilder, "build", fail_in_the_south)
        with pytest.raises(RuntimeError):
            proc.process_tiles()
        building = tmp_path / "tiles" / "naif-499.building"
        kept = building / "1" / "0" / "0.webp"
        kept.write_bytes(b"kept")
        proc.process_tiles()
        assert (
            tmp_path / "tiles" / "naif-499" / "1" / "0" / "0.webp"
        ).read_bytes() == b"kept"
        assert (
            tmp_path / "tiles" / "naif-499" / "south" / "1" / "0" / "0.webp"
        ).exists()

    def test_old_pyramid_goes_once_the_new_one_is_in_place(self, tmp_path, monkeypatch):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        out = tmp_path / "tiles" / "naif-499"
        (out / "old").touch()
        seen = []
        real = shutil.rmtree

        def look(path, ignore_errors=False):
            served = (out / "1" / "0" / "0.webp").exists(), (out / "old").exists()
            seen.append((Path(path).name, *served))
            real(path, ignore_errors=ignore_errors)

        monkeypatch.setattr(shutil, "rmtree", look)
        entry["tiles_max_level"] = 1
        proc.process_tiles()
        assert ("naif-499.retired", True, False) in seen
        assert not (tmp_path / "tiles" / "naif-499.retired").exists()

    @pytest.mark.parametrize("force", [False, True])
    def test_stop_while_the_old_pyramid_goes_keeps_the_new_one(
        self, tmp_path, monkeypatch, force
    ):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        if not force:
            entry["tiles_max_level"] = 1
        out = tmp_path / "tiles" / "naif-499"
        retired = tmp_path / "tiles" / "naif-499.retired"
        stopped = []
        real = shutil.rmtree

        def stop_on_the_old_pyramid(path, ignore_errors=False):
            if Path(path) == retired and not stopped:
                stopped.append(path)
                raise RuntimeError("stopped")
            real(path, ignore_errors=ignore_errors)

        monkeypatch.setattr(shutil, "rmtree", stop_on_the_old_pyramid)
        with pytest.raises(RuntimeError):
            proc.process_tiles(force=force)
        (out / "1" / "0" / "0.webp").write_bytes(b"kept")
        proc.process_tiles()
        assert (out / "1" / "0" / "0.webp").read_bytes() == b"kept"
        assert not retired.exists()
        assert not list(out.rglob(".build"))

    def test_stop_between_the_renames_keeps_the_new_pyramid(
        self, tmp_path, monkeypatch
    ):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        entry["tiles_max_level"] = 1
        building = tmp_path / "tiles" / "naif-499.building"
        stopped = []
        real = Path.rename

        def stop_on_the_new_pyramid(path, target):
            if path == building and not stopped:
                stopped.append(path)
                raise RuntimeError("stopped")
            return real(path, target)

        monkeypatch.setattr(Path, "rename", stop_on_the_new_pyramid)
        with pytest.raises(RuntimeError):
            proc.process_tiles()
        (building / "1" / "0" / "0.webp").write_bytes(b"kept")
        proc.process_tiles()
        out = tmp_path / "tiles" / "naif-499"
        assert (out / "1" / "0" / "0.webp").read_bytes() == b"kept"
        assert not building.exists()
        assert not (tmp_path / "tiles" / "naif-499.retired").exists()

    def test_stop_before_the_descriptor_keeps_the_new_pyramid(
        self, tmp_path, monkeypatch
    ):
        proc = self._processor(monkeypatch, tmp_path, [self._colour_entry(tmp_path)])
        stopped = []
        real = Path.write_text

        def stop_on_the_descriptor(path, *args, **kwargs):
            if path.name == "metadata.json" and not stopped:
                stopped.append(path)
                raise RuntimeError("stopped")
            return real(path, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", stop_on_the_descriptor)
        with pytest.raises(RuntimeError):
            proc.process_tiles()
        out = tmp_path / "tiles" / "naif-499"
        (out / "1" / "0" / "0.webp").write_bytes(b"kept")
        proc.process_tiles()
        assert (out / "1" / "0" / "0.webp").read_bytes() == b"kept"
        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["max_level"] == 1
        assert not list(out.rglob(".build"))

    def test_height_pyramid_states_its_scale(self, tmp_path, monkeypatch):
        raw = tmp_path / "raw"
        raw.mkdir()
        metres = _terrain(4 * TILE, 2 * TILE)
        tifffile.imwrite(raw / "dem.tif", metres)
        entry = {
            "body": "naif-499",
            "source": "https://example.com/dem",
            "organisation": "USGS",
            "file": "dem.tif",
            "type": "cylindrical_displacement",
        }
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()

        meta_file = tmp_path / "meta" / "naif-499_displacement" / "metadata.json"
        meta = json.loads(meta_file.read_text())
        assert meta["displacement_bias_km"] == pytest.approx(metres.min() / 1000)
        assert meta["displacement_scale_km"] == pytest.approx(65.535)
        assert meta["absolute_radius"] is False

    def test_unchanged_source_is_not_rebuilt(self, tmp_path, monkeypatch):
        proc = self._processor(monkeypatch, tmp_path, [self._colour_entry(tmp_path)])
        proc.process_tiles()
        marker = tmp_path / "tiles" / "naif-499" / "marker"
        marker.touch()
        proc.process_tiles()
        assert marker.exists()

    def test_credit_edit_reaches_the_descriptor_without_a_rebuild(
        self, tmp_path, monkeypatch
    ):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        marker = tmp_path / "tiles" / "naif-499" / "marker"
        marker.touch()
        entry["attribution"] = "New credit"
        entry["height_accuracy_m"] = 4
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["attribution"] == "New credit"
        assert meta["height_accuracy_m"] == 4
        assert marker.exists()

    def test_changed_level_cap_rebuilds_under_a_new_version(
        self, tmp_path, monkeypatch
    ):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        meta_file = tmp_path / "meta" / "naif-499" / "metadata.json"
        before = json.loads(meta_file.read_text())["version"]
        entry["tiles_max_level"] = 0
        proc.process_tiles()

        after = json.loads(meta_file.read_text())
        assert after["version"] != before
        assert after["max_level"] == 0
        assert not (tmp_path / "tiles" / "naif-499" / "1").exists()

    def test_pyramid_of_a_map_that_is_gone_is_removed(self, tmp_path, monkeypatch):
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        entry["skip"] = True
        proc.process_tiles()
        assert not (tmp_path / "tiles" / "naif-499").exists()
        assert not (tmp_path / "meta" / "naif-499").exists()

    def test_stopped_build_of_a_map_still_there_is_kept(self, tmp_path, monkeypatch):
        """A run that cannot continue it, for a missing source, must not drop it."""
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        stopped = tmp_path / "tiles" / "naif-499.building"
        stopped.mkdir(parents=True)
        gone = tmp_path / "tiles" / "naif-301.building"
        gone.mkdir()
        (tmp_path / "raw" / "mars.png").unlink()
        proc.process_tiles()
        assert stopped.exists()
        assert not gone.exists()

    def test_missing_source_keeps_the_pyramid_already_built(
        self, tmp_path, monkeypatch
    ):
        """An unmounted downloads directory must not look like a dropped entry."""
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        (tmp_path / "raw" / "mars.png").unlink()
        proc.process_tiles()
        assert (tmp_path / "tiles" / "naif-499").exists()

    def test_second_source_for_one_bundle_is_ignored(
        self, tmp_path, monkeypatch, caplog
    ):
        caplog.set_level("WARNING")
        entries = [
            self._colour_entry(tmp_path, tiles="only"),
            self._colour_entry(tmp_path, tiles="only"),
        ]
        proc = self._processor(monkeypatch, tmp_path, entries)
        proc.process_tiles()
        assert any("already has a tile source" in r.message for r in caplog.records)

    def test_entry_written_for_the_pyramid_replaces_the_tier_entry(
        self, tmp_path, monkeypatch
    ):
        """The tiers keep their map; the pyramid takes the sharper one."""
        tier = self._colour_entry(tmp_path)
        Image.new("RGB", (8 * TILE, 4 * TILE), color=(20, 60, 200)).save(
            tmp_path / "raw" / "sharp.png"
        )
        sharp = {
            **tier,
            "file": "sharp.png",
            "source": "https://example.com/sharp",
            "tiles": "only",
        }
        proc = self._processor(monkeypatch, tmp_path, [tier, sharp])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["source"] == "https://example.com/sharp"
        assert meta["max_level"] == 2
        assert _stitch(tmp_path / "tiles" / "naif-499", 0)[0, 0, 2] > 150

    def test_entry_written_for_the_pyramid_of_a_second_map(self, tmp_path, monkeypatch):
        """It names the file of the map it refines, the best one or not."""
        best = self._colour_entry(tmp_path, preference=10)
        Image.new("RGB", (4 * TILE, 2 * TILE), color=(20, 60, 200)).save(
            tmp_path / "raw" / "second.png"
        )
        second = {**best, "file": "second.png", "preference": 5, "variant": "usgs"}
        sharp = {**second, "source": "https://example.com/sharp", "tiles": "only"}
        proc = self._processor(monkeypatch, tmp_path, [best, second, sharp])
        proc.process_tiles()

        metas = {
            name: json.loads((tmp_path / "meta" / name / "metadata.json").read_text())
            for name in ("naif-499", "naif-499_alt-usgs")
        }
        assert metas["naif-499"]["source"] == "https://example.com/mars"
        assert metas["naif-499_alt-usgs"]["source"] == "https://example.com/sharp"

    def test_softened_colour_is_a_build_of_its_own(self, tmp_path, monkeypatch):
        """The option is part of what decides the bytes of the tiles."""
        raw = tmp_path / "raw"
        raw.mkdir()
        tifffile.imwrite(raw / "fine.tif", np.full((4 * TILE, 8 * TILE), 90, np.uint8))
        entry = self._colour_entry(
            tmp_path, tiles="only", brightness=[{"file": "fine.tif", "source": "s"}]
        )
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        plain = json.loads(meta_path.read_text())["version"]
        entry["soften_colour"] = True
        proc.process_tiles()
        assert json.loads(meta_path.read_text())["version"] != plain

    def test_softened_colour_needs_a_detail_layer(self, tmp_path, monkeypatch):
        """Alone, the option changes neither the tiles nor their version."""
        entry = self._colour_entry(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        plain = json.loads(meta_path.read_text())["version"]

        def blurred(*args):
            raise AssertionError("a map with no detail layer was blurred")

        monkeypatch.setattr(tiles, "softened", blurred)
        entry["soften_colour"] = True
        proc.process_tiles(force=True)
        assert json.loads(meta_path.read_text())["version"] == plain

    def test_quarterly_map_gets_a_pyramid_per_quarter(self, tmp_path, monkeypatch):
        raw = tmp_path / "raw"
        raw.mkdir()
        quarters = {1: 250, 4: 170, 7: 90, 10: 10}
        for month, red in quarters.items():
            Image.new("RGB", (4 * TILE, 2 * TILE), color=(red, 90, 40)).save(
                raw / f"earth_{month:02d}.png"
            )
        entry = {
            "body": "naif-399",
            "source": "https://example.com/earth",
            "organisation": "NASA",
            "file": "earth_{month:02d}.png",
            "type": "cylindrical_monthly",
            "frames": 4,
        }
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-399" / "metadata.json").read_text()
        )
        assert meta["frames"] == 4
        assert [level["tiles"] for level in meta["levels"]] == [8, 32]
        root = tmp_path / "tiles" / "naif-399"
        assert sorted(path.name for path in root.iterdir()) == ["01", "02", "03", "04"]
        for frame, red in enumerate(quarters.values(), 1):
            assert abs(int(_stitch(root / f"{frame:02d}", 1)[0, 0, 0]) - red) < 8

    def test_twelve_months_keep_a_pyramid_each(self, tmp_path, monkeypatch):
        raw = tmp_path / "raw"
        raw.mkdir()
        for month in range(1, 13):
            Image.new("RGB", (4 * TILE, 2 * TILE), color=(20 * month, 90, 40)).save(
                raw / f"earth_{month:02d}.png"
            )
        entry = {
            "body": "naif-399",
            "source": "https://example.com/earth",
            "organisation": "NASA",
            "file": "earth_{month:02d}.png",
            "type": "cylindrical_monthly",
            "frames": 12,
        }
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-399" / "metadata.json").read_text()
        )
        assert meta["frames"] == 12
        assert "ocean" not in meta
        root = tmp_path / "tiles" / "naif-399"
        for month in range(1, 13):
            red = _stitch(root / f"{month:02d}", 1)[0, 0, 0]
            assert abs(int(red) - 20 * month) < 8
        assert not list(root.rglob(tiles.PRESENCE_FILE))

    @staticmethod
    def _monthly_grid(tmp_path) -> dict:
        """Two months of a map in two files each, as compressed strips."""
        folder = tmp_path / "raw" / "bm"
        folder.mkdir(parents=True)
        for month, red in ((1, 250), (2, 10)):
            for half, green in (("A", 30), ("B", 220)):
                tifffile.imwrite(
                    folder / f"earth_{month:02d}_{half}.tif",
                    np.full((2 * TILE, 2 * TILE, 3), (red, green, 40), np.uint8),
                    photometric="rgb",
                    rowsperstrip=1,
                    compression="deflate",
                )
        return {
            "body": "naif-399",
            "source": "https://example.com/earth",
            "organisation": "NASA",
            "type": "cylindrical_monthly",
            "frames": 2,
            "tiles": "only",
            "dir": "bm",
            "grid": [["earth_{frame:02d}_A.tif", "earth_{frame:02d}_B.tif"]],
        }

    def test_each_month_lets_go_of_its_files(self, tmp_path, monkeypatch):
        """Earth's eight files of a month hold gigabytes decoded: the run
        went past its memory cap when two months stayed open."""
        proc = self._processor(monkeypatch, tmp_path, [self._monthly_grid(tmp_path)])
        released = []
        real = tiles.Mosaic.release

        def release(mosaic):
            released.append(len(mosaic._mapped))
            real(mosaic)
            assert not mosaic._mapped

        monkeypatch.setattr(tiles.Mosaic, "release", release)
        proc.process_tiles()
        assert released == [2, 2]

    def test_monthly_map_in_a_grid_of_files_a_month(self, tmp_path, monkeypatch):
        entry = self._monthly_grid(tmp_path)
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()

        meta = json.loads(
            (tmp_path / "meta" / "naif-399" / "metadata.json").read_text()
        )
        assert meta["frames"] == 2
        assert meta["layers"][0]["files"] == ["bm/earth_01_A.tif", "bm/earth_01_B.tif"]
        root = tmp_path / "tiles" / "naif-399"
        january, february = _stitch(root / "01", 1), _stitch(root / "02", 1)
        assert january[0, 0, 0] > 200 and february[0, 0, 0] < 60
        # West half from file A, east half from file B.
        assert january[0, 0, 1] < 60 and january[0, -1, 1] > 180

    @pytest.mark.parametrize(
        ("type_", "pyramid_id"),
        [
            ("cylindrical_specular", "naif-399_specular"),
            ("cylindrical_night_lights", "naif-399_night"),
        ],
    )
    def test_sibling_layers_are_tiled_under_their_own_id(
        self, tmp_path, monkeypatch, type_, pyramid_id
    ):
        entry = {**self._colour_entry(tmp_path), "body": "naif-399", "type": type_}
        proc = self._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        assert (tmp_path / "tiles" / pyramid_id / "0" / "0" / "0.webp").exists()

    def test_mask_with_tiles_alpha_rides_in_the_colour_tiles(
        self, tmp_path, monkeypatch
    ):
        colour = self._colour_entry(tmp_path)
        water = np.zeros((2 * TILE, 4 * TILE), dtype=np.uint8)
        water[:, 2 * TILE :] = 255
        Image.fromarray(water).save(tmp_path / "raw" / "water.png")
        tifffile.imwrite(
            tmp_path / "raw" / "water.tif", water, tile=(16, 16), compression="zlib"
        )
        mask = {
            **self._colour_entry(tmp_path),
            "type": "cylindrical_specular",
            "file": "water.png",
            "tiles_alpha": "water.tif",
        }
        proc = self._processor(monkeypatch, tmp_path, [colour, mask])
        proc.process_tiles()

        assert not (tmp_path / "tiles" / "naif-499_specular").exists()
        meta = json.loads(
            (tmp_path / "meta" / "naif-499" / "metadata.json").read_text()
        )
        assert meta["alpha"] == "specular"
        assert meta["layers"][-1]["role"] == "alpha"
        fine = _stitch(tmp_path / "tiles" / "naif-499", 1, "RGBA")
        assert fine[:, :TILE, 3].max() == 0 and fine[:, 3 * TILE :, 3].min() == 255

    def test_patches_on_a_pyramid_with_alpha_are_refused(self, tmp_path, monkeypatch):
        """A patch redraws its tiles as RGB, which would drop the mask."""
        colour = self._colour_entry(tmp_path, patches=[{"id": "site"}])
        mask = {
            **self._colour_entry(tmp_path),
            "type": "cylindrical_specular",
            "tiles_alpha": "water.tif",
        }
        proc = self._processor(monkeypatch, tmp_path, [colour, mask])
        with pytest.raises(ValueError, match="patches on a pyramid with alpha"):
            proc.process_tiles()


# The middle of the ramp is far from the mean of the colours of its ends.
SCALE = {
    "log": True,
    "stops": [[1, "#000000"], [10, "#ffffff"], [100, "#c80000"]],
}
LAYOUT = {"shape": [24, 64], "sample": "<i2", "scale": 0.1, "nodata": -1}
BAND = [-67.5, 67.5]


class TestNullHeights:
    """Ground that nobody measured has no height, in the tiers and the tiles."""

    ENTRY: ClassVar[dict] = {
        "body": "naif-501",
        "source": "https://example.com/dem",
        "organisation": "USGS",
        "type": "cylindrical_displacement",
        "file": "dem.tif",
        "null_km": 0,
    }

    @pytest.fixture(autouse=True)
    def _exact(self, monkeypatch):
        """Lossless tiers, one at the size of the source and one at half."""
        monkeypatch.setattr(
            processor,
            "save_webp",
            lambda *args, **kwargs: save_webp(*args, **kwargs | {"lossless": True}),
        )
        monkeypatch.setattr(config, "EXPORT_SIZES", [2 * TILE])
        targets = [(2 * TILE, "low", None), (4 * TILE, "high", None)]
        monkeypatch.setattr(config, "SIZE_TARGETS", targets)

    def _build(self, monkeypatch, tmp_path, metres: np.ndarray, **extra):
        """The folder of the tiles, their descriptor and that of the tiers."""
        entry = {k: v for k, v in (self.ENTRY | extra).items() if v is not None}
        proc = TestProcessTiles._processor(monkeypatch, tmp_path, [entry])
        tifffile.imwrite(
            tmp_path / "raw" / "dem.tif",
            metres,
            extratags=[(42113, "s", 0, "-32768", True)],
        )
        monkeypatch.setattr(proc, "_mark_texture_available", lambda *_: None)
        proc._process_displacement(entry, force=True)
        proc.process_tiles()
        name = "naif-501_displacement"
        tiers = json.loads((tmp_path / "textures" / name / "metadata.json").read_text())
        meta = json.loads((tmp_path / "meta" / name / "metadata.json").read_text())
        return tmp_path / "tiles" / name, meta, tiers

    @staticmethod
    def _tier(tmp_path, tier: str) -> np.ndarray:
        path = tmp_path / "textures" / "naif-501_displacement" / f"{tier}.webp"
        return np.asarray(Image.open(path).convert("RGBA"))

    @staticmethod
    def _metres() -> np.ndarray:
        """Two gaps, one a pixel wide and one of a quarter of the globe."""
        metres = _terrain(4 * TILE, 2 * TILE)
        metres[:, 3 * TILE + 1] = metres[:, :TILE] = -32768
        return metres

    def test_a_gap_of_any_width_stays_null(self, tmp_path, monkeypatch):
        metres = self._metres()
        gaps = metres == -32768
        out, meta, tiers = self._build(monkeypatch, tmp_path, metres)
        assert meta["null_km"] == tiers["null_km"] == 0

        rgb = _stitch(out, meta["max_level"])
        assert np.array_equal(rgb[..., 2], np.where(gaps, 255, 0))
        km = meta["displacement_bias_km"] + (
            rgb[..., 0].astype(int) * 256 + rgb[..., 1]
        ) * (meta["displacement_scale_km"] / tiles.HEIGHT_LEVELS)
        assert np.abs(km - metres / 1000)[~gaps].max() < 1e-4
        assert km[gaps] == pytest.approx(meta["displacement_bias_km"])

        tier = self._tier(tmp_path, "high")
        assert np.array_equal(tier[..., 3], np.where(gaps, 0, 255))
        km = (
            tiers["displacement_bias_km"]
            + tier[..., 0] / 255 * (tiers["displacement_scale_km"])
        )
        half_step = tiers["displacement_scale_km"] / 510 + 1e-6
        assert np.abs(km - np.where(gaps, 0, metres / 1000)).max() <= half_step

    def test_blue_is_0_or_255_at_each_level_and_on_the_caps(
        self, tmp_path, monkeypatch
    ):
        out, _, _ = self._build(monkeypatch, tmp_path, self._metres())
        folders = [out / "0", out / "1", out / "north" / "1", out / "south" / "1"]
        for folder in folders:
            blues = [np.asarray(Image.open(p))[..., 2] for p in folder.rglob("*.webp")]
            assert set(np.unique(blues)) == {0, 255}, folder

    def test_a_mixed_block_averages_measured_samples_only(self, tmp_path, monkeypatch):
        metres = np.full((2 * TILE, 4 * TILE), 1000, np.int16)
        metres[0, 0] = 0
        # One, two and three samples of a block of four.
        metres[0, 20] = metres[0, 24:26] = metres[0, 28:30] = metres[1, 28] = -32768
        metres[1, 20:22] = 400
        metres[1, 24:26] = 200, 400
        out, meta, _ = self._build(monkeypatch, tmp_path, metres)
        coding = tiles.HeightCoding(meta["displacement_bias_km"], 1e-3, 0.0)
        level = _stitch(out, 0)[0, 10:16:2]
        assert level[:, 2].tolist() == [0, 0, 255]
        assert _decode_km(level[None], coding)[0, :2] == pytest.approx([0.6, 0.3])

    def test_the_range_does_not_depend_on_the_key(self, tmp_path, monkeypatch):
        """Nor on a repair, which stays between the heights it reads."""
        monkeypatch.setattr(config, "WEBP_MAX", 2 * TILE)
        metres = self._metres()
        metres[:, :TILE] = 0
        keys = ("displacement_bias_km", "displacement_scale_km")
        ranges = []
        for how in ({}, {"null_km": None, "repair_gaps": True}):
            _, meta, _ = self._build(monkeypatch, tmp_path, metres, **how)
            ranges.append([meta[key] for key in keys])
        assert ranges[0] == ranges[1]

    def test_gaps_need_the_key(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="has no `null_km`"):
            self._build(monkeypatch, tmp_path, self._metres(), null_km=None)
        # The tiers average the samples of a block, and here none is empty.
        monkeypatch.setattr(config, "WEBP_MAX", 2 * TILE)
        thin = np.where(np.arange(4 * TILE) == 9, -32768, _terrain(4 * TILE, 2 * TILE))
        with pytest.raises(ValueError, match="32 samples have no height"):
            self._build(monkeypatch, tmp_path, thin.astype(np.int16), null_km=None)

    def test_a_repair_closes_thin_gaps_only(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "WEBP_MAX", 2 * TILE)
        repair = {"null_km": None, "repair_gaps": True}
        metres = np.full((2 * TILE, 4 * TILE), 500, np.int16)
        metres[:, -1] = -32768
        out, meta, tiers = self._build(monkeypatch, tmp_path, metres, **repair)
        assert not _stitch(out, meta["max_level"]).any()
        assert "null_km" not in meta and "null_km" not in tiers
        metres[:, 20:31] = -32768
        with pytest.raises(ValueError, match="have no height"):
            self._build(monkeypatch, tmp_path, metres, **repair)

    def test_only_an_entry_with_the_key_gets_a_new_version(self, monkeypatch):
        plain = {k: v for k, v in self.ENTRY.items() if k != "null_km"}
        repaired = plain | {"repair_gaps": True}
        assert drawing_digest(plain) is drawing_digest(repaired) is None
        assert drawing_digest(self.ENTRY) != drawing_digest(self.ENTRY | {"null_km": 1})
        before = [drawing_digest(e) for e in (self.ENTRY, plain | {"height_unit": "m"})]
        monkeypatch.setattr(image_io, "NULL_RECIPE", image_io.NULL_RECIPE + 1)
        after = [drawing_digest(e) for e in (self.ENTRY, plain | {"height_unit": "m"})]
        assert [a == b for a, b in zip(before, after, strict=True)] == [False, True]

    def test_the_version_of_a_pyramid_without_the_key_stands(
        self, tmp_path, monkeypatch
    ):
        signatures = []
        real = tiles.signature_version

        def version(signature: dict) -> str:
            signatures.append(signature)
            return real(signature)

        monkeypatch.setattr(tiles, "signature_version", version)
        whole = _terrain(4 * TILE, 2 * TILE)
        for how in ({"null_km": None}, {"null_km": None, "repair_gaps": True}, {}):
            self._build(monkeypatch, tmp_path, whole, **how)
        plain, repaired, nulls = signatures
        assert plain == repaired
        assert nulls == plain | {"null": {"recipe": tiles.NULL_RECIPE, "km": 0}}


class TestValuePyramid:
    """A map of values is averaged first, then coloured as its tiers are."""

    @pytest.fixture(autouse=True)
    def _exact(self, monkeypatch):
        monkeypatch.setattr(tiles, "webp_kwargs", lambda lossless: {"lossless": True})
        monkeypatch.setattr(config, "EXPORT_SIZES", [4 * TILE])

    def _entry(self, tmp_path, values: np.ndarray, **extra) -> dict:
        entry = TestProcessTiles._colour_entry(tmp_path) | {
            "file": "values.img",
            "variant": "radar",
            "layer": {"kind": "radar", "name": "radar", "scale": SCALE},
            "colour_from_scale": True,
            "values": LAYOUT,
            "lat_range": BAND,
        }
        values.astype("<i2").tofile(tmp_path / "raw" / "values.img")
        return entry | extra

    @staticmethod
    def _build(monkeypatch, tmp_path, entry: dict) -> tuple[Path, dict]:
        proc = TestProcessTiles._processor(monkeypatch, tmp_path, [entry])
        name = "naif-499_layer-radar"
        proc.__dict__["_bundles"] = {"values.img": name}
        proc.process_tiles()
        meta = json.loads((tmp_path / "meta" / name / "metadata.json").read_text())
        return tmp_path / "tiles" / name, meta

    @staticmethod
    def _values() -> np.ndarray:
        values = np.random.default_rng(3).integers(5, 1500, (24, 64))
        values[8:20, 10:22] = values[:, 40:42] = values[0, 5] = -1
        return values

    def test_a_tile_has_the_colours_of_the_tier(self, tmp_path, monkeypatch):
        entry = self._entry(tmp_path, self._values(), lon_at_left_deg=0)
        out, meta = self._build(monkeypatch, tmp_path, entry)
        tier = np.asarray(
            colour_values(tmp_path / "raw" / "values.img", SCALE, LAYOUT, BAND)
        )
        assert meta["max_level"] == 1
        drawn = _stitch(out, 1)
        assert np.array_equal(drawn, np.roll(tier, 2 * TILE, axis=1))
        grey = (drawn == config.NO_DATA_RGB).all(-1)
        assert grey[:4].all() and grey[-4:].all()
        gaps = np.roll(self._values() == -1, 2 * TILE, axis=1)
        assert np.array_equal(grey[4:-4], gaps)

    def test_a_scale_with_ends_has_the_colours_of_the_tier(self, tmp_path, monkeypatch):
        scale = {"ends": ["dark", "bright"], "colours": ["#000000", "#fffbe8"]}
        layout = LAYOUT | {"ends": [0, 150]}
        entry = self._entry(tmp_path, self._values()) | {"values": layout}
        entry["layer"] = entry["layer"] | {"scale": scale}
        out, meta = self._build(monkeypatch, tmp_path, entry)
        path = tmp_path / "raw" / "values.img"
        tier = np.asarray(colour_values(path, scale, layout, BAND))
        assert np.array_equal(_stitch(out, meta["max_level"]), tier)

    def test_a_coarser_level_averages_values(self, tmp_path, monkeypatch):
        values = np.where(np.indices((24, 64)).sum(axis=0) % 2, 190, 10)
        out, _ = self._build(monkeypatch, tmp_path, self._entry(tmp_path, values))
        # The mean of 1 and 19 is 10, the middle stop.
        assert (_stitch(out, 0)[4:-4] == 255).all()
        assert np.abs(_stitch(out, 1)[8:-8].astype(int) - 255).max() > 200

    def test_ground_half_in_a_gap_is_half_grey(self):
        paint = colour_ramp({"stops": [[0, "#000000"], [1, "#c8c8c8"]]})
        fields = np.array([[[0.5, 0.5], [1, 1], [0, 0], [1.02, 1.02]]], np.float32)
        assert tiles.ValueCoding(paint).pack(fields)[0, :, 0].tolist() == [
            136,
            200,
            72,
            200,
        ]

    def test_parts_read_apart_meet(self, tmp_path):
        """Also in a gap that crosses the line between them."""
        entry = self._entry(tmp_path, self._values())
        layer = tiles.open_value_layer(
            tmp_path / "raw" / entry["file"],
            tiles.Placement(lat_top=67.5, lat_bottom=-67.5),
            LAYOUT,
        )
        edges = 90.0 - np.arange(0, 49) * 180 / 48
        whole = layer.window(96, edges, 0, 96)
        parts = np.concatenate(
            [
                np.concatenate(
                    [
                        layer.window(96, edges[y : y + 17], x, x + 12)
                        for y in (0, 16, 32)
                    ]
                )
                for x in range(0, 96, 12)
            ],
            axis=1,
        )
        assert np.allclose(whole, parts, atol=2e-3)

    def test_a_new_scale_names_a_new_version(self, tmp_path, monkeypatch):
        entry = self._entry(tmp_path, self._values())
        versions = []
        for change in (
            {},
            {"description": "Reworded."},
            {"layer": entry["layer"] | {"scale": {"stops": SCALE["stops"]}}},
            {"values": LAYOUT | {"scale": 0.2}},
        ):
            _, meta = self._build(monkeypatch, tmp_path, entry | change)
            versions.append(meta["version"])
        assert versions[0] == versions[1]
        assert len(set(versions)) == 3

    def test_refuses_a_file_it_cannot_read_in_parts(self, tmp_path):
        path = tmp_path / "a.tif"
        tifffile.imwrite(path, np.zeros((32, 64), np.int16), compression="zlib")
        with pytest.raises(ValueError, match="plain samples"):
            tiles.open_value_layer(path, tiles.Placement(), None)


def _write_exr(path: Path, light: np.ndarray) -> None:
    """``light`` as (H, W, 3), written as the star map is: RGB half floats."""
    header = OpenEXR.Header(light.shape[1], light.shape[0])
    half = Imath.Channel(Imath.PixelType(Imath.PixelType.HALF))
    header["channels"] = {name: half for name in "RGB"}
    out = OpenEXR.OutputFile(str(path), header)
    out.writePixels(
        {
            name: light[..., channel].astype(np.float16).tobytes()
            for channel, name in enumerate("RGB")
        }
    )
    out.close()


def _sky(width: int, height: int) -> np.ndarray:
    """A faint sky that brightens to the south, with one white star four
    pixels wide in the north-east quarter."""
    light = np.empty((height, width, 3), dtype=np.float32)
    light[:] = np.linspace(0.001, 0.02, height)[:, None, None]
    light[..., 2] *= 0.5
    light[height // 4 : height // 4 + 4, 3 * width // 4 : 3 * width // 4 + 4] = 1.0
    return light


class TestExrRaster:
    """The star map's EXR is read by window, a band of scanlines at a time."""

    def test_window_holds_the_samples_of_the_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(skybox, "_RASTER_BAND_ROWS", 4)
        light = np.random.default_rng(3).random((10, 12, 3)).astype(np.float16)
        _write_exr(tmp_path / "sky.exr", light)
        raster = skybox.ExrRaster(tmp_path / "sky.exr")
        assert raster.shape == (10, 12, 3)
        assert np.array_equal(raster[3:9, 2:11], light[3:9, 2:11])

    def test_keeps_the_last_bands_only(self, tmp_path, monkeypatch):
        monkeypatch.setattr(skybox, "_RASTER_BAND_ROWS", 4)
        band_bytes = 4 * 12 * 3 * 2
        monkeypatch.setattr(skybox, "_RASTER_CACHE_BYTES", 2 * band_bytes)
        light = np.random.default_rng(3).random((16, 12, 3)).astype(np.float16)
        _write_exr(tmp_path / "sky.exr", light)
        raster = skybox.ExrRaster(tmp_path / "sky.exr")
        assert np.array_equal(raster[0:16, 0:12], light)
        assert list(raster._cache) == [2, 3]
        raster.release()
        assert not raster._cache


class TestLightCoding:
    """Linear light goes into a tile's bytes on a power curve."""

    def test_round_trip_is_within_half_a_step(self):
        coding = tiles.LightCoding(gamma=4.0)
        light = np.linspace(0.0, 1.0, 1000, dtype=np.float32)
        code = coding.pack(light)
        assert code.dtype == np.uint8 and (code[0], code[-1]) == (0, 255)
        step = np.abs(light**0.25 - code / 255.0)
        assert step.max() <= 0.5 / 255 + 1e-6
        assert np.allclose(coding.unpack(code), (code / 255.0) ** 4)

    def test_faint_light_takes_most_of_the_bytes(self):
        """Light under 1/16 has half of the byte range."""
        assert tiles.LightCoding(gamma=4.0).pack(np.array([1 / 16]))[0] == 128

    def test_light_outside_the_range_is_clipped(self):
        """A resampled edge of a star can be under 0 or over 1."""
        code = tiles.LightCoding().pack(np.array([-0.2, 1.7]))
        assert code.tolist() == [0, 255]


class TestSkyPyramid:
    """The star map's pyramid: tiles of linear light from its HDR source."""

    @staticmethod
    def _entry(tmp_path, light: np.ndarray, **extra) -> dict:
        raw = tmp_path / "raw"
        raw.mkdir(exist_ok=True)
        _write_exr(raw / "sky.exr", light)
        return {
            "body": "stars",
            "source": "https://example.com/sky",
            "organisation": "NASA",
            "license": "Public domain",
            "attribution": "Test credit",
            "file": "sky.exr",
            "type": "cubemap_skybox",
            **extra,
        }

    def _build(self, tmp_path, monkeypatch, light: np.ndarray, **extra) -> dict:
        entry = self._entry(tmp_path, light, **extra)
        proc = TestProcessTiles._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        return json.loads((tmp_path / "meta" / "stars" / "metadata.json").read_text())

    def test_descriptor_names_the_curve(self, tmp_path, monkeypatch):
        meta = self._build(tmp_path, monkeypatch, _sky(4 * TILE, 2 * TILE))
        assert meta["id"] == "stars"
        assert meta["light_gamma"] == config.SKY_TILE_GAMMA
        assert (meta["tile_size"], meta["max_level"]) == (TILE, 1)
        assert [level["tiles"] for level in meta["levels"]] == [2, 8]
        assert [level["tiles"] for level in meta["cap_levels"]] == [2]
        assert "displacement_scale_km" not in meta
        out = tmp_path / "tiles" / "stars"
        assert (out / "north" / "1" / "0" / "0.webp").exists()

    def test_finest_level_is_the_source_as_it_is_stored(self, tmp_path, monkeypatch):
        """Same grid as the file: no shift, no mirror, the star where it was."""
        light = _sky(4 * TILE, 2 * TILE)
        self._build(tmp_path, monkeypatch, light)
        coding = tiles.LightCoding()
        got = coding.unpack(_stitch(tmp_path / "tiles" / "stars", 1, "RGB"))
        star = np.unravel_index(got.sum(axis=-1).argmax(), got.shape[:2])
        assert TILE // 2 <= star[0] < TILE // 2 + 4
        assert 3 * TILE <= star[1] < 3 * TILE + 4
        # Lossy tiles: compared on the curve, where the error is even.
        error = np.abs(got**0.25 - np.clip(light, 0, 1) ** 0.25)
        assert error.mean() < 0.02

    def test_a_coarser_level_is_the_mean_of_the_light(self, tmp_path, monkeypatch):
        """The star's 16 pixels at 1 become 4 pixels at 1 a level down. A mean
        of the bytes of the faint sky would be darker than its light."""
        light = _sky(4 * TILE, 2 * TILE)
        self._build(tmp_path, monkeypatch, light)
        coding = tiles.LightCoding()
        coarse = coding.unpack(_stitch(tmp_path / "tiles" / "stars", 0, "RGB"))
        expected = light.reshape(TILE, 2, 2 * TILE, 2, 3).mean(axis=(1, 3))
        assert coarse.sum() == pytest.approx(expected.sum(), rel=0.1)
        y, x = TILE // 4, 3 * TILE // 2
        assert coarse[y : y + 2, x : x + 2].min() > 0.6

    def test_the_starless_cube_has_no_pyramid(self, tmp_path, monkeypatch):
        entry = self._entry(tmp_path, _sky(4 * TILE, 2 * TILE))
        entry.update(body="stars_starless", type="cubemap_starless")
        proc = TestProcessTiles._processor(monkeypatch, tmp_path, [entry])
        proc.process_tiles()
        assert not (tmp_path / "tiles" / "stars_starless").exists()

    @pytest.mark.parametrize("north", [True, False])
    @pytest.mark.parametrize("width", [16 * TILE, 64 * TILE])
    def test_cap_reads_each_field_of_the_light(self, north, width):
        """Sources coarser and finer than the cap."""
        edges = 90.0 - np.arange(width // 2 + 1) * (360.0 / width)
        lats = (edges[:-1] + edges[1:]) / 2
        lons = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
        field = (_globe(lats[:, None], lons[None, :]) / 1000).astype(np.float16)
        light = np.stack([field, 2 * field, 3 * field], axis=-1)
        layer = tiles.Layer(
            light, tiles.Placement(), to_values=lambda raw: raw.astype(np.float32)
        )
        cap = tiles.Cap(north, 4)
        got = layer.cap(cap, 0, cap.size, 0, cap.size)
        expected = _globe(*_cap_lat_lon(cap)) / 1000
        assert got.shape == (cap.size, cap.size, 3)
        for channel in range(3):
            assert np.abs(got[..., channel] - (channel + 1) * expected).max() < 0.07


OCEAN = (10, 30, 90)
LAND = (40, 200, 60)


def _land(width: int, rows: slice, columns: slice) -> np.ndarray:
    """RGBA at ``width`` px: land with full data over a rectangle, no data
    elsewhere. The RGB without data is magenta, which must never show."""
    pixels = np.zeros((width // 2, width, 4), dtype=np.uint8)
    pixels[..., :3] = (255, 0, 255)
    pixels[rows, columns] = (*LAND, 255)
    return pixels


def _expected_tiles(share: np.ndarray, level: int, top: int) -> dict[int, set]:
    """The tiles of each level that hold data or lie within the fade of it."""
    full = share == 255
    near = ndimage.distance_transform_edt(~full) < tiles._OCEAN_FADE
    shown = (share > 0) | near
    rows, columns = share.shape[0] // TILE, share.shape[1] // TILE
    finest = shown.reshape(rows, TILE, columns, TILE).any(axis=(1, 3)).T
    expected = {}
    for z in range(level, top - 1, -1):
        span = 1 << (level - z)
        kept = finest.reshape(columns // span, span, rows // span, span).any(
            axis=(1, 3)
        )
        expected[z] = {(int(x), int(y)) for x, y in np.argwhere(kept)}
    return expected


def _stitch_sparse(root: Path, level: int, mode: str = "RGB") -> np.ndarray:
    """A whole level of a sparse pyramid, with the ocean (and full alpha) in
    place of the tiles that are not there."""
    fill = np.array((*OCEAN, 255)[: len(mode)], dtype=np.uint8)
    rows = []
    for y in range(1 << level):
        row = []
        for x in range(2 << level):
            path = root / str(level) / str(x) / f"{y}.webp"
            row.append(
                np.asarray(Image.open(path).convert(mode))
                if path.exists()
                else np.broadcast_to(fill, (TILE, TILE, len(mode)))
            )
        rows.append(np.concatenate(row, axis=1))
    return np.concatenate(rows, axis=0)


def _written(root: Path, level: int) -> set:
    return {
        (int(path.parent.name), int(path.stem))
        for path in (root / str(level)).glob("*/*.webp")
    }


def _presence(root: Path, columns: int, rows: int) -> set:
    bits = np.unpackbits(
        np.frombuffer(
            zlib.decompress((root / tiles.PRESENCE_FILE).read_bytes()), np.uint8
        )
    )[: columns * rows].reshape(rows, columns)
    return {(int(x), int(y)) for y, x in np.argwhere(bits)}


class TestOverOcean:
    """Pixels without data show the ocean, faded in from the nearest data."""

    REACH = 8

    def _part(self) -> np.ndarray:
        """Full data over the western columns of a tile and its margin."""
        side = TILE + 2 * self.REACH
        part = np.zeros((side, side, 4), dtype=np.uint8)
        part[..., :3] = (255, 0, 255)
        part[:, :12] = (*LAND, 255)
        return part

    def test_colour_fades_from_the_data_to_the_ocean(self):
        tile, shown = tiles._over_ocean(self._part(), OCEAN, self.REACH)
        assert shown
        # Inner column c is distance c + REACH - 11 from the last full column.
        for column in range(TILE):
            distance = column + self.REACH - 11
            weight = max(0.0, 1.0 - distance / self.REACH) if distance > 0 else 1.0
            expected = np.rint(np.asarray(OCEAN) + (np.asarray(LAND) - OCEAN) * weight)
            assert np.array_equal(tile[:, column], np.tile(expected, (TILE, 1)))

    def test_part_of_a_pixel_with_data_shows_its_colour_over_that_part(self):
        part = self._part()
        part[:, :12, 3] = 0
        part[5 + self.REACH, 5 + self.REACH] = (*LAND, 51)
        tile, shown = tiles._over_ocean(part, OCEAN, self.REACH)
        assert shown
        mixed = np.asarray(OCEAN) + (np.asarray(LAND) - OCEAN) * 0.2
        assert np.array_equal(tile[5, 5], np.rint(mixed))
        assert (tile[0, 0] == OCEAN).all()

    def test_matte_fades_with_the_colour_and_the_ocean_has_none(self):
        part = np.zeros((*self._part().shape[:2], 5), dtype=np.uint8)
        part[..., :4] = self._part()
        part[:, :12, 4] = 200
        part[5 + self.REACH, 5 + self.REACH] = (*LAND, 51, 100)
        tile, _ = tiles._over_ocean(part, OCEAN, self.REACH)
        assert tile.shape[-1] == 4
        np.testing.assert_array_equal(tile[:, : 12 - self.REACH, 3], 200)
        assert tile[0, 12 - self.REACH, 3] == round(200 * (1 - 1 / self.REACH))
        # Two pixels out: 3/4 of the faded matte, and a fifth of its own.
        assert tile[5, 5, 3] == 150 + (100 - 150) * 0.2
        assert (tile[:, 12:, 3] == 0).all()
        assert (tile[:, 12:, :3] == OCEAN).all()

    def test_tile_without_data_near_it_shows_only_the_ocean(self):
        # Data only in the margin, as far from the tile as the fade reaches.
        part = self._part()
        part[:, 1:] = 0
        tile, shown = tiles._over_ocean(part, OCEAN, self.REACH)
        assert not shown
        assert (tile == OCEAN).all()


class TestSparsePyramid:
    """A sparse pyramid writes only the tiles that show more than the ocean,
    and lists the tiles of its finest level in its presence file."""

    LEVEL = 5

    @staticmethod
    def _layer(width: int) -> tiles.Layer:
        """An island in the northern half, west of the middle."""
        land = _land(
            width, slice(width // 8, width // 5), slice(width // 3, width // 2)
        )
        return tiles.Layer(land, tiles.Placement())

    def _build(self, out: Path, **kwargs) -> tiles.PyramidStats:
        width = tiles.level_width(self.LEVEL)
        return tiles.PyramidBuilder(
            "t", [self._layer(width)], out, self.LEVEL, ocean=OCEAN, **kwargs
        ).build()

    def _expected(self) -> dict[int, set]:
        pixels = self._layer(tiles.level_width(self.LEVEL)).pixels
        assert isinstance(pixels, np.ndarray)
        return _expected_tiles(pixels[..., 3], self.LEVEL, 0)

    def _check(self, out: Path) -> None:
        for level, expected in self._expected().items():
            assert _written(out, level) == expected, level
        columns, rows = 2 << self.LEVEL, 1 << self.LEVEL
        assert _presence(out, columns, rows) == self._expected()[self.LEVEL]

    def test_tiles_without_data_are_not_written_at_any_level(self, tmp_path):
        stats = self._build(tmp_path / "out")
        self._check(tmp_path / "out")
        expected = self._expected()
        assert stats.tiles == [len(expected[z]) for z in range(self.LEVEL + 1)]
        # Most of the globe is ocean.
        assert len(expected[self.LEVEL]) < (2 << self.LEVEL) * (1 << self.LEVEL) // 4

    def test_block_build_writes_the_tiles_of_the_row_build(self, tmp_path, monkeypatch):
        self._build(tmp_path / "rows")
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        self._build(tmp_path / "blocks", block_levels=3, block_workers=2)
        self._check(tmp_path / "blocks")
        for level in range(self.LEVEL + 1):
            for x, y in self._expected()[level]:
                name = Path(str(level), str(x), f"{y}.webp")
                rows = np.asarray(Image.open(tmp_path / "rows" / name)).astype(int)
                blocks = np.asarray(Image.open(tmp_path / "blocks" / name)).astype(int)
                assert np.abs(rows - blocks).max() <= 2, name

    def test_coast_fades_to_the_ocean_and_coarse_tiles_average_it(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(tiles, "webp_kwargs", lambda lossless: {"lossless": True})
        out = tmp_path / "out"
        self._build(out)
        width = tiles.level_width(self.LEVEL)
        fine = _stitch_sparse(out, self.LEVEL).astype(int)
        # A row through the island, from its west coast out to sea.
        row = fine[(width // 8 + width // 5) // 2]
        coast = width // 3
        land, ocean = np.asarray(LAND), np.asarray(OCEAN)
        assert np.abs(row[coast + 2] - land).max() < 12
        assert np.abs(row[coast - 4] - (ocean + land) / 2).max() < 16
        assert np.abs(row[coast - 12] - ocean).max() < 12
        # No magenta from under the pixels without data.
        assert fine[..., 0].max() < 120 and fine[..., 2].max() < 120
        coarse = _stitch_sparse(out, 0).astype(int)
        mean = fine.reshape(TILE, 32, 2 * TILE, 32, 3).mean(axis=(1, 3))
        assert np.abs(coarse - mean).max() < 8

    def test_stopped_build_resumes_without_writing_tiles_again(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        out = tmp_path / "out"

        class Stop(Exception):
            pass

        stopped = tiles.PyramidBuilder(
            "t",
            [self._layer(tiles.level_width(self.LEVEL))],
            out,
            self.LEVEL,
            ocean=OCEAN,
            checkpoint="v1",
        )
        save = stopped._save

        def save_then_stop(next_row: int) -> None:
            save(next_row)
            if next_row == 1:
                raise Stop

        monkeypatch.setattr(stopped, "_save", save_then_stop)
        with pytest.raises(Stop):
            stopped.build()
        before = {
            (level, *at)
            for level in range(self.LEVEL + 1)
            for at in _written(out, level)
        }

        written = []
        put = tiles.PyramidBuilder._put

        def spy(builder, level, x, y, tile):
            written.append((level, x, y))
            return put(builder, level, x, y, tile)

        monkeypatch.setattr(tiles.PyramidBuilder, "_put", spy)
        stats = self._build(out, checkpoint="v1")
        expected = self._expected()
        assert not set(written) & before
        assert all((x, y) in expected[level] for level, x, y in written)
        assert stats.tiles == [len(expected[z]) for z in range(self.LEVEL + 1)]
        self._check(out)

        # A finished build picks up its save and finds nothing to write.
        written.clear()
        self._build(out, checkpoint="v1")
        assert written == []

    def test_deleted_tile_over_absent_ones_comes_back(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tiles, "MAX_BAND_LEVEL", 0)
        out = tmp_path / "out"
        self._build(out, checkpoint="v1")
        path = out / "0" / "0" / "0.webp"
        values = np.asarray(Image.open(path)).astype(int)
        path.unlink()
        self._build(out, checkpoint="v1")
        again = np.asarray(Image.open(path)).astype(int)
        assert np.abs(again - values).mean() < 2.5
        self._check(out)

    def test_water_alpha_rides_on_the_tiles_that_exist(self, tmp_path):
        width = tiles.level_width(self.LEVEL)
        # Water over the eastern part of the island.
        water = np.zeros((width // 2, width), dtype=np.uint8)
        water[:, width * 5 // 12 :] = 255
        out = tmp_path / "out"
        self._build(out, alpha=tiles.Layer(water, tiles.Placement()))
        self._check(out)
        island = _stitch_sparse(out, self.LEVEL, "RGBA")[140:200, 345:505]
        assert island[:, :70, 3].max() < 20
        assert island[:, 90:, 3].min() > 235
        assert np.abs(island[..., :3].astype(int) - LAND).max() < 12

    def test_matte_clears_the_water_alpha_under_it(self, tmp_path):
        width = tiles.level_width(self.LEVEL)
        pixels = np.zeros((width // 2, width, 5), dtype=np.uint8)
        pixels[..., :4] = self._layer(width).pixels
        # Ice over the island's northern half.
        pixels[: (width // 8 + width // 5) // 2, :, 4] = 255

        class Base:
            placement = tiles.Placement()

            def window(self, out_w, lat_edges, x0, x1):
                y0 = round((90 - lat_edges[0]) * (width // 2) / 180)
                rows = pixels[y0 : y0 + lat_edges.size - 1]
                return rows.take(np.arange(x0, x1), axis=1, mode="wrap")

        water = np.full((width // 2, width), 255, dtype=np.uint8)
        out = tmp_path / "out"
        tiles.PyramidBuilder(
            "t",
            [],
            out,
            self.LEVEL,
            alpha=tiles.Layer(water, tiles.Placement()),
            ocean=OCEAN,
            base=cast(tiles.Source, Base()),
        ).build()
        self._check(out)
        island = _stitch_sparse(out, self.LEVEL, "RGBA")
        assert island[135:160, 360:480, 3].max() < 20
        assert island[175:200, 360:480, 3].min() > 235
        assert np.abs(island[135:200, 360:480, :3].astype(int) - LAND).max() < 12

    def test_cap_leaves_out_its_corners(self, tmp_path):
        level = 3
        width = tiles.level_width(level)
        # Data north of 70°.
        land = _land(width, slice(0, width // 18), slice(0, width))
        out = tmp_path / "out"
        tiles.CapBuilder(
            "t", True, [tiles.Layer(land, tiles.Placement())], out, level, ocean=OCEAN
        ).build()
        side = 1 << (level - 1)
        corners = {(0, 0), (0, side - 1), (side - 1, 0), (side - 1, side - 1)}
        every = {(x, y) for x in range(side) for y in range(side)}
        assert _written(out, level) == every - corners
        assert _presence(out, side, side) == every - corners
        assert _written(out, 2) == {(0, 0), (0, 1), (1, 0), (1, 1)}
        assert _written(out, 1) == {(0, 0)}

    def test_processor_names_the_ocean_in_the_descriptor(self, tmp_path, monkeypatch):
        entry = TestProcessTiles._colour_entry(tmp_path, tiles_ocean=list(OCEAN))
        proc = TestProcessTiles._processor(monkeypatch, tmp_path, [entry])
        monkeypatch.setattr(
            tiles,
            "open_colour_grid",
            lambda grid, placement, dead: self._layer(4 * TILE),
        )
        proc.process_tiles()
        meta_path = tmp_path / "meta" / "naif-499" / "metadata.json"
        meta = json.loads(meta_path.read_text())
        assert meta["ocean"] == list(OCEAN)
        out = tmp_path / "tiles" / "naif-499"
        for root in (out, out / "north", out / "south"):
            assert (root / tiles.PRESENCE_FILE).exists()

        sparse = meta["version"]
        del entry["tiles_ocean"]
        pixels = self._layer(4 * TILE).pixels
        assert isinstance(pixels, np.ndarray)
        monkeypatch.setattr(
            tiles,
            "open_colour_grid",
            lambda grid, placement, dead: tiles.Layer(
                pixels[..., :3].copy(), placement
            ),
        )
        proc.process_tiles()
        meta = json.loads(meta_path.read_text())
        assert meta["version"] != sparse
        assert "ocean" not in meta
