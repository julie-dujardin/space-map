"""The render trees, and the Milky Way tree `mw`.

A render tree is an octree by visibility range (`TreeShape`). The root is a
cube centred near the solar system barycentre, `half_size` from its centre to
each face. Positions are in ICRS equatorial axes from the barycentre: x to RA
0° Dec 0°, y to RA 90° Dec 0°, z to Dec +90°. A node keeps the `node_rows`
objects with the largest visibility range of the objects in its box that no
ancestor keeps, and passes the rest to its eight children. Ties go by the
order of the rows (cell, then ID). The `mw` tree is in parsecs. The galaxy
tree (`galaxy_tree.py`) uses the same code in megaparsecs, and so do the
nebula trees (`nebulae.py`), with columns of their own.

A node is named "r" for the root, and a child adds its octant digit k to the
name of its parent: bit 0 of k is set when the child is on the +x side of the
centre, bit 1 the +y side, bit 2 the +z side. A node file lists which children
exist and the largest visibility range in each child's subtree, which is the
largest in the child itself. A row's place is a float32 offset from a point
of its node (`offsets_origin`). A tree with a `name` column gives each row
the name that its region's scratch names file holds. A tree with no ID
columns has no ID files.

The visibility range of a light source is the distance at which its apparent
magnitude reaches the tree's limit (RANGE_LIMIT_MAG for `mw`). The rows of a
node file are in order of range, the largest first, then by ID.

A star renders at the distance that `extrasolar.placement` gives it: a
distance from a paper, the distance of its star system, a trusted 5σ parallax,
the distance group, the distance of a planet host's exoplanet catalogue, then a
5σ parallax that fails the cut against spurious stars. The ingest report uses
the same rule. The parallax of an astrometric orbit solution in table 2, where
it is over 5 times its error, stands for the parallax where a parallax places
a star, and for the catalogue distance of a planet host: the orbit fit takes
out the motion of the light centre. The single-star parallax of Point source
still decides whether a parallax places the star. A planet host with no
magnitude takes HOST_PLACEHOLDER_MAG, so every placed host has a row. A star
that a planet record also is and that is drawn as that planet
(`planets.hidden_stars`) has none.

The `mw` tree also holds the star clusters of Population that draw in no
galaxy other than the Milky Way, at their adopted distance
(`population.py`). A row's `size` is the radius in pc of a cluster, NaN for
a star.

The build works in three steps with scratch files on disk: render rows per
region, the node of each row from the whole sky, then the node files in
batches of nodes.
"""

import logging
import struct
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.export.extrasolar import container, population
from space_map_data.export.extrasolar.census import STAR, STAR_CLUSTER
from space_map_data.export.extrasolar.container import Column, Written
from space_map_data.extrasolar import placement
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sky import GAIA_EPOCH, propagate
from space_map_data.extrasolar.sources.hipparcos import g_estimate
from space_map_data.extrasolar.sources.magellanic import bp_rp_from_pseudocolour
from space_map_data.extrasolar.store import with_computed
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)


# The point of a node that the float32 offsets of its rows start from
# (`offsets_origin`).
OFFSETS_FROM_CENTRE = "centre"
OFFSETS_FROM_NEAREST = "nearest-to-origin"


NODE_ROWS = 10_000
NODE_COLUMNS = (
    ("x", "float32"),
    ("y", "float32"),
    ("z", "float32"),
    ("range", "float32"),
    ("mag", "float32"),
    ("colour", "float32"),
    ("class", "uint8"),
    ("size", "float32"),
)
ID_COLUMNS = (("id", "id"),)


@dataclass(frozen=True)
class TreeShape:
    """The name, root, depth and columns of a render tree."""

    name: str
    # From the root's centre to each face, in the tree's unit.
    half_size: float
    centre: tuple[float, float, float]
    # Octree levels that the keys resolve. A node at this depth keeps all its
    # rows.
    key_levels: int
    offsets: str = OFFSETS_FROM_CENTRE
    # The columns of the shape file of a node (`shape_path`); none for a tree
    # with no shapes. The rows job also writes `reach` for each row: the
    # distance at which its shape spans `shape_pixel` (rad), 0 for none.
    shape_columns: tuple[tuple[str, str], ...] = ()
    shape_pixel: float = 0.0
    # None: NODE_ROWS, read when the tree builds.
    rows_per_node: int | None = None
    # The columns of the node files and of the ID files: name, container type.
    columns: tuple[tuple[str, str], ...] = NODE_COLUMNS
    id_columns: tuple[tuple[str, str], ...] = ID_COLUMNS

    @property
    def node_rows(self) -> int:
        """The rows that a node keeps."""
        return NODE_ROWS if self.rows_per_node is None else self.rows_per_node

    @property
    def named(self) -> bool:
        """True when a column takes its rows' names from the names files."""
        return ("name", "string") in (*self.columns, *self.id_columns)

    @property
    def arrays(self) -> tuple[str, ...]:
        """The scratch arrays of a row that the node, ID and shape files take."""
        return tuple(
            dict.fromkeys(
                (
                    "id",
                    *(name for name, _ in self.columns if name != "name"),
                    *(name for name, _ in self.shape_columns),
                )
            )
        )


def offsets_origin(
    tree: TreeShape, centre: tuple[float, float, float], half: float
) -> tuple[float, float, float]:
    """The point that the offsets of a node's rows start from.

    OFFSETS_FROM_CENTRE: the centre of the node's box. OFFSETS_FROM_NEAREST:
    the point of the box nearest the barycentre. An offset is then at most
    twice the row's distance from the barycentre, so float32 keeps each place
    to about 2^-23 of that distance at every depth. Node centres and halves
    are exact in float64, so a client computes the same point.
    """
    if tree.offsets == OFFSETS_FROM_CENTRE:
        return centre
    x, y, z = (min(max(0.0, c - half), c + half) for c in centre)
    return x, y, z


def offset_centre(half_size: float, step: float) -> tuple[float, float, float]:
    """A root centre off the barycentre: `half_size` / 3 on each axis, to the
    nearest `step`. The Sun is then about a third of a node from each face of
    its node at every depth, because 1/3 is 0.0101... in binary. At the
    barycentre, the Sun is on a corner of 8 nodes at every depth, and all of
    them load from the solar system. `step` is a power of 2 well under the
    smallest node, so every node centre is exact in float64."""
    offset = round(half_size / 3 / step) * step
    return offset, offset, offset


MW = TreeShape("mw", float(2**18), offset_centre(float(2**18), 2**-8), 21)
# Naked-eye limit for a dark sky. A client that draws fainter stars scales
# every range by 10^((its limit - RANGE_LIMIT_MAG) / 5).
RANGE_LIMIT_MAG = 6.5
EPOCH = GAIA_EPOCH
# The classes of the render rows, in every tree.
CLASS_STAR = 1
CLASS_GALAXY = 2
CLASS_STAR_CLUSTER = 3
# Magnitudes and colours in the render tree are rounded to this step. The
# step is too small to see, and rounded values compress better.
MAG_STEP = 1 / 1024
# Keyed by census kind, so the census splits the tree's bytes by them.
CLASSES = {STAR: CLASS_STAR, STAR_CLUSTER: CLASS_STAR_CLUSTER}
# Gaia BP - RP from the Hipparcos V - I (Riello et al. 2021, A&A 649, A3,
# Table C.2), valid for V - I from -0.5 to 3.5 with a scatter of 0.082 mag.
BP_RP_FROM_V_I = (-0.01612, 1.274, -0.08143)
V_I_RANGE = (-0.5, 3.5)
# (Teff in K, BP − RP) of the dwarf sequence of Pecaut & Mamajek (2013, ApJS
# 208, 9), table version 2022.04.16, B9V to M8.5V. The frontend gets a Teff
# from a colour by the same rows. Linear between rows; outside them, the
# nearest end. It colours a star with no Gaia colour and no Hipparcos V − I.
TEFF_BP_RP = (
    (2420, 5.1),
    (2570, 4.86),
    (2630, 4.72),
    (2680, 4.65),
    (2740, 4.5),
    (2810, 4.16),
    (2930, 3.71),
    (3060, 3.35),
    (3110, 3.16),
    (3210, 2.94),
    (3270, 2.78),
    (3430, 2.5),
    (3470, 2.39),
    (3560, 2.23),
    (3620, 2.13),
    (3660, 2.09),
    (3770, 1.97),
    (3850, 1.84),
    (3930, 1.79),
    (3990, 1.73),
    (4100, 1.7),
    (4300, 1.53),
    (4440, 1.43),
    (4600, 1.34),
    (4830, 1.21),
    (5100, 1.1),
    (5170, 1.01),
    (5270, 0.983),
    (5380, 0.95),
    (5480, 0.9),
    (5550, 0.88),
    (5600, 0.869),
    (5660, 0.85),
    (5680, 0.841),
    (5720, 0.832),
    (5770, 0.823),
    (5860, 0.803),
    (5930, 0.784),
    (5990, 0.767),
    (6050, 0.719),
    (6180, 0.694),
    (6280, 0.67),
    (6350, 0.64),
    (6550, 0.587),
    (6670, 0.546),
    (6750, 0.518),
    (6820, 0.49),
    (7020, 0.434),
    (7220, 0.377),
    (7400, 0.327),
    (7590, 0.32),
    (7760, 0.263),
    (7910, 0.222),
    (8100, 0.194),
    (8250, 0.166),
    (8600, 0.11),
    (8800, 0.068),
    (9300, 0.005),
    (9700, -0.037),
    (10400, -0.087),
    (10700, -0.12),
)
# Absolute G of a planet host with no magnitude. It is faint, so the host
# draws only near its system.
HOST_PLACEHOLDER_MAG = 15.0
# The sources of G in the render tree, first wins. Measured G comes before
# the estimates of G from V and B − V. A paper's magnitude of a neutron star
# stands for G in its own band (`literature.drawn_magnitude`).
MAG_SOURCES = (
    "Gaia G",
    "SIMBAD G",
    "G estimated from Hipparcos",
    "G estimated from SIMBAD V and B - V",
    "magnitude from an exoplanet catalogue",
    "magnitude from a paper",
)
# The Point source columns that `magnitudes` reads.
MAG_COLUMNS = (
    "phot_g_mean_mag",
    "simbad_g_mag",
    "v_mag",
    "b_v",
    "hp_mag",
    "simbad_v_mag",
    "simbad_b_mag",
    "host_g_mag",
    "host_v_mag",
    "mag_literature",
)
# How a star is placed, besides the source of its distance group.
PARALLAX = "parallax"
SUSPECT_PARALLAX = "parallax flagged as spurious"
CATALOGUE_DISTANCE = "catalogue distance"
NODE_INFO = struct.Struct("<4d2f8fBB6x")
# After NODE_INFO in a tree with shapes: the node's shape range, then each
# child's.
SHAPE_INFO = struct.Struct("<9f4x")
BATCH_ROWS = 4_000_000

COLUMNS = (
    "id",
    "ra",
    "dec",
    "parallax",
    "parallax_error",
    "pmra",
    "pmdec",
    "epoch",
    "distance",
    "distance_lower",
    "distance_upper",
    "distance_source",
    "distance_method",
    *MAG_COLUMNS,
    "phot_bp_mean_mag",
    "phot_rp_mean_mag",
    "v_i",
    "pseudocolour",
    "ruwe",
    "unreliable_astrometry",
    "astrometry_source",
    "hipparcos_photometry_source",
    "simbad_photometry_source",
    "host_distance",
    "host_star_source",
    "white_dwarf_spectrum_source",
)
# Arrays of one render row, in the scratch files.
ROW_ARRAYS = {
    "id": np.int64,
    "x": np.float64,
    "y": np.float64,
    "z": np.float64,
    "range": np.float32,
    "mag": np.float32,
    "colour": np.float32,
    "class": np.uint8,
    "size": np.float32,
    "minor": np.float32,
    "angle": np.float32,
    "key": np.uint64,
    "rank": np.uint8,
}


def node_path(tree: TreeShape, name: str) -> str:
    return f"{tree.name}/node/{name}.bin.gz"


def ids_path(tree: TreeShape, name: str) -> str:
    return f"{tree.name}/id/{name}.bin.gz"


def shape_path(tree: TreeShape, name: str) -> str:
    return f"{tree.name}/shape/{name}.bin.gz"


def bp_rp_from_v_i(v_i: np.ndarray) -> np.ndarray:
    return np.polynomial.polynomial.polyval(np.clip(v_i, *V_I_RANGE), BP_RP_FROM_V_I)


def photometric_bp_rp(table: pa.Table) -> np.ndarray:
    """Gaia BP − RP, else from the Hipparcos V − I; NaN where neither."""
    bp_rp = _floats(table, "phot_bp_mean_mag") - _floats(table, "phot_rp_mean_mag")
    return np.where(np.isfinite(bp_rp), bp_rp, bp_rp_from_v_i(_floats(table, "v_i")))


def bp_rp_from_teff(teff: np.ndarray) -> np.ndarray:
    """BP − RP of a dwarf of this Teff (K); NaN where Teff is NaN."""
    table = np.array(TEFF_BP_RP)
    return np.where(
        np.isfinite(teff), np.interp(teff, table[:, 0], table[:, 1]), np.nan
    )


def visibility_range(abs_mag: np.ndarray) -> np.ndarray:
    """Parsecs at which an object of absolute magnitude `abs_mag` reaches
    RANGE_LIMIT_MAG."""
    return 10.0 ** ((RANGE_LIMIT_MAG - abs_mag) / 5 + 1)


def _part1by2(v: np.ndarray) -> np.ndarray:
    v = v & np.uint64(0x1FFFFF)
    for shift, mask in (
        (32, 0x1F00000000FFFF),
        (16, 0x1F0000FF0000FF),
        (8, 0x100F00F00F00F00F),
        (4, 0x10C30C30C30C30C3),
        (2, 0x1249249249249249),
    ):
        v = (v | (v << np.uint64(shift))) & np.uint64(mask)
    return v


def morton_keys(
    tree: TreeShape, x: np.ndarray, y: np.ndarray, z: np.ndarray
) -> np.ndarray:
    """The octant digits of each position at every depth, the root's first."""
    levels = tree.key_levels
    scale = 2**levels / (2 * tree.half_size)
    key = np.zeros(len(x), np.uint64)
    for axis, values in enumerate((x, y, z)):
        low = tree.centre[axis] - tree.half_size
        cell = np.clip(np.floor((values - low) * scale), 0, 2**levels - 1)
        key |= _part1by2(cell.astype(np.uint64)) << np.uint64(axis)
    return key


def inside_root(
    tree: TreeShape, x: np.ndarray, y: np.ndarray, z: np.ndarray
) -> np.ndarray:
    offsets = [np.abs(v - c) for v, c in zip((x, y, z), tree.centre)]
    return np.maximum.reduce(offsets) < tree.half_size


def round_mag(values: np.ndarray) -> np.ndarray:
    return np.round(values / MAG_STEP) * MAG_STEP


def _floats(table: pa.Table, name: str) -> np.ndarray:
    return table[name].to_numpy().astype(np.float64)


def region_table(registry: Registry, region: int, hidden: np.ndarray) -> pa.Table:
    """The Point source rows of a region that `render_rows` reads, without
    `hidden`, the stars drawn as planets (`planets.hidden_stars`)."""
    table = placement.read_region(registry, region, list(COLUMNS))
    return table.filter(pc.invert(pc.is_in(table["id"], pa.array(hidden, pa.int64()))))


def _valid(table: pa.Table, name: str) -> np.ndarray:
    return table[name].is_valid().to_numpy(zero_copy_only=False)


def magnitudes(table: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """G of each row from the first source in MAG_SOURCES that has one, and
    the index of that source, -1 for none."""
    simbad_v = _floats(table, "simbad_v_mag")
    host_g = _floats(table, "host_g_mag")
    candidates = (
        _floats(table, "phot_g_mean_mag"),
        _floats(table, "simbad_g_mag"),
        g_estimate(
            _floats(table, "v_mag"), _floats(table, "b_v"), _floats(table, "hp_mag")
        ),
        g_estimate(
            simbad_v,
            _floats(table, "simbad_b_mag") - simbad_v,
            np.full(simbad_v.size, np.nan),
        ),
        np.where(np.isfinite(host_g), host_g, _floats(table, "host_v_mag")),
        _floats(table, "mag_literature"),
    )
    mag = np.full(table.num_rows, np.nan)
    source = np.full(table.num_rows, -1, np.int8)
    for index, values in enumerate(candidates):
        take = np.isnan(mag) & np.isfinite(values)
        mag[take] = values[take]
        source[take] = index
    return mag, source


def render_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of `region_table` rows, with counts of how each row was
    placed or why it was dropped. The module docstring gives the order of the
    distances. `colour` is the photometric BP − RP, else that of the Gaia
    pseudocolour, NaN where there is none: `region_rows` fills it from Teff."""
    counts: Counter = Counter()
    counts["rows"] = table.num_rows
    where = placement.placement(table)
    placed = where.placed
    astrometry = table["astrometry_source"].to_numpy(zero_copy_only=False)
    hipparcos = _valid(table, "hipparcos_photometry_source")
    simbad = _valid(table, "simbad_photometry_source")
    host = _valid(table, "host_star_source")
    counts["dropped: flagged as spurious, no Hipparcos, SIMBAD or planet match"] = int(
        (~where.seen & ~placed).sum()
    )
    for name, n in Counter(astrometry[where.seen & ~placed].tolist()).items():
        counts[f"dropped: no distance, {name} astrometry"] = n
    counts["planet host with no distance"] = int((host & ~placed).sum())

    mag, mag_source = magnitudes(table)
    bright = np.isfinite(mag)
    counts["dropped: no magnitude"] = int((placed & ~host & ~bright).sum())
    counts["planet host with no magnitude, placeholder"] = int(
        (placed & host & ~bright).sum()
    )
    keep = placed & (bright | host)
    distance, orbit = placement.star_distance(table, where)
    how = table["distance_source"].to_numpy(zero_copy_only=False).astype(object)
    how[where.by_catalogue] = CATALOGUE_DISTANCE
    # An orbit parallax measures the distance as a parallax does.
    how[where.by_parallax | orbit] = PARALLAX
    how[where.by_suspect] = SUSPECT_PARALLAX
    kept_for = np.select(
        [hipparcos, simbad, host],
        ["a Hipparcos match", "a SIMBAD match", "a planet catalogue"],
        "a literature distance",
    )[keep & where.flagged]
    flagged = where.flagged[keep]
    how, distance, orbit = how[keep], distance[keep], orbit[keep]
    mag, mag_source, bright = mag[keep], mag_source[keep], bright[keep]
    table = table.filter(pa.array(keep))

    ra, dec = _floats(table, "ra"), _floats(table, "dec")
    years = EPOCH - _floats(table, "epoch")
    pmra, pmdec = _floats(table, "pmra"), _floats(table, "pmdec")
    off_epoch = np.isfinite(years) & (years != 0)
    moving = off_epoch & np.isfinite(pmra) & np.isfinite(pmdec)
    if moving.any():
        ra[moving], dec[moving] = propagate(
            ra[moving], dec[moving], pmra[moving], pmdec[moving], years[moving]
        )

    ra_rad, dec_rad = np.radians(ra), np.radians(dec)
    x = distance * np.cos(dec_rad) * np.cos(ra_rad)
    y = distance * np.cos(dec_rad) * np.sin(ra_rad)
    z = distance * np.sin(dec_rad)
    inside = inside_root(MW, x, y, z)
    counts["dropped: outside the root cube"] = int((~inside).sum())
    for name, n in Counter(how[inside].tolist()).items():
        counts[f"placed by {name}"] = n
    counts["distance from an orbit solution"] = int((orbit & inside).sum())
    for name, n in Counter(kept_for[inside[flagged]].tolist()).items():
        counts[f"flagged as spurious, kept for {name}"] = n
    counts[f"moved to J{EPOCH}"] = int((moving & inside).sum())
    counts["not moved, no proper motion"] = int((off_epoch & ~moving & inside).sum())
    # Index 0 is a host with no magnitude, index 1 Gaia G: neither is counted.
    found = np.bincount(mag_source[inside] + 1, minlength=len(MAG_SOURCES) + 1)
    for index, n in enumerate(found[2:], 1):
        counts[MAG_SOURCES[index]] = int(n)

    abs_mag = mag - 5 * np.log10(distance) + 5
    abs_mag = round_mag(np.where(bright, abs_mag, HOST_PLACEHOLDER_MAG))
    # Riello et al. 2021 give no BP − RP from B − V, so SIMBAD gives no colour.
    colour = photometric_bp_rp(table)
    gaia = _valid(table, "phot_bp_mean_mag") & _valid(table, "phot_rp_mean_mag")
    counts["BP - RP from Hipparcos V - I"] = int(
        (~gaia & np.isfinite(colour))[inside].sum()
    )
    # A crowded-field star of the Magellanic Clouds has a pseudocolour only.
    from_pseudocolour, _ = bp_rp_from_pseudocolour(_floats(table, "pseudocolour"))
    pseudo = ~np.isfinite(colour) & np.isfinite(from_pseudocolour)
    counts["BP - RP from the pseudocolour"] = int(pseudo[inside].sum())
    colour = round_mag(np.where(pseudo, from_pseudocolour, colour))

    rows = {
        "id": table["id"].to_numpy(),
        "x": x,
        "y": y,
        "z": z,
        "range": visibility_range(abs_mag).astype(np.float32),
        "mag": abs_mag.astype(np.float32),
        "colour": colour.astype(np.float32),
        "class": np.full(len(x), CLASS_STAR, np.uint8),
        "size": np.full(len(x), np.nan, np.float32),
    }
    rows = {name: values[inside] for name, values in rows.items()}
    rows["key"] = morton_keys(MW, rows["x"], rows["y"], rows["z"])
    counts[f"rendered: {STAR}"] = int(inside.sum())
    return rows, counts


def cluster_rows(table: pa.Table) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Population rows that draw in `mw`, with counts."""
    distance = _floats(table, "adopted_distance")
    placed = np.isfinite(distance)
    mag, how = population.magnitude(table, distance)
    counts = Counter(
        {
            f"star cluster magnitude: {k}": int(n)
            for k, n in Counter(how[placed]).items()
        }
    )
    ra, dec = np.radians(_floats(table, "ra")), np.radians(_floats(table, "dec"))
    x = distance * np.cos(dec) * np.cos(ra)
    y = distance * np.cos(dec) * np.sin(ra)
    z = distance * np.sin(dec)
    inside = placed & inside_root(MW, x, y, z)
    counts["dropped: star cluster with no distance"] = int((~placed).sum())
    counts["dropped: star cluster outside the root cube"] = int(
        (placed & ~inside).sum()
    )
    mag = round_mag(mag)
    rows = {
        "id": table["id"].to_numpy(),
        "x": x,
        "y": y,
        "z": z,
        "range": visibility_range(mag).astype(np.float32),
        "mag": mag.astype(np.float32),
        "colour": np.full(len(x), np.nan, np.float32),
        "class": np.full(len(x), CLASS_STAR_CLUSTER, np.uint8),
        "size": population.size(table).astype(np.float32),
    }
    rows = {name: values[inside] for name, values in rows.items()}
    rows["key"] = morton_keys(MW, rows["x"], rows["y"], rows["z"])
    counts[f"rendered: {STAR_CLUSTER}"] = int(inside.sum())
    return rows, counts


def scratch_file(scratch: Path, region: int, name: str) -> Path:
    return scratch / "rows" / f"{region:03d}.{name}.npy"


def save_rows(scratch: Path, region: int, rows: dict[str, np.ndarray]) -> None:
    for name, values in rows.items():
        path = scratch_file(scratch, region, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, np.ascontiguousarray(values, ROW_ARRAYS[name]))


def names_file(scratch: Path, region: int) -> Path:
    """The IDs and names of a region's rows, for a tree with a `name` ID
    column."""
    return scratch / "rows" / f"{region:03d}.names.parquet"


def save_names(scratch: Path, region: int, ids: np.ndarray, names: pa.Array) -> None:
    path = names_file(scratch, region)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"id": pa.array(ids, pa.int64()), "name": names}), path)


@dataclass(frozen=True)
class RowsJob:
    registry: Registry
    region: int
    scratch: Path
    hidden: np.ndarray
    # The surface values of the interior step (`surface.rows`).
    surface: Path
    # The galaxy of the Sun. The star clusters of other galaxies draw in `gx`.
    home: int | None


def region_rows(job: RowsJob) -> tuple[int, Counter]:
    """Write the render rows of one region to the scratch directory: its
    stars, then its star clusters. A star with no photometric colour takes
    that of a dwarf of its chosen Teff."""
    rows, counts = render_rows(region_table(job.registry, job.region, job.hidden))
    # A region with star clusters only has no surface values.
    if rows["id"].size:
        ids = pa.table({"id": pa.array(rows["id"], pa.int64())})
        teff = floats(with_computed(ids, (job.region,), job.surface, ["teff"]), "teff")
        from_teff = round_mag(bp_rp_from_teff(teff)).astype(np.float32)
        missing = ~np.isfinite(rows["colour"])
        counts["BP - RP from Teff"] = int((missing & np.isfinite(from_teff)).sum())
        rows["colour"] = np.where(missing, from_teff, rows["colour"])
    counts["no colour"] = int((~np.isfinite(rows["colour"])).sum())
    clusters = population.read(job.registry, job.region)
    other = population.hosted(clusters, job.home)
    counts["left out: star clusters of another galaxy, in gx"] = int(other.sum())
    found, cluster_counts = cluster_rows(clusters.filter(pa.array(~other)))
    counts.update(cluster_counts)
    rows = {name: np.concatenate([rows[name], found[name]]) for name in rows}
    save_rows(job.scratch, job.region, rows)
    return job.region, counts


@dataclass
class Node:
    name: str
    depth: int
    centre: tuple[float, float, float]
    half: float
    rows: int = 0
    min_range: float = 0.0
    max_range: float = 0.0
    child_range: list[float] = field(default_factory=lambda: [0.0] * 8)
    # The largest `reach` of the node's rows, and that of each child.
    shape_range: float = 0.0
    child_shape_range: list[float] = field(default_factory=lambda: [0.0] * 8)

    @property
    def child_mask(self) -> int:
        return sum(1 << k for k, r in enumerate(self.child_range) if r > 0)

    def info(self, shapes: bool) -> bytes:
        info = NODE_INFO.pack(
            *self.centre,
            self.half,
            self.min_range,
            self.max_range,
            *self.child_range,
            self.depth,
            self.child_mask,
        )
        if not shapes:
            return info
        return info + SHAPE_INFO.pack(self.shape_range, *self.child_shape_range)


def _range_of(prio: np.ndarray) -> float:
    return float(np.array([prio >> np.uint64(32)], np.uint32).view(np.float32)[0])


def _priorities(ranges: np.ndarray, order: np.ndarray) -> np.ndarray:
    """Range bits over the inverted table position, so a larger range or an
    earlier row comes first, and no two rows tie."""
    prio = np.empty(order.size, np.uint64)
    step = 1 << 24
    for at in range(0, order.size, step):
        part = order[at : at + step]
        prio[at : at + step] = ranges.view(np.uint32)[part].astype(
            np.uint64
        ) << np.uint64(32)
        prio[at : at + step] |= np.uint64(0xFFFFFFFF) - part.astype(np.uint64)
    return prio


def assign(
    tree: TreeShape,
    keys: np.ndarray,
    ranges: np.ndarray,
    reach: np.ndarray | None = None,
) -> tuple[np.ndarray, list[Node]]:
    """The node of each row, and the nodes in pre-order.

    `keys`, `ranges` and the shape `reach` of a tree with shapes are in table
    order. `keys` is sorted in place.
    """
    count = keys.size
    levels = tree.key_levels
    if count >= 2**32:
        raise ValueError("over 2^32 render rows")
    order = np.argsort(keys, kind="stable")
    keys[:] = keys[order]
    prio = _priorities(ranges, order)
    reach = None if reach is None else reach[order]
    node_of = np.full(count, -1, np.int32)
    nodes: list[Node] = []
    full = 0

    def visit(lo, hi, depth, centre, half, name) -> Node | None:
        nonlocal full
        segment = node_of[lo:hi]
        free = segment < 0
        n = int(np.count_nonzero(free))
        if not n:
            return None
        node = Node(name, depth, centre, half)
        index = len(nodes)
        nodes.append(node)
        weights = prio[lo:hi]
        quota = tree.node_rows
        if n <= quota or depth == levels:
            take = free
            if n > quota:
                full += 1
        else:
            candidates = weights[free]
            candidates.partition(n - quota)
            take = free & (weights >= candidates[n - quota])
            del candidates
        segment[take] = index
        kept = weights[take]
        node.rows = int(kept.size)
        node.min_range = _range_of(kept.min())
        node.max_range = _range_of(kept.max())
        if reach is not None:
            node.shape_range = float(reach[lo:hi][take].max())
        del free, take, kept
        if n == node.rows:
            return node
        # Keys of a node share their digits down to its depth, so each child
        # is the run of keys from its own digit on.
        shift = 3 * (levels - 1 - depth)
        base = (int(keys[lo]) >> (shift + 3)) << (shift + 3)
        starts = np.array([base + (k << shift) for k in range(8)], np.uint64)
        bounds = np.r_[lo + np.searchsorted(keys[lo:hi], starts), hi]
        quarter = half / 2
        for k in range(8):
            child_centre = tuple(
                c + (quarter if (k >> axis) & 1 else -quarter)
                for axis, c in enumerate(centre)
            )
            child = visit(
                int(bounds[k]),
                int(bounds[k + 1]),
                depth + 1,
                child_centre,
                quarter,
                name + str(k),
            )
            if child is not None:
                node.child_range[k] = child.max_range
                node.child_shape_range[k] = child.shape_range
        return node

    visit(0, count, 0, tree.centre, tree.half_size, "r")
    if full:
        logger.warning(
            "%s: %d nodes at depth %d hold over %d rows",
            tree.name,
            full,
            levels,
            tree.node_rows,
        )
    out = np.empty(count, np.int32)
    out[order] = node_of
    return out, nodes


def batches(nodes: list[Node]) -> list[range]:
    """Runs of nodes in pre-order with at most BATCH_ROWS rows, or one node."""
    out = []
    start, rows = 0, 0
    for index, node in enumerate(nodes):
        if rows and rows + node.rows > BATCH_ROWS:
            out.append(range(start, index))
            start, rows = index, 0
        rows += node.rows
    out.append(range(start, len(nodes)))
    return out


def batch_file(scratch: Path, batch: int, region: int) -> Path:
    return scratch / "batch" / f"{batch:04d}" / f"{region:03d}.npz"


@dataclass(frozen=True)
class SplitJob:
    scratch: Path
    region: int
    # The first node of each batch, and the end of the last.
    edges: tuple[int, ...]
    arrays: tuple[str, ...]


def split_region(job: SplitJob) -> None:
    """Move the rows of one region to the batches of their nodes."""
    node = np.load(scratch_file(job.scratch, job.region, "node"))
    if not node.size:
        return
    rows = {
        name: np.load(scratch_file(job.scratch, job.region, name))
        for name in job.arrays
    }
    batch = np.searchsorted(np.array(job.edges), node, side="right") - 1
    for b in np.unique(batch).tolist():
        pick = batch == b
        path = batch_file(job.scratch, b, job.region)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, node=node[pick], **{name: v[pick] for name, v in rows.items()})


@dataclass(frozen=True)
class BatchJob:
    tree: TreeShape
    scratch: Path
    batch: int
    out: Path
    first: int
    nodes: tuple[Node, ...]


def node_payloads(
    tree: TreeShape, node: Node, rows: dict[str, np.ndarray], names: dict[int, str]
) -> dict[str, bytes]:
    """The files of one node by path: node, IDs when the tree has ID columns,
    and shapes when it has one. `names` gives the name of a row by ID, for a
    tree with a `name` column."""
    origin = offsets_origin(tree, node.centre, node.half)
    values = {name: pa.array(rows[name]) for name in tree.arrays}
    for axis, name in enumerate("xyz"):
        values[name] = pa.array((rows[name] - origin[axis]).astype(np.float32))
    if tree.named:
        values["name"] = pa.array(
            [names.get(id_) for id_ in rows["id"].tolist()], pa.string()
        )
    n = len(rows["id"])
    columns = [Column(name, kind, values[name]) for name, kind in tree.columns]
    ids = [Column(name, kind, values[name]) for name, kind in tree.id_columns]
    shapes = bool(tree.shape_columns)
    out = {
        node_path(tree, node.name): container.encode(
            container.KIND_NODE, n, columns, node.info(shapes)
        ),
    }
    if ids:
        out[ids_path(tree, node.name)] = container.encode(container.KIND_IDS, n, ids)
    if node.shape_range > 0:
        out[shape_path(tree, node.name)] = container.encode(
            container.KIND_SHAPE,
            n,
            [
                Column(name, kind, pa.array(rows[name]))
                for name, kind in tree.shape_columns
            ],
        )
    return out


def _load(path: Path) -> dict[str, np.ndarray]:
    with np.load(path) as piece:
        return {name: piece[name] for name in piece.files}


def build_batch(job: BatchJob) -> list[Written]:
    """Write the files of one batch of nodes."""
    pieces = sorted((job.scratch / "batch" / f"{job.batch:04d}").glob("*.npz"))
    names: dict[int, str] = {}
    if job.tree.named:
        for piece in pieces:
            table = pq.read_table(names_file(job.scratch, int(piece.stem)))
            names.update(
                zip(table["id"].to_pylist(), table["name"].to_pylist(), strict=True)
            )
    # A batch has a piece per region, so each file closes after its read.
    loaded = [_load(path) for path in pieces]
    # pop frees the arrays of a piece once the batch holds them.
    rows = {
        name: np.concatenate([piece.pop(name) for piece in loaded])
        for name in ("node", *job.tree.arrays)
    }
    # In a node, the largest range first.
    order = np.lexsort((rows["id"], -rows["range"], rows["node"]))
    rows = {name: values[order] for name, values in rows.items()}
    bounds = np.searchsorted(
        rows["node"], np.arange(job.first, job.first + len(job.nodes) + 1)
    )
    files = []
    for k, node in enumerate(job.nodes):
        part = {name: v[bounds[k] : bounds[k + 1]] for name, v in rows.items()}
        if len(part["id"]) != node.rows:
            raise RuntimeError(
                f"node {node.name}: {len(part['id'])} rows, not {node.rows}"
            )
        for path, payload in node_payloads(job.tree, node, part, names).items():
            files.append(container.write(job.out, path, payload))
    return files
