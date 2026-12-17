"""Dobashi et al. 2005's atlas and catalogue of dark clouds (VII/244A).

The clouds come from star counts on the Digitized Sky Survey at |b| ≤ 40°,
in two maps: `hclumps.dat` at 6′ resolution (H clouds) and `lclumps.dat` at
18′ (L clouds). Each file holds the clouds and the clumps inside them; a
clump row has a clump number ("P1") and is a part of its cloud, so only the
2,448 clouds are read, keyed by their designation ("H2", "L1"). A row
gives the Galactic centre to 0.01°, the extents in l and b, the area in
deg² and the peak A_V. `hassoc.dat` and `lassoc.dat` list the known dark
clouds in each cloud and clump, from Dutra & Bica 2002's list; one entry is
one known cloud, with one or more names. A cloud reads the entries of its
own line and of its clump at the same position. Its name is a name of words
("Coalsack", "Lupus I"), not a designation or a label ("CO Cloud A"), of an
entry with no LDN or Barnard number: such an entry is a smaller cloud
("Northern Coalsack, LDN906") that the LDN and Barnard passes hold. Dutra &
Bica's sizes (J/A+A/383/631) check a name against the cloud's extent
(`_fits`). Of a name and a longer one that starts with it, the shorter
counts; a dark-cloud ("DN") name wins over a CO one. A cloud with one name
left takes it.

Licence: none stated. Cite Dobashi et al. 2005, PASJ 57, S1, and for the
sizes Dutra & Bica 2002, A&A 383, 631.
"""

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import DARK, SIZE_RATIO
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import DOBASHI

DIRECTORY = rows.DIRECTORY / "dobashi-2005"
DUTRA_BICA_PATH = rows.DIRECTORY / "dutra-bica-2002" / "cdn.tsv"
SOURCE = rows.source(DOBASHI, "tgu", "dobashi-2005")
# deg. Half the resolution of each map.
POSITION_ERROR = {"H": 3.0 / 60, "L": 9.0 / 60}
_WORDS = re.compile(r"[A-Za-z' -]*[a-z][A-Za-z' -]*")
_LYNDS_OR_BARNARD = re.compile(r"(LDN|B)\d")
# Words that say what kind of cloud a name is, not which one.
_KIND_WORDS = frozenset({"CO", "DN", "Cloud", "Clouds", "Complex", "Dark", "Nebula"})


def cloud_names(directory: Path, dutra_bica: Path) -> dict[str, str]:
    """The name of each cloud from the known clouds that it holds."""
    centred: dict[str, str] = {}
    # deg. The geometric mean of the extents in l and b.
    extent: dict[str, float] = {}
    position: dict[str, str] = {}
    for name in ("hclumps.dat", "lclumps.dat"):
        for line in rows.read_lines(directory / name):
            cloud, clump = field_of(line, 1, 5), field_of(line, 11, 14)
            at = field_of(line, 16, 28)
            if not clump:
                position[cloud] = at
                extent[cloud] = math.sqrt(
                    rows.number(field_of(line, 30, 34))
                    * rows.number(field_of(line, 36, 40))
                )
            elif at == position[cloud]:
                centred.setdefault(cloud, clump)
    sizes = _dutra_bica_sizes(dutra_bica)
    found: dict[str, list[str]] = {}
    for name in ("hassoc.dat", "lassoc.dat"):
        for line in rows.read_lines(directory / name):
            cloud, clump = field_of(line, 1, 5), field_of(line, 6, 9)
            names = [n.strip() for n in field_of(line, 16, 94).split(",")]
            words = [n for n in names if _WORDS.fullmatch(n) and not _is_label(n)]
            given = found.setdefault(cloud, [])
            if (
                words
                and clump in ("", centred.get(cloud))
                and not any(_LYNDS_OR_BARNARD.match(n) for n in names)
                and words[0] not in given
                and _fits(words[0], extent[cloud], sizes)
            ):
                given.append(words[0])
    return {
        cloud: kept[0]
        for cloud, given in found.items()
        if len(kept := _kept(given)) == 1
    }


def _dutra_bica_sizes(path: Path) -> dict[str, float | None]:
    """deg. The geometric mean of the axes of each name; None for a name of
    two rows."""
    table = read_asu_tsv(
        path, {"MajAxis": "major", "MinAxis": "minor", "Names": "names"}
    ).to_pylist()
    sizes: dict[str, float | None] = {}
    for row in table:
        size = math.sqrt(float(row["major"]) * float(row["minor"])) / 60
        for name in row["names"].split(","):
            sizes[name] = None if name in sizes else size
    return sizes


def _is_label(name: str) -> bool:
    return all(word in _KIND_WORDS or len(word) == 1 for word in name.split())


def _fits(name: str, extent: float, sizes: dict[str, float | None]) -> bool:
    """Whether a cloud of this extent can take the name. A much smaller named
    cloud is a part of it. A complex is a group of clouds, so its name needs
    a size, and a cloud much smaller than it is one of its members."""
    complex_ = "Complex" in name.split()
    size = sizes.get(name)
    if size is None:
        return not complex_
    return size * SIZE_RATIO >= extent and (not complex_ or size <= SIZE_RATIO * extent)


def _kept(names: list[str]) -> list[str]:
    """The names left once a longer name that starts with another and a CO
    name beside a DN one are dropped."""
    names = [n for n in names if not any(n != o and n.startswith(o) for o in names)]
    if any("DN" in n.split() for n in names):
        names = [n for n in names if "CO" not in n.split()]
    return names


@dataclass
class Dobashi(NebulaCatalogue):
    """The dark clouds of Dobashi et al."""

    source: Source = SOURCE
    directory: Path = DIRECTORY
    dutra_bica: Path = DUTRA_BICA_PATH

    def stage(self) -> Staged:
        lines = [
            line.ljust(88)
            for name in ("hclumps.dat", "lclumps.dat")
            for line in rows.read_lines(self.directory / name)
            if not field_of(line, 11, 14)
        ]
        ids = [field_of(line, 1, 5) for line in lines]
        ra, dec = rows.icrs_of(
            rows.numbers(lines, 16, 21), rows.numbers(lines, 23, 28), "galactic"
        )
        area = rows.numbers(lines, 42, 49)
        named = cloud_names(self.directory, self.dutra_bica)
        return rows.staged(
            self.source,
            ids,
            ra,
            dec,
            rows.area_radius(area),
            np.array([POSITION_ERROR[i[0]] for i in ids]),
            DARK,
            {"area": area, "peak_extinction": rows.numbers(lines, 51, 54)},
            [[*([named[i]] if i in named else []), f"TGU {i}"] for i in ids],
        )
