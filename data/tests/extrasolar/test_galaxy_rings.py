"""Tilted rings of warped discs: the tables (`galaxies/rings.py`) and the bake
through them (`galaxies/images.py`)."""

import io
import itertools
import logging
import tarfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from space_map_data.extrasolar.galaxies import images, rings
from tests.extrasolar.test_galaxy_images import DEC, GR, PIXEL, RA, SIDE, ZP, _wcs

DELUXETABLE = r"""\begin{figure}\caption{A figure about tilted-ring model results.}\end{figure}
\begin{deluxetable}{ccccccccccc}
\tablecaption{\hi\ rotation curve from tilted-ring model results.}
\tablehead{\colhead{Radius} & \colhead{Radius} & \colhead{PA}}
\startdata
  1.00 & 0.2 & \nodata & \nodata & 20.0 & \nodata & \nodata & 30.0 & \nodata & \nodata & 1.0 \\
  2.00 & 0.4 & 21.0 & 1.0 & 21.0 % a comment & 9 \\
  & 40.0 & 1.0 & 40.0 & 200.0 & 3.0 & 2.0 \\
  40.00 & 9.1 & 179.0 & 0.3 & 179.0 & 70.0 & 0.5 & 70.0 & 230.0 & 1.0 & 0.5 \\
\enddata
\end{deluxetable}
"""
CORBELLI = r"""\begin{table}
\caption{ The HI rotation curve of M31 and the parameters of the best fitting
tilted ring model}
\begin{tabular}{lcccccccc}
\hline \hline
    R&  i& $\theta$& x& y& V& V$_r$& $\sigma$ \\
     (kpc)&  ($^\circ$)& ($^\circ$)& ($^\prime$)& ($^\prime$)& (km)& (km)& (km) \\
\hline \hline
       8.5 &  77.0 & 1.0 & -1.6 &  2.3 &  -10.0 &  232.0 &  11.0 \\
      12.5 &  80.0 & 5.0 & -1.3 &  2.2 &   -7.2 &  251.2 &  13.5 \\
\hline
\end{tabular}
\end{table}
"""


# Radius, velocity, its error, PA and i, in the markup of other journals.
MARKUP = r"""\begin{table*}
\caption{Rings of a test disc.}
\begin{tabular}{@{}r@{\,}lccc}
\toprule
$r$ & $v$ & $\Delta v$ & $\varphi$ & $i$ \\
(1) & (2) & (3) & (4) & (5) \\
($''$) & (km\,s$^{-1}$) & & ($^\circ$) & ($^\circ$) \\ \midrule
10 & \multicolumn{2}{c}{\nodata} & $-$5.0 & 60.0$^{a}$ \\[2pt]
\cline{2-3}
20 & 50.0 & 1.0 & $-4.0 \pm 0.5$ & 61.0\tablenotemark{b} \\
1\,030 & 60.0 & 2.0 & $-3.0^{+0.4}_{-0.2}$ & 62.0* \\
40 & 70.0 & 2.0 & -- & 63.0 \\
\bottomrule
\end{tabular}
\end{table*}
"""


def _tar(path: Path, tex: str) -> Path:
    body = tex.encode("latin-1")
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("paper.tex")
        info.size = len(body)
        archive.addfile(info, io.BytesIO(body))
    return path


def _write(root: Path, key: str, tex: str) -> None:
    folder = root / key
    folder.mkdir(parents=True)
    _tar(folder / rings.archive(key)[1], tex)


MARKUP_TABLE = rings.Table("t", 1, "Rings of a test disc", 5, 0, 3, 4, 1.0, "Us")


class TestTables:
    def test_a_table_by_its_caption(self, tmp_path):
        path = _tar(tmp_path / "paper.tar.gz", DELUXETABLE)
        table = rings.Table(
            "t", 1, "tilted-ring model results", 11, 0, 4, 7, 60.0, "Us 2026"
        )
        # The adopted angles; arcmin to arcsec; a row of two lines joins.
        np.testing.assert_allclose(
            rings.read_table(path, table),
            [[60.0, 20.0, 30.0], [120.0, 21.0, 40.0], [2400.0, 179.0, 70.0]],
        )

    def test_markup_around_the_values(self, tmp_path):
        # Column numbers and units are no ring; a ring with a blank angle is left out.
        path = _tar(tmp_path / "paper.tar.gz", MARKUP)
        np.testing.assert_allclose(
            rings.read_table(path, MARKUP_TABLE),
            [[10.0, -5.0, 60.0], [20.0, -4.0, 61.0], [1030.0, -3.0, 62.0]],
        )

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("1\\,030 &", "1,030 &"),
            ("62.0* \\\\", "6.2\\times10^{1} \\\\"),
            ("61.0\\tablenotemark{b}", "61.0$^{2}$"),
            ("& 63.0 \\\\", "& 63.0 & 64.0 \\\\"),
            ("1\\,030 & 60.0", "20 & 60.0"),
            ("& -- &", "& 2.0: &"),
            ("\\multicolumn{2}{c}{\\nodata}", "\\multicolumn{2}{p{1{cm}}}{\\nodata}"),
        ],
    )
    def test_a_cell_that_cannot_be_read_raises(self, tmp_path, old, new):
        assert old in MARKUP
        path = _tar(tmp_path / "paper.tar.gz", MARKUP.replace(old, new))
        with pytest.raises(ValueError, match="paper|multicolumn"):
            rings.read_table(path, MARKUP_TABLE)

    def test_a_table_with_no_ring_raises(self, tmp_path):
        rows = MARKUP.split("\\midrule")[0] + "\\end{tabular}\n\\end{table*}\n"
        path = _tar(tmp_path / "paper.tar.gz", rows)
        with pytest.raises(ValueError, match="0 rings"):
            rings.read_table(path, MARKUP_TABLE)

    def test_a_galaxy_takes_the_table_that_fits_it(self, tmp_path):
        _write(tmp_path, "corbelli-2010", CORBELLI)
        warp = rings.warp(2557, tmp_path)
        assert warp is not None
        kpc = rings.ARCSEC_PER_RADIAN / 785.0
        assert warp.radius == pytest.approx((8.5 * kpc, 12.5 * kpc))
        assert warp.position_angle == pytest.approx((1.0, 5.0))
        assert warp.inclination == pytest.approx((77.0, 80.0))
        assert warp.work == (
            "Corbelli et al. 2010",
            rings.LICENSE,
            "http://arxiv.org/licenses/nonexclusive-distrib/1.0/",
        )
        assert warp.distribution == "non-commercial"

    def test_a_galaxy_with_no_rings(self, tmp_path):
        assert rings.warp(1, tmp_path) is None

    def test_each_table_is_a_manifest_entry_of_one_galaxy(self):
        pgcs = [table.pgc for table in rings.TABLES]
        assert len(set(pgcs)) == len(pgcs)
        for table in rings.TABLES:
            catalogue, name = rings.archive(table.key)
            assert name.endswith(".tar.gz")
            assert catalogue.reference.startswith(table.credit.split(" et al.")[0])
            assert catalogue.license.startswith(rings.LICENSE)


# A disc at PA 30°, i 60°, and a bright ring of gas and stars at 55″ in a
# plane turned to PA 40°, slow enough that the disc never folds.
INNER_PA, OUTER_PA, TILT, RING_ARCSEC = 30.0, 40.0, 60.0, 55.0
US = ("Us 2026", "CC BY 4.0", "https://us.test/")


def _sky(pa: float, tilt: float) -> np.ndarray:
    """The disc radius (arcsec) of each pixel for a disc at `pa`, `tilt`."""
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    east, north = images.standard(
        *_wcs().all_pix2world(x.ravel(), y.ravel(), 0), RA, DEC
    )
    t = np.radians(pa)
    along = east * np.sin(t) + north * np.cos(t)
    across = (east * np.cos(t) - north * np.sin(t)) / np.cos(np.radians(tilt))
    return np.hypot(along, across).reshape(SIDE, SIDE)


@pytest.fixture
def warped(tmp_path):
    disc = np.exp(-_sky(INNER_PA, TILT) / 6.0)
    disc *= 10 ** (-0.4 * (13.5 - ZP)) / disc.sum()
    # 22 r mag/arcsec² at the ring's crest.
    crest = 10 ** (-0.4 * (22.0 - ZP)) * PIXEL**2
    ring = crest * np.exp(-0.5 * ((_sky(OUTER_PA, TILT) - RING_ARCSEC) / 3.0) ** 2)
    r = disc + ring
    paths = {}
    for band, factor in (("g", 10 ** (-0.4 * GR)), ("r", 1.0)):
        paths[band] = tmp_path / f"{band}.fits"
        fits.PrimaryHDU((r * factor).astype(np.float32), _wcs().to_header()).writeto(
            paths[band]
        )
    return images.Galaxy(
        id=1,
        name="warped",
        ra=RA,
        dec=DEC,
        z=0.0,
        thickness=0.1,
        edge_on=False,
        images=paths,
        zero_points={"g": ZP, "r": ZP},
        survey=images.Survey("synthetic", "Us", "CC0 1.0", "https://t.test/", "open"),
        geometry=images.Geometry(INNER_PA, 0.5, TILT, "shape row"),
        r26_arcsec=60.0,
    )


def _rings(inner: float, outer: float, tilt: float, tier: str) -> images.Rings:
    """Rings at `inner` to 35″ and `outer` from 50″, with a stray first ring."""
    return images.Rings(
        (5.0, 10.0, 35.0, 50.0, 200.0),
        (inner + 25, inner, inner, outer, outer),
        (tilt - 20,) + (tilt,) * 4,
        US,
        tier,
    )


def _ring_moments(light: np.ndarray, texel: float) -> tuple[float, float]:
    """The ratio of the second moments of the light at 47″ to 63″ in the
    disc, and the share of their cross moment."""
    h, w = light.shape
    y, x = np.mgrid[0:h, 0:w]
    x, y = (x - w / 2 + 0.5) * texel, (y - h / 2 + 0.5) * texel
    at = np.where(np.abs(np.hypot(x, y) - RING_ARCSEC) < 8.0, light, 0.0)
    mxx, myy, mxy = (np.sum(at * a * b) for a, b in ((x, x), (y, y), (x, y)))
    return myy / mxx, mxy / mxx


def _mean_area(kept: np.ndarray, radii: np.ndarray) -> np.ndarray:
    """The mean over the azimuth of a texel's sky area at each radius, over a
    texel's in the card's plane."""
    azimuth = np.linspace(0, 2 * np.pi, 720, endpoint=False)
    _, _, _, area = images.ring_map(
        kept, radii[:, None] * np.cos(azimuth), radii[:, None] * np.sin(azimuth)
    )
    return area.mean(axis=1) / np.cos(np.radians(kept[0, 2]))


class TestTheBake:
    def test_a_warped_ring_is_round_face_on(self, warped):
        flat = images.bake(warped, np.zeros((0, 4)), "t")
        ratio, cross = _ring_moments(flat.light, flat.meta["texel_arcsec"])
        assert abs(ratio - 1) > 0.15 or abs(cross) > 0.15
        assert flat.meta["format"] == images.FORMAT
        assert "rings" not in flat.meta
        # The table's angles differ from the card's by 5°: they move onto it.
        given = replace(
            warped,
            rings=_rings(INNER_PA + 185, OUTER_PA + 185, TILT - 5, "non-commercial"),
        )
        baked = images.bake(given, np.zeros((0, 4)), "t")
        ratio, cross = _ring_moments(baked.light, baked.meta["texel_arcsec"])
        assert ratio == pytest.approx(1.0, abs=0.05)
        assert cross == pytest.approx(0.0, abs=0.05)
        meta = baked.meta
        assert meta["format"] == images.RINGS_FORMAT
        # Inside the reference radius the disc is the card's.
        reference = meta["rings_reference_arcsec"]
        assert 10.0 < reference < 35.0
        np.testing.assert_allclose(
            meta["rings"][:3],
            [
                [0.0, INNER_PA, TILT],
                [reference, INNER_PA, TILT],
                [35.0, INNER_PA, TILT],
            ],
        )
        assert meta["rings"][-1] == pytest.approx([200.0, OUTER_PA, TILT])
        assert meta["distribution"] == "non-commercial"
        assert meta["rings_credit"] == {
            "credit": "Us 2026",
            "license": "CC BY 4.0",
            "credit_url": "https://us.test/",
        }

    @pytest.mark.parametrize(
        "pa,tilt",
        [
            # Tilted towards edge-on: the minor axis shrinks.
            ((INNER_PA,) * 4, (TILT, TILT, 85.0, 85.0)),
            # Turned fast at one tilt: opposite quadrants overlap.
            ((INNER_PA, INNER_PA, INNER_PA + 60.0, INNER_PA + 60.0), (TILT,) * 4),
        ],
    )
    def test_rings_never_fold(self, warped, pa, tilt):
        steep = images.Rings((10.0, 45.0, 50.0, 200.0), pa, tilt, US, "open")
        meta = images.bake(replace(warped, rings=steep), np.zeros((0, 4)), "t").meta
        kept = np.array(meta["rings"])
        least = images.LEAST_AREA * np.cos(np.radians(TILT))
        areas = [images._areas(a, b)[0] for a, b in itertools.pairwise(kept)]
        assert min(areas) >= least - 0.01
        # The step past 45″ is cut short, and the rings past it catch up.
        assert abs(kept[-2, 1] - INNER_PA) + abs(kept[-2, 2] - TILT) < 20.0

    def test_a_tilt_keeps_the_face_on_light_and_the_turn_stays(self, warped):
        # Tilted 10° and turned 10° past 45″: the tilt alone changes the light.
        given = images.Rings(
            (10.0, 45.0, 100.0, 200.0),
            (INNER_PA, INNER_PA, INNER_PA + 10.0, INNER_PA + 10.0),
            (TILT, TILT, TILT + 10.0, TILT + 10.0),
            US,
            "open",
        )
        meta = images.bake(replace(warped, rings=given), np.zeros((0, 4)), "t").meta
        kept = np.array(meta["rings"])
        mean = _mean_area(kept, np.arange(meta["rings_reference_arcsec"], 150.0, 1.0))
        assert np.abs(mean - 1).max() <= images.MEAN_AREA + 1e-3
        assert kept[-1, 1] == pytest.approx(INNER_PA + 10.0)
        assert kept[-1, 2] < TILT + 1.0

    def test_the_first_ring_eases_in(self, warped):
        given = images.Rings(
            (5.0, 10.0, 60.0, 200.0),
            (INNER_PA,) * 4,
            (TILT, TILT, TILT + 10.0, TILT + 10.0),
            US,
            "open",
        )
        meta = images.bake(replace(warped, rings=given), np.zeros((0, 4)), "t").meta
        kept = np.array(meta["rings"])
        reference = meta["rings_reference_arcsec"]
        between = (kept[:, 0] > reference) & (kept[:, 0] < 60.0)
        assert between.sum() == images.EASE_STEPS - 1
        # No step in the face-on light past the reference radius.
        mean = _mean_area(kept, reference + np.array([0.01, 1.0]))
        assert np.abs(mean - 1).max() < 0.1 * images.MEAN_AREA

    def test_an_undecided_tier_is_refused(self, warped):
        given = replace(warped, rings=_rings(INNER_PA, OUTER_PA, TILT, "undecided"))
        with pytest.raises(ValueError, match="no tier"):
            images.bake(given, np.zeros((0, 4)), "t")

    def test_rings_of_another_disc_are_left_out(self, warped, caplog):
        given = replace(warped, rings=_rings(INNER_PA + 40, OUTER_PA, TILT, "open"))
        with caplog.at_level(logging.WARNING):
            baked = images.bake(given, np.zeros((0, 4)), "t")
        assert "no rings" in caplog.text
        assert baked.meta["format"] == images.FORMAT
        assert "rings" not in baked.meta

    def test_rings_that_hold_the_card_s_plane_leave_it_flat(self, warped):
        # No table ring lies past the reference radius (over 10″).
        given = images.Rings(
            (5.0, 10.0), (INNER_PA,) * 2, (TILT,) * 2, US, "non-commercial"
        )
        meta = images.bake(replace(warped, rings=given), np.zeros((0, 4)), "t").meta
        assert meta["format"] == images.FORMAT
        assert "rings" not in meta
        assert meta["distribution"] == "open"

    def test_a_sky_card_takes_no_rings(self, warped):
        given = replace(
            warped, edge_on=True, rings=_rings(INNER_PA, OUTER_PA, TILT, "open")
        )
        baked = images.bake(given, np.zeros((0, 4)), "t")
        assert baked.meta["frame"] == "sky"
        assert "rings" not in baked.meta


class TestTheRingMap:
    """`images.ring_map`: the sky point of a disc point through the rings,
    and the sky area of a unit of disc there."""

    RINGS = np.array(
        [[0.0, 30.0, 60.0], [20.0, 30.0, 60.0], [60.0, 50.0, 70.0], [90.0, 40.0, 65.0]]
    )

    def test_the_jacobian_is_the_map_s_slope(self):
        rng = np.random.default_rng(1)
        x, y = rng.uniform(-80, 80, (2, 200))
        x, y = x[np.hypot(x, y) > 21], y[np.hypot(x, y) > 21]
        _, _, jacobian, _ = images.ring_map(self.RINGS, x, y)
        h = 1e-4
        for k, (dx, dy) in enumerate(((h, 0.0), (0.0, h))):
            ahead = images.ring_map(self.RINGS, x + dx, y + dy)
            behind = images.ring_map(self.RINGS, x - dx, y - dy)
            for axis in (0, 1):
                slope = (ahead[axis] - behind[axis]) / (2 * h)
                np.testing.assert_allclose(jacobian[axis, k], slope, atol=1e-6)

    def test_a_flat_disc_covers_cos_i(self):
        flat = np.array([[0.0, 30.0, 60.0], [90.0, 30.0, 60.0]])
        x, y = np.meshgrid(np.linspace(-50, 50, 7), np.linspace(-50, 50, 7))
        _, _, _, area = images.ring_map(flat, x, y)
        np.testing.assert_allclose(area, 0.5)

    def test_the_areas_of_a_ring_step(self):
        for inner, outer in itertools.pairwise(self.RINGS):
            # Short of the outer ring, past which the map is flat.
            radius = np.linspace(inner[0], outer[0] - 1e-9, 17)[:, None]
            azimuth = np.linspace(0, 2 * np.pi, 720, endpoint=False)[None, :]
            _, _, _, area = images.ring_map(
                np.array([inner, outer]),
                radius * np.cos(azimuth),
                radius * np.sin(azimuth),
            )
            mean = area.mean(axis=1)
            np.testing.assert_allclose(
                images._areas(inner, outer),
                (area.min(), mean.min(), mean.max()),
                atol=1e-4,
            )


# A faint plateau about a small core: sky light (r flux per arcsec²) at 25 mag
# inside an ellipse of 60″ at INNER_PA and TILT.
PLATEAU = 10 ** (-0.4 * (25.0 - ZP))


def _plateau_light(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    t = np.radians(INNER_PA)
    along = east * np.sin(t) + north * np.cos(t)
    across = (east * np.cos(t) - north * np.sin(t)) / np.cos(np.radians(TILT))
    radius = np.hypot(along, across)
    core = 10 ** (-0.4 * (18.6 - ZP)) * np.exp(-radius / 3.0)
    return core + PLATEAU * (radius < 60.0)


def test_a_warped_texel_holds_the_light_of_its_sky(tmp_path):
    """Each texel holds the light of the sky it covers, J texel², where the
    rings turn: no quadrant is brighter than the sky under it."""
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    east, north = images.standard(
        *_wcs().all_pix2world(x.ravel(), y.ravel(), 0), RA, DEC
    )
    r = (_plateau_light(east, north) * PIXEL**2).reshape(SIDE, SIDE)
    paths = {}
    for band, factor in (("g", 10 ** (-0.4 * GR)), ("r", 1.0)):
        paths[band] = tmp_path / f"{band}.fits"
        fits.PrimaryHDU((r * factor).astype(np.float32), _wcs().to_header()).writeto(
            paths[band]
        )
    twisting = images.Rings(
        (5.0, 10.0, 40.0, 200.0),
        (INNER_PA, INNER_PA, INNER_PA + 45.0, INNER_PA + 45.0),
        (TILT,) * 4,
        US,
        "open",
    )
    galaxy = images.Galaxy(
        id=1,
        name="plateau",
        ra=RA,
        dec=DEC,
        z=0.0,
        thickness=0.1,
        edge_on=False,
        images=paths,
        zero_points={"g": ZP, "r": ZP},
        survey=images.Survey("synthetic", "Us", "CC0 1.0", "https://t.test/", "open"),
        geometry=images.Geometry(INNER_PA, 0.5, TILT, "shape row"),
        r26_arcsec=60.0,
        rings=twisting,
    )
    baked = images.bake(galaxy, np.zeros((0, 4)), "t")
    meta = baked.meta
    kept = np.array(meta["rings"])
    texel = meta["texel_arcsec"]
    h, w = baked.light.shape
    ty, tx = np.mgrid[0:h, 0:w]
    dx, dy = (tx - w / 2 + 0.5) * texel, (ty - h / 2 + 0.5) * texel
    de, dn, _, area = images.ring_map(kept, dx, dy)
    model = _plateau_light(de, dn) * texel**2 * area
    ring = (np.hypot(dx, dy) > meta["rings_reference_arcsec"] + 3) & (
        np.hypot(dx, dy) < 27.0
    )
    # The texels where the turn changes the area most.
    assert np.ptp(area[ring]) > 0.2
    ratio = baked.light[ring] / model[ring]
    assert np.percentile(ratio, 95) / np.percentile(ratio, 5) < 1.1
