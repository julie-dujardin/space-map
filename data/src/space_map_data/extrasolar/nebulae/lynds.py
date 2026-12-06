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

Licence: none stated. Cite Lynds 1965, ApJS 12, 163 and Lynds 1962, ApJS 7, 1.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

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


def _galactic(lines: list[str], lon: tuple[int, int], lat: tuple[int, int]):
    return rows.icrs_of(
        rows.numbers(lines, *lon), rows.numbers(lines, *lat), "galactic"
    )


@dataclass
class LyndsBright(NebulaCatalogue):
    """The bright nebulae of Lynds."""

    source: Source = BRIGHT_SOURCE
    path: Path = BRIGHT_PATH

    def stage(self) -> Staged:
        lines = [line.ljust(68) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 2, 5) for line in lines]
        ra, dec = _galactic(lines, (7, 12), (14, 19))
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
        ra, dec = _galactic(lines, (23, 28), (30, 35))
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
