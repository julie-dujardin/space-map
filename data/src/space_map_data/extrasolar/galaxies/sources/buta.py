"""The bars and rings of the S4G galaxies in the classifications of Buta et
al. 2015, as a galaxy source.

Buta et al. 2015 (ApJS 217, 32) classify the 2,352 S4G galaxies at 3.6 µm in
the comprehensive de Vaucouleurs revised Hubble-Sandage system (CVRHS). Table
`cvrhs` gives each galaxy's mean type (`<Type>`) and mean family index
(`<F>`) of its two phases of classification. A row gives:

- `bar`: true where ⟨F⟩ is BUTA_BAR_MIN_F or more, false under it, null where
  the table gives no ⟨F⟩.
- `ring`: true where a variety in parentheses of ⟨Type⟩ is a ring code: an
  inner, outer, nuclear or x1 ring or pseudoring, as (r), (rs), (R′), (rl),
  (R1R2′), (nr), (x1r). The parentheses hold comma-separated codes. False
  for another type. A lens alone, (l) or (L), is no ring, and neither is a
  note such as (merger), (PR?) or (RG?). The table writes underlined letters
  and subscripts in TeX (S\\underline{A}B, R_1_), which the reader drops.

A row finds its galaxy by its name, else within RADIUS of its position
(`centres.py`). VizieR adds SIMBAD's position to each name, so the position
can not test the name: where both reach a galaxy, they agree for 99.8% of the
rows. Moved 0.5° in declination, 1.6% of the rows still reach a galaxy within
RADIUS.

Licence: none stated; a VizieR table (`galaxy-structure` manifest).
"""

import re
from pathlib import Path

import numpy as np

from space_map_data.constants.galaxies.families import BUTA_BAR_MIN_F
from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.galaxies.sources.salo import vizier_rows
from space_map_data.extrasolar.tables import BUTA_2015
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "galaxy-structure" / "buta-2015" / "cvrhs.tsv"
# arcsec.
RADIUS = 10.0
_VARIETY = re.compile(r"\(([^)]*)\)")
# TeX markup, spaces and the marks of an uncertain code (r:, rl!).
_MARKUP = re.compile(r"\\?underline|[\\{}_\s:!]")
# A ring code: an optional nuclear (n) or x1 prefix, then one or more r or R,
# each with its subtype (1, 2, d) or prime, then a lens or spiral suffix. An x
# can join two codes (RxR′).
_RING = re.compile(r"(?:n|x1)?(?:[rR][12d']*x?)+[slL']*")


def ringed(cvrhs: str) -> bool | None:
    """Whether a CVRHS type has a ring or pseudoring, None for no type."""
    if not cvrhs:
        return None
    return any(
        _RING.fullmatch(_MARKUP.sub("", code))
        for variety in _VARIETY.findall(cvrhs)
        for code in variety.split(",")
    )


def read(path: Path = PATH) -> Listed:
    found = list(vizier_rows(path, ["Name", "<F>", "<Type>", "_RA", "_DE"]))
    family = np.array([float(f) if f else np.nan for _, f, _, _, _ in found])
    return Listed(
        ids=[name for name, *_ in found],
        ra=np.array([float(r[3]) for r in found]),
        dec=np.array([float(r[4]) for r in found]),
        values={
            "bar": np.array(
                [None if np.isnan(f) else bool(f >= BUTA_BAR_MIN_F) for f in family],
                object,
            ),
            "ring": np.array([ringed(cvrhs) for _, _, cvrhs, _, _ in found], object),
        },
        names=[[name] for name, *_ in found],
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(BUTA_2015), lambda: read(path), found, RADIUS)
