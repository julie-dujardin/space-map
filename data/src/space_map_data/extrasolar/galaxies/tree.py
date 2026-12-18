"""The tree of galaxies, groups and star clusters, built at the commit.

A catalogue gives the parent of its rows by catalogue ids (`Parents`): the
host of a satellite, the group of a galaxy, the host of a star cluster, the
cluster of a member star. The tree finds the ID of each end, first in the
rows of the run, then in the cross ids of this ingest's Metadata. A child
that no ID holds and whose `Parents` gives its place is the galaxy at that
place (`place_children`). The fallback `Parents` come after all others. An
ID takes its parent from the first `Parents` that reaches one. A new link
whose chain of parents loops or runs past MAX_DEPTH is dropped, so a later
`Parents` can give that ID its parent. A star of a system gives its parent
to the root of the system, so the system is the member and its stars reach
the cluster through `system`.

The extension patches Metadata `parent`, the `members` and the adopted
distance of Redshift, Population and Galaxy group rows (`distance.py`), and
the place, distance and mass of the central black holes (`holes.py`). A ULX
candidate, and an X-ray binary with no catalogue distance, takes the adopted
distance of its galaxy with the method GALAXY, unless that galaxy holds the
Sun. So do the System rows of that binary's system. The
`members` of a row are the IDs whose parent it is. A Galaxy group row also
lists the galaxies below its member galaxies, through their hosts: a
satellite of a member is a member, as the group catalogues count it. A
`members` list is brightest first by apparent magnitude: a galaxy by its W1
(`brightness.py`), a star cluster by its integrated V, else the summed G of its
members, any other member by the magnitude that its `Parents` gives (a star's
G). A member with none comes last. Ties go by ID. Groups take their distance
first. A galaxy whose nearest group above it has two or more members takes the
group's candidates and drops its own redshift. A group above the galaxy of the
Sun gives no candidates, and its catalogue distance is no distance: the
catalogue sees the group from inside. Such a group is at the distance of the
luminosity-weighted centre of the galaxies below it (`distance.MEMBERS`), the
centre that Kourkchi & Tully 2017 give a group, with each galaxy at its
adopted distance. A star cluster in a galaxy that does not hold the Sun
takes the galaxy's distance only when it has no distance of its own. Its own
distance places it better than the distance of the galaxy's centre. The
Extended rows take their links and adopted distance from
`nebulae/distances.py`; the ends of each link resolve in the same call as the
parents.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from scipy.spatial import KDTree

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import ExtensionResult, Source
from space_map_data.extrasolar.galaxies import (
    brightness,
    cosmology,
    depth,
    distance,
    holes,
)
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.extrasolar.galaxies.flow import FlowModel
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.match import GALAXY_KIND, GalaxyMatcher, Pairs, assign
from space_map_data.extrasolar.nebulae import distances as nebula_distances
from space_map_data.extrasolar.nebulae.distances import Links
from space_map_data.extrasolar.registry import Registry, ingest_name
from space_map_data.extrasolar.sources.distances import GALAXY
from space_map_data.extrasolar.sources.magellanic import CloudHosts
from space_map_data.extrasolar.tables import (
    BLACK_HOLE_MASS,
    BLACK_HOLE_TABLE,
    CROSS_ID,
    EXTENDED,
    EXTENDED_TABLE,
    GALAXY_GROUP,
    GALAXY_GROUP_TABLE,
    METADATA,
    POPULATION,
    POPULATION_TABLE,
    REDSHIFT,
    REDSHIFT_TABLE,
    SYSTEM,
    ULX,
    ULX_TABLE,
    X_RAY_BINARY,
    TableDef,
)
from space_map_data.galaxy import surfaces
from space_map_data.galaxy.surfaces import Surface
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

logger = logging.getLogger(__name__)

PARENTS = pa.schema([pa.field("child", CROSS_ID), pa.field("parent", CROSS_ID)])
# Steps up the tree. A longer chain is a loop: satellite, host, group,
# cluster, piece of a supercluster and supercluster are six.
MAX_DEPTH = 16
HELIOCENTRIC = "heliocentric"
CMB = "cmb"
MEMBERS_COLUMN = "members"
# The tables whose rows are no stars of a system.
GALAXY_TABLES = (
    REDSHIFT_TABLE,
    POPULATION_TABLE,
    GALAXY_GROUP_TABLE,
    EXTENDED_TABLE,
    BLACK_HOLE_TABLE,
    ULX_TABLE,
)
# arcsec. The position error of a listed child and of a galaxy's point in
# `place_children`. Tully 2015 and NED-LVS put one galaxy 0.5″ apart
# (median), 1.6″ (p95). With the places moved 1°, no member of Tully 2015 or
# Kourkchi & Tully 2017 finds a galaxy.
PLACE_ERROR = 1.0
PLACE_MATCHER = GalaxyMatcher(n_sigma=3.0)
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
POPULATION_COLUMNS = (
    "id",
    "ra",
    "dec",
    "distance",
    "distance_error",
    "distance_method",
    "age",
)
CLUSTER_MAG_COLUMNS = ("id", "integrated_v_mag", "integrated_g_mag")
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
    # ICRS `ra`, `dec` (deg) and heliocentric `z` (NaN where unknown) of the
    # child of each link, for `place_children`.
    places: pa.Table | None = None
    # The apparent magnitude of the child of each link, NaN where unknown.
    mags: np.ndarray | None = None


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

    def rows(self, roots: np.ndarray) -> tuple[np.ndarray, np.ndarray]: ...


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


def cmb_redshifts(rows: pa.Table) -> np.ndarray:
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


def place_children(
    places: pa.Table, galaxies: pa.Table, taken: np.ndarray
) -> np.ndarray:
    """The ID of the galaxy of `galaxies` (Redshift rows) at each of
    `places` (as `Parents.places`) by PLACE_MATCHER, 0 where none. A galaxy
    of `taken` is another galaxy. Each galaxy goes to one place at most."""
    out = np.zeros(places.num_rows, np.int64)
    placed = np.isfinite(floats(galaxies, "ra")) & np.isfinite(floats(galaxies, "dec"))
    free = np.flatnonzero(placed & ~np.isin(galaxies["id"].to_numpy(), taken))
    ra, dec = floats(places, "ra"), floats(places, "dec")
    # KDTree refuses a NaN query.
    known = np.flatnonzero(np.isfinite(ra) & np.isfinite(dec))
    if not free.size or not known.size:
        return out
    z = cosmology.cmb_redshift(floats(places, "z"), ra, dec)
    key_ra, key_dec = floats(galaxies, "ra")[free], floats(galaxies, "dec")[free]
    key_z = cmb_redshifts(galaxies)[free]
    radius = PLACE_MATCHER.radius(np.array([PLACE_ERROR]), np.array([np.nan]))[0]
    found = KDTree(cosmology.unit_vectors(key_ra, key_dec)).query_ball_point(
        cosmology.unit_vectors(ra[known], dec[known]),
        2 * np.sin(np.radians(radius / 3600) / 2),
    )
    row = np.repeat(known, [len(f) for f in found])
    key = np.concatenate([np.zeros(0, np.int64), *map(np.asarray, found)]).astype(
        np.int64
    )
    nan = np.full(row.size, np.nan)
    kind = pa.array([GALAXY_KIND] * row.size, pa.string())
    pairs = Pairs(
        separation=sky.separation(ra[row], dec[row], key_ra[key], key_dec[key]),
        row_error=np.full(row.size, PLACE_ERROR),
        row_size=nan,
        row_mag=nan,
        row_kind=kind,
        key_error=np.full(row.size, PLACE_ERROR),
        key_size=nan,
        key_mag=nan,
        key_kind=kind,
        row_z=z[row],
        key_z=key_z[key],
    )
    kept = assign(row, key, PLACE_MATCHER.score(pairs))
    out[row[kept]] = galaxies["id"].to_numpy()[free[key[kept]]]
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
    # (catalogue, release, id) of the galaxy of each Magellanic Cloud, by
    # its name in `magellanic.CLOUD_NAMES`. Its star clusters and nebulae
    # take the depth of its surfaces.
    clouds: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    flow: Callable[[], FlowModel] = FlowModel.load
    load_surfaces: Callable[[], dict[tuple[str, str], Surface]] = surfaces.load
    # The IDs that the nebula catalogues name in the Extended link columns.
    links: list[Links] = field(default_factory=list)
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
        names.append(
            pa.array(["/".join(key) for key in self.clouds.values()], pa.string())
        )
        names += [
            _names(given.links[end])
            for given in self.parents
            for end in ("child", "parent")
        ]
        names += [
            _names(given.links[end])
            for given in self.links
            for end in ("child", "parent")
        ]
        # One call: each call that misses the run reads all of Metadata.
        # The catalogues of the children that a `Parents` places.
        holding = pa.array(
            sorted(
                {
                    _release(g)
                    for g in self.parents
                    if g.places is not None and g.links.num_rows
                }
            ),
            pa.string(),
        )
        found, held = self._resolve(
            registry, ids, ingest, pa.concat_arrays(names), holding
        )
        home_id, cloud_ids, *ends = np.split(
            found, np.cumsum([len(n) for n in names])[:-1]
        )
        clouds = self._clouds(cloud_ids)
        link_ends = ends[2 * len(self.parents) :]
        ends = ends[: 2 * len(self.parents)]
        home = int(home_id[0]) if home_id.size else 0
        redshift = _read(registry, ingest, REDSHIFT, REDSHIFT_COLUMNS)
        self._place(redshift, held, ends, counts, lines)
        child, parent, mags = self._links(ends, counts, lines)

        population = _read(registry, ingest, POPULATION, POPULATION_COLUMNS)
        groups = _read(registry, ingest, GALAXY_GROUP, GROUP_COLUMNS)
        order = np.argsort(child)
        child, parent = child[order], parent[order]
        mags = _member_mags(registry, ingest, child, mags[order])

        patches = {METADATA.slug: pa.table({"id": child, "parent": parent})}
        member_counts = {}
        for table, rows, holder in (
            (REDSHIFT, redshift, parent),
            (POPULATION, population, parent),
            (GALAXY_GROUP, groups, _above_hosts(child, parent)),
        ):
            members, sizes = _members(rows["id"].to_numpy(), child, holder, mags)
            patches[table.slug] = members
            member_counts[table.slug] = sizes
            counts[f"{table.slug} rows with members"] = members.num_rows
        empty = groups.num_rows - patches[GALAXY_GROUP.slug].num_rows
        counts["galaxy-group rows without members"] = empty
        lines.append(f"{GALAXY_GROUP.slug}: {empty:,} rows list no member")

        flow = self._flow_for(redshift, groups)
        group_measured, group_redshift, group_adopted = _group_distances(groups, flow)
        group_ids = groups["id"].to_numpy()
        listed = floats(groups, "member_count")
        sizes = np.fmax(np.nan_to_num(listed), member_counts[GALAXY_GROUP.slug])
        # The Sun is inside its own group, so that group gives no distance.
        around = np.isin(group_ids, _above(home, child, parent))
        sizes[around] = 0
        galaxies = _galaxy_distances(
            redshift,
            flow,
            _nearest_group(redshift["id"].to_numpy(), child, parent, group_ids, sizes),
            group_measured,
            group_redshift,
        )
        group_adopted = _centred_on_members(
            group_adopted, group_ids, around, child, parent, mags, redshift, galaxies
        )
        for at in np.flatnonzero(around):
            lines.append(
                f"group {group_ids[at]} holds the Sun: at"
                f" {group_adopted.distance[at]:.4f} Mpc, the centre of its galaxies"
            )
        clusters, cluster_credits = _cluster_distances(
            registry,
            ingest,
            population,
            child,
            parent,
            redshift["id"].to_numpy(),
            galaxies,
            home,
            clouds,
        )
        central = _read(registry, ingest, BLACK_HOLE_MASS, holes.COLUMNS)
        if central.num_rows:
            patches[BLACK_HOLE_MASS.slug] = _hole_columns(
                central, child, parent, redshift, galaxies, counts, lines
            )
        hosted = _Hosted(self.systems, child, parent, redshift, galaxies, home)
        candidates = _read(registry, ingest, ULX, ("id",))
        if candidates.num_rows:
            taken = hosted.distances(candidates["id"].to_numpy())
            counts["ULX candidates without a host galaxy"] = int(
                np.isnan(taken.distance).sum()
            )
            patches[ULX.slug] = _adopted_columns(
                candidates["id"], distance.adopt([taken]), False
            )
        binaries = _read(registry, ingest, X_RAY_BINARY, XRAY_COLUMNS)
        if binaries.num_rows:
            patches |= _xray_patches(binaries, hosted, counts, lines)
        nebulae = _read(registry, ingest, EXTENDED, nebula_distances.EXTENDED_COLUMNS)
        links: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for given, nebula, target in zip(
            self.links, link_ends[::2], link_ends[1::2], strict=True
        ):
            known = links.get(given.column, (np.zeros(0, np.int64),) * 2)
            links[given.column] = (
                np.concatenate([known[0], nebula]),
                np.concatenate([known[1], target]),
            )
            counts[f"{given.name} links"] = int(((nebula > 0) & (target > 0)).sum())
            lines.append(
                f"{given.name}: {given.links.num_rows:,} links, nebula without ID"
                f" {int((nebula == 0).sum()):,}, target without ID"
                f" {int((target == 0).sum()):,}"
            )
        hosts = map_sorted(child, parent, nebulae["id"].to_numpy(), 0)
        extended, nebula_adopted = nebula_distances.columns(
            registry,
            ingest,
            nebulae,
            links,
            hosts,
            redshift["id"].to_numpy(),
            galaxies,
            home,
            clouds,
        )
        if extended.num_rows:
            patches[EXTENDED.slug] = extended
            placed = int(np.isfinite(nebula_adopted.distance).sum())
            counts[f"{EXTENDED.slug} with an adopted distance"] = placed
            lines.append(f"{EXTENDED.slug}: {placed:,} of {nebulae.num_rows:,} placed")
            methods = pc.value_counts(nebula_adopted.method.drop_null()).to_pylist()
            lines += [f"  by {m['values']}: {m['counts']:,}" for m in methods]
        for table, rows, adopted in (
            (GALAXY_GROUP, groups, group_adopted),
            (REDSHIFT, redshift, galaxies),
            (POPULATION, population, clusters),
        ):
            columns = _adopted_columns(rows["id"], adopted, table is REDSHIFT)
            if table is POPULATION:
                for name, credit in cluster_credits.items():
                    columns = columns.append_column(name, credit)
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

    def _clouds(self, ids: np.ndarray) -> CloudHosts:
        """The Clouds whose galaxy has an ID; their surfaces load on first
        use."""
        found = {int(at): name for at, name in zip(ids, self.clouds, strict=True) if at}
        return CloudHosts(found, self.load_surfaces)

    def _flow_for(self, *tables: pa.Table) -> FlowModel | None:
        """The flow model, loaded only when a row has a redshift."""
        if any(pc.sum(pc.is_valid(t["z"])).as_py() for t in tables if t.num_rows):
            return self.flow()
        return None

    def _resolve(
        self,
        registry: Registry,
        ids: dict[str, pa.Table],
        ingest: int,
        query: pa.Array,
        holding: pa.Array,
    ) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """The ID of each `catalogue/release/id` name of `query`, 0 where none.
        When the run's rows miss a name, also the IDs that hold an id of each
        `catalogue/release` of `holding` (`_metadata_ids`)."""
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
        if not len(missing):
            return out, {}
        directory = registry.tables_dir / METADATA.slug / ingest_name(ingest)
        meta_names, meta_ids, held = _metadata_ids(directory, missing, holding)
        return np.where(out == 0, _find(meta_names, meta_ids, query), out), held

    def _place(
        self,
        redshift: pa.Table,
        held: dict[str, np.ndarray],
        ends: list[np.ndarray],
        counts: dict[str, int],
        lines: list[str],
    ) -> None:
        """Set each child with a place and no ID in `ends` to the galaxy at
        its place. A galaxy that holds an id of the child's catalogue (`held`
        by `catalogue/release`), or that an earlier child took, is another
        galaxy."""
        placed = [np.zeros(0, np.int64)]
        for at, given in enumerate(self.parents):
            missing = ends[2 * at] == 0
            if given.places is None or not missing.any():
                continue
            child = given.links["child"].combine_chunks()
            none = np.zeros(0, np.int64)
            taken = np.concatenate([held.get(_release(given), none), *placed])
            places = given.places.filter(pa.array(missing))
            found = place_children(places, redshift, taken)
            ends[2 * at][missing] = found
            placed.append(found[found > 0])
            left = child.field("catalogue_id").filter(pa.array(missing))
            left = left.filter(pa.array(found == 0)).to_pylist()
            counts[f"{given.name} children by place"] = int((found > 0).sum())
            lines.append(
                f"{given.name}: {int((found > 0).sum()):,} children without ID take"
                f" the galaxy at their place, {len(left):,} find none"
                + (f": {', '.join(left[:20])}" if left else "")
            )
            if left:
                logger.info(
                    "%s: %d children without ID find no galaxy at their place: %s",
                    given.name,
                    len(left),
                    ", ".join(left),
                )

    def _links(
        self, ends: list[np.ndarray], counts: dict[str, int], lines: list[str]
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The child and the parent ID of each kept link, one per child, and
        the magnitude that its `Parents` gives the child. `ends` holds the
        child IDs and the parent IDs of each `Parents`."""
        child = parent = np.zeros(0, np.int64)
        mags = np.zeros(0)
        overruled = looped = 0
        for given, new_child, new_parent in zip(
            self.parents, ends[::2], ends[1::2], strict=True
        ):
            new_mags = (
                np.full(new_child.size, np.nan) if given.mags is None else given.mags
            )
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
            both_mags = np.concatenate([mags, new_mags[ok]])
            # The first link of a child wins, and the kept links come first.
            unique, first = np.unique(both_child, return_index=True)
            winner = map_sorted(unique, both_parent[first], both_child, 0)
            overruled += int((winner != both_parent).sum())
            first = np.sort(first)
            both_child, both_parent = both_child[first], both_parent[first]
            both_mags = both_mags[first]
            loop = _loops(both_child, both_parent)
            # A loop removes only new links.
            loop[: child.size] = False
            looped += int(loop.sum())
            child, parent = both_child[~loop], both_parent[~loop]
            mags = both_mags[~loop]
        counts |= {
            "parent links": child.size,
            "links overruled": overruled,
            "links in a loop": looped,
        }
        lines.append(
            f"parents set: {child.size:,}; overruled by an earlier link"
            f" {overruled:,}; in a loop {looped:,}"
        )
        return child, parent, mags


def _roots(systems: Systems, child: np.ndarray) -> np.ndarray:
    """Each star of a system as the root of its system."""
    out = child.copy()
    for at in np.flatnonzero((child > 0) & ~np.isin(table_of(child), GALAXY_TABLES)):
        out[at] = systems.root(int(child[at])) or child[at]
    return out


def _release(given: Parents) -> str:
    """The `catalogue/release` of the children of `given`."""
    child = given.links["child"].combine_chunks()
    return f"{child.field('catalogue')[0]}/{child.field('release')[0]}"


def _metadata_ids(
    directory, wanted: pa.Array, holding: pa.Array
) -> tuple[pa.Array, np.ndarray, dict[str, np.ndarray]]:
    """The cross ids of this ingest's Metadata that are in `wanted`, with
    their IDs, and the IDs that hold an id of each `catalogue/release` of
    `holding`."""
    parts = pc.split_pattern(wanted, "/", max_splits=2)
    releases = pc.unique(
        pc.binary_join_element_wise(
            pc.list_element(parts, 0), pc.list_element(parts, 1), "/"
        )
    )
    names, ids, held_releases, held_ids = [], [], [], []
    for path in sorted(directory.glob("*.parquet")):
        rows = pq.read_table(path, columns=["id", "cross_ids"])
        flat = pc.list_flatten(rows["cross_ids"])
        if not len(flat):
            continue
        parent = pc.list_parent_indices(rows["cross_ids"])
        # Only the names of the wanted catalogues are built.
        release = pc.binary_join_element_wise(
            pc.struct_field(flat, "catalogue"), pc.struct_field(flat, "release"), "/"
        )
        near = pc.is_in(release, value_set=releases)
        named = _names(flat.filter(near))
        keep = pc.is_in(named, value_set=wanted)
        names.append(named.filter(keep))
        ids.append(rows["id"].take(parent.filter(near).filter(keep)).to_numpy())
        hold = pc.is_in(release, value_set=holding)
        held_releases.append(release.filter(hold).to_numpy(zero_copy_only=False))
        held_ids.append(rows["id"].take(parent.filter(hold)).to_numpy())
    if not names:
        return pa.array([], pa.string()), np.zeros(0, np.int64), {}
    by_release = np.concatenate([np.zeros(0, object), *held_releases])
    holders = np.concatenate(held_ids)
    held = {str(r): np.unique(holders[by_release == r]) for r in np.unique(by_release)}
    return pa.concat_arrays(names), np.concatenate(ids), held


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


def _member_mags(
    registry: Registry, ingest: int, child: np.ndarray, given: np.ndarray
) -> np.ndarray:
    """The apparent magnitude of each `child` (sorted): a galaxy's W1, a
    star cluster's integrated V, else its summed G, else `given`."""
    ids, mags = [np.zeros(0, np.int64)], [np.zeros(0)]
    directory = registry.tables_dir / REDSHIFT.slug / ingest_name(ingest)
    # A file at a time: Redshift holds millions of rows.
    for path in sorted(directory.glob("*.parquet")):
        rows = pq.read_table(path, columns=["id", *brightness.COLUMNS])
        ids.append(rows["id"].to_numpy())
        mags.append(brightness.apparent(rows)[0])
    clusters = _read(registry, ingest, POPULATION, CLUSTER_MAG_COLUMNS)
    ids.append(clusters["id"].to_numpy())
    v = floats(clusters, "integrated_v_mag")
    mags.append(np.where(np.isfinite(v), v, floats(clusters, "integrated_g_mag")))
    keys, values = np.concatenate(ids), np.concatenate(mags)
    order = np.argsort(keys)
    found = map_sorted(keys[order], values[order], child, np.nan)
    return np.where(np.isfinite(found), found, given)


def _members(
    holders: np.ndarray, child: np.ndarray, parent: np.ndarray, mags: np.ndarray
):
    """The `members` rows of the holders that have members, brightest first
    by `mags` (one per child), and the count of members of each holder.
    `child` is sorted."""
    has = np.isin(parent, holders)
    # NaN sorts last, then the ID.
    order = np.lexsort((child[has], mags[has], parent[has]))
    owners, members = parent[has][order], child[has][order]
    found, starts, sizes = np.unique(owners, return_index=True, return_counts=True)
    lists = pa.ListArray.from_arrays(
        pa.array(np.r_[starts, owners.size], pa.int32()), pa.array(members, pa.int64())
    )
    rows = pa.table({"id": pa.array(found, pa.int64()), MEMBERS_COLUMN: lists})
    return rows, map_sorted(found, sizes, holders, 0)


def _above_hosts(child: np.ndarray, parent: np.ndarray) -> np.ndarray:
    """The parent of each child. A galaxy in a galaxy takes the first parent
    above its hosts, 0 where its hosts have none. `child` is sorted."""
    galaxy = table_of(child) == REDSHIFT_TABLE
    up = parent.copy()
    for _ in range(MAX_DEPTH):
        hosted = galaxy & (up > 0) & (table_of(up) == REDSHIFT_TABLE)
        if not hosted.any():
            break
        up = np.where(hosted, map_sorted(child, parent, up, 0), up)
    return up


def _below(id_: int, child: np.ndarray, parent: np.ndarray) -> np.ndarray:
    """Whether each child is below `id_`, through galaxies and groups."""
    found = np.zeros(child.size, bool)
    reached = np.array([id_], np.int64)
    for _ in range(MAX_DEPTH):
        new = np.isin(parent, reached) & ~found
        if not new.any():
            break
        found |= new
        reached = child[
            new & np.isin(table_of(child), (REDSHIFT_TABLE, GALAXY_GROUP_TABLE))
        ]
    return found


def _centred_on_members(
    adopted: distance.Adopted,
    group_ids: np.ndarray,
    around: np.ndarray,
    child: np.ndarray,
    parent: np.ndarray,
    mags: np.ndarray,
    redshift: pa.Table,
    galaxies: distance.Adopted,
) -> distance.Adopted:
    """`adopted` with each group of `around` at the distance of the
    luminosity-weighted centre of the galaxies below it. `mags` are the
    apparent magnitudes of `child` (sorted), `galaxies` the adopted distances
    of the `redshift` rows. A galaxy with no magnitude or no distance has no
    weight. A group with no weighted galaxy keeps no distance."""
    if not around.any():
        return adopted
    at = _position(redshift["id"].to_numpy(), child)
    known = at >= 0
    pick = np.maximum(at, 0)
    far = np.where(known, galaxies.distance[pick], np.nan)
    error = np.where(known, np.nan_to_num(galaxies.error[pick]), 0.0)
    towards = cosmology.unit_vectors(
        floats(redshift, "ra")[pick], floats(redshift, "dec")[pick]
    )
    luminosity = (far * (1 + cosmology.redshift_of_comoving(far))) ** 2 * 10.0 ** (
        -0.4 * mags
    )
    weighted = np.isfinite(luminosity) & (luminosity > 0)
    found, errors = adopted.distance.copy(), adopted.error.copy()
    method = adopted.method.to_pylist()
    for row in np.flatnonzero(around).tolist():
        use = weighted & _below(int(group_ids[row]), child, parent)
        weight = luminosity[use] / luminosity[use].sum() if use.any() else np.zeros(0)
        centre = (weight[:, None] * far[use, None] * towards[use]).sum(0)
        found[row] = np.linalg.norm(centre) if use.any() else np.nan
        errors[row] = np.hypot.reduce(weight * error[use]) if use.any() else np.nan
        method[row] = distance.MEMBERS if use.any() else None
    return distance.Adopted(found, errors, pa.array(method, pa.string()))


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
        cmb_redshifts(rows),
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


def _hole_columns(
    central: pa.Table,
    child: np.ndarray,
    parent: np.ndarray,
    redshift: pa.Table,
    galaxies: distance.Adopted,
    counts: dict[str, int],
    lines: list[str],
) -> pa.Table:
    """The computed columns of the central black holes from their hosts
    (`holes.py`). `child` is sorted."""
    ids = central["id"].to_numpy()
    host = map_sorted(child, parent, ids, 0)
    at = _position(
        redshift["id"].to_numpy(), np.where(table_of(host) == REDSHIFT_TABLE, host, 0)
    )
    ok = at >= 0
    ra, dec = (
        np.where(ok, floats(redshift, name)[np.maximum(at, 0)], np.nan)
        if redshift.num_rows
        else np.full(ids.size, np.nan)
        for name in ("ra", "dec")
    )
    taken = _taken(_as_candidate(galaxies), at, distance.HOST)
    found, many = np.unique(host[ok], return_counts=True)
    shared = found[many > 1]
    counts |= {
        "central black holes": ids.size,
        "central black holes without a host galaxy": int((~ok).sum()),
        "galaxies with two central black holes": shared.size,
    }
    lines.append(
        f"{BLACK_HOLE_MASS.slug}: {ids.size:,} holes, {int((~ok).sum()):,} without"
        f" a host galaxy, {shared.size:,} galaxies with two"
        + (f": {', '.join(map(str, shared[:20].tolist()))}" if shared.size else "")
    )
    return holes.columns(central, ra, dec, taken)


@dataclass
class _Hosted:
    """The adopted distance of the galaxy of an ID: its parent, or for a star
    of a system the parent of its root. `child` is sorted."""

    systems: Systems | None
    child: np.ndarray
    parent: np.ndarray
    redshift: pa.Table
    galaxies: distance.Adopted
    home: int

    def roots(self, ids: np.ndarray) -> np.ndarray:
        return ids if self.systems is None else _roots(self.systems, ids)

    def distances(self, ids: np.ndarray) -> Candidate:
        """The candidate of each ID, NaN where its parent is no galaxy or the
        galaxy of the Sun."""
        host = map_sorted(self.child, self.parent, self.roots(ids), 0)
        host = np.where(
            (table_of(host) == REDSHIFT_TABLE) & (host != self.home), host, 0
        )
        at = _position(self.redshift["id"].to_numpy(), host)
        return _taken(_as_candidate(self.galaxies), at, GALAXY)


# The X-ray binary columns that `_xray_patches` reads.
XRAY_SOURCE = X_RAY_BINARY.group("x_ray_binary").source_column
XRAY_COLUMNS = ("id", "distance_catalogue", XRAY_SOURCE)


def _xray_patches(
    binaries: pa.Table, hosted: _Hosted, counts: dict[str, int], lines: list[str]
) -> dict[str, pa.Table]:
    """The adopted distance of each X-ray binary with no catalogue distance:
    its galaxy's. The System rows of its system take it as their `distance`,
    and its root also the method GALAXY and the binary's source."""
    ids = binaries["id"].to_numpy()
    taken = hosted.distances(ids)
    own = binaries["distance_catalogue"].is_valid().to_numpy(zero_copy_only=False)
    taken = Candidate(
        np.where(own, np.nan, taken.distance),
        np.where(own, np.nan, taken.error),
        taken.method,
    )
    adopted = distance.adopt([taken])
    placed = np.isfinite(adopted.distance)
    counts["X-ray binaries at their galaxy's distance"] = int(placed.sum())
    lines.append(
        f"{X_RAY_BINARY.slug}: {int(placed.sum()):,} binaries at their galaxy's"
        " distance"
    )
    patches = {X_RAY_BINARY.slug: _adopted_columns(binaries["id"], adopted, False)}
    if hosted.systems is None or not placed.any():
        return patches
    roots = hosted.roots(ids[placed])
    node_ids, node_roots = hosted.systems.rows(roots)
    if not node_ids.size:
        return patches
    order = np.argsort(roots)
    at = order[find_sorted(roots[order], node_roots)]
    is_root = node_ids == node_roots
    sources = binaries[XRAY_SOURCE].to_numpy(zero_copy_only=False)[placed][at]
    patches[SYSTEM.slug] = pa.table(
        {
            "id": pa.array(node_ids, pa.int64()),
            "distance": adopted.distance[placed][at] * distance.PC_PER_MPC,
            "distance_method": pa.array(
                [GALAXY if root else None for root in is_root], pa.string()
            ),
            "distance_sources": pa.array(
                [[source] if root else None for source, root in zip(sources, is_root)],
                pa.list_(pa.string()),
            ),
        }
    )
    counts["System rows at their X-ray binary's galaxy distance"] = node_ids.size
    return patches


def _cluster_distances(
    registry: Registry,
    ingest: int,
    rows: pa.Table,
    child: np.ndarray,
    parent: np.ndarray,
    galaxy_ids: np.ndarray,
    galaxies: distance.Adopted,
    home: int,
    clouds: CloudHosts,
) -> tuple[distance.Adopted, dict[str, pa.Array]]:
    """Only clusters without a distance need a depth model."""
    host = map_sorted(child, parent, rows["id"].to_numpy(), 0)
    own = Candidate(
        floats(rows, "distance") / distance.PC_PER_MPC,
        floats(rows, "distance_error") / distance.PC_PER_MPC,
        rows["distance_method"],
    )
    own, placed, credits = depth.place(
        registry.tables_dir,
        ingest,
        rows,
        np.where(host != home, host, 0),
        galaxy_ids,
        galaxies,
        own,
        clouds,
    )
    return distance.adopt([own, placed]), credits
