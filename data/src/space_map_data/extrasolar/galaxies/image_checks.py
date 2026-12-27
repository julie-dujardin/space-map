"""Checks of a baked map for defects of the survey's pixels.

A check flags; it fixes nothing, and a flagged map still ships. A person
looks at each flag (contact sheets, `scripts/galaxy_image_sheets.py`), and
the defects that they confirm go to `images.DEFECTS`. The thresholds are
set on the pilot bakes and on the contact sheet of 197 random galaxies of
the set. On the pilots they flag M 81 (a seam), M 101 (an
over-subtracted outer disc), M 104 (a CCD block), M 33 (holes and a missing
brick), and nothing on M 51, NGC 3184, NGC 1300, NGC 4565 and NGC 253. On
the sample they flag 11 galaxies (6 %): the holes and seams are real, a
step under SEAM_STEP or a drop under DROP_MAG was not, by eye.

The checks read the field's mosaic (`legacy.mosaic`, or a fixed one such as
an SGA-2020 group's), the map's metadata and the galaxy's field
(`image_set.field`, with the galaxy's `centre`, ra and dec: a group mosaic is
not centred on each member). The map's ellipse is the metadata's position
angle and axis ratio on the sky about that centre, out to its half size.

1. `missing-brick`: a brick of the field that no region covers; `mixed`: a
   field of north and south bricks, two calibrations with a risk of a seam.
2. `holes`: the share of pixels with no data in the map's ellipse, outside
   CORE_ARCSEC and the star masks of `maskbits`, over HOLES_SHARE in g or r.
3. `seam`: the log of r over its median along the ellipse, where that is
   brighter than SEAM_FAINTEST, as the median of each line of pixels along
   RA and along Dec. A step of more than SEAM_STEP between the medians over
   SEAM_ARCSEC on each side of a line flags when it is sharp (`_step`). The
   flag names the largest step only. On the pilots: M 81 102 % (369″ N; its
   known seam, 211″ S, is 64 %), M 33 134 %; M 101 37 %, NGC 4565 28 % and
   M 51 21 % pass. M 104's block is in its faint halo, past SEAM_FAINTEST:
   its holes flag it.
4. `over-subtraction`: a ring of the r profile inside R26, RING_SHARE of R26
   and at least a pixel wide, whose median is under −σ of the sky (outside
   SKY_FROM map radii, as the bake's), or that
   falls more than DROP_MAG, or to the sky, from the next ring inside it
   while that is brighter than DROP_FROM. A ring with no pixels counts as
   none.
   `flux-deficit`: the map's V fainter than SGA-2020's at 26 mag/arcsec² by
   more than DEFICIT_MAG.
5. `colour`: the map's rest g − r outside COLOUR_BOUNDS, or further than
   COLOUR_OFF from SGA-2020's at 26 mag/arcsec².
"""

import warnings
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from astropy.io import fits

from space_map_data.extrasolar.galaxies import appearance, images

CORE_ARCSEC = 6.0
HOLES_SHARE = 0.03
# Bits of `maskbits` left out of the holes: the star masks, and saturated.
STAR_BITS = images.STAR_MASKBITS | 0x4 | 0x8
SEAM_STEP = 0.5
SEAM_ARCSEC = 30.0
SEAM_SHARP_ARCSEC = 4.0
SEAM_SHARP = (0.8, 1.25)
SEAM_MIN_PIXELS = 10
# The seam check reads the ellipse where its median r is brighter than this
# (mag/arcsec²): fainter, the noise passes SEAM_STEP.
SEAM_FAINTEST = 24.0
RING_SHARE = 0.1
DROP_MAG = 2.0
DROP_FROM = 27.0
DEFICIT_MAG = 0.25
COLOUR_BOUNDS = (0.1, 1.1)
COLOUR_OFF = 0.15
# Pixels across a mosaic as the checks read it, at most.
READ_SIDE = 2048


@dataclass(frozen=True)
class Flag:
    kind: str
    value: float
    detail: str


@dataclass(frozen=True)
class Atlas:
    """SGA-2020's g and r within its 26 mag/arcsec² isophote (AB)."""

    g: float
    r: float


@dataclass
class _Field:
    g: np.ndarray
    r: np.ndarray
    # The share of each binned pixel with data, by band.
    data: dict[str, np.ndarray]
    bits: np.ndarray
    radius: np.ndarray
    centre: np.ndarray
    # The galaxy's pixel: row, column.
    at: tuple[float, float]
    pixel_arcsec: float


def _read(mosaic: Mapping[str, Path], meta: dict, centre: Sequence[float]) -> _Field:
    with fits.open(mosaic["r"], memmap=True) as hdus:
        side = max(images._image_hdu(hdus).shape)
    factor = max(1, int(np.ceil(side / READ_SIDE)))
    g = images.read_binned(mosaic["g"], factor)
    r = images.read_binned(mosaic["r"], factor)
    bits = images.read_binned(mosaic["maskbits"], factor, "any").data
    ny, nx = r.data.shape
    # The mosaic is a gnomonic grid, north up and east left.
    x0, y0 = r.wcs.all_world2pix(centre[0], centre[1], 0)
    yy, xx = np.mgrid[0:ny, 0:nx]
    east = -(xx - x0) * r.pixel_arcsec
    north = (yy - y0) * r.pixel_arcsec
    ratio = meta["axis_ratio"]
    radius = images.elliptical_radius(east, north, ratio, meta["position_angle"])
    data = {b: images.read_binned(mosaic[b], factor, "finite").data for b in ("g", "r")}
    return _Field(
        g.data,
        r.data,
        data,
        bits,
        radius,
        np.hypot(east, north),
        (float(y0), float(x0)),
        r.pixel_arcsec,
    )


def _sb(flux: np.ndarray, pixel_arcsec: float) -> np.ndarray:
    """Surface brightness (mag/arcsec²) of nanomaggies per pixel."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return 22.5 - 2.5 * np.log10(flux / pixel_arcsec**2)


def holes(f: _Field, reach: float) -> list[Flag]:
    inside = (f.radius < reach) & (f.centre > CORE_ARCSEC) & ((f.bits & STAR_BITS) == 0)
    out = []
    for band, data in f.data.items():
        share = float(1 - np.mean(data[inside])) if inside.any() else 0.0
        if share > HOLES_SHARE:
            out.append(
                Flag("holes", share, f"{band}: {share:.1%} of the map has no data")
            )
    return out


def _profile(
    f: _Field, values: np.ndarray, edges: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The median of each ring between `edges`, NaN for none, and its pixels."""
    ok = np.isfinite(values) & ((f.bits & STAR_BITS) == 0)
    which = np.digitize(f.radius[ok], edges) - 1
    picked = values[ok]
    counts = np.array([np.count_nonzero(which == k) for k in range(len(edges) - 1)])
    medians = np.array(
        [np.median(picked[which == k]) if n else np.nan for k, n in enumerate(counts)]
    )
    return medians, counts


def _step(lines: np.ndarray, wide: int, narrow: int) -> tuple[float, int]:
    """The largest step of a profile (log) between the medians of `wide`
    lines on each side, among the sharp ones: over `narrow` lines on each
    side it changes by SEAM_SHARP of that. A gradient or an arm changes over
    many lines, a dust lane is a spike; a seam is a step at one line."""
    best, where = 0.0, -1
    for k in range(wide, len(lines) - wide + 1):
        a, b = lines[k - wide : k], lines[k : k + wide]
        if np.isfinite(a).sum() < wide / 2 or np.isfinite(b).sum() < wide / 2:
            continue
        step = float(np.nanmedian(b) - np.nanmedian(a))
        sharp = float(np.nanmedian(b[:narrow]) - np.nanmedian(a[-narrow:]))
        share = sharp / step if step else 0.0
        if abs(step) > best and SEAM_SHARP[0] <= share <= SEAM_SHARP[1]:
            best, where = abs(step), k
    return best, where


def seam(f: _Field, reach: float) -> list[Flag]:
    step = max(f.pixel_arcsec * 2, reach / 40)
    edges = np.arange(0, reach + step, step)
    model = _profile(f, f.r, edges)[0][
        np.clip(np.digitize(f.radius, edges) - 1, 0, len(edges) - 2)
    ]
    with np.errstate(invalid="ignore", divide="ignore"):
        residual = np.log(f.r / model)
    use = np.isfinite(residual) & (_sb(model, f.pixel_arcsec) < SEAM_FAINTEST)
    use &= (f.radius < reach) & (f.centre > CORE_ARCSEC) & ((f.bits & STAR_BITS) == 0)
    residual = np.where(use, residual, np.nan)
    wide = max(2, round(SEAM_ARCSEC / f.pixel_arcsec))
    narrow = max(1, round(SEAM_SHARP_ARCSEC / f.pixel_arcsec))
    out = []
    for axis, name in ((0, "Dec"), (1, "RA")):
        with warnings.catch_warnings():
            # A line with no pixel to read is NaN.
            warnings.simplefilter("ignore", RuntimeWarning)
            lines = np.nanmedian(residual, axis=1 - axis)
        lines = np.where(use.sum(axis=1 - axis) >= SEAM_MIN_PIXELS, lines, np.nan)
        jump, where = _step(lines, wide, narrow)
        if jump > np.log1p(SEAM_STEP):
            # Lines run north and west from index 0.
            offset = (where - f.at[axis]) * f.pixel_arcsec
            side = ("N", "S") if axis == 0 else ("W", "E")
            out.append(
                Flag(
                    "seam",
                    float(np.expm1(jump)),
                    f"a step of {np.expm1(jump):.0%} along {name},"
                    f" {abs(offset):.0f}″ {side[offset < 0]} of the centre",
                )
            )
    return out


def over_subtraction(f: _Field, reach: float, r26: float) -> list[Flag]:
    """Check 4: `reach` is the map's radius, `r26` the span of the rings."""
    sky = np.isfinite(f.r) & (f.radius > images.SKY_FROM * reach)
    sky &= (f.bits & STAR_BITS) == 0
    if sky.sum() < images.MIN_SKY_PIXELS:
        return []
    level = float(np.median(f.r[sky]))
    sigma = 1.4826 * float(np.median(np.abs(f.r[sky] - level)))
    if not sigma > 0:
        # A sky with no noise gives no scale for the rings.
        return []
    width = max(RING_SHARE * r26, f.pixel_arcsec)
    edges = np.arange(0, r26 + width / 2, width)
    rings, counts = _profile(f, f.r - level, edges)
    out = []
    low = np.flatnonzero(rings < -sigma)
    if low.size:
        k = int(low[0])
        out.append(
            Flag(
                "over-subtraction",
                float(rings[k] / sigma),
                f"the ring at {edges[k]:.0f}–{edges[k + 1]:.0f}″ is"
                f" {rings[k] / sigma:.1f} σ of the sky",
            )
        )
    # A ring at or under the sky is fainter than the error of its median.
    noise = np.sqrt(np.pi / 2) * sigma / np.sqrt(np.maximum(counts, 1))
    mu = _sb(np.where(rings > 0, rings, noise), f.pixel_arcsec)
    ring = np.flatnonzero(np.isfinite(rings))
    inner, outer = ring[:-1], ring[1:]
    drops = np.flatnonzero(
        (rings[inner] > 0)
        & (mu[inner] < DROP_FROM)
        & ((mu[outer] - mu[inner] > DROP_MAG) | (rings[outer] <= 0))
    )
    if drops.size:
        k, n = int(inner[drops[0]]), int(outer[drops[0]])
        under = "" if rings[n] > 0 else "under "
        out.append(
            Flag(
                "over-subtraction",
                float(mu[n] - mu[k]),
                f"r falls from {mu[k]:.1f} to {under}{mu[n]:.1f} mag/arcsec²"
                f" at {edges[n]:.0f}″",
            )
        )
    return out


def check(
    mosaic: Mapping[str, Path],
    meta: dict,
    field: Mapping,
    atlas: Atlas | None,
    z: float,
) -> list[dict]:
    """The flags of a map, as dicts of `Flag`."""
    flags = []
    if field["missing"]:
        missing = field["missing"]
        flags.append(Flag("missing-brick", len(missing), ", ".join(missing)))
    if field["region"] == "mixed":
        flags.append(Flag("mixed", 1.0, "north and south bricks"))
    f = _read(mosaic, meta, field["centre"])
    reach = float(meta["half_arcsec"][0])
    flags += holes(f, reach)
    flags += seam(f, reach / images.MAP_EDGE)
    flags += over_subtraction(f, reach, float(field["r26_arcsec"]))
    rest = float(meta["rest_gr"])
    if not COLOUR_BOUNDS[0] <= rest <= COLOUR_BOUNDS[1]:
        flags.append(Flag("colour", rest, f"rest g - r {rest:.2f}"))
    # SGA-2020 writes −1 where it measured no magnitude.
    if atlas is not None and atlas.g > 0 and atlas.r > 0:
        v = atlas.g + appearance.V_G[0] + appearance.V_G[1] * (atlas.g - atlas.r)
        deficit = float(meta["v_mag"] - v)
        if deficit > DEFICIT_MAG:
            flags.append(
                Flag(
                    "flux-deficit", deficit, f"V {meta['v_mag']:.2f}, SGA-2020 {v:.2f}"
                )
            )
        own = float(appearance.rest_colour(np.array(atlas.g - atlas.r), z))
        if np.isfinite(own) and abs(rest - own) > COLOUR_OFF:
            flags.append(
                Flag("colour", rest - own, f"rest g - r {rest:.2f}, SGA-2020 {own:.2f}")
            )
    return [asdict(flag) for flag in flags]
