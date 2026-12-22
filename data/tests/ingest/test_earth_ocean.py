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


def test_pits_in_a_bank_rise_to_the_visible_depth(monkeypatch):
    monkeypatch.setattr(earth_ocean, "_COARSE_STEP", 2)
    values = np.full((10, 10), -5, dtype=np.float32)
    # A pit in the bank, a channel to a deep coarse cell (centred on 7, 7),
    # and a pit crossing the tile's edge.
    values[2:4, 1:3] = -300
    values[6:8, 4:8] = -200
    values[0, 6] = -90
    deep = np.zeros((5, 5), dtype=bool)
    deep[3, 3] = True

    filled = earth_ocean._fill_pits(values.copy(), deep)

    assert (filled[2:4, 1:3] == -40).all()
    np.testing.assert_array_equal(filled[6:8, 4:8], -200)
    assert filled[0, 6] == -90
    assert (filled[values == -5] == -5).all()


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


class _Painted:
    """A fake mosaic: ``paint`` fills ``rgba``, and its colours show as they
    are."""

    def fill(self, lon, lat, eligible, rgba, debanded=None, land=None):
        before = rgba[:, 3] > 0
        self.paint(lon, lat, eligible, rgba)
        if debanded is not None:
            new = (rgba[:, 3] > 0) & ~before
            debanded[new] = rgba[new, :3]

    def paint(self, lon, lat, eligible, rgba):
        raise NotImplementedError


class _NoIce:
    def sample(self, lon, lat, sea):
        return (
            np.zeros(lon.shape, dtype=np.float32),
            np.ones(lon.shape),
            np.zeros(lon.shape),
        )


class _Sea:
    """Water within reach of the sea and shallow enough to test its colour."""

    def water(self, lon, lat):
        return np.ones(lon.shape), np.ones(lon.shape, dtype=np.float32)


class _Uniform(_Painted):
    def __init__(self, colour):
        self.colour = colour

    def paint(self, lon, lat, eligible, rgba):
        rgba[eligible] = (*self.colour, 255)


class _Deep:
    """Sea water too deep to show the seafloor."""

    def water(self, lon, lat):
        return np.ones(lon.shape), np.zeros(lon.shape, dtype=np.float32)


def _earth(sentinel=(), bathymetry=None, ice=None, land=None):
    from space_map_data.ingest.providers.textures import earth_quarterly

    return earth_quarterly.QuarterlyEarth(
        sentinel=cast(Any, sentinel),
        bathymetry=cast(Any, bathymetry),
        land=cast(Any, land or _Water()),
        antarctica=cast(Any, _Nothing()),
        arctic=cast(Any, _Nothing()),
        ice=cast(Any, ice or (_NoIce(), _NoIce())),
    )


def _grid(lon_at, lat_at):
    def grid(top, bottom, left, right, step=1):
        columns = np.arange(left, right, step)
        rows = np.arange(top, bottom, step)
        return np.meshgrid(lon_at(columns), lat_at(rows))

    return grid


def test_quarterly_sea_ice_reaches_south_of_fifty_north():
    class Frozen:
        def sample(self, lon, lat, sea):
            return (
                np.ones(lon.shape, dtype=np.float32),
                np.zeros(lon.shape),
                np.ones(lon.shape),
            )

    class Inland:
        def water(self, lon, lat):
            return np.zeros(lon.shape), np.zeros(lon.shape, dtype=np.float32)

    earth = _earth(bathymetry=Inland(), ice=(Frozen(), Frozen()))
    lats = np.array([45.0, 20.0, -45.0, -60.0])
    rgba = earth._window(
        4, 1, _grid(lambda c: c * 0.001, lambda r: lats[r.clip(0, 3)]), (0, 0)
    )[:, 0]

    np.testing.assert_array_equal(rgba[:, 3], [255, 0, 0, 255])
    np.testing.assert_array_equal(rgba[0, :3], [231, 243, 250])


class _HalfLit(_Painted):
    """Turquoise west of 0°, deep-water blue east of it."""

    def paint(self, lon, lat, eligible, rgba):
        lit = np.array([40, 120, 120], dtype=np.uint8)
        dark = np.array([16, 24, 40], dtype=np.uint8)
        rgba[eligible, :3] = np.where((lon[eligible] < 0)[:, None], lit, dark)
        rgba[eligible, 3] = 255


def test_quarterly_keeps_seafloor_colour_without_block_steps(
    monkeypatch,
):
    from space_map_data.ingest.providers.textures import earth_quarterly

    earth = _earth(sentinel=(_HalfLit(),), bathymetry=_Sea())
    grid = _grid(lambda c: (c - 299.5) * 0.001, lambda r: 10 - r * 0.001)
    blocks = earth._window(40, 600, grid, (0, 0))
    monkeypatch.setattr(earth_quarterly, "_SAMPLE", 1024)
    whole = earth._window(40, 600, grid, (0, 0))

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


def test_polar_water_joined_to_the_ocean_takes_the_sea_rule(tmp_path, monkeypatch):
    from PIL import Image

    # One ten-degree ocean cell at 80-90°N, west of the antimeridian.
    ocean = np.zeros((18, 36), dtype=bool)
    ocean[0, 0] = True
    monkeypatch.setattr(
        earth_ocean.Bathymetry, "_baseline", lambda self, cache: (ocean, ocean)
    )
    monkeypatch.setattr(
        earth_ocean.Bathymetry,
        "_centres",
        lambda self, x, y: np.full(x.shape, -500, dtype=np.float32),
    )
    # One-degree water: a channel along 82.5°N from that cell east to
    # 130°W, and from the antimeridian west to 150°E; a lake beside it; the
    # same channel and lake along 50.5°N.
    water = np.zeros((180, 360), dtype=np.uint8)
    for row in (7, 39):
        water[row, :50] = 255
        water[row, 330:] = 255
        water[row, 60:70] = 255
    path = tmp_path / "water-mask.png"
    Image.fromarray(water).save(path)
    bathymetry = earth_ocean.Bathymetry(tmp_path, tmp_path / "masks.npy", path)
    plain = earth_ocean.Bathymetry(tmp_path, tmp_path / "masks.npy")
    # The channel far from the ocean cell, across the antimeridian, the
    # lake, and the channel further south.
    lon = np.array([-140.5, 155.5, -115.5, -140.5])
    lat = np.array([82.5, 82.5, 82.5, 50.5])
    reach, shallow = bathymetry.water(lon, lat)

    np.testing.assert_allclose(reach, [1, 1, 0, 0])
    np.testing.assert_array_equal(shallow, 0)
    np.testing.assert_array_equal(plain.water(lon, lat)[0], 0)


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
        ((110, 150, 140), True),  # sand under a metre of water
        ((29, 98, 121), True),  # Great Bahama Bank
        ((20, 75, 72), True),  # reef lagoon
        ((29, 64, 63), True),  # Persian Gulf seagrass
        ((14, 58, 62), True),  # dim seagrass on the Great Bahama Bank's edge
        ((46, 83, 92), True),  # Torres Strait seafloor
        ((85, 86, 69), True),  # Río de la Plata
        ((111, 100, 85), True),  # Amazon plume
        ((73, 95, 85), True),  # Jiangsu silt plume
        ((88, 98, 84), True),  # Jiangsu, pale turbid water
        ((16, 26, 38), False),  # as dark as the open ocean
        ((28, 40, 53), False),  # dull mid-tone water
        ((46, 60, 59), False),  # Bohai Sea: mid-tone shelf
        ((33, 45, 40), False),  # North Sea: mid-tone shelf
        ((25, 47, 53), False),  # North Sea: dim shelf, nearly as green as seagrass
        ((42, 56, 46), False),  # the Plata plume's faint edge
        ((71, 79, 86), False),  # sun glint
        ((86, 87, 91), False),  # grey haze
        ((80, 89, 85), False),  # green-grey haze
        ((79, 81, 80), False),  # grey shelf haze
    ],
)
def test_quarterly_keeps_only_strong_shallow_water_colour(colour, kept):
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Sea())
    grid = _grid(lambda c: c * 0.001, lambda r: 10 - r * 0.001)

    assert (earth._window(8, 8, grid, (0, 0))[..., 3] == (255 if kept else 0)).all()


@pytest.mark.parametrize("ocean", [(0, 0, 0), (255, 255, 255)])
@pytest.mark.parametrize(
    ("colour", "kept"),
    [((40, 95, 100), True), ((40, 76, 100), False), ((20, 70, 120), True)],
)
def test_the_painted_ocean_does_not_change_which_shallow_water_shows(
    ocean, colour, kept, monkeypatch
):
    from space_map_data.ingest.providers.textures import earth_quarterly

    monkeypatch.setattr(earth_quarterly, "OCEAN", ocean)
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Sea())
    grid = _grid(lambda c: c * 0.001, lambda r: 10 - r * 0.001)

    assert (earth._window(8, 8, grid, (0, 0))[..., 3] == (255 if kept else 0)).all()


class _West(_Painted):
    """Turquoise west of 0°, and no data east of it."""

    def paint(self, lon, lat, eligible, rgba):
        rgba[eligible & (lon < 0)] = (40, 120, 120, 255)


def test_sentinel_fades_out_over_water_toward_its_coverage_edge():
    earth = _earth(sentinel=(_West(),), bathymetry=_Sea())
    # 0.001° columns, about 111 m, from 18 km west of the edge to 4 km east.
    grid = _grid(lambda c: (c - 160) * 0.001, lambda r: r * 0.001)
    alpha = earth._window(8, 200, grid, (0, 0))[0, :, 3].astype(int)
    lon = (np.arange(200) - 160) * 0.001

    assert (alpha[lon < -0.08] == 255).all()
    assert (alpha[lon >= 0] == 0).all()
    assert (np.diff(alpha) <= 0).all()
    # Halfway across the 8 km fade.
    assert abs(alpha[np.argmin(np.abs(lon + 0.036))] - 128) < 26


# Columns about 39 m wide, as at the pyramid's finest level.
_PIXEL = 0.00035


class _Speckled(_Painted):
    """Turquoise in one column in 24: the coarse grid sees gaps two of its
    cells wide, as in a mosaic speckled by cloud masking."""

    def paint(self, lon, lat, eligible, rgba):
        column = np.rint(lon / _PIXEL)
        rgba[eligible & (column % 24 == 0)] = (40, 120, 120, 255)


def test_speckled_coverage_does_not_fade():
    earth = _earth(sentinel=(_Speckled(),), bathymetry=_Sea())
    grid = _grid(lambda c: c * _PIXEL, lambda r: r * _PIXEL)
    alpha = earth._window(8, 96, grid, (0, 0))[..., 3]

    assert (alpha[:, ::24] == 255).all()


class _Ice:
    def __init__(self, concentration, lone=0.0, seen=0.0):
        self.concentration = concentration
        self.lone = lone
        self.seen = seen

    def sample(self, lon, lat, sea):
        return tuple(
            np.full(lon.shape, value, dtype=np.float32)
            for value in (self.concentration, self.lone, self.seen)
        )


@pytest.mark.parametrize(
    ("colour", "concentration", "kept"),
    [
        ((205, 210, 214), 0.1, True),  # snow-covered ice
        ((80, 90, 110), 0.15, True),  # thin grey ice
        ((205, 210, 214), 0.0, False),  # nothing the ice grids see
        ((20, 30, 45), 0.1, False),  # open water among the floes
    ],
)
def test_ice_shows_over_deep_water_where_the_ice_grids_see_it(
    colour, concentration, kept
):
    ice = _Ice(concentration)
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Deep(), ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)
    alpha = earth._window(8, 8, grid, (0, 0))[..., 3].astype(int)

    expected = 255 if kept else round(255 * concentration)
    assert (np.abs(alpha - expected) <= 1).all()


@pytest.mark.parametrize(
    ("colour", "lone", "alpha"),
    [
        ((20, 30, 45), 1.0, 0),  # open water under coastal ice cells
        ((20, 30, 45), 0.0, 128),  # open water among offshore floes
        ((80, 90, 110), 1.0, 0),  # mud along a coast, grey as thin ice
        ((80, 90, 110), 0.0, 128),  # thin grey ice in the pack: painted
        ((205, 210, 214), 1.0, 255),  # fast ice along a coast
    ],
)
def test_lone_ice_gives_way_where_sentinel_sees_it_less_than_bright(
    colour, lone, alpha
):
    ice = _Ice(0.5, lone)
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=_Deep(), ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)

    assert (np.abs(earth._window(8, 8, grid, (0, 0))[..., 3] - alpha) <= 1).all()


def test_ice_shows_alone_where_sentinel_has_no_data():
    ice = _Ice(0.5, lone=1.0)
    earth = _earth(bathymetry=_Deep(), ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)

    assert (earth._window(8, 8, grid, (0, 0))[..., 3] == round(255 * 0.5)).all()


class _Lake:
    """Inland water, out of the sea's reach."""

    def water(self, lon, lat):
        return np.zeros(lon.shape), np.zeros(lon.shape, dtype=np.float32)


@pytest.mark.parametrize(
    ("colour", "concentration", "lone", "bathymetry", "alpha", "matte"),
    [
        ((205, 210, 214), 0.1, 0.0, _Deep(), 255, 255),  # snow-covered sea ice
        ((80, 90, 110), 0.15, 0.0, _Deep(), 255, 255),  # thin grey ice
        ((20, 30, 45), 0.5, 0.0, _Deep(), 128, 255),  # pack: only painted ice
        ((80, 90, 110), 0.5, 1.0, _Deep(), 0, 0),  # mud along a coast
        ((40, 120, 120), 0.0, 0.0, _Sea(), 255, 0),  # turquoise shallows
        ((220, 225, 230), 0.0, 0.0, _Lake(), 255, 255),  # snow on a frozen lake
        ((20, 30, 45), 0.0, 0.0, _Lake(), 255, 0),  # open lake
    ],
)
def test_matte_is_the_share_of_the_colour_that_shows_ice(
    colour, concentration, lone, bathymetry, alpha, matte
):
    ice = _Ice(concentration, lone)
    earth = _earth(sentinel=(_Uniform(colour),), bathymetry=bathymetry, ice=(ice, ice))
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)
    out = earth._window(8, 8, grid, (0, 0)).astype(int)

    assert (np.abs(out[..., 3] - alpha) <= 1).all()
    if alpha:
        assert (np.abs(out[..., 4] - matte) <= 1).all()


def test_sea_ice_is_bilinear_between_cells():
    from pathlib import Path

    from space_map_data.ingest.providers.textures import earth_quarterly
    from space_map_data.ingest.providers.textures.earth_rasters import Raster

    grid = Raster(Path("ice.tif"), 4326, 0.0, 2.0, 1.0, 1.0, 2, 2)
    cells = np.array([[0, 1], [0, 1]], dtype=np.float32)
    ice = earth_quarterly.IceField(grid, cells, 1 - cells, cells / 2, 0 * cells)
    lon = np.array([0.5, 1.0, 1.25, 1.5])
    concentration, lone, seen = ice.sample(lon, np.full(4, 1.0), np.ones(4))

    np.testing.assert_allclose(concentration, [0, 0.5, 0.75, 1])
    np.testing.assert_allclose(lone, [1, 0.5, 0.25, 0])
    np.testing.assert_allclose(seen, [0, 0.25, 0.375, 0.5])


def _bremen(folder, pixels, epsg, days=("15",)):
    """Days of January 2026 of Bremen sea ice, 3125 m cells far from the
    pole: one grid of ``pixels`` for each, or one per day if it is a list."""
    folder.mkdir()
    keys = (1, 1, 0, 2) + (1024, 0, 1, 1) + (3072, 0, 1, epsg)
    grids = pixels if isinstance(pixels, list) else [pixels] * len(days)
    for day, grid in zip(days, grids, strict=True):
        tifffile.imwrite(
            folder / f"asi-AMSR2-s3125-202601{day}-v5.4.tif",
            np.asarray(grid, dtype=np.uint8),
            extratags=[
                (33550, "d", 3, (3125.0, 3125.0, 0.0), True),
                (33922, "d", 6, (0.0, 0.0, 0.0, 1e6, 1e6, 0.0), True),
                (34735, "H", len(keys), keys, True),
            ],
        )
    return folder


@pytest.mark.parametrize(("epsg", "filled"), [(3031, 32), (3413, 2)])
def test_land_cells_take_the_sea_ice_lakes_only_near_the_sea(tmp_path, epsg, filled):
    from pyproj import Transformer

    from space_map_data.ingest.providers.textures import earth_quarterly

    # Ten sea columns of 80 % ice, then land, which the grids mark 120.
    pixels = np.full((3, 50), 120)
    pixels[:, :10] = 80
    folder = _bremen(tmp_path / "ice", pixels, epsg)
    ice = earth_quarterly.IceField.from_quarter(folder, "2026-Q1")

    np.testing.assert_allclose(ice.concentration[1], 0.8)
    # Cell centres of the middle row, one inside the fill and one past it.
    x = 1e6 + (np.array([10 + filled, 11 + filled]) - 0.5) * 3125
    lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform(
        x, np.full(2, 1e6 - 1.5 * 3125)
    )
    lake = ice.sample(lon, lat, np.zeros(2))
    sea = ice.sample(lon, lat, np.ones(2))
    np.testing.assert_allclose(lake[0], [0.8, 0], atol=1e-6)
    np.testing.assert_allclose(sea[0], [0.8, 0.8], atol=1e-6)
    # Sentinel-2 can deny ice no grid saw.
    assert sea[1][1] == 1


def test_coastal_ice_with_open_water_offshore_is_lone(tmp_path):
    from space_map_data.ingest.providers.textures import earth_quarterly

    pixels = np.full((5, 40), 120)
    pixels[:, :20] = 0
    pixels[:, 18:20] = 80
    lone = earth_quarterly.IceField.from_quarter(
        _bremen(tmp_path / "lone", pixels, 3031), "2026-Q1"
    ).lone
    pixels[:, :18] = 80
    backed = earth_quarterly.IceField.from_quarter(
        _bremen(tmp_path / "backed", pixels, 3031), "2026-Q1"
    ).lone

    assert (lone[:, 18:20] == 1).all()
    assert (backed[:, 18:20] == 0).all()


@pytest.mark.parametrize(("offshore", "seen"), [(1, 1.0), (0, 0.0)])
def test_seen_is_where_grids_saw_sea_ice_come_and_go_backed_offshore(
    tmp_path, offshore, seen
):
    from space_map_data.ingest.providers.textures import earth_quarterly

    # Four grids: the sea has ice in ``offshore`` of them; coastal cells
    # beside open water show ice in one.
    open_sea = np.full((5, 40), 120)
    open_sea[:, :20] = 0
    iced = open_sea.copy()
    iced[:, : offshore * 18] = 80
    iced[:, 18:20] = 80
    folder = _bremen(
        tmp_path / "ice",
        [iced, open_sea, open_sea, open_sea],
        3031,
        days=("03", "06", "09", "12"),
    )
    field = earth_quarterly.IceField.from_quarter(folder, "2026-Q1")

    np.testing.assert_allclose(field.seen[2, :20], seen, atol=1e-6)


def test_offshore_ice_backs_the_coast_round_and_without_steps(tmp_path):
    from space_map_data.ingest.providers.textures import earth_quarterly

    # One offshore cell of ice in open sea, land far to the east.
    pixels = np.zeros((61, 80))
    pixels[:, 70:] = 120
    pixels[30, 30] = 80
    lone = earth_quarterly.IceField.from_quarter(
        _bremen(tmp_path / "ice", pixels, 3031), "2026-Q1"
    ).lone
    rows, columns = np.indices(lone.shape)
    distance = np.hypot(rows - 30, columns - 30)
    faded = earth_quarterly._smoothstep(distance, earth_quarterly._ICE_BACKING_CELLS)

    np.testing.assert_allclose(lone[:, :70], faded[:, :70], atol=1e-5)


@pytest.mark.parametrize(
    ("colour", "lone", "land", "alpha"),
    [
        ((205, 210, 214), 0.0, 0.0, 153),  # S2 floes in the pack: painted
        ((20, 30, 45), 0.0, 0.0, 153),  # S2 leads in the pack: painted
        ((205, 210, 214), 1.0, 0.0, 255),  # coastal ice cells: S2 decides
        ((150, 150, 150), 0.0, 1.0, 255),  # an ice shelf on land
    ],
)
def test_pack_ice_over_sea_shows_only_painted_ice(colour, lone, land, alpha):
    class Land:
        def share(self, lon, lat):
            return np.full(lon.shape, land)

    # Cells backed offshore saw ice in every grid; coastal ones, in none.
    ice = _Ice(0.6, lone, seen=1 - lone)
    earth = _earth(
        sentinel=(_Uniform(colour),),
        bathymetry=_Deep(),
        ice=(ice, ice),
        land=Land(),
    )
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)
    out = earth._window(8, 8, grid, (0, 0)).astype(int)

    assert (np.abs(out[..., 3] - alpha) <= 1).all()
    if alpha == 153:
        assert (np.abs(out[..., :3] - [231, 243, 250]) <= 1).all()
        assert (out[..., 4] == 255).all()


def test_pack_ice_fades_in_with_the_reach_of_the_sea():
    class Reaching:
        """Deep sea whose reach fades in eastward."""

        def water(self, lon, lat):
            return (lon / 0.05).clip(0, 1), np.zeros(lon.shape, dtype=np.float32)

    ice = _Ice(0.6, seen=1.0)
    earth = _earth(
        sentinel=(_Uniform((205, 210, 214)),), bathymetry=Reaching(), ice=(ice, ice)
    )
    grid = _grid(lambda c: (c - 20) * 0.001, lambda r: 70 - r * 0.001)
    alpha = earth._window(8, 96, grid, (0, 0))[..., 3].astype(int)

    assert (alpha[:, :20] == 255).all()
    assert (np.abs(alpha[:, 75:] - 153) <= 1).all()
    assert np.abs(np.diff(alpha, axis=1)).max() <= 8


@pytest.mark.parametrize(("seen", "alpha"), [(0.0, 255), (1.0, 13)])
def test_bright_sentinel_over_sea_gives_way_where_ice_came_and_went(seen, alpha):
    ice = _Ice(0.05, seen=seen)
    earth = _earth(
        sentinel=(_Uniform((205, 210, 214)),), bathymetry=_Deep(), ice=(ice, ice)
    )
    grid = _grid(lambda c: c * 0.001, lambda r: 70 - r * 0.001)

    assert (np.abs(earth._window(8, 8, grid, (0, 0))[..., 3] - alpha) <= 1).all()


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


def _modis(path, pixels):
    """An int16 RGB EPSG:3413 composite of 500 m cells with its upper-left
    corner at (0, -800 km), about 82.8°N on 45°W."""
    keys = (1, 1, 0, 2) + (1024, 0, 1, 1) + (3072, 0, 1, 3413)
    tifffile.imwrite(
        path,
        np.asarray(pixels, dtype=np.int16),
        photometric="minisblack",
        planarconfig="separate",
        extratags=[
            (33550, "d", 3, (500.0, 500.0, 0.0), True),
            (33922, "d", 6, (0.0, 0.0, 0.0, 0.0, -800000.0, 0.0), True),
            (34735, "H", len(keys), keys, True),
        ],
    )


def test_arctic_fill_takes_the_land_beyond_sentinel_from_the_first_quarter_with_data(
    tmp_path, monkeypatch
):
    from pyproj import Transformer

    from space_map_data.ingest.providers.textures import earth_quarterly

    monkeypatch.setattr(earth_quarterly, "_MODIS_MATCH", {})
    # The frame's own quarter has no data; the next one is 20 % grey.
    _modis(tmp_path / "2026-Q3.tif", np.full((3, 4, 4), -32768))
    _modis(tmp_path / "2026-Q2.tif", np.full((3, 4, 4), 2000))
    fill = earth_quarterly.ArcticFill(tmp_path, ["2026-Q3", "2026-Q2"])
    lon, lat = Transformer.from_crs(3413, 4326, always_xy=True).transform(
        np.full(4, 1000.0), np.full(4, -801000.0)
    )
    rgba = np.zeros((4, 4), dtype=np.uint8)
    rgba[:2] = (200, 100, 50, 255)
    fill.fill(lon, lat, rgba, np.array([0.0, 0.5, 1.0, 0.0]))

    grey = earth_quarterly.REFLECTANCE_SRGB[2000]
    np.testing.assert_array_equal(rgba[0], [200, 100, 50, 255])
    np.testing.assert_allclose(
        rgba[1, :3], np.rint(([200, 100, 50] + np.full(3, grey)) / 2), atol=1
    )
    np.testing.assert_array_equal(rgba[2], [grey, grey, grey, 255])
    # Sentinel-2 has no data and MODIS no weight.
    np.testing.assert_array_equal(rgba[3], [0, 0, 0, 0])


def test_arctic_fill_matches_sentinel_and_fills_small_gaps(tmp_path, monkeypatch):
    from pyproj import Transformer

    from space_map_data.ingest.providers.textures import earth_quarterly

    monkeypatch.setattr(
        earth_quarterly,
        "_MODIS_MATCH",
        {"2026-Q2": ((0.5, 1.0, 2.0), (1000, 0, -1000))},
    )
    # One row: data in the first cell, then a gap of eight.
    pixels = np.full((3, 1, 9), -32768)
    pixels[:, 0, 0] = 2000
    _modis(tmp_path / "2026-Q2.tif", pixels)
    fill = earth_quarterly.ArcticFill(tmp_path, ["2026-Q2"])
    # Centres of the first cell, the third gap cell and the fifth.
    x = np.array([0, 3, 5]) * 500.0 + 250
    lon, lat = Transformer.from_crs(3413, 4326, always_xy=True).transform(
        x, np.full(3, -800250.0)
    )
    rgba = np.zeros((3, 4), dtype=np.uint8)
    fill.fill(lon, lat, rgba, np.ones(3))

    matched = earth_quarterly.REFLECTANCE_SRGB[[2000, 2000, 3000]]
    np.testing.assert_array_equal(rgba[0, :3], matched)
    np.testing.assert_array_equal(rgba[1, :3], matched)
    assert rgba[2, 3] == 0


def test_sentinel_fades_into_the_arctic_fill_over_land_only():
    class Land:
        def share(self, lon, lat):
            return np.where(lat < 82.85, 1.0, 0.0)

    class White:
        """White on land, mixed in at ``weight``."""

        def fill(self, lon, lat, rgba, weight):
            share = weight[:, None]
            rgba[:, :3] = np.rint(rgba[:, :3] * (1 - share) + 255 * share)
            rgba[weight > 0, 3] = 255

    class North(_Painted):
        def paint(self, lon, lat, eligible, rgba):
            rgba[eligible & (lat < 82.8)] = (100, 80, 60, 255)

    earth = _earth(sentinel=(North(),), bathymetry=_Lake(), land=Land())
    earth.arctic = cast(Any, White())
    # 0.001° rows, about 111 m, from 82.70° to 82.82°N.
    grid = _grid(lambda c: c * 0.001, lambda r: 82.82 - r * 0.001)
    out = earth._window(120, 8, grid, (0, 0))[:, 0]
    lat = 82.82 - np.arange(120) * 0.001

    # Far inside Sentinel-2's coverage, its own colour.
    assert (out[lat < 82.71, 0] == 100).all()
    # Past its reach, on land, only the fill.
    assert (out[(lat > 82.805) & (lat < 82.85), :4] == [255, 255, 255, 255]).all()
    # Across about 8 km between.
    assert (np.diff(out[:, 0].astype(int)) <= 1).all()
    assert 100 < out[np.argmin(np.abs(lat - 82.765)), 0] < 255
