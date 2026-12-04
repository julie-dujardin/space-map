"""The globular clusters of M 31 in the Revised Bologna Catalogue, V.5.

`m31rbcV5.dat` (Galleti et al. 2004, A&A 416, 917; version of August 2012)
is a whitespace table of the globular clusters, the candidates and the
rejected objects of M 31, one row each. A row is kept when its class `f` is
1, a confirmed globular cluster. The candidates (2), the controversial
objects (3) and the extended clusters (8) are left out, as are the galaxies,
HII regions, stars and asterisms.

A row gives its short name (`B023`), its full name, which joins the names of
two catalogues with `-` (`B023-G078`), its J2000 position, its integrated
apparent V, its radial velocity with error and its [Fe/H] with error
(Galleti et al. 2009). 99, 999, 9999 and 99999 mark a value or an error that
is unknown, and so does a V of 0. The host is M 31, whose distance places
the clusters. No row gives a size.

Licence: none stated. "Please acknowledge the use of this catalogue." The
makers are in Italy, so the EU database right covers it.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    M31,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import BOLOGNA
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "star-clusters" / "bologna-rbc-v5" / "m31rbcV5.dat"
SOURCE = cluster_rows.source(BOLOGNA, "bologna-rbc", "5")
CONFIRMED = 1
# The fields of a row, by their place.
NAME, FULL_NAME, CLASS = 1, 2, 3
FIELDS = {
    "ra": 9,
    "dec": 10,
    "v_mag": 15,
    "radial_velocity": 33,
    "radial_velocity_error": 34,
    "metallicity": 41,
    "metallicity_error": 42,
}
UNKNOWN = (99.0, 999.0, 9999.0, 99999.0)
# A V at or above this, or of 0, marks none.
NO_MAGNITUDE = 90.0


def names_of(name: str, full: str) -> list[str]:
    """The full name, and the name of the other catalogue in it. A short name
    (B023) is a name only when it is the full name. Bruck's SMC clusters
    (B 23) and the Milky Way's BH clusters share its spelling, and the clash
    test keeps such a row apart from them."""
    if full.startswith(f"{name}-"):
        return [full, full.removeprefix(f"{name}-")]
    return [full]


@dataclass
class Bologna(ClusterCatalogue):
    """The confirmed globular clusters of M 31."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        found = [
            line.split()
            for line in self.path.read_text(encoding="latin-1").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        kept = [parts for parts in found if int(parts[CLASS]) == CONFIRMED]
        logger.info(
            "Bologna RBC: %d of %d rows are confirmed globular clusters",
            len(kept),
            len(found),
        )
        n = len(kept)
        fields = {
            name: np.array([float(parts[at]) for parts in kept])
            for name, at in FIELDS.items()
        }
        for name in ("radial_velocity", "metallicity"):
            error = f"{name}_error"
            unknown = np.isin(fields[name], UNKNOWN)
            fields[name] = np.where(unknown, np.nan, fields[name])
            # A known value can have an unknown error (PHF7-1: -514 km/s, 9999).
            no_error = unknown | np.isin(fields[error], UNKNOWN)
            fields[error] = np.where(no_error, np.nan, fields[error])
        v_mag = fields["v_mag"]
        v_mag = np.where((v_mag >= NO_MAGNITUDE) | (v_mag <= 0), np.nan, v_mag)
        ra, dec = fields["ra"], fields["dec"]
        names = [names_of(parts[NAME], parts[FULL_NAME]) for parts in kept]
        classes = [GLOBULAR] * n
        table = rows.staged(
            self.source,
            {
                "catalogue_id": [parts[NAME] for parts in kept],
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "radial_velocity": fields["radial_velocity"],
                "radial_velocity_error": fields["radial_velocity_error"],
                "metallicity": fields["metallicity"],
                "metallicity_error": fields["metallicity_error"],
                "integrated_v_mag": v_mag,
            },
            names,
            [parts[FULL_NAME] for parts in kept],
        )
        return Staged(
            table,
            cluster_rows.astrometry(
                ra, dec, np.full(n, np.nan), classes, hosts=[M31] * n
            ),
            [None] * n,
            [M31] * n,
        )
