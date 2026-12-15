"""Tests for the SDSS mosaics of large galaxies (`galaxies/sdss.py`)."""

import shutil
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage

from space_map_data.extrasolar.galaxies import images, sdss

RA, DEC = 150.0, 20.0
PA = 30.0
NATIVE = 2.0
NX, NY = 40, 30
STEP = 26
FIELDS = 16
# Six interleaved scanlines, 80″ wide and 74″ apart: run 1 takes the even
# ones, run 2 the odd ones.
ACROSS = [(k - 2.5) * 74.0 for k in range(6)]
SCALE = 30.0
CENTRE = 2.0
BODY = (300.0, 0.5, PA)
CALIB = 0.005


def _sky(k: int, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """The true sky of scanline k: its own level, gradient and change along
    the scan, and its run's change along the scan."""
    trend = 1e-4 if k % 2 == 0 else -2e-4
    return 0.5 + 0.03 * k + 0.01 * (k - 3) * v + (trend + 5e-5 * (k - 2.5)) * u


def _galaxy(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    radius = images.elliptical_radius(east, north, 0.5, PA)
    return CENTRE * np.exp(-radius / SCALE)


def _axes() -> tuple[np.ndarray, np.ndarray]:
    t = np.radians(PA)
    along = np.array([np.sin(t), np.cos(t)])
    return along, np.array([-np.cos(t), np.sin(t)])


def _frame_wcs(k: int, field: int) -> WCS:
    along, across = _axes()
    centre = across * ACROSS[k] + along * (field - (FIELDS - 1) / 2) * STEP * NATIVE
    ra, dec = images.unstandard(np.array([centre[0]]), np.array([centre[1]]), RA, DEC)
    t = np.radians(PA)
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [float(ra[0]), float(dec[0])]
    wcs.wcs.crpix = [(NX + 1) / 2, (NY + 1) / 2]
    wcs.wcs.cd = (
        NATIVE / 3600 * np.array([[-np.cos(t), np.sin(t)], [np.sin(t), np.cos(t)]])
    )
    wcs.wcs.set()
    return wcs


def _write_frame(path, k: int, field: int, band: str) -> None:
    """A frame of scanline k: galaxy and sky, less a pipeline sky that holds
    a third of the galaxy, which ALLSKY stores every 8 pixels."""
    wcs = _frame_wcs(k, field)
    y, x = np.mgrid[0:NY, 0:NX].astype(float)
    east, north = images.standard(*wcs.all_pix2world(x, y, 0), RA, DEC)
    along, _ = _axes()
    u = east * along[0] + north * along[1]
    v = (x - (NX - 1) / 2) / (NX / 2)
    truth = _galaxy(east, north) + _sky(k, u, v)
    gy, gx = np.mgrid[0 : NY + 8 : 8, 0 : NX + 8 : 8].astype(float)
    ge, gn = images.standard(*wcs.all_pix2world(gx, gy, 0), RA, DEC)
    pipeline = (
        _sky(k, ge * along[0] + gn * along[1], (gx - (NX - 1) / 2) / (NX / 2))
        + _galaxy(ge, gn) / 3
    ) / CALIB
    xi, yi = np.arange(NX) / 8, np.arange(NY) / 8
    yy, xx = np.meshgrid(yi, xi, indexing="ij")
    taken = ndimage.map_coordinates(pipeline, [yy, xx], order=1) * CALIB
    header = wcs.to_header()
    header["RUN"], header["CAMCOL"], header["FILTER"] = 1 + k % 2, 1 + k // 2, band
    table = fits.BinTableHDU.from_columns(
        [
            fits.Column(
                "ALLSKY",
                f"{pipeline.size}E",
                dim=f"({pipeline.shape[1]},{pipeline.shape[0]})",
                array=pipeline[None].astype(np.float32),
            ),
            fits.Column("XINTERP", f"{NX}E", array=xi[None].astype(np.float32)),
            fits.Column("YINTERP", f"{NY}E", array=yi[None].astype(np.float32)),
        ]
    )
    fits.HDUList(
        [
            fits.PrimaryHDU((truth - taken).astype(np.float32), header),
            fits.ImageHDU(np.full(NX, CALIB, np.float32)),
            table,
        ]
    ).writeto(path)


@pytest.fixture(scope="module")
def frames_dir(tmp_path_factory):
    root = tmp_path_factory.mktemp("frames")
    for k in range(6):
        run, camcol = 1 + k % 2, 1 + k // 2
        folder = root / str(run) / str(camcol)
        folder.mkdir(parents=True)
        for field in range(FIELDS):
            for band in sdss.BANDS:
                _write_frame(
                    folder / f"frame-{band}-{run:06d}-{camcol}-{field + 11:04d}.fits",
                    k,
                    field,
                    band,
                )
    return root


@pytest.fixture(scope="module")
def built(frames_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("mosaic")
    return sdss.mosaic(frames_dir, RA, DEC, 1, BODY, out)


def test_frames_are_read_by_name(frames_dir):
    found = sdss.frames(frames_dir)
    assert len(found) == 6 * FIELDS * 2
    assert {(f.run, f.camcol) for f in found} == {
        (r, c) for r in (1, 2) for c in (1, 2, 3)
    }
    assert {f.field for f in found} == set(range(11, 11 + FIELDS))


def test_restored_puts_the_pipeline_sky_back(frames_dir):
    path = next(frames_dir.rglob("frame-r-000001-1-0011.fits"))
    light, header = sdss.restored(path)
    wcs = WCS(header)
    y, x = np.mgrid[0:NY, 0:NX].astype(float)
    east, north = images.standard(*wcs.all_pix2world(x, y, 0), RA, DEC)
    along, _ = _axes()
    truth = _galaxy(east, north) + _sky(
        0, east * along[0] + north * along[1], (x - (NX - 1) / 2) / (NX / 2)
    )
    np.testing.assert_allclose(light, truth, atol=1e-5)


def test_the_grid_runs_along_the_scans(frames_dir):
    headers = [fits.getheader(f.path) for f in sdss.frames(frames_dir) if f.band == "r"]
    wcs, shape = sdss.grid(headers, RA, DEC, NATIVE)
    # Along the scans the field spans FIELDS × STEP rows, across it six strips.
    assert shape[0] == pytest.approx(FIELDS * STEP + NY - STEP, abs=3)
    assert shape[1] == pytest.approx((ACROSS[-1] - ACROSS[0]) / NATIVE + NX, abs=3)
    centre = wcs.all_world2pix([[RA, DEC]], 0)[0]
    assert centre == pytest.approx(((shape[1] - 1) / 2, (shape[0] - 1) / 2), abs=1.5)


def test_the_mosaic_holds_the_galaxy_and_no_sky(built):
    with fits.open(built["r"]) as hdus:
        flux = hdus[0].data.astype(float)
        header = hdus[0].header
    wcs = WCS(header)
    y, x = np.mgrid[0 : flux.shape[0], 0 : flux.shape[1]].astype(float)
    east, north = images.standard(*wcs.all_pix2world(x, y, 0), RA, DEC)
    truth = _galaxy(east, north)
    ok = np.isfinite(flux)
    assert ok.mean() > 0.9
    inside = ok & (images.elliptical_radius(east, north, BODY[1], BODY[2]) < BODY[0])
    # The sky's levels, gradients and changes in time are gone to 0.2 % of it.
    # Inside, a grid pixel is the mean of the native pixels that fall in it.
    assert np.abs(flux - truth)[ok & ~inside].max() < 1e-3
    assert np.median(np.abs(flux - truth)[inside]) < 1e-3
    # The galaxy's light is whole: the pipeline's sky took a third of it.
    assert flux[inside].sum() == pytest.approx(truth[inside].sum(), rel=2e-3)
    assert header["MAGZERO"] == sdss.ZERO_POINT
    assert header["SKYRMS"] < 3e-4
    assert header["OVERRMS"] < 3e-4


def test_a_mosaic_of_the_same_inputs_is_kept(frames_dir, built):
    before = built["r"].stat().st_mtime_ns
    again = sdss.mosaic(frames_dir, RA, DEC, 1, BODY, built["r"].parent)
    assert again["r"].stat().st_mtime_ns == before


def _body_flux(path) -> float:
    with fits.open(path) as hdus:
        flux, wcs = hdus[0].data, WCS(hdus[0].header)
    y, x = np.mgrid[0 : flux.shape[0], 0 : flux.shape[1]].astype(float)
    east, north = images.standard(*wcs.all_pix2world(x, y, 0), RA, DEC)
    inside = images.elliptical_radius(east, north, BODY[1], BODY[2]) < BODY[0]
    return float(np.nansum(flux[inside]))


def test_binning_keeps_the_flux(frames_dir, built, tmp_path):
    binned = sdss.mosaic(frames_dir, RA, DEC, 2, BODY, tmp_path)
    assert _body_flux(binned["r"]) == pytest.approx(_body_flux(built["r"]), rel=5e-3)


def test_a_flat_error_at_the_chip_edge_comes_off_and_the_galaxy_stays():
    column = np.broadcast_to(np.linspace(-1.0, 1.0, 400), (300, 400))
    edge = 0.02 * np.exp(-(((column - 0.9) / 0.05) ** 2))
    galaxy = np.zeros(column.shape)
    galaxy[40:260, 150:250] = 5.0
    outside = np.ones(column.shape, bool)
    outside[40:260, 150:250] = False
    out = sdss._flattened(edge + galaxy, column, outside, 100)
    assert np.abs(out - galaxy)[outside].max() < 0.002
    np.testing.assert_allclose(out[150, 200], 5.0)


def crash_writing(monkeypatch, stem: str) -> None:
    """Make the FITS write of `stem` cut its file in half and fail, as a kill
    during the write would."""
    write = fits.PrimaryHDU.writeto

    def cut(self, name, *args, **kwargs):
        write(self, name, *args, **kwargs)
        path = Path(name)
        if path.name.startswith(f"{stem}."):
            with path.open("r+b") as f:
                f.truncate(path.stat().st_size // 2)
            raise RuntimeError("killed")

    monkeypatch.setattr(fits.PrimaryHDU, "writeto", cut)


def test_a_mosaic_cut_short_is_built_again(frames_dir, tmp_path, monkeypatch):
    # r is the last file written.
    crash_writing(monkeypatch, "r")
    with pytest.raises(RuntimeError, match="killed"):
        sdss.mosaic(frames_dir, RA, DEC, 2, BODY, tmp_path)
    monkeypatch.undo()
    paths = sdss.mosaic(frames_dir, RA, DEC, 2, BODY, tmp_path)
    assert paths["r"].stat().st_size == paths["g"].stat().st_size
    assert np.isfinite(fits.getdata(paths["r"])).mean() > 0.9


def test_a_change_of_any_constant_builds_the_mosaic_again(
    frames_dir, built, tmp_path, monkeypatch
):
    for path in built.values():
        shutil.copy(path, tmp_path / path.name)
    before = (tmp_path / "r.fits").stat().st_mtime_ns
    monkeypatch.setattr(sdss, "CLIP_ROUNDS", sdss.CLIP_ROUNDS + 1)
    sdss.mosaic(frames_dir, RA, DEC, 1, BODY, tmp_path)
    assert (tmp_path / "r.fits").stat().st_mtime_ns != before


def test_the_flat_bins_are_native_columns_at_any_binning(
    frames_dir, tmp_path, monkeypatch
):
    seen = []
    flattened = sdss._flattened

    def spy(light, column, outside, bins):
        seen.append(bins)
        return flattened(light, column, outside, bins)

    monkeypatch.setattr(sdss, "_flattened", spy)
    sdss.mosaic(frames_dir, RA, DEC, 2, BODY, tmp_path)
    assert set(seen) == {round(NX / sdss.FLAT_PIXELS)}


def test_a_sparse_flat_bin_takes_its_neighbours_level():
    column = np.broadcast_to(np.linspace(-1.0, 1.0, 400), (300, 400))
    outside = np.ones(column.shape, bool)
    # The bin about column 0.3 has no sky pixels.
    outside[:, 256:264] = False
    out = sdss._flattened(np.full(column.shape, 0.02), column, outside, 50)
    assert np.abs(out).max() < 1e-9


def test_with_no_bin_full_enough_the_light_stays():
    column = np.broadcast_to(np.linspace(-1.0, 1.0, 40), (3, 40))
    light = np.full(column.shape, 0.02)
    out = sdss._flattened(light, column, np.ones(column.shape, bool), 5)
    np.testing.assert_array_equal(out, light)


def test_the_sky_of_a_strip_is_its_model_with_little_memory():
    strips = [
        sdss._Strip(run, camcol, 0, 0, np.zeros((1, 1)), np.zeros((1, 1)))
        for run, camcol in ((1, 1), (2, 1), (1, 2))
    ]
    model = sdss._Model(strips, np.arange(0.0, 1001.0, 100.0), 9)
    x = np.random.default_rng(1).normal(size=model.size)
    rows = np.arange(-20.0, 1020.0)
    v = np.broadcast_to(np.linspace(-1.0, 1.0, 600), (len(rows), 600))
    tracemalloc.start()
    sky = model.evaluate(x, 2, rows, v)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    # The rows' design (`terms`) holds about 450 bytes a pixel.
    assert peak < 80 * v.size
    u = np.broadcast_to(rows[:, None], v.shape)
    cols, weights = model.terms(np.full(v.size, 2), u.ravel(), v.ravel())
    np.testing.assert_allclose(sky.ravel(), (x[cols] * weights).sum(-1), atol=1e-12)


def test_the_fit_counts_the_blocks_of_its_last_solve(monkeypatch):
    monkeypatch.setattr(sdss, "CLIP_ROUNDS", 0)
    strips = [sdss._Strip(1, 1, 0, 0, np.zeros((1, 1)), np.zeros((1, 1)))]
    model = sdss._Model(strips, np.array([0.0, 100.0]), 2)
    rng = np.random.default_rng(2)
    value = 1.0 + rng.normal(0, 0.01, 200)
    value[0] = 100.0
    sky = sdss._Rows(
        [np.zeros(200, int)],
        [rng.uniform(0, 100, 200)],
        [rng.uniform(-1, 1, 200)],
        value,
    )
    empty = np.zeros(0)
    overlap = sdss._Rows([empty.astype(int)] * 2, [empty] * 2, [empty] * 2, empty)
    # One solve over every block: the outlier is clipped only after it.
    assert sdss.fit_sky(strips, model, sky, overlap).sky_rows == 200


def test_a_frame_on_disk_twice_is_refused(frames_dir, tmp_path):
    shutil.copytree(frames_dir, tmp_path, dirs_exist_ok=True)
    one = next(tmp_path.rglob("frame-g-000001-1-0011.fits"))
    shutil.copy(one, one.with_name(one.name + ".bz2"))
    with pytest.raises(ValueError, match="SDSS frame twice"):
        sdss.frames(tmp_path)


def test_no_frames_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no SDSS frames under"):
        sdss.mosaic(tmp_path, RA, DEC, 1, BODY, tmp_path / "out")
