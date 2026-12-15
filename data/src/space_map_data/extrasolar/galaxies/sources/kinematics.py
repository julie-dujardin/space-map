"""The orientation of galaxy discs from their HI kinematics, as galaxy sources.

A tilted-ring model fits the HI velocity field of a disc in rings. The mean
inclination and position angle of the rings give the disc's tilt from the
motion of its gas, not from the shape of its light, so bars, arms and the
bulge do not bias them. Two catalogues give them:

- de Blok et al. 2008 (AJ 136, 2648), THINGS: the table "Tilted-ring model
  parameters of the THINGS galaxies" in the paper's LaTeX source, 19 discs.
- Oh et al. 2015 (AJ 149, 180), LITTLE THINGS: table `galaxies`, 26 dwarfs.

Each row gives:

- `kinematic_inclination`: the mean inclination of the rings, deg from
  face-on.
- `kinematic_position_angle`: the mean position angle of the receding half
  of the major axis, deg east of north, 0 to 360.

A row claims the PGC numbers and the SIMBAD oid of the object of its name,
within the link radius of its centre (`Idents.link`). So it adds its values
to a galaxy that the catalogues placed, and it never makes one. A row is
dropped, and logged, when HECATE or Cosmicflows-4 puts a PGC number of its
object farther than LINK_RADIUS from its centre (`places.Places.farthest`):
the tables give no extent of the disc.

Licences (`galaxy-structure` manifest): de Blok et al. come from arXiv
under its non-exclusive distribution licence, so `non-commercial`; Oh et
al.'s VizieR table asks only for a citation, so `open`.
"""

import logging
import re
import tarfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    LINK_RADIUS,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.sources.salo import vizier_rows
from space_map_data.extrasolar.galaxies.tree import Parents
from space_map_data.extrasolar.tables import DE_BLOK_2008, OH_2015, REDSHIFT_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

ROOT = SOURCES_CATALOGUES_DIR / "galaxy-structure"
DE_BLOK_TABLE = "Tilted-ring model parameters of the THINGS galaxies"


class Disc(NamedTuple):
    """One galaxy's rings: its name, centre (deg), inclination and the
    position angle of its receding side (deg)."""

    name: str
    ra: float
    dec: float
    inclination: float
    position_angle: float


def _sexagesimal(hours: str, degrees: str) -> tuple[float, float]:
    h, m, s = (float(v) for v in hours.split())
    sign = -1.0 if degrees.lstrip().startswith("-") else 1.0
    d, dm, ds = (abs(float(v)) for v in degrees.split())
    return 15 * (h + m / 60 + s / 3600), sign * (d + dm / 60 + ds / 3600)


def de_blok_discs(path: Path) -> list[Disc]:
    """The rows of de Blok et al.'s tilted-ring table, read from the LaTeX
    of the arXiv source (`path`, its tar.gz)."""
    with tarfile.open(path) as archive:
        member = next(m for m in archive.getmembers() if m.name.endswith(".tex"))
        source = archive.extractfile(member)
        if source is None:
            raise ValueError(f"{path}: {member.name} is not a file")
        text = source.read().decode("latin-1")
    start = text.index(DE_BLOK_TABLE)
    body = text[text.index(r"\startdata", start) : text.index(r"\enddata", start)]
    discs = []
    for line in body.splitlines()[1:]:
        cells = [c.strip() for c in line.rstrip().rstrip("\\").split("&")]
        if len(cells) != 8:
            continue
        ra, dec = _sexagesimal(cells[1], cells[2].replace("--", "-"))
        discs.append(Disc(cells[0], ra, dec, float(cells[6]), float(cells[7])))
    return discs


def little_things_discs(path: Path) -> list[Disc]:
    """The rows of Oh et al.'s table `galaxies` (a VizieR TSV)."""
    return [
        Disc(re.sub("_+", " ", name), *_sexagesimal(ra, dec), float(i), float(pa_))
        for name, ra, dec, pa_, i in vizier_rows(
            path, ["Name", "RAJ2000", "DEJ2000", "PA", "i"]
        )
    ]


def named_source(name: str) -> Source:
    return Source(
        name=name,
        catalogue=name,
        release="name",
        home=REDSHIFT_TABLE,
        permanent=False,
        labels=True,
    )


@dataclass
class NamedValues:
    """The rows of a table of named galaxies (`read`): each a name, a centre
    (deg) and the values of `columns`."""

    source: Source
    path: Path
    read: Callable[[Path], Sequence[tuple]]
    columns: tuple[str, ...] = ("kinematic_inclination", "kinematic_position_angle")
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)

    def names(self) -> pa.Array:
        return pa.array([row[0] for row in self.read(self.path)], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = self.read(self.path)
        names = [row[0] for row in found]
        ra, dec = (np.array([row[k] for row in found], float) for k in (1, 2))
        linked = idents.link(
            self.source.name,
            names,
            pa.array([[n] for n in names], pa.list_(pa.string())),
            ra,
            dec,
            np.full(len(names), np.nan),
        )
        lost = np.flatnonzero(linked.oid == 0)
        if lost.size:
            logger.warning(
                "%s: %d of %d galaxies link no SIMBAD galaxy, so they add nothing: %s",
                self.source.name,
                lost.size,
                len(names),
                ", ".join(names[at] for at in lost),
            )
        apart = self.places.farthest(ra, dec, linked.links)
        far = apart > LINK_RADIUS
        if far.any():
            logger.warning(
                "%s: a catalogue puts %d galaxies farther than %.0f″ from their"
                " rows, so they add nothing: %s",
                self.source.name,
                int(far.sum()),
                LINK_RADIUS,
                ", ".join(
                    f"{names[at]} {apart[at]:.0f}″" for at in np.flatnonzero(far)
                ),
            )
        linked_rows = linked.oid != 0
        logger.info(
            "%s: no catalogue gives a PGC place to %d linked galaxies, so their"
            " position is not checked",
            self.source.name,
            int((linked_rows & np.isnan(apart)).sum()),
        )
        keep = np.flatnonzero(linked_rows & ~far)
        logger.info("%s: %d galaxies", self.source.name, keep.size)
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": [names[at] for at in keep],
                    "mint": np.zeros(keep.size, bool),
                    "match_ra": ra[keep],
                    "match_dec": dec[keep],
                    "claims": linked.links.take(pa.array(keep)),
                    **{
                        column: [found[at][3 + k] for at in keep]
                        for k, column in enumerate(self.columns)
                    },
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []


def de_blok(places: Places, root: Path = ROOT) -> NamedValues:
    return NamedValues(
        named_source(DE_BLOK_2008),
        root / "de-blok-2008" / "arxiv-0810.2100.tar.gz",
        de_blok_discs,
        places=places,
    )


def little_things(places: Places, root: Path = ROOT) -> NamedValues:
    return NamedValues(
        named_source(OH_2015),
        root / "oh-2015" / "galaxies.tsv",
        little_things_discs,
        places=places,
    )
