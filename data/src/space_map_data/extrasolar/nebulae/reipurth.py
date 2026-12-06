"""Reipurth's general catalogue of Herbig-Haro objects, 2nd edition (V/104).

`catalog.dat.gz` is fixed-width, one row per object, keyed by its HH
number, with its B1950 position. It gives no size. Its distance is that of
the region the object is in, which places the object by position alone, so
it is not read.

Licence: none stated. Cite Reipurth 1999, A general catalogue of
Herbig-Haro objects, 2nd edition, http://casa.colorado.edu/hhcat.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import HERBIG_HARO
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import REIPURTH

PATH = rows.DIRECTORY / "reipurth-1999" / "catalog.dat.gz"
SOURCE = rows.source(REIPURTH, "hh", "reipurth-1999")
# deg. The position is given to 0.1 s and 1″.
POSITION_ERROR = 2.0 / 3600


@dataclass
class Reipurth(NebulaCatalogue):
    """The Herbig-Haro objects of Reipurth."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(85) for line in rows.read_lines(self.path)]
        ids = [f"HH {field_of(line, 4, 6)}" for line in lines]
        ra = [
            15
            * rows.sexagesimal(
                *(
                    float(field_of(line, a, b))
                    for a, b in ((28, 29), (31, 32), (34, 37))
                )
            )
            for line in lines
        ]
        dec = [
            (-1 if field_of(line, 39, 39) == "-" else 1)
            * rows.sexagesimal(
                *(
                    float(field_of(line, a, b))
                    for a, b in ((40, 41), (43, 44), (46, 47))
                )
            )
            for line in lines
        ]
        ra_, dec_ = rows.icrs_of(np.array(ra), np.array(dec), "fk4", "B1950")
        return rows.staged(
            self.source,
            ids,
            ra_,
            dec_,
            np.full(len(ids), np.nan),
            POSITION_ERROR,
            HERBIG_HARO,
            {},
            [[i] for i in ids],
        )
