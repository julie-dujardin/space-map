"""The bars, rings and tidal features of the SDSS galaxies that Nair &
Abraham 2010 classify by eye, as a galaxy source.

Nair & Abraham 2010 (ApJS 186, 427) classify 14,034 galaxies of the SDSS DR4
spectroscopic sample at 0.01 < z < 0.1 and g < 16. Table 2 gives each
galaxy's flags as bit masks (`constants/galaxies/families.py`). A row gives:

- `bar`: true where a strong, intermediate or weak bar bit is set. Null where
  only an ansae, peanut or unsure bar bit is, false otherwise.
- `ring`: true where a nuclear, inner or outer ring bit is set, false
  otherwise.
- `interacting`: true where a bit of shells, a tail or a bridge is set. Null
  where only a disturbed or warp bit is, false otherwise.

The table names no other catalogue, so a row finds its galaxy within RADIUS
of its position, at a redshift within MAX_DZ (`centres.py`). Moved 0.5° in
declination, no row reaches a galaxy.

Licence: none stated; a VizieR table (`galaxy-structure` manifest).
"""

from pathlib import Path

import numpy as np

from space_map_data.constants.galaxies.families import (
    NAIR_ABRAHAM_BAR,
    NAIR_ABRAHAM_BAR_UNSURE,
    NAIR_ABRAHAM_DISTURBED,
    NAIR_ABRAHAM_RING,
    NAIR_ABRAHAM_TIDAL,
)
from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.galaxies.sources.salo import vizier_rows
from space_map_data.extrasolar.tables import NAIR_ABRAHAM_2010
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "galaxy-structure" / "nair-abraham-2010" / "table2.tsv"
# arcsec.
RADIUS = 3.0
MAX_DZ = 0.003


def flag(mask: np.ndarray, true: int, unknown: int = 0) -> np.ndarray:
    """True where a bit of `true` is set, None where only bits of `unknown`
    are, else False."""
    found = (mask & true) != 0
    unsure = ~found & ((mask & unknown) != 0)
    return np.array([None if u else bool(f) for f, u in zip(found, unsure)], object)


def read(path: Path = PATH) -> Listed:
    columns = ["SDSS", "zs", "Bar", "Ring", "Int", "_RA", "_DE"]
    found = list(vizier_rows(path, columns))
    number = {c: [row[at] for row in found] for at, c in enumerate(columns)}

    def mask(name: str) -> np.ndarray:
        return np.array([int(v or 0) for v in number[name]], np.int64)

    return Listed(
        ids=[f"SDSS {name}" for name in number["SDSS"]],
        ra=np.array(number["_RA"], float),
        dec=np.array(number["_DE"], float),
        values={
            "bar": flag(mask("Bar"), NAIR_ABRAHAM_BAR, NAIR_ABRAHAM_BAR_UNSURE),
            "ring": flag(mask("Ring"), NAIR_ABRAHAM_RING),
            "interacting": flag(
                mask("Int"), NAIR_ABRAHAM_TIDAL, NAIR_ABRAHAM_DISTURBED
            ),
        },
        z=np.array(number["zs"], float),
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(
        centres.source(NAIR_ABRAHAM_2010), lambda: read(path), found, RADIUS, MAX_DZ
    )
