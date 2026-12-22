"""The Wikidata items of the galaxies, as rows of the Wikidata pass.

An item gives SIMBAD identifiers (`P3083`). SIMBAD's identifier table ties
each to the SIMBAD objects of the galaxy families. An item whose identifiers
reach one object claims that object's oid, which the catalogue rows carry as
a link. So an item adds its label, its articles and its image to a galaxy
that the catalogues placed, and it never makes one. The item stages at its
object, else at a row that links the object (SIMBAD gives the Local Group no
position). An item whose identifiers reach two objects claims nothing. Of two
items on one object, the one with more articles keeps it. A label that
repeats a SIMBAD identifier of the item or the main identifier of its
object, where that is a designation ("SCl 205"), names nothing: the
catalogues give a name. Both compare in one style (`rows.display_name`), so
"ESO 137-001" repeats "ESO 137-1". A designation compares without the
"Supercluster" that the style adds to SIMBAD's upper-case form, so the label
"Caelum Supercluster" of "NAME CAELUM SUPERCL" names its item.
"""

import logging
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.galaxies.idents import (
    CLUSTER_FAMILIES,
    GALAXY_FAMILIES,
    GROUP_FAMILIES,
    NEBULA_FAMILIES,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources.rows import (
    display_name,
    is_designation,
    main_id,
)
from space_map_data.extrasolar.sources.galaxies import ITEM_SCHEMA
from space_map_data.extrasolar.sources.wikidata import usable_name
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import find_sorted, floats

logger = logging.getLogger(__name__)


class LinkedObjects(NamedTuple):
    """The SIMBAD oids that rows link, sorted, each once, with the match
    position (deg) of a row that links it."""

    oids: np.ndarray
    ra: np.ndarray
    dec: np.ndarray


def linked_objects(tables: Sequence[pa.Table]) -> LinkedObjects:
    """The SIMBAD objects that the rows of `tables` link."""
    found: dict[int, tuple[float, float]] = {}
    for table in tables:
        if "links" not in table.column_names:
            continue
        ra, dec = floats(table, "match_ra"), floats(table, "match_dec")
        for at, links in enumerate(table["links"].to_pylist()):
            for link in links or ():
                if (link["catalogue"], link["release"]) == SIMBAD_OID:
                    found.setdefault(int(link["catalogue_id"]), (ra[at], dec[at]))
    oids = np.array(sorted(found), np.int64)
    places = np.array([found[oid] for oid in oids.tolist()], float).reshape(-1, 2)
    return LinkedObjects(oids, places[:, 0], places[:, 1])


def _objects(
    names: dict[str, list[str]], idents: Idents
) -> tuple[dict[str, int], list[str]]:
    """The oid of each item whose identifiers (`names`, by QID) reach one
    object, and the items that reach two or more."""
    qids = list(names)
    found, both = idents.objects(
        pa.array([names[qid] for qid in qids], pa.list_(pa.string()))
    )
    single = {qid: oid for qid, oid in zip(qids, found.tolist()) if oid}
    return single, [qid for qid, conflict in zip(qids, both.tolist()) if conflict]


def item_qids(
    items: Sequence[SimbadItem] | None = None,
    idents: Callable[[Iterable[str], pa.Array], Idents] = Idents.read,
) -> set[str]:
    """The items that reach one SIMBAD galaxy, star cluster, group or nebula: those
    that `item_rows` can put on an object, whatever the catalogues place. The
    Wikidata download fetches their entities. Empty before the first download
    of the list."""
    if items is None:
        if not wikidata_simbad.items_path().exists():
            return set()
        items = wikidata_simbad.read_items()
    names: dict[str, list[str]] = defaultdict(list)
    for item in items:
        names[item.qid].append(item.simbad)
    wanted = pa.array([item.simbad for item in items], pa.string())
    qids: set[str] = set()
    for families in (
        GALAXY_FAMILIES,
        CLUSTER_FAMILIES,
        GROUP_FAMILIES,
        NEBULA_FAMILIES,
    ):
        qids.update(_objects(names, idents(families, wanted))[0])
    return qids


def item_rows(
    items: Sequence[SimbadItem],
    idents: Idents,
    linked: LinkedObjects,
    taken: Collection[str] = (),
) -> pa.Table:
    """The rows of the items on the `linked` objects, the most articles first.
    An item of `taken` is left out: the galaxy list places it."""
    names: dict[str, list[str]] = defaultdict(list)
    by_qid = {}
    for item in items:
        names[item.qid].append(item.simbad)
        by_qid[item.qid] = item
    single, two = _objects(names, idents)
    for qid in two:
        logger.warning(
            "Wikidata galaxy item %s: its identifiers %s reach two or more SIMBAD"
            " objects",
            qid,
            names[qid],
        )
    placed = set(linked.oids.tolist())
    wanted = {
        qid: oid for qid, oid in single.items() if qid not in taken and oid in placed
    }
    order = sorted(wanted, key=lambda qid: (-by_qid[qid].articles, int(qid[1:])))
    kept: dict[int, str] = {}
    for qid in order:
        kept.setdefault(wanted[qid], qid)
    basic = idents.basic
    keys = np.array(list(kept), np.int64)
    at = find_sorted(basic["oid"].to_numpy(), keys)
    by_row = find_sorted(linked.oids, keys)
    ra = np.where(at >= 0, floats(basic, "ra")[at], np.nan)
    dec = np.where(at >= 0, floats(basic, "dec")[at], np.nan)
    unknown = np.isnan(ra) | np.isnan(dec)
    ra[unknown], dec[unknown] = linked.ra[by_row[unknown]], linked.dec[by_row[unknown]]
    simbad_names = idents.main_ids(keys)
    rows = []
    for (oid, qid), item_ra, item_dec, simbad_name in zip(
        kept.items(), ra.tolist(), dec.tolist(), simbad_names
    ):
        item = by_qid[qid]
        name = display_name(usable_name(item.label_en or item.label_mul))
        designations = {
            (display_name(main_id(given)) or "")
            .removesuffix(" Supercluster")
            .casefold()
            for given in [*names[qid], simbad_name or ""]
            if given and is_designation(given)
        }
        if name and " ".join(name.split()).casefold() in designations:
            name = None
        rows.append(
            {
                "catalogue_id": qid,
                "match_ra": item_ra,
                "match_dec": item_dec,
                "claims": [dict(zip(CROSS_ID.names, (*SIMBAD_OID, str(oid))))],
                "name": name,
                "mint": False,
            }
        )
    logger.info(
        "Wikidata: %d galaxy items on placed galaxies; %d reach a SIMBAD galaxy,"
        " %d reach two, %d are in the galaxy list or on no placed galaxy, %d lose"
        " their object to an item with more articles",
        len(rows),
        len(single),
        len(two),
        len(single) - len(wanted),
        len(wanted) - len(rows),
    )
    return pa.Table.from_pylist(rows, ITEM_SCHEMA)
