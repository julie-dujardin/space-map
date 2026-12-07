"""The galaxy family masks of the Redshift rows. The extrasolar export writes
them to the Metadata tiles.

Bit n of a mask is family n of `constants.galaxies.families.FAMILIES`: the
families with a page, then the row kinds. `galaxy_families` holds the
published families of a galaxy. `galaxy_families_estimated` holds the
families that read an estimate and are not published. A value is an
estimate when the source of its group is one of ESTIMATED_SOURCES. A family
is estimated when one value that its rule reads is an estimate. A family
adds its parents, and a parent is published when one of its children is.
The rules are in that constants module.
"""

from collections.abc import Callable, Iterable

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies import families as rules
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.tables import (
    GALAXY_ZOO_DESI,
    LVG,
    REDSHIFT,
    REDSHIFT_TABLE,
)

FIELDS = (
    pa.field("galaxy_families", pa.uint64()),
    pa.field("galaxy_families_estimated", pa.uint64()),
)
# Machine votes. The other sources are expert classifications.
ESTIMATED_SOURCES = frozenset({GALAXY_ZOO_DESI})
# The Redshift groups that the rules read.
GROUPS = (
    "morphology",
    "bar",
    "ring",
    "interaction",
    "void",
    "activity",
    "radio",
    "local_volume",
)
COLUMNS = (
    "id",
    *(
        name
        for group in map(REDSHIFT.group, GROUPS)
        for name in (*group.names, group.source_column)
    ),
)

assert len(rules.FAMILIES) <= 64, "a family mask has 64 bits"
BIT = {family: np.uint64(1 << n) for n, family in enumerate(rules.FAMILIES)}
NONE = np.uint64(0)


def mask_of(families: Iterable[str]) -> np.uint64:
    mask = NONE
    for family in families:
        mask |= BIT[family]
    return mask


def _closed(family: str) -> np.uint64:
    mask = BIT[family]
    for parent in rules.PARENTS.get(family, ()):
        mask |= _closed(parent)
    return mask


# The families with parents, each with all of its parents.
CLOSED = tuple((BIT[family], _closed(family)) for family in rules.PARENTS)


def closure(masks: np.ndarray) -> np.ndarray:
    """Each mask with the parents of its families."""
    out = masks.copy()
    for bit, closed in CLOSED:
        out[(masks & bit) != 0] |= closed
    return out


def counts(masks: np.ndarray) -> np.ndarray:
    """The number of masks with each family."""
    bits = np.unpackbits(
        masks.astype("<u8").view(np.uint8).reshape(-1, 8), axis=1, bitorder="little"
    )
    return bits[:, : len(rules.FAMILIES)].sum(axis=0, dtype=np.int64)


def _by_value[T](
    column: pa.ChunkedArray, one: Callable[[str], T], null: T
) -> np.ndarray:
    """`one` of each distinct value of a string `column`, one per row, with
    `null` for a null value."""
    encoded = pc.dictionary_encode(column.combine_chunks())
    values = [one(value) for value in encoded.dictionary.to_pylist()]
    return np.array([*values, null])[encoded.indices.fill_null(len(values)).to_numpy()]


def _true(column: pa.ChunkedArray) -> np.ndarray:
    return column.fill_null(False).to_numpy(zero_copy_only=False)


def _estimated(rows: pa.Table, group: str) -> np.ndarray:
    """Whether the value of `group` in each row is an estimate."""
    source = rows[REDSHIFT.group(group).source_column]
    return _true(pc.is_in(source, pa.array(sorted(ESTIMATED_SOURCES), pa.string())))


def _hubble(kind: str) -> np.uint64:
    return mask_of(f for f, type_ in rules.HUBBLE_TYPES.items() if type_.search(kind))


def _lvg(kind: str) -> np.uint64:
    found = [f for f, classes in rules.DWARF_CLASSES.items() if kind in classes]
    return mask_of([*found, *(["dwarf"] if kind in rules.LVG_DWARF_CLASSES else [])])


def _flagged(rows: pa.Table, name: str, family: str) -> np.ndarray:
    return np.where(_true(rows[name]), BIT[family], NONE)


def masks(rows: pa.Table, parents: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The published and the estimated family masks of the Redshift `rows`,
    which have COLUMNS. `parents` holds the Metadata parent of each row, 0 for
    none.

    The dwarf classes count only from the LVG. HECATE's `Im` is the
    Magellanic irregular of de Vaucouleurs' stages, at any distance.
    """
    kind = rows["morphological_type"]
    from_lvg = _true(pc.equal(rows["morphology_source"], LVG))
    shape = _by_value(kind, _hubble, NONE)
    shape |= np.where(from_lvg, _by_value(kind, _lvg, NONE), NONE)
    shape_estimated = _estimated(rows, "morphology")

    has_bar = rows["bar"].is_valid().to_numpy(zero_copy_only=False)
    given_estimated = _estimated(rows, "bar")
    states_bar = _by_value(kind, lambda k: rules.bar_of_type(k) is not None, False)
    typed_bar = _by_value(kind, lambda k: rules.bar_of_type(k) is True, False)
    # A type with a family beats a null bar. A published one beats an estimate.
    by_type = states_bar & (~has_bar | (given_estimated & ~shape_estimated))
    bar = np.where(by_type, typed_bar, _true(rows["bar"]))
    bar_estimated = np.where(by_type, shape_estimated, given_estimated)
    barred = np.zeros(rows.num_rows, np.uint64)
    for family, parent in (
        ("barred-spiral", "spiral"),
        ("barred-lenticular", "lenticular"),
    ):
        barred |= np.where(bar & ((shape & BIT[parent]) != 0), BIT[family], NONE)

    in_sample = rows["dwarf_sample"].is_valid().to_numpy(zero_copy_only=False)
    # The column is float32: −7.7 stored is over −7.7 in float64.
    absolute_v = rows["absolute_v_mag"].fill_null(np.nan).to_numpy()
    faint = in_sample & (absolute_v > np.float32(rules.ULTRA_FAINT_MAX_ABS_V))
    not_spheroidal = _by_value(
        kind, lambda k: k in rules.NOT_ULTRA_FAINT_CLASSES, False
    )
    faint &= ~(from_lvg & not_spheroidal)
    local = np.where(in_sample, BIT["dwarf"], NONE)
    local |= np.where(faint, BIT["ultra-faint-dwarf"], NONE)

    activity = _by_value(
        rows["activity_class"],
        lambda value: mask_of(rules.ACTIVITY_FAMILIES[value.partition("-")[0]]),
        NONE,
    )
    radio = _by_value(
        rows["radio_class"], lambda value: mask_of(rules.RADIO_FAMILIES[value]), NONE
    )
    satellite = np.where(table_of(parents) == REDSHIFT_TABLE, BIT["satellite"], NONE)
    found = (
        (shape, shape_estimated),
        (barred, shape_estimated | bar_estimated),
        (_flagged(rows, "ring", "ring"), _estimated(rows, "ring")),
        (_flagged(rows, "interacting", "interacting"), _estimated(rows, "interaction")),
        (_flagged(rows, "in_void", "void"), _estimated(rows, "void")),
        (activity, _estimated(rows, "activity")),
        (radio, _estimated(rows, "radio")),
        (local, _estimated(rows, "local_volume")),
        (satellite, np.zeros(rows.num_rows, bool)),
    )
    published = np.zeros(rows.num_rows, np.uint64)
    estimated = np.zeros(rows.num_rows, np.uint64)
    for mask, guessed in found:
        published |= np.where(guessed, NONE, mask)
        estimated |= np.where(guessed, mask, NONE)
    published = closure(published)
    return published, closure(published | estimated) & ~published
