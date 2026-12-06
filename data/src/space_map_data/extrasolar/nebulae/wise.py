"""The WISE catalog of Galactic H II regions, V3.0 (Anderson et al.).

`WISE_HII_V3.0.csv` holds one row per region, keyed by its WISE name
("G000.003+00.127"). `Catalog` says what the region is: K (known, an
ionised-gas line detected), G (group, in a complex with a known region),
C (candidate) or Q (radio quiet). Only K and G are read; C and Q wait. The
J2000 centre is in deg, the radius of the mid-infrared shell in arcsec.
`All_Names` lists the region's names, joined by `;`, a name of a
complex on each of its regions: Sharpless regions as
`S17`, RCW regions as `RCW138`, NGC, IC and Messier numbers, and survey
names. The distance is in kpc with its error, `DMethod` saying how: a maser
parallax, a velocity through a rotation curve (`…/Kinematic`, marked low
accuracy), or the distance of a complex that holds the region (`Cygnus`,
`Sgr E`). `DAuthor` names the work of a distance in words ("Anderson &
Bania (2009a)"), which the reference column holds as written; `WISE Catalog`
is the catalog's own distance.

Licence: none stated; the page asks for no credit. Cite Anderson et al.
2014, ApJS 212, 1.
"""

import csv
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import HII
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.tables import WISE_HII

PATH = rows.DIRECTORY / "wise-hii" / "WISE_HII_V3.0.csv"
SOURCE = rows.source(WISE_HII, "wise-hii", "v3.0")
READ = frozenset({"K", "G"})
# The `DAuthor` of the catalog's own distances.
OWN = "WISE Catalog"
# deg. The centre of the shell on the WISE images.
POSITION_ERROR = 10.0 / 3600
# The spellings of the catalogues that SIMBAD names otherwise.
_SPELLINGS = (
    (re.compile(r"^S(\d+)$"), r"Sh 2-\1"),
    (re.compile(r"^(RCW|NGC|IC|M)(\d+)$"), r"\1 \2"),
)


CLASSIC = ("Sh 2-", "RCW ", "NGC ", "IC ", "M ")


def name(given: str) -> str:
    for pattern, replacement in _SPELLINGS:
        if pattern.match(given):
            return pattern.sub(replacement, given)
    return given


def method(given: str) -> str | None:
    """The `distance_method` of a `DMethod`."""
    if not given:
        return None
    if given == "Parallax":
        return "parallax"
    if given.endswith("/Kinematic"):
        return "kinematic"
    return "association"


def _float(text: str) -> float:
    return float(text) if text else np.nan


@dataclass
class Wise(NebulaCatalogue):
    """The known and group H II regions of the WISE catalog."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        with self.path.open(newline="", encoding="utf-8") as handle:
            found = [r for r in csv.DictReader(handle) if r["Catalog"] in READ]
        ids = [r["WISE_Name"] for r in found]
        given = [
            [name(n) for n in dict.fromkeys(r["All_Names"].split(";")) if n and n != i]
            for r, i in zip(found, ids, strict=True)
        ]
        # A name on several rows names the complex that holds them.
        rows_of = Counter(n for names_ in given for n in names_)
        given = [[n for n in names_ if rows_of[n] == 1] for names_ in given]
        # The first classic name names the region, else the WISE name.
        names = [
            [
                *(n for n in names_ if n.startswith(CLASSIC)),
                f"WISE {i}",
                *(n for n in names_ if not n.startswith(CLASSIC)),
                f"[ABB2014] WISE {i}",
            ]
            for names_, i in zip(given, ids, strict=True)
        ]
        radius = np.array([_float(r["Radius"]) for r in found])
        distance = np.array([_float(r["Distance"]) for r in found]) * rows.PC_PER_KPC
        error = np.array([_float(r["e_Distance"]) for r in found]) * rows.PC_PER_KPC
        methods = [
            method(r["DMethod"]) if np.isfinite(d) else None
            for r, d in zip(found, distance, strict=True)
        ]
        return rows.staged(
            self.source,
            ids,
            np.array([_float(r["RA (J2000)"]) for r in found]),
            np.array([_float(r["Dec (J2000)"]) for r in found]),
            radius / rows.ARCSEC_PER_DEG,
            POSITION_ERROR,
            HII,
            {
                "radius": radius,
                "distance": distance,
                "distance_error": np.where(np.isfinite(distance), error, np.nan),
                "distance_method": methods,
                "distance_low_accuracy": [
                    m == "kinematic" if m else None for m in methods
                ],
                "distance_reference": [
                    r["DAuthor"] if m and r["DAuthor"] not in ("", OWN) else None
                    for r, m in zip(found, methods, strict=True)
                ],
            },
            names,
        )
