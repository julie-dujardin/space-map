"""The outer halo globular clusters of M 31 of Huxor et al. 2014.

The paper (MNRAS 442, 2165) publishes its tables only in its LaTeX source
(arXiv:1404.5807v2). Table 1 gives the J2000 position of each globular
cluster that it found in the PAndAS survey, PAndAS-01 to PAndAS-59, and of
two candidates (PAndAS-Cand-01 and -02), each a "cluster or distant
galaxy", which are left out. The host is M 31, whose distance places the
clusters. The photometric table is not read: its magnitudes are absolute,
and the paper calls most of its half-light radii upper limits.

Licence: none stated. arXiv distributes the source under its non-exclusive
distribution licence. Its makers in Germany, the UK and France make it
non-commercial.
"""

import logging
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters import rows as cluster_rows
from space_map_data.extrasolar.clusters.rows import (
    GLOBULAR,
    M31,
    ClusterCatalogue,
    Staged,
)
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.tables import HUXOR
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = (
    SOURCES_CATALOGUES_DIR / "star-clusters" / "huxor-2014" / "arxiv-1404.5807v2.tar.gz"
)
SOURCE = cluster_rows.source(HUXOR, "huxor", "2014")
CAPTION = "Locations of newly-discovered PAndAS GCs."
CANDIDATE = "PAndAS-Cand-"
_TABLE = re.compile(r"\\begin\{table\}.*?\\end\{table\}", re.DOTALL)
# A row of Table 1: the id, then RA and Dec in sexagesimal parts apart by
# spaces, then the projected radius. The rows sit between the table's last
# two rules.
_ROW = re.compile(r"^\s*(PAndAS-[\w-]+)\s*&\s*([\d.\s]+?)\s*&\s*([+-][\d.\s]+?)\s*&")


def table_1(path: Path) -> list[tuple[str, str, str]]:
    """The id, RA and Dec of each row of Table 1 in the arXiv source `path`."""
    texts = []
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            source = (
                archive.extractfile(member) if member.name.endswith(".tex") else None
            )
            if source is not None:
                texts.append(source.read().decode("latin-1"))
    tables = [
        table for text in texts for table in _TABLE.findall(text) if CAPTION in table
    ]
    if len(tables) != 1:
        raise ValueError(f"{path}: {len(tables)} tables hold {CAPTION!r}")
    found = []
    for line in tables[0].split(r"\hline")[-2].splitlines():
        if not line.strip():
            continue
        row = _ROW.match(line)
        if row is None:
            raise ValueError(f"{path}: a row of {CAPTION!r} does not parse: {line!r}")
        found.append((row[1], row[2], row[3]))
    if not found:
        raise ValueError(f"{path}: no rows in {CAPTION!r}")
    return found


@dataclass
class Huxor(ClusterCatalogue):
    """The globular clusters of M 31's outer halo that PAndAS found."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        found = table_1(self.path)
        kept = [row for row in found if not row[0].startswith(CANDIDATE)]
        logger.info(
            "Huxor 2014: %d of %d rows are globular clusters, the rest candidates",
            len(kept),
            len(found),
        )
        n = len(kept)
        ids = [name for name, _, _ in kept]
        ra = np.array([rows.degrees(text, hours=True) for _, text, _ in kept])
        dec = np.array([rows.degrees(text, hours=False) for _, _, text in kept])
        classes = [GLOBULAR] * n
        table = rows.staged(
            self.source,
            {
                "catalogue_id": ids,
                "mint": np.ones(n, bool),
                "match_ra": ra,
                "match_dec": dec,
                "class": classes,
                "ra": ra,
                "dec": dec,
            },
            [[name] for name in ids],
            ids,
        )
        return Staged(
            table,
            cluster_rows.astrometry(
                ra, dec, np.full(n, np.nan), classes, hosts=[M31] * n
            ),
            [None] * n,
            [M31] * n,
        )
