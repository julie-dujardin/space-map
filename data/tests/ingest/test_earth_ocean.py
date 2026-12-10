import numpy as np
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
                [-100, -100, -14, -15],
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
