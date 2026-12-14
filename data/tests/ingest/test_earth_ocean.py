from typing import Any, cast

import numpy as np
import pytest
import tifffile

from space_map_data.ingest.providers.textures import earth_ocean


def test_coarse_uniform_water_requires_every_native_pixel(tmp_path, monkeypatch):
    monkeypatch.setattr(earth_ocean, "_COARSE_STEP", 2)
    monkeypatch.setattr(earth_ocean, "_COARSE_TILE", 2)
    path = tmp_path / "bathymetry.tif"
    tifffile.imwrite(
        path,
        np.array(
            [
                [-100, -100, -10, -100],
                [-100, -100, -100, -100],
                [-99999, -100, -12, -15],
                [-100, -100, -14, 5],
            ],
            dtype=np.float32,
        ),
    )
    deep, uniform = earth_ocean._coarse_masks(path)
    np.testing.assert_array_equal(deep, [[True, True], [True, False]])
    np.testing.assert_array_equal(uniform, [[True, False], [False, False]])


def test_connected_ocean_crosses_the_antimeridian_without_filling_inland():
    deep = np.zeros((18, 36), dtype=bool)
    deep[9, :4] = True
    deep[8:10, -1] = True
    deep[8, 20:22] = True

    ocean = earth_ocean._connected_ocean(deep)

    assert ocean[9, :4].all()
    assert ocean[8:10, -1].all()
    assert not ocean[8, 20:22].any()


def test_quarterly_descriptor_supports_pyramid_export():
    from space_map_data.export.about_data import pyramid_block
    from space_map_data.ingest.providers.textures import build_earth, tiles

    alpha = tiles.Layer(np.zeros((8, 16), dtype=np.uint8), tiles.Placement())
    descriptor = build_earth._describe_sources(
        {
            "source": "https://example.test/imagery",
            "tile_size": 1024,
            "max_level": 9,
            "levels": [{"tiles": 1, "size_bytes": 100}],
            "cap_levels": [],
        },
        alpha,
        "https://example.test/water",
    )
    pyramid = pyramid_block(descriptor, 6371)
    assert pyramid["tiles"] == 1
    assert len(pyramid["sources"]) == 1
    assert pyramid["sources"][0]["role"] == "base"
    assert descriptor["processed_at"]


class _Water:
    def share(self, lon, lat):
        return np.zeros(lon.shape)


class _Nothing:
    def fill(self, *args):
        pass


class _NoIce:
    def sample(self, lon, lat):
        return np.zeros(lon.shape, dtype=np.float32)


class _Sea:
    """Water within reach of the sea and shallow enough to test its colour."""

    def water(self, lon, lat):
        return np.ones(lon.shape), np.ones(lon.shape, dtype=np.float32)


class _Uniform:
    def __init__(self, colour):
        self.colour = colour

    def fill(self, lon, lat, eligible, rgba):
        rgba[eligible] = (*self.colour, 255)


class _Deep:
    """Sea water too deep to show the seafloor."""

    def water(self, lon, lat):
        return np.ones(lon.shape), np.zeros(lon.shape, dtype=np.float32)


def _earth(sentinel=(), bathymetry=None, ice=None):
    from space_map_data.ingest.providers.textures import earth_quarterly

    return earth_quarterly.QuarterlyEarth(
        sentinel=cast(Any, sentinel),
        bathymetry=cast(Any, bathymetry),
        land=cast(Any, _Water()),
        antarctica=cast(Any, _Nothing()),
        ice=cast(Any, ice or (_NoIce(), _NoIce())),
    )


def _grid(lon_at, lat_at):
    def grid(top, bottom, left, right):
        columns = np.arange(left, right)
        rows = np.arange(top, bottom)
        return np.meshgrid(lon_at(columns), lat_at(rows))

    return grid


def test_quarterly_sea_ice_reaches_south_of_fifty_north():
    class Frozen:
        def sample(self, lon, lat):
            return np.ones(lon.shape, dtype=np.float32)

    class Inland:
        def water(self, lon, lat):
            return np.zeros(lon.shape), np.zeros(lon.shape, dtype=np.float32)

    earth = _earth(bathymetry=Inland(), ice=(Frozen(), Frozen()))
    lats = np.array([45.0, 20.0, -45.0, -60.0])
    rgba = earth._window(
        4, 1, _grid(lambda c: np.zeros(c.shape), lambda r: lats[r.clip(0, 3)])
    )[:, 0]

    np.testing.assert_array_equal(rgba[:, 3], [255, 0, 0, 255])
    np.testing.assert_array_equal(rgba[0, :3], [231, 243, 250])


class _HalfLit:
    """Turquoise west of 0°, deep-water blue east of it."""

    def fill(self, lon, lat, eligible, rgba):
        lit = np.array([40, 120, 120], dtype=np.uint8)
        dark = np.array([20, 28, 45], dtype=np.uint8)
        rgba[eligible, :3] = np.where((lon[eligible] < 0)[:, None], lit, dark)
        rgba[eligible, 3] = 255


def test_quarterly_keeps_only_water_lit_from_below_without_block_steps(
    monkeypatch,
):
    from space_map_data.ingest.providers.textures import earth_quarterly

    earth = _earth(sentinel=(_HalfLit(),), bathymetry=_Sea())
    grid = _grid(lambda c: (c - 299.5) * 0.001, lambda r: 10 - r * 0.001)
    blocks = earth._window(40, 600, grid)
    monkeypatch.setattr(earth_quarterly, "_SAMPLE", 1024)
    whole = earth._window(40, 600, grid)

    alpha = blocks[..., 3].astype(int)
    assert (alpha[:, :250] == 255).all()
    assert (alpha[:, 350:] == 0).all()
    assert (np.diff(alpha, axis=1) <= 0).all()
    # Pixels next to a block edge see the same neighbourhood as the rest.
    np.testing.assert_array_equal(blocks, whole)


def test_bank_cells_fade_out_of_the_sea_rule_without_steps(tmp_path, monkeypatch):
    ocean = np.zeros((18, 36), dtype=bool)
    ocean[9, 0] = True
    deep = np.zeros_like(ocean)
    deep[9, 0] = True
    monkeypatch.setattr(
        earth_ocean.Bathymetry, "_baseline", lambda self, cache: (ocean, deep)
    )
    monkeypatch.setattr(
        earth_ocean.Bathymetry,
        "_centres",
        lambda self, x, y: np.full(x.shape, -500, dtype=np.float32),
    )
    bathymetry = earth_ocean.Bathymetry(tmp_path, tmp_path / "masks.npy")
    # Ten-degree cells along -5°, from the deep cell east across the
    # antimeridian.
    lon = np.linspace(-175, -125, 501)
    reach, shallow = bathymetry.water(lon, np.full(lon.shape, -5.0))

    assert reach[0] == 1 and shallow[0] == 0
    # A cell next to the sea, its native depth too deep to show the floor.
    assert reach[lon == -165].item() == 1 and shallow[lon == -165].item() == 0
    assert reach[lon == -155].item() == 0
    assert reach[-1] == 0
    assert np.abs(np.diff(reach)).max() < 0.02
    west, _ = bathymetry.water(np.array([175.0]), np.array([-5.0]))
    assert west.item() == 1


def test_land_share_is_bilinear_across_the_antimeridian(tmp_path):
    water = np.full((4, 8), 255, dtype=np.uint8)
    water[1, 0] = 0
    path = tmp_path / "water-mask.tif"
    tifffile.imwrite(path, water)
    mask = earth_ocean.LandMask(path)
    # 45° pixels: the land pixel's centre, a quarter pixel east, and half a
    # pixel west across the antimeridian.
    lon = np.array([-157.5, -146.25, -180.0])
    np.testing.assert_allclose(mask.share(lon, np.full(3, 22.5)), [1, 0.75, 0.5])


@pytest.mark.parametrize(
    ("colour", "kept"),
    [
        ((205, 210, 214), True),  # sea ice
        ((20, 75, 72), True),  # reef lagoon
        ((110, 150, 140), True),  # sand under a metre of water
        ((50, 70, 67), False),  # Yellow Sea silt
        ((42, 56, 46), False),  # Río de la Plata
    ],
)
def test_quarterly_keeps_seafloor_lit_and_bright_water_only(colour, kept):
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Sea())
    grid = _grid(lambda c: c * 0.001, lambda r: 10 - r * 0.001)

    assert (earth._window(8, 8, grid)[..., 3] == (255 if kept else 0)).all()


class _Ice:
    def __init__(self, concentration):
        self.concentration = concentration

    def sample(self, lon, lat):
        return np.full(lon.shape, self.concentration, dtype=np.float32)


@pytest.mark.parametrize(
    ("colour", "concentration", "kept"),
    [
        ((205, 210, 214), 0.3, True),  # snow-covered ice
        ((80, 90, 110), 0.5, True),  # thin grey ice
        ((205, 210, 214), 0.0, False),  # nothing the ice grids see
        ((20, 30, 45), 0.5, False),  # open water among the floes
    ],
)
def test_ice_shows_over_deep_water_where_the_ice_grids_see_it(
    colour, concentration, kept
):
    ice = _Ice(concentration)
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Deep(), ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)
    alpha = earth._window(8, 8, grid)[..., 3].astype(int)

    expected = 255 if kept else round(255 * concentration)
    assert (np.abs(alpha - expected) <= 1).all()


def test_ice_shows_alone_where_sentinel_has_no_data():
    ice = _Ice(0.5)
    earth = _earth(bathymetry=_Deep(), ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)

    assert (earth._window(8, 8, grid)[..., 3] == round(255 * 0.5)).all()


def test_sea_ice_is_bilinear_between_cells():
    from pathlib import Path

    from space_map_data.ingest.providers.textures import earth_quarterly
    from space_map_data.ingest.providers.textures.earth_rasters import Raster

    grid = Raster(Path("ice.tif"), 4326, 0.0, 2.0, 1.0, 1.0, 2, 2)
    ice = earth_quarterly.IceField(grid, np.array([[0, 1], [0, 1]], dtype=np.float32))
    lon = np.array([0.5, 1.0, 1.25, 1.5])

    np.testing.assert_allclose(ice.sample(lon, np.full(4, 1.0)), [0, 0.5, 0.75, 1])


def test_antarctic_fill_hands_sentinel_to_lima_to_moa_smoothly(monkeypatch):
    from space_map_data.ingest.providers.textures import earth_quarterly

    lima, moa = object(), object()

    def samples(files, x, y, use, scale):
        value = 240.0 if files is lima else 200.0
        rgb = np.where(use[:, None], np.full(3, value), 0.0)
        return rgb, np.where(use, 255.0, 0.0)

    monkeypatch.setattr(earth_quarterly, "_polar_samples", samples)
    monkeypatch.setattr(earth_quarterly, "_S2_BLEND", (-80.0, -79.5))
    fill = earth_quarterly.AntarcticFill.__new__(earth_quarterly.AntarcticFill)
    fill.ring, fill.pole = cast(Any, lima), cast(Any, moa)
    lat = np.array([-79.0, -79.5, -79.75, -79.75, -80.5, -82.25, -82.5, -82.75])
    rgba = np.zeros((lat.size, 4), dtype=np.uint8)
    # Sentinel-2 covers all but the fourth point, as in a quarter without
    # data there.
    rgba[:3] = (250, 250, 250, 255)
    fill.fill(np.zeros(lat.size), lat, rgba)

    np.testing.assert_array_equal(rgba[:, 0], [250, 250, 245, 240, 240, 240, 220, 200])
    assert (rgba[:, 3] == 255).all()
