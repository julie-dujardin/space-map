"""The galaxy render tree `gx`.

The tree holds the galaxies of Redshift, and the star clusters of Population
whose host is a galaxy other than the galaxy of the Sun. It uses the octree
of `render.py` in megaparsecs. A position is the comoving distance along the
ICRS direction from the barycentre. Groups, clusters and superclusters of
galaxies are no light sources, so they draw no point. The Milky Way draws at
Sgr A*, the point of its row.

A galaxy is at its adopted distance. Its absolute magnitude comes from W1,
else from V, else it is GALAXY_PLACEHOLDER_MAG, so every placed galaxy
draws. The magnitude uses the luminosity distance of the adopted distance,
with no K-correction. The Milky Way's W1 is an apparent value at the
distance of its point, so the same rule gives its absolute W1. A star cluster
takes its integrated V, else CLUSTER_PLACEHOLDER_MAG.

The colour is g − r (AB). It is the row's own, else the typical g − r of its
morphological type (TYPE_G_R), else NaN. A client draws NaN in a neutral
colour.
"""

import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.export.extrasolar import render
from space_map_data.export.extrasolar.census import GALAXY, STAR_CLUSTER
from space_map_data.export.extrasolar.render import (
    CLASS_GALAXY,
    CLASS_STAR_CLUSTER,
    ROW_ARRAYS,
    TreeShape,
    offset_centre,
    round_mag,
)
from space_map_data.extrasolar import ids
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import (
    METADATA,
    POPULATION,
    REDSHIFT,
    REDSHIFT_TABLE,
    TableDef,
)
from space_map_data.utils.arrays import floats

# The root reaches past the DESI galaxies, about 4.5 Gpc comoving. A node at
# the deepest level is 2^14 / 2^21 Mpc, about 8 kpc, wide. Few galaxies are
# near the Sun, so the Local Group is in shallow nodes, far from their
# centres. So the offsets start from the point of a node nearest the
# barycentre.
TREE = TreeShape(
    "gx",
    float(2**13),
    offset_centre(float(2**13), 2**-16),
    21,
    render.OFFSETS_FROM_NEAREST,
)
UNITS = "Mpc"
FRAME = "ICRS equatorial axes, origin at the solar system barycentre, comoving"
# Keyed by census kind, so the census splits the tree's bytes by them.
CLASSES = {GALAXY: CLASS_GALAXY, STAR_CLUSTER: CLASS_STAR_CLUSTER}
# The naked-eye limit of the stars, 6.5 in V, less 3 mag, a typical V − W1
# of a galaxy. V − K is 3.0 to 3.3 from Sbc to E (Fukugita, Shimasaku &
# Ichikawa 1995, Table 3), and K − W1 is about 0.1. A client sets its own
# limit.
RANGE_LIMIT_MAG = 3.5
# The absolute magnitude of a galaxy with no W1 and no V. It is that of a
# faint dwarf, so the galaxy draws only near.
GALAXY_PLACEHOLDER_MAG = -12.0
# The absolute V of a star cluster with no integrated V, that of a faint
# globular cluster.
CLUSTER_PLACEHOLDER_MAG = -5.0
# The g − r (AB, z = 0) of each broad morphological type (Fukugita, Shimasaku
# & Ichikawa 1995, PASP 107, 945, Table 3, SDSS).
TYPE_G_R = {"E": 0.77, "S0": 0.68, "Sab": 0.66, "Sbc": 0.52, "Scd": 0.48, "Im": 0.20}
# The broad type of each spiral stage. Fukugita et al. group Sdm with Im.
_STAGES = {
    "0": "S0",
    "a": "Sab",
    "ab": "Sab",
    "b": "Sbc",
    "bc": "Sbc",
    "c": "Scd",
    "cd": "Scd",
    "d": "Scd",
    "dm": "Im",
    "m": "Im",
}
_EARLY = re.compile(r"[dc]?E|d?Sph")
_IRREGULAR = re.compile(r"BCD|dIrr|dIm|Irr|Ir|Im|IA?B|I\b")
_SPIRAL = re.compile(r"d?S(?:A|B|AB)?(?:\([^)]*\))?(dm|cd|bc|ab|0|a|b|c|d|m)")

REDSHIFT_COLUMNS = [
    "id",
    "ra",
    "dec",
    "adopted_distance",
    "w1_mag",
    "v_mag",
    "g_mag",
    "r_mag",
    "morphological_type",
]
POPULATION_COLUMNS = ["id", "ra", "dec", "adopted_distance", "integrated_v_mag"]


def broad_type(text: str) -> str | None:
    """The key of TYPE_G_R for a revised Hubble type or an LVG dwarf class,
    None for a type with no broad colour: a transition dwarf (Tr), an HI
    cloud, or an unknown string."""
    text = text.strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1]
    if _EARLY.match(text):
        return "E"
    if _IRREGULAR.match(text):
        return "Im"
    if spiral := _SPIRAL.match(text):
        return _STAGES[spiral.group(1)]
    return None


@cache
def _type_g_r(text: str) -> float:
    return TYPE_G_R.get(broad_type(text) or "", np.nan)


def type_colour(types: pa.Array | pa.ChunkedArray) -> np.ndarray:
    """The g − r of each morphological type, NaN where it has none."""
    unique = pc.unique(types.drop_null())
    colours = np.array([_type_g_r(t) for t in unique.to_pylist()] + [np.nan])
    at = pc.index_in(types, unique).fill_null(len(unique)).to_numpy()
    return colours[at]


def absolute(apparent: np.ndarray, distance_pc: np.ndarray) -> np.ndarray:
    """The absolute magnitude at a comoving distance, through the luminosity
    distance."""
    z = cosmology.redshift_of_comoving(distance_pc / PC_PER_MPC)
    return apparent - 5 * np.log10(distance_pc * (1 + z) / 10)


def visibility_range(abs_mag: np.ndarray) -> np.ndarray:
    """Megaparsecs at which an object of `abs_mag` reaches RANGE_LIMIT_MAG."""
    return 10.0 ** ((RANGE_LIMIT_MAG - abs_mag) / 5 + 1) / PC_PER_MPC


def _first(*candidates: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The first finite value of each row, and the index of its candidate,
    -1 for none."""
    value = np.full(len(candidates[0]), np.nan)
    which = np.full(len(candidates[0]), -1, np.int8)
    for index, values in enumerate(candidates):
        take = np.isnan(value) & np.isfinite(values)
        value[take] = values[take]
        which[take] = index
    return value, which


def galaxy_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Redshift rows, without the key. The counts are of
    the rows with a distance."""
    counts: Counter = Counter()
    distance = floats(table, "adopted_distance")
    placed = np.isfinite(distance)
    mag, band = _first(
        absolute(floats(table, "w1_mag"), distance),
        absolute(floats(table, "v_mag"), distance),
    )
    for index, name in enumerate(("magnitude: W1", "magnitude: V")):
        counts[name] = int((placed & (band == index)).sum())
    counts["magnitude: placeholder"] = int((placed & (band < 0)).sum())
    mag = np.where(band < 0, GALAXY_PLACEHOLDER_MAG, mag)
    colour, way = _first(
        floats(table, "g_mag") - floats(table, "r_mag"),
        type_colour(table["morphological_type"]),
    )
    for index, name in enumerate(("colour: g - r", "colour: type")):
        counts[name] = int((placed & (way == index)).sum())
    counts["colour: none"] = int((placed & (way < 0)).sum())
    return _rows(table, distance, mag, colour, CLASS_GALAXY), counts


def cluster_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Population rows, without the key. The counts are of
    the rows with a distance."""
    distance = floats(table, "adopted_distance")
    mag = absolute(floats(table, "integrated_v_mag"), distance)
    no_mag = np.isfinite(distance) & np.isnan(mag)
    counts = Counter({"cluster magnitude: placeholder": int(no_mag.sum())})
    mag = np.where(np.isnan(mag), CLUSTER_PLACEHOLDER_MAG, mag)
    colour = np.full(table.num_rows, np.nan)
    return _rows(table, distance, mag, colour, CLASS_STAR_CLUSTER), counts


def _rows(
    table: pa.Table,
    distance_pc: np.ndarray,
    mag: np.ndarray,
    colour: np.ndarray,
    class_: int,
) -> dict[str, np.ndarray]:
    mpc = distance_pc / PC_PER_MPC
    x, y, z = cosmology.unit_vectors(floats(table, "ra"), floats(table, "dec")).T * mpc
    mag = round_mag(mag)
    return {
        "id": table["id"].to_numpy(),
        "x": x,
        "y": y,
        "z": z,
        "range": visibility_range(mag).astype(np.float32),
        "mag": mag.astype(np.float32),
        "colour": round_mag(colour).astype(np.float32),
        "class": np.full(table.num_rows, class_, np.uint8),
    }


def _read(registry: Registry, table: TableDef, region: int, columns: list[str]):
    rows = registry.read_table(table.slug, region, columns)
    return table.schema.empty_table().select(columns) if rows is None else rows


def hosted(
    registry: Registry, region: int, ids_: pa.ChunkedArray, home: int | None
) -> np.ndarray:
    """Which of `ids_` have a galaxy other than `home` as Metadata parent."""
    # A region with no star cluster reads no Metadata.
    if not len(ids_):
        return np.zeros(0, bool)
    meta = _read(registry, METADATA, region, ["id", "parent"])
    at = pc.index_in(ids_, meta["id"]).fill_null(-1).to_numpy()
    # Index -1, an ID with no Metadata row, takes the 0 at the end.
    parent = np.append(meta["parent"].fill_null(0).to_numpy(), 0)[at]
    return (ids.table_of(parent) == REDSHIFT_TABLE) & (parent != (home or 0))


@dataclass(frozen=True)
class RowsJob:
    registry: Registry
    region: int
    scratch: Path
    # The galaxy of the Sun. This tree leaves out its star clusters.
    home: int | None


def regions(registry: Registry) -> list[int]:
    """The regions with a Redshift or a Population row."""
    found = registry.table_regions(REDSHIFT.slug)
    return sorted({*found, *registry.table_regions(POPULATION.slug)})


def region_rows(job: RowsJob) -> tuple[int, Counter]:
    """Write the render rows of one region to the scratch directory."""
    galaxies = _read(job.registry, REDSHIFT, job.region, REDSHIFT_COLUMNS)
    clusters = _read(job.registry, POPULATION, job.region, POPULATION_COLUMNS)
    counts = Counter({"galaxies": galaxies.num_rows})
    keep = hosted(job.registry, job.region, clusters["id"], job.home)
    counts["star clusters in another galaxy"] = int(keep.sum())
    counts["left out: star clusters of the Milky Way or of no galaxy"] = int(
        (~keep).sum()
    )
    clusters = clusters.filter(pa.array(keep))
    parts = []
    for rows, found in (galaxy_rows(galaxies), cluster_rows(clusters)):
        parts.append(rows)
        counts.update(found)
    rows = {name: np.concatenate([part[name] for part in parts]) for name in parts[0]}
    placed = np.isfinite(rows["x"])
    counts["dropped: no distance"] = int((~placed).sum())
    inside = placed & render.inside_root(TREE, rows["x"], rows["y"], rows["z"])
    counts["dropped: outside the root cube"] = int((placed & ~inside).sum())
    rows = {name: values[inside] for name, values in rows.items()}
    rows["key"] = render.morton_keys(TREE, rows["x"], rows["y"], rows["z"])
    for class_name, number in CLASSES.items():
        counts[f"rendered: {class_name}"] = int((rows["class"] == number).sum())
    for name, values in rows.items():
        path = render.scratch_file(job.scratch, job.region, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, np.ascontiguousarray(values, ROW_ARRAYS[name]))
    return job.region, counts
