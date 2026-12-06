"""The distances of H II regions after the WISE catalog's, and the clusters
that ionise them.

- Reid et al. 2019, table 1 (`reid-2019`): the trigonometric parallax of a
  maser in mas, named by its other name (`OName`: NGC6334, W51M). The table
  compiles the parallaxes of the works in its `Ref` column (`refs.dat`), which
  the reference column holds. Reference 1, the BeSSeL Survey's unpublished
  data, is Reid's own. A parallax with an error over 20% is left out, as its
  inverse is no fair distance. The class filter keeps the masers of evolved
  stars (VY CMa, S Per) off the H II regions.
- Shen et al. 2025, table 2 (`shen-2025`): the distance of a WISE region from
  the Gaia DR3 parallaxes of its stars, in kpc with asymmetric errors. Every
  row is the paper's own (its Table 2 notes, col. 4). The remarks `maser` and
  `M22` only say that the literature has another distance of the region. An
  error of 0 is below the table's precision, so it is unknown.
- The ionising cluster: the open cluster of Hunt & Reffert, MOCAdb or UCC
  that a name of the H II region names, as NGC 346 or NGC 3603 name both.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.clusters.match import ClusterMatcher
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.tree import PARENTS
from space_map_data.extrasolar.nebulae import rows, values, wise
from space_map_data.extrasolar.nebulae.match import HII, NebulaMatcher
from space_map_data.extrasolar.nebulae.rows import field_of
from space_map_data.extrasolar.nebulae.values import Given, NebulaValues
from space_map_data.extrasolar.tables import CROSS_ID, REID_2019, SHEN_2025

REID_PATH = rows.DIRECTORY / "reid-2019" / "table1.dat"
REID_REFERENCES = rows.DIRECTORY / "reid-2019" / "refs.dat"
SHEN_PATH = rows.DIRECTORY / "shen-2025" / "table2.dat"
CLASSES = (HII,)
MAX_RELATIVE_ERROR = 0.2
_SURVEY = re.compile(r"^([A-Za-z]+)(\d.*)$")


def other_names(given: str) -> list[str]:
    """The names of a maser's other name: the WISE catalog's spelling, and
    the survey and number apart (W51M is W 51M)."""
    found = [wise.name(given)]
    split = _SURVEY.match(given)
    if split:
        found.append(f"{split[1]} {split[2]}")
    return list(dict.fromkeys(found))


REID_2019_SOURCE = values.source(REID_2019, "reid-2019", "table1")


@dataclass
class Reid2019(NebulaValues):
    source: Source = REID_2019_SOURCE
    classes: tuple[str, ...] = CLASSES
    path: Path = REID_PATH
    references: Path = REID_REFERENCES

    def read(self) -> Given:
        bibcodes = {
            field_of(line, 1, 2): field_of(line, 34, 52)
            for line in rows.read_lines(self.references)
        }
        lines = [
            line
            for line in rows.read_lines(self.path)
            if field_of(line, 16, 30)
            and rows.number(field_of(line, 69, 73))
            <= MAX_RELATIVE_ERROR * rows.number(field_of(line, 63, 67))
        ]
        parallax = rows.numbers(lines, 63, 67)
        error = rows.numbers(lines, 69, 73)
        n = len(lines)
        return Given(
            [field_of(line, 1, 13) for line in lines],
            [other_names(field_of(line, 16, 30)) for line in lines],
            {
                "distance": rows.PC_PER_KPC / parallax,
                "distance_error": rows.PC_PER_KPC * error / parallax**2,
                "distance_method": ["parallax"] * n,
                "distance_low_accuracy": [False] * n,
                "distance_reference": [
                    ";".join(
                        bibcodes[r.strip()]
                        for r in field_of(line, 119, 129).split(",")
                        if bibcodes.get(r.strip())
                    )
                    or None
                    for line in lines
                ],
            },
        )


SHEN_2025_SOURCE = values.source(SHEN_2025, "shen-2025", "table2")


@dataclass
class Shen2025(NebulaValues):
    source: Source = SHEN_2025_SOURCE
    classes: tuple[str, ...] = CLASSES
    path: Path = SHEN_PATH

    def read(self) -> Given:
        lines = [
            line
            for line in rows.read_lines(self.path)
            if np.isfinite(rows.number(field_of(line, 24, 28)))
        ]
        ids = [field_of(line, 1, 15) for line in lines]
        error = values.half_bounds(
            rows.numbers(lines, 30, 33), rows.numbers(lines, 35, 38)
        )
        n = len(lines)
        return Given(
            ids,
            [[f"WISE {i}"] for i in ids],
            {
                "distance": rows.numbers(lines, 24, 28) * rows.PC_PER_KPC,
                "distance_error": np.where(error > 0, error, np.nan) * rows.PC_PER_KPC,
                "distance_method": ["parallax"] * n,
                "distance_low_accuracy": [False] * n,
            },
        )


def ionising_clusters(
    matcher: NebulaMatcher,
    clusters: ClusterMatcher,
    catalogues: list[tuple[str, str]],
) -> pa.Table:
    """PARENTS rows from each H II region to the cluster of `catalogues` that
    one of its names names."""
    holders, targets = [], []
    for first, names in matcher.named(CLASSES):
        found = clusters.named(names, catalogues)
        if found is not None:
            holders.append(dict(zip(CROSS_ID.names, first)))
            targets.append(dict(zip(CROSS_ID.names, found)))
    return pa.table(
        [pa.array(holders, CROSS_ID), pa.array(targets, CROSS_ID)], schema=PARENTS
    )
