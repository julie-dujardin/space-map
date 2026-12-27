"""The field of a galaxy mosaicked from Legacy Surveys bricks (`galaxies/legacy.py`)."""

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from space_map_data.extrasolar.galaxies import images, legacy
from tests.extrasolar.test_galaxy_sdss import crash_writing

RA, DEC = 150.0, 30.0
# Two bricks of 120 native pixels side by side in RA, each reaching 10 past its
# primary area, which ends at RA 150.
SIDE = 140
HALF_DEG = 60 * legacy.NATIVE_ARCSEC / 3600


def _brick_wcs(ra: float) -> WCS:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, DEC]
    wcs.wcs.crpix = [SIDE / 2 + 0.5, SIDE / 2 + 0.5]
    wcs.wcs.cd = np.array([[-1, 0], [0, 1]]) * legacy.NATIVE_ARCSEC / 3600
    return wcs


def _write(path, data, wcs) -> None:
    path.parent.mkdir(exist_ok=True)
    fits.HDUList(
        # Lossless: quantized floats would blur the constant levels.
        [fits.PrimaryHDU(), fits.CompImageHDU(data, wcs.to_header(), quantize_level=0)]
    ).writeto(path)


@pytest.fixture
def bricks(tmp_path):
    span = HALF_DEG / np.cos(np.radians(DEC))
    names = ["east", "west"]
    centres = [RA + span, RA - span]
    Table(
        {
            "BRICKNAME": names,
            "RA1": [RA, RA - 2 * span],
            "RA2": [RA + 2 * span, RA],
            "DEC1": [DEC - HALF_DEG] * 2,
            "DEC2": [DEC + HALF_DEG] * 2,
        }
    ).write(tmp_path / legacy.BRICKS)
    for name, ra, level in zip(names, centres, (2.0, 2.0), strict=True):
        wcs = _brick_wcs(ra)
        image = np.full((SIDE, SIDE), level, np.float32)
        invvar = np.ones((SIDE, SIDE), np.float32)
        bits = np.zeros((SIDE, SIDE), np.int16)
        if name == "east":
            # A saturated nucleus: a constant with no weight.
            image[68:72, 116:120] = 10.0
            invvar[68:72, 116:120] = 0
            bits[68:72, 116:120] = 0x8
        for band in legacy.BANDS:
            _write(legacy.brick_file(tmp_path, name, f"image-{band}"), image, wcs)
            _write(legacy.brick_file(tmp_path, name, f"invvar-{band}"), invvar, wcs)
        _write(legacy.brick_file(tmp_path, name, "maskbits"), bits, wcs)
        ras, decs = wcs.all_pix2world([30, 60, 100], [70, 70, 70], 0)
        Table(
            {
                "brick_primary": [True, True, False],
                "type": ["PSF", "SER", "PSF"],
                "ra": ras,
                "dec": decs,
                "ref_cat": ["G3", "", ""],
                "parallax": [5.0, 0.0, 0.0],
                "parallax_ivar": [4.0, 0.0, 0.0],
                "pmra": [0.0] * 3,
                "pmra_ivar": [0.0] * 3,
                "pmdec": [0.0] * 3,
                "pmdec_ivar": [0.0] * 3,
                "gaia_phot_g_mean_mag": [15.0, 0.0, 0.0],
                "flux_r": [100.0, 50.0, 10.0],
            }
        ).write(legacy.brick_file(tmp_path, name, "tractor"))
    return tmp_path, names


def test_bricks_join_on_the_galaxy_grid(bricks, tmp_path):
    root, names = bricks
    paths = legacy.mosaic(root, names, RA, DEC, 15.0, tmp_path / "out")
    with fits.open(paths["r"]) as hdus:
        r, header = hdus[0].data, hdus[0].header
    assert header["MAGZERO"] == legacy.ZERO_POINT
    assert r.shape == (115, 115)
    # Both bricks fill the field with no seam; the masked nucleus is NaN.
    hole = ~np.isfinite(r)
    assert 4 <= hole.sum() <= 25
    np.testing.assert_allclose(r[~hole], 2.0, atol=1e-5)
    with fits.open(paths["maskbits"]) as hdus:
        bits = hdus[0].data
    # Bilinear sampling spreads the hole up to a pixel past the bits.
    assert hole[(bits & 0x8) != 0].all()


def test_a_mosaic_is_kept_for_its_field_and_bricks(bricks, tmp_path):
    root, names = bricks
    out = tmp_path / "out"
    first = legacy.mosaic(root, names, RA, DEC, 15.0, out)
    built = first["r"].stat().st_mtime_ns
    assert legacy.mosaic(root, names[::-1], RA, DEC, 15.0, out) == first
    assert first["r"].stat().st_mtime_ns == built
    # Another field, or another brick list, builds it again.
    legacy.mosaic(root, names, RA, DEC, 12.0, out)
    with fits.open(first["r"]) as hdus:
        assert hdus[0].data.shape == (92, 92)
    legacy.mosaic(root, names[:1], RA, DEC, 12.0, out)
    with fits.open(first["r"]) as hdus:
        assert np.isnan(hdus[0].data[:, -10:]).all()


@pytest.mark.parametrize(("max_side", "factor"), [(1000, 1), (40, 2), (26, 3)])
def test_a_mosaic_reads_only_the_part_of_a_brick_under_the_field(
    tmp_path, monkeypatch, max_side, factor
):
    side = 300
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [RA, DEC]
    wcs.wcs.crpix = [side / 2 + 0.5, side / 2 + 0.5]
    wcs.wcs.cd = np.array([[-1, 0], [0, 1]]) * legacy.NATIVE_ARCSEC / 3600
    half = 0.45 * side * legacy.NATIVE_ARCSEC / 3600
    span = half / np.cos(np.radians(DEC))
    Table(
        {
            "BRICKNAME": ["b"],
            "RA1": [RA - span],
            "RA2": [RA + span],
            "DEC1": [DEC - half],
            "DEC2": [DEC + half],
        }
    ).write(tmp_path / legacy.BRICKS)
    rng = np.random.default_rng(3)
    for band in legacy.BANDS:
        image = rng.normal(1, 0.5, (side, side)).astype(np.float32)
        invvar = (rng.random((side, side)) > 0.05).astype(np.float32)
        for kind, data in (("image", image), ("invvar", invvar)):
            path = legacy.brick_file(tmp_path, "b", f"{kind}-{band}")
            path.parent.mkdir(exist_ok=True)
            fits.HDUList(
                [
                    fits.PrimaryHDU(),
                    fits.CompImageHDU(
                        data, wcs.to_header(), quantize_level=0, tile_shape=(16, 16)
                    ),
                ]
            ).writeto(path)
    bits = rng.integers(0, 1 << 12, (side, side)).astype(np.int32)
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.CompImageHDU(bits, wcs.to_header(), tile_shape=(16, 16)),
        ]
    ).writeto(legacy.brick_file(tmp_path, "b", "maskbits"))
    monkeypatch.setattr(legacy, "MAX_SIDE", max_side)
    # A field off the brick's centre, a fraction of its side.
    ra, dec = RA + 20 / 3600, DEC - 15 / 3600

    def planes(out):
        paths = legacy.mosaic(tmp_path, ["b"], ra, dec, 10.0, out)
        return {name: fits.getdata(path) for name, path in paths.items()}

    windows = []
    window = legacy._window
    monkeypatch.setattr(
        legacy, "_window", lambda *a: windows.append(window(*a)) or windows[-1]
    )
    cropped = planes(tmp_path / "cropped")
    rows, cols = windows[0]
    assert legacy.grid(ra, dec, 10.0)[2] == factor
    assert 0 < rows.start and rows.stop < side // factor
    assert 0 < cols.start and cols.stop < side // factor
    whole = (slice(0, side // factor), slice(0, side // factor))
    monkeypatch.setattr(legacy, "_window", lambda *a: whole)
    for name, plane in planes(tmp_path / "whole").items():
        np.testing.assert_array_equal(cropped[name], plane)


def test_a_bin_keeps_its_flux_over_a_masked_pixel():
    values = np.array([[1.0, 1.0, 5.0, 5.0], [1.0, 9.0, 5.0, 5.0]])
    valid = np.array([[True, True, False, False], [True, False, False, False]])
    np.testing.assert_allclose(legacy._binned(values, valid, 2), [[4.0, np.nan]])


def test_an_unknown_brick_is_refused(bricks):
    root, names = bricks
    assert legacy._bounds(root, names)["east"][1] > RA
    with pytest.raises(KeyError, match="north"):
        legacy._bounds(root, [*names, "north"])


def test_table_columns_from_the_raw_rows(tmp_path):
    columns = [
        fits.Column("flag", "L", array=[True, False]),
        fits.Column("kind", "3A", array=["PSF", "RE"]),
        fits.Column("ra", "D", array=[1.5, -2.25]),
    ]
    fits.BinTableHDU.from_columns(columns).writeto(tmp_path / "t.fits")
    found = legacy._columns(tmp_path / "t.fits", ["flag", "kind", "ra"])
    assert found["flag"].tolist() == [True, False]
    assert np.char.strip(found["kind"].astype(str)).tolist() == ["PSF", "RE"]
    assert found["ra"].tolist() == [1.5, -2.25]
    fits.BinTableHDU.from_columns([fits.Column("ra", "D", array=np.zeros(0))]).writeto(
        tmp_path / "empty.fits"
    )
    assert legacy._columns(tmp_path / "empty.fits", ["ra"])["ra"].shape == (0,)
    # The raw rows hold a scaled column's stored values, not its values.
    fits.BinTableHDU.from_columns(
        [fits.Column("n", "J", bzero=32768, array=[1, 2])]
    ).writeto(tmp_path / "scaled.fits")
    with pytest.raises(ValueError, match="scaled"):
        legacy._columns(tmp_path / "scaled.fits", ["n"])


def test_sources_by_kind(bricks):
    root, names = bricks
    found = legacy.sources(
        [legacy.brick_file(root, n, "tractor") for n in names], RA, DEC, 60.0
    )
    # Per brick: the Gaia star by its parallax; the galaxy and the second
    # brick's copy are left out.
    assert found[:, 3].tolist() == [images.STAR, images.STAR]
    assert found[:, 2].tolist() == [15.0, 15.0]


def test_a_mosaic_cut_short_is_built_again(bricks, tmp_path, monkeypatch):
    root, names = bricks
    out = tmp_path / "out"
    # maskbits is the last file written.
    crash_writing(monkeypatch, "maskbits")
    with pytest.raises(RuntimeError, match="killed"):
        legacy.mosaic(root, names, RA, DEC, 15.0, out)
    monkeypatch.undo()
    paths = legacy.mosaic(root, names, RA, DEC, 15.0, out)
    with fits.open(paths["maskbits"]) as hdus:
        assert hdus[0].data.shape == (115, 115)
