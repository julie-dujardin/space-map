"""The parts of nebulae that no nebula catalogue lists, from OpenNGC.

The Veil's NGC 6974 and 6979, the Rosette's NGC 2237 and 2246 and the
Eagle's IC 4703 are in no catalogue of the passes before. OpenNGC
(`NGC.csv` of the release archive, the one that the galaxy code downloads)
gives each its position and, for some, its axes in arcmin. The pass reads the
rows of every part name, so a part that another catalogue made takes this
row by its name (`match.py`). The class is that of OpenNGC's type.

Licence: CC BY-SA 4.0, built in part from HyperLEDA (non-commercial). Cite
M. Verga, OpenNGC, https://github.com/mattiaverga/OpenNGC.
"""

import csv
import io
import re
import tarfile
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import HII, NEBULA, REMNANT
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.tables import OPENNGC_PARTS
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "openngc"
RELEASE = "v20260501"
PATH = DIRECTORY / f"OpenNGC-{RELEASE}.tar.gz"
CLASSES = {"SNR": REMNANT, "HII": HII, "Neb": NEBULA}
# OpenNGC's types of a nebula, a cluster with one included.
NEBULA_TYPES = frozenset({"PN", "HII", "DrkN", "EmN", "Neb", "RfN", "SNR", "Cl+N"})
# deg. OpenNGC gives positions to 0.01 s and 0.1″.
POSITION_ERROR = 1.0 / 3600
_NAME = re.compile(r"^(NGC|IC)0*(\d+)$")


def _degrees(text: str, hours: bool) -> float:
    parts = [float(p) for p in text.lstrip("+-").split(":")]
    value = rows.sexagesimal(*parts) * (15 if hours else 1)
    return -value if text.startswith("-") else value


class Listed(NamedTuple):
    """An object of OpenNGC."""

    type: str
    # deg.
    ra: float
    dec: float
    # arcmin, NaN where not given.
    major_axis: float
    minor_axis: float
    position_angle: float


def read(path: Path = PATH) -> dict[str, Listed]:
    """The objects of `NGC.csv` that have a position, by name in SIMBAD's
    spelling ("NGC 2237")."""
    found = {}
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            if Path(member.name).name != "NGC.csv":
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            for row in csv.DictReader(
                io.TextIOWrapper(handle, encoding="utf-8"), delimiter=";"
            ):
                if row["RA"] and row["Dec"]:
                    found[_NAME.sub(r"\1 \2", row["Name"])] = Listed(
                        row["Type"],
                        _degrees(row["RA"], True),
                        _degrees(row["Dec"], False),
                        rows.number(row["MajAx"]),
                        rows.number(row["MinAx"]),
                        rows.number(row["PosAng"]),
                    )
    return found


OPEN_NGC_PARTS_SOURCE = rows.source(OPENNGC_PARTS, "openngc", RELEASE)


@dataclass
class OpenNgcParts(NebulaCatalogue):
    source: Source = OPEN_NGC_PARTS_SOURCE
    path: Path = PATH
    parts: Collection[str] = field(default_factory=tuple)

    def stage(self) -> Staged:
        found = [
            (name, given)
            for name, given in read(self.path).items()
            if name in self.parts and given.type in CLASSES
        ]
        major = np.array([g.major_axis for _, g in found]) * 60
        minor = np.array([g.minor_axis for _, g in found]) * 60
        return rows.staged(
            self.source,
            [name for name, _ in found],
            np.array([g.ra for _, g in found]),
            np.array([g.dec for _, g in found]),
            major / 2 / rows.ARCSEC_PER_DEG,
            POSITION_ERROR,
            [CLASSES[g.type] for _, g in found],
            {
                "major_axis": major,
                "minor_axis": np.where(np.isfinite(minor), minor, major),
                "position_angle": np.array([g.position_angle for _, g in found]),
            },
            [[name] for name, _ in found],
        )
