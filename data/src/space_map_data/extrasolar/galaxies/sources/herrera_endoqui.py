"""The bars and rings of the S4G galaxies that Herrera-Endoqui et al. 2015
measure, as a galaxy source.

Herrera-Endoqui et al. 2015 (A&A 582, A86) measure the bars, rings and
lenses of the S4G galaxies at 3.6 µm. Table 2 lists one row per feature, its
type in the notation of Buta et al. 2015. A galaxy of the table gives:

- `bar`: true where a feature is `bar`. Null where each such feature has the
  quality flag UNCERTAIN (`Qual` 3, an uncertain identification), false where
  there is none. A nuclear bar (`nb`) and a barlens (`bl`) are no bar.
- `ring`: true where the type of a feature other than `bar` holds an r or an
  R: an inner, outer or nuclear ring or pseudoring, also one with a lens (rl,
  R′L). Null where each such feature is uncertain, false where there is none.
  A lens alone (l, L, nl) is no ring.

A galaxy finds its own by its name, else within RADIUS of its position
(`centres.py`), as in `buta.py`: the positions are SIMBAD's, which VizieR adds.

Licence: none stated; a VizieR table (`galaxy-structure` manifest).
"""

import re
from collections.abc import Callable
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.galaxies.sources.salo import vizier_rows
from space_map_data.extrasolar.tables import HERRERA_ENDOQUI_2015
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = (
    SOURCES_CATALOGUES_DIR / "galaxy-structure" / "herrera-endoqui-2015" / "table2.tsv"
)
# arcsec.
RADIUS = 10.0
BAR = "bar"
UNCERTAIN = "3"


def _flag(features: list[tuple[str, bool]], kind: Callable[[str], bool]) -> bool | None:
    """True for a certain feature of `kind`, None for an uncertain one only,
    else False."""
    found = [sure for name, sure in features if kind(name)]
    return True if any(found) else None if found else False


def _ring(kind: str) -> bool:
    return kind != BAR and re.search("[rR]", kind) is not None


def read(path: Path = PATH) -> Listed:
    features: dict[str, list[tuple[str, bool]]] = {}
    places: dict[str, tuple[float, float]] = {}
    for name, kind, quality, ra, dec in vizier_rows(
        path, ["Name", "Type", "Qual", "_RA", "_DE"]
    ):
        features.setdefault(name, []).append((kind, quality != UNCERTAIN))
        places[name] = (float(ra), float(dec))
    names = list(features)
    return Listed(
        ids=names,
        ra=np.array([places[n][0] for n in names]),
        dec=np.array([places[n][1] for n in names]),
        values={
            "bar": np.array([_flag(features[n], BAR.__eq__) for n in names], object),
            "ring": np.array([_flag(features[n], _ring) for n in names], object),
        },
        names=[[n] for n in names],
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(
        centres.source(HERRERA_ENDOQUI_2015), lambda: read(path), found, RADIUS
    )
