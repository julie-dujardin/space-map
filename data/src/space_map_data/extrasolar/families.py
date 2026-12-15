"""The family masks and the spectral type of a star, from its Point source
rows, or of a pulsar without one from its Metadata class, and the masks of
the rows of the Pulsar timing, X-ray binary and White-dwarf fit tables. The
extrasolar export writes them to the Metadata tiles, and the star systems of
the ingest read the spectral type.

A mask array has one row per object and one uint64 word per tree of
`constants.stars.families.TREES`. Bit n of word w is family n of tree w, and
word w goes to the Metadata column of that tree (MASK_COLUMNS). `families`
holds the published families of a star, `families_estimated` the families
that need an estimate, from Gaia or a candidate type or list, and are not
published; so do `compact_families` and `compact_families_estimated`. The
rules are in that constants module. `spectral_type` is the MK type that the
families read, so a client shows the type that gives them. `compact` is the
one test of a compact star (a white dwarf or a neutron star): the export
takes no Gaia fit and no relation of normal stars for it.
"""

import re
from collections.abc import Iterable, Mapping, Sequence

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.stars import families as rules
from space_map_data.constants.stars.class_basis import CANDIDATE
from space_map_data.extrasolar.placement import MIN_PARALLAX_SNR
from space_map_data.extrasolar.tables import (
    BLACK_HOLE_MASS,
    PULSAR_TIMING,
    ULX,
    VINCENT_2024,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)

WORDS = len(rules.TREES)
# The published then the estimated mask of each tree.
MASK_FIELDS = tuple(
    pa.field(f"{column}{suffix}", pa.uint64())
    for column in rules.MASK_COLUMNS.values()
    for suffix in ("", "_estimated")
)
FIELDS = (*MASK_FIELDS, pa.field("spectral_type", pa.string()))
# The spectral types in source order. The type of a SIMBAD system comes
# before Hipparcos, which often has an older type ("V* VY CMa").
SPECTRAL_TYPES = (
    "simbad_sp_type",
    "simbad_system_sp_type",
    "sp_type",
    "host_spectral_type",
)
OTYPES = ("simbad_otype", "simbad_system_otype", "host_simbad_otype")
CANDIDATE_OTYPES = ("simbad_otype", "host_simbad_otype")
# The columns that `spectral_type` reads.
SPECTRAL_COLUMNS = (
    *SPECTRAL_TYPES,
    "simbad_system_otype",
    "phot_bp_mean_mag",
    "phot_rp_mean_mag",
    "spectraltype_espels",
    "flags_espels_spectraltype",
    "parallax",
    "parallax_error",
    "distance",
    "host_distance",
    "phot_g_mean_mag",
)
FLAME_RUNS = ("_spec", "")
COLUMNS = (
    "id",
    *dict.fromkeys((*SPECTRAL_COLUMNS, *OTYPES, *CANDIDATE_OTYPES)),
    "classlabel_espels",
    "teff_esphs",
    "logg_esphs",
    *(f"{name}_flame{run}" for run in FLAME_RUNS for name in ("evolstage", "mass")),
    "vartype_gcvs",
    "class_spicy",
    "logg_literature",
)

assert all(len(tree) <= 64 for tree in rules.TREES.values()), "a word has 64 bits"
NONE = np.zeros(WORDS, np.uint64)
# The word and the bit of each family.
PLACES = {
    family: (word, n)
    for word, tree in enumerate(rules.TREES.values())
    for n, family in enumerate(tree)
}


def _bit(family: str) -> np.ndarray:
    word, n = PLACES[family]
    bit = NONE.copy()
    bit[word] = 1 << n
    return bit


BIT = {family: _bit(family) for family in rules.FAMILIES}
COMPACT = BIT["white-dwarf"] | BIT["neutron-star"]


def column_bit(family: str) -> tuple[str, int]:
    """The Metadata column of the published mask that holds `family`, and
    its bit there. The estimated column adds "_estimated"."""
    word, n = PLACES[family]
    return MASK_FIELDS[2 * word].name, 1 << n


def has(masks: np.ndarray, bits: np.ndarray) -> np.ndarray:
    """Whether each mask has one of `bits`."""
    return ((masks & bits) != 0).any(axis=-1)


def _where(condition: np.ndarray, masks: np.ndarray, other: np.ndarray) -> np.ndarray:
    return np.where(condition[:, None], masks, other)


def zeros(n: int) -> np.ndarray:
    """`n` empty masks."""
    return np.zeros((n, WORDS), np.uint64)


def columns(published: np.ndarray, estimated: np.ndarray) -> list[np.ndarray]:
    """The masks as the columns of MASK_FIELDS."""
    return [masks[:, word] for word in range(WORDS) for masks in (published, estimated)]


def from_columns(found: Sequence[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """The published and the estimated masks of the columns of MASK_FIELDS."""
    words = np.stack([np.asarray(c, np.uint64) for c in found], axis=-1)
    return words[:, 0::2], words[:, 1::2]


def mask_of(families: Iterable[str]) -> np.ndarray:
    mask = NONE.copy()
    for family in families:
        mask |= BIT[family]
    return mask


def _mask_of_states(state: int) -> np.ndarray:
    return mask_of(f for f, states in rules.STATES.items() if states & state)


LETTER_MASK = _mask_of_states(rules.LETTER)
STAGE_MASK = _mask_of_states(rules.STAGE)


def _closed(family: str) -> np.ndarray:
    mask = BIT[family].copy()
    for parent in rules.PARENTS.get(family, ()):
        mask |= _closed(parent)
    return mask


# The families with parents, each with all of its parents.
CLOSED = tuple(
    (BIT[family], _closed(family))
    for family in rules.FAMILIES
    if family in rules.PARENTS
)


def closure(masks: np.ndarray) -> np.ndarray:
    """Each mask with the parents of its families."""
    out = masks.copy()
    for bit, closed in CLOSED:
        out[has(masks, bit)] |= closed
    return out


# The column of each family of FAMILIES in the bits of a mask row.
_COLUMN = np.array([64 * PLACES[f][0] + PLACES[f][1] for f in rules.FAMILIES])


def counts(masks: np.ndarray) -> np.ndarray:
    """The number of masks with each family of FAMILIES."""
    bits = np.unpackbits(
        masks.astype("<u8").view(np.uint8).reshape(-1, 8 * WORDS),
        axis=1,
        bitorder="little",
    )
    return bits[:, _COLUMN].sum(axis=0, dtype=np.int64)


def states_of(masks: np.ndarray) -> np.ndarray:
    """What the families of each mask state, as LETTER and STAGE bits."""
    return np.where(has(masks, LETTER_MASK), rules.LETTER, 0) | np.where(
        has(masks, STAGE_MASK), rules.STAGE, 0
    )


# Codes 1 and up of the letters and stages; 0 is none.
LETTERS = tuple(
    sorted(
        {letter for letter, _ in rules.LETTER_STAGE_FAMILIES}
        | set(rules.LETTER_FAMILIES)
        | {letter for letter, _ in rules.ESP_LETTERS.values()}
    )
)
STAGES = tuple(
    sorted(
        {stage for _, stage in rules.LETTER_STAGE_FAMILIES}
        | set(rules.LUMINOSITY_CLASSES.values())
        | set(rules.PREFIX_STAGES.values())
        | {stage for _, stage in rules.FLAME_STAGES}
    )
)
LETTER_CODE = {letter: code for code, letter in enumerate(LETTERS, 1)}
STAGE_CODE = {stage: code for code, stage in enumerate(STAGES, 1)}
# The letter codes whose stage comes from ESP-HS, with their temperature range.
ESPHS_LETTER = np.array([letter in rules.ESPHS_LETTERS for letter in ("", *LETTERS)])
ESPHS_TEFF = np.array(
    [rules.ESPHS_TEFF.get(letter, (np.nan, np.nan)) for letter in ("", *LETTERS)]
)


def _table() -> np.ndarray:
    """The families of each letter code with each stage code."""
    table = np.zeros((len(LETTERS) + 1, len(STAGES) + 1, WORDS), np.uint64)
    for li, letter in enumerate((None, *LETTERS)):
        for si, stage in enumerate((None, *STAGES)):
            families = list(rules.LETTER_STAGE_FAMILIES.get((letter, stage), ()))
            if letter is not None:
                families += rules.LETTER_FAMILIES.get(letter, ())
            if stage is not None:
                families.append(stage)
            table[li, si] = mask_of(families)
    return table


TABLE = _table()

# Am stars: the K line, hydrogen and metal types (kA2hA5mA7V). The hydrogen
# type stands for the star, or the one type before the metal type (A0mA1Va).
_AM = re.compile(
    r"(?:(?:k[A-Z][\d.]*\s*)?h|(?=[AF][\d.]*m[OBAFGKM]))"
    r"(?P<hydrogen>[OBAFGKM][\d.]*)\s*(?:m[A-Z][\d.]*)?"
)
# The subtype can be in brackets (F(6)V) or have a "+" (K5+III). An O or B star
# can have N or C (ON8.5V). SIMBAD writes class 0 as "_0" (G2_0).
_CLASS = re.compile(
    r"\s*(?P<prefix>esd|usd|sd|d|g|c)?"
    r"(?P<letter>MS|SC|OB|D[ABCOQZXP]*(?![a-z])|W[NCOR]|C(?=[-\d,(:\s]|$)"
    r"|S(?=[\d/:,\se]|$)|[RN](?=[\d\s:e.,]|$)|[LTY](?=\d)|[OBAFGKM](?!-rich))"
    r"(?:(?<=[OB])[NC](?=\d))?"
    r"\(?(?P<subtype>[\d.]*)\)?(?:[-/][OBAFGKM]?[\d.]+)?"
    r"[\s:()\-_+]*"
    r"(?P<luminosity>0-Ia|Ia\+|Ia0|Iab|Ia|Ib|III|II|IV|VII|VI|V|I|0)?"
)
_BARIUM = re.compile(r"Ba(?![a-z])")
# Emission lines after the class: an "e" alone or with n, p, q, k or v (B2Ve,
# B(0/3)ne, B1IV-Ve, B[e]). He, Fe, pec and weak are other marks.
_EMISSION = re.compile(r"(?<![A-Za-z])[knpqv]*e[kpqv]*(?![a-z])")
_ROMAN = re.compile(r"[IV]+[ab]*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def parse_spectral_type(text: str) -> tuple[str | None, str | None, np.ndarray]:
    """The letter and stage of an MK spectral type, and its other families.

    A composite type gives its first star. A letter is a key of LETTER_CODE,
    a stage a key of STAGE_CODE.
    """
    return _parse(text)[:3]


def _parse(text: str) -> tuple[str | None, str | None, np.ndarray, float | None]:
    """`parse_spectral_type` and the subtype of the letter."""
    for word, word_families in rules.SPECTRAL_TYPE_WORDS.items():
        if text.startswith(word):
            return None, None, mask_of(word_families), None
    am = _AM.match(text)
    if am is not None:
        text = am["hydrogen"] + text[am.end() :]
    found = _CLASS.match(text)
    if found is None:
        return None, None, NONE, None
    letter = found["letter"]
    prefix, luminosity = found["prefix"], found["luminosity"]
    extra = NONE
    if letter[0] == "D" and luminosity == "V":
        extra = mask_of(
            rules.PULSATING_WHITE_DWARF_CLASSES.get(
                letter[:2], rules.PULSATING_WHITE_DWARF
            )
        )
    if letter == "OB":
        letter = "B"
    elif letter[0] in "DW":
        letter = letter[0]
    stage = None
    if prefix in rules.SUBDWARF_PREFIXES or (prefix and luminosity is None):
        stage = rules.PREFIX_STAGES[prefix]
    elif luminosity is not None:
        stage = rules.LUMINOSITY_CLASSES["0" if luminosity == "0-Ia" else luminosity]
    # A white dwarf has no luminosity class.
    if letter == "D":
        stage = None
    barium = (
        am is None
        and letter in rules.BARIUM_LETTERS
        and _BARIUM.search(text, found.end()) is not None
    )
    number = _NUMBER.match(found["subtype"])
    subtype = None if number is None else float(number[0])
    return letter, stage, extra | BIT["barium-star"] if barium else extra, subtype


def _first_star(text: str) -> str:
    second = rules.COMPOSITE_SPECTRAL_TYPE.search(text)
    return text if second is None else text[: second.start()]


def _emission_lines(text: str) -> tuple[int]:
    """1 when the first star of an MK spectral type has emission lines, else 0."""
    first = _first_star(text)
    found = _CLASS.match(first)
    if found is None:
        return (0,)
    tail = _ROMAN.sub(" ", first[found.end() :])
    return (int(_EMISSION.search(tail) is not None),)


# The codes of `_spectral_codes` for a null type, and where its other
# families start.
NO_CODES = (0,) * (4 + WORDS)
EXTRA = slice(4, None)


def _spectral_codes(text: str) -> tuple[int, ...]:
    """The letter and stage codes, the subtype in tenths, 1 when the first
    star has a WN class too (O2If*/WN5), and the words of the other
    families."""
    letter, stage, extra, subtype = _parse(text)
    return (
        0 if letter is None else LETTER_CODE[letter],
        0 if stage is None else STAGE_CODE[stage],
        0 if subtype is None else round(subtype * 10),
        int("WN" in _first_star(text)),
        *extra.tolist(),
    )


def _mask_of_codes(codes: tuple[int, ...] | np.ndarray) -> np.ndarray:
    """The families of the letter, the stage and the others of `_spectral_codes`."""
    extra = np.asarray(codes[EXTRA], np.uint64)
    return extra | TABLE[int(codes[0]), int(codes[1])]


def of_spectral_type(text: str) -> list[str]:
    """The published families of a star of this MK spectral type, in FAMILIES
    order."""
    mask = closure(_mask_of_codes(_spectral_codes(text))[None])[0]
    return [family for family in rules.FAMILIES if (mask & BIT[family]).any()]


def most_specific(
    families: Iterable[str],
    order: Sequence[str],
    parents: Mapping[str, Sequence[str]],
) -> list[str]:
    """The families that contain none of the others, in `order`. `parents`
    gives the parent families of each family of the tree."""
    given = set(families)
    contained = {parent for family in given for parent in parents.get(family, ())}
    return [f for f in order if f in given and f not in contained]


def _by_value(array: pa.Array | pa.ChunkedArray, map_one, null: tuple) -> np.ndarray:
    """`map_one` of each distinct value, one row per row of `array`, with
    `null` for a null value. Each result is a tuple of `len(null)` integers."""
    if isinstance(array, pa.ChunkedArray):
        array = array.combine_chunks()
    encoded = pc.dictionary_encode(array)
    values = [map_one(value) for value in encoded.dictionary.to_pylist()]
    table = np.array([*values, null], np.uint64).reshape(-1, len(null))
    return table[encoded.indices.fill_null(len(values)).to_numpy()]


STAGE_BITS = np.array([BIT[stage] for stage in STAGES], np.uint64)


def _published_stage(published: np.ndarray) -> np.ndarray:
    """The stage code of each mask with exactly one stage family, else 0."""
    found = has(published[:, None], STAGE_BITS)
    return np.where(found.sum(axis=1) == 1, found.argmax(axis=1) + 1, 0)


# The `_by_value` row of no families.
NONE_CODES = (0,) * WORDS


def _masks(array, table: Mapping[str, tuple[str, ...]]) -> np.ndarray:
    return _by_value(
        array, lambda value: tuple(mask_of(table.get(value, ())).tolist()), NONE_CODES
    )


# A GCVS subtype in brackets: "UVN(YY)", "RR(B)".
_GCVS_SUBTYPE = re.compile(r"(?P<type>[^(]+)\([^)]*\)")


def _gcvs_mask(vartype: str) -> tuple[int, ...]:
    types = [
        found["type"] if (found := _GCVS_SUBTYPE.fullmatch(part)) else part
        for part in vartype.split("+")
    ]
    found = (f for part in types for f in rules.GCVS_FAMILIES.get(part, ()))
    return tuple(mask_of(found).tolist())


def _gcvs(rows: pa.Table) -> np.ndarray:
    """The families of the GCVS type of each row."""
    return _by_value(rows["vartype_gcvs"], _gcvs_mask, NONE_CODES)


def _numbers(rows: pa.Table, name: str) -> np.ndarray:
    return rows[name].cast(pa.float64()).fill_null(np.nan).to_numpy()


def _flame_stage(rows: pa.Table) -> np.ndarray:
    """The FLAME stage code of each row, from the first run whose fit holds.

    The flag digits gate nothing: "a non-zero flag does not mean that the
    result is bad or should be discarded" (Gaia DR4 documentation,
    Sect. 16.3.5.7). A digit D that removes a value leaves it null.
    """
    bounds = np.array([bound for bound, _ in rules.FLAME_STAGES])
    codes = np.array([STAGE_CODE[stage] for _, stage in rules.FLAME_STAGES])
    out = np.zeros(rows.num_rows, np.int64)
    for run in reversed(FLAME_RUNS):
        stage = _numbers(rows, f"evolstage_flame{run}")
        mass = _numbers(rows, f"mass_flame{run}")
        holds = ~np.isnan(mass) & (stage >= rules.FLAME_MIN_STAGE)
        at = np.minimum(np.searchsorted(bounds, stage, side="right"), bounds.size - 1)
        out = np.where(holds, codes[at], out)
    return out


def _isin(column: pa.ChunkedArray, values: frozenset[str]) -> np.ndarray:
    found = pc.is_in(column, pa.array(sorted(values), pa.string()))
    return found.fill_null(False).to_numpy(zero_copy_only=False)


def _colour(rows: pa.Table) -> np.ndarray:
    return _numbers(rows, "phot_bp_mean_mag") - _numbers(rows, "phot_rp_mean_mag")


def _gaia_white_dwarf(rows: pa.Table, *, unplaced: bool = False) -> np.ndarray:
    """The rows that ESP-ELS tags a white dwarf, below the white-dwarf line
    (`_absolute_g`). A row with no absolute G counts as `unplaced`."""
    line = rules.WHITE_DWARF_INTERCEPT + rules.WHITE_DWARF_SLOPE * _colour(rows)
    absolute = _absolute_g(rows)
    below = np.where(np.isnan(absolute), unplaced, absolute > line)
    tagged = _isin(rows["spectraltype_espels"], frozenset({rules.WHITE_DWARF_TAG}))
    return (
        below & tagged & _isin(rows["flags_espels_spectraltype"], rules.ESP_QUALITIES)
    )


def _red(rows: pa.Table) -> np.ndarray:
    """The rows that Gaia finds red and not a white dwarf. With no distance
    the line cannot rule ESP-ELS out, so its tag alone keeps the white dwarf."""
    return (_colour(rows) > rules.SYSTEM_WHITE_DWARF_MAX_BP_RP) & ~_gaia_white_dwarf(
        rows, unplaced=True
    )


def _system_types(rows: pa.Table) -> dict[str, pa.ChunkedArray]:
    """The columns of the types of its SIMBAD system, null in each row that
    they do not hold for. A white-dwarf type does not hold for a `_red` row;
    the system's other column still can."""
    sp_type, otype = rows["simbad_system_sp_type"], rows["simbad_system_otype"]
    parsed = _by_value(sp_type, _spectral_codes, NO_CODES)
    letter, stage = parsed[:, 0].astype(np.int64), parsed[:, 1].astype(np.int64)
    red = _red(rows)
    none = pa.scalar(None, pa.string())

    def holding(column: pa.ChunkedArray, given: np.ndarray) -> pa.ChunkedArray:
        white_dwarf = has(closure(given), BIT["white-dwarf"])
        return pc.if_else(pa.array(~(white_dwarf & red)), column, none)

    return {
        "simbad_system_sp_type": holding(
            sp_type, parsed[:, EXTRA] | TABLE[letter, stage]
        ),
        "simbad_system_otype": holding(otype, _masks(otype, rules.OTYPE_FAMILIES)),
    }


def spectral_type(rows: pa.Table) -> pa.ChunkedArray:
    """The MK spectral type of each row: the first one in SPECTRAL_TYPES that
    holds. `rows` has SPECTRAL_COLUMNS."""
    return _first_type(rows, _system_types(rows))


def _first_type(rows: pa.Table, system: dict[str, pa.ChunkedArray]) -> pa.ChunkedArray:
    return pc.coalesce(*(system.get(name, rows[name]) for name in SPECTRAL_TYPES))


def _esphs_stage(
    rows: pa.Table, letter: np.ndarray, excluded: np.ndarray
) -> np.ndarray:
    """The ESP-HS stage code of each row with the `letter` code: main sequence
    or giant by log g. `excluded` marks an emission-line star by its MK type
    or object type."""
    teff, logg = _numbers(rows, "teff_esphs"), _numbers(rows, "logg_esphs")
    low, high = ESPHS_TEFF[letter].T
    excluded = excluded | _isin(rows["classlabel_espels"], rules.ESPHS_EXCLUDED_ELS)
    holds = (teff >= low) & (teff <= high) & (logg <= rules.ESPHS_MAX_LOGG)
    holds &= ~excluded
    main = logg >= rules.ESPHS_MIN_MAIN_SEQUENCE_LOGG
    stage = np.where(main, STAGE_CODE["main-sequence"], STAGE_CODE["giant"])
    return np.where(holds, stage, 0)


def _esp_letter(rows: pa.Table) -> np.ndarray:
    """The letter code of each ESP-ELS tag whose quality holds."""
    quality = rows["flags_espels_spectraltype"].fill_null("")
    keys = pc.binary_join_element_wise(rows["spectraltype_espels"], quality, "/")

    def code(key: str) -> tuple[int]:
        tag, digit = key.split("/")
        letter, holds = rules.ESP_LETTERS.get(tag, (None, frozenset()))
        return (LETTER_CODE[letter] if letter is not None and digit in holds else 0,)

    return _by_value(keys, code, (0,))[:, 0].astype(np.int64)


# A bit for each object type of a conflict rule.
CONFLICT_BIT = {
    code: np.uint64(1 << n)
    for n, code in enumerate(
        sorted(
            {code for code, _, _ in (*rules.OTYPE_OVER_MK, *rules.MK_OVER_OTYPE)}
            | {rules.WN_STAR_OTYPE}
        )
    )
}
NO_CONFLICT = np.uint64(0)
_UNCOVERED = np.iinfo(np.int64).max


def _compiled(rule: rules.ConflictRule) -> tuple[np.uint64, np.ndarray, np.ndarray]:
    """The object type bit of a rule, the lowest subtype in tenths that it
    covers for each letter code, and the stage codes that it covers."""
    code, letters, stages = rule
    floor = np.full(len(LETTERS) + 1, _UNCOVERED if letters else 0, np.int64)
    for entry in letters or ():
        letter = entry.rstrip("0123456789.")
        floor[LETTER_CODE[letter]] = round(float(entry[len(letter) :] or 0) * 10)
    covered = np.zeros(len(STAGES) + 1, bool)
    covered[[STAGE_CODE[stage] for stage in stages]] = True
    return CONFLICT_BIT[code], floor, covered


OTYPE_OVER_MK = tuple(_compiled(rule) for rule in rules.OTYPE_OVER_MK)
MK_OVER_OTYPE = tuple(
    (*_compiled(rule), ~(STAGE_MASK & mask_of(rules.OTYPE_FAMILIES[rule[0]])))
    for rule in rules.MK_OVER_OTYPE
)
WN_LETTERS = [LETTER_CODE[letter] for letter in sorted(rules.WN_STAR_LETTERS)]


def _settle(
    otypes: np.ndarray, parsed: np.ndarray, families: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The MK letter and stage codes and the object type families of each
    row, without the losing side of a conflict between them.

    `otypes` holds the CONFLICT_BIT of each row, `parsed` its
    `_spectral_codes`.
    """
    letter, stage = parsed[:, 0].astype(np.int64), parsed[:, 1].astype(np.int64)
    subtype = parsed[:, 2].astype(np.int64)

    def covers(bit: np.uint64, floor: np.ndarray, at: np.ndarray) -> np.ndarray:
        return ((otypes & bit) != 0) & (subtype >= floor[letter]) & at[stage]

    lost = np.zeros(len(letter), bool)
    for bit, floor, at in OTYPE_OVER_MK:
        lost |= covers(bit, floor, at)
    for bit, floor, at, kept in MK_OVER_OTYPE:
        families = _where(covers(bit, floor, at), families & kept, families)
    wn_star = (parsed[:, 3] != 0) & np.isin(letter, WN_LETTERS)
    wolf_rayet = wn_star & ((otypes & CONFLICT_BIT[rules.WN_STAR_OTYPE]) != 0)
    return (
        np.where(wolf_rayet, 0, letter),
        np.where(lost | wolf_rayet, 0, stage),
        families,
    )


# Where `_otype_codes` puts each value.
OTYPE_MASK = slice(0, WORDS)
OTYPE_CONFLICT = WORDS
OTYPE_CANDIDATE = slice(WORDS + 1, 2 * WORDS + 1)
OTYPE_EXCLUDED = 2 * WORDS + 1


def _otype_codes(value: str) -> tuple[int, ...]:
    """The OTYPE_FAMILIES mask, the CONFLICT_BIT and the
    CANDIDATE_OTYPE_FAMILIES mask of an object type, and 1 when it stops the
    ESP-HS stage."""
    return (
        *mask_of(rules.OTYPE_FAMILIES.get(value, ())).tolist(),
        int(CONFLICT_BIT.get(value, NO_CONFLICT)),
        *mask_of(rules.CANDIDATE_OTYPE_FAMILIES.get(value, ())).tolist(),
        int(value in rules.ESPHS_EXCLUDED_OTYPES),
    )


def _class_codes(value: str) -> tuple[int, ...]:
    """The CLASS_FAMILIES mask of a Metadata class and the CONFLICT_BIT of the
    object type that gives it."""
    otype = rules.CLASS_OTYPES.get(value, "")
    return (
        *mask_of(rules.CLASS_FAMILIES.get(value, ())).tolist(),
        int(CONFLICT_BIT.get(otype, NO_CONFLICT)),
    )


def _classes(classes: pa.Array | pa.ChunkedArray) -> tuple[np.ndarray, np.ndarray]:
    """The CLASS_FAMILIES masks and the CONFLICT_BIT of each class."""
    found = _by_value(classes, _class_codes, (*NONE_CODES, 0))
    return found[:, :WORDS], found[:, WORDS]


def _absolute_g(rows: pa.Table) -> np.ndarray:
    """Gaia's M_G: from a 5σ parallax, else from the distance group, else
    from the exoplanet catalogue."""
    parallax, error = _numbers(rows, "parallax"), _numbers(rows, "parallax_error")
    with np.errstate(divide="ignore", invalid="ignore"):
        distance = np.where(
            parallax / error > MIN_PARALLAX_SNR, 1000 / parallax, np.nan
        )
    for name in ("distance", "host_distance"):
        distance = np.where(np.isnan(distance), _numbers(rows, name), distance)
    return _numbers(rows, "phot_g_mean_mag") - 5 * np.log10(distance / 10)


def _gaia_allows(rows: pa.Table, candidate: np.ndarray) -> np.ndarray:
    """The families of the `candidate` masks that Gaia does not rule out. A
    star brighter than BROWN_DWARF_MIN_ABSOLUTE_G (`_absolute_g`) is no brown
    dwarf. A `_red` star is no white dwarf."""
    bright = _absolute_g(rows) < rules.BROWN_DWARF_MIN_ABSOLUTE_G
    candidate = _where(bright, candidate & ~BIT["brown-dwarf"], candidate)
    return _where(_red(rows), candidate & ~BIT["white-dwarf"], candidate)


def masks(
    rows: pa.Table,
    classes: pa.Array | pa.ChunkedArray,
    bases: pa.Array | pa.ChunkedArray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """The published and the estimated family masks of the Point source `rows`.

    `classes` is the Metadata class of each row, and `bases` the
    `class_basis` (`constants.stars.class_basis`) of the row that gave it. A
    candidate's class gives estimated families, as a candidate object type
    does.
    """
    n = rows.num_rows
    system = _system_types(rows)
    no_otype = (*NONE_CODES, 0, *NONE_CODES, 0)
    otype = {
        name: _by_value(system.get(name, rows[name]), _otype_codes, no_otype)
        for name in dict.fromkeys((*OTYPES, *CANDIDATE_OTYPES))
    }
    parsed = _by_value(_first_type(rows, system), _spectral_codes, NO_CODES)
    given, conflicts = _classes(classes)
    guessed = np.zeros(n, bool)
    if bases is not None:
        guessed = pc.equal(bases, CANDIDATE).fill_null(False)
        guessed = guessed.to_numpy(zero_copy_only=False)
    candidate = _where(guessed, given, NONE)
    given = _where(guessed, NONE, given)
    conflicts = np.where(guessed, NO_CONFLICT, conflicts)
    excluded = np.zeros(n, bool)
    for name in OTYPES:
        given |= otype[name][:, OTYPE_MASK]
        conflicts |= otype[name][:, OTYPE_CONFLICT]
        excluded |= otype[name][:, OTYPE_EXCLUDED] != 0
    for name in CANDIDATE_OTYPES:
        candidate |= otype[name][:, OTYPE_CANDIDATE]
    candidate = _gaia_allows(rows, candidate)
    mk_letter, mk_stage, given = _settle(conflicts, parsed, given)
    paper = _numbers(rows, "logg_literature") > rules.WHITE_DWARF_LOGG
    published = (
        parsed[:, EXTRA]
        | TABLE[mk_letter, mk_stage]
        | given
        | _gcvs(rows)
        | _where(paper, BIT["white-dwarf"], NONE)
    )
    # A stage that an object type gives joins the MK letter as an MK stage
    # does. A family that states a letter, such as red-giant, keeps its stage
    # to that letter.
    stage_given = _published_stage(closure(published & ~LETTER_MASK))
    published = closure(published)
    stage_known = np.where(mk_stage > 0, mk_stage, stage_given)
    published = closure(published | TABLE[mk_letter, stage_known])

    fixed = states_of(published)
    fixed |= np.where(mk_letter > 0, rules.LETTER, 0)
    fixed |= np.where(stage_known > 0, rules.STAGE, 0)
    els = _masks(rows["classlabel_espels"], rules.ELS_FAMILIES)
    white_dwarf = _gaia_white_dwarf(rows)
    spicy = _masks(rows["class_spicy"], rules.SPICY_FAMILIES)
    labels = zeros(n)
    # Of two labels that state the same, the first in this order counts.
    for label in (
        candidate,
        els,
        _where(white_dwarf, BIT["white-dwarf"], NONE),
        spicy,
    ):
        kept = _where((states_of(label) & fixed) != 0, NONE, label)
        labels |= kept
        fixed |= states_of(kept)

    # A tag that fails its quality check gives no letter, so FLAME gives the
    # stage. For such O and B tags, FLAME is right as often as ESP-HS.
    letter = np.where(fixed & rules.LETTER, mk_letter, _esp_letter(rows))
    for name in SPECTRAL_TYPES:
        emission = _by_value(system.get(name, rows[name]), _emission_lines, (0,))
        excluded |= emission[:, 0] != 0
    estimate = np.where(
        ESPHS_LETTER[letter], _esphs_stage(rows, letter, excluded), _flame_stage(rows)
    )
    stage = np.where(fixed & rules.STAGE, stage_known, estimate)
    every = closure(TABLE[letter, stage] | labels | published)
    return published, every & ~published


def of_classes(classes: pa.Array | pa.ChunkedArray) -> np.ndarray:
    """The published family masks of objects with no Point source row, such as
    the pulsars of the Pulsar timing table, from their Metadata `classes`."""
    return closure(_classes(classes)[0])


def _flag(rows: pa.Table, name: str) -> np.ndarray:
    return rows[name].fill_null(False).to_numpy(zero_copy_only=False)


def _atnf_types(value: str) -> tuple[int, ...]:
    """The ATNF_TYPES families of a `type_atnf`: codes with references,
    "RRAT[zhx+23],HE"."""
    codes = (re.sub(r"\[.*?\]", "", code) for code in value.split(","))
    found = (f for code in codes for f in rules.ATNF_TYPES.get(code.strip(), ()))
    return tuple(mask_of(found).tolist())


def _of_pulsar_timing(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    published = _by_value(rows["type_atnf"], _atnf_types, NONE_CODES)
    for name, found in rules.PULSAR_FLAGS.items():
        published |= _where(_flag(rows, name), mask_of(found), NONE)
    fast = _numbers(rows, "period") < rules.MILLISECOND_PERIOD
    published |= _where(fast, mask_of(rules.MILLISECOND_PULSAR), NONE)
    binary = rows["binary_model"].is_valid().to_numpy(zero_copy_only=False)
    published |= _where(binary, mask_of(rules.BINARY_PULSAR), NONE)
    return published, zeros(rows.num_rows)


def _donor_classes(value: str) -> tuple[int, ...]:
    """The published then the estimated X_RAY_DONOR_CLASSES families of a
    `donor_class`. A word with "?" is estimated."""
    published, estimated = [], []
    for word in value.split("/"):
        guess = "?" in word
        found = rules.X_RAY_DONOR_CLASSES.get(word.replace("?", "").strip(), ())
        (estimated if guess else published).extend(found)
    return (*mask_of(published).tolist(), *mask_of(estimated).tolist())


_SYMBIOTIC_LETTER = LETTER_CODE[rules.SYMBIOTIC_DONOR[0]]
_SYMBIOTIC_STAGES = {STAGE_CODE[stage] for stage in rules.SYMBIOTIC_DONOR[1]}


def _donor_type(value: str) -> tuple[int, int]:
    """1 when an MK type is that of a white dwarf, and 1 when it is that of
    a SYMBIOTIC_DONOR."""
    codes = _spectral_codes(value)
    mask = closure(_mask_of_codes(codes)[None])[0]
    symbiotic = codes[0] == _SYMBIOTIC_LETTER and codes[1] in _SYMBIOTIC_STAGES
    return int((mask & BIT["white-dwarf"]).any()), int(symbiotic)


def _of_x_ray_binaries(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    kinds = _masks(rows["kind"], rules.X_RAY_BINARY_KINDS)
    published = kinds | BIT[rules.X_RAY_BINARY]
    low_mass = has(kinds, BIT["low-mass-x-ray-binary"])
    donor = _by_value(rows["donor_class"], _donor_classes, (*NONE_CODES, *NONE_CODES))
    published |= donor[:, :WORDS]
    white_dwarf, symbiotic = _by_value(
        rows["donor_spectral_type"], _donor_type, (0, 0)
    ).T.astype(bool)
    neutron_star = _isin(rows["compact_type"], frozenset({rules.NEUTRON_STAR}))
    spin = _numbers(rows, "spin_period")
    transient = _isin(rows["variability"], frozenset({rules.X_RAY_TRANSIENT}))
    for found, families in (
        (_flag(rows, "bursts") & low_mass, rules.X_RAY_BURSTER),
        (white_dwarf & low_mass, rules.ULTRACOMPACT),
        (symbiotic & low_mass, rules.SYMBIOTIC),
        (
            neutron_star & low_mass & (spin < rules.ACCRETING_MILLISECOND_PERIOD),
            rules.ACCRETING_MILLISECOND,
        ),
        (transient, rules.TRANSIENT),
    ):
        published |= _where(found, mask_of(families), NONE)
    return published, donor[:, WORDS:]


# The X-ray binary columns that `of_held_neutron_stars` reads.
HELD_NEUTRON_STAR_COLUMNS = ("spin_period",)


def of_held_neutron_stars(rows: pa.Table) -> np.ndarray:
    """The published family masks that the X-ray binary `rows` give the held
    neutron star of each: X_RAY_PULSAR with a spin period."""
    pulsar = ~np.isnan(_numbers(rows, "spin_period"))
    return closure(_where(pulsar, mask_of(rules.X_RAY_PULSAR), NONE))


def _white_dwarf_class(value: str) -> tuple[int, ...]:
    """The families below white-dwarf that a White-dwarf fit class gives."""
    mask = closure(_mask_of_codes(_spectral_codes(value))[None])[0]
    return tuple((mask & BELOW_WHITE_DWARF).tolist())


BELOW_WHITE_DWARF = mask_of(
    f
    for f in rules.FAMILIES
    if f != "white-dwarf" and (_closed(f) & BIT["white-dwarf"]).any()
)


def _of_white_dwarf_fits(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    found = _by_value(rows["spectral_class"], _white_dwarf_class, NONE_CODES)
    guessed = _isin(rows["spectral_class_source"], frozenset({VINCENT_2024}))
    return _where(guessed, NONE, found), _where(guessed, found, NONE)


def _of_black_hole_masses(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    # Every row is the central black hole of a galaxy.
    return np.tile(BIT["supermassive-black-hole"], (rows.num_rows, 1)), zeros(
        rows.num_rows
    )


def _of_ulxs(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    # Every row is a candidate of the ULX catalogue.
    return np.tile(BIT["ultraluminous-x-ray-source"], (rows.num_rows, 1)), zeros(
        rows.num_rows
    )


# The columns that `of_rows` reads of each table, and its rules.
TABLE_RULES = {
    PULSAR_TIMING.slug: (
        (
            "radio",
            "gamma_ray",
            "x_ray",
            "period",
            "binary_model",
            "type_atnf",
            "soft_gamma_repeater",
        ),
        _of_pulsar_timing,
    ),
    X_RAY_BINARY.slug: (
        (
            "kind",
            "donor_class",
            "donor_spectral_type",
            "spin_period",
            "compact_type",
            "variability",
            "bursts",
        ),
        _of_x_ray_binaries,
    ),
    WHITE_DWARF_FIT.slug: (
        ("spectral_class", "spectral_class_source"),
        _of_white_dwarf_fits,
    ),
    BLACK_HOLE_MASS.slug: (("class_basis",), _of_black_hole_masses),
    ULX.slug: (("class_basis",), _of_ulxs),
}


def of_rows(slug: str, rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """The published and the estimated family masks of the `rows` of the
    table `slug`, one of TABLE_RULES, with its columns. They join those of
    the object of each row."""
    published, estimated = TABLE_RULES[slug][1](rows)
    published = closure(published)
    return published, closure(estimated) & ~published


def compact(masks: np.ndarray) -> np.ndarray:
    """Whether each family mask holds a compact star: a white dwarf or a
    neutron star. Gaia's fits and the relations of normal stars do not hold
    for it, as what Gaia sees of a pulsar is mostly its companion."""
    return has(masks, COMPACT)
