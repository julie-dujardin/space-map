"""Lynds's catalogues of bright (LBN, 1965, VII/9) and dark nebulae (LDN,
1962, VII/7A).

Both are fixed-width with the Galactic centre to 0.01°. An LBN row is keyed
by its running number, which the literature uses ("LBN 529"). It gives the
largest and the smallest dimension in arcmin, the area in deg², the
brightness from 1 brightest to 6 barely seen (0 for NGC 6960 and IC 443),
and another name: an NGC or IC number, a Sharpless region (`S`), a
Cederblad nebula (`C`) or one of Dorschner & Gürtler (`DG`). An LDN row is
keyed by its number in the published catalogue; four rows have none and
take their running number. It gives the area in deg², the opacity from 1
lightest to 6 darkest, and up to eight Barnard objects in the cloud. A
Barnard object is a part of the cloud, not a name of it, so the list is not
read.

Both give the B1950 position too, to 1 min of RA (LDN 0.1 min) and 1′, and
the Galactic one was computed from it: the two agree to 0.3 min of RA. For
a declination of −0°, that computation lost the sign: the Galactic
coordinates of each of the 11 LBN and 21 LDN rows of −0° are those of +0°,
and agree with them to 0.04°. Their B1950 position is right: SIMBAD's IC
423, 424 and 426 (LBN 913, 914, 921) and Magakian's rows of their DG numbers
(LBN 913 to 928) lie there, as do Sharpless 69 (LBN 99) and the Dobashi
clouds that SIMBAD gives LDN 570, 591, 602, 610, 1614 and 1620. The Galactic
coordinates of three more LBN rows are those of a B1950 position mistyped:
601 of 0h 42m, where Cederblad 21 lies at its 3h 42m; 737 (DG 45) of
+48° 20′, where Magakian's DG 45 lies at its +48° 28′; and 84 (S 61), where
Sharpless 61 lies at its B1950 position. These rows take their B1950
position while it disagrees with the Galactic one by more than 0.1°, so a
row that CDS corrects keeps the corrected value. LBN 590 is the reverse:
its B1950 RA is 0h 01m, and Magakian's DG 3 lies at its Galactic position.

Licence: none stated. Cite Lynds 1965, ApJS 12, 163 and Lynds 1962, ApJS 7, 1.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import DARK, NEBULA
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import LYNDS_BRIGHT, LYNDS_DARK

BRIGHT_PATH = rows.DIRECTORY / "lynds-bright-1965" / "catalog.dat"
DARK_PATH = rows.DIRECTORY / "lynds-dark-1962" / "ldn"
BRIGHT_SOURCE = rows.source(LYNDS_BRIGHT, "lbn", "1965")
DARK_SOURCE = rows.source(LYNDS_DARK, "ldn", "1962")
# deg. A centre measured on the Palomar prints, given to 0.01°.
POSITION_ERROR = 1.0 / 60
# 1-based byte spans of GLON, GLAT, RAh, RAm, DE-, DEd and DEm.
BRIGHT_COLUMNS = ((7, 12), (14, 19), (21, 22), (24, 25), (28, 28), (29, 30), (32, 33))
DARK_COLUMNS = ((23, 28), (30, 35), (6, 7), (9, 12), (16, 16), (17, 18), (20, 21))
# The rows whose Galactic position is wrong (module text).
BRIGHT_GALACTIC_WRONG = frozenset(
    {"84", "99", "116", "124", "188", "601", "737"}
    | {"913", "914", "921", "924", "925", "927", "928"}
)
DARK_GALACTIC_WRONG = frozenset(
    {"570", "573", "575", "576", "578", "588", "591", "593", "602", "606"}
    | {"607", "608", "609", "610", "611", "612", "613", "614", "622"}
    | {"1614", "1620"}
)
# deg. The two positions of each row of LDN, and of LBN less 142, 590 and
# 766, that is not listed agree to 0.06°.
DISAGREE = 0.1
_OTHER = (
    (re.compile(r"^S\s*(\d+)$"), r"Sh 2-\1"),
    (re.compile(r"^C\s*(\d+[a-z]?)$"), r"Ced \1"),
)


def other_name(text: str) -> str | None:
    """An LBN row's other name in SIMBAD's spelling."""
    for pattern, replacement in _OTHER:
        if pattern.match(text):
            return pattern.sub(replacement, text)
    return text or None


def position(
    lines: list[str],
    ids: list[str],
    columns: tuple[tuple[int, int], ...],
    wrong: frozenset[str],
) -> tuple[np.ndarray, np.ndarray]:
    """ICRS ra and dec in deg of the rows' Galactic position, the B1950 one
    for a row of `wrong` whose two disagree (module text)."""
    lon, lat, ra_h, ra_m, sign, dec_d, dec_m = columns
    ra, dec = rows.icrs_of(
        rows.numbers(lines, *lon), rows.numbers(lines, *lat), "galactic"
    )
    at = np.flatnonzero(np.isin(ids, list(wrong)))
    listed = [lines[i] for i in at]
    negative = np.array([field_of(line, *sign) == "-" for line in listed])
    b1950_ra, b1950_dec = rows.icrs_of(
        rows.numbers(listed, *ra_h) * 15 + rows.numbers(listed, *ra_m) / 4,
        np.where(negative, -1, 1)
        * (rows.numbers(listed, *dec_d) + rows.numbers(listed, *dec_m) / 60),
        "fk4",
        "B1950",
    )
    apart = sky.separation(ra[at], dec[at], b1950_ra, b1950_dec) / 3600 > DISAGREE
    ra[at[apart]], dec[at[apart]] = b1950_ra[apart], b1950_dec[apart]
    return ra, dec


@dataclass
class LyndsBright(NebulaCatalogue):
    """The bright nebulae of Lynds."""

    source: Source = BRIGHT_SOURCE
    path: Path = BRIGHT_PATH

    def stage(self) -> Staged:
        lines = [line.ljust(68) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 2, 5) for line in lines]
        ra, dec = position(lines, ids, BRIGHT_COLUMNS, BRIGHT_GALACTIC_WRONG)
        largest = rows.numbers(lines, 36, 39)
        bright = [field_of(line, 55, 55) for line in lines]
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            largest / 2 / 60,
            POSITION_ERROR,
            NEBULA,
            {
                "major_axis": largest * 60,
                "minor_axis": rows.numbers(lines, 41, 43) * 60,
                "area": rows.numbers(lines, 45, 51),
                "brightness_class": [None if b == "0" else b for b in bright],
            },
            [
                [n for n in (f"LBN {i}", other_name(field_of(line, 61, 68))) if n]
                for i, line in zip(ids, lines, strict=True)
            ],
        )


@dataclass
class LyndsDark(NebulaCatalogue):
    """The dark nebulae of Lynds."""

    source: Source = DARK_SOURCE
    path: Path = DARK_PATH

    def stage(self) -> Staged:
        lines = [line.ljust(92) for line in rows.read_lines(self.path)]
        ids = [
            field_of(line, 1, 4) or f"seq {field_of(line, 51, 54)}" for line in lines
        ]
        ra, dec = position(lines, ids, DARK_COLUMNS, DARK_GALACTIC_WRONG)
        area = rows.numbers(lines, 37, 43)
        opacity = rows.numbers(lines, 45, 45)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            rows.area_radius(area),
            POSITION_ERROR,
            DARK,
            {
                "area": area,
                "opacity_class": np.where(opacity > 0, opacity, np.nan),
            },
            [[] if i.startswith("seq") else [f"LDN {i}"] for i in ids],
        )
