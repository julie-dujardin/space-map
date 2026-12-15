"""Dust maps of galaxy discs for the level-2 bake (`images.Dust`), and the
height of each disc's dust layer (`images.transmission`).

A map gives A_V on the sky: the V extinction by the galaxy's own dust along
Earth's line of sight through the whole disc (the full column). The bake
takes it into the card's face-on frame. A galaxy takes the first source that
holds it (`dust`), from the `galaxy-structure` manifest. A KFdust or z0MGS
map is the galaxy's whose PGC number z0MGS_Dust's table (Z0MGS_TABLE) gives
the map's name. A map that the table does not name is the galaxy's nearest
its centre, within MATCH_ARCSEC.

- M 31: Sun et al. 2026, from PHAT and PHAST stars, inside their footprint
  and outside CROWDED_ARCSEC of the centre. Their A_V is the median of the
  upper half of each pixel's stars, with the Galactic foreground in it:
  M31_FOREGROUND_AV (Wang et al. 2025, as Sun et al. 2026 give it) comes
  off, and the layer's share of the column at that quantile (`upper_half`)
  is divided out. Elsewhere Draine et al. 2014's dust mass, as A_V by their
  eq. 7 (DL07_AV), scaled to Sun's map at the footprint's edge (`_m31`).
  The two blend over SEAM_ARCSEC inside that edge.
- M 33: Wang 2026's merged map. Its A_V is the trimmed mean extinction of
  red giants, which lie within the dust layer. For a layer symmetric about
  the mid-plane that mean is half the column.
- KFdust (Aniano et al. 2020): the dust mass renormalised to the Planck
  quasar reddening (their eq. 13–14), as A_V by DL07_AV.
- z0MGS_Dust (Chastenet et al. 2025): the dust mass of the Draine & Li
  (2007) model, as the files hold it, renormalised as KFdust is from the
  map's own U_min.

Draine's and KFdust's masses hold only where the dust is bright enough
(DRAINE_LEAST_LUMINOSITY, KFdust's galaxy mask). Next to that region the
mass is from the dust luminosity (`_extended`).

The dust layer: stars and dust each fall off exponentially with height over
the mid-plane, the dust with a scale height `height_ratio` times the stars'.
M 31: 238 pc over 538 pc (Tempel et al. 2010, as Viaene et al. 2017 set
them); M 33: 160 pc over 190 pc (Thirlwall et al. 2020); else HEIGHT_RATIO,
the mean over 12 edge-on spirals of De Geyter et al. (2014), which agrees
with Xilouris et al. (1999) and Bianchi (2007). None of these papers fits
a height to M 31 or M 33 itself: each fixed it from such edge-on fits.
"""

import functools
import gzip
import io
import itertools
import logging
import tarfile
from collections.abc import Callable
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales
from cdshealpix import ring
from scipy import ndimage

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.images import Dust
from space_map_data.skycultures.licences import combined
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

ROOT = SOURCES_CATALOGUES_DIR / "galaxy-structure"
M31_PGC = 2557
M33_PGC = 5818
DRAINE_FILE = "M31_S350_110_SSS_110_Model_All_SurfBr_{}.fits.gz"
SUN_FILE = "M31_AV_map_PHAT_PHAST.fits"
# z0MGS_Dust's galaxies: their names (GALNAME) and PGC numbers (PGCNAME).
Z0MGS_TABLE = "herschel_table_delivery_v3.dat"
# Sun et al.'s HEALPix grid (Galactic, RING).
SUN_NSIDE = 131072

# A_V per M☉ kpc⁻² of dust in the Draine & Li (2007) model (Draine et al. 2014, eq. 7).
DL07_AV = 0.74e-5
# The Galactic foreground in Sun et al.'s A_V toward M 31 (Wang et al. 2025).
M31_FOREGROUND_AV = 0.185
# Sun et al.: values within about 3′ of M 31's centre are uncertain (crowding).
CROWDED_ARCSEC = 180.0
SEAM_ARCSEC = 60.0
# Draine et al.'s single-pixel dust masses hold in the region about the
# centre where the dust's luminosity per sky area passes this (L☉ kpc⁻²,
# their Sect. 4).
DRAINE_LEAST_LUMINOSITY = 1.5e6
# The width (pixels) of the rim of a map's reliable masses that gives the
# mass-to-luminosity ratio past it (`_extended`).
RIM_PIXELS = 3
# The side (arcsec) of the median box that finds compact sources next to the
# reliable masses: about 6 beams of Draine's maps, 8 of KFdust's.
COMPACT_ARCSEC = 150.0
# A pixel over this many times the box's median is a compact source. The
# galaxy's own light changes by less across a box next to the reliable masses
# (M 31: the median falls 1.5 times from one band of EXTEND_BANDS_ARCSEC to
# the next).
COMPACT_CONTRAST = 2.0
# The bands about the reliable masses (arcsec) whose median luminosity
# decides how far the dust reaches.
EXTEND_BANDS_ARCSEC = (0, 30, 60, 120, 240, 480, 960, 1920, 3840)
# The Draine et al. 2014 maps' resolution (FWHM, arcsec): the scale fit's.
DRAINE_FWHM_ARCSEC = 24.9
# Draine's grid is divided by this for the M 31 map, near Sun's resolution.
M31_SUBDIVIDE = 3
# The least Draine A_V (DL07_AV scale) that the scale fit reads.
SEAM_LEAST_AV = 0.2
# A map that Z0MGS_TABLE does not name is the nearest galaxy's within this (arcsec).
MATCH_ARCSEC = 60.0

HEIGHT_RATIO = 0.50
M31_HEIGHT_RATIO = 238.0 / 538.0
M33_HEIGHT_RATIO = 160.0 / 190.0


def upper_half(height_ratio: float) -> float:
    """The share of the column in front of the star at the 75th percentile
    of a layer's stars by extinction, the median of its upper half.

    A share q is passed by ½ (2 (1 − q))^ζ of the stars."""
    return 1 - 0.5 ** (1 / height_ratio) / 2


def dust(
    pgc: int,
    ra: float,
    dec: float,
    centres: tuple[np.ndarray, np.ndarray],
    root: Path = ROOT,
) -> Dust | None:
    """The dust map of a galaxy (PGC number and centre, deg), None where no
    source holds it. `centres` holds the ra and dec of the bake's galaxies."""
    if pgc == M31_PGC:
        return _m31(root, ra, dec)
    if pgc == M33_PGC:
        av, wcs = _image(root / "wang-2026-m33" / "M33_extinction_map_merged.fits")
        return _dust(2 * av, wcs, M33_HEIGHT_RATIO, "wang-2026-m33")
    named = _pgcs(root)
    for key, maps in (("kfdust", _kfdust), ("z0mgs-dust", _z0mgs)):
        for name, centre, shape, wcs, load in maps(root / key):
            x, y = wcs.all_world2pix(ra, dec, 0)
            if not (0 <= x < shape[1] and 0 <= y < shape[0]):
                continue
            owner = named.get(name)
            if owner is None:
                apart = sky.separation(*centres, *centre)
                mine = sky.separation(ra, dec, *centre) <= min(
                    MATCH_ARCSEC, apart.min(initial=np.inf)
                )
            else:
                mine = owner == pgc
            if mine:
                av, wcs = load()
                return _dust(av, wcs, HEIGHT_RATIO, key)
    return None


@functools.cache
def _pgcs(root: Path) -> dict[str, int]:
    """The PGC number of each galaxy of Z0MGS_TABLE by its name in lower case;
    none without the table."""
    path = root / "z0mgs-dust" / Z0MGS_TABLE
    if not path.exists():
        return {}
    table = Table.read(path, format="ascii.ipac")
    return {
        str(name).strip().lower(): int(str(pgc).strip().removeprefix("PGC"))
        for name, pgc in zip(table["GALNAME"], table["PGCNAME"], strict=True)
    }


# The credit line, licence and page of each source (the page its terms ask
# to cite, else its manifest's terms page).
CREDITS = {
    "sun-2026-m31": (
        "Sun et al. 2026",
        "None stated",
        "https://nadc.china-vo.org/res/r101847/",
    ),
    "draine-2014-m31": (
        "Draine et al. 2014",
        "Credit only",
        "https://www.astro.princeton.edu/~draine/m31dust/m31dust.html",
    ),
    "wang-2026-m33": ("Wang 2026", "CC BY 4.0", "https://zenodo.org/records/22894226"),
    "kfdust": (
        "Aniano et al. 2020 (KFdust)",
        "CC BY 4.0",
        "https://doi.org/10.34770/kyb8-bw61",
    ),
    "z0mgs-dust": (
        "Chastenet et al. 2025 (z0MGS_Dust)",
        "Credit only",
        "https://doi.org/10.26131/IRSA581",
    ),
}


def _dust(av: np.ndarray, wcs: WCS, height_ratio: float, *keys: str) -> Dust:
    tiers = {c.key: c.distribution for c in load_catalogues("galaxy-structure")}
    return Dust(
        av.astype(np.float32),
        wcs,
        height_ratio,
        tuple(CREDITS[k] for k in keys),
        combined(*(tiers[k] for k in keys)),
    )


def _image(source: Path | bytes, hdu: int | str = 0) -> tuple[np.ndarray, WCS]:
    """A FITS image (a path, or the bytes of a gzip file) and its sky WCS."""
    data = gzip.decompress(source) if isinstance(source, bytes) else source
    with fits.open(io.BytesIO(data) if isinstance(data, bytes) else data) as hdus:
        header = hdus[hdu].header
        return np.asarray(hdus[hdu].data, np.float32), WCS(header, naxis=2)


Maps = list[
    tuple[
        str,
        tuple[float, float],
        tuple[int, int],
        WCS,
        Callable[[], tuple[np.ndarray, WCS]],
    ]
]


@functools.cache
def _kfdust(folder: Path) -> Maps:
    """KFdust's maps under `folder`: the galaxy's name in lower case, its
    centre (the map's reference point, deg), the map's shape and WCS, and a
    loader of A_V."""
    found = []
    for path in sorted(folder.glob("KFdust_S250_*.tgz")):
        name = path.name.removeprefix("KFdust_S250_").removesuffix(".tgz")
        members = {
            part: f"S250/{name}/{name}_{part}.fits.gz"
            for part in ("Model_SurfBr_M_dust_Reno", "Model_SurfBr_L_dust", "Gal_mask")
        }
        with tarfile.open(path) as archive:
            mask, wcs = _image(_member(archive, members["Gal_mask"]))

        def load(path: Path = path, members: dict = members) -> tuple[np.ndarray, WCS]:
            with tarfile.open(path) as archive:
                mass, wcs = _image(
                    _member(archive, members["Model_SurfBr_M_dust_Reno"])
                )
                luminosity, _ = _image(_member(archive, members["Model_SurfBr_L_dust"]))
                mask, _ = _image(_member(archive, members["Gal_mask"]))
            pixel = float(proj_plane_pixel_scales(wcs)[0]) * 3600
            return DL07_AV * _extended(mass, luminosity, mask > 0, pixel), wcs

        centre = (float(wcs.wcs.crval[0]), float(wcs.wcs.crval[1]))
        found.append((name.lower(), centre, mask.shape, wcs, load))
    return found


def _extended(
    mass: np.ndarray, luminosity: np.ndarray, reliable: np.ndarray, pixel: float
) -> np.ndarray:
    """`mass` where `reliable`. Next to it, `luminosity` times the median
    mass-to-luminosity ratio of the reliable region's rim: a pixel's dust
    luminosity holds where its mass does not, at lower surface brightness
    (Draine et al. 2014 Sect. 4; Aniano et al. 2020 Sect. 4.3). NaN past
    that. `pixel` is the map's pixel side (arcsec).

    The galaxy's dust reaches out from the reliable region through each
    band of EXTEND_BANDS_ARCSEC about it whose median luminosity is over the
    next band's. Where the median stops falling lies the background (Milky
    Way cirrus, other sources). Next to the
    region a pixel over COMPACT_CONTRAST times the median in a box of
    COMPACT_ARCSEC about it takes that median: such a compact source (a
    background galaxy, a star) is not the galaxy's dust."""
    rim = reliable & ~ndimage.binary_erosion(reliable, iterations=RIM_PIXELS)
    rim &= luminosity > 0
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = float(np.nanmedian(mass[rim] / luminosity[rim]))
    box = 2 * round(COMPACT_ARCSEC / pixel / 2) + 1
    smooth = ndimage.median_filter(np.nan_to_num(luminosity), box)
    gap = ndimage.distance_transform_edt(~reliable) * pixel
    levels = []
    for inner, outer in itertools.pairwise(EXTEND_BANDS_ARCSEC):
        band = luminosity[(gap > inner) & (gap <= outer)]
        levels.append(float(np.nanmedian(band)) if band.size else np.inf)
    falling = [a > b for a, b in itertools.pairwise(levels)] + [False]
    reach = EXTEND_BANDS_ARCSEC[falling.index(False)]
    compact = luminosity > COMPACT_CONTRAST * smooth
    near = ratio * np.maximum(np.where(compact, smooth, luminosity), 0)
    return np.where(reliable, mass, np.where(gap <= reach, near, np.nan))


def _member(archive: tarfile.TarFile, name: str) -> bytes:
    member = archive.extractfile(name)
    if member is None:
        raise ValueError(f"{archive.name}: no file {name}")
    return member.read()


@functools.cache
def _z0mgs(folder: Path) -> Maps:
    """z0MGS_Dust's maps under `folder`, as `_kfdust` gives them. A_V is the
    DL07 mass (log Σ_d, M☉ pc⁻², which the files hold before Chastenet et
    al.'s division by 3.1) times Aniano et al.'s factor at the map's U_min."""
    found = []
    for path in sorted(folder.glob("*_dustparameters_conv250.fits")):
        header = fits.getheader(path, "LOGSIGD")
        wcs = WCS(header, naxis=2)

        def load(path: Path = path) -> tuple[np.ndarray, WCS]:
            mass, wcs = _image(path, "LOGSIGD")
            umin, _ = _image(path, "LOGUMIN")
            factor = 0.42 + 0.28 * np.minimum(10.0**umin, 1.0)
            return DL07_AV * 1e6 * 10.0**mass * factor, wcs

        name = path.name.removesuffix("_dustparameters_conv250.fits")
        centre = (float(wcs.wcs.crval[0]), float(wcs.wcs.crval[1]))
        found.append((name, centre, (header["NAXIS2"], header["NAXIS1"]), wcs, load))
    return found


def _m31(root: Path, ra: float, dec: float) -> Dust:
    """M 31's map on Draine's grid divided by M31_SUBDIVIDE: Sun et al.'s
    column inside their footprint, Draine et al.'s scaled to it outside, NaN
    where neither holds."""
    folder = root / "draine-2014-m31"
    mass, coarse = _image((folder / DRAINE_FILE.format("Mdust")).read_bytes())
    luminosity, _ = _image((folder / DRAINE_FILE.format("Ldust")).read_bytes())
    labels, _ = ndimage.label(luminosity > DRAINE_LEAST_LUMINOSITY)
    x, y = coarse.all_world2pix(ra, dec, 0)
    centre = labels[round(float(y)), round(float(x))]
    if not centre:
        raise ValueError("M 31: Draine's centre is under the reliable luminosity")
    draine = _extended(
        mass,
        luminosity,
        labels == centre,
        float(proj_plane_pixel_scales(coarse)[0]) * 3600,
    )
    n = M31_SUBDIVIDE
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = coarse.wcs.ctype
    wcs.wcs.crval = coarse.wcs.crval
    wcs.wcs.cd = coarse.pixel_scale_matrix / n
    wcs.wcs.crpix = (coarse.wcs.crpix - 0.5) * n + 0.5
    shape = (draine.shape[0] * n, draine.shape[1] * n)
    rows, cols = np.mgrid[0 : shape[0], 0 : shape[1]]
    # Each fine pixel samples the coarse grid at its centre.
    outside = DL07_AV * ndimage.map_coordinates(
        draine,
        [(rows + 0.5) / n - 0.5, (cols + 0.5) / n - 0.5],
        order=1,
        mode="nearest",
    )
    del rows, cols
    inside = _sun(root / "sun-2026-m31" / SUN_FILE, wcs, shape)
    x, y = wcs.all_world2pix(ra, dec, 0)
    rows, cols = np.ogrid[0 : shape[0], 0 : shape[1]]
    pixel = float(proj_plane_pixel_scales(wcs)[0]) * 3600
    crowded = np.hypot(cols - x, rows - y) * pixel < CROWDED_ARCSEC
    whole, at_seam = seam_scale(inside, outside, crowded, pixel)
    footprint = np.isfinite(inside) & ~crowded
    edge = ndimage.distance_transform_edt(footprint) * pixel
    w = np.clip(edge / SEAM_ARCSEC, 0, 1)
    blend = w * inside + (1 - w) * at_seam * outside
    av = np.where(
        footprint, np.where(np.isfinite(outside), blend, inside), at_seam * outside
    )
    logger.info("M 31: Draine A_V × %.3f at the seam, %.3f overall", at_seam, whole)
    return _dust(av, wcs, M31_HEIGHT_RATIO, "sun-2026-m31", "draine-2014-m31")


def _sun(path: Path, wcs: WCS, shape: tuple[int, int]) -> np.ndarray:
    """Sun et al.'s map binned onto a grid: the mean column of the HEALPix
    pixels in each cell, NaN in a cell with none."""
    with fits.open(path, memmap=True) as hdus:
        table = hdus[1].data
        pix = np.asarray(table["pix"], np.uint64)
        av = np.asarray(table["av"], np.float64)
    lon, lat = ring.healpix_to_lonlat(pix, SUN_NSIDE)
    icrs = SkyCoord(lon, lat, frame="galactic").icrs
    x, y = wcs.all_world2pix(icrs.ra.deg, icrs.dec.deg, 0)
    del lon, lat, icrs
    col, row = np.round(x).astype(np.int64), np.round(y).astype(np.int64)
    on = (col >= 0) & (col < shape[1]) & (row >= 0) & (row < shape[0])
    cell = row[on] * shape[1] + col[on]
    column = (av[on] - M31_FOREGROUND_AV) / upper_half(M31_HEIGHT_RATIO)
    total = np.bincount(cell, column, shape[0] * shape[1])
    count = np.bincount(cell, None, shape[0] * shape[1])
    with np.errstate(invalid="ignore", divide="ignore"):
        return (total / count).reshape(shape).astype(np.float32)


def seam_scale(
    inside: np.ndarray, outside: np.ndarray, left_out: np.ndarray, pixel: float
) -> tuple[float, float]:
    """The scale on `outside` that matches `inside` (NaN outside its
    footprint): the median ratio of the two, `inside` smoothed to Draine's
    beam, over the footprint's cells at least a beam from its edge, where
    `outside` passes SEAM_LEAST_AV and not in `left_out`. Over the whole
    footprint, and over the SEAM_ARCSEC band next to that beam. `pixel` is
    the cell's side (arcsec)."""
    sigma = DRAINE_FWHM_ARCSEC / (2 * np.sqrt(2 * np.log(2))) / pixel
    footprint = np.isfinite(inside)
    smooth = ndimage.gaussian_filter(np.where(footprint, inside, 0.0), sigma)
    weight = ndimage.gaussian_filter(footprint.astype(np.float64), sigma)
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = smooth / weight / outside
    edge = ndimage.distance_transform_edt(footprint) * pixel
    beam = DRAINE_FWHM_ARCSEC
    used = (edge >= beam) & (outside >= SEAM_LEAST_AV) & ~left_out
    band = used & (edge < beam + SEAM_ARCSEC)
    return float(np.median(ratio[used])), float(np.median(ratio[band]))
