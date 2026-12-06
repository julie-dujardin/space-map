"""Barnard's catalogue of 349 dark objects, 1927 (VII/220A).

`barnard.dat` is fixed-width, one row per object, keyed by its number with
an optional letter ("67a"). CDS gives the J2000 position to 1 s of RA and
1′ of declination; 46 rows have no seconds of RA. The size is a diameter in
arcmin.

Licence: none stated. Cite Barnard 1927, A Photographic Atlas of Selected
Regions of the Milky Way, Carnegie Institution of Washington.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import DARK
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import BARNARD

PATH = rows.DIRECTORY / "barnard-1927" / "barnard.dat"
SOURCE = rows.source(BARNARD, "barnard", "1927")
# deg. 1 s of RA and 1′ of declination, rounded; a row with no seconds is
# good to half a minute of RA.
POSITION_ERROR = 1.0 / 60
COARSE_ERROR = 7.5 / 60


@dataclass
class Barnard(NebulaCatalogue):
    """The dark objects of Barnard."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(44) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 2, 5) for line in lines]
        seconds = rows.numbers(lines, 29, 30)
        ra = rows.numbers(lines, 23, 24) * 15 + rows.numbers(lines, 26, 27) / 4
        ra += np.nan_to_num(seconds, nan=30.0) / 240
        sign = np.array([-1 if field_of(line, 33, 33) == "-" else 1 for line in lines])
        dec = (rows.numbers(lines, 34, 35) + rows.numbers(lines, 37, 38) / 60) * sign
        diameter = rows.numbers(lines, 40, 44)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            diameter / 2 / 60,
            np.where(np.isnan(seconds), COARSE_ERROR, POSITION_ERROR),
            DARK,
            {"major_axis": diameter * 60, "minor_axis": diameter * 60},
            [[f"Barnard {i}"] for i in ids],
        )
