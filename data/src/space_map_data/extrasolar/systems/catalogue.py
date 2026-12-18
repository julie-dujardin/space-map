"""The X-ray binaries that neither Gaia nor SIMBAD sees, as systems of their
own.

Such a binary is a root at its catalogue position, which mints an ID of the
System table and claims its catalogue id (`XrayBinary.claim`). Its
class is "X-ray binary", its name and its distance the catalogue's: its
`distance_method` is CATALOGUE_METHOD for a measure, a paper's included,
and `system-estimate` for an estimate (`xray_binaries.Quoted`). A root in a
Magellanic Cloud has the Cloud's surface distance: method SURFACE, source
MAGELLANIC_CLOUDS. A root with no distance takes its galaxy's at the commit
(`galaxies.tree`). A root also claims the SIMBAD node of several stars that
its binary takes (`XrayBinary.node`). A resolved one holds the donor and the
compact object as entries, which the drawer makes held stars as in a binary
that a point holds (`drawn.Drawer.match_xray`). An unresolved one holds
nothing: its parts cannot be told apart.
"""

from collections.abc import Iterable
from dataclasses import replace

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.stars.compact_masses import DistanceMethod
from space_map_data.extrasolar.pulsars.distance import CLUSTER
from space_map_data.extrasolar.sources.distances import MAGELLANIC_CLOUDS
from space_map_data.extrasolar.sources.magellanic import SURFACE
from space_map_data.extrasolar.sources.xray_binaries import (
    CATALOGUES,
    X_RAY_BINARY_CLASS,
    XrayBinary,
    pair_rows,
)
from space_map_data.extrasolar.systems.assemble import (
    MEMBERS,
    NAMES,
    NODES,
    Systems,
    orbit_values,
)
from space_map_data.extrasolar.systems.distance import CATALOGUE_METHOD, METHODS
from space_map_data.extrasolar.systems.nodes import SIMBAD_OID
from space_map_data.extrasolar.systems.reduce import ENTRY
from space_map_data.extrasolar.systems.resolve import OTHER
from space_map_data.extrasolar.tables import CROSS_ID

# The `distance_method`s of a measure: a catalogue's, a cluster's, a paper's.
MEASURES = (None, CLUSTER, *DistanceMethod)


def _method(item: XrayBinary) -> str | None:
    if item.distance is None:
        return None
    if item.distance_method == SURFACE:
        return SURFACE
    return CATALOGUE_METHOD if item.distance_method in MEASURES else METHODS[OTHER]


def _sources(item: XrayBinary) -> list[str] | None:
    if item.distance is None:
        return None
    return [MAGELLANIC_CLOUDS.name if item.cloud else item.source]


def catalogue_systems(systems: Systems, binaries: Iterable[XrayBinary]) -> Systems:
    """`systems` with a root for each of `binaries` that is no point,
    numbered after the nodes, and its members and name."""
    unseen = [item for item in binaries if not item.point]
    if not unseen:
        return systems
    n = len(unseen)
    first = int(pc.max(systems.nodes["node"]).as_py() or 0) + 1
    numbers = np.arange(first, first + n, dtype=np.int64)
    distance = [item.distance[0] if item.distance else None for item in unseen]
    nodes = pa.table(
        {
            "node": numbers,
            "key": np.zeros(n, np.int64),
            "parent": np.zeros(n, np.int64),
            "root": numbers,
            "depth": pa.array(np.zeros(n, np.int16)),
            "point": np.zeros(n, bool),
            "stars": pa.array(np.full(n, 2, np.int32)),
            "class": [X_RAY_BINARY_CLASS] * n,
            "primary": np.zeros(n, np.int64),
            "ra": [item.ra for item in unseen],
            "dec": [item.dec for item in unseen],
            "distance": pa.array(distance, pa.float64()),
            "distance_method": [_method(item) for item in unseen],
            "distance_paper": np.zeros(n, np.int64),
            "distance_sources": [_sources(item) for item in unseen],
            "label": pa.nulls(n, pa.string()),
            "catalogue_ids": [
                [
                    dict(zip(CROSS_ID.names, ids))
                    for ids in (
                        (*CATALOGUES[i.source], i.main_id),
                        *([(*SIMBAD_OID, str(i.node))] if i.node else []),
                    )
                ]
                for i in unseen
            ],
            "sources": [[item.source] for item in unseen],
            "spectral_type": pa.nulls(n, pa.string()),
            "evidence": pa.nulls(n, pa.string()),
        },
        schema=NODES,
    )
    resolved = np.flatnonzero([item.resolved for item in unseen])
    pairs = pair_rows([unseen[at] for at in resolved])
    m = 2 * resolved.size
    values = orbit_values(
        pairs, np.repeat(np.arange(resolved.size), 2), np.tile([0, 1], resolved.size)
    )
    members = pa.table(
        {
            "node": np.repeat(numbers[resolved], 2),
            "kind": [ENTRY] * m,
            "key": np.zeros(m, np.int64),
            "member": np.zeros(m, np.int64),
            "letter": pa.nulls(m, pa.string()),
            "inner": pa.nulls(m, pa.string()),
            **{name: values[name] for name in values.column_names},
        },
        schema=MEMBERS,
    )
    names = pa.table(
        {
            "node": numbers,
            "rank": pa.array(np.zeros(n, np.int16)),
            "source": [item.source for item in unseen],
            "name": [item.name for item in unseen],
            "lookup": pa.nulls(n, pa.list_(CROSS_ID)),
        },
        schema=NAMES,
    )
    counts = systems.counts.copy()
    counts["x-ray binaries that are no point, as systems"] = n
    counts["x-ray binaries that are no point, resolved"] = int(resolved.size)
    return replace(
        systems,
        nodes=pa.concat_tables([systems.nodes, nodes]),
        members=pa.concat_tables([systems.members, members]),
        names=pa.concat_tables([systems.names, names]),
        counts=counts,
        xray_nodes=dict(zip(numbers.tolist(), (item.main_id for item in unseen))),
    )
