"""The objects of the extrasolar export by kind, for `/about/data`: how many
there are, the bytes of their files, and the objects that each source feeds.

An object's kind is what it is, and each ID counts once. A star has its home
in Point source, or in Pulsar timing for a pulsar that no other catalogue
holds. A held star has no Point source row and its home in System, but it is
a star. A ULX candidate has its home in ULX and is a star. `star` also holds
the classes white dwarf, brown dwarf, pulsar and black hole (a held star).
The page counts stellar objects as one kind. A node of a star system is no
star. A resolved system has its home in System, and a point that holds two
or more stars in Point source. A galaxy has its home in Redshift, a star
cluster or an association in Population, a group, a cluster or a
supercluster of galaxies in Galaxy group, a nebula in Extended and the
central black hole of a galaxy in Black-hole mass.
A source feeds an object when one of its values comes from it. Wikidata is
left out: every object with an item has an object entry, and the main export
counts the items from the entries. So is the pass that mints the central
black holes, whose sources of masses feed them.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar.exoplanets.table import GROUPS as PLANET_GROUPS
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.interiors.schema import SLUG as INTERIOR_SLUG
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources.wikidata import WIKIDATA
from space_map_data.extrasolar.systems.assemble import is_node
from space_map_data.extrasolar.tables import (
    BAUMGARDT,
    BAUMGARDT_LOCAL_GROUP,
    BICA_2008,
    BICA_2008_NEBULAE,
    BICA_2020,
    BICA_2020_NEBULAE,
    BINARY_ORBIT,
    BLACK_HOLE_LITERATURE,
    BLACK_HOLE_MASS,
    COSMICFLOWS_4,
    COSMICFLOWS_4_GROUPS,
    EXTENDED,
    GALAXY_BLACK_HOLES,
    GALAXY_GROUP,
    GALAXY_LITERATURE,
    GALAXY_LITERATURE_CLAIMS,
    HUNT_REFFERT_CLUSTERS,
    KOURKCHI_TULLY_2017,
    KOURKCHI_TULLY_ASSOCIATIONS,
    LVDB,
    LVDB_CLUSTERS,
    METADATA,
    MSCC,
    MSCC_CLUSTERS,
    OPENNGC_GALAXIES,
    OPENNGC_NEBULAE,
    POINT_SOURCE,
    POPULATION,
    PULSAR_TIMING,
    REDSHIFT,
    SSCC,
    SYSTEM,
    TABLES,
    ULX,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
    TableDef,
)

STAR, STAR_SYSTEM, PLANET, GALAXY = "star", "star_system", "planet", "galaxy"
STAR_CLUSTER, GROUP, NEBULA = "star_cluster", "galaxy_group", "nebula"
SUPERMASSIVE_BLACK_HOLE = "supermassive_black_hole"
KINDS = (
    STAR,
    STAR_SYSTEM,
    PLANET,
    GALAXY,
    STAR_CLUSTER,
    GROUP,
    NEBULA,
    SUPERMASSIVE_BLACK_HOLE,
)

KIND_OF_HOME = {
    POINT_SOURCE.number: STAR,
    SYSTEM.number: STAR_SYSTEM,
    REDSHIFT.number: GALAXY,
    POPULATION.number: STAR_CLUSTER,
    GALAXY_GROUP.number: GROUP,
    PULSAR_TIMING.number: STAR,
    EXTENDED.number: NEBULA,
    BLACK_HOLE_MASS.number: SUPERMASSIVE_BLACK_HOLE,
    ULX.number: STAR,
}
# The tables whose rows are all of one kind: the drawn points, their
# white-dwarf fits, the pulsars, the stars' interiors, the ULX candidates,
# the galaxies, the star clusters, the groups of galaxies, the nebulae and
# the central black holes. Metadata, System and X-ray binary hold several
# kinds by row. An X-ray binary is a star's point, the node of a point or a
# root of its own.
_KIND_TABLES = {
    STAR: (
        POINT_SOURCE.slug,
        BINARY_ORBIT.slug,
        PULSAR_TIMING.slug,
        WHITE_DWARF_FIT.slug,
        INTERIOR_SLUG,
        ULX.slug,
    ),
    GALAXY: (REDSHIFT.slug,),
    STAR_CLUSTER: (POPULATION.slug,),
    GROUP: (GALAXY_GROUP.slug,),
    NEBULA: (EXTENDED.slug,),
    SUPERMASSIVE_BLACK_HOLE: (BLACK_HOLE_MASS.slug,),
}
_SHARED_TABLES = (METADATA.slug, SYSTEM.slug, X_RAY_BINARY.slug)
# Another pass of a catalogue counts as that catalogue. The galaxy list holds
# values from papers, as the literature table does.
_CATALOGUE_OF_PASS = {
    "simbad-hip": "simbad",
    "simbad-parallax": "simbad",
    GALAXY_LITERATURE: "literature",
    GALAXY_LITERATURE_CLAIMS: "literature",
    BLACK_HOLE_LITERATURE: "literature",
    LVDB_CLUSTERS: LVDB,
    HUNT_REFFERT_CLUSTERS: "hunt-reffert-2024",
    BAUMGARDT_LOCAL_GROUP: BAUMGARDT,
    MSCC_CLUSTERS: MSCC,
    SSCC: MSCC,
    KOURKCHI_TULLY_ASSOCIATIONS: KOURKCHI_TULLY_2017,
    COSMICFLOWS_4_GROUPS: COSMICFLOWS_4,
    OPENNGC_GALAXIES: OPENNGC_NEBULAE,
    BICA_2020_NEBULAE: BICA_2020,
    BICA_2008_NEBULAE: BICA_2008,
}
# Groups of the star tables that a pass carries for a catalogue of their own,
# which the star panels credit apart.
_CATALOGUE_OF_GROUP = {
    "pastel": "pastel-2020",
    "paper_radius": "literature",
    "apogee": "apogee-dr17",
    "lamost": "lamost-dr10",
    "gcvs": "gcvs-5.1",
    "spicy": "spicy",
    "apokasc3": "apokasc-3",
    "xiang_rix": "xiang-rix-2022",
    "david_hillenbrand": "david-hillenbrand-2015",
    "mamajek_hillenbrand": "mamajek-hillenbrand-2008",
    "stock": "stock-2018",
    "casagrande": "casagrande-2011",
    "xhip_metallicity": "xhip",
    "orbit": "gaia-dr4-nss",
    "masses": "gaia-dr4-nss",
}
# The System columns that tell a held star.
HELD_COLUMNS = ("id", "point", "stars")
# The planets table names its planets outside its groups.
_PLANET_SOURCES = ("name_source", *(group.source_column for group in PLANET_GROUPS))

type Runner = Callable[[Callable, list, str], list]


def source_key(value: str, group: str | None = None) -> str | None:
    """The source of a value that the pass `value` brought, in `group` of a
    star table. None for Wikidata, and for the pass that mints the central
    black holes: their sources of masses feed them."""
    if value in (WIKIDATA.name, GALAXY_BLACK_HOLES):
        return None
    by_group = _CATALOGUE_OF_GROUP.get(group) if group else None
    return by_group or _CATALOGUE_OF_PASS.get(value, value)


def read_columns(table: TableDef) -> tuple[str, ...]:
    """The columns of `table` that the census reads."""
    columns = ["id", *(group.source_column for group in table.groups)]
    if table is METADATA:
        # `class` and `mask` tell a node.
        columns += ["alias_target", "class", "mask"]
    return tuple(columns)


@dataclass
class Census:
    """`objects` holds the `count` and the `sources` of each kind. `rows`
    counts the live rows of the shared tables by (table, kind)."""

    objects: dict[str, dict]
    rows: Counter[tuple[str, str]]


def _held_stars(registry: Registry, region: int) -> np.ndarray:
    """The IDs of the held stars of one region: System rows of one star that
    are no point."""
    rows = registry.read_table(SYSTEM.slug, region, list(HELD_COLUMNS))
    if rows is None:
        return np.zeros(0, np.int64)
    point = rows["point"].fill_null(False).to_numpy(zero_copy_only=False)
    single = rows["stars"].fill_null(0).to_numpy() == 1
    return rows["id"].to_numpy()[single & ~point]


def _kinds(
    ids: np.ndarray, held: np.ndarray, nodes: np.ndarray
) -> dict[str, np.ndarray]:
    """Which of `ids` is of each kind: by its home table, a held star a star
    and a node a star system."""
    home = table_of(ids)
    is_held = np.isin(ids, held)
    is_node = np.isin(ids, nodes)
    masks = {kind: np.zeros(ids.size, bool) for kind in KIND_OF_HOME.values()}
    for number, kind in KIND_OF_HOME.items():
        masks[kind] |= home == number
    masks[STAR] = (masks[STAR] & ~is_node) | is_held
    masks[STAR_SYSTEM] = (masks[STAR_SYSTEM] & ~is_held) | is_node
    return masks


def region_census(
    job: tuple[Registry, int],
) -> tuple[Counter[tuple[str, str]], dict[str, Counter[str]]]:
    """The live rows of the shared tables in one region by kind, and the
    objects of each kind that each source feeds."""
    registry, region = job
    rows_of: Counter[tuple[str, str]] = Counter()
    found: defaultdict[str, defaultdict[str, list[np.ndarray]]] = defaultdict(
        lambda: defaultdict(list)
    )
    held = _held_stars(registry, region)
    # The IDs of the nodes, also those that are points. Metadata comes first.
    nodes = np.zeros(0, np.int64)
    for table in (METADATA, *TABLES):
        rows = registry.read_table(table.slug, region, list(read_columns(table)))
        if rows is None:
            continue
        ids = rows["id"].to_numpy()
        if table is METADATA:
            nodes = rows["id"].to_numpy()[is_node(rows["class"], rows["mask"])]
        of_kind = _kinds(ids, held, nodes)
        if table.slug in _SHARED_TABLES:
            live = (
                rows["alias_target"].is_null().to_numpy(zero_copy_only=False)
                if table is METADATA
                else np.ones(ids.size, bool)
            )
            for kind, mask in of_kind.items():
                rows_of[table.slug, kind] += int((live & mask).sum())
        # The rows of each source in this table, over all its groups.
        fed: dict[str, np.ndarray] = {}
        for group in table.groups:
            column = rows[group.source_column]
            for value in pc.unique(column).drop_null().to_pylist():
                key = source_key(value, group.name)
                if key is None:
                    continue
                has = pc.equal(column, value).fill_null(False).to_numpy()
                fed[key] = fed[key] | has if key in fed else has
        for key, has in fed.items():
            for kind, mask in of_kind.items():
                picked = ids[has & mask]
                if picked.size:
                    found[kind][key].append(picked)
    sources: dict[str, Counter[str]] = defaultdict(Counter)
    for kind, by_key in found.items():
        for key, parts in by_key.items():
            sources[kind][key] = np.unique(np.concatenate(parts)).size
    return rows_of, sources


def _planet_sources(table: pa.Table) -> Counter[str]:
    keys = list(zip(table["host"].to_pylist(), table["number"].to_pylist()))
    fed: defaultdict[str, set[tuple[int, int]]] = defaultdict(set)
    for column in _PLANET_SOURCES:
        for key, value in zip(keys, table[column].to_pylist()):
            if value is not None and (source := source_key(value)):
                fed[source].add(key)
    return Counter({source: len(planets) for source, planets in fed.items()})


def census(registry: Registry, run: Runner, planets: pa.Table | None) -> Census:
    """The objects of each kind, the sources most objects first. Each live
    ID has one Metadata row. `planets` is the planets table."""
    jobs = [(registry, region) for region in registry.regions()]
    rows: Counter[tuple[str, str]] = Counter()
    sources: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for part_rows, part_sources in run(region_census, jobs, "census"):
        rows.update(part_rows)
        for kind, fed in part_sources.items():
            sources[kind].update(fed)
    count = Counter(
        {kind: rows[METADATA.slug, kind] for kind in set(KIND_OF_HOME.values())}
    )
    if planets is not None:
        count[PLANET] = planets.num_rows
        sources[PLANET] = _planet_sources(planets)
    objects = {
        kind: {
            "count": count[kind],
            "sources": dict(
                sorted(sources[kind].items(), key=lambda item: (-item[1], item[0]))
            ),
        }
        for kind in KINDS
        if count[kind]
    }
    return Census(objects, rows)


def kinds(objects: Mapping[str, dict], sources: Iterable[str]) -> list[str]:
    """The kinds of `objects` that count one of `sources`."""
    return [
        kind
        for kind, entry in objects.items()
        if not entry["sources"].keys().isdisjoint(sources)
    ]


def with_bytes(
    counted: Census,
    table_bytes: dict[str, int],
    tree_bytes: Mapping[str, int],
    planet_bytes: int,
    index_bytes: int,
) -> dict[str, dict]:
    """The census with `size_bytes`, the bytes of each kind's files.
    `tree_bytes` gives the render trees' bytes by kind. The Interior tiles
    are the stars'. The Redshift, Population and Galaxy group tiles are those
    of the galaxies, the star clusters and the groups. The tiles of the
    shared tables go to the kinds by their rows, and the systems index to the
    star systems. The files of a kind with no object, such as empty tiles,
    are the stars'. The sky cultures are not objects."""
    size: Counter[str] = Counter(
        {PLANET: planet_bytes, STAR_SYSTEM: index_bytes, **tree_bytes}
    )
    for kind, slugs in _KIND_TABLES.items():
        size[kind] += sum(table_bytes.get(slug, 0) for slug in slugs)
    for slug in _SHARED_TABLES:
        rows = {kind: counted.rows[slug, kind] for kind in KIND_OF_HOME.values()}
        if not any(rows.values()):
            # The empty tiles of a table with no rows are of no kind: the
            # stars take them, so every byte counts once.
            rows[STAR] = 1
        for kind, n in rows.items():
            if n:
                size[kind] += round(table_bytes.get(slug, 0) * n / sum(rows.values()))
    for kind in set(size) - set(counted.objects) - {STAR}:
        size[STAR] += size.pop(kind)
    return {
        kind: {
            "count": entry["count"],
            "size_bytes": size[kind],
            "sources": entry["sources"],
        }
        for kind, entry in counted.objects.items()
    }
