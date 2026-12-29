import math

import numpy as np
import pytest
import rasterio
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

from space_map_data.ingest.providers.textures.tiles import Cap
from space_map_data.launch_imagery.aerial import warped
from space_map_data.launch_imagery.cap import CapBox, NorthCap, SouthCap
from space_map_data.launch_imagery.grid import DEGREE_M, Box

ANDOYA = (15.8, 69.2)


def _box(north: bool) -> CapBox:
    lon, lat = ANDOYA
    cap = NorthCap if north else SouthCap
    return cap.around([(lon, lat if north else -lat)], 25000, 10)


@pytest.mark.parametrize("north", [True, False])
class TestCapBox:
    def test_is_on_the_grid_that_the_pyramid_draws_its_caps_on(self, north):
        box = _box(north)
        cap = Cap(north, box.level)
        window = (box.y0, box.y1, box.x0, box.x1, 500)
        x, y = cap.plane(*window)
        lon = np.degrees(np.arctan2(y[:, None], x[None]))
        lat = cap.latitudes(*window)
        east, up = transform(
            "EPSG:4326", box.crs, (lon if north else -lon).ravel(), lat.ravel()
        )
        columns, rows = ~box.transform @ (np.array(east), np.array(up))
        wanted = np.arange(0, box.shape[1], 500) + 0.5
        assert np.allclose(columns.reshape(lat.shape), wanted[None], atol=1e-3)
        wanted = np.arange(0, box.shape[0], 500) + 0.5
        assert np.allclose(rows.reshape(lat.shape), wanted[:, None], atol=1e-3)

    def test_is_whole_tiles_around_its_places(self, north):
        box, (lon, lat) = _box(north), ANDOYA
        away = box.km_from(lon, lat if north else -lat)
        assert away.min() < 0.02
        edge = [away[0], away[-1], away[:, 0], away[:, -1]]
        assert min(side.min() for side in edge) > 25
        assert box.x0 % 1024 == box.y0 % 1024 == 0
        assert box.whole

    def test_keeps_its_cap_at_other_levels(self, north):
        box = _box(north)
        fine = box.at(11)
        assert fine.chart == box.chart == ("north" if north else "south")
        assert np.allclose(fine.edges, box.edges)
        assert fine.metres == pytest.approx(box.metres / 2)
        assert 9.5 < fine.metres < 10

    def test_places_are_those_of_its_projection(self, north):
        box, (lon, lat) = _box(north), ANDOYA
        lat = lat if north else -lat
        places = box.place(np.array(lon), np.array(lat))
        there = transform("EPSG:4326", box.crs, [lon], [lat])
        assert np.allclose(places, np.ravel(there), atol=0.01)
        assert np.allclose(box.lonlat(*places), (lon, lat))
        x, y = box.pixels(*places)
        assert np.allclose(box.spots(x, y), places)
        around = box.over(12, *(float(at) + off for off in (-9, 9) for at in places))
        assert around.chart == box.chart and max(around.shape) <= 5

    def test_east_and_north_are_turned_by_the_longitude(self, north):
        box = _box(north)
        left, bottom, right, top = box.bounds
        middle = np.array([(left + right) / 2, (bottom + top) / 2])
        lon, lat = box.lonlat(*middle)
        shrink = math.cos(math.radians(lat))
        # 100 m east, then 100 m north.
        ways = np.array([(100.0, 0.0), (0.0, 100.0)])
        there = np.stack(
            box.place(
                lon + ways[:, 0] / DEGREE_M / shrink, lat + ways[:, 1] / DEGREE_M
            ),
            -1,
        )
        moved = (there - middle) * box.unit
        assert np.allclose(box.to_chart(ways), moved, atol=0.01)
        assert np.allclose(box.to_ground(moved), ways, atol=0.01)
        assert np.allclose(box.cells(ways), moved / box.metres * (1, -1), atol=0.01)


def test_a_degree_of_latitude_is_as_long_as_on_the_map():
    lon, lat = ANDOYA
    box = _box(north=True)
    here = np.unravel_index(box.km_from(lon, lat).argmin(), box.shape)
    assert box.km_from(lon, lat + 0.1)[here] == pytest.approx(11.13, abs=0.05)


def test_is_not_whole_past_the_last_meridian():
    assert NorthCap.around([(16.0, 60.1)], 25000, 10).whole
    assert not NorthCap.around([(180.0, 70.0)], 25000, 10).whole
    assert not Box.of_tiles(10, 2046, 170, 2049, 176).whole


def test_reads_a_photo_in_utm_where_it_belongs():
    """One bright pixel of a photo lands at its own place on the cap."""
    (east,), (up,) = transform("EPSG:4326", "EPSG:32633", [ANDOYA[0]], [ANDOYA[1]])
    values = np.zeros((1, 400, 400), np.int16)
    values[0, 200, 200] = 10000
    profile = {
        "driver": "GTiff",
        "width": 400,
        "height": 400,
        "count": 1,
        "dtype": "int16",
        "crs": "EPSG:32633",
        "transform": from_origin(east - 2005, up + 2005, 10, 10),
    }
    box = _box(north=True).at(11)
    with MemoryFile() as memory:
        with memory.open(**profile) as file:
            file.write(values)
        with (
            rasterio.open(memory.name) as source,
            warped(source, box, Resampling.cubic, False) as view,
        ):
            seen = view.read(1)
    brightest = np.unravel_index(seen.argmax(), seen.shape)
    nearest = np.unravel_index(box.km_from(*ANDOYA).argmin(), box.shape)
    assert np.abs(np.subtract(brightest, nearest)).max() <= 1
