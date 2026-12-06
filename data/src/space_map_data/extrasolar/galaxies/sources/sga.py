"""The g, r and light moments of the Siena Galaxy Atlas 2020 (SGA-2020) as a
galaxy source.

The SGA measures the galaxies of the DESI Legacy Imaging Surveys DR9 with an
isophotal diameter of about 25″ or more, on mosaics that hold the whole
galaxy (Moustakas et al. 2023, ApJS 269, 3). The survey catalogues measure
one Tractor or SDSS source, and in a large galaxy that source is a part of
it: SDSS shreds most galaxies brighter than r ≈ 14 (Moustakas et al. 2023,
Sect. 1). M 51's DESI row is a source of r 19.0, and NGC 4565's HECATE g and r
are about 3 mag short of the galaxy.

A row gives the g and r within the outermost r-band isophote that its
surface-brightness profile reaches: `G_MAG_SB26` and `R_MAG_SB26`, else those
of SB25.5 and so on to SB22 (Moustakas et al. 2023, Table 2). Within SB22 the
median g − r is 0.04–0.05 redder than within SB26. A band whose error
puts it under `desi.MIN_SNR` gives no magnitude. The magnitudes are AB and keep
the Milky Way's dust (Sect. 1), as HECATE's and DESI's do.

A row adds no g and r where the atlas marks its photometry as unreliable: its
ellipse fit failed, was not run or was rejected (ELLIPSEBIT FAILED, NOTFIT,
REJECTED), a bright star covers its centre (MASKBITS BRIGHT), more than
MAX_MASKED of its Tractor profile is masked in g or r (FRACMASKED), or its
centre is saturated or masked in g or r (MASKBITS SATUR, ALLMASK) and its D26
is under NUCLEUS_D26. Against the Tractor model of the same row, 23–74% of the
g − r of these rows are off by more than 0.2 mag, and 0.4% of the others. A
saturated centre of a larger galaxy is its nucleus, and its g − r stays good.

A row also gives the axis ratio and position angle (east of north) of the
second moments of the galaxy's light (`BA`, `PA`): pixels under 27 r
mag/arcsec², the other sources of the field subtracted (Moustakas et al.
2023, Sect. 3.2.2). The atlas measured them where SMA_MOMENT > 0, also where
the profile does not reach SB26 (NGC 4565). Elsewhere `BA` and `PA` are
HyperLEDA's and are not read. A bright star on the centre or a mask over
MAX_MASKED doubles their spread against HyperLEDA, so these rows give no
moments. Against the outer discs of Salo et al. 2015 at 3.6 µm, the moments
are nearer than HyperLEDA's values: at b/a under 0.5, |ΔPA| median 1.2°
against 1.7°, |Δ(b/a)| 0.030 against 0.038 (434 galaxies).

A row claims the PGC number of the galaxy (column PGC, −1 for none), which
HECATE and Cosmicflows-4 claim too. So it adds its values to a galaxy that a
catalogue placed, and it never makes one. A row whose PGC number neither those
catalogues nor SIMBAD give can reach no object. A row is misplaced, and adds
nothing, when another catalogue and SIMBAD put its PGC number far from it
(`places.Places.misplaced`). The rows go to the engine largest D26 first, so
of the rows that reach one object, the largest adds its values.

Licence: none stated, made in the United States and Canada. The values read
are its measures of the Legacy Surveys images (CC BY 4.0). Its HyperLEDA
values (non-commercial) are not read.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, PGC, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.desi import MIN_SNR
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.sources.surveys import FitsTable
from space_map_data.extrasolar.galaxies.tree import Parents
from space_map_data.extrasolar.tables import CROSS_ID, REDSHIFT_TABLE, SGA_2020
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxy-structure" / "sga-2020" / "SGA-2020.fits"
NAME = "SGA-2020"
SOURCE = Source(
    name=SGA_2020,
    catalogue="sga-2020",
    release="sga_id",
    home=REDSHIFT_TABLE,
    permanent=False,
    labels=True,
)
# The r-band isophotes of the cumulative magnitudes, outermost first.
LEVELS = ("26", "25.5", "25", "24.5", "24", "23.5", "23", "22.5", "22")
# The largest magnitude error at MIN_SNR.
MAX_ERROR = 2.5 / np.log(10) / MIN_SNR
# ELLIPSEBIT FAILED, NOTFIT and REJECTED.
FAILED_FIT = 1 << 3 | 1 << 4 | 1 << 5
# MASKBITS of the Legacy Surveys DR9.
BRIGHT = 1 << 1
SATURATED = 1 << 2 | 1 << 3 | 1 << 5 | 1 << 6
MAX_MASKED = 0.3
# arcmin; 2% of the saturated centres from here are off, 14–64% below.
NUCLEUS_D26 = 4.0


class Atlas(NamedTuple):
    """The rows of one SGA release that give g and r or light moments, NaN
    where a row gives one and not the other, and the count of the other rows
    by the reason that they give none."""

    sga_id: np.ndarray
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    # arcmin
    d26: np.ndarray
    g: np.ndarray
    r: np.ndarray
    axis_ratio: np.ndarray
    # deg east of north
    position_angle: np.ndarray
    left_out: dict[str, int]


def read_2020(path: Path) -> Atlas:
    """The rows of SGA-2020 with g and r or light moments."""
    ellipse, tractor = FitsTable.open(path, "ELLIPSE"), FitsTable.open(path, "TRACTOR")
    every = slice(None)
    d26 = ellipse.read("D26", every).astype(float)
    mask = tractor.read("MASKBITS", every).astype(np.int64)
    masked = np.fmax(
        tractor.read("FRACMASKED_G", every), tractor.read("FRACMASKED_R", every)
    )
    g = np.full(len(ellipse), np.nan)
    r = np.full(len(ellipse), np.nan)
    for level in LEVELS:
        band_g, band_r = (_magnitude(ellipse, f"{band}_MAG_SB{level}") for band in "GR")
        take = np.isnan(g) & np.isfinite(band_g) & np.isfinite(band_r)
        g[take], r[take] = band_g[take], band_r[take]
    covered = {
        "bright star on the centre": (mask & BRIGHT) != 0,
        f"masked over {MAX_MASKED:.0%}": masked > MAX_MASKED,
    }
    reasons = {
        "failed ellipse fit": (ellipse.read("ELLIPSEBIT", every) & FAILED_FIT) != 0,
        **covered,
        f"saturated centre under {NUCLEUS_D26:g}′": (
            ((mask & SATURATED) != 0) & (d26 < NUCLEUS_D26)
        ),
        "no g or r": np.isnan(g),
    }
    moments = ellipse.read("SMA_MOMENT", every) > 0
    for hit in covered.values():
        moments &= ~hit
    photometry = np.ones(len(ellipse), bool)
    left_out = {}
    for reason, hit in reasons.items():
        left_out[reason] = int((hit & photometry & ~moments).sum())
        photometry &= ~hit
    at = np.flatnonzero(photometry | moments)
    return Atlas(
        ellipse.read("SGA_ID", at),
        ellipse.read("PGC", at),
        ellipse.read("RA", at),
        ellipse.read("DEC", at),
        d26[at],
        np.where(photometry, g, np.nan)[at],
        np.where(photometry, r, np.nan)[at],
        np.where(moments, ellipse.read("BA", every), np.nan)[at],
        np.where(moments, ellipse.read("PA", every), np.nan)[at],
        left_out,
    )


def _magnitude(table: FitsTable, column: str) -> np.ndarray:
    """A cumulative magnitude, NaN where not measured (−1) or under MIN_SNR."""
    every = slice(None)
    mag = table.read(column, every).astype(float)
    error = table.read(f"{column}_ERR", every)
    return np.where((mag > 0) & (error > 0) & (error <= MAX_ERROR), mag, np.nan)


@dataclass
class Sga:
    """The g and r of the galaxies of the atlas."""

    path: Path = PATH
    source: Source = SOURCE
    read: Callable[[Path], Atlas] = read_2020
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        atlas = self.read(self.path)
        rows_in = len(atlas.pgc) + sum(atlas.left_out.values())
        counts = dict(atlas.left_out)
        has_pgc = atlas.pgc > 0
        held = np.isin(atlas.pgc, self.places.numbers()) | np.isin(
            atlas.pgc, idents.pgc
        )
        counts["no PGC number"] = int((~has_pgc).sum())
        counts["a PGC number that no catalogue nor SIMBAD gives"] = int(
            (has_pgc & ~held).sum()
        )
        at = np.flatnonzero(has_pgc & held)
        radius = 30 * atlas.d26[at]
        wrong = self.places.misplaced(
            NAME, atlas.pgc[at], atlas.ra[at], atlas.dec[at], radius, idents
        )
        counts["misplaced"] = int(wrong.sum())
        at = at[~wrong]
        at = at[np.argsort(-atlas.d26[at], kind="stable")]
        logger.info(
            "%s: of %d rows, %d give g and r and %d light moments; the others add"
            " nothing: %s",
            NAME,
            rows_in,
            np.isfinite(atlas.g[at]).sum(),
            np.isfinite(atlas.axis_ratio[at]).sum(),
            ", ".join(f"{n} {reason}" for reason, n in counts.items()),
        )
        claims = pa.StructArray.from_arrays(
            [
                pa.array(np.full(at.size, PGC[0])),
                pa.array(np.full(at.size, PGC[1])),
                pa.array(atlas.pgc[at].astype(str)),
            ],
            fields=list(CROSS_ID),
        )
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": pa.array(atlas.sga_id[at].astype(str)),
                    "mint": np.zeros(at.size, bool),
                    "match_ra": atlas.ra[at],
                    "match_dec": atlas.dec[at],
                    "claims": pa.ListArray.from_arrays(
                        pa.array(np.arange(at.size + 1, dtype=np.int32)), claims
                    ),
                    "g_mag": atlas.g[at],
                    "r_mag": atlas.r[at],
                    "moment_axis_ratio": atlas.axis_ratio[at],
                    "moment_position_angle": atlas.position_angle[at],
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []
