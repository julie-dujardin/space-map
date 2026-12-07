"""The bars of the NGC and IC galaxies in OpenNGC, as a galaxy source.

OpenNGC (Verga, release v20260501) lists the objects of the NGC and IC and
of its addendum, with the Hubble type of a galaxy from HyperLEDA. A row of
type G (one galaxy) gives `bar` from the family of its Hubble type
(`families.bar_of_type`): true for SB, SAB, IB or IAB, false for SA or IA.
HyperLEDA writes no family for most galaxies (Sb), and such a type gives null.

A row finds its galaxy by its PGC number (`Identifiers`), else by its names
(its designation and its Messier number), else within RADIUS of its position
(`centres.py`).

Licence: CC BY-SA 4.0, in part from HyperLEDA, whose data are for
non-commercial use (`galaxies` manifest).
"""

import csv
import io
import re
import tarfile
from pathlib import Path

import numpy as np

from space_map_data.constants.galaxies.families import bar_of_type
from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.tables import OPENNGC_GALAXIES
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "openngc" / "OpenNGC-v20260501.tar.gz"
FILES = ("NGC.csv", "addendum.csv")
GALAXY = "G"
# arcsec.
RADIUS = 10.0
_PGC = re.compile(r"\bPGC 0*(\d+)\b")


def _degrees(text: str, hours: bool) -> float:
    """The degrees of a sexagesimal position, NaN for none."""
    if not text:
        return np.nan
    sign = -1.0 if text.startswith("-") else 1.0
    a, b, c = (float(v) for v in text.lstrip("+-").split(":"))
    return sign * (a + b / 60 + c / 3600) * (15 if hours else 1)


def galaxies(path: Path = PATH) -> list[dict[str, str]]:
    """The rows of type G of the database files."""
    found = []
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            if Path(member.name).name not in FILES:
                continue
            given = archive.extractfile(member)
            if given is None:
                raise ValueError(f"{path}: {member.name} is not a file")
            text = io.TextIOWrapper(given, encoding="utf-8")
            found += [
                row
                for row in csv.DictReader(text, delimiter=";")
                if row["Type"] == GALAXY
            ]
    return found


def read(path: Path = PATH) -> Listed:
    found = galaxies(path)
    pgc = [_PGC.search(row["Identifiers"]) for row in found]
    return Listed(
        ids=[row["Name"] for row in found],
        ra=np.array([_degrees(row["RA"], True) for row in found]),
        dec=np.array([_degrees(row["Dec"], False) for row in found]),
        values={
            "bar": np.array(
                [bar_of_type(row["Hubble"]) for row in found],
                object,
            )
        },
        names=[
            [row["Name"], *([f"M {int(row['M'])}"] if row["M"] else [])]
            for row in found
        ],
        pgc=np.array([int(m[1]) if m else 0 for m in pgc], np.int64),
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(OPENNGC_GALAXIES), lambda: read(path), found, RADIUS)
