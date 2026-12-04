"""Harris's catalogue of the Milky Way's globular clusters, 2010 edition.

`mwgc.dat` holds three fixed-width parts, one row per cluster in each,
keyed by the cluster's ID ("NGC 104"). Part I gives the position, another
name ("47 Tuc") and the distance from the Sun, which comes from the
horizontal branch, with no error. Part II gives [Fe/H], E(B−V) and the
integrated V. Part III gives the radial velocity with its error, and the
core and half-light radii in arcmin. A_V is 3.1 E(B−V). The catalogue names
no host.

Licence: none stated; "supplied free of charge", "must refer to the
original source". Cite Harris 1996, AJ 112, 1487 (2010 edition).
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    PC_PER_KPC,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import HARRIS
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "star-clusters" / "harris-2010" / "mwgc.dat"
SOURCE = cluster_rows.source(HARRIS, "harris", "2010")
HORIZONTAL_BRANCH = "horizontal-branch"
# R_V of the diffuse interstellar medium.
R_V = 3.1
# The heading of each part, and the characters of its fields.
_ID = slice(0, 12)
PARTS = {
    "   ID        Name": {
        "name": slice(12, 24),
        "ra": slice(25, 36),
        "dec": slice(37, 49),
        "distance": slice(66, 73),
    },
    "   ID       [Fe/H]": {
        "metallicity": slice(12, 18),
        "reddening": slice(23, 28),
        "v_mag": slice(40, 46),
    },
    "    ID         v_r": {
        "radial_velocity": slice(12, 19),
        "radial_velocity_error": slice(20, 25),
        "radius_core": slice(59, 64),
        "radius_half_light": slice(65, 70),
    },
}


def _sexagesimal(text: str, hours: bool) -> float:
    """Degrees from sexagesimal text, NaN for a blank."""
    sign = -1.0 if text.strip().startswith("-") else 1.0
    parts = [abs(float(p)) for p in text.split()]
    if not parts:
        return np.nan
    value = sum(p / 60**i for i, p in enumerate(parts))
    return sign * value * (15.0 if hours else 1.0)


def read_parts(path: Path = PATH) -> dict[str, dict[str, str]]:
    """The fields of each cluster, as text, by ID."""
    lines = path.read_text(encoding="latin-1").split("\n")
    found: dict[str, dict[str, str]] = {}
    for heading, fields in PARTS.items():
        (start,) = [at for at, line in enumerate(lines) if line.startswith(heading)]
        for line in lines[start + 2 :]:
            if not line.strip():
                break
            line = line.ljust(100)
            found.setdefault(line[_ID].strip(), {}).update(
                {name: line[span].strip() for name, span in fields.items()}
            )
    return found


@dataclass
class Harris(ClusterCatalogue):
    """The globular clusters of the Milky Way."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        found = read_parts(self.path)
        keys = list(found)
        n = len(keys)

        def column(name: str) -> np.ndarray:
            return cluster_rows.numbers([found[k].get(name) for k in keys])

        ra = np.array([_sexagesimal(found[k]["ra"], True) for k in keys])
        dec = np.array([_sexagesimal(found[k]["dec"], False) for k in keys])
        distance_pc = column("distance") * PC_PER_KPC
        half_light = cluster_rows.parsec(column("radius_half_light"), distance_pc)
        others = [found[k]["name"] for k in keys]
        classes = [GLOBULAR] * n
        table = rows.staged(
            self.source,
            {
                "catalogue_id": keys,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_size": column("radius_half_light") * 60,
                "class": classes,
                "ra": ra,
                "dec": dec,
                "distance": distance_pc,
                "distance_method": [HORIZONTAL_BRANCH] * n,
                "radial_velocity": column("radial_velocity"),
                "radial_velocity_error": column("radial_velocity_error"),
                "radius_core": cluster_rows.parsec(column("radius_core"), distance_pc),
                "radius_half_light": half_light,
                "metallicity": column("metallicity"),
                "extinction": R_V * column("reddening"),
                "integrated_v_mag": column("v_mag"),
            },
            [[k, o] if o else [k] for k, o in zip(keys, others)],
            keys,
        )
        return Staged(
            table,
            cluster_rows.astrometry(ra, dec, column("radius_half_light") / 60, classes),
            [None] * n,
            [None] * n,
        )
