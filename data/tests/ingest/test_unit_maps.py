"""Tests for the geologic maps drawn from the package of their publication."""

import io
import zipfile

import numpy as np
import pytest
import shapefile
from PIL import Image

from space_map_data.ingest.providers.textures import config, unit_maps
from space_map_data.ingest.providers.textures.unit_maps import draw_units, open_units

RED, BLUE = (255, 0, 0), (0, 0, 255)
UNITS = {
    "member": "gis/units.shp",
    "column": "Unit",
    "colours": {"a": "#ff0000", "b": "#0000ff"},
}


def _box(west: float, south: float, east: float, north: float) -> list:
    return [[west, south], [west, north], [east, north], [east, south], [west, south]]


def _shapes(*polygons: tuple[str, list]) -> dict[str, io.BytesIO]:
    parts = {part: io.BytesIO() for part in ("shp", "shx", "dbf")}
    writer = shapefile.Writer(
        **parts,  # ty: ignore[invalid-argument-type]  # its stubs want more than a buffer
        shapeType=shapefile.POLYGON,
    )
    writer.field("Unit", "C", 8)  # ty: ignore[invalid-argument-type]  # wrapped untyped
    for unit, rings in polygons:
        writer.poly(rings)
        writer.record(unit)
    writer.close()
    return parts


def _draw(*polygons: tuple[str, list], **units: object) -> np.ndarray:
    parts = _shapes(*polygons)
    shapes = shapefile.Reader(shp=parts["shp"], shx=parts["shx"], dbf=parts["dbf"])
    return np.asarray(draw_units(shapes, UNITS | units, width=360))


class TestDrawUnits:
    def test_puts_a_unit_at_its_place_and_keeps_its_hole(self):
        hole = _box(-100, 20, -80, 40)[::-1]
        out = _draw(("a", [_box(-120, 0, -60, 60), hole]))
        assert out.shape == (180, 360, 3)
        assert tuple(out[80, 65]) == RED
        for row, column in ((60, 90), (100, 90), (80, 200)):
            assert tuple(out[row, column]) == config.NO_DATA_RGB

    def test_bounds_are_in_the_units_of_the_file(self):
        out = _draw(("a", [_box(0, 0, 500, 250)]), bounds=[-1000, -500, 1000, 500])
        assert tuple(out[60, 200]) == RED
        assert tuple(out[60, 300]) == config.NO_DATA_RGB

    def test_closes_a_thin_gap_and_no_wide_one(self, monkeypatch):
        monkeypatch.setattr(unit_maps, "_SEAM_DEG", 4)
        out = _draw(
            ("a", [_box(-179, -89.5, -1, 89.5)]), ("b", [_box(1, -89.5, 179, 89.5)])
        )
        assert set(map(tuple, out.reshape(-1, 3))) == {RED, BLUE}
        assert tuple(out[0, 179]) == RED and tuple(out[179, 180]) == BLUE
        assert tuple(out[90, 0]) == RED and tuple(out[90, 359]) == BLUE
        wide = _draw(("a", [_box(-180, -90, -5, 90)]), ("b", [_box(5, -90, 180, 90)]))
        assert tuple(wide[90, 180]) == config.NO_DATA_RGB

    def test_closes_a_thin_gap_along_a_parallel(self, monkeypatch):
        monkeypatch.setattr(unit_maps, "_SEAM_DEG", 4)
        half = _box(-180, 1, 180, 90), _box(-180, -90, 180, -1)
        out = _draw(("a", [half[0]]), ("b", [half[1]]))
        assert tuple(out[89, 100]) == RED and tuple(out[90, 100]) == BLUE
        wide = _draw(("a", [half[0]]), ("b", [_box(-180, -90, 180, -9)]))
        assert tuple(wide[92, 100]) == config.NO_DATA_RGB

    def test_a_shape_with_no_points_is_left_out(self):
        parts = {part: io.BytesIO() for part in ("shp", "shx", "dbf")}
        writer = shapefile.Writer(
            **parts,  # ty: ignore[invalid-argument-type]  # its stubs want more than a buffer
            shapeType=shapefile.POLYGON,
        )
        writer.field("Unit", "C", 8)  # ty: ignore[invalid-argument-type]  # wrapped untyped
        writer.null()
        writer.record("a")
        writer.close()
        shapes = shapefile.Reader(shp=parts["shp"], shx=parts["shx"], dbf=parts["dbf"])
        out = np.asarray(draw_units(shapes, UNITS, width=360))
        assert (out == config.NO_DATA_RGB).all()

    def test_refuses_a_unit_with_no_colour(self):
        with pytest.raises(ValueError, match="'c' has no colour"):
            _draw(("c", [_box(0, 0, 10, 10)]))


class TestOpenUnits:
    def test_reads_a_shapefile_or_a_picture_from_the_package(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(unit_maps, "_WIDTH", 64)
        monkeypatch.setattr(draw_units, "__defaults__", (64,))
        picture = io.BytesIO()
        Image.new("P", (128, 64), 1).save(picture, "tiff")
        with zipfile.ZipFile(tmp_path / "map.zip", "w") as package:
            for part, data in _shapes(("a", [_box(-180, -90, 180, 90)])).items():
                package.writestr(f"gis/units.{part}", data.getvalue())
            package.writestr("map.tif", picture.getvalue())
        drawn = open_units(tmp_path / "map.zip", UNITS)
        assert drawn.size == (64, 32) and drawn.getpixel((9, 9)) == RED
        image = open_units(tmp_path / "map.zip", {"member": "map.tif"})
        assert image.size == (64, 32) and image.mode == "RGB"
