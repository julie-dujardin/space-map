"""The void galaxies of Pustilnik, Tepliakova & Makarov 2019, as a galaxy
source.

Pustilnik et al. 2019 (MNRAS 482, 4329) find 25 voids within 25 Mpc of the
Local Group, bounded by galaxies brighter than M_K = −22. They list the 1,354
galaxies inside them: the 1,088 "inner" galaxies, 2 Mpc or more from the
nearest luminous galaxy (table 2), and the 266 "outer" ones (table 3). Each
row gives `in_void` true.

A row finds its galaxy by its PGC number, where its name is one, else by its
name, else within RADIUS of its position at a redshift within MAX_DZ
(`centres.py`). Moved 0.5° in declination, no row reaches a galaxy. Six rows
have only "SDSS" as name. The id of such a row adds its J2000 designation,
and the row has no name for SIMBAD.

Licence: credit only, by CDS's terms (`galaxies` manifest).
"""

import re
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres, rows
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.tables import PUSTILNIK_2019
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "pustilnik-2019"
FILES = ("table2.dat", "table3.dat")
# arcsec.
RADIUS = 10.0
MAX_DZ = 0.002
# The 1-based bytes of each field (ReadMe).
NAME = (1, 28)
DESIGNATION = (30, 45)
RA = (31, 38)
DEC = (39, 45)
VELOCITY = (47, 50)
_PGC = re.compile(r"PGC0*(\d+)")
# A name that names no object.
BARE_NAMES = frozenset({"SDSS"})


def read(directory: Path = DIRECTORY) -> Listed:
    lines = [line for name in FILES for line in rows.read_lines(directory / name)]
    names = rows.texts(lines, *NAME)
    ids = [
        f"{name} {designation}" if name in BARE_NAMES else name
        for name, designation in zip(names, rows.texts(lines, *DESIGNATION))
    ]
    ra = rows.texts(lines, *RA)
    dec = rows.texts(lines, *DEC)
    pgc = [_PGC.fullmatch(name) for name in names]
    return Listed(
        ids=ids,
        ra=np.array([rows.degrees(f"{r[:2]} {r[2:4]} {r[4:]}", True) for r in ra]),
        dec=np.array([rows.degrees(f"{d[:3]} {d[3:5]} {d[5:]}", False) for d in dec]),
        values={"in_void": np.ones(len(lines), bool)},
        names=[[] if name in BARE_NAMES else [name] for name in names],
        pgc=np.array([int(m[1]) if m else 0 for m in pgc], np.int64),
        z=rows.redshift(rows.numbers(lines, *VELOCITY)),
    )


def catalogue(found: Centres, directory: Path = DIRECTORY) -> Values:
    return Values(
        centres.source(PUSTILNIK_2019),
        lambda: read(directory),
        found,
        RADIUS,
        MAX_DZ,
    )
