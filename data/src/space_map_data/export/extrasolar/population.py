"""The star clusters of Population in the render trees.

A cluster draws in one tree. A cluster whose Metadata parent is a galaxy
other than the galaxy of the Sun draws in `gx` with its galaxy
(`galaxy_tree.py`). Every other cluster draws in `mw`: the clusters of the
Milky Way, and a cluster whose parent is no galaxy.

The point of a cluster stands for the light of its stars. Its absolute
magnitude is the same in both trees. It comes from its integrated V, else
from the summed G of its members, else from its size by the fit of its class
and of its kind of size (SIZE_FITS). A cluster with none of them takes
PLACEHOLDER_MAG. The size is `radius_50`, else `radius_half_light`, else half
the `diameter` on the sky at the adopted distance (Bica's clusters of the
Magellanic Clouds). A client fades the point when the size spans 0.1° to
0.5° from the camera, where the member stars carry the light.
"""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar import ids
from space_map_data.extrasolar.clusters.rows import GLOBULAR
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import (
    METADATA,
    POPULATION,
    REDSHIFT_TABLE,
    TableDef,
)
from space_map_data.utils.arrays import floats

COLUMNS = [
    "id",
    "ra",
    "dec",
    "adopted_distance",
    "integrated_v_mag",
    "integrated_g_mag",
    "radius_50",
    "radius_half_light",
    "diameter",
]
# The Metadata columns that `read` adds.
METADATA_COLUMNS = ["class", "parent"]
# The absolute magnitude of a star cluster that no other rule gives a
# magnitude, that of a faint globular cluster.
PLACEHOLDER_MAG = -5.0
# M = a + b log10(r / pc) of a cluster with no V and no G. Least squares over
# the clusters with a magnitude (V, else the members' G, with no extinction
# correction) and a size, at the adopted distance. Globular clusters: 295
# (Milky Way 184, Magellanic Clouds 55), residual rms 2.9 mag. A cluster of
# another class whose size is half Bica's diameter (DIAMETER): the 337 such
# clusters of the Clouds with a V, rms 1.2 mag. These are the brightest of
# Bica's clusters, so the fit is too bright for the rest. Other (OTHER):
# 9,807 (Milky Way 9,452 by the members' G, Clouds 351 by V), rms 2.1 mag.
OTHER, DIAMETER = "other", "diameter"
SIZE_FITS = {
    GLOBULAR: (-4.80, -1.28),
    DIAMETER: (-2.94, -3.05),
    OTHER: (-1.08, -0.27),
}
# How a cluster's magnitude was found.
FROM_V, FROM_MEMBERS, FROM_SIZE, PLACEHOLDER = "V", "members", "size", "placeholder"


def read(
    registry: Registry,
    region: int,
    table: TableDef = POPULATION,
    columns: list[str] = COLUMNS,
    metadata: list[str] = METADATA_COLUMNS,
) -> pa.Table:
    """The `columns` of the rows of `table` in a region, with the Metadata
    `metadata` columns of each."""
    rows = registry.read_table(table.slug, region, columns)
    if rows is None:
        rows = table.schema.empty_table().select(columns)
    # A region with no row reads no Metadata.
    meta = None
    if rows.num_rows:
        meta = registry.read_table(METADATA.slug, region, ["id", *metadata])
    if meta is None:
        meta = METADATA.schema.empty_table().select(["id", *metadata])
    at = pc.index_in(rows["id"], meta["id"])
    for name in metadata:
        rows = rows.append_column(name, meta[name].combine_chunks().take(at))
    return rows


def hosted(table: pa.Table, home: int | None) -> np.ndarray:
    """Which rows of `read` have a galaxy other than `home` as parent."""
    parent = table["parent"].fill_null(0).to_numpy()
    return (ids.table_of(parent) == REDSHIFT_TABLE) & (parent != (home or 0))


def size(table: pa.Table) -> np.ndarray:
    """The radius in pc: radius_50, else radius_half_light, else half the
    diameter at the adopted distance, NaN for none."""
    half = floats(table, "radius_50")
    found = np.where(np.isfinite(half), half, floats(table, "radius_half_light"))
    seen = np.radians(floats(table, "diameter") / 120)
    return np.where(np.isfinite(found), found, seen * floats(table, "adopted_distance"))


def magnitude(
    table: pa.Table, distance_pc: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """The absolute magnitude of each cluster, from its apparent ones at
    `distance_pc` (the luminosity distance in `gx`), and how it was found."""
    modulus = 5 * np.log10(distance_pc / 10)
    globular = pc.equal(table["class"], GLOBULAR).fill_null(False).to_numpy()
    radius = np.isfinite(floats(table, "radius_50")) | np.isfinite(
        floats(table, "radius_half_light")
    )
    fit = np.select(
        [globular[:, None], ~radius[:, None]],
        [SIZE_FITS[GLOBULAR], SIZE_FITS[DIAMETER]],
        SIZE_FITS[OTHER],
    )
    found = [
        (FROM_V, floats(table, "integrated_v_mag") - modulus),
        (FROM_MEMBERS, floats(table, "integrated_g_mag") - modulus),
        (FROM_SIZE, fit[:, 0] + fit[:, 1] * np.log10(size(table))),
    ]
    mag = np.full(table.num_rows, PLACEHOLDER_MAG)
    how = np.full(table.num_rows, PLACEHOLDER, object)
    for name, values in reversed(found):
        given = np.isfinite(values)
        mag[given], how[given] = values[given], name
    return mag, how
