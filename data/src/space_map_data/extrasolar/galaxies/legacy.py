"""The g and r images of a galaxy's field, mosaicked from Legacy Surveys bricks.

A data release of the Legacy Surveys (`legacy-dr11` in the galaxy-structure
manifest) cuts the sky into bricks of 0.25° in declination. Each brick has
a coadd per band in nanomaggies (AB zero point 22.5), its inverse variance,
its `maskbits`, and a Tractor catalogue of the sources in it, stored in the
folder of the brick's first three digits (`brick_file`). A brick's primary
area is the box RA1 to RA2, DEC1 to DEC2 of `survey-bricks.fits.gz`; the
coadds reach a little past it.

`mosaic` resamples the bricks onto one gnomonic grid centred on the galaxy,
north up, east left. Each pixel takes the brick whose primary area holds its
centre. A brick is first binned to the grid's pixel (BIN_FACTORS), its
flux summed, then sampled bilinearly. A pixel that no exposure covers, or that every exposure
masks (inverse variance 0), is NaN in its band. The coadd holds a constant
there, such as the 10 nanomaggies over a saturated nucleus. `maskbits` is
the brick's, taken from the nearest binned pixel, ORed over each bin. Each
file's MOSAIC card is a hash of the field and its bricks: a mosaic of
another field or another brick list is built again.

`sources` reads the Tractor rows of the field as the source rows of
`images.bake`: each primary source's position, its magnitude (Gaia G where
it has one, else r) and its kind, `images.STAR` by its astrometry or
`images.POINT`.
"""

import functools
import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage

from space_map_data.extrasolar.galaxies import images

logger = logging.getLogger(__name__)

BRICKS = "survey-bricks.fits.gz"
NATIVE_ARCSEC = 0.262
ZERO_POINT = 22.5
# Bins that divide a brick.
BIN_FACTORS = (1, 2, 3, 4, 5, 6, 8, 9, 10, 12)
# The grid's side, at most, in pixels.
MAX_SIDE = 8192
BANDS = ("g", "r")
# The files of a brick that `mosaic` and `sources` read.
BRICK_FILES = (
    *(f"{kind}-{band}" for kind in ("image", "invvar") for band in BANDS),
    "maskbits",
    "tractor",
)
_TRACTOR_COLUMNS = (
    "brick_primary",
    "type",
    "ra",
    "dec",
    "ref_cat",
    "parallax",
    "parallax_ivar",
    "pmra",
    "pmra_ivar",
    "pmdec",
    "pmdec_ivar",
    "gaia_phot_g_mean_mag",
    "flux_r",
)


def brick_file(root: Path, brick: str, file: str) -> Path:
    """A brick's coadd `file` (`image-g`, `maskbits`, ...) or, for `tractor`,
    its catalogue."""
    name = (
        f"tractor-{brick}.fits"
        if file == "tractor"
        else f"legacysurvey-{brick}-{file}.fits.fz"
    )
    return root / brick[:3] / name


def absent_bricks(root: Path, bricks: Sequence[str]) -> list[str]:
    """The `bricks` that lack one of BRICK_FILES under `root`."""
    return [
        b
        for b in bricks
        if not all(brick_file(root, b, f).exists() for f in BRICK_FILES)
    ]


@functools.cache
def _boxes(root: Path) -> tuple[np.ndarray, np.ndarray]:
    """The brick names of BRICKS in sorted order and their primary boxes."""
    with fits.open(root / BRICKS, memmap=True) as hdus:
        table = hdus[1].data
        names = np.char.strip(np.asarray(table["BRICKNAME"]).astype(str))
        box = np.stack(
            [np.asarray(table[c], float) for c in ("RA1", "RA2", "DEC1", "DEC2")], 1
        )
    order = np.argsort(names)
    return names[order], box[order]


def _bounds(root: Path, bricks: Sequence[str]) -> dict[str, tuple[float, ...]]:
    names, box = _boxes(root)
    at = np.minimum(np.searchsorted(names, bricks), len(names) - 1)
    unknown = sorted(set(bricks) - set(names[at]))
    if unknown:
        raise KeyError(f"bricks not in {BRICKS}: {', '.join(unknown)}")
    return {
        brick: tuple(float(v) for v in box[k])
        for brick, k in zip(bricks, at, strict=True)
    }


def grid(ra: float, dec: float, half_arcsec: float) -> tuple[WCS, int, int]:
    """The galaxy's grid over a square of `half_arcsec`: its WCS, side and
    bin factor."""
    factor = next(
        (f for f in BIN_FACTORS if 2 * half_arcsec / (NATIVE_ARCSEC * f) <= MAX_SIDE),
        BIN_FACTORS[-1],
    )
    scale = NATIVE_ARCSEC * factor
    side = int(np.ceil(2 * half_arcsec / scale))
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, dec]
    wcs.wcs.crpix = [(side + 1) / 2, (side + 1) / 2]
    wcs.wcs.cd = np.array([[-scale, 0.0], [0.0, scale]]) / 3600
    wcs.wcs.set()
    return wcs, side, factor


def _read(path: Path, rows: slice, cols: slice) -> np.ndarray:
    """A box of a brick's image: only the compressed tiles under it are read."""
    with fits.open(path) as hdus:
        return np.asarray(images._image_hdu(hdus).section[rows, cols])


def _binned(values: np.ndarray, valid: np.ndarray, factor: int) -> np.ndarray:
    """The flux of each bin: the mean of its valid pixels times its pixel
    count, NaN with none."""
    if factor == 1:
        return np.where(valid, values, np.nan).astype(np.float32)
    n = values.shape[0] // factor
    shape = (n, factor, values.shape[1] // factor, factor)
    total = np.where(valid, values, 0).reshape(shape).sum(axis=(1, 3), dtype=np.float64)
    count = valid.reshape(shape).sum(axis=(1, 3))
    with np.errstate(invalid="ignore", divide="ignore"):
        flux = total / count * factor**2
        return np.where(count > 0, flux, np.nan).astype(np.float32)


def _ored(bits: np.ndarray, factor: int) -> np.ndarray:
    if factor == 1:
        return bits.astype(np.int32)
    n = bits.shape[0] // factor
    blocks = bits.astype(np.int32).reshape(n, factor, bits.shape[1] // factor, factor)
    return np.bitwise_or.reduce(np.bitwise_or.reduce(blocks, axis=3), axis=1)


def _inside(ra: np.ndarray, dec: np.ndarray, box: tuple[float, ...]) -> np.ndarray:
    ra1, ra2, dec1, dec2 = box
    turn = (ra - ra1) % 360
    return (turn < (ra2 - ra1) % 360) & (dec >= dec1) & (dec < dec2)


def mosaic(
    root: Path,
    bricks: Sequence[str],
    ra: float,
    dec: float,
    half_arcsec: float,
    out: Path,
) -> dict[str, Path]:
    """The field's g, r and maskbits FITS under `out`, by band (and
    `maskbits`), built from the bricks in `root` unless `out` holds them
    for this field and these bricks. Each file is written whole or not at
    all."""
    key = hashlib.sha256(
        json.dumps([ra, dec, half_arcsec, sorted(bricks)]).encode()
    ).hexdigest()[:16]
    paths = {name: out / f"{name}.fits" for name in (*BANDS, "maskbits")}
    if all(
        path.exists() and fits.getheader(path).get("MOSAIC") == key
        for path in paths.values()
    ):
        return paths
    wcs, side, factor = grid(ra, dec, half_arcsec)
    out.mkdir(parents=True, exist_ok=True)
    planes = {
        name: np.lib.format.open_memmap(
            out / f"{name}.npy",
            "w+",
            np.int32 if name == "maskbits" else np.float32,
            (side, side),
        )
        for name in (*BANDS, "maskbits")
    }
    for name, plane in planes.items():
        plane[:] = 0 if name == "maskbits" else np.nan
    boxes = _bounds(root, bricks)
    for brick in bricks:
        _place(planes, root, brick, boxes[brick], wcs, factor)
        logger.info("%s: brick %s placed", out.name, brick)
    header = wcs.to_header()
    header["BUNIT"] = "nanomaggy"
    header["MAGZERO"] = ZERO_POINT
    header["MOSAIC"] = key
    for name, plane in planes.items():
        partial = out / f"{name}.fits.part"
        fits.PrimaryHDU(np.asarray(plane), header).writeto(partial, overwrite=True)
        partial.replace(paths[name])
        del plane
        (out / f"{name}.npy").unlink()
    return paths


def _window(
    brick_wcs: WCS,
    shape: tuple[int, int],
    wcs: WCS,
    grid: tuple[int, int, int, int],
    factor: int,
) -> tuple[slice, slice]:
    """The rows and columns of a brick binned by `factor` (of `shape`) that
    bilinear samples of the grid's pixels `grid` (x0, x1, y0, y1) read, with
    a margin of 2. The grid's edges are great circles, so they are straight
    in the brick's gnomonic projection too: its corners bound it."""
    x0, x1, y0, y1 = grid
    corners = wcs.all_pix2world(
        np.array([x0, x1 - 1, x0, x1 - 1]), np.array([y0, y0, y1 - 1, y1 - 1]), 0
    )
    bx, by = brick_wcs.all_world2pix(*corners, 0)

    def span(at: np.ndarray, n: int) -> slice:
        at = (at + 0.5) / factor - 0.5
        lo = min(max(int(np.floor(at.min())) - 2, 0), n - 1)
        return slice(lo, max(min(int(np.floor(at.max())) + 3, n), lo + 1))

    return span(by, shape[0]), span(bx, shape[1])


def _place(
    planes: Mapping[str, np.ndarray],
    root: Path,
    brick: str,
    box: tuple[float, ...],
    wcs: WCS,
    factor: int,
) -> None:
    """Sample a brick, binned by `factor`, onto the grid's pixels in its
    primary area. Only the part of the brick under them is read."""
    side = planes["g"].shape[0]
    with fits.open(brick_file(root, brick, "image-r")) as hdus:
        hdu = images._image_hdu(hdus)
        brick_wcs = WCS(hdu.header)
        ny, nx = (n // factor * factor for n in hdu.shape)
    corners = brick_wcs.all_pix2world(
        np.array([0, nx, 0, nx]), np.array([0, 0, ny, ny]), 0
    )
    x, y = wcs.all_world2pix(*corners, 0)
    x0, x1 = max(int(np.floor(x.min())) - 2, 0), min(int(np.ceil(x.max())) + 3, side)
    y0, y1 = max(int(np.floor(y.min())) - 2, 0), min(int(np.ceil(y.max())) + 3, side)
    if x0 >= x1 or y0 >= y1:
        return
    rows, cols = _window(
        brick_wcs, (ny // factor, nx // factor), wcs, (x0, x1, y0, y1), factor
    )
    native = (
        slice(rows.start * factor, rows.stop * factor),
        slice(cols.start * factor, cols.stop * factor),
    )
    binned = {}
    for band in BANDS:
        image = _read(brick_file(root, brick, f"image-{band}"), *native)
        invvar = _read(brick_file(root, brick, f"invvar-{band}"), *native)
        binned[band] = _binned(image, invvar > 0, factor)
        del image, invvar
    bits = _read(brick_file(root, brick, "maskbits"), *native)
    binned["maskbits"] = _ored(bits, factor)
    del bits
    for top in range(y0, y1, 512):
        bottom = min(top + 512, y1)
        yy, xx = np.mgrid[top:bottom, x0:x1]
        world = wcs.all_pix2world(xx.ravel(), yy.ravel(), 0)
        inside = _inside(world[0], world[1], box)
        if not inside.any():
            continue
        bx, by = brick_wcs.all_world2pix(world[0][inside], world[1][inside], 0)
        bx = (bx + 0.5) / factor - 0.5 - cols.start
        by = (by + 0.5) / factor - 0.5 - rows.start
        at_rows, at_cols = yy.ravel()[inside], xx.ravel()[inside]
        for band in BANDS:
            planes[band][at_rows, at_cols] = ndimage.map_coordinates(
                binned[band], [by, bx], order=1, mode="nearest"
            )
        planes["maskbits"][at_rows, at_cols] = ndimage.map_coordinates(
            binned["maskbits"], [by, bx], order=0, mode="nearest"
        )


def _columns(path: Path, names: Sequence[str]) -> dict[str, np.ndarray]:
    """Columns of a FITS binary table, read from its raw rows: astropy's
    FITS_rec costs many times the read for a table of hundreds of columns.
    A logical column comes as bool. The columns must have no scaling."""
    with fits.open(path) as hdus:
        hdu = hdus[1]
        dtype = hdu.columns.dtype.newbyteorder(">")
        offset = hdus.fileinfo(1)["datLoc"]
        rows = hdu.header["NAXIS2"]
        scaled = [
            c for c in names if {hdu.columns[c].bscale, hdu.columns[c].bzero} != {None}
        ]
        if scaled or dtype.itemsize != hdu.header["NAXIS1"]:
            raise ValueError(
                f"{path.name}: scaled columns {scaled} or another row layout"
            )
        logical = {c for c in names if hdu.columns[c].format == "L"}
    # numpy cannot map no bytes.
    raw: np.ndarray = (
        np.memmap(path, dtype, "r", offset, (rows,)) if rows else np.zeros(0, dtype)
    )
    return {c: raw[c] == ord("T") if c in logical else np.array(raw[c]) for c in names}


def sources(
    root: Path, bricks: Sequence[str], ra: float, dec: float, half_arcsec: float
) -> np.ndarray:
    """The primary Tractor sources within the field as source rows of
    `images.bake`: ra, dec (deg), magnitude and kind. Sources that are
    neither a STAR nor a POINT are left out."""
    out = []
    for brick in bricks:
        cols = _columns(brick_file(root, brick, "tractor"), _TRACTOR_COLUMNS)
        east, north = images.standard(cols["ra"], cols["dec"], ra, dec)
        near = cols["brick_primary"] & (np.abs(east) < half_arcsec)
        near &= np.abs(north) < half_arcsec
        cols = {c: v[near] for c, v in cols.items()}
        with np.errstate(invalid="ignore", divide="ignore"):
            parallax = cols["parallax"] * np.sqrt(cols["parallax_ivar"])
            motion = np.hypot(
                cols["pmra"] * np.sqrt(cols["pmra_ivar"]),
                cols["pmdec"] * np.sqrt(cols["pmdec_ivar"]),
            )
            r_mag = ZERO_POINT - 2.5 * np.log10(cols["flux_r"])
        gaia = np.char.strip(cols["ref_cat"].astype(str))
        g_mag = cols["gaia_phot_g_mean_mag"].astype(float)
        has_g = np.isin(gaia, ("G2", "G3")) & (g_mag > 0)
        mag = np.where(has_g, g_mag, r_mag)
        # A Tycho-2 star has no Gaia row in Tractor.
        star = (gaia == "T2") | images.foreground(
            parallax, motion, np.where(has_g, g_mag, np.nan), cols["parallax_ivar"] > 0
        )
        point = np.char.strip(cols["type"].astype(str)) == "PSF"
        kind = np.where(star, images.STAR, np.where(point, images.POINT, 0))
        keep = (kind > 0) & np.isfinite(mag)
        out.append(
            np.stack([cols["ra"], cols["dec"], mag, kind], -1)[keep].astype(float)
        )
    found = np.concatenate(out) if out else np.zeros((0, 4))
    logger.info(
        "%d stars by astrometry and %d other point sources in the field",
        int((found[:, 3] == images.STAR).sum()),
        int((found[:, 3] == images.POINT).sum()),
    )
    return found
