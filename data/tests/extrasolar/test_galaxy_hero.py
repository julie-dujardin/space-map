"""Tests for the hero pictures of galaxies (`galaxies/hero.py`)."""

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS
from PIL import Image

from space_map_data.extrasolar.galaxies import hero, images

RA, DEC = 150.0, 30.0
PIXEL = 0.5
SIDE = 600
ZP = 22.5


def _wcs(turn: float = 0.0) -> WCS:
    """A tangent grid turned `turn` degrees from north up."""
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [RA, DEC]
    wcs.wcs.crpix = [SIDE / 2 + 0.5, SIDE / 2 + 0.5]
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    wcs.wcs.cd = np.array([[-c, s], [s, c]]) * PIXEL / 3600
    return wcs


def _galaxy(
    tmp_path, bits: np.ndarray | None = None, r=None, turn: float = 0.0
) -> images.Galaxy:
    """A round galaxy of scale 10″ at the centre and a star 40″ north."""
    wcs = _wcs(turn)
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    if r is None:
        # The grid's centre, (RA, DEC), is between pixels.
        c = SIDE / 2 - 0.5
        r = np.exp(-np.hypot(x - c, y - c) * PIXEL / 10.0)
        sx, sy = wcs.all_world2pix(RA, DEC + 40 / 3600, 0)
        r[
            round(float(sy)) - 1 : round(float(sy)) + 2,
            round(float(sx)) - 1 : round(float(sx)) + 2,
        ] = 50.0
    paths = {}
    for band, factor in (("g", 0.6), ("r", 1.0)):
        paths[band] = tmp_path / f"{band}.fits"
        fits.PrimaryHDU((r * factor).astype(np.float32), wcs.to_header()).writeto(
            paths[band]
        )
    maskbits = None
    if bits is not None:
        maskbits = tmp_path / "maskbits.fits"
        fits.PrimaryHDU(bits.astype(np.int16), wcs.to_header()).writeto(maskbits)
    return images.Galaxy(
        id=7,
        name="test",
        ra=RA,
        dec=DEC,
        z=0.0,
        thickness=0.1,
        edge_on=False,
        images=paths,
        zero_points={"g": ZP, "r": ZP},
        survey=images.Survey(
            "Survey", "Us / Them", "CC BY 4.0", "https://t.test/", "open"
        ),
        maskbits=maskbits,
    )


@pytest.mark.parametrize("turn", [0.0, 35.0])
def test_a_hero_is_a_square_north_up_with_the_survey_credit(tmp_path, turn):
    galaxy = _galaxy(tmp_path, turn=turn)
    meta = hero.write(galaxy, 40.0, tmp_path / "tree")
    path = tmp_path / "tree" / images.HERO_PATH.format(id=7)
    with Image.open(path) as image:
        picture = np.asarray(image.convert("RGB"), float)
    # 1.75 × 40″ each side at 0.5″: 280 native pixels, under HERO_SIDE.
    assert picture.shape == (280, 280, 3)
    light = picture.sum(-1)
    # The galaxy's light is centred.
    middle = light[100:180, 100:180]
    core = (middle * np.mgrid[0:80, 0:80]).sum((1, 2)) / middle.sum()
    assert core == pytest.approx((39.5, 39.5), abs=0.3)
    # The star 40″ north is above the centre.
    star = np.unravel_index(np.argmax(light[:100]), light[:100].shape)
    assert star == pytest.approx((60, 140), abs=2)
    assert (
        images.read_metadata(path.read_bytes())
        == meta
        == {
            "source_url": "https://t.test/",
            "license": {"name": "CC BY 4.0"},
            "artist": "Us / Them",
            "description": "Survey, g and r",
        }
    )


def test_a_wide_hero_is_binned_to_at_most_its_side(tmp_path):
    hero.write(_galaxy(tmp_path), 80.0, tmp_path)
    with Image.open(tmp_path / images.HERO_PATH.format(id=7)) as image:
        side = image.size
    # 280″ at 0.5″ binned by 2.
    assert side == (280, 280)


def test_a_hero_is_cut_to_the_images_edge(tmp_path):
    hero.write(_galaxy(tmp_path), 1000.0, tmp_path)
    with Image.open(tmp_path / images.HERO_PATH.format(id=7)) as image:
        side = image.size[0]
    # The images reach 150″ from the centre, less the margin the bilinear
    # samples need; binned by 2.
    assert side == pytest.approx(SIDE / 2 - 5, abs=1)


def test_a_masked_core_is_white_and_a_capped_edge_the_sky(tmp_path):
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    r = np.full((SIDE, SIDE), 0.01) + np.exp(-np.hypot(x - 300, y - 300) * PIXEL / 10)
    bits = np.zeros((SIDE, SIDE), int)
    # A core 40 pixels wide that every exposure masks (ALLMASK_R), so it
    # holds no light: a bright star's, at the galaxy's centre.
    r[280:320, 280:320] = 0.0
    bits[280:320, 280:320] = 0x40
    # A capped row along the bottom edge, among the sky.
    r[0:2, :] = 10.0
    bits[0:2, :] = 0x4
    # Cut to the images' edge and binned by 2.
    picture = hero.picture(_galaxy(tmp_path, bits, r), 1000.0)
    centre = picture[150, 150].astype(int)
    assert centre.min() > 200
    # The image is north up: its bottom rows are the last.
    edge = picture[-1].astype(int)
    assert edge.max() < 60


@pytest.mark.parametrize("rows", [slice(3, 6), slice(6, 9)])
def test_a_patch_and_its_fringe_take_the_light_about_them_smoothly(rows):
    # Red rises from west to east; a patch of noise (at the south edge, or
    # not) with a blue fringe pixel beside it.
    rgb = np.full((9, 9, 3), 0.5, np.float32)
    rgb[..., 0] = np.linspace(0.1, 0.9, 9)
    expected = rgb.copy()
    rgb[rows, 3:6] = (1.0, 0.0, 0.2)
    rgb[rows.start + 1, 2] = (0.0, 0.0, 1.0)
    holes = np.zeros((9, 9), bool)
    holes[rows, 3:6] = True
    assert hero._filled(rgb, holes) == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize("turn", [0.0, 35.0])
@pytest.mark.parametrize("reach", [40.0, 120.0, 1000.0])
def test_every_hero_pixel_is_sampled_from_the_images(
    tmp_path, monkeypatch, turn, reach
):
    sampled = []
    sample = images._sample

    def checked(*args):
        sampled.append(sample(*args))
        return sampled[-1]

    monkeypatch.setattr(images, "_sample", checked)
    hero.picture(_galaxy(tmp_path, turn=turn), reach)
    assert sampled and all(np.isfinite(s).all() for s in sampled)
