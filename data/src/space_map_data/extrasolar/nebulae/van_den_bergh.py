"""Van den Bergh's catalogue of reflection nebulae, 1966 (VII/21).

`catalog.dat` is fixed-width, one row per nebula, keyed by its number, in
the version corrected on 2022-11-13 (`errata.txt` lists the corrections).
It gives the position only as the Galactic longitude and latitude of the
illuminating star, to 0.1°, and the star's BD/CD and HD designations. The
size is the largest radius in arcmin seen on the blue and on the red Palomar
prints; the brightness is coded `vBr`, `Br`, `M`, `F`, `vF`. The HD number
of the star links the nebula to it (`illuminating_stars`).

Licence: none stated. Cite van den Bergh 1966, AJ 71, 990.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.tree import parent_links
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import REFLECTION
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import VAN_DEN_BERGH

PATH = rows.DIRECTORY / "van-den-bergh-1966" / "catalog.dat"
HD = ("hd", "1949")
SOURCE = rows.source(VAN_DEN_BERGH, "vdb", "1966")
# deg. Half a step of 0.1° in each coordinate.
POSITION_ERROR = 0.07


@dataclass
class VanDenBergh(NebulaCatalogue):
    """The reflection nebulae of van den Bergh."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(82) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 2, 4) for line in lines]
        ra, dec = rows.icrs_of(
            rows.numbers(lines, 25, 29), rows.numbers(lines, 30, 34), "galactic"
        )
        radius = np.fmax(rows.numbers(lines, 71, 75), rows.numbers(lines, 77, 81))
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            radius / 60,
            POSITION_ERROR,
            REFLECTION,
            {
                "radius": radius * 60,
                "brightness_class": [field_of(line, 58, 61) or None for line in lines],
            },
            [[f"vdB {i}"] for i in ids],
        )


def illuminating_stars(path: Path = PATH) -> pa.Table:
    """PARENTS rows from each nebula to the HD number of the star that
    lights it. A star with only a BD or CD number gets no link."""
    lines = [line.ljust(82) for line in rows.read_lines(path)]
    hd = [field_of(line, 17, 22) for line in lines]
    return parent_links(
        (SOURCE.catalogue, SOURCE.release),
        [field_of(line, 2, 4) for line in lines],
        HD,
        [str(int(n)) if n.isdigit() else None for n in hd],
    )
