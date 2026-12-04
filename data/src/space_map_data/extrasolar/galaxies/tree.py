"""The tree of galaxies, groups and star clusters, built at the commit.

A catalogue gives the parent of its rows by catalogue ids (`Parents`): the
host of a satellite, the group of a galaxy, the host of a star cluster, the
cluster of a member star. The tree finds the ID of each end, first in the
rows of the run, then in the cross ids of this ingest's Metadata. The
fallback `Parents` come after all others. An ID takes its parent from the
first `Parents` that reaches one. A new link that closes a loop is dropped, so
a later `Parents` can give that ID its parent. A star of a system gives its
parent to the root of the system, so the system is the member and its stars
reach the cluster through `system`.

The extension patches Metadata `parent`, the `members` of Population and
Galaxy group rows, and the adopted distance of Redshift, Population and
Galaxy group rows (`distance.py`). Groups take their distance first. A galaxy
whose nearest group above it has two or more members takes the group's
candidates and drops its own redshift. A group above the galaxy of the Sun
gives no candidates. A star cluster in a galaxy that does not hold the Sun
takes the galaxy's distance only when it has no distance of its own. Its own
distance places it better than the distance of the galaxy's centre.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.extrasolar.engine import ExtensionResult, Source
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.extrasolar.galaxies.flow import FlowModel
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.registry import Registry, ingest_name
from space_map_data.extrasolar.tables import (
    CROSS_ID,
    GALAXY_GROUP,
    GALAXY_GROUP_TABLE,
    METADATA,
    POPULATION,
    POPULATION_TABLE,
    REDSHIFT,
    REDSHIFT_TABLE,
    TableDef,
)
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

PARENTS = pa.schema([pa.field("child", CROSS_ID), pa.field("parent", CROSS_ID)])
# Steps up the tree. A longer chain is a loop: satellite, host, group,
# cluster, piece of a supercluster and supercluster are six.
MAX_DEPTH = 16
HELIOCENTRIC = "heliocentric"
CMB = "cmb"
MEMBERS_COLUMN = "members"
GALAXY_TABLES = (REDSHIFT_TABLE, POPULATION_TABLE, GALAXY_GROUP_TABLE)
REDSHIFT_COLUMNS = (
    "id",
    "ra",
    "dec",
    "z",
    "z_error",
    "z_frame",
    "distance_modulus",
    "distance_modulus_error",
    "measured_distance_method",
    "distance",
    "distance_lower",
    "distance_upper",
    "distance_method",
)
POPULATION_COLUMNS = ("id", "distance", "distance_error", "distance_method")
GROUP_COLUMNS = (
    "id",
    "ra",
    "dec",
    "z",
    "z_error",
    "z_frame",
    "distance_modulus",
    "distance_modulus_error",
    "member_count",
)


class Parents(NamedTuple):
    """The parents of the rows of one catalogue, as PARENTS rows."""

    name: str
    links: pa.Table
    # True: a parent that holds only where no other `Parents` gives one, such
    # as the Milky Way of a cluster whose catalogue names no host.
    fallback: bool = False


def parent_links(
    child: tuple[str, str],
    child_ids: Sequence[str | None] | pa.Array,
    parent: tuple[str, str],
    parent_ids: Sequence[str | None] | pa.Array,
) -> pa.Table:
    """PARENTS rows from the ids of two catalogue releases. A null parent id
    gives no row."""
    children = pa.array(child_ids, pa.string())
    parents = pa.array(parent_ids, pa.string())
    n = len(children)

    def xids(release: tuple[str, str], ids: pa.Array) -> pa.StructArray:
        return pa.StructArray.from_arrays(
            [pa.array([part] * n, pa.string()) for part in release] + [ids],
            fields=list(CROSS_ID),
        )

    table = pa.table([xids(child, children), xids(parent, parents)], schema=PARENTS)
    return table.filter(pc.is_valid(parents))


class Systems(Protocol):
    """The star systems of the run (`SystemsExtension`)."""

    def root(self, id_: int) -> int: ...


def _names(xids: pa.ChunkedArray | pa.StructArray) -> pa.Array:
    """Each cross id as `catalogue/release/id`."""
    if isinstance(xids, pa.ChunkedArray):
        xids = xids.combine_chunks()
    return pc.binary_join_element_wise(
        xids.field("catalogue"), xids.field("release"), xids.field("catalogue_id"), "/"
    )


def _find(names: pa.Array, ids: np.ndarray, query: pa.Array) -> np.ndarray:
    if not ids.size:
        return np.zeros(len(query), np.int64)
    at = pc.index_in(query, value_set=names, skip_nulls=True).fill_null(-1).to_numpy()
    return np.where(at >= 0, ids[np.maximum(at, 0)], 0)


def _read(registry: Registry, ingest: int, table: TableDef, columns: Sequence[str]):
    """The rows of `table` in this ingest, as `columns`."""
    directory = registry.tables_dir / table.slug / ingest_name(ingest)
    paths = sorted(directory.glob("*.parquet"))
    if not paths:
        return pa.schema([table.schema.field(name) for name in columns]).empty_table()
    return pa.concat_tables(
        pq.read_table(path, columns=list(columns)) for path in paths
    )


def check_frames(frames: pa.Array | pa.ChunkedArray, where: str = "") -> None:
    """Raise ValueError for a `z_frame` that is not HELIOCENTRIC or CMB.
    Readers check their rows with it, and the commit checks again."""
    found = set(pc.unique(frames.drop_null()).to_pylist())
    if unknown := found - {HELIOCENTRIC, CMB}:
        raise ValueError(
            f"{where}z_frame {sorted(unknown)}: not {HELIOCENTRIC} or {CMB}"
        )


def _cmb_redshift(rows: pa.Table) -> np.ndarray:
    """The CMB-frame z of each row, NaN where it has no z or no frame."""
    check_frames(rows["z_frame"])
    z = floats(rows, "z")
    frame = rows["z_frame"]
    helio = pc.equal(frame, HELIOCENTRIC).fill_null(False).to_numpy()
    out = np.where(
        helio, cosmology.cmb_redshift(z, floats(rows, "ra"), floats(rows, "dec")), z
    )
    out[pc.is_null(frame).to_numpy(zero_copy_only=False)] = np.nan
    return out


def _none(n: int) -> Candidate:
    return Candidate(np.full(n, np.nan), np.full(n, np.nan), distance.REDSHIFT)


def _taken(candidate: Candidate, at: np.ndarray, method: str) -> Candidate:
    """The candidate of the object at each position of `at`, NaN where -1."""
    ok = at >= 0
    pick = np.maximum(at, 0)

    def values(array: np.ndarray) -> np.ndarray:
        return (
            np.where(ok, array[pick], np.nan)
            if array.size
            else np.full(at.size, np.nan)
        )

    return Candidate(values(candidate.distance), values(candidate.error), method)


def _as_candidate(adopted: distance.Adopted) -> Candidate:
    return Candidate(adopted.distance, adopted.error, adopted.method)


def _adopted_columns(ids: pa.Array, adopted: distance.Adopted, travel: bool):
    columns = adopted.columns()
    if not travel:
        del columns["light_travel_time"]
    return pa.table({"id": ids, **columns})


@dataclass
class GalaxyTreeExtension:
    """Parents, members and adopted distances, set at the commit."""

    passes: tuple[Source, ...]
    parents: list[Parents]
    systems: Systems | None = None
    # (catalogue, release, id) of the galaxy of the Sun.
    home: tuple[str, str, str] | None = None
    # The counts of `Nuclei.drop`.
    nuclei: dict[str, int] = field(default_factory=dict)
    flow: Callable[[], FlowModel] = FlowModel.load
    name: str = "galaxy tree"
    sources: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.sources = tuple(source.name for source in self.passes)
        self.parents = sorted(self.parents, key=lambda given: given.fallback)

    def build(
        self,
        registry: Registry,
        ids: dict[str, pa.Table],
        ingest: int,
        complete: bool,
    ) -> ExtensionResult:
        counts = {f"nuclei {name}": count for name, count in self.nuclei.items()}
        lines = [f"Gaia rows at galaxy centres: {self.nuclei}"] if self.nuclei else []
        names = [pa.array(["/".join(self.home)] if self.home else [], pa.string())]
        names += [
            _names(given.links[end])
            for given in self.parents
            for end in ("child", "parent")
        ]
        # One call: each call that misses the run reads all of Metadata.
        found = self._resolve(registry, ids, ingest, pa.concat_arrays(names))
        home_id, *ends = np.split(found, np.cumsum([len(n) for n in names])[:-1])
        home = int(home_id[0]) if home_id.size else 0
        child, parent = self._links(ends, counts, lines)

        redshift = _read(registry, ingest, REDSHIFT, REDSHIFT_COLUMNS)
        population = _read(registry, ingest, POPULATION, POPULATION_COLUMNS)
        groups = _read(registry, ingest, GALAXY_GROUP, GROUP_COLUMNS)
        order = np.argsort(child)
        child, parent = child[order], parent[order]

        patches = {METADATA.slug: pa.table({"id": child, "parent": parent})}
        member_counts = {}
        for table, rows in ((POPULATION, population), (GALAXY_GROUP, groups)):
            members, sizes = _members(rows["id"].to_numpy(), child, parent)
            patches[table.slug] = members
            member_counts[table.slug] = sizes
            counts[f"{table.slug} rows with members"] = members.num_rows

        flow = self._flow_for(redshift, groups)
        group_measured, group_redshift, group_adopted = _group_distances(groups, flow)
        group_ids = groups["id"].to_numpy()
        listed = floats(groups, "member_count")
        sizes = np.fmax(np.nan_to_num(listed), member_counts[GALAXY_GROUP.slug])
        # The Sun is inside its own group, so that group gives no distance.
        sizes[np.isin(group_ids, _above(home, child, parent))] = 0
        galaxies = _galaxy_distances(
            redshift,
            flow,
            _nearest_group(redshift["id"].to_numpy(), child, parent, group_ids, sizes),
            group_measured,
            group_redshift,
        )
        clusters = _cluster_distances(
            population, child, parent, redshift["id"].to_numpy(), galaxies, home
        )
        for table, rows, adopted in (
            (GALAXY_GROUP, groups, group_adopted),
            (REDSHIFT, redshift, galaxies),
            (POPULATION, population, clusters),
        ):
            columns = _adopted_columns(rows["id"], adopted, table is REDSHIFT)
            if table.slug in patches and patches[table.slug].num_rows:
                columns = _join(columns, patches[table.slug])
            patches[table.slug] = columns
            placed = int(np.isfinite(adopted.distance).sum())
            counts[f"{table.slug} with an adopted distance"] = placed
            lines.append(f"{table.slug}: {placed:,} of {rows.num_rows:,} placed")
            if table is REDSHIFT and rows.num_rows:
                methods = pc.value_counts(adopted.method.drop_null()).to_pylist()
                lines += [f"  by {m['values']}: {m['counts']:,}" for m in methods]
        patches = {slug: rows for slug, rows in patches.items() if rows.num_rows}
        report = "Galaxy tree\n\n" + "\n".join(lines) + "\n"
        return ExtensionResult(
            parts={}, tables={}, key="id", counts=counts, report=report, patches=patches
        )

    def _flow_for(self, *tables: pa.Table) -> FlowModel | None:
        """The flow model, loaded only when a row has a redshift."""
        if any(pc.sum(pc.is_valid(t["z"])).as_py() for t in tables if t.num_rows):
            return self.flow()
        return None

    def _resolve(
        self, registry: Registry, ids: dict[str, pa.Table], ingest: int, query: pa.Array
    ) -> np.ndarray:
        """The ID of each `catalogue/release/id` name of `query`, 0 where none."""
        names, found = [], []
        for source in self.passes:
            rows = ids[source.name]
            prefix = f"{source.catalogue}/{source.release}/"
            names.append(pc.binary_join_element_wise(prefix, rows["catalogue_id"], ""))
            found.append(rows["id"].to_numpy())
        run_names = (
            pa.concat_arrays(
                [
                    n.combine_chunks() if isinstance(n, pa.ChunkedArray) else n
                    for n in names
                ]
            )
            if names
            else pa.array([], pa.string())
        )
        run_ids = np.concatenate([np.zeros(0, np.int64), *found])
        out = _find(run_names, run_ids, query)
        missing = pc.unique(query.filter(pa.array(out == 0)))
        if len(missing):
            directory = registry.tables_dir / METADATA.slug / ingest_name(ingest)
            meta_names, meta_ids = _metadata_ids(directory, missing)
            out = np.where(out == 0, _find(meta_names, meta_ids, query), out)
        return out

    def _links(
        self, ends: list[np.ndarray], counts: dict[str, int], lines: list[str]
    ) -> tuple[np.ndarray, np.ndarray]:
        """The child and the parent ID of each kept link, one per child.
        `ends` holds the child IDs and the parent IDs of each `Parents`."""
        child = parent = np.zeros(0, np.int64)
        overruled = looped = 0
        for given, new_child, new_parent in zip(
            self.parents, ends[::2], ends[1::2], strict=True
        ):
            if self.systems is not None:
                new_child = _roots(self.systems, new_child)
            ok = (new_child > 0) & (new_parent > 0) & (new_child != new_parent)
            lines.append(
                f"{given.name}: {given.links.num_rows:,} links, child without ID"
                f" {int((new_child == 0).sum()):,}, parent without ID"
                f" {int((new_parent == 0).sum()):,}"
            )
            both_child = np.concatenate([child, new_child[ok]])
            both_parent = np.concatenate([parent, new_parent[ok]])
            # The first link of a child wins, and the kept links come first.
            unique, first = np.unique(both_child, return_index=True)
            winner = map_sorted(unique, both_parent[first], both_child, 0)
            overruled += int((winner != both_parent).sum())
            first = np.sort(first)
            both_child, both_parent = both_child[first], both_parent[first]
            loop = _loops(both_child, both_parent)
            # A loop removes only new links.
            loop[: child.size] = False
            looped += int(loop.sum())
            child, parent = both_child[~loop], both_parent[~loop]
        counts |= {
            "parent links": child.size,
            "links overruled": overruled,
            "links in a loop": looped,
        }
        lines.append(
            f"parents set: {child.size:,}; overruled by an earlier link"
            f" {overruled:,}; in a loop {looped:,}"
        )
        return child, parent


def _roots(systems: Systems, child: np.ndarray) -> np.ndarray:
    """Each star of a system as the root of its system."""
    out = child.copy()
    for at in np.flatnonzero((child > 0) & ~np.isin(table_of(child), GALAXY_TABLES)):
        out[at] = systems.root(int(child[at])) or child[at]
    return out


def _metadata_ids(directory, wanted: pa.Array) -> tuple[pa.Array, np.ndarray]:
    """The cross ids of this ingest's Metadata that are in `wanted`, with
    their IDs."""
    parts = pc.split_pattern(wanted, "/", max_splits=2)
    releases = pc.unique(
        pc.binary_join_element_wise(
            pc.list_element(parts, 0), pc.list_element(parts, 1), "/"
        )
    )
    names, ids = [], []
    for path in sorted(directory.glob("*.parquet")):
        rows = pq.read_table(path, columns=["id", "cross_ids"])
        flat = pc.list_flatten(rows["cross_ids"])
        if not len(flat):
            continue
        parent = pc.list_parent_indices(rows["cross_ids"])
        # Only the names of the wanted catalogues are built.
        near = pc.is_in(
            pc.binary_join_element_wise(
                pc.struct_field(flat, "catalogue"),
                pc.struct_field(flat, "release"),
                "/",
            ),
            value_set=releases,
        )
        named = _names(flat.filter(near))
        keep = pc.is_in(named, value_set=wanted)
        names.append(named.filter(keep))
        ids.append(rows["id"].take(parent.filter(near).filter(keep)).to_numpy())
    if not names:
        return pa.array([], pa.string()), np.zeros(0, np.int64)
    return pa.concat_arrays(names), np.concatenate(ids)


def _loops(child: np.ndarray, parent: np.ndarray) -> np.ndarray:
    """True for each link whose chain of parents comes back to it or is too
    long to end. `child` is unique."""
    order = np.argsort(child)
    keys, values = child[order], parent[order]
    up = parent.copy()
    loop = np.zeros(child.size, bool)
    for _ in range(MAX_DEPTH):
        loop |= up == child
        up = map_sorted(keys, values, up, 0)
        if not up.any():
            return loop
    return loop | (up > 0)


def _members(holders: np.ndarray, child: np.ndarray, parent: np.ndarray):
    """The `members` rows of the holders that have members, and the count of
    members of each holder. `child` is sorted."""
    has = np.isin(parent, holders)
    order = np.lexsort((child[has], parent[has]))
    owners, members = parent[has][order], child[has][order]
    found, starts, sizes = np.unique(owners, return_index=True, return_counts=True)
    lists = pa.ListArray.from_arrays(
        pa.array(np.r_[starts, owners.size], pa.int32()), pa.array(members, pa.int64())
    )
    rows = pa.table({"id": pa.array(found, pa.int64()), MEMBERS_COLUMN: lists})
    return rows, map_sorted(found, sizes, holders, 0)


def _join(first: pa.Table, second: pa.Table) -> pa.Table:
    """The columns of both by `id`; `first` holds every ID of `second`."""
    at = pc.index_in(first["id"], value_set=second["id"])
    for name in second.column_names[1:]:
        first = first.append_column(name, second[name].combine_chunks().take(at))
    return first


def _group_distances(
    groups: pa.Table, flow: FlowModel | None
) -> tuple[Candidate, Candidate, distance.Adopted]:
    """The measured and the redshift candidate of each group, and the
    adopted distance."""
    measured = distance.measured(
        floats(groups, "distance_modulus"),
        floats(groups, "distance_modulus_error"),
        distance.GROUP,
    )
    redshift = _redshift(groups, flow, distance.GROUP_BIAS)
    return measured, redshift, distance.adopt([measured, redshift])


def _redshift(rows: pa.Table, flow: FlowModel | None, bias: distance.Bias) -> Candidate:
    if flow is None:
        return _none(rows.num_rows)
    return distance.from_redshift(
        flow,
        floats(rows, "ra"),
        floats(rows, "dec"),
        _cmb_redshift(rows),
        floats(rows, "z_error"),
        distance.REDSHIFT,
        bias=bias,
    )


def _above(id_: int, child: np.ndarray, parent: np.ndarray) -> np.ndarray:
    """The IDs above `id_`, nearest first. `child` is sorted."""
    found = []
    up = np.array([id_], np.int64)
    for _ in range(MAX_DEPTH):
        up = map_sorted(child, parent, up, 0)
        if not up[0]:
            break
        found.append(int(up[0]))
    return np.array(found, np.int64)


def _nearest_group(
    ids: np.ndarray,
    child: np.ndarray,
    parent: np.ndarray,
    group_ids: np.ndarray,
    sizes: np.ndarray,
) -> np.ndarray:
    """The position in `group_ids` of the nearest group above each galaxy,
    through its hosts, -1 where none has two or more members. `child` is
    sorted."""
    found = np.full(ids.size, -1, np.int64)
    if not group_ids.size:
        return found
    group_order = np.argsort(group_ids)
    sorted_groups = group_ids[group_order]
    big = sizes[group_order] >= 2
    up = map_sorted(child, parent, ids, 0)
    for _ in range(MAX_DEPTH):
        at = find_sorted(sorted_groups, up)
        hit = (found < 0) & (at >= 0) & big[np.maximum(at, 0)]
        found[hit] = group_order[at[hit]]
        # A galaxy climbs through its hosts only.
        climbing = (found < 0) & (at < 0) & (table_of(up) == REDSHIFT_TABLE) & (up > 0)
        if not climbing.any():
            break
        up = np.where(climbing, map_sorted(child, parent, up, 0), 0)
    return found


def _galaxy_distances(
    rows: pa.Table,
    flow: FlowModel | None,
    group_at: np.ndarray,
    group_measured: Candidate,
    group_redshift: Candidate,
) -> distance.Adopted:
    measured = distance.measured(
        floats(rows, "distance_modulus"),
        floats(rows, "distance_modulus_error"),
        rows["measured_distance_method"],
    )
    # The galaxy list gives a distance in pc with its bounds.
    listed = Candidate(
        floats(rows, "distance") / distance.PC_PER_MPC,
        (floats(rows, "distance_upper") - floats(rows, "distance_lower"))
        / 2
        / distance.PC_PER_MPC,
        rows["distance_method"],
    )
    own = _as_candidate(distance.adopt([measured, listed]))
    return distance.adopt_galaxy(
        own,
        _taken(group_measured, group_at, distance.GROUP),
        _taken(group_redshift, group_at, distance.GROUP_REDSHIFT),
        _redshift(rows, flow, distance.OWN_BIAS),
    )


def _position(ids: np.ndarray, keys: np.ndarray) -> np.ndarray:
    """The position of each key in `ids`, -1 where missing."""
    order = np.argsort(ids)
    at = find_sorted(ids[order], keys)
    return np.where(at >= 0, order[np.maximum(at, 0)], -1) if ids.size else at


def _cluster_distances(
    rows: pa.Table,
    child: np.ndarray,
    parent: np.ndarray,
    galaxy_ids: np.ndarray,
    galaxies: distance.Adopted,
    home: int,
) -> distance.Adopted:
    """The adopted distances of the clusters."""
    host = map_sorted(child, parent, rows["id"].to_numpy(), 0)
    at = np.where(host != home, _position(galaxy_ids, host), -1)
    own = Candidate(
        floats(rows, "distance") / distance.PC_PER_MPC,
        floats(rows, "distance_error") / distance.PC_PER_MPC,
        rows["distance_method"],
    )
    at = np.where(np.isnan(own.distance), at, -1)
    taken = _taken(_as_candidate(galaxies), at, distance.HOST)
    return distance.adopt([own, taken])
