"""The dust distances of dark and molecular clouds (Zucker et al.).

- Zucker et al. 2020, the handbook (`zucker-2020`): the distance of each
  sightline toward a cloud, its 16th, 50th and 84th percentiles in pc. A
  cloud of several sightlines spans a range of distances, so only a cloud of
  one sightline is read: d50, with half the 16–84 span and the systematic
  error added in quadrature, as Table A.1 note 4 says. The systematic error
  is 5% of the distance, 10% beyond 1.5 kpc; the 7% of the Chamaeleon, Lupus
  and Corona Australis clouds does not apply, as none has one sightline. A
  sightline that is not new (`New_Sightline?` 0) is Zucker et al. 2019's,
  which the reference column credits.
- Zucker et al. 2019, table 1 (`zucker-2019`): the average distance of each
  local complex with its statistical and systematic errors, added in
  quadrature.

The names are those of the papers (`L1634`, `LBN991`, `Sh2-232`,
`Cepheus_Near`, `Ophiuchus_L1688`). Lynds, LBN, Sharpless and Barnard
numbers, alone or as the part after `_`, become the catalogue names of those
lists.
"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows, values
from space_map_data.extrasolar.nebulae.match import CLOUDS
from space_map_data.extrasolar.nebulae.values import Given, NebulaValues
from space_map_data.extrasolar.tables import ZUCKER_2019, ZUCKER_2020

ZUCKER_2019_BIBCODE = "2019ApJ...879..125Z"
# The systematic error of Zucker et al. 2020, and the distance (pc) beyond
# which it doubles.
SYSTEMATIC = 0.05
FAR = 1500.0
HANDBOOK_PATH = rows.DIRECTORY / "zucker-2020" / "Handbook_Distances_Zucker2020.dat"
COMPLEXES_PATH = rows.DIRECTORY / "zucker-2019" / "Table1_Machine_Readable.dat"
_SPELLINGS = (
    (re.compile(r"^L(\d+\w*)$"), r"LDN \1"),
    (re.compile(r"^LBN(\d+)$"), r"LBN \1"),
    (re.compile(r"^(?:Sh2-|S)(\d+)$"), r"Sh 2-\1"),
    (re.compile(r"^B(\d+)$"), r"Barnard \1"),
)


def names(given: str) -> list[str]:
    """The names of a cloud of the papers: the catalogue names of the whole
    and of each part after `_`, then the paper's own."""
    found = [
        pattern.sub(replacement, part)
        for part in dict.fromkeys([given, *given.split("_")[1:]])
        for pattern, replacement in _SPELLINGS
        if pattern.match(part)
    ]
    return [*found, given.replace("_", " ")]


def _table(path: Path, separator: str | None) -> list[dict[str, str]]:
    lines = rows.read_lines(path)
    header = lines[0].split(separator)
    return [dict(zip(header, line.split(separator))) for line in lines[1:]]


ZUCKER_2020_SOURCE = values.source(ZUCKER_2020, "zucker-2020", "handbook")


@dataclass
class Zucker2020(NebulaValues):
    source: Source = ZUCKER_2020_SOURCE
    classes: tuple[str, ...] = tuple(sorted(CLOUDS))
    path: Path = HANDBOOK_PATH

    def read(self) -> Given:
        found = _table(self.path, None)
        sightlines = Counter(r["name"] for r in found)
        found = [r for r in found if sightlines[r["name"]] == 1]
        d16, d50, d84 = (
            np.array([float(r[k]) for r in found]) for k in ("d16", "d50", "d84")
        )
        systematic = np.where(d50 > FAR, 2 * SYSTEMATIC, SYSTEMATIC) * d50
        n = len(found)
        return Given(
            [r["name"] for r in found],
            [names(r["name"]) for r in found],
            {
                "distance": d50,
                "distance_error": np.hypot((d84 - d16) / 2, systematic),
                "distance_method": ["dust"] * n,
                "distance_low_accuracy": [False] * n,
                "distance_reference": [
                    None if r["New_Sightline?"] == "1" else ZUCKER_2019_BIBCODE
                    for r in found
                ],
            },
        )


ZUCKER_2019_SOURCE = values.source(ZUCKER_2019, "zucker-2019", "table1")


@dataclass
class Zucker2019(NebulaValues):
    source: Source = ZUCKER_2019_SOURCE
    classes: tuple[str, ...] = tuple(sorted(CLOUDS))
    path: Path = COMPLEXES_PATH

    def read(self) -> Given:
        found = _table(self.path, "\t")
        n = len(found)
        return Given(
            [r["name"] for r in found],
            [names(r["name"]) for r in found],
            {
                "distance": np.array([float(r["d_avg"]) for r in found]),
                "distance_error": np.hypot(
                    [float(r["d_error_stat"]) for r in found],
                    [float(r["d_error_sys"]) for r in found],
                ),
                "distance_method": ["dust"] * n,
                "distance_low_accuracy": [False] * n,
            },
        )
