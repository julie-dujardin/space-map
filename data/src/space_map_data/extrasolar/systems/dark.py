"""The dark companions of the Gaia DR4 orbits (`constants.stars.black_holes`).

The orbit places a dark companion by its mass and a flux ratio of 0. A
combined solution can measure a flux ratio below 0, which would shrink a.
DR4 gives the m2 of nearly every dark astrometric companion. Where it gives
none, its m2_lower stands in: the 16th percentile of its mass at the flux
ratio 0.
"""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.stars.black_holes import (
    ASTROMETRIC_ONLY,
    MAX_FLUX_RATIO,
    MEASURED_FLUX,
    is_black_hole,
)

# The table-2 columns that the test reads, beside m2 and fluxratio.
DARK_COLUMNS = ("combination_method", "m1_upper", "m2_lower", "fluxratio_upper")
# The columns that `dark_companions` adds: the companion gives no light, and
# its masses make it a black hole.
DARK_FLAGS = ("dark", "black_hole")


def _numbers(rows: pa.Table, name: str) -> np.ndarray:
    return rows[name].cast(pa.float64()).fill_null(np.nan).to_numpy()


def _is(method: pa.ChunkedArray, values: frozenset[str]) -> np.ndarray:
    found = pc.is_in(method, value_set=pa.array(sorted(values), pa.string()))
    return found.fill_null(False).to_numpy()


def dark_companions(rows: pa.Table) -> pa.Table:
    """Gaia orbit rows with `m2`, `fluxratio` and DARK_COLUMNS, with the m2
    and flux ratio of each dark companion filled, and DARK_FLAGS."""
    method = rows["combination_method"]
    flux_upper = _numbers(rows, "fluxratio_upper")
    dark = (
        _is(method, frozenset({ASTROMETRIC_ONLY}))
        & np.isnan(_numbers(rows, "fluxratio"))
        & (flux_upper == 0)
    ) | (_is(method, MEASURED_FLUX) & (flux_upper < MAX_FLUX_RATIO))
    heavy = is_black_hole(_numbers(rows, "m1_upper"), _numbers(rows, "m2_lower"))
    at = pa.array(dark)
    m2 = pc.coalesce(rows["m2"], rows["m2_lower"].cast(rows.schema.field("m2").type))
    flux = pa.scalar(0.0, rows.schema.field("fluxratio").type)
    for name, value in (("m2", m2), ("fluxratio", flux)):
        if isinstance(value, pa.ChunkedArray):
            value = value.combine_chunks()
        column = pc.if_else(at, value, rows[name].combine_chunks())
        rows = rows.set_column(rows.schema.get_field_index(name), name, column)
    return rows.append_column("dark", at).append_column(
        "black_hole", pa.array(dark & heavy)
    )
