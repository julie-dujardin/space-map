"""Green's catalogue of Galactic supernova remnants, 2024 edition.

`snrs.dat` is fixed-width, one row per remnant, keyed by its Galactic
designation ("G074.0-08.5"). The J2000 position is "a point within the
boundary of the remnant", rounded more coarsely for the larger ones. The
size is in arcmin: one value is the diameter of the circle of the same area,
two are the axes of an ellipse with no position angle. The type is the
radio structure, a `?` after it where uncertain; a type of `?` alone is a
remnant of unknown structure. The 1 GHz flux density is in Jy,
with `>` for a lower limit. The names are those in common use; a name in
parentheses names a larger source that holds the remnant, and is no name
of the remnant.

Licence: none stated; "Copyright © D. A. Green 2024/2025". Cite Green 2025,
J. Astrophys. Astron. 46, 14.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import REMNANT
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import GREEN

PATH = rows.DIRECTORY / "green-2024" / "snrs.dat"
SOURCE = rows.source(GREEN, "green", "2024")
TYPES = {"S": "shell", "C": "composite", "F": "filled"}
# deg. The position is rounded to about an arcminute for small remnants.
POSITION_ERROR = 1.0 / 60
# A name of a part of the remnant ("Vela (XYZ)") keeps the name before it.
_QUALIFIER = re.compile(r"\s*\(.*\)$")


def names(designation: str, text: str) -> list[str]:
    """The remnant's names: its common names, then its SIMBAD designation."""
    found = []
    for name in (n.strip() for n in text.split(",")):
        if not name or name.startswith("("):
            continue
        found.append(_QUALIFIER.sub("", name))
    return [*found, f"SNR {designation}"]


@dataclass
class Green(NebulaCatalogue):
    """The supernova remnants of the Milky Way."""

    source: Source = SOURCE
    path: Path = PATH
    # SNRcat's table of remnants, which names their pulsars (`remnants.py`).
    pulsars: Path | None = None

    def stage(self) -> Staged:
        lines = [line.ljust(88) for line in rows.read_lines(self.path)]
        ra = np.array(
            [
                15
                * rows.sexagesimal(
                    *(
                        rows.number(field_of(line, a, b))
                        for a, b in ((14, 15), (17, 18), (20, 21))
                    )
                )
                for line in lines
            ]
        )
        dec = np.array(
            [
                (-1 if field_of(line, 24, 24) == "-" else 1)
                * rows.sexagesimal(
                    rows.number(field_of(line, 25, 26)),
                    rows.number(field_of(line, 28, 29)),
                    0,
                )
                for line in lines
            ]
        )
        major = rows.numbers(lines, 31, 35)
        minor = rows.numbers(lines, 37, 41)
        # One value is a round remnant's diameter.
        minor = np.where(np.isnan(minor), major, minor)
        types = [field_of(line, 44, 45) for line in lines]
        flux = rows.numbers(lines, 48, 53)
        ids = [field_of(line, 1, 11) for line in lines]
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            major / 2 / 60,
            POSITION_ERROR,
            REMNANT,
            {
                "major_axis": major * 60,
                "minor_axis": minor * 60,
                "morphology": [
                    TYPES[t[0]] + t[1:] if t[:1] in TYPES else None for t in types
                ],
                "flux_1ghz": flux,
                "flux_1ghz_lower_limit": [
                    None if np.isnan(f) else field_of(line, 47, 47) == ">"
                    for f, line in zip(flux, lines, strict=True)
                ],
                "spectral_index": rows.numbers(lines, 56, 59),
            },
            [
                names(id_, field_of(line, 63, 88))
                for id_, line in zip(ids, lines, strict=True)
            ],
        )
