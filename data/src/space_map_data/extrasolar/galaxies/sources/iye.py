"""The near sides of spiral discs, as a galaxy source.

Iye et al. 2019 (ApJ 886, 133; tables of the 2024 erratum, VizieR
J/ApJ/886/133) give the side of 555 spiral discs that is nearer to us, as
an intercardinal direction on the sky (N, NE, E ...). The dust lanes look
darker and redder on the near side. Their tables:

- figure8 (146), figure10 (63) and figure11 (25): the dark side is seen.
- figure9 (321): the dark side is inferred from the approaching side and the
  winding of the arms, by the rule that arms trail. In figure8 all 146
  galaxies follow that rule.

A side that the table marks uncertain gives nothing (4 rows).

Each row gives `near_side`, the direction in deg east of north, and
`near_side_inferred`, true for figure9. A row claims the PGC numbers and the
SIMBAD oid of the object of its name, as the kinematics tables do
(`kinematics.NamedValues`).

Licence (`galaxy-structure` manifest): none stated. The makers are in Japan,
outside any database right, so `open` (`catalogues.check_makers`).
"""

from pathlib import Path
from typing import NamedTuple

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.sources.kinematics import (
    ROOT,
    NamedValues,
    named_source,
)
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.sources.salo import vizier_rows
from space_map_data.extrasolar.tables import IYE_2019

# The tables, with whether each infers the dark side.
TABLES = (
    ("figure8.tsv", False),
    ("figure10.tsv", False),
    ("figure11.tsv", False),
    ("figure9.tsv", True),
)


class NearSide(NamedTuple):
    name: str
    ra: float
    dec: float
    near_side: float
    near_side_inferred: bool


def near_sides(root: Path) -> list[NearSide]:
    """The rows of the four tables under `root`. A side that the table marks
    uncertain (`?`, `W?`) gives no row."""
    return [
        NearSide(name, float(ra), float(dec), sky.COMPASS[dark.upper()], inferred)
        for file, inferred in TABLES
        for name, dark, ra, dec in vizier_rows(
            root / file, ["ID", "Dark", "_RA", "_DE"]
        )
        if dark.upper() in sky.COMPASS
    ]


def iye(places: Places, root: Path = ROOT) -> NamedValues:
    return NamedValues(
        named_source(IYE_2019),
        root / "iye-2019",
        near_sides,
        ("near_side", "near_side_inferred"),
        places=places,
    )
