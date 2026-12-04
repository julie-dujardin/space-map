"""The galaxy render tree `gx`.

The tree holds the galaxies of Redshift, and the star clusters of Population
whose host is a galaxy other than the galaxy of the Sun. It uses the octree
of `render.py` in megaparsecs. A position is the comoving distance along the
ICRS direction from the barycentre. Groups, clusters and superclusters of
galaxies are no light sources, so they draw no point. The Milky Way draws at
Sgr A*, the point of its row.

A galaxy is at its adopted distance. Its absolute magnitude is a W1. It
comes from the first of BANDS that the galaxy has: W1; a measured Ks less
the typical Ks − W1 of its broad type (KS_W1); the LVDB's V less the
typical V − W1 (V_W1); an LVG Ks estimated from B, less KS_W1; a partial W1
(`w1_partial`); else GALAXY_PLACEHOLDER_MAG, so every placed galaxy draws.
The LVDB's V wins over W1 and Ks when it gives the brighter magnitude. Each
of them fails on the faint side: W1 and Ks miss the light of faint extended
dwarfs (WLM by 5.8 mag), and V has dust, extinction or a bad value (M 105
by 4.4 mag). The order of the rest is by their scatter against W1. The
magnitude uses the luminosity distance of the adopted distance, with no
K-correction. The Milky Way's W1 is an apparent value at the distance of
its point, so the same rule gives its absolute W1. A star cluster takes
`population.magnitude` at the luminosity distance, as in `mw`. That is a V
magnitude, so its range is to V 6.5, the limit of `mw`, as RANGE_LIMIT_MAG
is for W1. Its `size` is its radius in Mpc (`population.size`); a galaxy
has NaN.

The colour is g − r (AB). It is the row's own, else the typical g − r of its
morphological type (TYPE_G_R), else NaN. A client draws NaN in a neutral
colour.
"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.export.extrasolar import population, render
from space_map_data.export.extrasolar.census import GALAXY, STAR_CLUSTER
from space_map_data.export.extrasolar.render import (
    CLASS_GALAXY,
    CLASS_STAR_CLUSTER,
    ROW_ARRAYS,
    TreeShape,
    offset_centre,
    round_mag,
)
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import POPULATION, REDSHIFT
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
# The absolute magnitude of a galaxy with no W1, Ks or V. It is that of a
# faint dwarf, so the galaxy draws only near.
GALAXY_PLACEHOLDER_MAG = -12.0
# The g − r (AB, z = 0) of each broad morphological type (Fukugita, Shimasaku
# & Ichikawa 1995, PASP 107, 945, Table 3, SDSS).
TYPE_G_R = {"E": 0.77, "S0": 0.68, "Sab": 0.66, "Sbc": 0.52, "Scd": 0.48, "Im": 0.20}
# Ks − W1 (Vega) of each broad morphological type: the median of the HECATE
# galaxies of the type with both bands. The robust scatter is 0.21 (Sab) to
# 0.43 mag (Im). A galaxy with no broad type takes the median of all 80,226.
KS_W1 = {"E": 0.31, "S0": 0.31, "Sab": 0.37, "Sbc": 0.43, "Scd": 0.55, "Im": 0.64}
KS_W1_UNTYPED = 0.40
# V − W1 (Vega) of each broad type: the median of the LVDB galaxies of the
# type with V and an infrared W1 (a W1 that is not partial, else measured Ks
# less KS_W1). The robust scatter is 0.37 (Sbc) to 0.85 mag (E). A galaxy
# with no broad type takes the median of all 319.
V_W1 = {"E": 2.30, "S0": 3.12, "Sab": 3.13, "Sbc": 2.97, "Scd": 2.42, "Im": 2.29}
V_W1_UNTYPED = 2.36
BANDS = ("W1", "Ks", "V", "Ks from B", "partial W1")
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
    "w1_partial",
    "ks_mag",
    "ks_estimated",
    "v_mag",
    "g_mag",
    "r_mag",
    "morphological_type",
]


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


def by_type(
    types: pa.Array | pa.ChunkedArray, values: dict[str, float], untyped: float
) -> np.ndarray:
    """The value of the broad type of each morphological type, `untyped`
    where it has none."""
    unique = pc.unique(types.drop_null())
    found = [values.get(broad_type(t) or "", untyped) for t in unique.to_pylist()]
    at = pc.index_in(types, unique).fill_null(len(unique)).to_numpy()
    return np.array([*found, untyped])[at]


def luminosity_distance(distance_pc: np.ndarray) -> np.ndarray:
    """The luminosity distance in pc of a comoving distance in pc."""
    return distance_pc * (1 + cosmology.redshift_of_comoving(distance_pc / PC_PER_MPC))


def absolute(apparent: np.ndarray, distance_pc: np.ndarray) -> np.ndarray:
    """The absolute magnitude at a comoving distance, through the luminosity
    distance."""
    return apparent - 5 * np.log10(luminosity_distance(distance_pc) / 10)


def visibility_range(abs_mag: np.ndarray, limit: float = RANGE_LIMIT_MAG) -> np.ndarray:
    """Megaparsecs at which an object of `abs_mag` reaches `limit`."""
    return 10.0 ** ((limit - abs_mag) / 5 + 1) / PC_PER_MPC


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


def _flag(table: pa.Table, name: str) -> np.ndarray:
    return table[name].fill_null(False).to_numpy(zero_copy_only=False)


def galaxy_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Redshift rows, without the key. The counts are of
    the rows with a distance."""
    counts: Counter = Counter()
    distance = floats(table, "adopted_distance")
    placed = np.isfinite(distance)
    types = table["morphological_type"]
    w1, partial = floats(table, "w1_mag"), _flag(table, "w1_partial")
    ks = floats(table, "ks_mag") - by_type(types, KS_W1, KS_W1_UNTYPED)
    estimated = _flag(table, "ks_estimated")
    v = absolute(floats(table, "v_mag") - by_type(types, V_W1, V_W1_UNTYPED), distance)
    mag, band = _first(
        absolute(np.where(partial, np.nan, w1), distance),
        absolute(np.where(estimated, np.nan, ks), distance),
        v,
        absolute(np.where(estimated, ks, np.nan), distance),
        absolute(np.where(partial, w1, np.nan), distance),
    )
    brighter = (band < BANDS.index("V")) & (v < mag)
    mag = np.where(brighter, v, mag)
    band = np.where(brighter, BANDS.index("V"), band)
    for index, name in enumerate(BANDS):
        counts[f"magnitude: {name}"] = int((placed & (band == index)).sum())
    counts["magnitude: placeholder"] = int((placed & (band < 0)).sum())
    mag = np.where(band < 0, GALAXY_PLACEHOLDER_MAG, mag)
    colour, way = _first(
        floats(table, "g_mag") - floats(table, "r_mag"),
        by_type(types, TYPE_G_R, np.nan),
    )
    for index, name in enumerate(("colour: g - r", "colour: type")):
        counts[name] = int((placed & (way == index)).sum())
    counts["colour: none"] = int((placed & (way < 0)).sum())
    size = np.full(table.num_rows, np.nan)
    rows = _rows(table, distance, mag, colour, size, CLASS_GALAXY, RANGE_LIMIT_MAG)
    return rows, counts


def cluster_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Population rows, without the key. The counts are of
    the rows with a distance."""
    distance = floats(table, "adopted_distance")
    mag, how = population.magnitude(table, luminosity_distance(distance))
    placed = np.isfinite(distance)
    counts = Counter(
        {
            f"star cluster magnitude: {k}": int(n)
            for k, n in Counter(how[placed]).items()
        }
    )
    colour = np.full(table.num_rows, np.nan)
    size = population.size(table) / PC_PER_MPC
    limit = render.RANGE_LIMIT_MAG
    return _rows(table, distance, mag, colour, size, CLASS_STAR_CLUSTER, limit), counts


def _rows(
    table: pa.Table,
    distance_pc: np.ndarray,
    mag: np.ndarray,
    colour: np.ndarray,
    size: np.ndarray,
    class_: int,
    limit: float,
) -> dict[str, np.ndarray]:
    mpc = distance_pc / PC_PER_MPC
    x, y, z = cosmology.unit_vectors(floats(table, "ra"), floats(table, "dec")).T * mpc
    mag = round_mag(mag)
    return {
        "id": table["id"].to_numpy(),
        "x": x,
        "y": y,
        "z": z,
        "range": visibility_range(mag, limit).astype(np.float32),
        "mag": mag.astype(np.float32),
        "colour": round_mag(colour).astype(np.float32),
        "class": np.full(table.num_rows, class_, np.uint8),
        "size": size.astype(np.float32),
    }


def _read(registry: Registry, region: int) -> pa.Table:
    rows = registry.read_table(REDSHIFT.slug, region, REDSHIFT_COLUMNS)
    return (
        REDSHIFT.schema.empty_table().select(REDSHIFT_COLUMNS) if rows is None else rows
    )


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
    galaxies = _read(job.registry, job.region)
    clusters = population.read(job.registry, job.region)
    counts = Counter({"galaxies": galaxies.num_rows})
    keep = population.hosted(clusters, job.home)
    counts["star clusters in another galaxy"] = int(keep.sum())
    counts["left out: star clusters of the Milky Way or of no galaxy, in mw"] = int(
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
