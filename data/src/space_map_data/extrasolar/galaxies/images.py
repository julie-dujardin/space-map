"""The level-2 image of a galaxy: a face-on map baked from survey images.

A client draws it as a card in the galaxy's plane (the image disc). The bake
takes the calibrated g and r images of a survey, never a rendered JPEG:

1. Read each band, binned so that a binned pixel is about a texel of the map:
   Legacy Surveys DR11 bricks mosaicked on the galaxy's grid (`legacy.py`),
   SDSS frames mosaicked with their sky fitted again (`sdss.py`), or another
   survey's FITS.
2. Mask the foreground stars, the survey's defects and the neighbour
   galaxies, and fill the masked pixels from the light around them. The
   survey's catalogue gives the stars (`Galaxy` rows), and Gaia DR3 those
   of a survey with no astrometry (`gaia_sources`): a star by its
   astrometry is masked wherever it is, a point source with none only
   outside the galaxy, where it can not be a star cluster or an H II region
   of the galaxy. A star's mask is half the radius of the bright-star mask
   of the Legacy Surveys pipeline, 1630″ × 1.396^−mag, and at least
   MIN_STAR_ARCSEC. The survey's bright and medium star masks (`maskbits`)
   are masked everywhere; its saturated and all-masked pixels
   (DEFECT_MASKBITS: bleed trails, star cores) outside the galaxy. A pixel
   with no data is always masked: the coadd holds a constant there, such as
   over a saturated nucleus. A neighbour is masked inside NEIGHBOUR_SHARE of
   its R26 ellipse (half its D26), ROW_NEIGHBOUR_SHARE where its R26 is
   from the galaxy rows. Nothing but pixels with no data is masked
   within NUCLEUS_ARCSEC of the galaxy's centre. The galaxy is the ellipse
   of its map's radius; in the first pass, which measures that radius, it is
   its catalogue R26 on the shape row's ellipse, else on a circle, and with
   no R26 there is none: that pass masks the point sources and defects over
   the galaxy too. A masked pixel takes the galaxy's median at its radius
   and the light about the mask over that median (`fill`), never more than
   the galaxy holds there; a star's halo past its mask loses its light over
   that too. In the first pass, the radius is the circular one.
3. Subtract the sky: the median of the unmasked pixels outside SKY_FROM
   times the map's radius. Where that ellipse leaves fewer than
   MIN_SKY_PIXELS, or its semi-major axis passes the nearest edge of a field
   that can grow (`Galaxy.field_grows`), the bake raises FieldOutgrown: a map
   with no sky taken off is never written. In a fixed image the image's
   edge clips the sky region, and the bake raises FieldOutgrown where a
   texel inside the map's rim samples off a band's image or next to a
   pixel with no data, such as a corner that no frame covers: a map is never
   cut at the image's edge.
4. The geometry is the galaxy's shape row's (`structure.py`): its position
   angle, its inclination and, for a spheroid, its axis ratio on the sky, so
   that the map lies in the plane of the sprite. A row whose tilt is from
   the hash (`structure.TILT_GUESSED`), one that took it from its map, and
   one with no shape give none (`shape_geometry`): the bake measures it, and
   the row takes it from the map's metadata (`summaries`). The second
   moments of the clean pixels of the connected region brighter than ISOPHOTE_R (r,
   mag/arcsec², smoothed) give the axis ratio and the position angle, and
   the inclination is the axis ratio's for a disc of the galaxy's thickness
   (`structure.hubble_inclination`). The map ends at MAP_EDGE times the
   radius where the median surface brightness along the ellipse falls under
   EDGE_R, or the catalogue's R26 if that is larger. That median reads no
   filled pixel and none in a mask's halo (`profile`). A galaxy with neither
   raises NotDetected: it stays at level 1. Past 1 / MAP_EDGE of the map's
   half, the light fades to none at its rim: there it is the sky's noise.
5. Resample onto the map. A disc is deprojected to its own face-on frame: x
   along the major axis, y along the normal × the major axis. A galaxy that
   the catalogue calls edge-on, one tilted past EDGE_ON_DEG, and a spheroid
   do not deproject: the map is the sky image on the major and minor axes.
   A spheroid is an elliptical, or a galaxy whose shape row puts over
   SPHEROID_SHARE of its light in the bulge: a thin-disc deprojection would
   stretch its bulge along the minor axis by 1 / cos i. An S0 is a disc:
   its median B/T is 0.23 (Salo et al. 2015, `structure.BULGE_SHARE`).
   A warped disc (`Rings`, from HI tilted rings) deprojects ring by ring: a
   texel at radius R in the disc takes the position angle and inclination
   of the rings at R, and the light of the sky that it covers there
   (`ring_map`). The rings hold the card's own geometry inside a reference
   radius and turn from it outside (`_warp`). A card with rings is
   RINGS_FORMAT and lists them.
6. Each texel holds its V light and its rest-frame g − r. V is
   r + 0.371 (g − r) + 0.045 (`appearance.V_G`), on the colour smoothed where
   the light is faint. The rest g − r is the observed one K-corrected at the
   galaxy's redshift (`appearance.rest_colour`). Neither takes out the
   Milky Way's dust, as the point's colour does not.
7. A disc with a dust map (`Dust`, from `dust_maps.py`) holds the face-on
   V extinction of its own dust in each texel: the map's A_V on the sky,
   the column along Earth's line of sight, times the sky area of the texel
   over its area in the disc, the cosine of that line to the disc's normal.
   It is the mean over the texel's sub-samples that the map covers. A card
   whose map covers under DUST_COVER of its light, and a sky card, has
   none. Dust alone keeps a card at FORMAT: a client that reads no dust
   draws the image as seen from Earth. A client that reads it dims each
   texel by the layer's transmission at its view over that at Earth's
   (`view_ratio`), so that from Earth the card stays the image. The card's
   metadata holds that factor on its whole light by direction (`dust_view`),
   for the galaxy's sprite and point to take before the card loads.

The texel is TEXEL_ARCSEC, the resolution element of the zoom floor, unless
the map would pass MAX_SIDE texels or the image's pixels are coarser.

Each galaxy has two lossless WebP files (`docs/export-format/extrasolar.md`,
"Images") in the image tree, `v1/gximg`, which an export never replaces: a
card of at most CARD_SIDE texels on its long side, which a client fetches
first, and the map at full resolution where it is finer. Each is 8-bit RGB,
red the log of the V light, green the rest g − r, with its own metadata in
its EXIF ImageDescription, as `export/images.py` writes it. Blue is the
face-on A_V of a card with dust, as hi (blue / 255)²: the square root keeps
the step under 0.4 % of hi + A_V at any A_V. hi is the A_V under which
DUST_RANGE_SHARE of the card's light lies, so that no small deep spot sets
it; deeper texels take hi. Alpha holds no data: a browser
decodes through a premultiplied canvas, which loses the colour of a
translucent texel. Red, green and blue are data: lossy WebP mixes them in
its chroma (pilot cards lost up to 4 % of their light at quality 100).

A map's `distribution` is the tier of the survey of its pixels
(`Survey.distribution`). The catalogues that only choose the pixels to fill
(Gaia DR3, Tycho-2, SGA-2020, a survey's source table) serve no value, so
their tiers do not count.
"""

import io
import itertools
import json
import logging
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales
from PIL import Image
from scipy import ndimage

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import appearance, structure
from space_map_data.skycultures.licences import UNDECIDED, combined

logger = logging.getLogger(__name__)

FORMAT = 1
# A card whose disc is warped (`Rings`): a client that draws it flat misplaces its texels.
RINGS_FORMAT = 2
# The least share of a card's light in texels that its dust map covers.
DUST_COVER = 0.9
# The share of a card's light whose dust the blue code holds unclipped.
DUST_RANGE_SHARE = 0.999
# Gauss–Legendre points of `transmission`: within 0.25 % of the exact
# integral for ζ 0.3 to 1 at depths to 50 (Earth views of the baked cards
# reach 32), and within 1.4 % to depth 300 for ζ ≤ 0.5. For ζ near 1 the
# error grows past 50: +1.5 % at 100 and −12 % at 300 for ζ 0.84.
QUADRATURE_POINTS = 8
# The ratio of A_V (mag) to the optical depth.
MAG_PER_TAU = 2.5 / np.log(10)
# The least |cos| of a line of sight to a texel's sheet, as a client takes it.
LEAST_COS = 1e-3
# The nodes of a card's view table (`dust_view`): VIEW_POLAR |cos| to the
# normal, cubed steps from 1 to 0, by VIEW_AZIMUTH azimuths on a warped card
# and one on a flat card. Bilinear steps between them hold M 31's and M 33's
# F within 0.4 % of the exact sum up to 89° from the normal, 3 % past it.
VIEW_POLAR = 25
VIEW_AZIMUTH = 24
# The most that a disc's rings may differ from its card at the reference radius.
RING_AGREE_DEG = 15.0
# The sky area of a warped texel, as a share of a texel in the card's plane.
# At any azimuth it is at least LEAST_AREA: a smaller one stretches a sky
# pixel over many texels, and a negative one is a fold that reads the sky
# twice. Its mean over the azimuth is within MEAN_AREA of 1: that mean scales
# the face-on light at the texel's radius, so a ring that tilts more than
# its neighbours draws a bright or a dark band.
LEAST_AREA = 0.5
MEAN_AREA = 0.02
# The step from the reference radius to the first ring past it is cut into
# this many steps along a smoothstep, so that the face-on light has no step there.
EASE_STEPS = 8
TEXEL_ARCSEC = 0.6
MAX_SIDE = 2048
CARD_SIDE = 256
EDGE_ON_DEG = 75.0
SPHEROID_SHARE = 0.5
# A pyramid block holds all its own light in a fill once this share of it is unmasked.
FILL_COVER = 0.25
NUCLEUS_ARCSEC = 3.0
MIN_STAR_ARCSEC = 2.0
# Of a neighbour's R26: at 0.35, a ring of a bright companion's outer light
# stays about its filled core (NGC 5195 in M 51's map).
NEIGHBOUR_SHARE = 0.7
# Of the R26 of a neighbour that a fixed image's entry takes from the galaxy
# rows: its D25 times the set's median D26/D25, not a measured D26. NGC 205
# in M 31's map holds 5 to 10 times M 31's light from 0.7 to 1.0 of it, and
# past 1.0 the mask's halo in `fill` takes off the rest.
ROW_NEIGHBOUR_SHARE = 1.0
# An SGA-2020 entry or a row neighbour within OWN_ARCSEC of the centre, or
# OWN_SHARE of its own D26 radius, is the galaxy itself. SGA can put a large
# galaxy's centre off its nucleus (M 33 18″).
OWN_ARCSEC = 5.0
OWN_SHARE = 0.1
# A source with a parallax or proper motion over this many σ is a star, as
# is one brighter than BRIGHT_G with no astrometry. None within CORE_ARCSEC
# of the centre is: a nucleus can look like one.
STAR_SIGMA = 4.0
BRIGHT_G = 12.0
CORE_ARCSEC = 6.0
# PS1's star cut, PSF minus Kron r magnitude, and the r under which a PS1
# point source is brighter than any star cluster of a galaxy beyond 5 Mpc.
POINT_KRON = 0.05
PS1_STAR_R = 19.0
# The kinds of a source row.
STAR = 1
POINT = 2
# A mask deeper than this goes over from the light about it to the galaxy's
# median at the same elliptical radius.
PROFILE_FILL_ARCSEC = 30.0
# The fill reads no light over this quantile of the galaxy's at the same
# elliptical radius: a lopsided galaxy holds many times its median on its
# bright side, but no more than its brightest.
FILL_QUANTILE = 0.95
# A mask's halo is the band about it this many times as wide as the mask is
# deep: a bright star's light reaches past its mask.
HALO_SHARE = 1.0
# The rings of a profile are this many pixels wide at least, and a ring with
# fewer than MIN_RING clean pixels has no median.
RING_PIXELS = 2
MIN_RING = 8
# The fill takes each ring's light as the median of this many rings about
# it: a ring with few clean pixels can lie on one bright knot, and its
# level would cross a large mask as an arc.
PROFILE_RINGS = 5
# A measured shape of fewer pixels is a line or a dot.
MIN_SHAPE_PIXELS = 20
# The fill and the shape read the light smoothed over this many pixels (σ):
# a quantile of single pixels is the sky's noise.
SMOOTH_PIXELS = 2.0
ISOPHOTE_R = 24.0
EDGE_R = 26.0
MAP_EDGE = 1.15
# A map whose `outer_masked_share` is over this is mostly a model past the
# half-light radius: the bake leaves the galaxy at level 1 (MASKED).
FILL_SHARE = 0.3
SKY_FROM = 1.2
MIN_SKY_PIXELS = 100
# Pixels across the fine pass, at most: it holds about 40 bytes a pixel.
MAX_FINE = 4096
# The fine pass reads out to this many map radii.
WINDOW = 1.5
# Pixels of the coarse pass, arcsec.
COARSE_ARCSEC = 2.0
LIGHT_DECADES = 4.5
COLOUR_RANGE = (-0.2, 1.1)
# r surface brightness (mag/arcsec²) past which the colour is smoothed over
# 2 and 6 texels.
COLOUR_SMOOTH_R = (22.0, 24.0)
META_SENTINEL = "SPACEMAP-META:v1:"
# The `geometry_source` of a map whose bake measured its geometry, and of a
# manifest row that took its geometry from its map.
MEASURED = "measured"
DEFECTS = Path(__file__).parents[2] / "constants" / "galaxies" / "image_defects.yaml"
DEFECT_KINDS = ("seam", "over-subtraction", "block", "holes", "missing-brick", "fill")


@dataclass(frozen=True)
class Ellipse:
    """A neighbour: its centre (deg), D26 (arcmin), axis ratio and position
    angle, and the share of its R26 that is masked."""

    ra: float
    dec: float
    d26_arcmin: float
    axis_ratio: float
    pa_deg: float
    share: float = NEIGHBOUR_SHARE


@dataclass(frozen=True)
class Geometry:
    """A shape row's geometry (deg). A spheroid's inclination is None and its
    axis ratio is on the sky; a disc's axis ratio is its inclination's."""

    position_angle: float
    axis_ratio: float
    inclination: float | None
    source: str


@dataclass(frozen=True)
class Survey:
    """The survey of a map's pixels, as the map credits it: its name, the
    credit line and licence that its terms ask for, the page of those terms,
    and its tier."""

    name: str
    credit: str
    license: str
    url: str
    distribution: str


@dataclass(frozen=True)
class Rings:
    """The tilted rings of a warped disc (`rings.py`): the radius of each
    in its plane (arcsec), its position angle (deg east of north, continuous
    from ring to ring) and its inclination (deg). `work` is the credit,
    licence and page of the work they are from, and `distribution` its tier."""

    radius: tuple[float, ...]
    position_angle: tuple[float, ...]
    inclination: tuple[float, ...]
    work: tuple[str, str, str]
    distribution: str


@dataclass(frozen=True, eq=False)
class Dust:
    """A disc's dust map (`dust_maps.py`): A_V (mag) on the sky of the
    galaxy's own dust along Earth's line of sight through the whole disc,
    NaN where the map has no value, and its WCS. `height_ratio` is the dust
    layer's scale height over the stars' (`transmission`).
    `works` holds each work of the map as its credit, licence and page, and
    `distribution` is their tier."""

    av: np.ndarray
    wcs: WCS
    height_ratio: float
    works: tuple[tuple[str, str, str], ...]
    distribution: str


@dataclass(frozen=True)
class Galaxy:
    """One galaxy to bake. `images` holds the g and r FITS; `zero_points` the
    AB magnitude of one unit of each; `colour_terms` (a, b, c) turn the
    survey's g − r x into SDSS's, x + a + b x + c x². `thickness` is h_z / h_R
    of its shape row, `spheroid` whether it does not deproject (module
    docstring). The sources to mask, given to `bake`, are rows of ra, dec (deg), magnitude
    and kind: STAR, by its astrometry, or POINT."""

    id: int
    name: str
    ra: float
    dec: float
    z: float
    thickness: float
    edge_on: bool
    images: dict[str, Path]
    zero_points: dict[str, float]
    survey: Survey
    colour_terms: tuple[float, float, float] = (0.0, 0.0, 0.0)
    maskbits: Path | None = None
    neighbours: tuple[Ellipse, ...] = ()
    geometry: Geometry | None = None
    spheroid: bool = False
    # The catalogue's radius at 26 mag/arcsec² (arcsec): the map reaches it at least.
    r26_arcsec: float | None = None
    # False for a fixed image, such as an SDSS mosaic: the driver cannot grow it.
    field_grows: bool = True
    rings: Rings | None = None
    dust: Dust | None = None


class NotDetected(ValueError):
    """No ring about the galaxy's centre is brighter than EDGE_R and no R26
    is given, so its map has no extent."""


class FieldOutgrown(ValueError):
    """The map, or its sky region (`part`), does not fit in the field.
    `r26_arcsec` is the R26 of the map's radius, for a field that holds it."""

    def __init__(self, name: str, r26_arcsec: float, part: str) -> None:
        super().__init__(
            f"{name}: {part} passes the field's edge (R26 {r26_arcsec:.1f}″)"
        )
        self.r26_arcsec = r26_arcsec


def atlas_field(
    atlas: Mapping[str, np.ndarray],
    name: str | None,
    galaxy: str,
    ra: float,
    dec: float,
    field_arcsec: float,
) -> tuple[tuple[Ellipse, ...], float | None]:
    """The neighbours to mask within `field_arcsec` of (ra, dec), from
    SGA-2020's ELLIPSE columns GALAXY, RA, DEC, D26, BA, PA and SMA_SB26, and
    the galaxy's SMA_SB26 (arcsec), None where SGA-2020 did not fit it. The
    entries at the centre are the galaxy itself: `name` must be one of
    them, and None only where there is none."""
    apart = sky.separation(atlas["RA"], atlas["DEC"], ra, dec)
    own = apart < np.maximum(OWN_ARCSEC, OWN_SHARE * atlas["D26"] * 30)
    names = list(np.char.strip(atlas["GALAXY"][own].astype(str)))
    if name is None and names:
        raise ValueError(
            f"{galaxy}: SGA-2020 has {', '.join(names)} at its centre; name it"
        )
    if name is not None and name not in names:
        raise ValueError(
            f"{galaxy}: {name!r} is no SGA-2020 entry at its centre"
            f" (there: {', '.join(names) or 'none'})"
        )
    r26 = (
        float(atlas["SMA_SB26"][np.flatnonzero(own)[names.index(name)]])
        if name is not None
        else 0.0
    )
    neighbours = tuple(
        Ellipse(
            float(atlas["RA"][i]),
            float(atlas["DEC"][i]),
            float(atlas["D26"][i]),
            float(atlas["BA"][i]),
            float(atlas["PA"][i]),
        )
        for i in np.flatnonzero((apart < field_arcsec) & ~own)
    )
    # SGA-2020 measures SMA_SB26 only for the galaxies that it fits.
    return neighbours, r26 if r26 > 0 else None


def row_neighbours(
    rows: Iterable[Sequence[float]], ra: float, dec: float, field_arcsec: float
) -> tuple[Ellipse, ...]:
    """The neighbours of a fixed image's entry within `field_arcsec`, from its
    rows (ra, dec, D26 in arcmin, axis ratio, position angle), masked over
    ROW_NEIGHBOUR_SHARE of their R26. A row at the centre (OWN_ARCSEC,
    OWN_SHARE) is the galaxy."""
    found = (Ellipse(*row, share=ROW_NEIGHBOUR_SHARE) for row in rows)
    return tuple(
        n
        for n in found
        if max(OWN_ARCSEC, OWN_SHARE * n.d26_arcmin * 30)
        <= sky.separation(n.ra, n.dec, ra, dec)
        < field_arcsec
    )


def shape_geometry(
    shape: Mapping[str, int], ra: float, dec: float, source: str
) -> tuple[float, Geometry | None, bool]:
    """The thickness, geometry and spheroid flag of a bake, from the bytes of
    a galaxy's shape row (`structure.COLUMNS`) and where the row took its
    geometry (`source`). The bake measures the geometry of a row whose tilt
    is from the hash, of one that took it from its map (MEASURED), and of a
    row with no shape. A remeasured map keeps MEASURED, so the row keeps
    taking its geometry on every export (`summaries`)."""
    if shape["thickness"] == 0:
        # `structure.shape_rows` writes a row with no shape as zeros; a shaped
        # row's thickness byte is never 0. Such a galaxy takes the untyped
        # median thickness.
        return 0.5 / structure.H_PER_Z0_UNTYPED[0], None, False
    elliptical = shape["type"] == structure.BROAD_TYPES.index("E") + 1
    thickness = shape["thickness"] / 255
    spheroid = elliptical or shape["bulge"] / 255 > SPHEROID_SHARE
    if shape["flags"] & structure.TILT_GUESSED or source == MEASURED:
        return thickness, None, spheroid
    vector = structure.from_octahedral(
        np.array([shape["normal_u"]], np.int16), np.array([shape["normal_v"]], np.int16)
    )
    angle, tilt = structure.sky_geometry(
        np.array([ra]), np.array([dec]), vector, np.array([elliptical])
    )
    if elliptical:
        # Its thickness byte is its axis ratio on the sky.
        return thickness, Geometry(float(angle[0]), thickness, None, source), True
    cos = np.cos(np.radians(tilt[0]))
    ratio = float(np.sqrt(cos**2 * (1 - thickness**2) + thickness**2))
    return thickness, Geometry(float(angle[0]), ratio, float(tilt[0]), source), spheroid


@dataclass(frozen=True)
class Defect:
    """A known defect of a galaxy's survey pixels (DEFECTS)."""

    kind: str
    where: str
    survey: str
    bricks: tuple[str, ...] = ()


def defects() -> dict[int, tuple[Defect, ...]]:
    """The known defects of each galaxy, by its PGC number (the bake
    manifest's `pgc`)."""
    found = {}
    for entry in yaml.safe_load(DEFECTS.read_text()):
        pgc = entry["pgc"]
        found[pgc] = tuple(
            Defect(d["kind"], d["where"], entry["survey"], tuple(d.get("bricks", ())))
            for d in entry["defects"]
        )
        unknown = {d.kind for d in found[pgc]} - set(DEFECT_KINDS)
        if unknown:
            raise ValueError(f"PGC {pgc}: unknown defect kinds {unknown}")
    return found


@dataclass
class Baked:
    """A baked map: V light per texel (`zero_point` units), rest g − r and,
    for a card with dust, face-on A_V, indexed [row, column], and the
    metadata of the file."""

    light: np.ndarray
    colour: np.ndarray
    meta: dict = field(default_factory=dict)
    dust: np.ndarray | None = None


@dataclass
class _Band:
    data: np.ndarray
    wcs: WCS
    pixel_arcsec: float


# Bits of the Legacy Surveys `maskbits`: the BRIGHT and MEDIUM star masks;
# saturated in an exposure (SATUR_G, SATUR_R) and masked in all of them
# (ALLMASK_G, ALLMASK_R).
STAR_MASKBITS = 0x2 | 0x800
DEFECT_MASKBITS = 0x4 | 0x8 | 0x20 | 0x40


def _image_hdu(
    hdus: fits.HDUList,
) -> fits.ImageHDU | fits.CompImageHDU | fits.PrimaryHDU:
    for hdu in hdus:
        if hdu.is_image and hdu.header.get("NAXIS", 0) == 2:
            return hdu
    raise ValueError("no 2D image")


def read_binned(
    path: Path,
    factor: int,
    reduce: str = "mean",
    window: tuple[float, float, float] | None = None,
) -> _Band:
    """A band binned `factor` × `factor` (the flux of each binned pixel), read in strips so a large mosaic is
    never whole in memory, inside `window` (ra, dec, radius in arcsec) if
    given. `any` ORs the integer bits of a mask; `finite` is the share of
    pixels with data."""
    with fits.open(path, memmap=True) as hdus:
        hdu = _image_hdu(hdus)
        ny, nx = hdu.shape
        wcs = WCS(hdu.header)
        y0, x0, y1, x1 = 0, 0, ny, nx
        if window is not None:
            cx, cy = wcs.all_world2pix(window[0], window[1], 0)
            reach = window[2] / (np.mean(np.abs(proj_plane_pixel_scales(wcs))) * 3600)
            x0, x1 = int(max(cx - reach, 0)), int(min(cx + reach + 1, nx))
            y0, y1 = int(max(cy - reach, 0)), int(min(cy + reach + 1, ny))
        my, mx = (y1 - y0) // factor, (x1 - x0) // factor
        kind = np.int32 if reduce == "any" else np.float32
        out = np.zeros((my, mx), kind)
        strip = max(1, 2048 // factor)
        for y in range(0, my, strip):
            rows = min(strip, my - y)
            top = y0 + y * factor
            block = np.asarray(
                hdu.section[top : top + rows * factor, x0 : x0 + mx * factor]
            ).reshape(rows, factor, mx, factor)
            if reduce == "any":
                bits = block.astype(np.int32)
                out[y : y + rows] = np.bitwise_or.reduce(
                    np.bitwise_or.reduce(bits, axis=3), axis=1
                )
            elif reduce == "finite":
                out[y : y + rows] = np.isfinite(block).mean(axis=(1, 3))
            else:
                out[y : y + rows] = (
                    block.astype(np.float32).mean(axis=(1, 3)) * factor**2
                )
    scale = float(np.mean(np.abs(proj_plane_pixel_scales(wcs))) * 3600 * factor)
    binned = wcs.deepcopy()
    binned.wcs.crpix = (binned.wcs.crpix - 0.5 - np.array([x0, y0])) / factor + 0.5
    if binned.wcs.has_cd():
        binned.wcs.cd = binned.wcs.cd * factor
    else:
        binned.wcs.cdelt = binned.wcs.cdelt * factor
    binned.wcs.set()
    return _Band(out, binned, scale)


def native_pixel_arcsec(path: Path) -> float:
    with fits.open(path, memmap=True) as hdus:
        wcs = WCS(_image_hdu(hdus).header)
    return float(np.mean(np.abs(proj_plane_pixel_scales(wcs))) * 3600)


def ps1_sources(path: Path) -> np.ndarray:
    """The point sources of a Pan-STARRS1 DR2 mean-object table (MAST CSV)
    as source rows: PSF magnitude within POINT_KRON of the Kron one (PS1's
    star cut), or no Kron magnitude, as over a saturated star. With no
    astrometry, one brighter than PS1_STAR_R is a STAR, the others are
    POINT."""
    table = np.genfromtxt(path, delimiter=",", names=True)
    r, kron = table["rMeanPSFMag"], table["rMeanKronMag"]
    point = (r > 0) & ((kron <= 0) | (r - kron < POINT_KRON))
    kind = np.where(r < PS1_STAR_R, STAR, POINT)
    rows = np.stack([table["raMean"], table["decMean"], r, kind], -1)
    return rows[point]


def foreground(
    parallax_snr: np.ndarray,
    motion_snr: np.ndarray,
    g_mag: np.ndarray,
    astrometry: np.ndarray,
) -> np.ndarray:
    """Whether Gaia makes a source a foreground star: its parallax or its
    proper motion over STAR_SIGMA σ, or no astrometry and G under BRIGHT_G."""
    return (
        (parallax_snr > STAR_SIGMA)
        | (motion_snr > STAR_SIGMA)
        | (~astrometry & (g_mag < BRIGHT_G))
    )


def gaia_sources(path: Path) -> np.ndarray:
    """The foreground stars (`foreground`) of a Gaia DR3 `gaia_source`
    table (archive CSV) as STAR source rows, G their magnitude."""
    table = np.atleast_1d(np.genfromtxt(path, delimiter=",", names=True))
    g = table["phot_g_mean_mag"]
    with np.errstate(invalid="ignore", divide="ignore"):
        star = foreground(
            table["parallax"] / table["parallax_error"],
            np.hypot(
                table["pmra"] / table["pmra_error"],
                table["pmdec"] / table["pmdec_error"],
            ),
            g,
            np.isfinite(table["parallax"]),
        )
    rows = np.stack([table["ra"], table["dec"], g, np.full(len(g), STAR)], -1)
    return rows[star & np.isfinite(g)]


def star_radius_arcsec(mag: np.ndarray) -> np.ndarray:
    return np.maximum(0.5 * 1630.0 * 1.396 ** (-np.asarray(mag)), MIN_STAR_ARCSEC)


def standard(
    ra: np.ndarray, dec: np.ndarray, ra0: float, dec0: float
) -> tuple[np.ndarray, np.ndarray]:
    """Gnomonic offsets (arcsec) east and north of (ra0, dec0); NaN 90° or
    more away, where the projection has no point."""
    a, d = np.radians(ra - ra0), np.radians(dec)
    d0 = np.radians(dec0)
    cos_c = np.sin(d0) * np.sin(d) + np.cos(d0) * np.cos(d) * np.cos(a)
    cos_c = np.where(cos_c > 0, cos_c, np.nan)
    east = np.cos(d) * np.sin(a) / cos_c
    north = (np.cos(d0) * np.sin(d) - np.sin(d0) * np.cos(d) * np.cos(a)) / cos_c
    return np.degrees(east) * 3600, np.degrees(north) * 3600


def unstandard(
    east: np.ndarray, north: np.ndarray, ra0: float, dec0: float
) -> tuple[np.ndarray, np.ndarray]:
    """The (ra, dec) of gnomonic offsets (arcsec) about (ra0, dec0)."""
    x, y = np.radians(east / 3600), np.radians(north / 3600)
    d0 = np.radians(dec0)
    rho = np.hypot(x, y)
    c = np.arctan(rho)
    safe = np.where(rho > 0, rho, 1.0)
    dec = np.arcsin(
        np.cos(c) * np.sin(d0) + np.where(rho > 0, y * np.sin(c) * np.cos(d0) / safe, 0)
    )
    ra = ra0 + np.degrees(
        np.arctan2(
            x * np.sin(c), rho * np.cos(d0) * np.cos(c) - y * np.sin(d0) * np.sin(c)
        )
    )
    return ra, np.degrees(dec)


def _offsets(
    wcs: WCS, shape: tuple[int, int], ra: float, dec: float
) -> tuple[np.ndarray, np.ndarray]:
    """East and north offsets (arcsec) of each pixel from (ra, dec)."""
    ny, nx = shape
    east = np.empty(shape, np.float32)
    north = np.empty(shape, np.float32)
    for y0 in range(0, ny, 256):
        yy, xx = np.mgrid[y0 : min(y0 + 256, ny), 0:nx]
        w = wcs.all_pix2world(xx.ravel().astype(float), yy.ravel().astype(float), 0)
        e, n = standard(w[0], w[1], ra, dec)
        east[y0 : y0 + yy.shape[0]] = e.reshape(yy.shape)
        north[y0 : y0 + yy.shape[0]] = n.reshape(yy.shape)
    return east, north


def _axes(pa_deg: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """The major axis and the sky minor axis, as (east, north)."""
    t = np.radians(pa_deg)
    return (float(np.sin(t)), float(np.cos(t))), (float(np.cos(t)), float(-np.sin(t)))


def _mask(
    galaxy: Galaxy,
    band: _Band,
    east: np.ndarray,
    north: np.ndarray,
    stars: np.ndarray,
    maskbits: np.ndarray | None,
    body: tuple[float, float, float] | None,
) -> np.ndarray:
    """The pixels to fill. `body` is the galaxy's ellipse (radius, axis
    ratio, position angle), none where it is not known yet."""
    mask = np.zeros(band.data.shape, bool)
    outside = (
        elliptical_radius(east, north, body[1], body[2]) > body[0]
        if body is not None
        else np.ones(band.data.shape, bool)
    )
    if maskbits is not None:
        mask |= (maskbits & STAR_MASKBITS) != 0
        mask |= ((maskbits & DEFECT_MASKBITS) != 0) & outside
    ny, nx = band.data.shape
    se, sn = standard(stars[:, 0], stars[:, 1], galaxy.ra, galaxy.dec)
    stars = stars[np.hypot(se, sn) > CORE_ARCSEC]
    xs, ys = (
        band.wcs.all_world2pix(stars[:, 0], stars[:, 1], 0) if len(stars) else ([], [])
    )
    for x, y, mag, kind in zip(xs, ys, stars[:, 2], stars[:, 3], strict=True):
        r = star_radius_arcsec(mag) / band.pixel_arcsec
        x0, x1 = int(max(np.floor(x - r), 0)), int(min(np.ceil(x + r) + 1, nx))
        y0, y1 = int(max(np.floor(y - r), 0)), int(min(np.ceil(y + r) + 1, ny))
        if x0 >= x1 or y0 >= y1:
            continue
        if (
            kind == POINT
            and not outside[int(np.clip(y, 0, ny - 1)), int(np.clip(x, 0, nx - 1))]
        ):
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1]
        mask[y0:y1, x0:x1] |= (xx - x) ** 2 + (yy - y) ** 2 <= r * r
    for n in galaxy.neighbours:
        de, dn = standard(np.array(n.ra), np.array(n.dec), galaxy.ra, galaxy.dec)
        if not np.isfinite(de):
            continue
        a, b = _axes(n.pa_deg)
        dx, dy = east - float(de), north - float(dn)
        semi = n.share * n.d26_arcmin * 30
        along = dx * a[0] + dy * a[1]
        across = (dx * b[0] + dy * b[1]) / max(n.axis_ratio, 0.05)
        mask |= along**2 + across**2 <= semi * semi
    mask &= east**2 + north**2 > NUCLEUS_ARCSEC**2
    return mask | ~np.isfinite(band.data)


def fill(
    image: np.ndarray,
    mask: np.ndarray,
    radius: np.ndarray | None = None,
    pixel_arcsec: float = 1.0,
) -> np.ndarray:
    """`image` with its masked pixels filled from the unmasked ones about
    them by pull-push (Gortler et al. 1996): each level of a 2 × 2 pyramid
    holds the mean of its unmasked pixels, and going down, a block takes its
    own mean as far as FILL_COVER of it is unmasked and the level above's,
    interpolated, for the rest, so the fill has no steps.

    With `radius` (each pixel's elliptical radius, arcsec), the fill is the
    galaxy's median at the pixel's radius plus the pull-push of the light
    over that median, so it keeps the structure about a mask but not the
    slope of the galaxy's light across it. The light is smoothed over
    SMOOTH_PIXELS and no pixel of it counts for more than the galaxy's
    FILL_QUANTILE at its radius, outside NUCLEUS_ARCSEC: a bright star's
    halo past its mask paints no more than the galaxy holds there, and
    past the galaxy, the sky. The halo's own light over that comes off
    the unmasked pixels too, all of it at the mask's rim and none at the
    halo's outer edge, so the fill meets its rim. The median and the
    quantile are of the light outside the masks and their halos
    (`_ring_light`). A mask deeper than PROFILE_FILL_ARCSEC goes over to
    the median towards its deepest pixel."""
    if radius is None or mask.all() or not mask.any():
        return np.where(mask, _pull_push(image, ~mask), image).astype(np.float32)
    depth, deepest, across = _mask_depths(mask, pixel_arcsec)
    light = _smoothed(image, ~mask)
    rings = _ring_light(light, mask, across >= 1, radius, pixel_arcsec)
    if rings is None:
        return np.where(mask, _pull_push(image, ~mask), image).astype(np.float32)
    level, high = rings
    high[radius <= NUCLEUS_ARCSEC] = np.inf
    out = image.astype(np.float32)
    halo = ~mask & (across < 1)
    edge = 1 - across[halo]
    out[halo] -= edge * edge * (3 - 2 * edge) * np.maximum(light - high, 0)[halo]
    del across, halo, edge
    light = np.minimum(light, high) - level
    base = level[mask]
    filled = np.clip(_pull_push(light, ~mask)[mask] + base, 0, high[mask])
    del light, level, high
    span = np.maximum(deepest[mask] - PROFILE_FILL_ARCSEC, PROFILE_FILL_ARCSEC)
    share = np.clip((depth[mask] - PROFILE_FILL_ARCSEC) / span, 0, 1)
    out[mask] = filled + share * share * (3 - 2 * share) * (base - filled)
    return out


def _pull_push(image: np.ndarray, known: np.ndarray) -> np.ndarray:
    """The pull-push estimate at each pixel from the `known` ones."""
    sums = [np.where(known, image, 0.0).astype(np.float32)]
    weights = [known.astype(np.float32)]
    while max(sums[-1].shape) > 1:
        sums.append(_pool(sums[-1]))
        weights.append(_pool(weights[-1]))
    out = sums[-1] / np.maximum(weights[-1], 1e-30)
    for level in range(len(sums) - 2, -1, -1):
        weight = weights[level]
        cover = np.clip(weight / (FILL_COVER * 4.0**level), 0, 1)
        mean = sums[level] / np.maximum(weight, 1e-30)
        out = cover * mean + (1 - cover) * _upsample(out, 2, weight.shape)
    return out.astype(np.float32)


def _mask_depths(
    mask: np.ndarray, pixel_arcsec: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each masked pixel's depth into its mask and the depth of that mask's
    deepest pixel (arcsec), 0 outside the masks; and how far across the
    nearest mask's halo each pixel is, 0 in a mask and 1 or more where no
    halo reaches."""
    depth = (ndimage.distance_transform_edt(mask) * pixel_arcsec).astype(np.float32)
    labels, count = ndimage.label(mask)
    deepest = np.zeros(count + 1, np.float32)
    np.maximum.at(deepest, labels.ravel(), depth.ravel())
    deepest = deepest[labels]
    del labels
    near, (rows, cols) = ndimage.distance_transform_edt(~mask, return_indices=True)
    across = (near * pixel_arcsec / (HALO_SHARE * deepest[rows, cols])).astype(
        np.float32
    )
    del near, rows, cols
    return depth, deepest, np.where(mask, 0.0, across).astype(np.float32)


def _smoothed(image: np.ndarray, known: np.ndarray) -> np.ndarray:
    """`image` smoothed over SMOOTH_PIXELS from its `known` pixels only."""
    weight = ndimage.gaussian_filter(known.astype(np.float32), SMOOTH_PIXELS)
    light = ndimage.gaussian_filter(
        np.where(known, image, 0.0).astype(np.float32), SMOOTH_PIXELS
    )
    return light / np.maximum(weight, 1e-6)


def _ring_light(
    light: np.ndarray,
    mask: np.ndarray,
    clean: np.ndarray,
    radius: np.ndarray,
    pixel_arcsec: float,
) -> tuple[np.ndarray, np.ndarray] | None:
    """The median of `light` at each pixel's elliptical radius (`profile`),
    and that plus the FILL_QUANTILE of the light over it, so a ring's own
    slope does not count, each over PROFILE_RINGS rings: of the `clean`
    pixels, outside the masks and their halos, or in a ring with too few of
    them (a star on the nucleus), outside the masks. None with no ring."""

    def at_radius(values: np.ndarray, which: int) -> np.ndarray | None:
        edges, *clean_rings = profile(values, clean, radius, pixel_arcsec)
        _, *unmasked = profile(values, ~mask, radius, pixel_arcsec)
        ring = clean_rings[which]
        ring = np.where(np.isfinite(ring), ring, unmasked[which])
        known = np.isfinite(ring)
        if not known.any():
            return None
        middles = ((edges[:-1] + edges[1:]) / 2)[known]
        ring = ndimage.median_filter(ring[known], PROFILE_RINGS, mode="nearest")
        return np.interp(radius, middles, ring).astype(np.float32)

    level = at_radius(light, 0)
    if level is None:
        return None
    over = at_radius(light - level, 1)
    return level, level + (0 if over is None else over)


def profile(
    image: np.ndarray, clean: np.ndarray, radius: np.ndarray, pixel_arcsec: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The light of the `clean` pixels in rings of the elliptical `radius`
    (arcsec), RING_PIXELS or more wide, at least 2″: the ring edges, and the
    median and FILL_QUANTILE of each ring, no less than the sky, NaN where
    fewer than MIN_RING pixels are clean. The clean pixels are those with
    data, outside the masks and their halos."""
    step = max(RING_PIXELS * pixel_arcsec, 2.0)
    edges = np.arange(0, float(radius.max()), step)
    use = clean & np.isfinite(image)
    rings = np.digitize(radius[use], edges) - 1
    # A key of 16 bits or less takes numpy's radix sort.
    order = np.argsort(rings.astype(np.min_scalar_type(len(edges))), kind="stable")
    values, keys = image[use][order], rings[order]
    starts = np.searchsorted(keys, np.arange(len(edges)))
    medians, highs = (
        np.array(
            [
                np.quantile(values[a:b], (0.5, FILL_QUANTILE))
                if b - a >= MIN_RING
                else (np.nan, np.nan)
                for a, b in itertools.pairwise(starts)
            ]
        )
        .reshape(-1, 2)
        .T
    )
    return edges, np.maximum(medians, 0.0), np.maximum(highs, 0.0)


def _pool(values: np.ndarray) -> np.ndarray:
    ny, nx = values.shape
    padded = np.zeros(((ny + 1) // 2 * 2, (nx + 1) // 2 * 2), values.dtype)
    padded[:ny, :nx] = values
    return padded.reshape(padded.shape[0] // 2, 2, padded.shape[1] // 2, 2).sum(
        axis=(1, 3)
    )


def _upsample(values: np.ndarray, factor: int, shape: tuple[int, int]) -> np.ndarray:
    big = ndimage.zoom(values, factor, order=1, grid_mode=True, mode="nearest")
    out = np.zeros(shape, values.dtype)
    ny, nx = min(shape[0], big.shape[0]), min(shape[1], big.shape[1])
    out[:ny, :nx] = big[:ny, :nx]
    return out


def _sb(
    flux: np.ndarray, pixel_arcsec: float | np.ndarray, zero_point: float
) -> np.ndarray:
    """Surface brightness (mag/arcsec²) of a flux per pixel."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return zero_point - 2.5 * np.log10(flux / pixel_arcsec**2)


def measure_geometry(
    r: np.ndarray,
    clean: np.ndarray,
    east: np.ndarray,
    north: np.ndarray,
    pixel_arcsec: float,
    zero_point: float,
) -> tuple[float, float]:
    """Axis ratio and position angle (deg, east of north) of the `clean`
    pixels of the region brighter than ISOPHOTE_R that holds most of the
    pixels within NUCLEUS_ARCSEC × 3 of the centre (a dust lane can cross the
    centre). The other pixels join the region, so a mask does not cut it,
    but never count: a fill would round it. Round with fewer than
    MIN_SHAPE_PIXELS."""
    bright = _sb(_smoothed(r, clean), pixel_arcsec, zero_point) < ISOPHOTE_R
    labels, _ = ndimage.label(bright | ~clean)
    near = labels[
        (np.hypot(east, north) < max(3 * NUCLEUS_ARCSEC, 2 * pixel_arcsec))
        & (labels > 0)
    ]
    if not near.size:
        return 1.0, 0.0
    region = (labels == np.bincount(near).argmax()) & bright & clean
    if region.sum() < MIN_SHAPE_PIXELS:
        return 1.0, 0.0
    x, y = east[region].astype(float), north[region].astype(float)
    cxx, cyy, cxy = np.mean(x * x), np.mean(y * y), np.mean(x * y)
    root = np.sqrt(((cxx - cyy) / 2) ** 2 + cxy**2)
    major, minor = (cxx + cyy) / 2 + root, (cxx + cyy) / 2 - root
    pa = float(np.degrees(0.5 * np.arctan2(2 * cxy, cyy - cxx)) % 180)
    return float(np.sqrt(max(minor, 0) / major)), pa


def elliptical_radius(
    east: np.ndarray, north: np.ndarray, ratio: float, pa_deg: float
) -> np.ndarray:
    a, b = _axes(pa_deg)
    along = east * a[0] + north * a[1]
    across = (east * b[0] + north * b[1]) / max(ratio, 0.05)
    return np.hypot(along, across)


def map_radius(
    r: np.ndarray,
    clean: np.ndarray,
    radius: np.ndarray,
    pixel_arcsec: float,
    zero_point: float,
) -> float:
    """MAP_EDGE times the radius (arcsec, major axis) where the median r
    surface brightness of the `clean` pixels along the ellipse (`profile`)
    falls under EDGE_R, or the median flux to none."""
    edges, medians, _ = profile(r, clean, radius, pixel_arcsec)
    with np.errstate(invalid="ignore"):
        faint = (medians <= 0) | (_sb(medians, pixel_arcsec, zero_point) > EDGE_R)
    ends = np.flatnonzero(faint)
    return float(MAP_EDGE * (edges[ends[0]] if ends.size else edges[-1]))


def _sample(
    data: np.ndarray,
    wcs: WCS,
    ra: float,
    dec: float,
    east: np.ndarray,
    north: np.ndarray,
) -> np.ndarray:
    """Bilinear samples of an image at offsets (arcsec) from (ra, dec)."""
    sra, sdec = unstandard(east.ravel(), north.ravel(), ra, dec)
    x, y = wcs.all_world2pix(sra, sdec, 0)
    values = ndimage.map_coordinates(
        data, [y, x], order=1, mode="constant", cval=np.nan
    )
    return values.reshape(east.shape)


@dataclass
class _Cleaned:
    g: _Band
    r: _Band
    mask: np.ndarray
    east: np.ndarray
    north: np.ndarray
    # None where a band has no sky taken off.
    sky: tuple[float, float] | None
    # 1 where a band has no data, before the fill; None in a field that grows.
    blank: np.ndarray | None


def _cleaned(
    galaxy: Galaxy,
    factor: int,
    stars: np.ndarray,
    outside: tuple[float, float, float] | None,
    window: float | None = None,
) -> _Cleaned:
    """g and r binned by `factor`, masked and filled, and the sky taken off
    each band: the median outside the ellipse `outside` (radius, axis ratio,
    position angle), none without it or with fewer than MIN_SKY_PIXELS
    there. The fill's rings are that ellipse's, or circles without it: a
    first measure of the geometry must not read it from the fill."""
    box = None if window is None else (galaxy.ra, galaxy.dec, window)
    g = read_binned(galaxy.images["g"], factor, window=box)
    r = read_binned(galaxy.images["r"], factor, window=box)
    # g in the units of r's zero point.
    g.data *= np.float32(
        10 ** (0.4 * (galaxy.zero_points["r"] - galaxy.zero_points["g"]))
    )
    bits = (
        read_binned(galaxy.maskbits, factor, "any", box).data
        if galaxy.maskbits is not None
        else None
    )
    east, north = _offsets(r.wcs, r.data.shape, galaxy.ra, galaxy.dec)
    given = galaxy.geometry
    if outside is not None:
        body = (outside[0] / SKY_FROM, outside[1], outside[2])
    elif galaxy.r26_arcsec:
        shape = (given.axis_ratio, given.position_angle) if given else (1.0, 0.0)
        body = (galaxy.r26_arcsec, *shape)
    else:
        body = None
    mask = _mask(galaxy, r, east, north, stars, bits, body) | ~np.isfinite(g.data)
    blank = (
        None
        if galaxy.field_grows
        else (~np.isfinite(g.data) | ~np.isfinite(r.data)).astype(np.float32)
    )
    sky_region = (
        elliptical_radius(east, north, outside[1], outside[2]) > outside[0]
        if outside is not None
        else np.zeros_like(mask)
    )
    radius = (
        elliptical_radius(east, north, outside[1], outside[2])
        if outside is not None
        else np.hypot(east, north)
    )
    skies = []
    for band in (g, r):
        free = sky_region & ~mask & np.isfinite(band.data)
        sky = (
            float(np.median(band.data[free])) if free.sum() >= MIN_SKY_PIXELS else None
        )
        band.data = fill(
            np.where(np.isfinite(band.data), band.data - (sky or 0.0), 0.0),
            mask,
            radius,
            band.pixel_arcsec,
        )
        skies.append(sky)
    g_sky, r_sky = skies
    found = None if g_sky is None or r_sky is None else (g_sky, r_sky)
    return _Cleaned(g, r, mask, east, north, found, blank)


def _shape(c: _Cleaned, galaxy: Galaxy) -> tuple[float, float, float, float, float]:
    """The axis ratio, position angle and map radius (arcsec) of a cleaned
    image, with the galaxy's given geometry over the measured one, and the
    measured one."""
    zp = galaxy.zero_points["r"]
    clean = _mask_depths(c.mask, c.r.pixel_arcsec)[2] >= 1
    measured = measure_geometry(c.r.data, clean, c.east, c.north, c.r.pixel_arcsec, zp)
    given = galaxy.geometry
    ratio, pa = (given.axis_ratio, given.position_angle) if given else measured
    radius = elliptical_radius(c.east, c.north, ratio, pa)
    reach = max(
        map_radius(c.r.data, clean, radius, c.r.pixel_arcsec, zp),
        MAP_EDGE * (galaxy.r26_arcsec or 0),
    )
    if not reach > 0:
        raise NotDetected(
            f"{galaxy.name}: no ring about the centre is brighter than"
            f" {EDGE_R} r mag/arcsec² and no R26 is given, so the map has no extent"
        )
    return ratio, pa, reach, *measured


def fill_shares(
    whole: np.ndarray, filled: np.ndarray, rings: np.ndarray, half_light: float
) -> tuple[float, float]:
    """The share of the r light filled over masks, in the map and past the
    half-light radius, from the light `whole` and its `filled` part in the
    rings of edges `rings`. A half-light radius at the rim leaves no ring past
    it: there the fill outweighs the galaxy, and the whole map's share counts."""
    outer = rings[:-1] >= half_light
    if not outer.any():
        outer[:] = True
    share = float(filled.sum() / max(whole.sum(), 1e-30))
    return share, float(filled[outer].sum() / max(whole[outer].sum(), 1e-30))


def _sky(c: _Cleaned, galaxy: Galaxy, reach: float) -> tuple[float, float]:
    """The sky taken off a cleaned image, whose sky region is outside SKY_FROM
    × `reach`; FieldOutgrown where there is no sky, or where that ellipse
    passes the nearest edge of a field that can grow."""
    edge = min(c.east.max(), -c.east.min(), c.north.max(), -c.north.min())
    if c.sky is None or (galaxy.field_grows and SKY_FROM * reach > edge):
        raise FieldOutgrown(
            galaxy.name, reach / MAP_EDGE, f"the sky outside {SKY_FROM} map radii"
        )
    return c.sky


def bake(galaxy: Galaxy, stars: np.ndarray, token: str) -> Baked:
    """Bake a galaxy's map from its images and the foreground stars about it."""
    native = native_pixel_arcsec(galaxy.images["r"])
    zp = galaxy.zero_points["r"]

    # The sky region needs the map's radius, which the first pass measures.
    coarse = max(1, round(COARSE_ARCSEC / native))
    c = _cleaned(galaxy, coarse, stars, None)
    ratio, pa, reach, _, _ = _shape(c, galaxy)
    c = _cleaned(galaxy, coarse, stars, (SKY_FROM * reach, ratio, pa))
    ratio, pa, reach, measured_ratio, measured_pa = _shape(c, galaxy)
    _sky(c, galaxy, reach)
    given = galaxy.geometry
    if galaxy.spheroid:
        # A spheroid does not deproject. Its thickness is no disc's: a round
        # elliptical's is 1, where the disc formula divides by zero.
        tilt = None
    elif given and given.inclination is not None:
        tilt = given.inclination
    else:
        tilt = float(structure.hubble_inclination(ratio, galaxy.thickness))

    sky_frame = galaxy.edge_on or tilt is None or tilt > EDGE_ON_DEG
    foreshorten = 1.0 if sky_frame else float(np.cos(np.radians(tilt)))
    if sky_frame:
        # A thin edge-on map is only as tall as its bright light.
        bright = (
            _sb(ndimage.gaussian_filter(c.r.data, 2.0), c.r.pixel_arcsec, zp) < EDGE_R
        )
        bright &= np.hypot(c.east, c.north) < reach
        # Only the light joined to the centre: not stray residuals.
        labels, _ = ndimage.label(bright)
        middle = np.unravel_index(np.argmin(np.hypot(c.east, c.north)), bright.shape)
        bright = labels == labels[middle] if labels[middle] else bright
        _, minor = _axes(pa)
        across = np.abs(c.east * minor[0] + c.north * minor[1])[bright]
        tall = MAP_EDGE * float(np.percentile(across, 99.5)) if across.size else reach
        half = (reach, min(max(tall, 0.1 * reach), reach))
    else:
        half = (reach, reach)
    texel = max(TEXEL_ARCSEC, native, 2 * max(half) / MAX_SIDE)
    size = (int(np.ceil(half[0] / texel)) * 2, int(np.ceil(half[1] / texel)) * 2)
    half = (size[0] * texel / 2, size[1] * texel / 2)
    warp = (
        None
        if sky_frame or galaxy.rings is None
        else _warp(galaxy, galaxy.rings, c, (ratio, pa, tilt), max(half))
    )
    xs = (np.arange(size[0]) + 0.5 - size[0] / 2) * texel
    ys = (np.arange(size[1]) + 0.5 - size[1] / 2) * texel
    # Each texel's sky area over texel², and the shortest sky side of any
    # texel and the longest along x and along y over the texel's side.
    if warp is None:
        share, least, longest = foreshorten, foreshorten, (1.0, foreshorten)
    else:
        _, _, jacobian, share = ring_map(warp[0], *np.meshgrid(xs, ys))
        squares = np.sum(jacobian**2, axis=(0, 1))
        least = float(
            np.sqrt(
                np.min(squares - np.sqrt(np.maximum(squares**2 - 4 * share**2, 0))) / 2
            )
        )
        longest = (
            float(np.hypot(*jacobian[:, 0]).max()),
            float(np.hypot(*jacobian[:, 1]).max()),
        )
        del jacobian, squares

    # A binned pixel wider than a texel's foreshortened side blurs the map.
    fine = max(
        1,
        int(np.floor(texel * least / native)),
        int(np.ceil(2 * WINDOW * reach / native / MAX_FINE)),
    )
    f = _cleaned(galaxy, fine, stars, (SKY_FROM * reach, ratio, pa), WINDOW * reach)
    sky = _sky(f, galaxy, reach)
    # The r light within the reach by elliptical radius, and its filled part.
    at = elliptical_radius(f.east, f.north, ratio, pa)
    rings = np.linspace(0, reach, 257)
    lit = np.maximum(f.r.data, 0)
    whole = np.histogram(at, rings, weights=lit)[0]
    filled = np.histogram(at, rings, weights=lit * f.mask)[0]
    del f.east, f.north, at, lit

    # Sub-samples a binned pixel apart, so that no pixel falls between texels.
    pixel = f.r.pixel_arcsec
    steps = (
        max(1, int(np.ceil(texel * longest[0] / pixel))),
        max(1, int(np.ceil(texel * longest[1] / pixel))),
    )
    major, minor = _axes(pa)
    flux = {"g": np.zeros((size[1], size[0])), "r": np.zeros((size[1], size[0]))}
    # Texels with a sub-sample off a band's image, or by a fixed image's blank.
    off = np.zeros((size[1], size[0]), dtype=bool)
    dust = None if sky_frame else galaxy.dust
    # The face-on A_V of the sub-samples on the dust map, and their count.
    grid = (size[1], size[0]) if dust is not None else (0, 0)
    face_on, covered = np.zeros(grid), np.zeros(grid)
    for i in range(steps[0]):
        for j in range(steps[1]):
            x, y = np.meshgrid(
                xs + ((i + 0.5) / steps[0] - 0.5) * texel,
                ys + ((j + 0.5) / steps[1] - 0.5) * texel,
            )
            if warp is None:
                de = x * major[0] + y * foreshorten * minor[0]
                dn = x * major[1] + y * foreshorten * minor[1]
                unit = foreshorten
            else:
                de, dn, _, unit = ring_map(warp[0], x, y)
            area = texel * texel * unit
            for name, band in (("g", f.g), ("r", f.r)):
                per_pixel = _sample(band.data, band.wcs, galaxy.ra, galaxy.dec, de, dn)
                off |= ~np.isfinite(per_pixel)
                flux[name] += np.nan_to_num(per_pixel) * (area / pixel**2)
            if f.blank is not None:
                off |= _sample(f.blank, f.r.wcs, galaxy.ra, galaxy.dec, de, dn) > 0
            if dust is not None:
                av = _sample(dust.av, dust.wcs, galaxy.ra, galaxy.dec, de, dn) * unit
                face_on += np.nan_to_num(av)
                covered += np.isfinite(av)
    for name in flux:
        flux[name] /= steps[0] * steps[1]

    observed = _colour(flux["g"], flux["r"], texel * np.sqrt(share), zp)
    a, b, q = galaxy.colour_terms
    observed = observed + a + b * observed + q * observed**2
    light = np.maximum(flux["r"], 0) * 10 ** (
        -0.4 * (appearance.V_G[0] + (1 + appearance.V_G[1]) * observed)
    )
    # Outside the atlas's colours at z, the observed colour stands in.
    rest = appearance.rest_colour(observed, galaxy.z)
    rest = np.where(np.isfinite(rest), rest, np.clip(observed, *COLOUR_RANGE))

    # Past the galaxy's edge the light is the sky's noise: it fades out to the map's rim.
    x, y = np.meshgrid(xs, ys)
    t = np.clip(
        (np.hypot(x / half[0], y / half[1]) * MAP_EDGE - 1) / (MAP_EDGE - 1), 0, 1
    )
    if (off & (t < 1)).any():
        raise FieldOutgrown(galaxy.name, reach / MAP_EDGE, "the map")
    light = light * (1 - t * t * (3 - 2 * t))
    if not light.sum() > 0:
        raise ValueError(f"{galaxy.name}: the map holds no light after the sky")
    radius = np.hypot(x, y / (ratio if sky_frame else 1.0)).ravel()
    order = np.argsort(radius)
    cumulative = np.cumsum(light.ravel()[order])
    half_light = float(radius[order][np.searchsorted(cumulative, cumulative[-1] / 2)])
    masked_share, outer_masked_share = fill_shares(whole, filled, rings, half_light)
    meta = {
        "format": FORMAT,
        "token": token,
        "id": galaxy.id,
        "name": galaxy.name,
        "frame": "sky" if sky_frame else "disc",
        "size": list(size),
        "texel_arcsec": round(texel, 5),
        "half_arcsec": [round(h, 3) for h in half],
        "centre": [galaxy.ra, galaxy.dec],
        "position_angle": round(pa, 2),
        "axis_ratio": round(ratio, 4),
        "inclination": None if tilt is None else round(tilt, 2),
        "geometry_source": given.source if given else MEASURED,
        "measured_geometry": [round(measured_ratio, 4), round(measured_pa, 2)],
        "zero_point": zp,
        "v_mag": round(float(zp - 2.5 * np.log10(light.sum())), 3),
        "half_light_arcsec": round(half_light, 2),
        "rest_gr": round(float(np.sum(light * rest) / light.sum()), 4),
        "masked_share": round(masked_share, 4),
        "outer_masked_share": round(outer_masked_share, 4),
        "sky": [round(v, 6) for v in sky],
        "source": galaxy.survey.name,
        "credit": galaxy.survey.credit,
        "license": galaxy.survey.license,
        "credit_url": galaxy.survey.url,
        "distribution": galaxy.survey.distribution,
    }
    tiers = {"survey": galaxy.survey.distribution}
    if warp is not None and galaxy.rings is not None:
        tiers["rings"] = galaxy.rings.distribution
        meta |= {
            "format": RINGS_FORMAT,
            "rings": [[round(float(v), 2) for v in ring] for ring in warp[0]],
            "rings_reference_arcsec": round(warp[1], 2),
            "rings_credit": dict(
                zip(("credit", "license", "credit_url"), galaxy.rings.work, strict=True)
            ),
        }
    face_on_av = None
    if dust is not None:
        share = float(light[covered > 0].sum() / light.sum())
        if share < DUST_COVER:
            logger.info(
                "%s: the dust map covers %.0f%% of the light", galaxy.name, 100 * share
            )
        else:
            with np.errstate(invalid="ignore", divide="ignore"):
                face_on_av = np.maximum(
                    np.where(covered > 0, face_on / covered, 0.0), 0.0
                )
            tiers["dust"] = dust.distribution
            meta["dust"] = {
                "height_ratio": round(dust.height_ratio, 4),
                "covered_share": round(share, 4),
                "credits": [
                    {"credit": credit, "license": terms, "credit_url": page}
                    for credit, terms, page in dust.works
                ],
            }
    if len(tiers) > 1:
        meta["distribution"] = combined(*tiers.values())
        if meta["distribution"] == UNDECIDED:
            raise ValueError(f"{galaxy.name}: no tier for the tiers {tiers}")
    return Baked(light, rest, meta, face_on_av)


def _warp(
    galaxy: Galaxy,
    given: Rings,
    c: _Cleaned,
    card: tuple[float, float, float],
    half: float,
) -> tuple[np.ndarray, float] | None:
    """The card's rings (radius, position angle, inclination; n × 3) out to
    the first past `half`, and the reference radius (arcsec).

    The reference radius is where the median r along the card's ellipse
    falls under ISOPHOTE_R, about μ_B 25, where the catalogues measure the
    geometry of the shape row; else the map's radius. The galaxy's rings
    move so that at that radius they hold the card's position angle and
    inclination (`card`: axis ratio, position angle, inclination). Inside it
    they are the card's. Outside it a ring turns and tilts from the ring
    inside it only as far as keeps every texel's sky area over LEAST_AREA
    and its azimuthal mean within MEAN_AREA (`_areas`). The first step past
    the reference eases in over EASE_STEPS rings. A turn keeps the mean, so
    where the tilt changes the rings keep their turn and tilt less than the
    table. None, logged, where the rings differ from the card at the
    reference radius by over RING_AGREE_DEG: they then trace another disc
    than the card's light. None also where they hold the card's plane out to
    `half`: the card stays FORMAT."""
    ratio, pa, tilt = card
    rings = np.array([given.radius, given.position_angle, given.inclination]).T
    clean = _mask_depths(c.mask, c.r.pixel_arcsec)[2] >= 1
    radius = elliptical_radius(c.east, c.north, ratio, pa)
    edges, medians, _ = profile(c.r.data, clean, radius, c.r.pixel_arcsec)
    with np.errstate(invalid="ignore", divide="ignore"):
        sb = _sb(medians, c.r.pixel_arcsec, galaxy.zero_points["r"])
        faint = (medians <= 0) | (sb > ISOPHOTE_R)
    bright = np.flatnonzero(~faint)
    ends = np.flatnonzero(faint[bright[0] :]) + bright[0] if bright.size else bright
    reference = float(edges[ends[0]]) if ends.size else half / MAP_EDGE
    at_pa, at_tilt = (np.interp(reference, rings[:, 0], rings[:, k]) for k in (1, 2))
    turn = (at_pa - pa + 90) % 180 - 90
    if max(abs(turn), abs(at_tilt - tilt)) > RING_AGREE_DEG:
        logger.warning(
            "%s: at %.0f″ the rings are at PA %.1f, i %.1f and the card at %.1f,"
            " %.1f: no rings",
            galaxy.name,
            reference,
            at_pa,
            at_tilt,
            pa,
            tilt,
        )
        return None
    rings[:, 1] += pa - at_pa
    rings[:, 2] = np.clip(rings[:, 2] + tilt - at_tilt, 0.0, 90.0)
    # Inside the reference radius the starlight outweighs the gas: the disc
    # holds the card's plane, and an inner ring off it would sample one sky
    # pixel twice.
    rings = np.concatenate(
        [[[0.0, pa, tilt], [reference, pa, tilt]], rings[rings[:, 0] > reference]]
    )
    # The share of MEAN_AREA that each ring may take.
    ease = np.ones(len(rings))
    if len(rings) > 2 and not np.array_equal(rings[1, 1:], rings[2, 1:]):
        t = np.arange(1, EASE_STEPS)[:, None] / EASE_STEPS
        smooth = t * t * (3 - 2 * t)
        eased = rings[1] + t * (rings[2] - rings[1])
        eased[:, 1:] = rings[1, 1:] + smooth * (rings[2, 1:] - rings[1, 1:])
        rings = np.concatenate([rings[:2], eased, rings[2:]])
        ease = np.concatenate([ease[:2], smooth[:, 0], ease[2:]])
    wished = rings.copy()
    flat = np.cos(np.radians(tilt))
    for k in range(2, len(rings)):
        inner, wish = rings[k - 1], wished[k]
        # The tilt alone sets the mean area; the turn and the tilt the least.
        spread = MEAN_AREA * ease[k] * flat
        aim = _furthest(inner, wish, 2, -np.inf, (flat - spread, flat + spread))
        rings[k] = _furthest(inner, aim, 1, LEAST_AREA * flat, (-np.inf, np.inf))
    moved = np.abs(wished[:, 1:] - rings[:, 1:])
    if moved.max() > 0:
        logger.info(
            "%s: %d rings turned or tilted less to keep the texels' sky area,"
            " by up to %.1f° in PA and %.1f° in i",
            galaxy.name,
            np.count_nonzero(moved.max(axis=1) > 0),
            moved[:, 0].max(),
            moved[:, 1].max(),
        )
    beyond = np.flatnonzero(rings[:, 0] >= half)
    kept = rings[: beyond[0] + 1] if beyond.size else rings
    if (kept[:, 1:] == (pa, tilt)).all():
        return None
    return kept, reference


def _furthest(
    inner: np.ndarray,
    outer: np.ndarray,
    first: int,
    least: float,
    mean: tuple[float, float],
) -> np.ndarray:
    """`outer` (radius, position angle, inclination) with its columns from
    `first` on moved back toward `inner`, by bisection, as little as keeps
    the texels' least sky area over `least` and their mean in `mean` (`_areas`)."""

    def ring(share: float) -> np.ndarray:
        out = outer.copy()
        out[first:] = inner[first:] + share * (outer[first:] - inner[first:])
        return out

    def keeps(share: float) -> bool:
        low, lowest_mean, highest_mean = _areas(inner, ring(share))
        return low >= least and mean[0] <= lowest_mean and highest_mean <= mean[1]

    if keeps(1.0):
        return outer
    low, high = 0.0, 1.0
    for _ in range(30):
        mid = (low + high) / 2
        low, high = (mid, high) if keeps(mid) else (low, mid)
    return ring(low)


def _areas(inner: np.ndarray, outer: np.ndarray) -> tuple[float, float, float]:
    """The sky area of a texel between two rings (radius, position angle,
    inclination), over a texel's: the least at any radius and azimuth, and
    the least and the most of its mean over the azimuth.

    With c = cos i(R) and θ = PA(R), linear in R, a texel at azimuth φ in the
    disc covers c + R c′ sin² φ + R θ′ (1 − c²) sin φ cos φ of it
    (`ring_map`). The least over φ is c + (a − √(a² + b²)) / 2 and the mean
    c + a / 2, with a = R c′ and b = R θ′ (1 − c²)."""
    (r0, pa0, i0), (r1, pa1, i1) = inner, outer
    radius = np.linspace(r0, r1, 17)
    tilt = np.radians(np.interp(radius, (r0, r1), (i0, i1)))
    cos = np.cos(tilt)
    a = -radius * np.sin(tilt) * np.radians(i1 - i0) / (r1 - r0)
    b = radius * np.radians(pa1 - pa0) / (r1 - r0) * (1 - cos**2)
    mean = cos + a / 2
    least = float(np.min(cos + (a - np.hypot(a, b)) / 2))
    return least, float(mean.min()), float(mean.max())


def ring_map(
    rings: np.ndarray, x: np.ndarray, y: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The sky offsets (east, north; arcsec) of the disc points (x, y)
    through the rings (`_warp`; linear in radius between rings), the
    Jacobian of that map, d(east, north) / d(x, y) (2 × 2 × the shape of x),
    and the sky area of a unit of disc there: positive where the map keeps
    the card's handedness, negative in a fold."""
    sky, jacobian = _ring_sheet(rings, x, y)
    jacobian = jacobian[:2]
    area = jacobian[0, 1] * jacobian[1, 0] - jacobian[0, 0] * jacobian[1, 1]
    return sky[0], sky[1], jacobian, area


def sheet_normals(rings: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The normal (east, north, away from Earth; 3 × the shape of x) of the
    sheet of a disc card through `rings` at its disc points (x, y), as long
    as the sheet's area per unit of disc: ∂P/∂x × ∂P/∂y of `ring_map`'s point
    with the depth −y sin i(R), the near side +1. Constant rings give a flat
    card's. Its component toward Earth is `ring_map`'s area."""
    _, jacobian = _ring_sheet(rings, x, y)
    return np.cross(jacobian[:, 0], jacobian[:, 1], axis=0)


def _ring_sheet(
    rings: np.ndarray, x: np.ndarray, y: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """`ring_map`'s sky offsets (2 × the shape of x) and the Jacobian of the
    sheet's point (east, north, away from Earth) by (x, y) (3 × 2 × the shape)."""
    radius = np.hypot(x, y)
    r, pa, tilt = rings.T
    t = np.radians(np.interp(radius, r, pa))
    i = np.radians(np.interp(radius, r, tilt))
    segment = np.clip(np.searchsorted(r, radius, side="right") - 1, 0, len(r) - 2)
    inside = radius < r[-1]
    turn = np.where(inside, np.radians(np.diff(pa) / np.diff(r))[segment], 0.0)
    bend = np.where(inside, np.radians(np.diff(tilt) / np.diff(r))[segment], 0.0)
    cos, sin = np.cos(i), np.sin(i)
    zero = np.zeros_like(t)
    major = np.array([np.sin(t), np.cos(t), zero])
    minor = np.array([np.cos(t), -np.sin(t), zero])
    sky = x * major[:2] + y * cos * minor[:2]
    # How the point moves with R at fixed (x, y), as the rings turn and tilt.
    outward = turn * (x * minor - y * cos * major) - y * bend * (
        sin * minor + cos * np.array([zero, zero, 1.0 + zero])
    )
    with np.errstate(invalid="ignore", divide="ignore"):
        ux = np.where(radius > 0, x / radius, 0.0)
        uy = np.where(radius > 0, y / radius, 0.0)
    across = cos * minor - sin * np.array([zero, zero, 1.0 + zero])
    jacobian = np.stack([major + outward * ux, across + outward * uy], axis=1)
    return sky, jacobian


def transmission(depth: np.ndarray | float, height_ratio: float) -> np.ndarray:
    """The share of a disc's light that leaves it along a line of sight that
    crosses the dust layer with V optical depth `depth` (face-on depth over
    |cos| of the angle to the disc's normal).

    With u = e^(−|z|/h_stars), uniform over the stars, a star at height z has
    the share u^(1/ζ)/2 of the column in front of it on the near side and
    1 − u^(1/ζ)/2 on the far side, ζ = `height_ratio`:
    T = ½ ∫₀¹ [exp(−depth/2 · u^(1/ζ)) + exp(−depth · (1 − u^(1/ζ)/2))] du,
    by QUADRATURE_POINTS Gauss–Legendre points in u."""
    x, w = np.polynomial.legendre.leggauss(QUADRATURE_POINTS)
    s = ((x + 1) / 2) ** (1 / height_ratio)
    t = np.asarray(depth, float)[..., None]
    near = np.exp(-t / 2 * s)
    far = np.exp(-t * (1 - s / 2))
    return np.sum(w / 2 * (near + far) / 2, axis=-1)


def view_ratio(
    face_on_av: np.ndarray | float,
    cos_camera: np.ndarray | float,
    cos_earth: np.ndarray | float,
    height_ratio: float,
) -> np.ndarray:
    """The factor on a texel's light seen from the camera: its transmission
    there over that seen from Earth. `cos_*` is |n · d|, d the unit vector
    to the camera or to Earth and n `sheet_normals` at the texel. From Earth
    the depth is then the measured one."""
    tau = np.asarray(face_on_av) / MAG_PER_TAU
    return transmission(tau / cos_camera, height_ratio) / transmission(
        tau / cos_earth, height_ratio
    )


def dust_view(rgb: np.ndarray, meta: Mapping) -> list[list[int]]:
    """The view table of a disc card with dust, from its codes as a client
    decodes them: −2.5 log10 F (millimag) toward each node of
    `view_magnitude`, F = Σ L · `view_ratio` / Σ L over the lit texels, μ
    at least LEAST_COS. A sprite takes it in place of the card, so the
    camera's line is the same for every texel, as is Earth's. The table is
    shifted so that `view_magnitude` toward Earth is 0."""
    lo, hi = meta["light"]["log_range"]
    code = rgb[..., 0].astype(float)
    lit = code > 0
    light = 10 ** (lo + (code[lit] - 1) / 254 * (hi - lo))
    av = meta["dust"]["range"][1] * (rgb[..., 2][lit] / 255.0) ** 2
    (columns, rows), (hx, hy) = meta["size"], meta["half_arcsec"]
    x, y = np.meshgrid(
        (np.arange(columns) + 0.5 - columns / 2) * (2 * hx / columns),
        (np.arange(rows) + 0.5 - rows / 2) * (2 * hy / rows),
    )
    warped = bool(meta.get("rings"))
    pa, tilt = meta["position_angle"], meta["inclination"]
    rings = np.array(meta["rings"] if warped else [[0.0, pa, tilt], [1.0, pa, tilt]])
    normals = sheet_normals(rings, x[lit], y[lit])
    centre = sheet_normals(rings, np.zeros(1), np.zeros(1))[:, 0]
    earth = np.array([0.0, 0.0, -1.0])
    ratio = meta["dust"]["height_ratio"]
    seen = np.maximum(np.abs(earth @ normals), LEAST_COS)
    azimuths = VIEW_AZIMUTH if warped else 1
    table = np.empty((VIEW_POLAR, azimuths))
    for j, k in itertools.product(range(VIEW_POLAR), range(azimuths)):
        toward = _view_node(_view_frame(centre, earth), j, k, azimuths)
        camera = np.maximum(np.abs(toward @ normals), LEAST_COS)
        factor = view_ratio(av, camera, seen, ratio)
        table[j, k] = -2.5 * np.log10(np.sum(light * factor) / light.sum())
    table -= view_magnitude((table * 1000).tolist(), centre, earth, earth)
    return np.round(table * 1000).astype(int).tolist()


def view_magnitude(
    view: Sequence[Sequence[float]],
    normal: np.ndarray,
    earth: np.ndarray,
    camera: np.ndarray,
) -> float:
    """The magnitude (mag) that a view table (`dust_view`, millimag) adds to
    a galaxy seen along `camera`, the unit vector from the galaxy to the
    camera, as a client takes it. `normal` is the disc's and `earth` the
    unit vector to Earth. The table's frame has its y on Earth's line in the
    disc's plane; a line and its reverse see the same. Its nodes are at
    |cos| = (1 − j / (VIEW_POLAR − 1))³ to the normal, at the azimuths 2πk / n
    from y toward x, n its columns; it is bilinear between them, in j and
    in the azimuth."""
    x, y, n = _view_frame(normal, earth)
    toward = camera if camera @ n >= 0 else -camera
    j = (1 - np.cbrt(min(float(toward @ n), 1.0))) * (VIEW_POLAR - 1)
    table = np.asarray(view, float)
    azimuths = table.shape[1]
    p = np.arctan2(toward @ x, toward @ y) / (2 * np.pi) * azimuths % azimuths
    j0, k0 = min(int(j), VIEW_POLAR - 2), int(p) % azimuths
    a, b, k1 = j - j0, p - np.floor(p), (k0 + 1) % azimuths
    near = (1 - b) * table[j0, k0] + b * table[j0, k1]
    far = (1 - b) * table[j0 + 1, k0] + b * table[j0 + 1, k1]
    return float((1 - a) * near + a * far) / 1000


def _view_frame(
    normal: np.ndarray, earth: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The axes (x, y, normal) of a view table (`view_magnitude`)."""
    n = normal / np.linalg.norm(normal)
    y = earth - (earth @ n) * n
    if np.linalg.norm(y) < 1e-6:
        # Face-on: any line in the plane.
        y = np.cross(n, (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0))
    y = y / np.linalg.norm(y)
    return np.cross(y, n), y, n


def _view_node(
    frame: tuple[np.ndarray, np.ndarray, np.ndarray], j: int, k: int, azimuths: int
) -> np.ndarray:
    """The unit vector of a view table's node (`view_magnitude`)."""
    x, y, n = frame
    cos = (1 - j / (VIEW_POLAR - 1)) ** 3
    azimuth = 2 * np.pi * k / azimuths
    return (
        np.sqrt(1 - cos * cos) * (np.sin(azimuth) * x + np.cos(azimuth) * y) + cos * n
    )


def _colour(
    g: np.ndarray, r: np.ndarray, texel: float | np.ndarray, zero_point: float
) -> np.ndarray:
    """Observed g − r of each texel, smoothed over 0.7 texels, over 2 where r
    is fainter than the first of COLOUR_SMOOTH_R and over 6 past the second."""

    def smoothed(sigma: float) -> np.ndarray:
        gs, rs = ndimage.gaussian_filter(g, sigma), ndimage.gaussian_filter(r, sigma)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where((gs > 0) & (rs > 0), -2.5 * np.log10(gs / rs), np.nan)

    sb = _sb(np.maximum(ndimage.gaussian_filter(r, 1.0), 1e-30), texel, zero_point)
    out = smoothed(0.7)
    for sigma, fainter in zip((2.0, 6.0), COLOUR_SMOOTH_R, strict=True):
        out = np.where(sb > fainter, smoothed(sigma), out)
    fallback = float(np.nanmedian(out)) if np.isfinite(out).any() else 0.6
    return np.clip(np.where(np.isfinite(out), out, fallback), -1.0, 2.0)


def reduced(baked: Baked, factor: int) -> Baked:
    """The map in blocks of `factor` × `factor` texels: the light summed, the
    colour and the dust weighted by it. Each side is padded evenly with dark
    texels to a multiple of 2 × `factor`, so the centre stays a texel corner."""
    rows, cols = baked.light.shape
    pad = [(-n % (2 * factor)) // 2 for n in (rows, cols)]
    shape = ((rows + 2 * pad[0]) // factor, (cols + 2 * pad[1]) // factor)

    def blocks(values: np.ndarray) -> np.ndarray:
        padded = np.pad(values, [(p, p) for p in pad])
        return padded.reshape(shape[0], factor, shape[1], factor).sum(axis=(1, 3))

    def weighted(values: np.ndarray) -> np.ndarray:
        flat = blocks(values) / factor**2
        return np.where(
            light > 0, blocks(baked.light * values) / np.maximum(light, 1e-300), flat
        )

    light = blocks(baked.light)
    colour = weighted(baked.colour)
    dust = None if baked.dust is None else weighted(baked.dust)
    meta = dict(baked.meta)
    texel = baked.meta["texel_arcsec"] * factor
    meta["size"] = [shape[1], shape[0]]
    meta["texel_arcsec"] = round(texel, 5)
    meta["half_arcsec"] = [round(n * texel / 2, 3) for n in meta["size"]]
    return Baked(light, colour, meta, dust)


def encode(baked: Baked) -> tuple[np.ndarray, dict]:
    """The 8-bit codes (rows, columns, RGB) and the metadata with the code
    ranges. Light: 0 is none, then 1 to 255 over log10 [lo, hi]. Dust:
    A_V = hi (code / 255)², hi the A_V under which DUST_RANGE_SHARE of the
    light lies."""
    light = baked.light
    hi = round(float(np.log10(light.max())), 5)
    lo = round(hi - LIGHT_DECADES, 5)
    with np.errstate(divide="ignore"):
        logs = np.log10(light)
    code = np.where(light > 10**lo, 1 + np.round((logs - lo) / (hi - lo) * 254), 0)
    c0, c1 = COLOUR_RANGE
    colour = np.round(np.clip((baked.colour - c0) / (c1 - c0), 0, 1) * 255)
    rgb = np.zeros((*light.shape, 3), np.uint8)
    rgb[..., 0] = code
    rgb[..., 1] = colour
    decoded = np.where(code > 0, 10 ** (lo + (code - 1) / 254 * (hi - lo)), 0.0)
    meta = dict(baked.meta)
    meta["light"] = {
        "unit": "V, the flux of one zero-point unit per texel",
        "zero_point": baked.meta["zero_point"],
        "log_range": [lo, hi],
        "total": float(decoded.sum()),
    }
    meta["colour"] = {"quantity": "rest g - r", "range": list(COLOUR_RANGE)}
    if baked.dust is not None:
        order = np.argsort(baked.dust, axis=None)
        lit = np.cumsum(light.ravel()[order])
        at = np.searchsorted(lit, DUST_RANGE_SHARE * lit[-1])
        top = float(np.ceil(baked.dust.ravel()[order][at] * 1000) / 1000)
        if top > 0:
            rgb[..., 2] = np.round(np.sqrt(np.minimum(baked.dust, top) / top) * 255)
        meta["dust"] = baked.meta["dust"] | {
            "quantity": "face-on A_V of the galaxy's own dust, mag",
            "range": [0.0, top],
        }
    return rgb, meta


# The files of a galaxy under the image tree, by its ID.
IMAGE_TREE = "gximg"
CARD_PATH = "card/{id}.webp"
MAP_PATH = "map/{id}.webp"
# The picture for its page (`hero.py`).
HERO_PATH = "hero/{id}.webp"


def write_images(baked: Baked, root: Path) -> dict[str, dict]:
    """Write a galaxy's card and, where finer, its map under the image tree
    `root`, in place of any of an earlier bake; returns the metadata of each
    by its kind."""
    factor = int(np.ceil(max(baked.light.shape) / CARD_SIDE))
    card = reduced(baked, factor) if factor > 1 else baked
    card = Baked(
        card.light,
        card.colour,
        card.meta
        | {"kind": "card", "map_size": baked.meta["size"] if factor > 1 else None},
        card.dust,
    )
    written = {"card": _write_webp(card, root / CARD_PATH.format(id=baked.meta["id"]))}
    map_path = root / MAP_PATH.format(id=baked.meta["id"])
    if factor > 1:
        whole = Baked(
            baked.light, baked.colour, baked.meta | {"kind": "map"}, baked.dust
        )
        written["map"] = _write_webp(whole, map_path)
    else:
        map_path.unlink(missing_ok=True)
    return written


def prune_images(root: Path, keep: Collection[int]) -> list[int]:
    """Delete from the image tree `root` the card, map and hero picture of
    each galaxy not in `keep`, and every partial file; returns the IDs
    deleted."""
    gone = set()
    for pattern in (CARD_PATH, MAP_PATH, HERO_PATH):
        folder = root / Path(pattern).parent
        for path in folder.glob("*.part"):
            path.unlink()
        for path in folder.glob("*" + Path(pattern).suffix):
            if int(path.stem) not in keep:
                path.unlink()
                gone.add(int(path.stem))
    return sorted(gone)


def _write_webp(baked: Baked, path: Path) -> dict:
    rgb, meta = encode(baked)
    if meta["kind"] == "card" and "dust" in meta:
        meta["dust"] = meta["dust"] | {"view": dust_view(rgb, meta)}
    # Method 4 keeps the encode a small part of each bake's time.
    save_webp(rgb, meta, path, lossless=True, quality=100, method=4)
    return meta


def save_webp(rgb: np.ndarray, meta: dict, path: Path, **encoding: Any) -> None:
    """Write 8-bit RGB as WebP (Pillow's `encoding` options) with `meta` in
    its EXIF envelope (`META_SENTINEL`)."""
    body = json.dumps(meta, ensure_ascii=True, separators=(",", ":"))
    exif = Image.Exif()
    exif[0x010E] = f"{META_SENTINEL}{len(body)}:{body}"
    buffer = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buffer, "WEBP", exif=exif.tobytes(), **encoding)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A stopped bake leaves no partial file under the served name.
    part = path.with_name(path.name + ".part")
    part.write_bytes(buffer.getvalue())
    part.replace(path)


def read_metadata(data: bytes) -> dict | None:
    """The metadata envelope of a file, as a client reads it."""
    at = data.find(META_SENTINEL.encode())
    if at < 0:
        return None
    rest = data[at + len(META_SENTINEL) :]
    length, _, body = rest.partition(b":")
    return json.loads(body[: int(length)])


SUMMARY_COLUMNS = (
    "rest_gr",
    "position_angle",
    "axis_ratio",
    "inclination",
    "dust_view",
)


def summaries(root: Path) -> dict[str, np.ndarray]:
    """What the export takes from the maps of the image tree `root`, from the
    metadata of each card: `id` (sorted), SUMMARY_COLUMNS, the tier of its
    pixels (`distribution`), the texel of its finest image (`texel_arcsec`,
    its map's), the view table of its dust (`view`, `dust_view`), and the
    images' `token`. The geometry is only that of a map whose bake measured
    it, for a row whose tilt is from the hash; NaN otherwise, and the
    inclination NaN for a spheroid. `view` is None for a card with no table,
    and `dust_view` NaN; else it is 1 + the card's rank among those with one.
    A tree holds the cards of one token (`scripts/bake_galaxy_images.py`
    prunes the others): a card of a second token raises."""
    names = ("id", *SUMMARY_COLUMNS[:-1], "distribution", "texel_arcsec")
    found = {name: [] for name in names}
    views = []
    tokens = set()
    for path in (root / Path(CARD_PATH).parent).glob("*.webp"):
        meta = read_metadata(path.read_bytes())
        if meta is None:
            continue
        tokens.add(meta["token"])
        if len(tokens) > 1:
            raise ValueError(f"{root}: cards of the tokens {sorted(tokens)}")
        measured = meta["geometry_source"] == MEASURED
        found["id"].append(int(meta["id"]))
        found["rest_gr"].append(float(meta["rest_gr"]))
        for name in ("position_angle", "axis_ratio", "inclination"):
            value = meta[name] if measured else None
            found[name].append(np.nan if value is None else float(value))
        found["distribution"].append(meta["distribution"])
        # A card sums blocks of its map as `write_images` sized them.
        block = np.ceil(max(meta["map_size"]) / CARD_SIDE) if meta["map_size"] else 1
        found["texel_arcsec"].append(round(meta["texel_arcsec"] / block, 5))
        views.append(meta.get("dust", {}).get("view"))
    order = np.argsort(np.array(found["id"], np.int64))
    kinds = {"id": np.int64, "distribution": str}
    out = {
        name: np.array(values, kinds.get(name, float))[order]
        for name, values in found.items()
    }
    # Element by element: numpy would stack equal tables into one array.
    out["view"] = np.empty(len(views), object)
    for at, index in enumerate(order):
        out["view"][at] = views[index]
    out["dust_view"] = view_ranks(out["view"])
    return out | {"token": np.array(sorted(tokens))}


def view_ranks(views: np.ndarray) -> np.ndarray:
    """1 + each card's rank among those with a view table, NaN for one with
    none."""
    viewed = np.array([view is not None for view in views], bool)
    return np.where(viewed, np.cumsum(viewed), np.nan)
