"""The galaxy passes of the star ingest and the tree that links them.

`nuclei` reads the galaxy centres before the Gaia passes, so that the Gaia
rows at a centre never stage. `add_passes` runs the passes of CATALOGUES
after the galaxy list, in their order, and adds the tree extension.
"""

from collections.abc import Iterable, Sequence
from typing import Protocol

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.literature import GALAXIES
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.nuclei import Nuclei
from space_map_data.extrasolar.galaxies.tree import (
    GalaxyTreeExtension,
    Parents,
    Systems,
)
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST


class Catalogue(Protocol):
    """A catalogue of galaxies, groups or star clusters."""

    source: Source

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        """ICRS ra and dec in deg of the centre of each galaxy. A catalogue of
        groups or clusters gives none."""
        ...

    def batches(self) -> Iterable[pa.Table]:
        """The pass rows."""
        ...

    def parents(self) -> list[Parents]:
        """The parents of the rows, read after `batches`."""
        ...


CATALOGUES: tuple[Catalogue, ...] = ()


def nuclei(catalogues: Sequence[Catalogue] = CATALOGUES) -> Nuclei:
    """The centres of the galaxies of `catalogues`. The galaxy list is not
    among them: the Milky Way's point is no nucleus."""
    found = [catalogue.centres() for catalogue in catalogues]
    ra = np.concatenate([np.zeros(0), *(ra for ra, _ in found)])
    dec = np.concatenate([np.zeros(0), *(dec for _, dec in found)])
    return Nuclei(ra, dec)


def add_passes(
    run: IngestRun,
    complete: bool,
    nuclei: Nuclei,
    systems: Systems | None = None,
    catalogues: Sequence[Catalogue] = CATALOGUES,
) -> GalaxyTreeExtension:
    """Run the catalogue passes and add the tree extension, after the pass of
    the galaxy list."""
    parents: list[Parents] = []
    for catalogue in catalogues:
        run.add(catalogue.source, catalogue.batches(), complete)
        parents += catalogue.parents()
    (home,) = [key for key, galaxy in GALAXIES.items() if galaxy.holds_sun]
    tree = GalaxyTreeExtension(
        (GALAXY_LIST, *(catalogue.source for catalogue in catalogues)),
        parents,
        systems,
        (GALAXY_LIST.catalogue, GALAXY_LIST.release, home),
        nuclei.counts,
    )
    run.extend(tree)
    return tree
