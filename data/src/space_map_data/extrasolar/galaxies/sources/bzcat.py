"""The blazars of the Roma-BZCAT, 5th edition, as a galaxy source.

Massaro et al. 2015 (Ap&SS 357, 75) list 3,561 blazars. The prefix of a name
gives the class (ReadMe, note G1), and a row gives `radio_class`:

- `bl-lac` for 5BZB, a BL Lac object, and for 5BZG, a BL Lac whose light is
  mostly the host galaxy's.
- `fsrq` for 5BZQ, a flat-spectrum radio quasar.
- `blazar` for 5BZU, a blazar of uncertain type.

A row finds its galaxy within RADIUS of its position at a redshift within
MAX_DZ (`centres.py`). A row with no redshift matches at any redshift. Moved
0.5° in declination, 0.22% of the rows still reach a galaxy. Two blazars 3′
apart share the name 5BZB J1701+3954, so the id of a repeated name adds the
row's sequence number.

Licence: credit only, by CDS's terms (`black-holes` manifest).
"""

from collections import Counter
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres, rows
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.tables import ROMA_BZCAT
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "black-holes" / "roma-bzcat-5" / "bzcat5.dat"
# arcsec.
RADIUS = 5.0
MAX_DZ = 0.01
# The 1-based bytes of each field (ReadMe).
SEQUENCE = (1, 4)
NAME = (6, 20)
CLASS = (6, 9)
RA = (22, 32)
DEC = (34, 45)
Z = (61, 65)
CLASSES = {
    "5BZB": "bl-lac",
    "5BZG": "bl-lac",
    "5BZQ": "fsrq",
    "5BZU": "blazar",
}


def read(path: Path = PATH) -> Listed:
    lines = rows.read_lines(path)
    z = rows.numbers(lines, *Z)
    names = rows.texts(lines, *NAME)
    repeated = {name for name, count in Counter(names).items() if count > 1}
    return Listed(
        ids=[
            f"{name} ({number})" if name in repeated else name
            for name, number in zip(names, rows.texts(lines, *SEQUENCE))
        ],
        ra=np.array([rows.degrees(t, True) for t in rows.texts(lines, *RA)]),
        dec=np.array([rows.degrees(t, False) for t in rows.texts(lines, *DEC)]),
        values={
            "radio_class": np.array(
                [CLASSES[c] for c in rows.texts(lines, *CLASS)], object
            )
        },
        z=np.where(z > 0, z, np.nan),
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(ROMA_BZCAT), lambda: read(path), found, RADIUS, MAX_DZ)
