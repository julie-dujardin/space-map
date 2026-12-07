"""The blazars and radio galaxies of the Fermi-LAT 4LAC-DR3, as a galaxy
source.

Ajello et al. 2022 (ApJS 263, 24) list the AGN that Fermi-LAT sources are
associated with, at high (`-h`) and low (`-l`) Galactic latitude. CLASS
gives the class of the counterpart, in upper case where the association is
an identification. A row gives `radio_class`: `radio-galaxy` (rdg, as the
table gives no FR class), `bl-lac` (bll), `fsrq` (fsrq) or `blazar` (bcu, a
blazar of uncertain type). Rows of another class (Seyferts, NLSy1, compact
steep-spectrum sources, other AGN) stage nothing.

A row finds its galaxy by the name of its counterpart (ASSOC1), else within
RADIUS of the counterpart's position at a redshift within MAX_DZ
(`centres.py`). A redshift of 0 is none, and a row with none (1,937 of the
3,789) matches at any redshift. Moved 0.5° in declination, 4 of those rows
(0.2%) and none with a redshift still reach a galaxy, with the DESI and SDSS
centres.

Licence: CC BY 4.0, the licence of the article (`black-holes` manifest).
"""

from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.galaxies.sources.surveys import FitsTable
from space_map_data.extrasolar.tables import FERMI_4LAC
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

DIRECTORY = SOURCES_CATALOGUES_DIR / "black-holes" / "fermi-4lac-dr3"
FILES = ("table-4LAC-DR3-h.fits", "table-4LAC-DR3-l.fits")
# arcsec.
RADIUS = 5.0
MAX_DZ = 0.01
CLASSES = {"rdg": "radio-galaxy", "bll": "bl-lac", "fsrq": "fsrq", "bcu": "blazar"}


def _text(table: FitsTable, name: str) -> list[str]:
    return [v.decode() for v in table.read(name, slice(None))]


def read(directory: Path = DIRECTORY) -> Listed:
    ids, names, classes, ra, dec, z = [], [], [], [], [], []
    for name in FILES:
        table = FitsTable.open(directory / name)
        ids += _text(table, "Source_Name")
        names += _text(table, "ASSOC1")
        classes += [c.lower() for c in _text(table, "CLASS")]
        ra.append(table.read("RA_Counterpart", slice(None)))
        dec.append(table.read("DEC_Counterpart", slice(None)))
        z.append(table.read("Redshift", slice(None)).astype(float))
    keep = np.array([c in CLASSES for c in classes])
    at = np.flatnonzero(keep).tolist()
    redshift = np.concatenate(z)[keep]
    return Listed(
        ids=[ids[i] for i in at],
        ra=np.concatenate(ra)[keep],
        dec=np.concatenate(dec)[keep],
        values={"radio_class": np.array([CLASSES[classes[i]] for i in at], object)},
        names=[[names[i]] if names[i] else [] for i in at],
        z=np.where(redshift > 0, redshift, np.nan),
    )


def catalogue(found: Centres, directory: Path = DIRECTORY) -> Values:
    return Values(
        centres.source(FERMI_4LAC), lambda: read(directory), found, RADIUS, MAX_DZ
    )
