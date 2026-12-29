"""A galaxy's hero picture: the sky about it in its survey's g and r, as a
photograph shows it, for its page (`docs/export-format/extrasolar.md`,
Images).

The bake writes it beside the galaxy's card in the image tree, at
`images.HERO_PATH`, from the g and r images that the map was baked from. It
is a square of 2 × FRAME map radii about the galaxy's centre, cut to fit in
the images, resampled north up and east left at HERO_SIDE pixels at most: a
smaller cut keeps its native pixel. The colour is red r, green the mean of g
and r, blue g, each on the r zero point and weighted by COLOUR_WEIGHTS, on
an asinh stretch of their mean (Lupton et al. 2004) from the median of the
picture (the sky) to its WHITE_QUANTILE. Pixels saturated or masked in g
or r (`images.DEFECT_MASKBITS`), and the pixels next to them, are filled
smoothly from the pixels about them: white in a star's core, the sky along
a capped edge. Its metadata, in EXIF as `export/images.py` writes a
Commons picture's, credits the survey as the map does.
"""

from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales
from scipy import ndimage, sparse
from scipy.sparse import linalg as splinalg

from space_map_data.extrasolar.galaxies import images

HERO_SIDE = 512
FRAME = 1.75
# r, (g + r) / 2 and g: a two-band picture reads too red without them.
COLOUR_WEIGHTS = (1.0, 1.05, 1.35)
WHITE_QUANTILE = 99.7
STRETCH = 8.0
GAMMA = 0.9
QUALITY = 85


def write(galaxy: images.Galaxy, reach_arcsec: float, root: Path) -> dict:
    """Write the hero picture of a galaxy whose map reaches `reach_arcsec`
    under the image tree `root`; returns its metadata."""
    survey = galaxy.survey
    meta = {
        "source_url": survey.url,
        "license": {"name": survey.license},
        "artist": survey.credit,
        "description": f"{survey.name}, g and r",
    }
    images.save_webp(
        picture(galaxy, reach_arcsec),
        meta,
        root / images.HERO_PATH.format(id=galaxy.id),
        quality=QUALITY,
        method=6,
    )
    return meta


def picture(galaxy: images.Galaxy, reach_arcsec: float) -> np.ndarray:
    """The hero picture as 8-bit RGB, north up."""
    pixel, spread, edge = _grid(galaxy)
    half = min(FRAME * reach_arcsec, edge / spread)
    factor = max(1, int(np.ceil(2 * half / pixel / HERO_SIDE)))
    # `read_binned` drops up to a binned pixel at the window's far edges, and
    # a bilinear sample needs the pixel centres about it.
    margin = 2 * factor * pixel
    half = min(half, (edge - margin) / spread)
    side = min(HERO_SIDE, max(1, round(2 * half / (pixel * factor))))
    # Row 0 is north and column 0 east, at the centres of `side` steps.
    steps = (np.arange(side) + 0.5) * (2 * half / side) - half
    north, east = np.meshgrid(-steps, -steps, indexing="ij")
    box = (galaxy.ra, galaxy.dec, half * spread + margin)

    def band(path: Path, reduce: str = "mean") -> np.ndarray:
        binned = images.read_binned(path, factor, reduce, box)
        data = binned.data
        if reduce == "any":
            data = ((data & images.DEFECT_MASKBITS) != 0).astype(np.float32)
        return images._sample(data, binned.wcs, galaxy.ra, galaxy.dec, east, north)

    g = band(galaxy.images["g"])
    r = band(galaxy.images["r"])
    g = g * np.float32(
        10 ** (0.4 * (galaxy.zero_points["r"] - galaxy.zero_points["g"]))
    )
    defects = np.zeros(r.shape, bool)
    if galaxy.maskbits is not None:
        defects = band(galaxy.maskbits, "any") > 0
    weights = np.array(COLOUR_WEIGHTS, np.float32)
    rgb = np.stack([r, (g + r) / 2, g], -1) * weights
    light = rgb.mean(-1)
    clean = ~defects & np.isfinite(light)
    sky = float(np.median(light[clean]))
    white = float(np.percentile(light[clean], WHITE_QUANTILE))
    lift = np.clip(np.nan_to_num(light - sky), 0, None)
    span = max(white - sky, 1e-12)
    gain = np.arcsinh(STRETCH * lift / span) / np.arcsinh(STRETCH)
    scaled = np.nan_to_num(np.clip(rgb - sky, 0, None))
    scaled *= (gain / np.where(lift > 0, lift, 1))[..., None]
    out = _filled(np.clip(scaled, 0, 1), defects)
    return (out**GAMMA * 255).astype(np.uint8)


def _filled(rgb: np.ndarray, holes: np.ndarray) -> np.ndarray:
    """`rgb` with its hole pixels, grown by a pixel, filled smoothly from the
    pixels around them: each the mean of its four neighbours (Laplace's
    equation). The pixels next to a saturated core are saturated in one band
    but not flagged, so their hues are noise."""
    grown = ndimage.binary_dilation(holes, np.ones((3, 3), bool))
    count = int(grown.sum())
    if not count or grown.all():
        return rgb
    ny, nx = grown.shape
    index = np.full(grown.shape, -1)
    index[grown] = np.arange(count)
    ys, xs = np.nonzero(grown)
    rows, cols = [], []
    degree = np.zeros(count)
    given = np.zeros((count, rgb.shape[-1]))
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        y, x = ys + dy, xs + dx
        inside = (y >= 0) & (y < ny) & (x >= 0) & (x < nx)
        degree += inside
        at = np.nonzero(inside)[0]
        other = index[y[at], x[at]]
        hole = other >= 0
        rows.append(at[hole])
        cols.append(other[hole])
        np.add.at(given, at[~hole], rgb[y[at[~hole]], x[at[~hole]]])
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    laplace = sparse.csr_matrix(
        (np.full(len(rows), -1.0), (rows, cols)), shape=(count, count)
    ) + sparse.diags(degree)
    out = rgb.copy()
    out[grown] = np.clip(splinalg.spsolve(laplace.tocsc(), given), 0, 1)
    return out


def _grid(galaxy: images.Galaxy) -> tuple[float, float, float]:
    """The images' native pixel (arcsec); how far along their grid the
    corners of a north-up square go, as a share of its half side (1 on a
    north-up grid, √2 at 45°); and the distance from the galaxy's centre to
    their nearest edge along it (arcsec)."""
    with fits.open(galaxy.images["r"], memmap=True) as hdus:
        hdu = images._image_hdu(hdus)
        ny, nx = hdu.shape
        wcs = WCS(hdu.header)
    pixel = float(np.mean(proj_plane_pixel_scales(wcs)) * 3600)
    x, y = wcs.all_world2pix(galaxy.ra, galaxy.dec, 0)
    unit = 60.0
    corners = images.unstandard(
        np.array([unit, unit, -unit, -unit]),
        np.array([unit, -unit, unit, -unit]),
        galaxy.ra,
        galaxy.dec,
    )
    cx, cy = wcs.all_world2pix(*corners, 0)
    spread = float(max(np.abs(cx - x).max(), np.abs(cy - y).max()) * pixel / unit)
    edge = float(min(x, nx - 1 - x, y, ny - 1 - y) * pixel)
    return pixel, spread, edge
