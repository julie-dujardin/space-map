"""Van den Bergh's catalogues of reflection nebulae: 1966 (VII/21) north of
−33°, and van den Bergh & Herbst 1975 (vdBH, VII/218) along the southern
Milky Way.

1966: `catalog.dat` is fixed-width, one row per nebula, keyed by its number, in
the version corrected on 2022-11-13 (`errata.txt` lists the corrections).
It gives the position only as the Galactic longitude and latitude of the
illuminating star, to 0.1°, and the star's BD/CD and HD designations. The
size is the largest radius in arcmin seen on the blue and on the red Palomar
prints; the brightness is coded `vBr`, `Br`, `M`, `F`, `vF`. The HD number
of the star links the nebula to it (`illuminating_stars`).

1975: `catalog.dat` holds 136 stars embedded in nebulosity, keyed by number
and component letters ("3a"). The row "62a,b,c" gives three nebulae one
point and size. The position is the star's, B1950, to 0.1 min of RA and 1′
of declination. The size is the largest diameter in arcmin seen on the blue
and on the red plates; the brightness has the 1966 codes, and vdBH 71 has
`mBr`, which the paper's scale lacks. A row gives no HD number, so it links
no star. Its alternate designation names a star, an RCW region or a cluster
as often as the nebula: only an NGC or IC nebula of OpenNGC that overlaps the
row names it (vdBH 13a's "NGC 2580" is a cluster 6° away). The paper marks
the nebulae whose emission dominates; the CDS notes write them as "Emission
nebula" or "Emission plus reflection". Such a row is a nebula of unknown
kind, the others reflection nebulae.

Licence: none stated. Cite van den Bergh 1966, AJ 71, 990, and van den Bergh
& Herbst 1975, AJ 80, 208.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.tree import parent_links
from space_map_data.extrasolar.nebulae import openngc, rows
from space_map_data.extrasolar.nebulae.match import NEBULA, REFLECTION
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import VAN_DEN_BERGH, VAN_DEN_BERGH_HERBST

PATH = rows.DIRECTORY / "van-den-bergh-1966" / "catalog.dat"
HERBST_DIRECTORY = rows.DIRECTORY / "van-den-bergh-herbst-1975"
HD = ("hd", "1949")
SOURCE = rows.source(VAN_DEN_BERGH, "vdb", "1966")
HERBST_SOURCE = rows.source(VAN_DEN_BERGH_HERBST, "vdbh", "1975")
# deg. Half a step of 0.1° in each coordinate.
POSITION_ERROR = 0.07
# deg. The half steps, 0.05 min of RA (0.75′ at the equator) and 0.5′ of
# declination, combine to 0.9′, rounded to 1′.
HERBST_POSITION_ERROR = 1.0 / 60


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


def _components(line: str) -> list[str]:
    """The ids of a vdBH line: "62a,b,c" is 62a, 62b and 62c."""
    return [f"{field_of(line, 1, 2)}{c}" for c in field_of(line, 3, 7).split(",")]


@dataclass
class VanDenBerghHerbst(NebulaCatalogue):
    """The southern reflection nebulae of van den Bergh & Herbst."""

    source: Source = HERBST_SOURCE
    path: Path = HERBST_DIRECTORY / "catalog.dat.gz"
    notes: Path = HERBST_DIRECTORY / "notes.dat.gz"
    openngc: Path = openngc.PATH

    def stage(self) -> Staged:
        given = [line.ljust(71) for line in rows.read_lines(self.path)]
        lines = [line for line in given for _ in _components(line)]
        ids = [i for line in given for i in _components(line)]
        emission = {
            i
            for line in rows.read_lines(self.notes)
            if field_of(line, 10, 79).startswith("Emission")
            for i in _components(line)
        }
        ra = rows.numbers(lines, 22, 23) * 15 + rows.numbers(lines, 25, 28) / 4
        sign = np.array([-1 if field_of(line, 31, 31) == "-" else 1 for line in lines])
        dec = sign * (rows.numbers(lines, 32, 33) + rows.numbers(lines, 35, 36) / 60)
        ra, dec = rows.icrs_of(ra, dec, "fk4", "B1950")
        diameter = np.fmax(rows.numbers(lines, 60, 62), rows.numbers(lines, 66, 68))
        radius = diameter / 2 / 60
        listed = openngc.read(self.openngc)
        names = []
        for at, (i, line) in enumerate(zip(ids, lines)):
            other = listed.get(field_of(line, 12, 19))
            # The two overlap: closer than their radii and the position error.
            near = (
                other is not None
                and other.type in openngc.NEBULA_TYPES
                and sky.separation(ra[at], dec[at], other.ra, other.dec) / 3600
                <= np.nan_to_num(radius[at])
                + np.nan_to_num(other.major_axis) / 2 / 60
                + HERBST_POSITION_ERROR
            )
            names.append([f"vdBH {i}", *([field_of(line, 12, 19)] if near else [])])
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            radius,
            HERBST_POSITION_ERROR,
            [NEBULA if i in emission else REFLECTION for i in ids],
            {
                "major_axis": diameter * 60,
                "brightness_class": [field_of(line, 45, 47) or None for line in lines],
            },
            names,
        )
