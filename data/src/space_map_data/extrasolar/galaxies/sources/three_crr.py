"""The Fanaroff-Riley classes of the radio galaxies of the 3CRR catalogue, as
a galaxy source.

The online 3CRR catalogue (from Laing, Riley & Longair 1983, MNRAS 204, 151)
lists the 173 brightest radio sources of the northern sky at 178 MHz, with
their Fanaroff-Riley class and the type of their optical host. A radio galaxy
(type 0, 1 or 2, or unknown) gives `radio_class` `fr-i` or `fr-ii`. A quasar
(type 3) gives none, and neither does a compact source (FR class 0, all of
them quasars). Such rows stage nothing.

The positions are B1950, of the optical host, so the reader moves them to
ICRS. A row finds its galaxy by its name, else within RADIUS of its position
at a redshift within MAX_DZ (`centres.py`). Each row read has a redshift.
Moved 0.5° in declination, none of the 130 reaches a galaxy.

Licence: none stated; "use at your own risk" (`black-holes` manifest).
"""

import re
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres, rows
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.nebulae.rows import icrs_of
from space_map_data.extrasolar.tables import THREE_CRR
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "black-holes" / "3crr" / "database.txt"
# arcsec.
RADIUS = 10.0
MAX_DZ = 0.01
# The title line and the rule under it.
HEADER = 2
# The fields of a line of the ASCII table, as the manifest's URL asks for them:
# the name, the IAU name, z, the 178-MHz flux, the spectral index, the FR
# class, the core flux, two lists of references, the position, its
# reference and the type.
_LINE = re.compile(
    r"^(?P<name>\S+)\s+\S+\s+(?P<z>\S+)\s+\S+\s+\S+\s+(?P<fr>\d)\s+\S+\s+\S+\s+\S+\s+"
    r"(?P<ra>\d\d \d\d [\d.]+)\s+(?P<dec>[+-]\d\d \d\d [\d.]+)\s+\S+\s+(?P<type>-?\d)\s"
)
FR_CLASSES = {"1": "fr-i", "2": "fr-ii"}
QUASAR = "3"


def read(path: Path = PATH) -> Listed:
    found = []
    for line in path.read_text(encoding="ascii").splitlines()[HEADER:]:
        match = _LINE.match(line)
        if match is None:
            raise ValueError(f"{path}: no 3CRR row: {line[:40]}")
        if match["type"] != QUASAR and match["fr"] in FR_CLASSES:
            found.append(match)
    ra, dec = icrs_of(
        np.array([rows.degrees(m["ra"], True) for m in found]),
        np.array([rows.degrees(m["dec"], False) for m in found]),
        "fk4",
        "B1950",
    )
    return Listed(
        ids=[m["name"] for m in found],
        ra=ra,
        dec=dec,
        values={"radio_class": np.array([FR_CLASSES[m["fr"]] for m in found], object)},
        names=[[m["name"]] for m in found],
        z=np.array([float(m["z"]) for m in found]),
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(THREE_CRR), lambda: read(path), found, RADIUS, MAX_DZ)
