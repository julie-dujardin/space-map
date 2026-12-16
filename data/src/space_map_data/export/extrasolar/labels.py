"""The name trees `mw/label` and `gx/label`.

A name tree holds the rows of its render tree (`mw` or `gx`) that a client
can give a halo and a label. It has the frame, root, keys and offsets of its
render tree (`render.py`), and a node keeps NODE_ROWS rows. A row has the
place and the visibility range of a render row, so a client shows its label
where the point draws. A row's `rank` tells why its name is shown: RANK_IAU
for an IAU proper name (`name_source` `iau-wgsn`), RANK_OBJECT for the name
of an ID with an object entry (Metadata `object`), RANK_NAME for any other
name. Nearly all names of RANK_NAME are designations (variable star, Bayer,
Flamsteed, cluster, survey and catalogue designations). A name that is a
number of a star or survey catalogue (CATALOGUE_NAME) has RANK_NAME, also
with an IAU source or an object entry. Every row with RANK_IAU or
RANK_OBJECT has a name row. Of the rows with RANK_NAME, each node of the
render tree gives the NAME_ROWS with the largest range, so a client has
names to show where no notable object is.

The root of a star system (Metadata `system`) carries the name of its
system, when that name is no catalogue number. Such a system has one row.
Its IAU members are its drawn members with RANK_IAU. With no IAU member, or
with two or more and a root name that is none of theirs (Alpha Centauri),
the row has the root's ID and name, the best rank of the root and its drawn
members, and the place, range and render node of the drawn member with the
largest range. Otherwise the IAU member with the largest range gives the
row: its place, range, render node, IAU name and RANK_IAU. The row then has
the root's ID when the root has that name (Sirius), else the member's ID
(Acrux in Alpha Crucis). The other members have no row. When the root has no
name, or a catalogue number as name, each member has its own row. So a
row's `id` is the ID whose name it shows.

A row's `size` is the radius in pc of the place that its ID is, as a client
gives it to a body (`place_radii`), and 0 where it has none. A client then
hands the halo over to the object's disc without the object's record.

The build reads the render rows and their render nodes from the scratch
files of the render trees in two steps: per region, the Metadata rows that
can name a row and the render rows that can take a name (`region_names`);
then all regions at once, because a system and a render node can span
regions (`write_rows`).
"""

import re
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.export.extrasolar import galaxy_tree, population, render
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources.names import IAU_WGSN
from space_map_data.extrasolar.tables import (
    CATALOGUE_NUMBER,
    METADATA,
    POPULATION,
    REDSHIFT,
    SYSTEM_TABLE,
    TableDef,
)
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

NODE_ROWS = 2_000
RANK_NAME = 0
RANK_OBJECT = 1
RANK_IAU = 2
# The ranks by name, for `metadata.json`.
RANKS = {"iau": RANK_IAU, "object": RANK_OBJECT, "name": RANK_NAME}
NO_RANK = -1
NO_SYSTEM = -1
COLUMNS = (
    ("x", "float32"),
    ("y", "float32"),
    ("z", "float32"),
    ("range", "float32"),
    ("size", "float32"),
    ("id", "id"),
    ("name", "string"),
    ("rank", "uint8"),
)
MW_TREE = replace(
    render.MW,
    name="mw/label",
    rows_per_node=NODE_ROWS,
    columns=COLUMNS,
    id_columns=(),
)
GX_TREE = replace(
    galaxy_tree.TREE,
    name="gx/label",
    shape_columns=(),
    shape_pixel=0.0,
    rows_per_node=NODE_ROWS,
    columns=COLUMNS,
    id_columns=(),
)
# The rows of RANK_NAME that each render node gives, by name tree. A view
# of far galaxies draws from many render nodes, each with few rows in sight.
NAME_ROWS = {MW_TREE.name: 8, GX_TREE.name: 32}
# The catalogue numbers of a Wikidata label, and those of Gaia and the
# galaxy and exoplanet surveys.
CATALOGUE_NAME = re.compile(
    f"{CATALOGUE_NUMBER}"
    r"|^(Gaia DR\d|2MASX|PGC|LEDA|SDSS|C?WISEA?|DESI|GALEXASC|LAMOST|TIC|KIC|EPIC)"
    r"\s*[-+]?[\dJ]"
)
METADATA_COLUMNS = ["id", "name", "name_source", "object", "system"]
# The Redshift columns of `place_radii`.
REDSHIFT_COLUMNS = ["id", "diameter", "shape_source", "adopted_distance"]
# The arrays of a render row that can take a name, in a region's file.
DRAWN = {
    "id": np.int64,
    "own": np.int8,
    "root": np.int64,
    "x": np.float64,
    "y": np.float64,
    "z": np.float64,
    "range": np.float32,
    "size": np.float32,
    "class": np.uint8,
    "node": np.int32,
}


def _real(table: pa.Table) -> np.ndarray:
    """True where a Metadata row has a name that is no catalogue number."""
    name = table["name"]
    real = pc.and_(
        pc.is_valid(name),
        pc.invert(pc.match_substring_regex(name, CATALOGUE_NAME.pattern)),
    )
    return real.fill_null(False).to_numpy(zero_copy_only=False)


def ranks(table: pa.Table) -> np.ndarray:
    """The rank of each Metadata row, NO_RANK for no name."""
    real = _real(table)
    iau = pc.equal(table["name_source"], IAU_WGSN.name).fill_null(False)
    entry = table["object"].fill_null(False).to_numpy(zero_copy_only=False)
    rank = np.where(entry & real, RANK_OBJECT, RANK_NAME)
    rank = np.where(iau.to_numpy(zero_copy_only=False) & real, RANK_IAU, rank)
    named = table["name"].is_valid().to_numpy(zero_copy_only=False)
    return np.where(named, rank, NO_RANK).astype(np.int8)


def brightest(
    node: np.ndarray, ranges: np.ndarray, ids: np.ndarray, count: int
) -> np.ndarray:
    """True for the `count` rows of each node with the largest range, then
    the lowest ID."""
    out = np.zeros(node.size, bool)
    if not node.size:
        return out
    order = np.lexsort((ids, -ranges, node))
    sorted_node = node[order]
    starts = np.flatnonzero(np.r_[True, sorted_node[1:] != sorted_node[:-1]])
    lengths = np.diff(np.r_[starts, node.size])
    place = np.arange(node.size) - np.repeat(starts, lengths)
    out[order[place < count]] = True
    return out


# Why a Metadata row has its rank or none, for the counts (`_kinds`).
KINDS = (
    "an IAU name",
    "an object entry",
    "rank name: an IAU name or object entry that is a catalogue number",
    "rank name: no object entry or IAU name",
    "left out: no name",
    "left out: no Metadata row",
)
NO_ROW = len(KINDS) - 1


def _kinds(table: pa.Table, rank: np.ndarray) -> np.ndarray:
    """The index in KINDS of each Metadata row."""
    named = table["name"].is_valid().to_numpy(zero_copy_only=False)
    iau = pc.equal(table["name_source"], IAU_WGSN.name).fill_null(False)
    entry = table["object"].fill_null(False).to_numpy(zero_copy_only=False)
    notable = iau.to_numpy(zero_copy_only=False) | entry
    return np.select(
        [rank == RANK_IAU, rank == RANK_OBJECT, notable, named], [0, 1, 2, 3], 4
    ).astype(np.int8)


def _read(
    registry: Registry, table: TableDef, region: int, columns: list[str]
) -> pa.Table:
    rows = registry.read_table(table.slug, region, columns)
    return table.schema.empty_table().select(columns) if rows is None else rows


def place_radii(registry: Registry, region: int) -> tuple[np.ndarray, np.ndarray]:
    """The sorted IDs of a region's galaxies and star clusters with a place
    radius, and that radius in pc, as the client's `placeRadiusPc` gives it.
    A galaxy that draws as a sprite (a shape source of HALF_LIGHT_PER_RADIUS)
    has the radius of its isophotal diameter at its adopted distance. A star
    cluster has `population.size`."""
    galaxies = _read(registry, REDSHIFT, region, REDSHIFT_COLUMNS)
    sprite = pc.is_in(
        galaxies["shape_source"],
        pa.array(list(galaxy_tree.HALF_LIGHT_PER_RADIUS), pa.string()),
    )
    distance = floats(galaxies, "adopted_distance")
    galaxy = np.where(
        sprite.fill_null(False).to_numpy(zero_copy_only=False) & (distance > 0),
        distance * np.tan(np.radians(floats(galaxies, "diameter") / 120)),
        np.nan,
    )
    clusters = _read(registry, POPULATION, region, population.COLUMNS)
    ids = np.concatenate([galaxies["id"].to_numpy(), clusters["id"].to_numpy()])
    radius = np.concatenate([galaxy, population.size(clusters)])
    keep = radius > 0
    ids, radius = ids[keep], radius[keep]
    order = np.argsort(ids, kind="stable")
    return ids[order], radius[order]


def names_file(scratch: Path, region: int) -> Path:
    return scratch / f"{region:03d}.parquet"


def drawn_file(scratch: Path, region: int) -> Path:
    return scratch / "drawn" / f"{region:03d}.npz"


@dataclass(frozen=True)
class NamesJob:
    registry: Registry
    region: int
    # Each name tree, the render scratch of its render tree and the scratch
    # of the name tree.
    trees: tuple[tuple[render.TreeShape, Path, Path], ...]
    # The Metadata rows of every region that can name a row.
    names: Path


def region_names(job: NamesJob) -> list[Counter]:
    """For each tree, write the render rows of a region that can take a
    name: those with RANK_IAU or RANK_OBJECT, those in a star system, and of
    the others with a name the NAME_ROWS of each render node with the
    largest range. Then write the Metadata rows that can name them, and the
    roots that name their systems. Returns the counts of each tree's render
    rows by why they have a rank or none."""
    meta = job.registry.read_table(METADATA.slug, job.region, METADATA_COLUMNS)
    if meta is None:
        meta = METADATA.schema.empty_table().select(METADATA_COLUMNS)
    rank = ranks(meta)
    # A root of a star system is a row of the System table with no system.
    root = meta["system"].is_null().to_numpy(zero_copy_only=False) & (
        table_of(meta["id"].to_numpy()) == SYSTEM_TABLE
    )
    names_system = root & _real(meta)
    kinds = _kinds(meta, rank)
    system = meta["system"].fill_null(NO_SYSTEM).to_numpy()
    ids = meta["id"].to_numpy()
    order = np.argsort(ids, kind="stable")
    ids, kinds, system = ids[order], kinds[order], system[order]
    sorted_rank = rank[order]
    sized, radius = place_radii(job.registry, job.region)
    taken = []
    out = []
    for tree, rows, scratch in job.trees:
        counts: Counter = Counter()
        out.append(counts)
        if not render.scratch_file(rows, job.region, "id").exists():
            continue
        drawn = {
            name: np.load(render.scratch_file(rows, job.region, name))
            for name in ("id", "x", "y", "z", "range", "class", "node")
        }
        kind = map_sorted(ids, kinds, drawn["id"], NO_ROW)
        found = np.bincount(kind, minlength=len(KINDS))
        counts.update(dict(zip(KINDS, found.tolist(), strict=True)))
        own = map_sorted(ids, sorted_rank, drawn["id"], NO_RANK).astype(np.int8)
        drawn["own"] = own
        drawn["size"] = map_sorted(sized, radius, drawn["id"], 0.0)
        drawn["root"] = map_sorted(ids, system, drawn["id"], NO_SYSTEM)
        counts["in a star system"] += int((drawn["root"] != NO_SYSTEM).sum())
        keep = (own > RANK_NAME) | (drawn["root"] != NO_SYSTEM)
        alone = (own == RANK_NAME) & (drawn["root"] == NO_SYSTEM)
        keep[alone] = brightest(
            drawn["node"][alone],
            drawn["range"][alone],
            drawn["id"][alone],
            NAME_ROWS[tree.name],
        )
        taken.append(drawn["id"][keep & (own != NO_RANK)])
        path = drawn_file(scratch, job.region)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, **{name: drawn[name][keep] for name in DRAWN})
    meta_ids = meta["id"].to_numpy()
    named = (rank > RANK_NAME) | names_system
    if taken:
        named |= np.isin(meta_ids, np.concatenate(taken))
    job.names.mkdir(parents=True, exist_ok=True)
    pick = pa.array(named)
    pq.write_table(
        pa.table(
            {
                "id": meta["id"].filter(pick),
                "rank": pa.array(rank[named]),
                "name": meta["name"].filter(pick),
                "names_system": pa.array(names_system[named]),
            }
        ),
        names_file(job.names, job.region),
    )
    return out


def _named(names: Path) -> pa.Table:
    """The `region_names` Metadata rows of every region, sorted by ID."""
    table = pa.concat_tables(
        [pq.read_table(path) for path in sorted(names.glob("*.parquet"))]
    )
    return table.take(pc.sort_indices(table["id"]))


def select(
    drawn: dict[str, np.ndarray],
    named_ids: np.ndarray,
    named_rank: np.ndarray,
    named_name: pa.Array,
    names_system: np.ndarray,
    count: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The rows of a name tree from the `region_names` rows of all regions:
    the index of each in `drawn`, its ID, its rank, and true where an IAU
    member gives its system's row. `named_ids` is sorted, with the rank and
    name of each in `named_rank` and `named_name`, and in `names_system` true
    for a root that names its system. The row of a system is its IAU member
    or its member with the largest range, then the lowest ID (module doc). Of
    the rows with RANK_NAME, each render node keeps the `count` with the
    largest range."""
    by_root = map_sorted(named_ids, names_system, drawn["root"], False)
    root_rank = map_sorted(named_ids, named_rank, drawn["root"], NO_RANK)
    label = np.where(by_root, drawn["root"], drawn["id"])
    rank = np.where(by_root, np.maximum(root_rank, drawn["own"]), drawn["own"])
    member = np.zeros(label.size, bool)
    iau = np.flatnonzero(by_root & (drawn["own"] == RANK_IAU))
    iau = iau[np.lexsort((drawn["id"][iau], -drawn["range"][iau], drawn["root"][iau]))]
    roots = drawn["root"][iau]

    def name(ids: np.ndarray) -> pa.Array:
        return named_name.take(pa.array(find_sorted(named_ids, ids)))

    same = pc.equal(name(drawn["id"][iau]), name(roots))
    same = same.fill_null(False).to_numpy(zero_copy_only=False)
    starts = np.flatnonzero(np.r_[True, roots[1:] != roots[:-1]]) if iau.size else iau
    # The brightest IAU member gives the row of a system with one, or with one of the root's name.
    one = np.diff(np.r_[starts, iau.size]) == 1
    heads = starts[one | np.logical_or.reduceat(same, starts)] if iau.size else iau
    chosen = iau[heads]
    member[chosen] = True
    label[chosen] = np.where(same[heads], roots[heads], drawn["id"][chosen])
    rank[chosen] = RANK_IAU
    left = np.isin(drawn["root"], roots[heads]) & by_root & ~member
    order = np.lexsort((drawn["id"], -drawn["range"], label))
    order = order[~left[order]]
    first = np.ones(order.size, bool)
    first[1:] = label[order][1:] != label[order][:-1]
    starts = np.flatnonzero(first)
    best = np.maximum.reduceat(rank[order], starts) if starts.size else rank[:0]
    keep = best != NO_RANK
    kept, best = order[starts][keep], best[keep]
    plain = best == RANK_NAME
    picked = ~plain
    picked[plain] = brightest(
        drawn["node"][kept[plain]],
        drawn["range"][kept[plain]],
        drawn["id"][kept[plain]],
        count,
    )
    kept, best = kept[picked], best[picked]
    at = np.argsort(kept)
    return kept[at], label[kept[at]], best[at].astype(np.uint8), member[kept[at]]


def write_rows(
    tree: render.TreeShape, scratch: Path, names: Path, classes: dict[str, int]
) -> tuple[list[int], Counter]:
    """Write the rows of a name tree to `scratch` as render scratch rows, with
    their names, from the files of `region_names`. Returns the regions written
    and the counts, with those of the rows of each class in `classes`."""
    pieces = sorted((scratch / "drawn").glob("*.npz"))
    loaded = []
    for path in pieces:
        with np.load(path) as piece:
            loaded.append({name: piece[name] for name in DRAWN})
    drawn = {
        name: np.concatenate([piece[name] for piece in loaded], dtype=kind)
        if loaded
        else np.zeros(0, kind)
        for name, kind in DRAWN.items()
    }
    region = np.repeat(
        np.array([int(path.stem) for path in pieces], np.int64),
        [piece["id"].size for piece in loaded],
    )
    table = _named(names)
    named_ids = table["id"].to_numpy()
    index, label, rank, member = select(
        drawn,
        named_ids,
        table["rank"].to_numpy(),
        table["name"],
        table["names_system"].to_numpy(zero_copy_only=False),
        NAME_ROWS[tree.name],
    )
    counts: Counter = Counter()
    root = drawn["root"][index]
    by_root = (root == label) & ~member
    counts["systems named by their root"] = int(by_root.sum())
    counts["systems named by an IAU member"] = int(member.sum())
    counts["systems named by an IAU member, with its ID"] = int(
        (member & (root != label)).sum()
    )
    system = by_root | member
    members = np.isin(drawn["root"], root[system]) & (drawn["root"] != NO_SYSTEM)
    counts["left out: a member of a system with one row"] = int(
        members.sum() - system.sum()
    )
    counts["a size"] = int((drawn["size"][index] > 0).sum())
    for name, value in RANKS.items():
        counts[f"rank {name}"] = int((rank == value).sum())
    for kind, value in classes.items():
        counts[f"rendered: {kind}"] = int((drawn["class"][index] == value).sum())
    rows = {name: drawn[name][index] for name in ("x", "y", "z", "range", "size")}
    rows |= {"id": label, "rank": rank}
    rows["key"] = render.morton_keys(tree, rows["x"], rows["y"], rows["z"])
    names_of = table["name"].take(pa.array(find_sorted(named_ids, label)))
    regions = np.unique(region[index]).tolist()
    for r in regions:
        pick = region[index] == r
        render.save_rows(scratch, r, {k: v[pick] for k, v in rows.items()})
        render.save_names(scratch, r, label[pick], names_of.filter(pa.array(pick)))
    return regions, counts
