"""Cederblad's catalogue of bright diffuse Galactic nebulae, 1946 (VII/231).

`catalog.dat` is fixed-width, one row per nebula, keyed by its number and
its subdivision letter ("4a"): the lettered rows of one number are the
parts of one nebulous region. The position is for 1900, to 0.1 min of RA
and 1′ of declination, some flagged uncertain; the Galactic coordinates are
of Ohlsson's 1932 system, and only check the errata below. The dimensions
are in arcmin. A row's other name is an NGC or IC number, a name, or the BD
number of its star, which names the star and is not read. The nebular class
and spectrum say how the nebula relates to its stars, not what it is, so a
row is a nebula of unknown kind.

The CDS file gives RA hours one too large for the 30 rows from 179 to 198
in file order, less 187, and the wrong declination sign for 6b. The Galactic
coordinates of each of these rows agree with the corrected value, as do
SIMBAD's Ced objects of 9 of them. The printed catalogue was not checked. A
correction applies only where it brings the row closer to its own Galactic
coordinates, so a row that CDS corrects keeps its new value.

Licence: none stated. Cite Cederblad 1946, Lund Medd. Astron. Obs. Ser. II,
119, 1.
"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import NEBULA
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import CEDERBLAD

PATH = rows.DIRECTORY / "cederblad-1946" / "catalog.dat"
SOURCE = rows.source(CEDERBLAD, "ced", "1946")
# deg. 0.1 min of RA and 1′ of declination, rounded; a position flagged
# uncertain is good to a few arcmin.
POSITION_ERROR = 1.5 / 60
UNCERTAIN_ERROR = 5.0 / 60
# The CDS file's errata (module text).
RA_HOUR_TOO_LARGE = frozenset(
    {
        "179",
        "176b",
        "176c",
        "176d",
        "176e",
        "176f",
        "180",
        "181",
        "182a",
        "183a",
        "183b",
        "183c",
        "184",
        "182b",
        "185",
        "182c",
        "183d",
        "186",
        "188",
        "189",
        "190",
        "191",
        "192",
        "193",
        "194",
        "195a",
        "195b",
        "196",
        "197",
        "198",
    }
)
DEC_SIGN_WRONG = frozenset({"6b"})
# B1900 unit vectors of Ohlsson's axes: zero longitude at the node 18h40m on
# the equator, the pole at 12h40m +28°.
_NODE = unit_vectors(np.array(280.0), np.array(0.0))
_POLE = unit_vectors(np.array(190.0), np.array(28.0))
OHLSSON_AXES = np.stack([_NODE, np.cross(_POLE, _NODE), _POLE])


@dataclass
class Cederblad(NebulaCatalogue):
    """The bright diffuse nebulae of Cederblad."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(147) for line in rows.read_lines(self.path)]
        numbers = [field_of(line, 1, 3) for line in lines]
        ids = [n + field_of(line, 4, 4) for n, line in zip(numbers, lines, strict=True)]
        ra = rows.numbers(lines, 17, 18) * 15 + rows.numbers(lines, 20, 23) / 4
        sign = np.array([-1 if field_of(line, 25, 25) == "-" else 1 for line in lines])
        dec = sign * (
            rows.numbers(lines, 26, 27)
            + np.nan_to_num(rows.numbers(lines, 29, 30)) / 60
        )
        fixed_ra = ra - np.isin(ids, list(RA_HOUR_TOO_LARGE)) * 15
        fixed_dec = np.where(np.isin(ids, list(DEC_SIGN_WRONG)), -dec, dec)
        own = (
            unit_vectors(rows.numbers(lines, 33, 37), rows.numbers(lines, 39, 43))
            @ OHLSSON_AXES
        )
        closer = np.sum(unit_vectors(fixed_ra, fixed_dec) * own, axis=1) > np.sum(
            unit_vectors(ra, dec) * own, axis=1
        )
        ra = np.where(closer, fixed_ra, ra)
        dec = np.where(closer, fixed_dec, dec)
        ra, dec = rows.icrs_of(ra, dec, "fk4", "B1900")
        uncertain = np.array(
            [bool(field_of(line, 24, 24) or field_of(line, 31, 31)) for line in lines]
        )
        largest = rows.numbers(lines, 96, 100)
        # A number with one row names that row; one with parts names none.
        rows_of = Counter(numbers)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            largest / 2 / 60,
            np.where(uncertain, UNCERTAIN_ERROR, POSITION_ERROR),
            NEBULA,
            {
                "major_axis": largest * 60,
                "minor_axis": rows.numbers(lines, 102, 106) * 60,
            },
            [
                [
                    f"Ced {i}",
                    *([f"Ced {n}"] if rows_of[n] == 1 and i != n else []),
                    *([o] if (o := field_of(line, 6, 16))[:1] not in "+-" else []),
                ]
                for i, n, line in zip(ids, numbers, lines, strict=True)
            ],
        )
