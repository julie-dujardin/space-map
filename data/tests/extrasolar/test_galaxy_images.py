"""Tests for the level-2 images of galaxies (`galaxies/images.py`)."""

from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.extrasolar.galaxies import appearance, images, structure

RA, DEC = 150.0, 30.0
PIXEL = 0.5
SIDE = 720
ZP = 22.5
GR = 0.6


def _wcs() -> WCS:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [RA, DEC]
    wcs.wcs.crpix = [SIDE / 2 + 0.5, SIDE / 2 + 0.5]
    wcs.wcs.cd = np.array([[-PIXEL / 3600, 0], [0, PIXEL / 3600]])
    return wcs


def _profile(
    pa: float, tilt: float, scale: float, wcs: WCS, shape: tuple[int, int]
) -> np.ndarray:
    """A thin exponential disc of scale length `scale` (arcsec), 1 at its
    centre, on the pixels of `wcs`."""
    y, x = np.mgrid[0 : shape[0], 0 : shape[1]]
    east, north = images.standard(*wcs.all_pix2world(x.ravel(), y.ravel(), 0), RA, DEC)
    t = np.radians(pa)
    along = east * np.sin(t) + north * np.cos(t)
    across = (east * np.cos(t) - north * np.sin(t)) / np.cos(np.radians(tilt))
    return np.exp(-np.hypot(along, across) / scale).reshape(shape)


def _disc(pa: float, tilt: float, scale: float, total_r: float) -> np.ndarray:
    """The disc of `_profile` on the square field with r flux `total_r`, as
    nanomaggies per pixel."""
    light = _profile(pa, tilt, scale, _wcs(), (SIDE, SIDE))
    return light * total_r / light.sum()


@pytest.fixture
def galaxy(tmp_path):
    return _galaxy(tmp_path, 11.0)


def _galaxy(tmp_path, r_mag: float) -> tuple[images.Galaxy, np.ndarray]:
    r = _disc(30.0, 60.0, 12.0, 10 ** (-0.4 * (r_mag - ZP)))
    # A foreground star east of the centre.
    star = np.zeros_like(r)
    star[SIDE // 2, SIDE // 2 - 120] = 10 ** (-0.4 * (13.0 - ZP))
    paths = {}
    for band, factor in (("g", 10 ** (-0.4 * GR)), ("r", 1.0)):
        path = tmp_path / f"{band}.fits"
        fits.PrimaryHDU(
            (r * factor + star).astype(np.float32), _wcs().to_header()
        ).writeto(path)
        paths[band] = path
    ra, dec = _wcs().all_pix2world(SIDE // 2 - 120, SIDE // 2, 0)
    stars = np.array([[float(ra), float(dec), 13.0, images.STAR]])
    return images.Galaxy(
        id=1,
        name="test",
        ra=RA,
        dec=DEC,
        z=0.0,
        thickness=0.1,
        edge_on=False,
        images=paths,
        zero_points={"g": ZP, "r": ZP},
        survey=images.Survey("synthetic", "Us", "CC0 1.0", "https://t.test/", "open"),
    ), stars


def test_no_gnomonic_offset_past_90_degrees():
    east, north = images.standard(
        np.array([RA + 180.0, RA]), np.array([-DEC, DEC]), RA, DEC
    )
    assert np.isnan(east[0]) and np.isnan(north[0])
    assert (east[1], north[1]) == (0.0, 0.0)


def test_gnomonic_offsets_round_trip():
    east, north = np.array([0.0, 30.0, -500.0]), np.array([0.0, 0.0, 900.0])
    ra, dec = images.unstandard(east, north, RA, DEC)
    back = images.standard(ra, dec, RA, DEC)
    np.testing.assert_allclose(back, (east, north), atol=1e-6)
    # 30″ east at dec 30° is 30″ / cos 30° of RA.
    assert (ra[1] - RA) * 3600 == pytest.approx(30 / np.cos(np.radians(DEC)), rel=1e-5)


def test_fill_keeps_light_and_fills_holes_from_their_rims():
    image = np.full((64, 64), 2.0, np.float32)
    image[20:30, 20:30] = 50.0
    mask = np.zeros_like(image, bool)
    mask[20:30, 20:30] = True
    out = images.fill(image, mask)
    np.testing.assert_array_equal(out[~mask], image[~mask])
    np.testing.assert_allclose(out[mask], 2.0, rtol=0.05)


def test_fill_has_no_steps():
    # A hole in a ramp of slope 1: the fill climbs it with no jump between
    # pyramid levels, and holds the ramp's value along each column.
    y, x = np.mgrid[0:256, 0:256].astype(np.float32)
    image = 100 + x
    mask = (x - 128) ** 2 + (y - 128) ** 2 < 40**2
    out = images.fill(image, mask)
    assert np.abs(np.diff(out[128, 87:170])).max() < 1.5
    np.testing.assert_allclose(out[88:169, 128], 228.0, atol=0.05)


def _round_disc(side: int, scale: float) -> tuple[np.ndarray, np.ndarray]:
    """Each pixel's radius from the middle (px) and an exponential disc."""
    y, x = np.mgrid[0:side, 0:side] - (side / 2 - 0.5)
    radius = np.hypot(x, y)
    return radius, np.exp(-radius / scale).astype(np.float32)


def test_fill_under_a_galaxy_takes_its_profile_not_its_slope():
    # A mask on the side of a steep disc. The light about it alone takes too
    # much from the bright side; the profile and the structure about it do not.
    radius, disc = _round_disc(256, 10.0)
    y, x = np.mgrid[0:256, 0:256]
    mask = np.hypot(x - 168, y - 128) < 16
    out = images.fill(disc, mask, radius, 1.0)
    np.testing.assert_allclose(out[mask], disc[mask], rtol=0.1)
    plain = images.fill(disc, mask)
    assert plain[mask].sum() > 1.2 * disc[mask].sum()


def test_fill_never_paints_a_halo():
    # A bright star's halo about its mask, beside a small disc in noise.
    radius, disc = _round_disc(256, 6.0)
    y, x = np.mgrid[0:256, 0:256]
    star = np.hypot(x - 170, y - 128)
    halo = (1 + (star / 4.0) ** 2) ** -3 * 2000
    noise = np.random.default_rng(3).normal(0, 1e-3, disc.shape)
    image = (disc + halo + noise).astype(np.float32)
    mask = star < 25
    out = images.fill(image, mask, radius, 1.0)
    plain = images.fill(image, mask)
    # Past the disc (the median under 1e-3 from 45 px), the mask is the sky.
    far = mask & (radius > 50)
    assert np.abs(out[far]).max() < 1e-3 < plain[far].min()
    # Nowhere brighter than the disc at its radius, give or take the noise and
    # the smoothing.
    assert (out[mask] <= 1.1 * disc[mask] + 1e-3).all()
    # At the mask's rim most of the halo comes off too (the light read is
    # smoothed); past the halo, nothing does.
    rim = ~mask & (star < 27)
    assert np.abs(out[rim] - disc[rim]).mean() < 0.2 * image[rim].mean()
    past = star > 52
    np.testing.assert_array_equal(out[past], image[past])


def test_fill_on_the_bright_side_of_a_lopsided_galaxy_takes_that_side():
    # Seven times the ring's median on one side: a mask there holds most of
    # that side's light, not the median's.
    radius, disc = _round_disc(256, 20.0)
    y, x = np.mgrid[0:256, 0:256] - 127.5
    image = (disc * np.exp(2 * x / np.maximum(radius, 1))).astype(np.float32)
    mask = np.hypot(x - 40, y) < 8
    out = images.fill(image, mask, radius, 1.0)
    assert 0.7 * image[mask].mean() < out[mask].mean() < image[mask].max()


def test_the_extent_ignores_masks_and_their_halos():
    radius, disc = _round_disc(256, 6.0)
    y, x = np.mgrid[0:256, 0:256]
    star = np.hypot(x - 160, y - 128)
    lit = (disc + (1 + (star / 4.0) ** 2) ** -2.5 * 2000).astype(np.float32)
    mask = star < 25
    alone = images.map_radius(disc, np.ones(mask.shape, bool), radius, 1.0, ZP)
    clean = images._mask_depths(mask, 1.0)[2] >= 1
    assert images.map_radius(lit, clean, radius, 1.0, ZP) == alone
    assert images.map_radius(lit, ~mask, radius, 1.0, ZP) > alone


def test_each_mask_takes_the_depth_of_its_own_deepest_pixel():
    y, x = np.mgrid[0:64, 0:64]
    small, big = np.hypot(x - 10, y - 10) < 3, np.hypot(x - 40, y - 40) < 9
    depth, deepest, across = images._mask_depths(small | big, 2.0)
    assert set(deepest[small]) == {depth[small].max()}
    assert set(deepest[big]) == {depth[big].max()}
    assert depth[big].max() > 2 * depth[small].max()
    assert not deepest[~(small | big)].any() and not across[small | big].any()


def test_ring_statistics_over_hundreds_of_rings():
    y, x = np.mgrid[0:700, 0:700] - 349.5
    radius = np.hypot(x, y / 0.3)
    image = (radius + np.where((x > 0) & (y > 0), 50.0, 0.0)).astype(np.float32)
    clean = np.ones(image.shape, bool)
    edges, medians, highs = images.profile(image, clean, radius, 1.0)
    assert len(edges) > 256
    rings = np.digitize(radius, edges) - 1
    for k in (3, 100, 255, 256, 400):
        expected = np.quantile(image[rings == k], (0.5, images.FILL_QUANTILE))
        assert [medians[k], highs[k]] == expected.tolist()


def test_the_shape_ignores_masks_and_their_halos():
    # A flat disc with a star mask on each side of its minor axis, filled
    # round: read from the fill, the disc looks twice as round as it is. The
    # holes cost a little.
    y, x = np.mgrid[0:256, 0:256] - 127.5
    flat = np.exp(-np.hypot(x, y / 0.3) / 10.0) * 40
    stars = (np.hypot(x, y - 25) < 10) | (np.hypot(x, y + 25) < 10)
    filled = np.where(stars, np.exp(-np.hypot(x, y) / 10.0) * 40, flat)
    clean = images._mask_depths(stars, 1.0)[2] >= 1
    everywhere = np.ones(stars.shape, bool)
    alone, _ = images.measure_geometry(flat, everywhere, x, y, 1.0, ZP)
    ratio, _ = images.measure_geometry(filled, clean, x, y, 1.0, ZP)
    assert ratio == pytest.approx(alone, abs=0.1)
    rounder, _ = images.measure_geometry(filled, everywhere, x, y, 1.0, ZP)
    assert rounder > 2 * alone


def test_non_finite_pixels_stay_masked_at_the_nucleus(galaxy):
    g, _ = galaxy
    band = images.read_binned(g.images["r"], 1)
    band.data[SIDE // 2, SIDE // 2] = np.nan
    east, north = images._offsets(band.wcs, band.data.shape, RA, DEC)
    mask = images._mask(g, band, east, north, np.zeros((0, 4)), None, None)
    assert mask[SIDE // 2, SIDE // 2]
    assert mask.sum() == 1


def test_point_sources_and_defects_are_masked_outside_the_galaxy(galaxy):
    g, _ = galaxy
    band = images.read_binned(g.images["r"], 1)
    east, north = images._offsets(band.wcs, band.data.shape, RA, DEC)
    # Point sources 20″ and 100″ east, a star by its astrometry 20″ west.
    at = [(SIDE // 2 - 40, images.POINT), (SIDE // 2 - 200, images.POINT)]
    at += [(SIDE // 2 + 40, images.STAR)]
    stars = np.array(
        [[*map(float, band.wcs.all_pix2world(x, SIDE // 2, 0)), 20.0, k] for x, k in at]
    )
    # A saturated column 20″ and 100″ north.
    bits = np.zeros(band.data.shape, np.int32)
    bits[SIDE // 2 + 40, SIDE // 2] = bits[SIDE // 2 + 200, SIDE // 2] = 0x8
    body = (50.0, 1.0, 0.0)
    mask = images._mask(g, band, east, north, stars, bits, body)
    assert [bool(mask[SIDE // 2, x]) for x, _ in at] == [False, True, True]
    assert not mask[SIDE // 2 + 40, SIDE // 2]
    assert mask[SIDE // 2 + 200, SIDE // 2]


@pytest.mark.parametrize(
    ("share", "inside", "outside"),
    [(images.NEIGHBOUR_SHARE, 20, 22), (images.ROW_NEIGHBOUR_SHARE, 29, 31)],
)
def test_a_neighbour_is_masked_inside_a_share_of_its_r26(
    galaxy, share, inside, outside
):
    g, _ = galaxy
    band = images.read_binned(g.images["r"], 1)
    east, north = images._offsets(band.wcs, band.data.shape, RA, DEC)
    # D26 1′ 100″ east: R26 30″.
    ra, dec = band.wcs.all_pix2world(SIDE // 2 - 200, SIDE // 2, 0)
    n = images.Ellipse(float(ra), float(dec), 1.0, 1.0, 0.0, share)
    g = replace(g, neighbours=(n,))
    mask = images._mask(g, band, east, north, np.zeros((0, 4)), None, None)
    # Pixels are 0.5″.
    assert mask[SIDE // 2, SIDE // 2 - 200 + 2 * inside]
    assert not mask[SIDE // 2, SIDE // 2 - 200 + 2 * outside]


def test_the_first_pass_keeps_point_sources_inside_the_r26(galaxy):
    g, _ = galaxy
    # A point source 20″ east, inside an R26 of 50″ with no geometry given.
    ra, dec = _wcs().all_pix2world(SIDE // 2 - 40, SIDE // 2, 0)
    point = np.array([[float(ra), float(dec), 20.0, images.POINT]])
    at = (SIDE // 2, SIDE // 2 - 40)
    assert not images._cleaned(replace(g, r26_arcsec=50.0), 1, point, None).mask[at]
    # With no R26, the first pass has no galaxy to keep it in.
    assert images._cleaned(g, 1, point, None).mask[at]


def test_ps1_point_sources(tmp_path):
    path = tmp_path / "mean.csv"
    path.write_text(
        "objID,raMean,decMean,nDetections,gMeanPSFMag,rMeanPSFMag,gMeanKronMag,rMeanKronMag\n"
        "1,10.0,20.0,9,18.5,18.0,18.5,18.0\n"
        "2,10.1,20.0,9,21.0,20.5,20.9,20.48\n"
        "3,10.2,20.0,9,20.0,19.5,19.4,18.9\n"
        "4,10.3,20.0,9,-999.0,-999.0,-999.0,-999.0\n"
        "5,10.4,20.0,9,10.0,9.6,-999.0,-999.0\n"
    )
    rows = images.ps1_sources(path)
    # A bright point source is a star, a faint one a point; a galaxy is
    # neither; a saturated star has no Kron magnitude.
    assert rows[:, 0].tolist() == [10.0, 10.1, 10.4]
    assert rows[:, 3].tolist() == [images.STAR, images.POINT, images.STAR]


def test_gaia_foreground_stars(tmp_path):
    path = tmp_path / "gaia.csv"
    path.write_text(
        "source_id,ra,dec,phot_g_mean_mag,parallax,parallax_error,pmra,pmra_error,pmdec,pmdec_error\n"
        "1,10.0,20.0,17.0,2.0,0.4,0.1,0.5,0.1,0.5\n"
        "2,10.1,20.0,19.0,0.1,1.0,3.0,1.0,3.0,1.0\n"
        "3,10.2,20.0,20.0,0.5,1.0,1.0,1.0,1.0,1.0\n"
        "4,10.3,20.0,11.0,,,,,,\n"
        "5,10.4,20.0,13.0,,,,,,\n"
        "6,10.5,20.0,,5.0,0.1,0.0,0.1,0.0,0.1\n"
    )
    rows = images.gaia_sources(path)
    # By parallax, by proper motion, and bright with no astrometry; not one
    # within its errors, a faint one with no astrometry, or one with no G.
    assert rows[:, 0].tolist() == [10.0, 10.1, 10.3]
    assert rows[:, 2].tolist() == [17.0, 19.0, 11.0]
    assert (rows[:, 3] == images.STAR).all()


def test_defect_list():
    known = images.defects()
    # M 33, M 81, M 101 and M 104, by the PGC numbers of the set's fields.
    assert {5818, 28630, 50063, 42407} <= set(known)
    bricks = {
        remote.name.split("/")[-1].removeprefix("tractor-").removesuffix(".fits")
        for remote in next(
            c for c in load_catalogues("galaxy-structure") if c.key == "legacy-dr11"
        ).urls
        if "/tractor-" in remote.name
    }
    for name, found in known.items():
        for defect in found:
            assert defect.where, name
            # A brick that the release lacks is not in the download.
            listed = set(defect.bricks) <= bricks
            assert listed != (defect.kind == "missing-brick"), (name, defect)


def test_the_map_ends_where_the_light_does():
    # A ring of no light at 40″ ends the map, however bright it is past it.
    y, x = np.mgrid[0:200, 0:200].astype(float)
    radius = np.hypot(x - 100, y - 100)
    r = np.where(radius < 40, 1.0, np.where(radius < 50, -0.01, 1.0))
    clean = np.ones(r.shape, bool)
    assert images.map_radius(r, clean, radius, 1.0, 22.5) == pytest.approx(
        images.MAP_EDGE * 40, abs=images.MAP_EDGE * 2
    )


def test_colour_is_smoothed_more_where_faint():
    # Noise in g: bright texels keep it, the faintest are smoothed over 6.
    rng = np.random.default_rng(2)
    r = np.zeros((64, 64))
    r[:, :32] = 10 ** (-0.4 * (20.0 - 22.5))
    r[:, 32:] = 10 ** (-0.4 * (25.0 - 22.5))
    g = r * 10 ** (-0.4 * 0.6) * (1 + 0.2 * rng.standard_normal(r.shape))
    colour = images._colour(g, r, 1.0, 22.5)
    assert np.std(colour[8:56, 4:24]) > 3 * np.std(colour[8:56, 40:60])
    assert np.median(colour[8:56, 40:60]) == pytest.approx(0.6, abs=0.05)


def test_bake_measures_masks_and_deprojects(galaxy):
    g, stars = galaxy
    baked = images.bake(g, stars, "t")
    meta = baked.meta
    assert meta["frame"] == "disc"
    assert meta["position_angle"] == pytest.approx(30.0, abs=1.5)
    assert meta["inclination"] == pytest.approx(60.0, abs=3.0)
    assert meta["texel_arcsec"] == pytest.approx(images.TEXEL_ARCSEC)
    # V of a g − r of 0.6, the star masked out.
    v = 11.0 + appearance.V_G[0] + (1 + appearance.V_G[1]) * GR
    assert meta["v_mag"] == pytest.approx(v, abs=0.05)
    np.testing.assert_allclose(
        np.median(baked.colour[baked.light > baked.light.max() * 0.01]), GR, atol=0.03
    )
    # Face-on, the disc is round: its second moments agree on both axes.
    h, w = baked.light.shape
    y, x = np.mgrid[0:h, 0:w]
    x, y = x - w / 2 + 0.5, y - h / 2 + 0.5
    mxx = np.sum(baked.light * x * x) / baked.light.sum()
    myy = np.sum(baked.light * y * y) / baked.light.sum()
    assert myy / mxx == pytest.approx(1.0, abs=0.1)


def test_given_geometry_and_sky_frame(galaxy):
    g, stars = galaxy
    row = images.Geometry(40.0, 0.5, 61.0, "shape row")
    given = images.bake(replace(g, geometry=row), stars, "t")
    assert given.meta["position_angle"] == 40.0
    assert given.meta["inclination"] == 61.0
    assert given.meta["geometry_source"] == "shape row"
    assert given.meta["measured_geometry"][1] == pytest.approx(30.0, abs=1.5)
    edge = images.bake(replace(g, edge_on=True), stars, "t")
    assert edge.meta["frame"] == "sky"
    h, w = edge.light.shape
    assert h < w
    # A spheroid stays on the sky, with no inclination.
    round_ = images.Geometry(30.0, 0.5, None, "shape row")
    spheroid = images.bake(replace(g, geometry=round_, spheroid=True), stars, "t")
    assert spheroid.meta["frame"] == "sky"
    assert spheroid.meta["inclination"] is None


def test_a_round_elliptical_with_a_measured_geometry_bakes(galaxy):
    g, stars = galaxy
    # The shape row of an E whose tilt is from the hash and whose axis ratio
    # byte is 255 (structure.TILT_GUESSED).
    row = {
        "normal_u": 0,
        "normal_v": 0,
        "thickness": 255,
        "bulge": 255,
        "type": 1,
        "flags": structure.TILT_GUESSED,
    }
    thickness, geometry, spheroid = images.shape_geometry(row, RA, DEC, "shape row")
    round_ = replace(g, thickness=thickness, geometry=geometry, spheroid=spheroid)
    baked = images.bake(round_, stars, "t")
    assert baked.meta["frame"] == "sky"
    assert baked.meta["inclination"] is None


def test_fill_past_the_half_light_radius():
    rings = np.linspace(0, 100, 5)
    whole = np.array([4.0, 2.0, 1.0, 1.0])
    filled = np.array([0.0, 0.0, 0.5, 1.0])
    assert images.fill_shares(whole, filled, rings, 50.0) == (0.1875, 0.75)


def test_a_half_light_radius_past_the_rim_takes_the_whole_maps_fill():
    rings = np.linspace(0, 100, 5)
    whole = np.array([1.0, 1.0, 1.0, 5.0])
    filled = np.array([0.0, 0.0, 1.0, 5.0])
    assert images.fill_shares(whole, filled, rings, 120.0) == (0.75, 0.75)


def test_files_round_trip(galaxy, tmp_path):
    from PIL import Image

    g, stars = galaxy
    baked = images.bake(g, stars, "t")
    written = images.write_images(baked, tmp_path)
    assert set(written) == {"card", "map"}
    card_path = tmp_path / images.CARD_PATH.format(id=g.id)
    map_path = tmp_path / images.MAP_PATH.format(id=g.id)
    for path, meta in ((card_path, written["card"]), (map_path, written["map"])):
        data = path.read_bytes()
        assert images.read_metadata(data) == meta
        # Lossless WebP (a VP8L chunk): lossy mixes the light and colour codes.
        assert data[8:12] == b"WEBP" and b"VP8L" in data
        rgba = np.asarray(Image.open(path))
        assert rgba.shape == (meta["size"][1], meta["size"][0], 3)
        lo, hi = meta["light"]["log_range"]
        code = rgba[..., 0].astype(float)
        decoded = np.where(code > 0, 10 ** (lo + (code - 1) / 254 * (hi - lo)), 0)
        assert decoded.sum() == pytest.approx(meta["light"]["total"])
        assert decoded.sum() == pytest.approx(baked.light.sum(), rel=0.01)
    card, full = written["card"], written["map"]
    assert max(card["size"]) <= images.CARD_SIDE
    assert card["map_size"] == full["size"] == baked.meta["size"]
    assert card["rest_gr"] == full["rest_gr"] == pytest.approx(GR, abs=0.03)
    found = images.summaries(tmp_path)
    assert found["id"].tolist() == [g.id]
    assert found["rest_gr"].tolist() == [card["rest_gr"]]
    # The bake measured the geometry, so a row takes it.
    assert found["position_angle"].tolist() == [card["position_angle"]]
    assert found["inclination"].tolist() == [card["inclination"]]
    assert found["token"].tolist() == ["t"]
    assert found["distribution"].tolist() == [card["distribution"]]
    # The finest texel is the map's, from its card.
    assert found["texel_arcsec"] == pytest.approx([full["texel_arcsec"]])
    # A card with no dust has no view table.
    assert found["view"].tolist() == [None]
    assert np.isnan(found["dust_view"]).all()
    # Cards of two bakes in one tree are refused.
    images.write_images(images.bake(g, stars, "u"), tmp_path / "other")
    (tmp_path / "other" / images.CARD_PATH.format(id=g.id)).rename(
        tmp_path / images.CARD_PATH.format(id=g.id + 1)
    )
    with pytest.raises(ValueError, match="tokens"):
        images.summaries(tmp_path)
    # Pruning to the galaxies of one bake leaves one token, and no partial file;
    # it takes the hero pictures of the others too.
    (tmp_path / images.CARD_PATH.format(id=5)).with_suffix(".webp.part").touch()
    hero = tmp_path / images.HERO_PATH.format(id=g.id + 1)
    hero.parent.mkdir()
    hero.touch()
    assert images.prune_images(tmp_path, {g.id}) == [g.id + 1]
    assert images.summaries(tmp_path)["token"].tolist() == ["t"]
    assert sorted(p.name for p in (tmp_path / "card").iterdir()) == [card_path.name]
    assert not hero.exists()
    # A bake with no map takes away the map of an earlier one.
    factor = int(np.ceil(max(baked.light.shape) / images.CARD_SIDE))
    assert set(images.write_images(images.reduced(baked, factor), tmp_path)) == {"card"}
    assert not map_path.exists()


def test_a_reduced_map_keeps_its_light_and_centre():
    light = np.zeros((10, 14))
    light[4:6, 6:8] = 1.0
    light[0, 0] = 2.0
    colour = np.full(light.shape, 0.5)
    colour[0, 0] = 1.0
    meta = {"size": [14, 10], "texel_arcsec": 1.0, "half_arcsec": [7.0, 5.0]}
    small = images.reduced(images.Baked(light, colour, meta), 4)
    # Padded evenly to 16 × 16: 4 × 4 blocks, the centre a block corner.
    assert small.meta["size"] == [4, 4]
    assert small.meta["half_arcsec"] == [8.0, 8.0]
    assert small.light.sum() == pytest.approx(light.sum())
    np.testing.assert_allclose(small.light[1:3, 1:3], 1.0)
    weighted = np.sum(small.light * small.colour) / small.light.sum()
    assert weighted == pytest.approx(np.sum(light * colour) / light.sum())


def test_bake_refuses_a_map_with_no_extent_or_no_light(galaxy, tmp_path):
    g, stars = galaxy
    paths = {}
    for band in ("g", "r"):
        paths[band] = tmp_path / f"blank-{band}.fits"
        blank = np.zeros((SIDE, SIDE), np.float32)
        fits.PrimaryHDU(blank, _wcs().to_header()).writeto(paths[band])
    blank = replace(g, images=paths)
    with pytest.raises(images.NotDetected, match="no extent"):
        images.bake(blank, stars, "t")
    with pytest.raises(ValueError, match="no light"):
        images.bake(replace(blank, r26_arcsec=60.0), stars, "t")


def test_a_galaxy_too_faint_for_a_ring_is_not_detected(tmp_path):
    # Its centre is at about 26.6 r mag/arcsec², under EDGE_R.
    faint, stars = _galaxy(tmp_path, 20.0)
    with pytest.raises(images.NotDetected):
        images.bake(faint, stars, "t")


def test_a_map_whose_sky_passes_the_field_edge_is_refused(galaxy):
    g, stars = galaxy
    # The field's half-side is 180″: an R26 of 140″ puts the sky past it.
    with pytest.raises(images.FieldOutgrown) as outgrown:
        images.bake(replace(g, r26_arcsec=140.0), stars, "t")
    assert outgrown.value.r26_arcsec == pytest.approx(140.0)
    # At an R26 of 120″ the sky starts at 166″, inside the field.
    meta = images.bake(replace(g, r26_arcsec=120.0), stars, "t").meta
    assert meta["half_arcsec"][0] == pytest.approx(
        images.MAP_EDGE * 120.0, abs=images.TEXEL_ARCSEC
    )


def _strip_wcs(pa: float, shape: tuple[int, int], pixel: float) -> WCS:
    """A field centred on (RA, DEC) whose y axis lies at `pa` east of north."""
    t = np.radians(pa)
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [RA, DEC]
    wcs.wcs.crpix = [shape[1] / 2 + 0.5, shape[0] / 2 + 0.5]
    wcs.wcs.cd = (
        pixel / 3600 * np.array([[-np.cos(t), np.sin(t)], [np.sin(t), np.cos(t)]])
    )
    wcs.wcs.set()
    return wcs


def _with_sky(g: images.Galaxy, sky: float, root) -> images.Galaxy:
    """The galaxy with `sky` nanomaggies added to each pixel of its images."""
    paths = {}
    for band, path in g.images.items():
        with fits.open(path) as hdus:
            data, header = hdus[0].data + np.float32(sky), hdus[0].header
        paths[band] = root / f"sky-{band}.fits"
        fits.PrimaryHDU(data, header).writeto(paths[band])
    return replace(g, images=paths)


class TestAFixedField:
    """A field that cannot grow takes its sky up to its edge."""

    def test_its_edge_clips_the_sky_region(self, galaxy, tmp_path):
        g, stars = galaxy
        # At an R26 of 160″ the sky ellipse reaches 199″ north, past the
        # half-side of 180″.
        fixed = replace(g, r26_arcsec=160.0, field_grows=False)
        plain = images.bake(fixed, stars, "t").meta
        # 27 r mag/arcsec², fainter than EDGE_R; left on, it adds 0.045 mag.
        lit = images.bake(_with_sky(fixed, 0.004, tmp_path), stars, "t").meta
        assert lit["v_mag"] == pytest.approx(plain["v_mag"], abs=0.003)
        assert lit["half_arcsec"][0] == pytest.approx(
            images.MAP_EDGE * 160.0, abs=images.TEXEL_ARCSEC
        )

    def test_with_too_few_sky_pixels_it_is_refused(self, galaxy):
        g, stars = galaxy
        # The sky ellipse's semi-minor axis passes the field's corners.
        with pytest.raises(images.FieldOutgrown):
            images.bake(replace(g, r26_arcsec=400.0, field_grows=False), stars, "t")

    def test_a_map_past_its_edge_is_refused(self, galaxy):
        g, stars = galaxy
        # At an R26 of 180″ the map's rim reaches 187″ north, past the
        # half-side of 180″, while the corners still hold sky.
        with pytest.raises(images.FieldOutgrown, match="the map passes"):
            images.bake(replace(g, r26_arcsec=180.0, field_grows=False), stars, "t")

    @pytest.mark.parametrize(
        ("east", "north", "refused"),
        [
            # On the major axis (PA 30°) 150″ out, inside the map's 184″.
            ((60.0, 180.0), (125.0, 180.0), True),
            # Off the minor axis, past the map.
            ((-180.0, -120.0), (120.0, 180.0), False),
        ],
    )
    def test_a_map_over_a_blank_corner_is_refused(
        self, galaxy, tmp_path, east, north, refused
    ):
        """A corner that no frame covers is NaN inside the array."""
        g, stars = galaxy
        paths = {}
        y, x = np.mgrid[0:SIDE, 0:SIDE]
        at_east, at_north = (SIDE / 2 - 0.5 - x) * PIXEL, (y - SIDE / 2 + 0.5) * PIXEL
        blank = (at_east > east[0]) & (at_east < east[1])
        blank &= (at_north > north[0]) & (at_north < north[1])
        for band, path in g.images.items():
            with fits.open(path) as hdus:
                data, header = hdus[0].data.copy(), hdus[0].header
            data[blank] = np.nan
            paths[band] = tmp_path / f"blank-{band}.fits"
            fits.PrimaryHDU(data, header).writeto(paths[band])
        fixed = replace(g, images=paths, r26_arcsec=160.0, field_grows=False)
        if refused:
            with pytest.raises(images.FieldOutgrown, match="the map passes"):
                images.bake(fixed, stars, "t")
        else:
            images.bake(fixed, stars, "t")

    def test_a_rotated_strip_bakes_as_a_square_field(self, galaxy, tmp_path):
        g, stars = galaxy
        # The fixture's disc on a field 500″ × 250″ along its major axis.
        shape = (1000, 500)
        wcs = _strip_wcs(30.0, shape, PIXEL)
        total = _profile(30.0, 60.0, 12.0, _wcs(), (SIDE, SIDE)).sum()
        light = _profile(30.0, 60.0, 12.0, wcs, shape) * 10 ** (-0.4 * (11.0 - ZP))
        light /= total
        paths = {}
        for band, factor in (("g", 10 ** (-0.4 * GR)), ("r", 1.0)):
            paths[band] = tmp_path / f"strip-{band}.fits"
            fits.PrimaryHDU(
                (light * factor).astype(np.float32), wcs.to_header()
            ).writeto(paths[band])
        strip = images.bake(
            replace(g, images=paths, field_grows=False), stars, "t"
        ).meta
        whole = images.bake(g, stars, "t").meta
        assert strip["v_mag"] == pytest.approx(whole["v_mag"], abs=0.03)
        assert strip["position_angle"] == pytest.approx(whole["position_angle"], abs=1)
        assert strip["axis_ratio"] == pytest.approx(whole["axis_ratio"], abs=0.02)
        assert strip["half_light_arcsec"] == pytest.approx(
            whole["half_light_arcsec"], rel=0.03
        )


def test_the_tier_is_the_pixels(galaxy):
    g, stars = galaxy
    survey = replace(g.survey, distribution="non-commercial")
    baked = images.bake(replace(g, survey=survey), stars, "t")
    assert baked.meta["distribution"] == "non-commercial"
    assert (baked.meta["credit"], baked.meta["license"]) == ("Us", "CC0 1.0")
    assert baked.meta["credit_url"] == "https://t.test/"


def _atlas(rows) -> dict[str, np.ndarray]:
    names = ("GALAXY", "RA", "DEC", "D26", "BA", "PA", "SMA_SB26")
    return {n: np.array([row[k] for row in rows]) for k, n in enumerate(names)}


class TestAtlasField:
    """SGA-2020's entries at the galaxy's centre are the galaxy, never a
    neighbour; the manifest's name must be one of them."""

    # The galaxy (centre 18″ off, as SGA's M 33), a duplicate 2″ off, and a
    # companion 200″ east.
    ATLAS = _atlas(
        [
            ("NGC0598", RA, DEC + 18 / 3600, 40.0, 0.6, 20.0, 1300.0),
            ("PGC1", RA, DEC + 2 / 3600, 0.3, 0.9, 0.0, -1.0),
            (
                "PGC2",
                RA + 200 / 3600 / np.cos(np.radians(DEC)),
                DEC,
                1.0,
                0.5,
                0.0,
                30.0,
            ),
        ]
    )

    def test_its_own_entries_are_no_neighbours(self):
        neighbours, r26 = images.atlas_field(
            self.ATLAS, "NGC0598", "M33", RA, DEC, 600.0
        )
        assert [n.d26_arcmin for n in neighbours] == [1.0]
        assert r26 == 1300.0

    def test_a_missing_or_wrong_name_is_refused(self):
        with pytest.raises(ValueError, match="at its centre; name it"):
            images.atlas_field(self.ATLAS, None, "M33", RA, DEC, 600.0)
        with pytest.raises(ValueError, match="'NGC598' is no SGA-2020 entry"):
            images.atlas_field(self.ATLAS, "NGC598", "M33", RA, DEC, 600.0)
        with pytest.raises(ValueError, match="'PGC2' is no SGA-2020 entry"):
            images.atlas_field(self.ATLAS, "PGC2", "M33", RA, DEC, 600.0)

    def test_a_galaxy_outside_the_atlas(self):
        neighbours, r26 = images.atlas_field(
            self.ATLAS, None, "far", RA, DEC + 1.0, 600.0
        )
        assert (neighbours, r26) == ((), None)


def test_a_row_neighbour_at_the_centre_is_the_galaxy_and_one_off_the_image_none():
    # 3″ off: inside OWN_ARCSEC; a 100′ galaxy 3′ off: inside OWN_SHARE of its
    # R26; 0.5° off: past the image.
    rows = [
        [RA, DEC + 3 / 3600, 1.0, 0.5, 30.0],
        [RA, DEC + 0.05, 100.0, 0.5, 30.0],
        [RA, DEC + 0.05, 1.0, 0.5, 30.0],
        [RA, DEC + 0.5, 1.0, 0.5, 30.0],
    ]
    assert images.row_neighbours(rows, RA, DEC, 1000.0) == (
        images.Ellipse(RA, DEC + 0.05, 1.0, 0.5, 30.0, images.ROW_NEIGHBOUR_SHARE),
    )


class TestShapeGeometry:
    """A bake takes the geometry of its shape row, unless the row's tilt is
    from the hash or from its map, or it has no shape."""

    def _row(self, flags: int) -> dict[str, int]:
        normal, _ = structure.orientation(
            np.array([RA]),
            np.array([DEC]),
            np.array([60.0]),
            np.array([30.0]),
            np.array([1.0]),
        )
        u, v = structure.octahedral(normal)
        thickness = 0.1
        return {
            "normal_u": int(u[0]),
            "normal_v": int(v[0]),
            "thickness": round(thickness * 255),
            "bulge": 0,
            "type": structure.BROAD_TYPES.index("Sbc") + 1,
            "flags": flags,
        }

    def test_a_measured_row(self):
        _, geometry, spheroid = images.shape_geometry(self._row(0), RA, DEC, "row")
        assert geometry is not None and not spheroid
        assert geometry.position_angle == pytest.approx(30.0, abs=0.05)
        assert geometry.inclination == pytest.approx(60.0, abs=0.05)

    def test_a_hashed_tilt_is_measured_by_the_bake(self):
        row = self._row(structure.TILT_GUESSED)
        _, geometry, _ = images.shape_geometry(row, RA, DEC, "row")
        assert geometry is None

    def test_a_row_that_took_its_maps_geometry_is_measured_again(self):
        # Taken as given, its card's source would not be MEASURED, and the
        # next export would put the row back on the hash.
        row = self._row(structure.INCLINATION_FROM_AXIS_RATIO | structure.HAS_IMAGE)
        _, geometry, _ = images.shape_geometry(row, RA, DEC, images.MEASURED)
        assert geometry is None

    def test_a_row_with_no_shape_is_measured(self):
        row = dict.fromkeys(self._row(0), 0)
        thickness, geometry, spheroid = images.shape_geometry(row, RA, DEC, "row")
        assert geometry is None and not spheroid
        assert thickness == pytest.approx(0.5 / structure.H_PER_Z0_UNTYPED[0])
