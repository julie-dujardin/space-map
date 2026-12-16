"""The galaxy render tree `gx`.

The tree holds the galaxies of Redshift, and the star clusters of Population
whose host is a galaxy other than the galaxy of the Sun. It uses the octree
of `render.py` in megaparsecs. A position is the comoving distance along the
ICRS direction from the barycentre. Groups, clusters and superclusters of
galaxies are no light sources, so they draw no point. The Milky Way draws at
Sgr A*, the point of its row.

A galaxy is at its adopted distance, and its light is rest-frame
(`galaxies/appearance.py`), K-corrected at the redshift of that distance. Its
`mag` is an absolute V: the brighter of the V from its own g and r and the V
of its brightness chain (`galaxies/brightness.py`), as that chain takes the
brighter band. Survey photometry misses the light of large or faint extended
galaxies. The chain's V is from its W1 by the rest g − r, or an LVDB V as it
is. With neither, the V is from GALAXY_PLACEHOLDER_MAG, so every placed
galaxy draws. The magnitude uses the luminosity distance of the adopted
distance. The Milky Way's W1 is an apparent value at the
distance of its point, so the same rule gives its absolute magnitude. A star
cluster takes `population.magnitude` at the luminosity distance, as in `mw`.
Both are V, so the range of every row is to V 6.5, the limit of `mw`.

`colour` is the rest g − r (AB): the light-weighted one of the galaxy's
level-2 map where it has one (`galaxies/images.py`), so that its point,
sprite and card show one colour, else the row's own, else the typical g − r
of its morphological type (TYPE_G_R, already rest-frame), else NaN. A client draws
NaN in a neutral colour. A row with no colour takes the atlas's median rest
g − r for its V and K-corrections.

`size` is a radius in Mpc. For a star cluster it is `population.size`. For a
galaxy it is the half-light radius along the major axis, proper (the angle
times the angular-diameter distance), from `diameter` by its source
(HALF_LIGHT_PER_RADIUS); NaN with no diameter.

A node also has a shape file (`galaxies/structure.py`) with a row for each of
its rows, when one of its galaxies has a size.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa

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
from space_map_data.extrasolar.galaxies import (
    appearance,
    brightness,
    cosmology,
    images,
    structure,
)
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import (
    DESI_DR1,
    HECATE,
    LVDB,
    LVG,
    NED_LVS,
    POPULATION,
    REDSHIFT,
)
from space_map_data.utils.arrays import floats, map_sorted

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
    structure.COLUMNS,
    structure.REFERENCE_PIXEL_RAD * structure.SPRITE_FROM_PX,
)
UNITS = "Mpc"
FRAME = "ICRS equatorial axes, origin at the solar system barycentre, comoving"
# Keyed by census kind, so the census splits the tree's bytes by them.
CLASSES = {GALAXY: CLASS_GALAXY, STAR_CLUSTER: CLASS_STAR_CLUSTER}
# The absolute W1 of a galaxy with no W1, Ks, V, or g and r. It is that of a
# faint dwarf, so the galaxy draws only near.
GALAXY_PLACEHOLDER_MAG = -12.0
# The g − r (AB, z = 0) of each broad morphological type (Fukugita, Shimasaku
# & Ichikawa 1995, PASP 107, 945, Table 3, SDSS).
TYPE_G_R = {"E": 0.77, "S0": 0.68, "Sab": 0.66, "Sbc": 0.52, "Scd": 0.48, "Im": 0.20}
# The radius in a `diameter` over the half-light radius, by shape source. An
# exponential disc of the Freeman central surface brightness (μ0,B 21.65)
# has R25 = 1.84 r_e and the Holmberg radius (26.5) 2.66 r_e; a disc 1 mag
# fainter 1.37 and 2.20 (space-map-cache/galaxies-3d/reports/appearance.md
# §4). NED-LVS's fiducial diameter is taken as a D25.
HALF_LIGHT_PER_RADIUS = {
    HECATE: 1.84,
    NED_LVS: 1.84,
    LVG: 2.66,
    LVDB: 1.0,
    DESI_DR1: 1.0,
}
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
    "diameter",
    "axis_ratio",
    "position_angle",
    "inclination",
    "shape_source",
    "morphological_type",
    "disc_axis_ratio",
    "disc_position_angle",
    "moment_axis_ratio",
    "moment_position_angle",
    "kinematic_inclination",
    "kinematic_position_angle",
    "near_side",
    "bulge_share",
    "bulge_sersic_index",
    "bulge_radius_ratio",
    "bulge_fit_quality",
]
SCRATCH_ARRAYS = ROW_ARRAYS | structure.ARRAYS


def luminosity_distance(distance_pc: np.ndarray) -> np.ndarray:
    """The luminosity distance in pc of a comoving distance in pc."""
    return distance_pc * (1 + cosmology.redshift_of_comoving(distance_pc / PC_PER_MPC))


def absolute(apparent: np.ndarray, distance_pc: np.ndarray) -> np.ndarray:
    """The absolute magnitude at a comoving distance, through the luminosity
    distance."""
    return apparent - 5 * np.log10(luminosity_distance(distance_pc) / 10)


def visibility_range(abs_mag: np.ndarray) -> np.ndarray:
    """Megaparsecs at which an object of `abs_mag` reaches the limit of `mw`."""
    return render.visibility_range(abs_mag) / PC_PER_MPC


def band_v(
    table: pa.Table, z: np.ndarray, rest: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The rest-frame apparent V of each Redshift row from the band of
    `brightness.apparent`, at redshift `z` and rest g − r `rest`, NaN for
    none; and the index of the band in `brightness.BANDS`."""
    apparent, band = brightness.apparent(table)
    w1 = np.where(band < 0, np.nan, apparent - appearance.k_w1(rest, z))
    v = np.where(
        band == brightness.BANDS.index("V"),
        floats(table, "v_mag"),
        appearance.v_from_w1(w1, rest),
    )
    return v, band


def galaxy_rows(
    table: pa.Table, maps: Mapping[str, np.ndarray] | None = None
) -> tuple[dict[str, np.ndarray], Counter]:
    """The render rows of Redshift rows, without the key. `maps` is what the
    galaxies' maps give their rows (`images.summaries`). The counts are of
    the rows with a distance."""
    counts: Counter = Counter()
    distance = floats(table, "adopted_distance")
    placed = np.isfinite(distance)
    z = cosmology.redshift_of_comoving(distance / PC_PER_MPC)
    observed = floats(table, "g_mag") - floats(table, "r_mag")
    own = appearance.rest_colour(observed, z)
    ids = table["id"].to_numpy()
    imaged = (
        {
            name: map_sorted(maps["id"], maps[name], ids, np.nan)
            for name in images.SUMMARY_COLUMNS
        }
        if maps is not None
        else None
    )
    colour, way = brightness.first_finite(
        imaged["rest_gr"] if imaged else np.full(len(ids), np.nan),
        own,
        brightness.by_type(table["morphological_type"], TYPE_G_R, np.nan),
    )
    for index, name in enumerate(("colour: image", "colour: g - r", "colour: type")):
        counts[name] = int((placed & (way == index)).sum())
    counts["colour: none"] = int((placed & (way < 0)).sum())
    rest = np.where(np.isfinite(colour), colour, appearance.typical_rest_colour())

    v, band = band_v(table, z, rest)
    g = floats(table, "g_mag") - appearance.k_g(own, observed, z)
    from_g = appearance.v_from_g(g, own)
    v = np.fmin(from_g, v)
    how = np.select([v == from_g, np.isfinite(v)], [0, 1], -1)
    for index, name in enumerate(("g and r", "W1 chain")):
        counts[f"magnitude: {name}"] = int((placed & (how == index)).sum())
    for index, name in enumerate(brightness.BANDS):
        counts[f"magnitude: {name}"] = int(
            (placed & (how == 1) & (band == index)).sum()
        )
    counts["magnitude: placeholder"] = int((placed & (how < 0)).sum())
    mag = np.where(
        how < 0,
        appearance.v_from_w1(GALAXY_PLACEHOLDER_MAG, rest),
        absolute(v, distance),
    )
    size = _half_light_radius(table, distance, z)
    counts["size: half-light radius"] = int((placed & np.isfinite(size)).sum())
    rows = _rows(table, distance, mag, colour, size, CLASS_GALAXY)
    shapes, counted = structure.shape_rows(table, size, z, imaged)
    for name, mask in counted.items():
        counts[f"shape: {name}"] = int((placed & mask).sum())
    return rows | shapes, counts


def _half_light_radius(
    table: pa.Table, distance_pc: np.ndarray, z: np.ndarray
) -> np.ndarray:
    """The proper half-light radius in Mpc of each row, NaN with no diameter."""
    source = table["shape_source"].to_numpy(zero_copy_only=False)
    per = np.array([HALF_LIGHT_PER_RADIUS.get(s, np.nan) for s in source], float)
    angle = np.radians(floats(table, "diameter") / 2 / 60) / per
    return angle * distance_pc / (1 + z) / PC_PER_MPC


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
    rows = _rows(table, distance, mag, colour, size, CLASS_STAR_CLUSTER)
    return rows | structure.empty_rows(table.num_rows), counts


def _rows(
    table: pa.Table,
    distance_pc: np.ndarray,
    mag: np.ndarray,
    colour: np.ndarray,
    size: np.ndarray,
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
        "size": size.astype(np.float32),
    }


def read(registry: Registry, region: int) -> pa.Table:
    """The REDSHIFT_COLUMNS of the Redshift rows of `region`."""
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
    # What the galaxies' level-2 maps give their rows (`images.summaries`).
    maps: Mapping[str, np.ndarray] | None = None


def regions(registry: Registry) -> list[int]:
    """The regions with a Redshift or a Population row."""
    found = registry.table_regions(REDSHIFT.slug)
    return sorted({*found, *registry.table_regions(POPULATION.slug)})


def region_rows(job: RowsJob) -> tuple[int, Counter]:
    """Write the render rows of one region to the scratch directory."""
    galaxies = read(job.registry, job.region)
    clusters = population.read(job.registry, job.region)
    counts = Counter({"galaxies": galaxies.num_rows})
    keep = population.hosted(clusters, job.home)
    counts["star clusters in another galaxy"] = int(keep.sum())
    counts["left out: star clusters of the Milky Way or of no galaxy, in mw"] = int(
        (~keep).sum()
    )
    clusters = clusters.filter(pa.array(keep))
    parts = []
    for rows, found in (
        galaxy_rows(galaxies, job.maps),
        cluster_rows(clusters),
    ):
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
        np.save(path, np.ascontiguousarray(values, SCRATCH_ARRAYS[name]))
    return job.region, counts
