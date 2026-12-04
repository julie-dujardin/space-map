"""The galaxy and star-cluster passes of the star ingest and their tree.

`nuclei` reads the galaxy centres before the Gaia passes, so that the Gaia
rows at a centre never stage. `add_passes` reads SIMBAD's identifiers of the
names that the catalogues and the Wikidata items give, once for each set of
SIMBAD families, matches the star clusters of all catalogues, runs the
passes of `catalogues()` after the galaxy list, in their order, and adds the
tree extension. The galaxy list gives the parents of its galaxies first, and
the star clusters' member stars come after the catalogues' own parents. The
Wikidata rows of the galaxies and clusters go into the Wikidata pass, which
runs later.
"""

import logging
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.literature import GALAXIES, galaxy_qids
from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.clusters import ingest as cluster_ingest
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.idents import Idents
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
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST, ITEM_SCHEMA

logger = logging.getLogger(__name__)


class Catalogue(Protocol):
    """A catalogue of galaxies, groups or star clusters."""

    source: Source
    # The SIMBAD families of its objects (`idents.py`).
    families: frozenset[str]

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


def catalogues() -> tuple[Catalogue, ...]:
    """The catalogues of one ingest, in pass order."""
    return (
        Lvdb(),
        Lvg(),
        Cosmicflows4(),
        Cosmicflows4Groups(),
        *cluster_ingest.catalogues(),
    )


class Passes(NamedTuple):
    tree: GalaxyTreeExtension
    # The rows of the Wikidata pass for the galaxies of the catalogues.
    items: pa.Table


def nuclei(given: Sequence[Catalogue] | None = None) -> Nuclei:
    """The centres of the galaxies of the catalogues. The galaxy list is not
    among them: the Milky Way's point is no nucleus."""
    found = [c.centres() for c in (catalogues() if given is None else given)]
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
    given: Sequence[Catalogue] | None = None,
    items: Sequence[SimbadItem] | None = None,
    idents: Callable[[frozenset[str], pa.Array], Idents] = Idents.read,
) -> Passes:
    """Run the catalogue passes and add the tree extension, after the pass of
    the galaxy list. `given` are the catalogues, `catalogues()` when not
    given. `items` are the Wikidata items with a SIMBAD identifier, read from
    the download when not given."""
    found = catalogues() if given is None else given
    items = wikidata_simbad.read_items() if items is None else items
    item_names = pa.array([item.simbad for item in items], pa.string())
    families = list(dict.fromkeys(catalogue.families for catalogue in found))
    read = {
        family: idents(
            family,
            pa.concat_arrays(
                [item_names, *(c.names() for c in found if c.families == family)]
            ),
        )
        for family in families
    }
    cluster_ingest.match(found, read)
    parents = [list_parents()]
    tables: dict[frozenset[str], list[pa.Table]] = {family: [] for family in families}
    for catalogue in found:
        batches = list(catalogue.batches(read[catalogue.families]))
        run.add(catalogue.source, batches, complete)
        tables[catalogue.families] += batches
        parents += catalogue.parents()
    parents += cluster_ingest.member_parents(found)
    (home,) = [key for key, galaxy in GALAXIES.items() if galaxy.holds_sun]
    tree = GalaxyTreeExtension(
        (GALAXY_LIST, *(catalogue.source for catalogue in found)),
        parents,
        systems,
        (GALAXY_LIST.catalogue, GALAXY_LIST.release, home),
        nuclei.counts,
    )
    run.extend(tree)
    rows = [
        item_rows(items, read[family], linked_oids(tables[family]), galaxy_qids())
        for family in families
    ]
    return Passes(tree, _first_of_each_item(rows))


def _first_of_each_item(tables: list[pa.Table]) -> pa.Table:
    """The rows of the items, an item once: its object of the first family
    that has one."""
    rows = pa.concat_tables([ITEM_SCHEMA.empty_table(), *tables])
    ids = rows["catalogue_id"].to_pylist()
    first = sorted({qid: at for at, qid in reversed(list(enumerate(ids)))}.values())
    if len(first) < len(ids):
        logger.info(
            "Wikidata: %d items reach objects of two families; each keeps the first",
            len(ids) - len(first),
        )
    return rows.take(np.array(first, np.int64))
