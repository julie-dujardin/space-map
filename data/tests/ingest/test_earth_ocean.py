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
