"""Sharpless's second catalogue of H II regions, 1959 (VII/20).

`catalog.dat.gz` is fixed-width, one row per region, keyed by its Sh 2
number. CDS added the B1950 position. The size is the largest diameter in
arcmin. The form is 1 circular, 2 elliptical, 3 irregular; the structure
runs from 1 amorphous to 3 filamentary, the brightness from 1 faintest to
3 brightest.

Licence: none stated. Cite Sharpless 1959, ApJS 4, 257.
"""

from dataclasses import dataclass
from pathlib import Path

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import HII
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import SHARPLESS

PATH = rows.DIRECTORY / "sharpless-1959" / "catalog.dat.gz"
SOURCE = rows.source(SHARPLESS, "sh2", "1959")
FORMS = {"1": "circular", "2": "elliptical", "3": "irregular"}
# deg. A position measured on the Palomar prints.
POSITION_ERROR = 1.0 / 60


@dataclass
class Sharpless(NebulaCatalogue):
    """The H II regions of Sharpless."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        lines = [line.ljust(57) for line in rows.read_lines(self.path)]
        ids = [field_of(line, 1, 4) for line in lines]
        ra = rows.numbers(lines, 35, 36) * 15 + rows.numbers(lines, 37, 38) / 4
        ra += rows.numbers(lines, 39, 41) / 10 / 240
        sign = [-1 if field_of(line, 42, 42) == "-" else 1 for line in lines]
        dec = rows.numbers(lines, 43, 44) + rows.numbers(lines, 45, 46) / 60
        dec = (dec + rows.numbers(lines, 47, 48) / 3600) * sign
        ra, dec = rows.icrs_of(ra, dec, "fk4", "B1950")
        diameter = rows.numbers(lines, 49, 52)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            diameter / 2 / 60,
            POSITION_ERROR,
            HII,
            {
                "major_axis": diameter * 60,
                "morphology": [FORMS.get(field_of(line, 53, 53)) for line in lines],
                "morphology_detail": [
                    f"structure {field_of(line, 54, 54)}" for line in lines
                ],
                "brightness_class": [field_of(line, 55, 55) for line in lines],
            },
            [[f"Sh 2-{i}"] for i in ids],
        )
