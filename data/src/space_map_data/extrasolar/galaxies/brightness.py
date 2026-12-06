"""The apparent brightness of a galaxy as one W1 magnitude.

It comes from the first of BANDS that the galaxy has: W1; a measured Ks less
the typical Ks − W1 of its broad type (KS_W1); the LVDB's V less the typical
V − W1 (V_W1); an LVG Ks estimated from B, less KS_W1; a partial W1
(`w1_partial`); else none. The LVDB's V wins over W1 and Ks when it gives the
brighter magnitude. Each of them fails on the faint side: W1 and Ks miss the
light of faint extended dwarfs (WLM by 5.8 mag), and V has dust, extinction
or a bad value (M 105 by 4.4 mag). The order of the rest is by their scatter
against W1. The render tree `gx` turns it into a V and takes it where it is
brighter than the V of the galaxy's own g and r
(`export/extrasolar/galaxy_tree.py`). `members` lists put the brightest
first (`galaxies/tree.py`).
"""

import re

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.utils.arrays import floats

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
# The Redshift columns that `apparent` reads.
COLUMNS = (
    "w1_mag",
    "w1_partial",
    "ks_mag",
    "ks_estimated",
    "v_mag",
    "morphological_type",
)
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


def broad_type(text: str) -> str | None:
    """The broad type (a key of KS_W1) of a revised Hubble type or an LVG
    dwarf class, None for a type with no broad type: a transition dwarf (Tr),
    an HI cloud, or an unknown string."""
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


def first_finite(*candidates: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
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


def apparent(table: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """The apparent W1 of each Redshift row with COLUMNS, NaN for none, and
    the index of its band in BANDS, -1 for none."""
    types = table["morphological_type"]
    w1, partial = floats(table, "w1_mag"), _flag(table, "w1_partial")
    ks = floats(table, "ks_mag") - by_type(types, KS_W1, KS_W1_UNTYPED)
    estimated = _flag(table, "ks_estimated")
    v = floats(table, "v_mag") - by_type(types, V_W1, V_W1_UNTYPED)
    mag, band = first_finite(
        np.where(partial, np.nan, w1),
        np.where(estimated, np.nan, ks),
        v,
        np.where(estimated, ks, np.nan),
        np.where(partial, w1, np.nan),
    )
    brighter = (band < BANDS.index("V")) & (v < mag)
    return np.where(brighter, v, mag), np.where(brighter, BANDS.index("V"), band)
