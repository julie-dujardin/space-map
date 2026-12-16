"""The Heraklion Extragalactic Catalogue (HECATE) as a galaxy source.

HECATE (Kovlakas et al. 2021) lists the 204,733 galaxies of HyperLEDA with a
Virgo-infall velocity under 14,000 km/s. Each row gives the PGC number, the
position, the heliocentric velocity, the D25 ellipse (semi-axes in arcmin,
position angle), the numerical Hubble type, the inclination, and the WISE
W1, 2MASS Ks, total B and SDSS g and r magnitudes. Each galaxy claims its PGC
number. Its distance is left out: the measured ones come from NED-D, which
NED-LVS gives, and the others from the velocity.

The exception is a galaxy of the Extended Virgo Cluster Catalog with no NED-D
distance, the distance method `Zv`: the mean distance of the cluster's
members with a measured distance, at the galaxy's velocity, with their
scatter as the error (Kovlakas et al. 2021, Sect. 3.2.1). That is a
`membership` distance. A member's velocity is its motion in the cluster: the
flow model puts the 617 such galaxies from 0.1 to 40 Mpc, and 58 nowhere.

A galaxy with a Gaia star within 1″ of its centre still mints: the catalogue
calls it a galaxy, and the star stays a star.

A row far from where Cosmicflows-4 and SIMBAD put its PGC number mints
nothing (`places`): HECATE puts IC 2028 (PGC 14299) 72° away.

A row slower than `surveys.MIN_VELOCITY` (|cz|) whose velocity is that of
an SDSS DR17 star spectrum within `surveys.TWIN_RADIUS` loses its redshift
(`rows.finish`). Of the 989 such rows, most are foreground stars or galaxies
behind a star, whose redshift is the star's. SDSS also classes some Virgo
dwarfs as stars. The 214 rows that SIMBAD types as galaxies mint without the
redshift, and match within TWIN_RADIUS; the others mint nothing.

HECATE cites no source of a velocity. A velocity is SDSS's when another
DR17 spectrum (`sdss.Dr17.others`) or a redshift that NED-LVS cites from an
SDSS release (`cited`) gives it on the row's centre. It then gives way to
the DR17 galaxy spectrum there when the two differ (`sdss.Dr17`), as
NED-LVS's does, after the star rule: 69 of the 133 rows whose velocity
differs from that spectrum's. Many of the 69 are a repeat spectrum of a
failed fit (σ = 850 km/s). With no twins, a row keeps its velocity when
another row within `sdss.SUPERSEDE_RADIUS` has the spectrum's.

A row whose ellipse flag is 2 has no minor axis and no position angle (the
catalogue sets them to the major axis and 0), so it gives neither.

A row's match error is its astrometric precision, 10^flag arcsec, and at
least `rows.MATCH_ERROR`. The precision of 607 rows is 100″ or worse. A row
with an error over `rows.BLIND_ERROR` matches only a galaxy with a redshift
that agrees.

The activity class of the nucleus (`CLASS_SP`) is the emission-line class
of Stampoulis et al. 2019 (MNRAS 485, 1085): `ACTIVITY_CLASSES` gives a
Seyfert and a LINER their `activity_class`. A star-forming or composite
nucleus is no active one, so it gives none.

The W1 is WISE forced photometry. It misses part of the light of a galaxy
that it treats as a point source, or whose semi-major axis is PARTIAL_W1
or more, so such a W1 is `w1_partial`. The median 2MASS Ks − W1 is 0.32 to
0.41 below 1′ and −1.4 to −3.2 above it.

Licence: CC BY 4.0. It is built on HyperLEDA, whose data are for
non-commercial use.
"""

import gzip
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, PGC, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.lvg import HUBBLE_TYPES
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.galaxies.sources.sdss import (
    Dr17,
    Limits,
    Spectra,
    no_dr17,
    no_spectra,
)
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents
from space_map_data.extrasolar.match import GALAXY_KIND
from space_map_data.extrasolar.tables import CROSS_ID, HECATE, REDSHIFT_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "hecate"
NAME = "HECATE"
SOURCE = Source(
    name=HECATE,
    catalogue="hecate",
    release="pgc",
    home=REDSHIFT_TABLE,
    matcher=rows.MATCHER,
    kind=GALAXY_KIND,
)
# The bytes (1-based, inclusive) of the numbers that the reader takes.
NUMBERS = {
    "ra": (177, 186),
    "dec": (188, 197),
    "astrometry": (199, 200),
    "major": (202, 208),
    "minor": (210, 216),
    "position_angle": (218, 222),
    "shape_flag": (228, 228),
    "hubble_type": (230, 233),
    "inclination": (239, 243),
    "velocity": (245, 251),
    "velocity_error": (253, 260),
    "distance": (286, 293),
    "distance_error": (295, 302),
    "b": (350, 355),
    "b_error": (377, 381),
    "w1": (459, 467),
    "w1_error": (499, 507),
    "point_source": (543, 543),
    "ks": (559, 564),
    "ks_error": (578, 582),
    "g": (593, 598),
    "r": (600, 605),
    "activity": (793, 794),
}
# The `activity_class` of each CLASS_SP: 1 Seyfert, 2 LINER.
ACTIVITY_CLASSES = {1: "seyfert", 2: "liner"}
# The bytes of the distance method, and the method of a Virgo cluster member
# with no NED-D distance.
METHOD = (340, 341)
VIRGO_MEMBER = "Zv"
# The ellipse flag of a row with no minor axis and no position angle.
CIRCULAR = 2
# arcmin, the D25 semi-major axis from which the W1 is partial.
PARTIAL_W1 = 1.0


def _number(text: str) -> float:
    text = text.strip()
    return float(text) if text else np.nan


def _lines(directory: Path) -> list[str]:
    with gzip.open(directory / "hecate.dat.gz", "rt", encoding="ascii") as f:
        return [line for line in f.read().split("\n") if line.strip()]


def positions(directory: Path = DIRECTORY) -> Positions:
    found = _lines(directory)
    return Positions(
        NAME,
        np.array([int(line[0:7]) for line in found], np.int64),
        *(
            np.array([float(line[start - 1 : end]) for line in found])
            for start, end in (NUMBERS["ra"], NUMBERS["dec"])
        ),
    )


@dataclass
class Hecate:
    """The galaxies of the catalogue."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)
    dr17: Callable[[], Dr17] = no_dr17
    # The limits that the other catalogues give, which `prepare` sets.
    limits: Limits = field(default_factory=Limits)
    # The redshifts that NED-LVS cites from an SDSS release.
    cited: Callable[[], Spectra] = no_spectra
    _pgc: list[int] = field(default_factory=list)
    _names: list[list[str]] = field(default_factory=list)
    _numbers: dict[str, np.ndarray] = field(default_factory=dict)
    _virgo: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))

    def _read(self) -> dict[str, np.ndarray]:
        if not self._numbers:
            found = _lines(self.directory)
            self._pgc = [int(line[0:7]) for line in found]
            self._virgo = np.array(
                [
                    line[METHOD[0] - 1 : METHOD[1]].strip() == VIRGO_MEMBER
                    for line in found
                ]
            )
            self._names = [
                [
                    f"PGC {pgc}",
                    *(n for n in (line[8:38].strip(), line[39:69].strip()) if n),
                ]
                for pgc, line in zip(self._pgc, found)
            ]
            self._numbers = {
                name: np.array([_number(line[start - 1 : end]) for line in found])
                for name, (start, end) in NUMBERS.items()
            }
            logger.info("HECATE: %d galaxies", len(found))
        return self._numbers

    def names(self) -> pa.Array:
        self._read()
        return pa.array([name for names in self._names for name in names], pa.string())

    def staged(self) -> pa.Table:
        n = self._read()
        count = len(self._pgc)
        shaped = n["shape_flag"] != CIRCULAR
        axis_ratio = np.where(shaped, n["minor"] / n["major"], np.nan)
        angle = np.where(shaped, n["position_angle"], np.nan)
        logger.info(
            "HECATE: %d ellipses with no minor axis or angle give the major axis only",
            int((~shaped).sum()),
        )
        z = rows.redshift(n["velocity"])
        member = self._virgo & (n["distance"] > 0)
        logger.info(
            "HECATE: %d members of the Virgo cluster take the distance of the cluster",
            int(member.sum()),
        )
        with np.errstate(invalid="ignore", divide="ignore"):
            modulus = np.where(member, 5 * np.log10(n["distance"]) + 25, np.nan)
            modulus_error = np.where(
                member, 5 / np.log(10) * n["distance_error"] / n["distance"], np.nan
            )
        error = np.fmax(rows.MATCH_ERROR, 10.0 ** n["astrometry"])
        partial = (n["point_source"] == 1) | (n["major"] >= PARTIAL_W1)
        logger.info(
            "HECATE: %d rows match with their astrometric precision over %g″;"
            " %d W1 are partial",
            int((error > rows.MATCH_ERROR).sum()),
            rows.MATCH_ERROR,
            int((partial & np.isfinite(n["w1"])).sum()),
        )
        # round() takes half to even; a half type rounds up.
        types = [
            None if np.isnan(t) else HUBBLE_TYPES.get(int(np.floor(t + 0.5)))
            for t in n["hubble_type"]
        ]
        return rows.staged(
            self.source,
            {
                "catalogue_id": [str(pgc) for pgc in self._pgc],
                "mint": np.ones(count, bool),
                "match_ra": n["ra"],
                "match_dec": n["dec"],
                "match_error": error,
                # The semi-major axis in arcsec.
                "match_size": 60 * n["major"],
                "match_z": z,
                "match_axis_ratio": axis_ratio,
                "match_position_angle": angle,
                "claims": [
                    [dict(zip(CROSS_ID.names, (*PGC, str(pgc))))] for pgc in self._pgc
                ],
                "class": [rows.GALAXY_CLASS] * count,
                "ra": n["ra"],
                "dec": n["dec"],
                "z": z,
                "z_error": rows.redshift(n["velocity_error"]),
                "z_frame": [HELIOCENTRIC] * count,
                "distance_modulus": modulus,
                "distance_modulus_error": modulus_error,
                "measured_distance_method": [
                    distance.MEMBERSHIP if m else None for m in member.tolist()
                ],
                "w1_mag": n["w1"],
                "w1_mag_error": n["w1_error"],
                "w1_partial": np.where(np.isnan(n["w1"]), None, partial),
                "ks_mag": n["ks"],
                "ks_mag_error": n["ks_error"],
                "b_mag": n["b"],
                "b_mag_error": n["b_error"],
                "g_mag": n["g"],
                "r_mag": n["r"],
                **rows.diameter(2 * n["major"], rows.D25),
                "axis_ratio": axis_ratio,
                "position_angle": angle,
                "inclination": n["inclination"],
                "morphological_type": types,
                "activity_class": [
                    ACTIVITY_CLASSES.get(int(c)) if np.isfinite(c) else None
                    for c in n["activity"]
                ],
            },
            self._names,
            [names[-1] for names in self._names],
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        staged = self.staged()
        n = self._read()
        wrong = self.places.misplaced(
            NAME, np.array(self._pgc), n["ra"], n["dec"], 60 * n["major"], idents
        )
        dr17 = self.dr17()
        kept = staged.filter(pa.array(~wrong))
        star_z = dr17.stars.share_velocity(kept)
        table = rows.finish(self.source, kept, idents, star_z=star_z)
        return [
            dr17.supersede(
                table,
                np.zeros(table.num_rows, bool),
                self.cited(),
                limit=self.limits.of(table, *idents.galaxy_keys(table)),
            )
        ]

    def parents(self) -> list[Parents]:
        return []
