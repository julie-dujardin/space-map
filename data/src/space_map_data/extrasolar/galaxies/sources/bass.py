"""The optical classes of the hard-X-ray AGN of BASS DR2, as a galaxy source.

Koss et al. 2022 (ApJS 261, 2) classify the optical spectra of the AGN of the
Swift/BAT 70-month survey. Table 9 gives each AGN's type. A row gives:

- `activity_class`: `seyfert-1` (broad Hβ), `seyfert-1.9` (narrow Hβ, broad
  Hα) or `seyfert-2` (narrow Hβ and Hα), from Sy1, Sy1.9 and Sy2.
- `radio_class`: `fsrq` for a beamed AGN with broad lines (BZQ), `bl-lac`
  for one with only host-galaxy features (BZG) or a featureless continuum
  (BZB), as in BZCAT (`bzcat.py`).

A lensed AGN (Sy1/Lense) has the type of the AGN. This source reads no
black-hole mass.

A row finds its galaxy by its counterpart's name, else within RADIUS of its
WISE position at a redshift within MAX_DZ (`centres.py`). Moved 0.5° in
declination, no row reaches a galaxy.

Licence: CC BY 4.0, the licence of the article (`black-holes` manifest).
"""

from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres, rows
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.tables import BASS_DR2
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "black-holes" / "bass-dr2" / "table9.dat"
# arcsec.
RADIUS = 5.0
MAX_DZ = 0.01
# The 1-based bytes of each field (ReadMe).
ID = (1, 5)
NAME = (7, 33)
RA = (41, 51)
DEC = (53, 65)
TYPE = (67, 75)
Z = (77, 87)
SEYFERTS = {"Sy1": "seyfert-1", "Sy1.9": "seyfert-1.9", "Sy2": "seyfert-2"}
BLAZARS = {"BZQ": "fsrq", "BZG": "bl-lac", "BZB": "bl-lac"}
LENSED = "/Lense"


def read(path: Path = PATH) -> Listed:
    lines = rows.read_lines(path)
    types = [t.removesuffix(LENSED) for t in rows.texts(lines, *TYPE)]
    unknown = set(types) - set(SEYFERTS) - set(BLAZARS)
    if unknown:
        raise ValueError(f"{path}: AGN types {sorted(unknown)}")
    names = rows.texts(lines, *NAME)
    return Listed(
        ids=rows.texts(lines, *ID),
        ra=rows.numbers(lines, *RA),
        dec=rows.numbers(lines, *DEC),
        values={
            "activity_class": np.array([SEYFERTS.get(t) for t in types], object),
            "radio_class": np.array([BLAZARS.get(t) for t in types], object),
        },
        names=[[name] for name in names],
        z=rows.numbers(lines, *Z),
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(BASS_DR2), lambda: read(path), found, RADIUS, MAX_DZ)
