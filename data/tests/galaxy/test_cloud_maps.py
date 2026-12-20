"""Cloud map coordinates, budgets and component depths."""

import numpy as np
import pytest

from space_map_data.galaxy import cloud_maps, surfaces


@pytest.mark.parametrize("name", ["lmc", "smc"])
def test_sun_rays_recover_the_surface(name, monkeypatch, tmp_path):
    nodes = np.ones((4, 4))
    plane = surfaces.Plane(50, 25, 150)
    distances = np.stack((50 * nodes, 60 * nodes))
    widths = np.stack((nodes, 2 * nodes))
    grid = surfaces.Surface(
        surfaces.CLOUDS[name],
        "young",
        plane,
        0.25 * nodes,
        distances,
        widths,
        nodes,
        0 * nodes,
        0 * widths,
        1.0,
    )
    ra, dec, solid, mu, h, sigma, _ = cloud_maps.grid(grid, 17, 5)
    host = surfaces.HOSTS[name]
    assert ra[8, 8] == pytest.approx(host.ra)
    assert dec[8, 8] == pytest.approx(host.dec)
    stars = np.array(
        [
            [ra[4, 12], dec[4, 12], 0.03, 1.0, int(name == "smc")],
            [host.ra, host.dec, 1.0, 1.0, -1],
        ]
    )
    column, lost = cloud_maps.resolved_map(grid, stars, solid, 5)
    assert lost == 0
    placed = column * solid
    assert np.unravel_index(placed.argmax(), placed.shape) == (4, 12)
    assert placed.sum() == pytest.approx(0.03)
    assert h[8, 8, 0] / mu[8, 8] + host.distance / 1000 == pytest.approx(50)
    outside = stars[:1].copy()
    outside[0, :2] = ra[0, 0], dec[0, 0]
    column, lost = cloud_maps.resolved_map(grid, outside, solid, 4)
    assert not column.any()
    assert lost == pytest.approx(0.03)
    assert np.allclose((h[..., 1] - h[..., 0]) / mu, 10)
    assert np.allclose(sigma[..., 1] / mu, 2)
    monkeypatch.setattr(
        cloud_maps, "extinction", lambda name, root, ra, dec: np.ones_like(ra)
    )
    monkeypatch.setattr(
        cloud_maps, "light", lambda *args: (args[-1] + 1, np.ones((17, 17, 3)))
    )
    meta, bits = cloud_maps.bake(name, grid, tmp_path, stars, 17)
    assert meta["outside_diffuse_share"] == 0
    wide_ra, wide_dec, *_ = cloud_maps.grid(grid, 17, 16)
    outside[0, :2] = wide_ra[0, 0], wide_dec[0, 0]
    half = 12 if name == "lmc" else 6
    outside[0, 2] = 0.1 * cloud_maps.grid(grid, 17, half)[2].sum()
    other, _ = cloud_maps.bake(name, grid, tmp_path, outside, 17)
    assert other["outside_diffuse_share"] == pytest.approx(0.1)
    _, b, c, e = bits.view("<f2").astype(float)
    expected = (
        c[..., 0]
        if name == "lmc"
        else 0.25 * c[..., 0] + 0.75 * c[..., 2] - 3 * e[..., 1]
    )
    assert np.allclose(b[..., 2], expected, atol=0.02)


def test_lmc_light_and_dust_in_the_gas_layer(monkeypatch, tmp_path):
    """The adopted LMC disc gives the maps one Gaussian of LAYER along the
    normal, for the light (both components) and the dust."""
    size = 32
    plane = surfaces.Plane(50, 25, 150)
    cloud = surfaces.CLOUDS["lmc"]
    axis = surfaces._grid_axis(cloud, size)
    north, east = np.meshgrid(axis, axis, indexing="ij")
    along = plane.along(east, north, np.sqrt(1 - east**2 - north**2))
    nodes = np.ones((size, size))
    raw = surfaces.Surface(
        cloud,
        "young",
        plane,
        0.5 * nodes,
        np.stack((along, along)),
        np.stack((0.9 * nodes, 0.9 * nodes)),
        nodes,
        0 * nodes,
        np.zeros((2, size, size), bool),
        1.0,
    )
    disc = surfaces.adopt(raw)
    *_, sigma, _ = cloud_maps.grid(disc, 17, 5)
    assert sigma == pytest.approx(np.full(sigma.shape, surfaces.LAYER), rel=1e-3)
    monkeypatch.setattr(
        cloud_maps, "extinction", lambda name, root, ra, dec: np.ones_like(ra)
    )
    monkeypatch.setattr(
        cloud_maps, "light", lambda *args: (args[-1] + 1, np.ones((17, 17, 3)))
    )
    host = surfaces.HOSTS["lmc"]
    stars = np.array([[host.ra, host.dec, 0.01, 1.0, 0]])
    meta, bits = cloud_maps.bake("lmc", disc, tmp_path, stars, 17)
    values = bits.view("<f2").astype(float)
    assert meta["layers"][1][3] == "dust_sigma"
    for layer, channel in ((1, 3), (2, 1), (2, 3)):
        assert values[layer, ..., channel] == pytest.approx(
            np.full((17, 17), surfaces.LAYER), rel=5e-3
        )


def test_partial_pair_is_refused(tmp_path):
    assert not cloud_maps.available(tmp_path)
    (tmp_path / "lmc.npz").touch()
    with pytest.raises(FileNotFoundError):
        cloud_maps.available(tmp_path)


def test_smc_aperture_after_foreground_subtraction(monkeypatch, tmp_path):
    size = 128
    f, _, _, a, d, *rest = cloud_maps.FRAMES["smc"]
    monkeypatch.setitem(cloud_maps.FRAMES, "smc", (f, 1024, 1024, a, d, *rest))
    stars = np.array([[a, d, 0.002, 0.2, 1.0], [a + 0.15, d, 0.001, 1.3, -1.0]])
    members, foreground, mask, _ = cloud_maps.render("smc", stars)
    assert members.sum() == pytest.approx(0.002)
    assert foreground.sum() == pytest.approx(0.001)
    assert mask[511, 511]
    monkeypatch.setattr(
        cloud_maps.tifffile,
        "imread",
        lambda path: sky_photo(1024),
    )
    monkeypatch.setattr(
        cloud_maps.sources,
        "lvdb_cloud",
        lambda name: cloud_maps.sources.CloudRow(a, d, 62440, -16, 1000, "test", 2.2),
    )
    dec, ra = np.mgrid[d - 2 : d + 2 : 128j, a - 6 : a + 6 : 128j]
    solid = np.full((size, size), 1e-7)
    resolved = np.full_like(solid, 10.0)
    total, rgb = cloud_maps.light(
        "smc", tmp_path, stars, ra, dec, solid, np.ones_like(solid), resolved
    )
    assert np.all(total >= resolved)
    assert np.sum(total * solid) == pytest.approx(10 ** (-0.4 * 2.2))
    assert np.allclose(
        np.average(rgb.reshape(-1, 3), axis=0, weights=total.ravel()),
        cloud_maps.photometry.display(np.array([0.2]))[0],
    )


def sky_photo(size):
    """A flat field with dark sky rows, so the sky floor is zero."""
    photo = np.full((size, size, 3), 20000, np.uint16)
    photo[:128] = 0
    return photo


def test_decoded_photo():
    photo = np.zeros((256, 256, 3), np.uint16)
    photo[:] = round(0.05 * 65535)
    photo[128:] = 32768
    linear = cloud_maps.decoded(photo)
    # L* 50 is 18.4% of white; L* 5 is the sky floor.
    np.testing.assert_allclose(linear[0], 0, atol=1e-7)
    np.testing.assert_allclose(linear[-1], (66 / 116) ** 3 - 5 / 903.3, rtol=1e-4)


def test_pair_validation(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(cloud_maps, "SIZE", 2)

    def save(name, texture, generation, size=2):
        meta = {"texture": texture, "generation": generation, "size": 2}
        np.savez(
            tmp_path / f"{name}.npz",
            metadata=json.dumps(meta),
            bits=np.zeros((4, size, size, 4), "<u2"),
        )

    save("lmc", 6, "new")
    for args in [(7, "old"), (6, "new"), (7, "new", 3), (7, None)]:
        save("smc", *args)
        for load in (cloud_maps.available, cloud_maps.read):
            with pytest.raises(ValueError):
                load(tmp_path)
    save("smc", 7, "new")
    assert cloud_maps.available(tmp_path)


def test_mask_and_psf(monkeypatch, tmp_path):
    size = 1024
    f, _, _, *rest = cloud_maps.FRAMES["smc"]
    monkeypatch.setitem(cloud_maps.FRAMES, "smc", (f, size, size, *rest))
    monkeypatch.setattr(cloud_maps, "pixels", lambda name, ra, dec: (ra, dec))
    monkeypatch.setattr(
        cloud_maps.sources,
        "lvdb_cloud",
        lambda name: cloud_maps.sources.CloudRow(0, 0, 62440, -16, 1000, "test", 2.2),
    )
    photo = sky_photo(size)
    monkeypatch.setattr(cloud_maps.tifffile, "imread", lambda path: photo)
    stars = np.array(
        [
            [480, 512, 5e-6, 0.94, 1],
            [544, 512, 5e-6, 0.94, -1],
            [512, 512, 0.001, 1, -1],
        ]
    )
    y, x = np.mgrid[448:576, 448:576]
    # Give the SMC wing a transition sample.
    x[0] = 170
    x[1] = -1
    x[2] = 0
    solid = np.full(x.shape, 1e-7)

    def measure():
        return cloud_maps.light(
            "smc",
            tmp_path,
            stars,
            x,
            y,
            solid,
            np.ones_like(solid),
            np.ones_like(solid),
        )

    total, tint = measure()
    np.testing.assert_allclose(tint[1], tint[2])
    for j in (32, 96):
        assert total[64, j] < total[64, j + 6] * 0.98
    photo[509:516, 509:516] = (50000, 5000, 5000)
    changed, rgb = measure()
    np.testing.assert_allclose(changed, total)
    np.testing.assert_allclose(rgb, tint)
    photo[:, :512] = (15000, 20000, 25000)
    total, rgb = measure()
    assert rgb[64, 32, 2] > rgb[64, 96, 2]
    np.testing.assert_allclose(
        np.average(rgb.reshape(-1, 3), axis=0, weights=total.ravel()),
        cloud_maps.photometry.display(np.array([0.94]))[0],
        rtol=1e-6,
    )


def test_interrupted_pair_build(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(cloud_maps, "SIZE", 2)
    monkeypatch.setattr(
        cloud_maps.surfaces,
        "load",
        lambda: {(n, "young"): None for n in cloud_maps.FRAMES},
    )

    def bake(name, grid, root, stars):
        return {"texture": 6 + int(name == "smc"), "size": 2}, np.zeros(
            (4, 2, 2, 4), "<u2"
        )

    monkeypatch.setattr(cloud_maps, "bake", bake)
    cloud_maps.build(tmp_path, stars=np.array([]))
    assert cloud_maps.available(tmp_path)
    replace = Path.replace

    def interrupt(path, target):
        if target.name == "smc.npz":
            raise OSError("second rename")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(OSError, match="second rename"):
        cloud_maps.build(tmp_path, stars=np.array([]))
    with pytest.raises(ValueError, match="mixed"):
        cloud_maps.read(tmp_path)
