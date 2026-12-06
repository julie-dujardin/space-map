"""Dobashi et al. 2005's atlas and catalogue of dark clouds (VII/244A).

The clouds come from star counts on the Digitized Sky Survey at |b| ≤ 40°,
in two maps: `hclumps.dat` at 6′ resolution (H clouds) and `lclumps.dat` at
18′ (L clouds). Each file holds the clouds and the clumps inside them; a
clump row has a clump number ("P1") and is a part of its cloud, so only the
2,448 clouds are read, keyed by their designation ("H2", "L1"). A row
gives the Galactic centre to 0.01°, the extents in l and b, the area in
deg² and the peak A_V. `hassoc.dat` and `lassoc.dat` list the known dark
clouds that each cloud or clump holds (Dutra & Bica 2002's list); a cloud
holds them, it is not them, so they are not read.

Licence: none stated. Cite Dobashi et al. 2005, PASJ 57, S1.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import DARK
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import DOBASHI

DIRECTORY = rows.DIRECTORY / "dobashi-2005"
SOURCE = rows.source(DOBASHI, "tgu", "dobashi-2005")
# deg. Half the resolution of each map.
POSITION_ERROR = {"H": 3.0 / 60, "L": 9.0 / 60}


@dataclass
class Dobashi(NebulaCatalogue):
    """The dark clouds of Dobashi et al."""

    source: Source = SOURCE
    directory: Path = DIRECTORY

    def stage(self) -> Staged:
        lines = [
            line.ljust(88)
            for name in ("hclumps.dat", "lclumps.dat")
            for line in rows.read_lines(self.directory / name)
            if not field_of(line, 11, 14)
        ]
        ids = [field_of(line, 1, 5) for line in lines]
        ra, dec = rows.icrs_of(
            rows.numbers(lines, 16, 21), rows.numbers(lines, 23, 28), "galactic"
        )
        area = rows.numbers(lines, 42, 49)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            rows.area_radius(area),
            np.array([POSITION_ERROR[i[0]] for i in ids]),
            DARK,
            {"area": area, "peak_extinction": rows.numbers(lines, 51, 54)},
            [[f"TGU {i}"] for i in ids],
        )
