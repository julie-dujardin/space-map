"""The galaxies of DESI Data Release 1 as a galaxy source.

`zall-pix-iron.fits` lists the 28.4 M redshift fits of DR1, one for each
target in each survey and programme. Each row gives the TARGETID, the target
position, Redrock's redshift with its error, spectral type, warning bits and
Δχ² to the next best fit, the target classes, and the Legacy Surveys DR9
photometry of the target: g, r, z and W1 fluxes and the Tractor shape.

A row is kept when Redrock calls it a galaxy, it has no warning (ZWARN = 0),
it is the catalogue's best spectrum of its target (ZCAT_PRIMARY), it is a
target and no sky fibre, and its Δχ² passes the floor of one of its target
classes: 40 for the bright galaxy survey and 15 for luminous red galaxies
under z = 1.5 (DESI Collaboration 2024, AJ 168, 58, Sect. 4.2, which the DR1
paper cites for the criteria of each class). The emission-line galaxies' own criterion
needs the [O II] flux, which this file lacks; they and the other classes
take OTHER_FLOOR. A galaxy with a cz under `surveys.MIN_VELOCITY`, also a
blueshifted one, is left out: such rows are mostly stars. Under STAR_RANGE,
Redrock chooses between a star and a galaxy template, so a row stays only
when its Tractor profile has an extent. Of two rows of one galaxy under two
TARGETIDs, the one with the larger Δχ² stays (`surveys.twins`).

A row matches by its centre and its redshift (MATCHER). Inside the ellipse
of a galaxy at its redshift, it is a part. A row above the redshift that a
galaxy's measured distance allows is another galaxy behind it, also when
its TARGETID was the galaxy's before (`GalaxyMatcher.limited`). The
TARGETID is the row's cross id, and DESI's own name (`DESI J…`) names it.

The fluxes are AB nanomaggies. A band with a signal-to-noise ratio under
MIN_SNR gives no magnitude. The W1 is the Tractor model's flux in unWISE, a
total, so it is not partial. W1 is in Vega mag (AB − W1_AB_VEGA), g and r in
AB, as HECATE's. The shape is the Tractor profile's half-light radius and
ellipticity: the diameter is twice the half-light radius, as LVDB's.

Licence: CC BY 4.0.
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows, surveys
from space_map_data.extrasolar.galaxies.sources.surveys import (
    MIN_VELOCITY,
    SCRATCH_DIR,
    FitsTable,
    Layout,
    Survey,
    too_slow,
)
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents
from space_map_data.extrasolar.match import GALAXY_KIND, GalaxyMatcher
from space_map_data.extrasolar.tables import DESI_DR1, REDSHIFT_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "desi-dr1" / "zall-pix-iron.fits"
NAME = "DESI DR1"
# arcsec. The position error of a survey row's centre. DESI and SDSS spectra
# at one redshift: 16,909 pairs within 0.5″, 271 at 0.5–1″, 79 at 1–1.5″;
# past 1.5″ they follow the density of neighbours. So 3σ of two survey rows
# (2.1″) keeps about 330 pairs of neighbours apart that 4.2″ would join, in
# the four regions of the dry run. Moved 1°: 1 chance pair of 17,617.
MATCH_ERROR = 0.5
# km/s. Of the spectra inside a catalogue galaxy's ellipse, 182 sit 300–500
# km/s from its redshift against 9 with the rows moved 1°; past 500 km/s
# they are fewer than with the rows moved.
PART_TOLERANCE = 500.0
MATCHER = GalaxyMatcher(
    n_sigma=3.0,
    min_error=MATCH_ERROR,
    reach=rows.MATCH_ERROR,
    blind_error=rows.BLIND_ERROR,
    find_parts=True,
    twin_radius=surveys.TWIN_RADIUS,
    part_z_tolerance=PART_TOLERANCE,
    limited=True,
)
SOURCE = Source(
    name=DESI_DR1,
    catalogue="desi",
    release="targetid",
    home=REDSHIFT_TABLE,
    matcher=MATCHER,
    kind=GALAXY_KIND,
)
# The position, the redshift and the rank of a twin.
LAYOUT = Layout("TARGET_RA", "TARGET_DEC", "Z", "DELTACHI2")
# The bits of the target classes, the same in the main survey's DESI_TARGET
# and in SV1–SV3.
TARGETS = ("DESI_TARGET", "SV1_DESI_TARGET", "SV2_DESI_TARGET", "SV3_DESI_TARGET")
LRG = 1 << 0
BGS = 1 << 60
# The Δχ² floor of a good redshift of each class; the LRG floor holds under
# LRG_MAX_Z. Against SDSS spectra within 1″, emission-line galaxies of no
# other class differ by over 1,000 km/s in 25% at Δχ² 25–40 (n 20), 5% at
# 40–60 (n 40) and 1.4% above 100: the bright galaxies' floor fits them.
FLOORS = {BGS: 40.0, LRG: 15.0}
LRG_MAX_Z = 1.5
OTHER_FLOOR = 40.0
# Redrock fits its star templates to |z| under this: the good STAR fits of
# DR1 span cz -588 to 588 km/s, and 20,689 are over MIN_VELOCITY.
STAR_RANGE = 0.002
GALAXY = b"GALAXY"
TARGET = b"TGT"
SPECTROSCOPIC = "SPEC"
# The magnitude of 1 nanomaggy in AB, and W1 in AB minus W1 in Vega.
ZERO_POINT = 22.5
W1_AB_VEGA = 2.699
MIN_SNR = 3.0
# Tractor profiles with no extent.
POINT_PROFILES = (b"PSF", b"DUP")


@dataclass
class Selection:
    """The rows that DESI DR1 gives as good galaxy redshifts, and the count
    of each reason a row is left out."""

    counts: Counter = field(default_factory=Counter)

    def __call__(self, table: FitsTable, at: slice) -> np.ndarray:
        galaxy = table.read("SPECTYPE", at) == GALAXY
        good = (table.read("ZWARN", at) == 0) & table.read("ZCAT_PRIMARY", at)
        z = table.read("Z", at)
        good &= (table.read("OBJTYPE", at) == TARGET) & np.isfinite(z)
        slow = too_slow(z)
        classes = np.zeros(galaxy.size, np.int64)
        for name in TARGETS:
            classes |= table.read(name, at)
        floor = np.full(galaxy.size, OTHER_FLOOR)
        lrg = (classes & LRG).astype(bool) & (z < LRG_MAX_Z)
        for bit, value in FLOORS.items():
            given = lrg if bit == LRG else (classes & bit).astype(bool)
            floor = np.where(given, np.fmin(floor, value), floor)
        sure = table.read("DELTACHI2", at) > floor
        kept = galaxy & good & sure & ~slow
        near = at.start + np.flatnonzero(kept & (z < STAR_RANGE))
        point = ~extended(table.read("MORPHTYPE", near), table.read("SHAPE_R", near))
        kept[near[point] - at.start] = False
        self.counts["rows"] += galaxy.size
        self.counts["not a galaxy"] += int((good & ~galaxy).sum())
        self.counts["flagged or repeat"] += int((galaxy & ~good).sum())
        self.counts["under the Δχ² floor"] += int((galaxy & good & ~sure).sum())
        self.counts["too slow"] += int((galaxy & good & sure & slow).sum())
        self.counts["point in the star range"] += int(point.sum())
        return kept

    def log(self) -> None:
        logger.info(
            "%s: of %d rows, left out: %d good fits that are not galaxies,"
            " %d galaxies with a warning, a repeat spectrum or no target,"
            " %d galaxies under the Δχ² floor of their classes, %d under %g km/s,"
            " %d under z = %g with no extent",
            NAME,
            self.counts["rows"],
            self.counts["not a galaxy"],
            self.counts["flagged or repeat"],
            self.counts["under the Δχ² floor"],
            self.counts["too slow"],
            MIN_VELOCITY,
            self.counts["point in the star range"],
            STAR_RANGE,
        )


def magnitude(flux: np.ndarray, ivar: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """AB mag and its error of fluxes in nanomaggies, NaN under MIN_SNR."""
    with np.errstate(divide="ignore", invalid="ignore"):
        sigma = 1 / np.sqrt(ivar)
        detected = (ivar > 0) & (flux >= MIN_SNR * sigma)
        mag = np.where(detected, ZERO_POINT - 2.5 * np.log10(flux), np.nan)
        error = np.where(detected, 2.5 / np.log(10) * sigma / flux, np.nan)
    return mag, error


def extended(profile: np.ndarray, radius: np.ndarray) -> np.ndarray:
    """Whether each Tractor profile has an extent. A target with no Legacy
    Surveys photometry has no profile and a radius of 0."""
    return ~np.isin(profile, POINT_PROFILES) & (radius > 0)


def shape(
    radius: np.ndarray, e1: np.ndarray, e2: np.ndarray, profile: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The diameter in arcmin, b/a and the position angle east of north in
    deg of Tractor shapes; NaN for a point, and no angle for a round shape
    (REX)."""
    wide = extended(profile, radius)
    e = np.hypot(e1, e2)
    diameter = np.where(wide, 2 * radius / 60, np.nan)
    axis_ratio = np.where(wide, (1 - e) / (1 + e), np.nan)
    angle = np.where(wide & (e > 0), np.degrees(np.arctan2(e2, e1) / 2) % 180, np.nan)
    return diameter, axis_ratio, angle


@dataclass
class Desi:
    """The galaxies of the catalogue."""

    path: Path = PATH
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    # Only these sky regions, for a scratch ingest; None for all.
    regions: frozenset[int] | None = None
    scratch: Path = SCRATCH_DIR
    _survey: Survey | None = field(default=None, repr=False)

    @property
    def survey(self) -> Survey:
        if self._survey is None:
            self._survey = Survey(
                NAME, self.path, Selection(), LAYOUT, self.regions, self.scratch
            )
        return self._survey

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def staged(self, at: np.ndarray) -> pa.Table:
        """The pass rows of the file rows `at`."""
        table = self.survey.table
        c = {
            name: table.read(name, at)
            for name in (
                "TARGETID",
                LAYOUT.ra,
                LAYOUT.dec,
                "Z",
                "ZERR",
                "SHAPE_R",
                "SHAPE_E1",
                "SHAPE_E2",
                "MORPHTYPE",
                "DESINAME",
            )
        }
        g, _ = magnitude(table.read("FLUX_G", at), table.read("FLUX_IVAR_G", at))
        r, _ = magnitude(table.read("FLUX_R", at), table.read("FLUX_IVAR_R", at))
        w1, w1_error = magnitude(
            table.read("FLUX_W1", at), table.read("FLUX_IVAR_W1", at)
        )
        w1 = w1 - W1_AB_VEGA
        diameter, axis_ratio, angle = shape(
            c["SHAPE_R"], c["SHAPE_E1"], c["SHAPE_E2"], c["MORPHTYPE"]
        )
        count = at.size
        z = c["Z"].astype(float)
        ra, dec = c[LAYOUT.ra], c[LAYOUT.dec]
        return rows.staged(
            self.source,
            {
                "catalogue_id": c["TARGETID"].astype(str),
                "mint": np.ones(count, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(count, MATCH_ERROR),
                # The semi-major axis in arcsec.
                "match_size": 30 * diameter,
                "match_z": z,
                "match_axis_ratio": axis_ratio,
                "match_position_angle": angle,
                "name": np.char.decode(c["DESINAME"], "ascii"),
                "class": [rows.GALAXY_CLASS] * count,
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_error": c["ZERR"],
                "z_frame": [HELIOCENTRIC] * count,
                "z_technique": [SPECTROSCOPIC] * count,
                "w1_mag": w1,
                "w1_mag_error": w1_error,
                "w1_partial": pa.array(np.zeros(count, bool), mask=np.isnan(w1)),
                "g_mag": g,
                "r_mag": r,
                **rows.diameter(diameter, rows.HALF_LIGHT),
                "axis_ratio": axis_ratio,
                "position_angle": angle,
            },
            None,
            None,
        )

    def batches(self, idents: Idents) -> RegionBatches:
        """The rows by sky region, read when the pass iterates them."""
        return self.survey.index.batches(self.staged)

    def parents(self) -> list[Parents]:
        return []
