"""A resolver over a committed registry and its tables, read-only.

`registry_planets` and `registry_orbits` read the planets and the Gaia
orbits that the builder takes from the ingest, from the tables instead.

It answers the builder from the registry's xids, positions and tables, for a
dry run outside an ingest. The caller holds `Registry.reader()`. It reads one
region at a time:
- a Gaia DR3 id goes to the region of its HEALPix cell, then, when it
  misses there and its cell is on the region's border, to the next region;
- the ids of the other catalogues come from one pass over every region,
  kept in memory, since they are few;
- a position match takes the registry positions of the row's region and its
  neighbours, with the matcher and the kind of the rows of the ingest, which
  runs a pass of the engine instead. It reads no stored component link, which
  the pass keeps, so the two kinds of rows match alike.
"""

import logging
from collections import defaultdict
from collections.abc import Callable

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from cdshealpix import nested

from space_map_data.extrasolar import families, sky
from space_map_data.extrasolar.exoplanets.catalogues import EU, OEC, Catalogue
from space_map_data.extrasolar.exoplanets.hosts import Stars
from space_map_data.extrasolar.exoplanets.simbad import Simbad
from space_map_data.extrasolar.ids import CELL_LEVEL, cell_of, table_of
from space_map_data.extrasolar.match import (
    Pairs,
    PositionMatcher,
    assign,
    excluded_pairs,
)
from space_map_data.extrasolar.placement import (
    COLUMNS,
    MEASURED_PARALLAX,
    ORBIT_PARALLAX_COLUMNS,
    TIMING_COLUMNS,
    Placement,
    placement,
    star_distance,
    with_distance_group,
    with_orbit_parallax,
)
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources.literature import LITERATURE
from space_map_data.extrasolar.systems.dark import DARK_FLAGS
from space_map_data.extrasolar.systems.elements import GAIA_ELEMENTS
from space_map_data.extrasolar.systems.msc import MSC_MATCHER
from space_map_data.extrasolar.systems.nodes import GAIA_DR3, GAIA_ORBITS, MSC_ID
from space_map_data.extrasolar.systems.pairs import (
    PAIRS,
    SYSTEM_ORBIT_COLUMNS,
    gaia_orbit_inputs,
)
from space_map_data.extrasolar.systems.parallax import veto_error
from space_map_data.extrasolar.systems.planets import (
    HOST_COLUMNS,
    PLANETS_INPUT,
    host_columns,
    planet_star_ids,
)
from space_map_data.extrasolar.systems.resolve import (
    FACTS,
    GAIA_ASTROMETRY,
    OTHER,
    PAPER,
    PARALLAX,
    SUSPECT,
)
from space_map_data.extrasolar.systems.wds import COMPONENT_KIND, WDS_MATCHER
from space_map_data.extrasolar.tables import (
    BINARY_ORBIT,
    CROSS_ID,
    PULSAR_TIMING,
    STAR_SYSTEMS,
    SYSTEM,
    SYSTEM_TABLE,
)
from space_map_data.utils.arrays import find_sorted, floats

logger = logging.getLogger(__name__)

# A Gaia DR3 source_id holds its level-12 HEALPix pixel above this bit.
SOURCE_PIXEL_SHIFT = 35
SOURCE_LEVEL = 12
# A column named twice makes the read table's column ambiguous.
POINT_COLUMNS = list(
    dict.fromkeys(
        [
            "id",
            *COLUMNS,
            "pmra_error",
            "pmdec_error",
            *families.SPECTRAL_COLUMNS,
            "non_single_star",
            "ruwe",
        ]
    )
)


def gaia_keys(
    values: np.ndarray, region_ids: Callable[[int], tuple[np.ndarray, np.ndarray]]
) -> np.ndarray:
    """The key of each Gaia DR3 source_id, 0 where none.

    `region_ids` gives the sorted source_ids of a region and their keys. An
    id goes to the region of its HEALPix cell. An ID's cell comes from its
    position at its minting epoch and can be the next cell over, so a miss on
    a region's border looks in the next region.
    """
    keys = np.zeros(values.size, np.int64)
    cell = values >> (SOURCE_PIXEL_SHIFT + 2 * (SOURCE_LEVEL - CELL_LEVEL))
    home = sky.region_of(cell)
    _lookup(
        values,
        keys,
        {r: np.flatnonzero(home == r) for r in np.unique(home)},
        region_ids,
    )
    missed = np.flatnonzero(keys == 0)
    if not missed.size:
        return keys
    around = nested.neighbours(cell[missed].astype(np.uint64), CELL_LEVEL)
    regions = np.where(around >= 0, sky.region_of(np.maximum(around, 0)), -1)
    by_region: dict[int, list[int]] = defaultdict(list)
    for at, row, mine in zip(missed.tolist(), regions.tolist(), home[missed].tolist()):
        for region in set(row) - {mine, -1}:
            by_region[region].append(at)
    _lookup(
        values,
        keys,
        {r: np.array(v, np.int64) for r, v in by_region.items()},
        region_ids,
    )
    return keys


def _lookup(
    values: np.ndarray,
    keys: np.ndarray,
    by_region: dict[int, np.ndarray],
    region_ids: Callable[[int], tuple[np.ndarray, np.ndarray]],
) -> None:
    for region in sorted(by_region):
        rows = by_region[region]
        rows = rows[keys[rows] == 0]
        if not rows.size:
            continue
        sorted_ids, sorted_keys = region_ids(int(region))
        at = find_sorted(sorted_ids, values[rows])
        hit = at >= 0
        keys[rows[hit]] = sorted_keys[at[hit]]


def _without_system_distance(point: pa.Table) -> pa.Table:
    """`point` with no star-systems distance. A dry run reads the committed
    table, where such a row holds the last ingest's result. An ingest reads
    only its own passes, so it never meets one. The group value that the row
    replaced is gone, so a dry run after an ingest can differ from the ingest."""
    sources = point["distance_source"].to_numpy(zero_copy_only=False)
    distance = point["distance"].combine_chunks()
    return point.set_column(
        point.schema.get_field_index("distance"),
        "distance",
        pc.if_else(pa.array(sources == STAR_SYSTEMS), None, distance),
    )


def _votes(
    point: pa.Table, placed: Placement, distance: np.ndarray, orbit: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """For each row with a place, what gives it: a parallax in mas, the error
    that weighs it, its rank, -1 for a row with no place, and its catalogue,
    None for none. A distance with no error counts as ±100%, so any measure
    outweighs it."""
    methods = point["distance_method"].to_numpy(zero_copy_only=False)
    sources = point["distance_source"].to_numpy(zero_copy_only=False)
    astrometry = point["astrometry_source"].to_numpy(zero_copy_only=False)
    hosts = point["host_star_source"].to_numpy(zero_copy_only=False)
    gaia = np.isin(astrometry, sorted(GAIA_ASTROMETRY))
    ruwe = np.where(gaia, floats(point, "ruwe"), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        vote = 1000.0 / distance
        bounds = (
            1000.0 / floats(point, "distance_lower")
            - 1000.0 / floats(point, "distance_upper")
        ) / 2
    error = np.select(
        [
            orbit,
            placed.by_parallax | placed.by_suspect,
            placed.by_group,
        ],
        [
            floats(point, "orbit_parallax_error"),
            veto_error(floats(point, "parallax_error"), ruwe),
            bounds,
        ],
        np.nan,
    )
    error = np.where(np.isfinite(error) & (error > 0), error, vote)
    rank = np.where(placed.placed, OTHER, -1)
    rank = np.where(placed.by_suspect, SUSPECT, rank)
    measured = placed.by_group & (methods == MEASURED_PARALLAX)
    rank = np.where(
        placed.by_parallax | (orbit & placed.by_catalogue) | measured, PARALLAX, rank
    )
    rank = np.where(placed.by_group & (sources == LITERATURE.name), PAPER, rank)
    catalogue = np.select(
        [
            orbit,
            placed.by_parallax | placed.by_suspect,
            placed.by_group,
            placed.by_catalogue,
        ],
        [np.full(orbit.size, GAIA_ORBITS, object), astrometry, sources, hosts],
        np.full(orbit.size, None, object),
    )
    catalogue[placed.by_group & (methods == "surface")] = "magellanic-clouds"
    return vote, error, rank.astype(np.int8), catalogue


def with_timing_rows(point: pa.Table, timing: pa.Table | None) -> pa.Table:
    """`point` with the distance of the Pulsar timing rows `timing`
    (`placement.with_distance_group`). A pulsar with no Point source row,
    such as a binary pulsar that Gaia does not see, takes a row of its own."""
    if timing is None:
        return point
    point = with_distance_group(point, timing)
    timing = timing.filter(pc.is_valid(timing["distance"]))
    alone = timing.filter(pc.invert(pc.is_in(timing["id"], value_set=point["id"])))
    n = alone.num_rows
    added = pa.table(
        {
            f.name: alone[f.name].cast(f.type)
            if f.name in TIMING_COLUMNS
            else pa.nulls(n, f.type)
            for f in point.schema
        },
        schema=point.schema,
    )
    return pa.concat_tables([point, added])


def point_facts(
    positions: pa.Table,
    point: pa.Table,
    meta: pa.Table,
    orbits: pa.Table | None,
    timing: pa.Table | None = None,
) -> pa.Table:
    """FACTS from the positions (`key`, `ra`, `dec`, `pmra`, `pmdec`, `mag`),
    the Point source rows (POINT_COLUMNS), the Metadata rows (`id`, `name`,
    `name_source`), the binary orbit rows (ORBIT_PARALLAX_COLUMNS), the
    Pulsar timing rows (TIMING_COLUMNS, `with_timing_rows`) of some objects."""
    point = with_timing_rows(_without_system_distance(point), timing)
    point = point.take(pc.sort_indices(point["id"]))
    point = with_orbit_parallax(point, orbits)
    meta = meta.take(pc.sort_indices(meta["id"]))
    ids = positions["key"].to_numpy()
    at_point = find_sorted(point["id"].to_numpy(), ids)
    at_meta = find_sorted(meta["id"].to_numpy(), ids)
    placed = placement(point)
    distance, orbit = star_distance(point, placed)
    vote, vote_error, vote_rank, vote_source = _votes(point, placed, distance, orbit)

    def pick(table: pa.Table, at: np.ndarray, name: str) -> pa.Array:
        index = pa.array(at, mask=at < 0)
        return table[name].take(index)

    astrometry = pick(point, at_point, "astrometry_source")
    gaia = pc.is_in(astrometry, value_set=pa.array(sorted(GAIA_ASTROMETRY)))
    spectral = families.spectral_type(point).take(pa.array(at_point, mask=at_point < 0))

    def per_key(values: np.ndarray, missing: float) -> np.ndarray:
        return np.where(at_point >= 0, values[np.maximum(at_point, 0)], missing)

    rank = per_key(vote_rank, -1)
    return pa.table(
        {
            "key": positions["key"],
            "ra": positions["ra"],
            "dec": positions["dec"],
            "pmra": positions["pmra"],
            "pmdec": positions["pmdec"],
            "pmra_error": pick(point, at_point, "pmra_error"),
            "pmdec_error": pick(point, at_point, "pmdec_error"),
            "mag": positions["mag"],
            "astrometry": astrometry,
            "parallax": pick(point, at_point, "parallax"),
            "parallax_error": pick(point, at_point, "parallax_error"),
            "ruwe": pc.if_else(
                gaia, pick(point, at_point, "ruwe"), pa.scalar(None, pa.float32())
            ),
            "distance": pa.array(per_key(distance, np.nan), from_pandas=True),
            "vote": pa.array(per_key(vote, np.nan), from_pandas=True),
            "vote_error": pa.array(per_key(vote_error, np.nan), from_pandas=True),
            "vote_rank": pa.array(rank, pa.int8(), mask=rank < 0),
            "vote_source": pa.array(vote_source, pa.string()).take(
                pa.array(at_point, mask=at_point < 0)
            ),
            "spectral_type": spectral,
            "non_single_star": pick(point, at_point, "non_single_star").cast(
                pa.int16()
            ),
            "name": pick(meta, at_meta, "name"),
            "name_source": pick(meta, at_meta, "name_source"),
        },
        schema=FACTS,
    )


class RegistryResolver:
    def __init__(self, registry: Registry) -> None:
        self.registry = registry
        self.regions = registry.part_regions("xids")
        self._others: dict[tuple[str, str], dict[str, int]] | None = None
        self.counts: dict[str, int] = defaultdict(int)

    def keys(self, catalogue: str, release: str, ids: pa.Array) -> np.ndarray:
        if (catalogue, release) == GAIA_DR3:
            keys = self._gaia(ids)
        else:
            known = self._other_ids().get((catalogue, release), {})
            keys = np.array([known.get(i, 0) for i in ids.to_pylist()], np.int64)
        found = keys > 0
        keys[found] = self.registry.live_end(keys[found])
        self.counts[f"keys asked {catalogue}/{release}"] += len(ids)
        self.counts[f"keys found {catalogue}/{release}"] += int(found.sum())
        return keys

    def listed_keys(self, ids: pa.Array) -> np.ndarray:
        keys = self._gaia(ids)
        found = keys > 0
        keys[found] = self.registry.live_end(keys[found])
        return keys

    def _other_ids(self) -> dict[tuple[str, str], dict[str, int]]:
        if self._others is None:
            found: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
            for region in self.regions:
                xids = self.registry.read_xids(
                    region, ["catalogue", "release", "catalogue_id", "id"]
                )
                other = pc.invert(
                    pc.and_(
                        pc.equal(xids["catalogue"], GAIA_DR3[0]),
                        pc.equal(xids["release"], GAIA_DR3[1]),
                    )
                )
                xids = xids.filter(other)
                for c, r, v, i in zip(
                    xids["catalogue"].to_pylist(),
                    xids["release"].to_pylist(),
                    xids["catalogue_id"].to_pylist(),
                    xids["id"].to_pylist(),
                ):
                    found[(c, r)][v] = i
            self._others = dict(found)
            logger.info(
                "registry: %s",
                {f"{c}/{r}": len(v) for (c, r), v in self._others.items()},
            )
        return self._others

    def _gaia_region(self, region: int) -> tuple[np.ndarray, np.ndarray]:
        xids = self.registry.read_xids(
            region, ["catalogue", "release", "catalogue_id", "id"]
        )
        xids = xids.filter(
            pc.and_(
                pc.equal(xids["catalogue"], GAIA_DR3[0]),
                pc.equal(xids["release"], GAIA_DR3[1]),
            )
        )
        ids = xids["catalogue_id"].cast(pa.int64()).to_numpy()
        keys = xids["id"].to_numpy()
        order = np.argsort(ids, kind="stable")
        return ids[order], keys[order]

    def _gaia(self, ids: pa.Array) -> np.ndarray:
        return gaia_keys(ids.cast(pa.int64()).to_numpy(), self._gaia_region)

    def facts(self, keys: np.ndarray) -> pa.Table:
        keys = np.unique(np.asarray(keys, np.int64))
        keys = keys[keys > 0]
        regions = sky.region_of(cell_of(keys))
        tables = []
        for region in np.unique(regions).tolist():
            mine = pa.array(keys[regions == region])
            tables.append(self._region_facts(region, mine))
        if not tables:
            return FACTS.empty_table()
        return pa.concat_tables(tables)

    def _region_facts(self, region: int, keys: pa.Array) -> pa.Table:
        positions = self.registry.positions(region)
        positions = positions.filter(pc.is_in(positions["id"], value_set=keys))
        point = self.registry.read_table("point-source", region, POINT_COLUMNS)
        meta = self.registry.read_table(
            "metadata", region, ["id", "name", "name_source"]
        )
        assert point is not None and meta is not None
        point = point.filter(pc.is_in(point["id"], value_set=keys))
        meta = meta.filter(pc.is_in(meta["id"], value_set=keys))
        orbits = self.registry.read_table(
            BINARY_ORBIT.slug, region, list(ORBIT_PARALLAX_COLUMNS)
        )
        if orbits is not None:
            orbits = orbits.filter(pc.is_in(orbits["id"], value_set=keys))
        timing = self.registry.read_table(
            PULSAR_TIMING.slug, region, list(TIMING_COLUMNS)
        )
        if timing is not None:
            timing = timing.filter(pc.is_in(timing["id"], value_set=keys))
        return point_facts(
            positions.rename_columns({"id": "key"}), point, meta, orbits, timing
        )

    def match(self, rows: pa.Table, kind: tuple[str, str]) -> np.ndarray:
        matcher = MSC_MATCHER if kind == MSC_ID else WDS_MATCHER
        ra, dec = floats(rows, "match_ra"), floats(rows, "match_dec")
        keys = np.zeros(rows.num_rows, np.int64)
        valid = np.isfinite(ra) & np.isfinite(dec)
        regions = np.full(rows.num_rows, -1, np.int64)
        regions[valid] = sky.region_of(sky.cells(ra[valid], dec[valid]))
        for region in np.unique(regions[valid]).tolist():
            at = np.flatnonzero(regions == region)
            hood = [region, *sky.neighbour_regions(region)]
            candidates = pa.concat_tables(
                [self.registry.positions(r) for r in hood if r >= 0]
            )
            keys[at] = self._match(rows.take(pa.array(at)), candidates, matcher)
        self.counts["matched by position"] += int((keys > 0).sum())
        return keys

    def _match(
        self, rows: pa.Table, candidates: pa.Table, matcher: PositionMatcher
    ) -> np.ndarray:
        fine = sky.cells(
            floats(candidates, "ra"), floats(candidates, "dec"), sky.MATCH_LEVEL
        )
        order = np.argsort(fine, kind="stable")
        fine, candidates = fine[order], candidates.take(pa.array(order))
        ra, dec = floats(rows, "match_ra"), floats(rows, "match_dec")
        error = floats(rows, "match_error")
        radius = matcher.radius(error, np.full(ra.size, np.nan))
        row, low, high = sky.disc_ranges(ra, dec, radius)
        first = np.searchsorted(fine, low)
        count = np.searchsorted(fine, high) - first
        pair_row = np.repeat(row, count)
        offset = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        pair_cand = np.repeat(first, count) + offset
        apart = sky.separation(
            ra[pair_row],
            dec[pair_row],
            floats(candidates, "ra")[pair_cand],
            floats(candidates, "dec")[pair_cand],
        )
        inside = apart <= radius[pair_row]
        pair_row, pair_cand, apart = pair_row[inside], pair_cand[inside], apart[inside]
        pairs = Pairs(
            separation=apart,
            row_error=error[pair_row],
            row_size=np.full(pair_row.size, np.nan),
            row_mag=floats(rows, "match_mag")[pair_row],
            row_kind=pa.repeat(pa.scalar(COMPONENT_KIND), pair_row.size),
            key_error=floats(candidates, "pos_error")[pair_cand],
            key_size=floats(candidates, "size")[pair_cand],
            key_mag=floats(candidates, "mag")[pair_cand],
            key_kind=candidates["kind"].combine_chunks().take(pa.array(pair_cand)),
        )
        score = matcher.score(pairs)
        ids = candidates["id"].to_numpy()
        banned = excluded_pairs(
            pair_row, ids[pair_cand], rows["match_exclude"].combine_chunks()
        )
        self.counts["matches excluded"] += int(
            np.unique(pair_row[banned & np.isfinite(score)]).size
        )
        score[banned] = np.nan
        kept = assign(pair_row, ids[pair_cand], score)
        keys = np.zeros(rows.num_rows, np.int64)
        keys[pair_row[kept]] = ids[pair_cand[kept]]
        return keys


def _point_hosts(registry: Registry, hosts: np.ndarray) -> np.ndarray:
    """`hosts` with each held star replaced by the point that holds it: the
    ingest reads the host of a planet before it moves to a held star."""
    held = np.unique(hosts[table_of(hosts) == SYSTEM_TABLE])
    point_of: dict[int, int] = {}
    for region in np.unique(sky.region_of(cell_of(held))).tolist():
        table = registry.read_table(SYSTEM.slug, region, ["id", "parent", "star"])
        assert table is not None
        table = table.filter(
            pc.and_(pc.is_in(table["id"], pa.array(held)), table["star"].is_valid())
        )
        point_of.update(zip(table["id"].to_pylist(), table["parent"].to_pylist()))
    return np.array([point_of.get(h, h) for h in hosts.tolist()], np.int64)


def registry_planets(
    registry: Registry, hub: Simbad, catalogues: list[Catalogue], stars: Stars
) -> pa.Table:
    """PLANETS_INPUT from the registry's planets table, each host a point as
    the ingest reads it. A planet finds its star in `stars` by its catalogue
    ids."""
    star_of = {
        (catalogue.name, planet.key): at
        for catalogue in catalogues
        for planet in catalogue.planets
        if (at := stars.of.get((catalogue.name, planet.star or ""))) is not None
    }
    columns = ["host", "number", "designation", "class", "mass", "period"]
    columns += ["semi_major_axis", "discovery_method"]
    columns += ["binary_type", "cross_ids"]
    tables = [
        table
        for region in registry.table_regions("planets")
        if (table := registry.read_table("planets", region, columns)) is not None
    ]
    if not tables:
        return PLANETS_INPUT.empty_table()
    planets = pa.concat_tables(tables)
    points = _point_hosts(registry, planets["host"].to_numpy())
    planets = planets.set_column(
        planets.schema.get_field_index("host"), "host", pa.array(points)
    )
    star_ids = []
    hosts: dict[str, list] = {name: [] for name in HOST_COLUMNS}
    for ids in planets["cross_ids"].to_pylist():
        at = next(
            (
                star_of[key]
                for i in ids or []
                if (key := (i["catalogue"], i["catalogue_id"])) in star_of
            ),
            None,
        )
        found = {} if at is None else host_columns(stars.identities[at])
        for name in HOST_COLUMNS:
            hosts[name].append(found.get(name))
        names = [
            (i["catalogue"], i["catalogue_id"])
            for i in ids or []
            if i["catalogue"] in (EU, OEC)
        ]
        found = planet_star_ids(hub, names)
        star_ids.append([dict(zip(CROSS_ID.names, item)) for item in found] or None)
    planets = planets.drop(["cross_ids"]).append_column(
        "star_ids", pa.array(star_ids, pa.list_(CROSS_ID))
    )
    for name in HOST_COLUMNS:
        kind = PLANETS_INPUT.field(name).type
        planets = planets.append_column(name, pa.array(hosts[name], kind))
    return planets.select(PLANETS_INPUT.names).cast(PLANETS_INPUT)


def registry_orbits(registry: Registry) -> tuple[pa.Table, pa.Table]:
    """The PAIRS of the Gaia orbits of the registry's table 2, and their
    GAIA_ELEMENTS and DARK_FLAGS, row for row (`gaia_orbit_inputs`)."""
    columns = ["id", *SYSTEM_ORBIT_COLUMNS]
    tables = [
        table
        for region in registry.table_regions("binary-orbit")
        if (table := registry.read_table("binary-orbit", region, columns)) is not None
    ]
    if not tables:
        names = [*GAIA_ELEMENTS, *DARK_FLAGS]
        empty = pa.table({name: pa.array([], pa.float64()) for name in names})
        return PAIRS.empty_table(), empty
    rows = pa.concat_tables(tables)
    names = ["key" if name == "id" else name for name in rows.column_names]
    return gaia_orbit_inputs(rows.rename_columns(names))
