"""The galaxies of the SDSS DR17 spectroscopic catalogue as a galaxy source.

`specObj-dr17.fits` lists the 5.8 M optical spectra of SDSS-I to IV (SDSS,
BOSS, eBOSS, SEGUE). Each row gives the SPECOBJID, the plug position (the
target's position), the redshift with its error, the class (GALAXY, QSO,
STAR) and the warning bits. A row is kept when its class is GALAXY, it has
no warning (ZWARNING = 0), its fit is valid (the data model gives an invalid
fit a negative Z_ERR), it is the best spectrum of its object (SPECPRIMARY)
and its cz is `surveys.MIN_VELOCITY` or more, so no blueshift.

A row matches by its centre and its redshift, as a DESI row does. The
SPECOBJID is the row's cross id. The row is named from its position in the
form of SDSS's names (`SDSS JHHMMSS.ss+DDMMSS.s`, truncated).

`stars` gives the spectra of class STAR with no warning, for the star rule
of `rows.finish`.

Licence: public domain.
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
from scipy.spatial import KDTree

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.desi import MATCH_ERROR, MATCHER
from space_map_data.extrasolar.galaxies.sources.surveys import (
    MIN_VELOCITY,
    SCRATCH_DIR,
    STEP,
    TWIN_RADIUS,
    FitsTable,
    Layout,
    Survey,
    too_slow,
)
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents
from space_map_data.extrasolar.match import GALAXY_KIND, Z_TOLERANCE
from space_map_data.extrasolar.tables import REDSHIFT_TABLE, SDSS_DR17
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "sdss-dr17" / "specObj-dr17.fits"
NAME = "SDSS DR17"
SOURCE = Source(
    name=SDSS_DR17,
    catalogue="sdss",
    release="specobjid",
    home=REDSHIFT_TABLE,
    matcher=MATCHER,
    kind=GALAXY_KIND,
)
# The position, the redshift and the rank of a twin.
LAYOUT = Layout("PLUG_RA", "PLUG_DEC", "Z", "SN_MEDIAN_ALL")
GALAXY = b"GALAXY"
STAR = b"STAR"
SPECTROSCOPIC = "SPEC"


class Spectra(NamedTuple):
    """Spectra: their centres in deg and redshifts."""

    ra: np.ndarray
    dec: np.ndarray
    z: np.ndarray

    def share_velocity(self, staged: pa.Table) -> np.ndarray:
        """Whether each staged row is slower than MIN_VELOCITY (|cz|) and a
        spectrum within TWIN_RADIUS has its velocity within Z_TOLERANCE."""
        ra, dec = floats(staged, "match_ra"), floats(staged, "match_dec")
        velocity = C * floats(staged, "match_z")
        found = np.zeros(ra.size, bool)
        slow = np.flatnonzero(np.abs(velocity) < MIN_VELOCITY)
        if not self.z.size or not slow.size:
            return found
        chord = 2 * np.sin(np.radians(TWIN_RADIUS / 3600) / 2)
        near = KDTree(unit_vectors(self.ra, self.dec)).query_ball_point(
            unit_vectors(ra[slow], dec[slow]), chord
        )
        found[slow] = [
            bool(np.any(np.abs(C * self.z[at] - v) <= Z_TOLERANCE))
            for at, v in zip(near, velocity[slow].tolist())
        ]
        return found


def no_spectra() -> Spectra:
    return Spectra(np.zeros(0), np.zeros(0), np.zeros(0))


def specobjids(texts: np.ndarray) -> np.ndarray:
    """SPECOBJIDs from their decimal text."""
    return np.char.strip(texts).astype(np.uint64)


def names(ra: np.ndarray, dec: np.ndarray) -> list[str]:
    """SDSS's designation of each position: hours to 0.01 s and degrees to
    0.1″, truncated."""
    seconds = np.floor(np.mod(ra, 360) / 15 * 360_000).astype(np.int64)
    arcsec = np.floor(np.abs(dec) * 36_000).astype(np.int64)
    return [
        f"SDSS J{s // 360_000:02d}{s // 6_000 % 60:02d}{s % 6_000 // 100:02d}"
        f".{s % 100:02d}{'-' if d < 0 else '+'}{a // 36_000:02d}"
        f"{a // 600 % 60:02d}{a % 600 // 10:02d}.{a % 10}"
        for s, a, d in zip(seconds.tolist(), arcsec.tolist(), dec.tolist())
    ]


@dataclass
class Selection:
    """The rows that SDSS DR17 gives as good galaxy redshifts, and the count
    of each reason a row is left out."""

    counts: Counter = field(default_factory=Counter)

    def __call__(self, table: FitsTable, at: slice) -> np.ndarray:
        galaxy = table.read("CLASS", at) == GALAXY
        z = table.read("Z", at)
        good = (table.read("ZWARNING", at) == 0) & np.isfinite(z)
        good &= table.read("Z_ERR", at) >= 0
        primary = table.read("SPECPRIMARY", at) == 1
        slow = too_slow(z)
        self.counts["rows"] += galaxy.size
        self.counts["not a galaxy"] += int((good & primary & ~galaxy).sum())
        self.counts["flagged"] += int((galaxy & ~good).sum())
        self.counts["repeat"] += int((galaxy & good & ~primary).sum())
        self.counts["too slow"] += int((galaxy & good & primary & slow).sum())
        return galaxy & good & primary & ~slow

    def log(self) -> None:
        logger.info(
            "%s: of %d spectra, left out: %d good primary spectra that are not"
            " galaxies, %d galaxies with a warning or an invalid fit, %d repeat"
            " galaxy spectra,"
            " %d galaxies under %g km/s",
            NAME,
            self.counts["rows"],
            self.counts["not a galaxy"],
            self.counts["flagged"],
            self.counts["repeat"],
            self.counts["too slow"],
            MIN_VELOCITY,
        )


@dataclass
class Sdss:
    """The galaxies of the catalogue."""

    path: Path = PATH
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    # Only these sky regions, for a scratch ingest; None for all.
    regions: frozenset[int] | None = None
    scratch: Path = SCRATCH_DIR
    _survey: Survey | None = field(default=None, repr=False)
    _stars: Spectra | None = field(default=None, repr=False)

    @property
    def survey(self) -> Survey:
        if self._survey is None:
            self._survey = Survey(
                NAME, self.path, Selection(), LAYOUT, self.regions, self.scratch
            )
        return self._survey

    def stars(self) -> Spectra:
        """The spectra of class STAR with no warning."""
        if self._stars is None:
            table = self.survey.table
            found: list[list[np.ndarray]] = [[], [], []]
            for start in range(0, len(table), STEP):
                at = slice(start, min(start + STEP, len(table)))
                star = (table.read("CLASS", at) == STAR) & (
                    table.read("ZWARNING", at) == 0
                )
                for values, column in zip(found, (LAYOUT.ra, LAYOUT.dec, "Z")):
                    values.append(table.read(column, at)[star].astype(float))
            self._stars = Spectra(
                *(np.concatenate([np.zeros(0), *values]) for values in found)
            )
            logger.info("%s: %d spectra of stars", NAME, self._stars.z.size)
        return self._stars

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def staged(self, at: np.ndarray) -> pa.Table:
        """The pass rows of the file rows `at`."""
        table = self.survey.table
        ra, dec = table.read(LAYOUT.ra, at), table.read(LAYOUT.dec, at)
        z = table.read("Z", at).astype(float)
        count = at.size
        return rows.staged(
            self.source,
            {
                "catalogue_id": specobjids(table.read("SPECOBJID", at)).astype(str),
                "mint": np.ones(count, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(count, MATCH_ERROR),
                "match_z": z,
                "name": names(ra, dec),
                "class": [rows.GALAXY_CLASS] * count,
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_error": table.read("Z_ERR", at),
                "z_frame": [HELIOCENTRIC] * count,
                "z_technique": [SPECTROSCOPIC] * count,
            },
            None,
            None,
        )

    def batches(self, idents: Idents) -> RegionBatches:
        """The rows by sky region, read when the pass iterates them."""
        return self.survey.index.batches(self.staged)

    def parents(self) -> list[Parents]:
        return []
