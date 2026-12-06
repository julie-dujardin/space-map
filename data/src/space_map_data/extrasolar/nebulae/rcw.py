"""The RCW catalogue of H-alpha emission regions in the southern Milky Way,
1960 (VII/216).

`rcw.dat.gz` is fixed-width, one row per region, keyed by its RCW number,
with its B1950 position to 0.1 min of RA and 1′ of declination and its
axes in arcmin. The brightness on the H-alpha plates is `vb`, `b`, `m` or
`f`. The cross-identifications name NGC and IC objects, Gum's regions (`G`)
and those of other lists; a group of numbers ("G2,3") names several
regions, not this one alone.

Licence: none stated. Cite Rodgers, Campbell & Whiteoak 1960, MNRAS 121, 103.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import HII
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import RCW

PATH = rows.DIRECTORY / "rcw-1960" / "rcw.dat.gz"
SOURCE = rows.source(RCW, "rcw", "1960")
# deg. 0.1 min of RA and 1′ of declination, rounded.
POSITION_ERROR = 1.5 / 60
# One NGC, IC or Gum number.
_IDENTIFICATION = re.compile(r"^(NGC|IC|G)\s*(\d+[A-Z]?)$")
_CATALOGUES = {"NGC": "NGC", "IC": "IC", "G": "Gum"}


def identifications(text: str) -> list[str]:
    """The NGC, IC and Gum names of a row that each name one region."""
    found = []
    for item in (i.strip() for i in text.split(";")):
        if match := _IDENTIFICATION.match(item):
            found.append(f"{_CATALOGUES[match[1]]} {match[2]}")
    return found


@dataclass
class Rcw(NebulaCatalogue):
    """The H-alpha emission regions of RCW."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(80) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 1, 3) for line in lines]
        ra = rows.numbers(lines, 20, 21) * 15 + rows.numbers(lines, 23, 26) / 4
        sign = np.array([-1 if field_of(line, 28, 28) == "-" else 1 for line in lines])
        dec = (rows.numbers(lines, 29, 30) + rows.numbers(lines, 32, 33) / 60) * sign
        ra, dec = rows.icrs_of(ra, dec, "fk4", "B1950")
        major = rows.numbers(lines, 36, 38)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            major / 2 / 60,
            POSITION_ERROR,
            HII,
            {
                "major_axis": major * 60,
                "minor_axis": rows.numbers(lines, 40, 42) * 60,
                "brightness_class": [field_of(line, 45, 46) or None for line in lines],
            },
            [
                [f"RCW {i}", *identifications(field_of(line, 48, 79))]
                for i, line in zip(ids, lines, strict=True)
            ],
        )
