"""Tests for the defect checks of a baked map (`image_checks`)."""

import json

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from space_map_data.extrasolar.galaxies import image_checks, images

SIDE = 300
PIXEL_ARCSEC = 1.0
SCALE_ARCSEC = 30.0
REACH = 100.0


def _mosaic(tmp_path, r=None, g=None, bits=None) -> dict:
    """A gnomonic mosaic of a face-on exponential disc (nanomaggies per
    pixel), north up and east left, as `legacy.mosaic` writes it, in a new
    directory of `tmp_path`."""
    directory = tmp_path / f"m{len(list(tmp_path.iterdir()))}"
    directory.mkdir()
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [150.0, 20.0]
    wcs.wcs.crpix = [SIDE / 2 + 0.5, SIDE / 2 + 0.5]
    wcs.wcs.cd = np.array([[-1, 0], [0, 1]]) * PIXEL_ARCSEC / 3600
    y, x = np.mgrid[0:SIDE, 0:SIDE] - (SIDE / 2 - 0.5)
    disc = (50 * np.exp(-np.hypot(x, y) * PIXEL_ARCSEC / SCALE_ARCSEC)).astype(
        np.float32
    )
    planes = {
        "r": disc if r is None else r(disc, x, y),
        "g": disc * 0.6 if g is None else g(disc * 0.6, x, y),
        "maskbits": np.zeros((SIDE, SIDE), np.int16) if bits is None else bits,
    }
    out = {}
    for band, plane in planes.items():
        out[band] = directory / f"{band}.fits"
        fits.PrimaryHDU(plane, wcs.to_header()).writeto(out[band])
    return out


META = {
    "half_arcsec": [REACH * images.MAP_EDGE] * 2,
    "position_angle": 0.0,
    "axis_ratio": 1.0,
    "rest_gr": 0.6,
    "v_mag": 10.0,
}
FIELD = {"missing": [], "region": "south", "r26_arcsec": REACH, "centre": (150.0, 20.0)}


def _kinds(flags: list[dict]) -> list[str]:
    return [f["kind"] for f in flags]


def test_a_clean_disc_has_no_flag(tmp_path):
    assert image_checks.check(_mosaic(tmp_path), META, FIELD, None, 0.01) == []


def test_the_field_flags_missing_bricks_and_mixed_regions(tmp_path):
    field = FIELD | {"missing": ["0001m010"], "region": "mixed"}
    flags = image_checks.check(_mosaic(tmp_path), META, field, None, 0.01)
    assert _kinds(flags) == ["missing-brick", "mixed"]
    assert flags[0]["detail"] == "0001m010"


def test_holes_outside_the_star_masks(tmp_path):
    def holed(plane, x, y):
        return np.where((x > 20) & (x < 60) & (y > 20) & (y < 80), np.nan, plane)

    flags = image_checks.check(_mosaic(tmp_path, r=holed), META, FIELD, None, 0.01)
    assert _kinds(flags) == ["holes"]
    assert flags[0]["detail"].startswith("r:")
    # The same pixels under a star mask are no hole.
    bits = np.zeros((SIDE, SIDE), np.int16)
    bits[170:230, 170:210] = 0x2
    flags = image_checks.check(
        _mosaic(tmp_path, r=holed, bits=bits), META, FIELD, None, 0.01
    )
    assert flags == []


def test_a_sharp_step_is_a_seam_and_a_gradient_is_not(tmp_path):
    def stepped(plane, x, y):
        return np.where(y > 40, plane * 1.6, plane)

    flags = image_checks.check(_mosaic(tmp_path, r=stepped), META, FIELD, None, 0.01)
    (seam,) = [f for f in flags if f["kind"] == "seam"]
    assert seam["detail"].endswith("N of the centre") and "Dec" in seam["detail"]

    def graded(plane, x, y):
        return plane * np.clip(1 + (y - 10) / 60, 1, 1.6)

    flags = image_checks.check(_mosaic(tmp_path, r=graded), META, FIELD, None, 0.01)
    assert "seam" not in _kinds(flags)


def test_a_dark_ring_is_over_subtraction(tmp_path):
    def ring(plane, x, y):
        radius = np.hypot(x, y)
        return np.where((radius > 60) & (radius < 80), plane - 5, plane)

    flags = image_checks.check(_mosaic(tmp_path, r=ring), META, FIELD, None, 0.01)
    assert "over-subtraction" in _kinds(flags)


def test_the_atlas_flags_a_flux_deficit_and_a_colour(tmp_path):
    # SGA-2020's V is 1 mag brighter than the map's, its g - r 0.2 redder.
    g = 9.0 - 0.045 + 0.629 * 0.8
    atlas = image_checks.Atlas(g, g - 0.8)
    flags = image_checks.check(_mosaic(tmp_path), META, FIELD, atlas, 0.01)
    assert _kinds(flags) == ["flux-deficit", "colour"]
    assert flags[0]["value"] == pytest.approx(1.0, abs=1e-6)
    # SGA-2020's −1 is no magnitude.
    none = image_checks.Atlas(-1.0, -1.0)
    assert image_checks.check(_mosaic(tmp_path), META, FIELD, none, 0.01) == []


def test_a_colour_out_of_bounds(tmp_path):
    flags = image_checks.check(
        _mosaic(tmp_path), META | {"rest_gr": 1.3}, FIELD, None, 0.01
    )
    assert _kinds(flags) == ["colour"]


def test_rings_with_no_pixel_are_no_drop(tmp_path):
    # An R26 of 3″ would give rings of 0.3″, most of them with no pixel.
    flags = image_checks.check(
        _mosaic(tmp_path), META, FIELD | {"r26_arcsec": 3.0}, None, 0.01
    )
    assert "over-subtraction" not in _kinds(flags)


def test_a_ring_that_falls_to_the_sky_is_a_finite_drop(tmp_path):
    noise = np.random.default_rng(1).normal(0, 0.05, (SIDE, SIDE))

    def faded(plane, x, y):
        radius = np.hypot(x, y)
        inside = (radius < 60) | ((radius >= 80) & (radius < REACH))
        return (np.where(inside, plane, 0) + noise).astype(np.float32)

    flags = image_checks.check(_mosaic(tmp_path, r=faded), META, FIELD, None, 0.01)
    drops = [f for f in flags if f["detail"].startswith("r falls")]
    assert drops and drops[0]["detail"].endswith("at 60″")
    # Every value is finite, so the bake's records stay standard JSON.
    json.dumps(flags, allow_nan=False)
