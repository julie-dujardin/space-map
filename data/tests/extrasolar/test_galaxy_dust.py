"""Tests for the dust maps of the level-2 cards (`galaxies/dust_maps.py` and
the dust in `galaxies/images.py`)."""

import gzip
import io
import tarfile
from dataclasses import replace

import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS
from cdshealpix import ring
from scipy import integrate, ndimage

from space_map_data.extrasolar.galaxies import dust_maps, images

RA, DEC = 150.0, 30.0
PIXEL = 0.5
SIDE = 480
ZP = 22.5
PA, TILT = 30.0, 60.0
AV = 0.8
LANE = 1.5
LANE_Y = 15.0
# The bake's galaxies, for a test in which no other galaxy is near.
ALONE = (np.array([]), np.array([]))
# The credit, licence, page and tier of a test dust map.
US = ((("Us 2026", "CC0 1.0", "https://t.test/dust"),), "open")


def _wcs(
    side: int = SIDE, pixel: float = PIXEL, ra: float = RA, dec: float = DEC
) -> WCS:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, dec]
    wcs.wcs.crpix = [side / 2 + 0.5, side / 2 + 0.5]
    wcs.wcs.cd = np.array([[-pixel / 3600, 0], [0, pixel / 3600]])
    return wcs


def _disc_frame(wcs: WCS, side: int) -> tuple[np.ndarray, np.ndarray]:
    """The disc-frame x, y (arcsec) of each pixel for the disc at PA, TILT."""
    rows, cols = np.mgrid[0:side, 0:side]
    east, north = images.standard(
        *wcs.all_pix2world(cols.ravel(), rows.ravel(), 0), RA, DEC
    )
    t = np.radians(PA)
    x = east * np.sin(t) + north * np.cos(t)
    y = (east * np.cos(t) - north * np.sin(t)) / np.cos(np.radians(TILT))
    return x.reshape(side, side), y.reshape(side, side)


def _lane_map(side: int = 160, pixel: float = 2.0) -> images.Dust:
    """A_V on the sky: AV everywhere and LANE more along y = LANE_Y in the disc."""
    wcs = _wcs(side, pixel)
    _, y = _disc_frame(wcs, side)
    av = AV + LANE * np.exp(-0.5 * ((y - LANE_Y) / 8.0) ** 2)
    return images.Dust(av.astype(np.float32), wcs, 0.5, *US)


@pytest.fixture
def disc(tmp_path) -> images.Galaxy:
    x, y = _disc_frame(_wcs(), SIDE)
    r = np.exp(-np.hypot(x, y) / 10.0)
    r *= 10 ** (-0.4 * (12.0 - ZP)) / r.sum()
    paths = {}
    for band, factor in (("g", 10 ** (-0.4 * 0.6)), ("r", 1.0)):
        paths[band] = tmp_path / f"{band}.fits"
        fits.PrimaryHDU((r * factor).astype(np.float32), _wcs().to_header()).writeto(
            paths[band]
        )
    return images.Galaxy(
        id=1,
        name="dusty",
        ra=RA,
        dec=DEC,
        z=0.0,
        thickness=0.1,
        edge_on=False,
        images=paths,
        zero_points={"g": ZP, "r": ZP},
        survey=images.Survey("synthetic", "Us", "CC0 1.0", "https://t.test/", "open"),
        geometry=images.Geometry(PA, 0.5, TILT, "shape row"),
        r26_arcsec=50.0,
    )


def _texels(baked: images.Baked) -> tuple[np.ndarray, np.ndarray]:
    rows, cols = baked.light.shape
    texel = baked.meta["texel_arcsec"]
    y, x = np.mgrid[0:rows, 0:cols]
    return (x - cols / 2 + 0.5) * texel, (y - rows / 2 + 0.5) * texel


def _exact(depth: float, ratio: float) -> float:
    def f(u: float) -> float:
        s = u ** (1 / ratio)
        return 0.5 * (np.exp(-depth / 2 * s) + np.exp(-depth * (1 - s / 2)))

    return integrate.quad(f, 0, 1, epsabs=1e-12, limit=200)[0]


class TestTheLayer:
    @pytest.mark.parametrize(
        "ratio", [0.3, dust_maps.M31_HEIGHT_RATIO, 0.5, dust_maps.M33_HEIGHT_RATIO, 1.0]
    )
    def test_the_quadrature_holds_the_integral(self, ratio):
        for depth in [0.0, 0.1, 0.5, 1, 2, 4, 8, 15, 30]:
            assert images.transmission(depth, ratio) == pytest.approx(
                _exact(depth, ratio), rel=3e-3
            )

    def test_an_even_mix_is_the_slab_law(self):
        depth = np.array([0.5, 2.0, 6.0])
        np.testing.assert_allclose(
            images.transmission(depth, 1.0), (1 - np.exp(-depth)) / depth, rtol=3e-3
        )

    def test_the_earth_view_is_the_image(self):
        av = np.array([0.0, 0.3, 2.0])
        ratio = images.view_ratio(av, np.full(3, 0.4), np.full(3, 0.4), 0.5)
        np.testing.assert_allclose(ratio, 1.0)

    def test_a_face_on_view_of_an_inclined_disc_is_brighter(self):
        ratio = images.view_ratio(np.array([0.5, 1.0]), 1.0, 0.3, 0.5)
        assert np.all(ratio > 1) and ratio[1] > ratio[0]

    def test_reference_values(self):
        # The values the client's shader matches (`images.view_ratio`).
        got = [
            images.view_ratio(av, cam, earth, ratio)
            for av, cam, earth, ratio in (
                (0.5, 1.0, 0.3, 0.5),
                (1.0, 0.2, 0.5, dust_maps.M31_HEIGHT_RATIO),
                (2.0, 0.9, 0.57, dust_maps.M33_HEIGHT_RATIO),
            )
        ]
        np.testing.assert_allclose(got, [1.492266, 0.623269, 1.392559], rtol=1e-5)

    @pytest.mark.parametrize("ratio", [0.3, 0.5, 0.84])
    def test_the_upper_half_median_is_the_layer_quantile(self, ratio):
        # The share of the column in front of each of many stars of the layer.
        z = np.random.default_rng(1).laplace(size=400_000)
        front = np.where(z > 0, np.exp(-z / ratio) / 2, 1 - np.exp(z / ratio) / 2)
        assert dust_maps.upper_half(ratio) == pytest.approx(
            np.percentile(front, 75), abs=3e-3
        )


class TestTheBake:
    def test_the_lane_lies_where_the_sky_puts_it(self, disc):
        baked = images.bake(replace(disc, dust=_lane_map()), np.zeros((0, 4)), "t")
        x, y = _texels(baked)
        inside = np.hypot(x, y) < 30
        cos = np.cos(np.radians(TILT))
        # The face-on column is the sky's times cos i, and the lane is on +y.
        assert baked.dust is not None
        lane = baked.dust[inside & (np.abs(y - LANE_Y) < 1.5)]
        mirror = baked.dust[inside & (np.abs(y + LANE_Y) < 1.5)]
        assert np.median(lane) == pytest.approx((AV + LANE) * cos, rel=0.08)
        assert np.median(mirror) == pytest.approx(AV * cos, rel=0.02)
        # A format-1 client reads the card and leaves the blue channel.
        assert baked.meta["format"] == images.FORMAT
        assert baked.meta["dust"]["height_ratio"] == 0.5
        dust = baked.meta["dust"]
        assert dust["credits"] == [
            {
                "credit": "Us 2026",
                "license": "CC0 1.0",
                "credit_url": "https://t.test/dust",
            }
        ]

    def test_the_dust_goes_through_the_rings(self, disc):
        rings = images.Rings(
            (5.0, 55.0, 80.0, 200.0),
            (PA, PA, PA + 25, PA + 25),
            (TILT, TILT, TILT + 8, TILT + 8),
            ("Us 2026", "CC BY 4.0", "https://us.test/"),
            "open",
        )
        uniform = images.Dust(
            np.full((160, 160), AV, np.float32), _wcs(160, 2.0), 0.5, *US
        )
        baked = images.bake(
            replace(disc, rings=rings, dust=uniform), np.zeros((0, 4)), "t"
        )
        x, y = _texels(baked)
        texel = baked.meta["texel_arcsec"]
        # Each texel holds the column times its mean sky area over its disc area.
        offsets = (np.arange(8) + 0.5) / 8 - 0.5
        area = np.mean(
            [
                images.ring_map(
                    np.array(baked.meta["rings"]), x + i * texel, y + j * texel
                )[3]
                for i in offsets
                for j in offsets
            ],
            axis=0,
        )
        warped = np.hypot(x, y) > 60
        assert np.abs(area[warped] - np.cos(np.radians(TILT))).max() > 0.05
        assert baked.dust is not None
        error = np.abs(baked.dust[warped] / (AV * area[warped]) - 1)
        assert np.percentile(error, 99) < 0.02
        assert baked.meta["format"] == images.RINGS_FORMAT

    def test_a_map_that_misses_the_light_is_left_out(self, disc):
        half = _lane_map()
        av = half.av.copy()
        av[:, : av.shape[1] // 2] = np.nan
        baked = images.bake(
            replace(disc, dust=replace(half, av=av)), np.zeros((0, 4)), "t"
        )
        assert baked.dust is None
        assert baked.meta["format"] == images.FORMAT and "dust" not in baked.meta

    def test_a_sky_card_takes_no_dust(self, disc):
        baked = images.bake(
            replace(disc, edge_on=True, dust=_lane_map()), np.zeros((0, 4)), "t"
        )
        assert baked.dust is None and "dust" not in baked.meta

    def test_the_strictest_tier_wins(self, disc):
        dust = replace(_lane_map(), distribution="non-commercial")
        baked = images.bake(replace(disc, dust=dust), np.zeros((0, 4)), "t")
        assert baked.meta["distribution"] == "non-commercial"
        with pytest.raises(ValueError, match="no tier"):
            images.bake(
                replace(disc, dust=replace(dust, distribution="undecided")),
                np.zeros((0, 4)),
                "t",
            )


class TestTheFile:
    def _baked(self) -> images.Baked:
        rng = np.random.default_rng(3)
        light = rng.uniform(0.1, 1.0, (8, 8))
        dust = rng.uniform(0.0, 3.0, (8, 8))
        meta = {
            "zero_point": ZP,
            "texel_arcsec": 1.0,
            "size": [8, 8],
            "half_arcsec": [4.0, 4.0],
            "dust": {"height_ratio": 0.5},
        }
        return images.Baked(light, np.full((8, 8), 0.5), meta, dust)

    def test_the_blue_code_holds_the_dust(self):
        baked = self._baked()
        assert baked.dust is not None
        rgb, meta = images.encode(baked)
        top = meta["dust"]["range"][1]
        decoded = top * (rgb[..., 2] / 255.0) ** 2
        step = 2 * np.sqrt(baked.dust * top) / 255 + top / 255**2
        assert np.all(np.abs(decoded - baked.dust) <= step)
        assert top >= baked.dust.max()

    def test_a_deep_faint_spot_does_not_set_the_range(self):
        baked = self._baked()
        assert baked.dust is not None
        light, dust = baked.light.copy(), baked.dust.copy()
        light[0, 0], dust[0, 0] = 1e-6, 30.0
        rgb, meta = images.encode(replace(baked, light=light, dust=dust))
        rest = np.ones_like(dust, bool)
        rest[0, 0] = False
        top = meta["dust"]["range"][1]
        assert top == pytest.approx(dust[rest].max(), abs=1e-3)
        assert rgb[0, 0, 2] == 255
        decoded = top * (rgb[..., 2] / 255.0) ** 2
        step = 2 * np.sqrt(dust * top) / 255 + top / 255**2
        assert np.all(np.abs(decoded - dust)[rest] <= step[rest])

    def test_a_card_without_dust_has_no_blue(self):
        baked = self._baked()
        rgb, meta = images.encode(replace(baked, dust=None, meta={"zero_point": ZP}))
        assert not rgb[..., 2].any() and "dust" not in meta

    def test_a_smaller_card_weights_the_dust_by_light(self):
        baked = self._baked()
        small = images.reduced(baked, 2)
        assert baked.dust is not None and small.dust is not None
        light, dust = baked.light[:2, :2], baked.dust[:2, :2]
        assert small.dust[0, 0] == pytest.approx(np.sum(light * dust) / light.sum())


WARP = np.array(
    [
        [0.0, PA, TILT],
        [20.0, PA, TILT],
        [60.0, PA + 25, TILT + 10],
        [100.0, PA + 25, TILT + 10],
    ]
)
EARTH = np.array([0.0, 0.0, -1.0])


def _view_card(warped: bool) -> tuple[np.ndarray, dict]:
    """The codes and metadata of a 48-texel disc card with a lane of dust off its centre."""
    side, half = 48, 60.0
    x, y = np.meshgrid(*[(np.arange(side) + 0.5 - side / 2) * (2 * half / side)] * 2)
    light = np.exp(-np.hypot(x, y) / 15.0)
    dust = 0.5 + 1.5 * np.exp(-0.5 * ((y - 10) / 6) ** 2) + 0.8 * (x > 20)
    meta = {
        "kind": "card",
        "zero_point": ZP,
        "size": [side, side],
        "half_arcsec": [half, half],
        "position_angle": PA,
        "inclination": TILT,
        "dust": {"height_ratio": 0.5},
    }
    if warped:
        meta["rings"] = WARP.tolist()
    return images.encode(images.Baked(light, np.full(light.shape, 0.5), meta, dust))


def _sheet(rings: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """A sheet's point (east, north, away from Earth) with the near side +1."""
    east, north, _, _ = images.ring_map(rings, x, y)
    tilt = np.radians(np.interp(np.hypot(x, y), rings[:, 0], rings[:, 2]))
    return np.stack([east, north, -y * np.sin(tilt)])


def _exact_view(rgb: np.ndarray, meta: dict, camera: np.ndarray, near: int) -> float:
    """F of a card toward `camera`, its normals by finite steps of `_sheet`."""
    lo, hi = meta["light"]["log_range"]
    lit = rgb[..., 0] > 0
    light = 10 ** (lo + (rgb[..., 0][lit] - 1.0) / 254 * (hi - lo))
    av = meta["dust"]["range"][1] * (rgb[..., 2][lit] / 255.0) ** 2
    side, half = meta["size"][0], meta["half_arcsec"][0]
    x, y = np.meshgrid(*[(np.arange(side) + 0.5 - side / 2) * (2 * half / side)] * 2)
    x, y = x[lit], y[lit]
    rings = np.array(meta.get("rings", [[0.0, PA, TILT], [1.0, PA, TILT]]))
    h = 1e-4
    along = (_sheet(rings, x + h, y) - _sheet(rings, x - h, y)) / (2 * h)
    across = (_sheet(rings, x, y + h) - _sheet(rings, x, y - h)) / (2 * h)
    normals = np.cross(along, across, axis=0)
    # The other near side mirrors the sheet through the sky's plane.
    normals[:2] *= near

    def cos(d: np.ndarray) -> np.ndarray:
        return np.maximum(np.abs(d @ normals), images.LEAST_COS)

    ratio = images.view_ratio(av, cos(camera), cos(EARTH), 0.5)
    return float(np.sum(light * ratio) / light.sum())


def _directions(n: int, normal: np.ndarray, least_cos: float) -> np.ndarray:
    d = np.random.default_rng(5).normal(size=(4 * n, 3))
    d /= np.linalg.norm(d, axis=1)[:, None]
    return d[np.abs(d @ normal) >= least_cos][:n]


class TestTheViewTable:
    @pytest.mark.parametrize("warped", [False, True])
    def test_earth_sees_the_image(self, warped):
        rgb, meta = _view_card(warped)
        view = images.dust_view(rgb, meta)
        normal = images.sheet_normals(np.array(WARP), np.zeros(1), np.zeros(1))[:, 0]
        assert images.view_magnitude(view, normal, EARTH, EARTH) == pytest.approx(
            0, abs=5e-4
        )
        assert _exact_view(rgb, meta, EARTH, 1) == pytest.approx(1, abs=1e-9)

    @pytest.mark.parametrize("warped", [False, True])
    @pytest.mark.parametrize("near", [1, -1])
    def test_the_table_holds_the_light_weighted_factor(self, warped, near):
        rgb, meta = _view_card(warped)
        view = images.dust_view(rgb, meta)
        assert len(view) == images.VIEW_POLAR
        assert {len(row) for row in view} == {images.VIEW_AZIMUTH if warped else 1}
        normal = images.sheet_normals(np.array(WARP), np.zeros(1), np.zeros(1))[:, 0]
        # A client's normal on the other near side.
        normal = normal * np.array([near, near, 1])
        mags, exact = [], []
        for camera in _directions(60, normal, 0.05):
            mags.append(images.view_magnitude(view, normal, EARTH, camera))
            assert mags[-1] == pytest.approx(
                images.view_magnitude(view, normal, EARTH, -camera), abs=1e-12
            )
            exact.append(_exact_view(rgb, meta, camera, near))
        # This warp turns faster than a real disc's, so the table misses it by more.
        np.testing.assert_allclose(10 ** (-0.4 * np.array(mags)), exact, rtol=0.02)
        # The views differ by much more than that.
        assert np.ptp(exact) > 0.2

    def test_a_card_holds_its_table_and_a_map_none(self, tmp_path):
        rgb, meta = _view_card(True)
        lo, hi = meta["light"]["log_range"]
        light = np.where(
            rgb[..., 0] > 0, 10 ** (lo + (rgb[..., 0] - 1.0) / 254 * (hi - lo)), 0
        )
        dust = meta["dust"]["range"][1] * (rgb[..., 2] / 255.0) ** 2
        big = np.kron(light, np.ones((6, 6))) / 36
        meta = {k: v for k, v in meta.items() if k not in ("light", "colour")} | {
            "id": 7,
            "token": "t",
            "distribution": "open",
            "rest_gr": 0.5,
            "geometry_source": "shape row (Redshift)",
            "size": [288, 288],
            "texel_arcsec": 2.5 / 6,
            "dust": {"height_ratio": 0.5},
        }
        baked = images.Baked(
            big, np.full(big.shape, 0.5), meta, np.kron(dust, np.ones((6, 6)))
        )
        written = images.write_images(baked, tmp_path)
        assert len(written["card"]["dust"]["view"]) == images.VIEW_POLAR
        assert "view" not in written["map"]["dust"]
        card = images.read_metadata((tmp_path / "card/7.webp").read_bytes())
        assert (
            card is not None and card["dust"]["view"] == written["card"]["dust"]["view"]
        )
        found = images.summaries(tmp_path)
        assert found["view"].tolist() == [card["dust"]["view"]]
        assert found["dust_view"].tolist() == [1]

    @pytest.mark.parametrize(
        "rings", [WARP, np.array([[0.0, PA, TILT], [1.0, PA, TILT]])]
    )
    def test_the_sheet_normal_is_its_area_toward_earth(self, rings):
        # Off the ring radii: the sheet kinks there.
        x, y = np.meshgrid(*[np.linspace(-90, 90, 13) + 0.37] * 2)
        normals = images.sheet_normals(rings, x, y)
        toward_earth = np.einsum("i,i...->...", EARTH, normals)
        np.testing.assert_allclose(toward_earth, images.ring_map(rings, x, y)[3])
        h = 1e-4
        along = (_sheet(rings, x + h, y) - _sheet(rings, x - h, y)) / (2 * h)
        across = (_sheet(rings, x, y + h) - _sheet(rings, x, y - h)) / (2 * h)
        np.testing.assert_allclose(normals, np.cross(along, across, axis=0), atol=1e-6)


def _fits_bytes(data: np.ndarray, wcs: WCS, **cards: object) -> bytes:
    header = wcs.to_header()
    header.update(cards)
    buffer = io.BytesIO()
    fits.PrimaryHDU(data.astype(np.float32), header).writeto(buffer)
    return gzip.compress(buffer.getvalue())


def _kfdust(folder, name: str, ra: float, mass: float, dec: float = DEC) -> None:
    wcs = _wcs(40, 6.0, ra, dec)
    # Outside the mask the masses are noise, and the luminosity falls from a
    # twentieth over 4 px to a flat background 6 px out.
    mask = np.zeros((40, 40))
    mask[5:35, 5:35] = 1
    out = np.minimum(ndimage.distance_transform_edt(mask == 0), 6)
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(folder / f"KFdust_S250_{name}.tgz", "w:gz") as archive:
        for part, data in (
            ("Model_SurfBr_M_dust_Reno", np.where(mask > 0, mass, 1e9)),
            ("Model_SurfBr_L_dust", np.where(mask > 0, 1e7, 5e5 * np.exp(-out / 4))),
            ("Gal_mask", mask),
        ):
            body = _fits_bytes(data, wcs)
            info = tarfile.TarInfo(f"S250/{name}/{name}_{part}.fits.gz")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))


def _named(root, names: dict[str, str]) -> None:
    """z0MGS_Dust's table of galaxy names and PGC names."""
    (root / "z0mgs-dust").mkdir(parents=True, exist_ok=True)
    Table({"GALNAME": list(names), "PGCNAME": list(names.values())}).write(
        root / "z0mgs-dust" / dust_maps.Z0MGS_TABLE, format="ascii.ipac"
    )


def _z0mgs(folder, name: str, ra: float, log_mass: float, log_umin: float) -> None:
    wcs = _wcs(30, 4.5, ra)
    folder.mkdir(parents=True, exist_ok=True)
    hdus = [fits.PrimaryHDU(np.full((30, 30), log_umin, np.float32), wcs.to_header())]
    hdus[0].header["EXTNAME"] = "LOGUMIN"
    hdus.append(
        fits.ImageHDU(
            np.full((30, 30), log_mass, np.float32), wcs.to_header(), name="LOGSIGD"
        )
    )
    fits.HDUList(hdus).writeto(folder / f"{name}_dustparameters_conv250.fits")


class TestTheSources:
    @pytest.fixture(autouse=True)
    def fresh(self):
        dust_maps._kfdust.cache_clear()
        dust_maps._z0mgs.cache_clear()
        dust_maps._pgcs.cache_clear()

    def test_kfdust_comes_first_and_follows_the_luminosity_next_to_its_mask(
        self, tmp_path
    ):
        _kfdust(tmp_path / "kfdust", "NGC0001", RA, 1e5)
        _z0mgs(tmp_path / "z0mgs-dust", "ngc0001", RA, -1.0, 0.0)
        found = dust_maps.dust(1, RA, DEC, ALONE, tmp_path)
        assert found is not None and found.works == (dust_maps.CREDITS["kfdust"],)
        assert found.height_ratio == dust_maps.HEIGHT_RATIO
        assert found.av[20, 20] == pytest.approx(0.74)
        # The first band falls, the second is the background: none there.
        assert found.av[20, 3] == pytest.approx(0.74 / 20 * np.exp(-2 / 4))
        assert np.isnan(found.av[0, 0])
        assert found.distribution == "open"

    def test_z0mgs_is_renormalised_like_kfdust(self, tmp_path):
        _z0mgs(tmp_path / "z0mgs-dust", "ngc0002", RA + 1, -1.0, np.log10(0.5))
        found = dust_maps.dust(2, RA + 1, DEC, ALONE, tmp_path)
        assert found is not None and found.works == (dust_maps.CREDITS["z0mgs-dust"],)
        # 0.1 M☉ pc⁻² of DL07 dust, times 0.42 + 0.28 × 0.5.
        np.testing.assert_allclose(found.av, 0.74e-5 * 1e5 * 0.56, rtol=1e-5)

    def test_a_map_of_another_galaxy_is_not_taken(self, tmp_path):
        _kfdust(tmp_path / "kfdust", "NGC0001", RA, 1e5)
        # 90″ off the map's centre, though on the map.
        assert (
            dust_maps.dust(
                3, RA + 90 / 3600 / np.cos(np.radians(DEC)), DEC, ALONE, tmp_path
            )
            is None
        )

    def test_a_named_map_goes_to_its_galaxy_alone(self, tmp_path):
        # NGC 4254 (PGC39578) and the row PGC4103889 16.9″ from its centre.
        # The map's reference point is on PGC4103889: the name decides.
        near = (RA - 15.7 / 3600 / np.cos(np.radians(DEC)), DEC - 6.5 / 3600)
        _kfdust(tmp_path / "kfdust", "NGC4254", near[0], 1e5, near[1])
        _named(tmp_path, {"NGC4254": "PGC39578"})
        both = (np.array([RA, near[0]]), np.array([DEC, near[1]]))
        assert dust_maps.dust(39578, RA, DEC, both, tmp_path) is not None
        assert dust_maps.dust(4103889, *near, both, tmp_path) is None

    def test_a_map_with_no_name_goes_to_the_nearest_galaxy(self, tmp_path):
        _kfdust(tmp_path / "kfdust", "NGC0001", RA, 1e5)
        # Both within MATCH_ARCSEC of the map's centre, 10″ and 25″ off.
        offsets = np.array([10.0, 25.0]) / 3600
        both = (np.full(2, RA), DEC + offsets)
        assert dust_maps.dust(5, RA, DEC + offsets[0], both, tmp_path) is not None
        assert dust_maps.dust(6, RA, DEC + offsets[1], both, tmp_path) is None

    def test_the_extension_stops_at_the_background_and_drops_compact_sources(
        self,
    ):
        # Reliable masses within 10 px (6″); past them the luminosity falls
        # to a flat background at 20 px, and a compact source sits at 15 px.
        y, x = np.mgrid[-40.0:41, -40.0:41]
        r = np.hypot(x, y)
        reliable = r < 10
        luminosity = 1e6 * np.exp(-np.clip(r - 10, 0, 10) / 5)
        source = (np.abs(y - 15) <= 1) & (np.abs(x) <= 1)
        luminosity[source] = 1e9
        mass = np.where(reliable, 1e4, 1e12)
        got = dust_maps._extended(mass, luminosity, reliable, 6.0)
        assert np.all(got[reliable] == 1e4)
        # Two bands fall to the background (a gap of 60″, 10 px), then stop.
        assert np.all(np.isfinite(got[r <= 19])) and np.all(np.isnan(got[r >= 22]))
        mirror = got[55 - 30 - 1 : 55 - 30 + 2, 39:42]
        assert got[source].max() <= 1.5 * mirror.max()
        np.testing.assert_allclose(got[r == 12], 0.01 * 1e6 * np.exp(-2 / 5))

    def test_m31_needs_draine_bright_at_its_centre(self, tmp_path):
        draine = tmp_path / "draine-2014-m31"
        draine.mkdir()
        faint = np.full((20, 20), 1e5)
        for name in ("Mdust", "Ldust"):
            (draine / dust_maps.DRAINE_FILE.format(name)).write_bytes(
                _fits_bytes(faint, _wcs(20, 10.0))
            )
        with pytest.raises(ValueError, match="under the reliable"):
            dust_maps.dust(dust_maps.M31_PGC, RA, DEC, ALONE, tmp_path)

    def test_m33_is_twice_the_mean_star(self, tmp_path):
        folder = tmp_path / "wang-2026-m33"
        folder.mkdir()
        fits.PrimaryHDU(
            np.full((10, 10), 0.9, np.float32), _wcs(10, 4.0).to_header()
        ).writeto(folder / "M33_extinction_map_merged.fits")
        found = dust_maps.dust(dust_maps.M33_PGC, RA, DEC, ALONE, tmp_path)
        assert found is not None
        np.testing.assert_allclose(found.av, 1.8)
        assert found.height_ratio == dust_maps.M33_HEIGHT_RATIO

    def test_m31_joins_sun_to_draine_at_the_seam(self, tmp_path):
        draine = tmp_path / "draine-2014-m31"
        draine.mkdir()
        coarse = _wcs(90, 10.0)
        # Reliable masses out to 330″; past it the masses are noise and the
        # luminosity falls from a twentieth of that inside to a flat
        # background at 480″.
        offset = np.hypot(*np.mgrid[-44.5:45, -44.5:45]) * 10.0
        reliable = offset < 330
        mass = np.where(reliable, 2e5, 1e9)
        luminosity = np.where(
            reliable, 1e7, 5e5 * np.exp(-(np.minimum(offset, 480) - 330) / 100)
        )
        (draine / dust_maps.DRAINE_FILE.format("Mdust")).write_bytes(
            _fits_bytes(mass, coarse)
        )
        (draine / dust_maps.DRAINE_FILE.format("Ldust")).write_bytes(
            _fits_bytes(luminosity, coarse)
        )
        # Sun et al.'s stars: 1.2 times Draine's column, from 2′ to 4′ east.
        sun = tmp_path / "sun-2026-m31"
        sun.mkdir()
        column = 1.2 * dust_maps.DL07_AV * 2e5
        east, north = np.meshgrid(np.arange(130, 240, 1.0), np.arange(-60, 60, 1.0))
        ra, dec = images.unstandard(east.ravel(), north.ravel(), RA, DEC)
        galactic = SkyCoord(ra, dec, unit="deg").galactic
        pix = np.unique(
            ring.lonlat_to_healpix(galactic.l, galactic.b, dust_maps.SUN_NSIDE)
        )
        av = (
            column * dust_maps.upper_half(dust_maps.M31_HEIGHT_RATIO)
            + dust_maps.M31_FOREGROUND_AV
        )
        fits.HDUList(
            [
                fits.PrimaryHDU(),
                fits.BinTableHDU.from_columns(
                    [
                        fits.Column("pix", "K", array=pix.astype(np.int64)),
                        fits.Column("av", "E", array=np.full(len(pix), av)),
                    ]
                ),
            ]
        ).writeto(sun / dust_maps.SUN_FILE)
        found = dust_maps.dust(dust_maps.M31_PGC, RA, DEC, ALONE, tmp_path)
        assert found is not None
        assert found.works == (
            dust_maps.CREDITS["sun-2026-m31"],
            dust_maps.CREDITS["draine-2014-m31"],
        )
        # Draine's column, scaled to Sun's at the seam, holds all round; next
        # to the reliable masses it follows the luminosity, and past the flat
        # background there is none.
        rows, cols = np.mgrid[0 : found.av.shape[0], 0 : found.av.shape[1]]
        east, north = images.standard(*found.wcs.all_pix2world(cols, rows, 0), RA, DEC)
        offset = np.hypot(east, north)
        np.testing.assert_allclose(found.av[offset < 300], column, rtol=0.01)
        near = (offset > 345) & (offset < 420)
        falling = np.exp(-(offset[near] - 330) / 100) / 20
        np.testing.assert_allclose(found.av[near], column * falling, rtol=0.01)
        assert np.all(np.isnan(found.av[offset > 470]))
