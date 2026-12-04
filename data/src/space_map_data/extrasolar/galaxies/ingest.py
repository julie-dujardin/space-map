"""The galaxy passes of the star ingest and the tree that links them.

`nuclei` reads the galaxy centres before the Gaia passes, so that the Gaia
rows at a centre never stage. `add_passes` reads SIMBAD's identifiers of the
names that the catalogues and the Wikidata items give, runs the passes of
CATALOGUES after the galaxy list, in their order, and adds the tree
extension. The galaxy list gives the parents of its galaxies first. The
Wikidata rows of the galaxies go into the Wikidata pass, which runs later.
"""

from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.literature import GALAXIES, galaxy_qids
from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.items import item_rows, linked_oids
from space_map_data.extrasolar.galaxies.nuclei import Nuclei
from space_map_data.extrasolar.galaxies.sources.cosmicflows import (
    Cosmicflows4,
    Cosmicflows4Groups,
)
from space_map_data.extrasolar.galaxies.sources.lvdb import Lvdb
from space_map_data.extrasolar.galaxies.sources.lvg import Lvg
from space_map_data.extrasolar.galaxies.tree import (
    PARENTS,
    GalaxyTreeExtension,
    Parents,
    Systems,
    parent_links,
)
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST


class Catalogue(Protocol):
    """A catalogue of galaxies, groups or star clusters."""

    source: Source

    def names(self) -> pa.Array:
        """Every name that the catalogue looks up in SIMBAD."""
        ...

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        """ICRS ra and dec in deg of the centre of each galaxy. A catalogue of
        groups or clusters gives none."""
        ...

    def batches(self, idents: Idents) -> Iterable[pa.Table]:
        """The pass rows, linked through SIMBAD."""
        ...

    def parents(self) -> list[Parents]:
        """The parents of the rows, read after `batches`."""
        ...


CATALOGUES: tuple[Catalogue, ...] = (
    Lvdb(),
    Lvg(),
    Cosmicflows4(),
    Cosmicflows4Groups(),
)


class Passes(NamedTuple):
    tree: GalaxyTreeExtension
    # The rows of the Wikidata pass for the galaxies of the catalogues.
    items: pa.Table


def read_idents(names: pa.Array) -> Idents:
    return Idents.read(GALAXY_FAMILIES, names)


def nuclei(catalogues: Sequence[Catalogue] = CATALOGUES) -> Nuclei:
    """The centres of the galaxies of `catalogues`. The galaxy list is not
    among them: the Milky Way's point is no nucleus."""
    found = [catalogue.centres() for catalogue in catalogues]
    ra = np.concatenate([np.zeros(0), *(ra for ra, _ in found)])
    dec = np.concatenate([np.zeros(0), *(dec for _, dec in found)])
    return Nuclei(ra, dec)


def list_parents() -> Parents:
    """The parents that the galaxy list gives its galaxies."""
    tables = [
        parent_links(
            (GALAXY_LIST.catalogue, GALAXY_LIST.release),
            [key],
            galaxy.parent[:2],
            [galaxy.parent[2]],
        )
        for key, galaxy in GALAXIES.items()
        if galaxy.parent is not None
    ]
    return Parents(
        "galaxy list", pa.concat_tables(tables) if tables else PARENTS.empty_table()
    )


def add_passes(
    run: IngestRun,
    complete: bool,
    nuclei: Nuclei,
    systems: Systems | None = None,
    catalogues: Sequence[Catalogue] = CATALOGUES,
    items: Sequence[SimbadItem] | None = None,
    idents: Callable[[pa.Array], Idents] = read_idents,
) -> Passes:
    """Run the catalogue passes and add the tree extension, after the pass of
    the galaxy list. `items` are the Wikidata items with a SIMBAD identifier,
    read from the download when not given."""
    items = wikidata_simbad.read_items() if items is None else items
    names = pa.concat_arrays(
        [
            pa.array([item.simbad for item in items], pa.string()),
            *(catalogue.names() for catalogue in catalogues),
        ]
    )
    found = idents(names)
    parents = [list_parents()]
    tables = []
    for catalogue in catalogues:
        batches = list(catalogue.batches(found))
        run.add(catalogue.source, batches, complete)
        tables += batches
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
    return Passes(tree, item_rows(items, found, linked_oids(tables), galaxy_qids()))
