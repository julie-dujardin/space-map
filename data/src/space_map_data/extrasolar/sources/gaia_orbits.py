"""Gaia DR4 binary orbits and masses, one solution per star, for table 2.

A star takes its DR4 solution of nss_two_body_orbit with nss_masses. No DR3
orbit fills in for a star without one. Some columns keep their DR3 names (see
PUBLISHED).

A source with more than one solution keeps one, by SOLUTION_ORDER:
astrometric solutions first, because only they give the orbit in space, then
spectroscopic, then eclipsing. WITHHELD solutions give no orbit: a pulsation
models a pulsating star, and an OrbitalPoorlyConstrained orbit may be noise.
The masses join by source_id. A source with two mass rows keeps the one whose
combination method names the type of the kept solution most closely.

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC. Orbits: Gaia DR4
documentation, chapter 11.
"""

import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar.tables import BINARY_ORBIT, NSS_ASTROMETRY
from space_map_data.utils.arrays import find_sorted

logger = logging.getLogger(__name__)

ORBIT_TABLE = "nss_two_body_orbit"
MASSES_TABLE = "nss_masses"
# The JD that t_periastron and the eclipse times count from: the DR4
# reference epoch J2017.5 (gaia_source.ref_epoch).
REFERENCE_JD = 2_457_936.875

# First wins. DR4 marks a circular orbit by `subtype`, not by its type. A VIMO
# orbit is astrometric, but its semi-major axis is the variable star's.
SOLUTION_ORDER = (
    "AstroSpectroSB2",
    "AstroSpectroSB1",
    "Orbital",
    "VIMO",
    "OrbitalAlternative",
    "SB2",
    "SB2ScanAngleK1",
    "SB2ScanAngleK12",
    "SB1",
    "SB1ScanAngleK1",
    "SB1ScanAngleK12",
    "EclipsingSpectroSB2",
    "EclipsingSpectroSB1",
    "EclipsingBinary",
)
NOT_BINARY = frozenset({"Pulsation", "PulsationScanAngleK1", "PulsationScanAngleK12"})
POORLY_CONSTRAINED = "OrbitalPoorlyConstrained"
# Solutions that give no orbit row.
WITHHELD = NOT_BINARY | {POORLY_CONSTRAINED}
ASTROMETRIC = frozenset(SOLUTION_ORDER[:5])
ECLIPSING = frozenset(SOLUTION_ORDER[-3:])
# Astrometric orbits whose velocities fix the ascending node.
ASTRO_SPECTRO = frozenset({"AstroSpectroSB1", "AstroSpectroSB2"})
VIMO = "VIMO"
# The terms of a combination method that name each solution type, the
# closest first. A combined solution also takes the masses of its parts.
METHOD_TERMS = {
    "AstroSpectroSB2": ("ASTROSPECTROSB2", "ORBITAL", "SB2"),
    "AstroSpectroSB1": ("ASTROSPECTROSB1", "ORBITAL", "SB1"),
    "Orbital": ("ORBITAL",),
    "VIMO": ("VIMO",),
    "OrbitalAlternative": ("ORBITAL",),
    **{name: ("SB2",) for name in SOLUTION_ORDER[5:8]},
    **{name: ("SB1",) for name in SOLUTION_ORDER[8:11]},
    "EclipsingSpectroSB2": ("ECLIPSINGSPECTROSB2", "ECLIPSING", "SB2"),
    "EclipsingSpectroSB1": ("ECLIPSINGSPECTROSB1", "ECLIPSING", "SB1"),
    "EclipsingBinary": ("ECLIPSING",),
}
METHOD_SEPARATORS = re.compile(r"[+()_]")
# The terms that ask for a mass estimate and name no solution.
MASS_TERMS = frozenset({"M1", "M2"})
# The terms of nss_two_body_orbit types. Other terms name a resolved pair
# (PAIR) or an RVS orbit (LIA).
TWO_BODY_TERMS = frozenset(t for terms in METHOD_TERMS.values() for t in terms)
# An m1_ref of an outer orbit, whose m1 is the inner pair's total mass.
MULTIPLE_REF = "Multiple"
# The rank of a mass row whose method names no term of the kept type.
UNNAMED = len(max(METHOD_TERMS.values(), key=len))
ORBIT_GROUP, MASS_GROUP = BINARY_ORBIT.groups
COLUMNS = tuple(field.name for field in BINARY_ORBIT.group_fields)
SOLUTION_TYPE = "nss_solution_type"
# The published name of each stored column, where they differ. The stored
# names are DR3's.
PUBLISHED = {stored: name for name, stored in NSS_ASTROMETRY.items()} | {
    SOLUTION_TYPE: "solution_type",
    "corr_vec": "correlations",
    "obj_func": "obj_func_value",
    "goodness_of_fit": "gof",
    "r_spher_sum": "r_sphere_sum",
    "ecl_time_primary": "eclipse_time_primary",
    "ecl_time_secondary": "eclipse_time_secondary",
    "ecl_dur_primary": "eclipse_duration_primary",
    "ecl_dur_secondary": "eclipse_duration_secondary",
    "mass_correlations": "correlations",
}
LEFT_OUT = "left_out"
VECTOR_ITEM = pa.float32()
# Vectors parsed at once. The split text of a vector takes up to about 2 kB.
PARSE_ROWS = 50_000

# A column of the solutions by its published name.
Columns = Callable[[str], pa.ChunkedArray]


def starts(sorted_keys: np.ndarray) -> np.ndarray:
    """Whether each key of a sorted array is the first of its run."""
    return np.diff(sorted_keys, prepend=sorted_keys[:1] - 1) != 0


def family(solution_type: str) -> str:
    if solution_type in ASTROMETRIC:
        return "astrometric"
    return "eclipsing" if solution_type in ECLIPSING else "spectroscopic"


def part_paths(directory: Path, prefix: str) -> list[Path]:
    paths = sorted(directory.glob(f"{prefix}*.parquet"))
    if not paths:
        raise FileNotFoundError(f"no {prefix}*.parquet in {directory}")
    return paths


def parse_vectors(
    text: pa.ChunkedArray | pa.Array, item: pa.DataType = VECTOR_ITEM
) -> pa.Array:
    """Published arrays such as "[0.5,NaN]" or "[Orbital, SB1]" as lists of
    `item`."""
    text = pc.utf8_trim(text, "[]")
    if isinstance(text, pa.ChunkedArray):
        text = text.combine_chunks()
    parts = pc.split_pattern(text, ",")
    items = pc.utf8_trim(pc.list_flatten(parts), ' "')
    parent = pc.list_parent_indices(parts).to_numpy()
    # An empty array splits into one empty string.
    filled = pc.not_equal(items, "").to_numpy(zero_copy_only=False)
    counts = np.bincount(parent[filled], minlength=len(text))
    offsets = pa.array(np.r_[0, np.cumsum(counts)].astype(np.int32))
    values = pc.cast(items.filter(pa.array(filled)), item)
    return pa.ListArray.from_arrays(offsets, values, mask=text.is_null())


def _lists(values: pa.ChunkedArray, kind: pa.DataType) -> pa.Array:
    """A published array column as `kind`. The files hold arrays as lists or
    as text."""
    if pa.types.is_list(values.type) or pa.types.is_large_list(values.type):
        return values.combine_chunks().cast(kind)
    if not pa.types.is_string(values.type) and not pa.types.is_large_string(
        values.type
    ):
        raise TypeError(f"cannot read a {values.type} column as {kind}")
    item = kind.value_type
    if not pa.types.is_floating(item) and not pa.types.is_string(item):
        raise TypeError(f"cannot parse text into {kind}")
    return pa.concat_arrays(
        [
            parse_vectors(values.slice(start, PARSE_ROWS), item)
            for start in range(0, len(values), PARSE_ROWS)
        ]
        or [pa.array([], kind)]
    ).cast(kind)


def _stored(
    column: Columns, kept: pa.Array, fields: list[pa.Field]
) -> dict[str, pa.Array]:
    """The columns `fields` of the rows `kept`, in table 2's names and types."""
    columns = {}
    for stored in fields:
        name, kind = stored.name, stored.type
        values = column(PUBLISHED.get(name, name)).take(kept)
        columns[name] = (
            _lists(values, kind)
            if pa.types.is_list(kind)
            else values.combine_chunks().cast(kind)
        )
    return columns


def merge_reports(total: dict, part: dict) -> dict:
    """The sum of two reports: counts add, and so do the counts by name."""
    out = dict(total)
    for key, value in part.items():
        if isinstance(value, dict):
            out[key] = dict(Counter(out.get(key, {})) + Counter(value))
        else:
            out[key] = out.get(key, 0) + value
    return out


# The report keys that log_report names; it logs the others as they are.
REPORT_KEYS = (
    "joined",
    "joined_by_family",
    "with_masses",
    "left_out",
    "left_out_by_pair",
    "outside",
    "outside_by_family",
)


def log_report(report: dict) -> None:
    logger.info(
        "Gaia DR4 orbits: %d joined %s, %d with masses; %d solutions left out %s;"
        " %d sources read are not among the stars %s; %s",
        *(report.get(key, 0) for key in REPORT_KEYS),
        {k: v for k, v in report.items() if k not in REPORT_KEYS},
    )


@dataclass(frozen=True)
class Orbits:
    """The kept solution of each source with its masses, sorted by source.

    `rows` has `source_id`, the columns of table 2 and `left_out`, the types
    of the other solutions of the source.
    """

    rows: pa.Table
    counts: dict[str, int]

    @classmethod
    def region(cls, orbits: pa.Table | None, masses: pa.Table | None) -> Orbits:
        """The solutions of one region file and its mass rows. None is a
        region without a file."""
        if orbits is None:
            return cls.empty()
        if masses is None:
            masses = pa.table(
                {"source_id": pa.array([], pa.int64())}
                | {
                    PUBLISHED.get(f.name, f.name): pa.array([], f.type)
                    for f in MASS_GROUP.columns
                }
            )
        return cls.build(orbits.column, masses, log=False)

    @classmethod
    def empty(cls) -> Orbits:
        fields = [pa.field("source_id", pa.int64()), *BINARY_ORBIT.group_fields]
        rows = pa.schema([*fields, pa.field(LEFT_OUT, pa.list_(pa.string()))])
        return cls(rows.empty_table(), {})

    @classmethod
    def build(cls, column: Columns, masses: pa.Table, log: bool = True) -> Orbits:
        """`column` gives each column of nss_two_body_orbit by its published
        name."""
        all_types = column(PUBLISHED[SOLUTION_TYPE]).combine_chunks()
        unknown = set(pc.unique(all_types).to_pylist()) - set(SOLUTION_ORDER) - WITHHELD
        if unknown:
            raise ValueError(f"orbit solution types with no rank: {sorted(unknown)}")
        not_binary = pc.is_in(all_types, value_set=pa.array(sorted(NOT_BINARY)))
        poorly = pc.equal(all_types, POORLY_CONSTRAINED)
        not_shown = pc.or_(not_binary, poorly).to_numpy(zero_copy_only=False)
        candidates = np.flatnonzero(~not_shown)
        types = all_types.take(pa.array(candidates))
        rank = pc.index_in(types, value_set=pa.array(SOLUTION_ORDER)).to_numpy()
        source = column("source_id").to_numpy()[candidates]
        local = np.lexsort((rank, source))
        order, source = candidates[local], source[local]
        first = starts(source)
        group = np.cumsum(first) - 1
        others = np.flatnonzero(~first)
        per_source = np.bincount(group[others], minlength=int(first.sum()))
        offsets = np.r_[0, np.cumsum(per_source)]
        left_out = pa.ListArray.from_arrays(
            pa.array(offsets.astype(np.int32)), all_types.take(pa.array(order[others]))
        )
        kept = pa.array(order[first])
        kept_source = source[first]
        kept_types = all_types.take(kept)

        columns = {"source_id": pa.array(kept_source, pa.int64())}
        columns |= _stored(column, kept, list(ORBIT_GROUP.columns))
        mass_columns, counts = _masses(masses, kept_source, kept_types, log)
        columns |= mass_columns
        columns[LEFT_OUT] = left_out
        counts |= {
            "solutions": len(all_types),
            "not_binary": pc.sum(not_binary).as_py() or 0,
            "poorly_constrained": pc.sum(poorly).as_py() or 0,
            "sources": kept_source.size,
        }
        if log:
            logger.info(
                "Gaia DR4 orbits: %d solutions of %d sources; masses: %s",
                source.size,
                kept_source.size,
                counts,
            )
        return cls(pa.table(columns), counts)

    @property
    def source_id(self) -> np.ndarray:
        return self.rows["source_id"].to_numpy()

    def join(self, stars: pa.Table) -> pa.Table:
        """`stars` with the columns of table 2 of their `source_id`, null
        where a star has none."""
        at = find_sorted(self.source_id, stars["source_id"].to_numpy())
        take = pa.array(at, mask=at < 0)
        for name in COLUMNS:
            stars = stars.append_column(name, self.rows[name].take(take))
        return stars

    def report(self, joined: np.ndarray) -> dict:
        """Counts of the sources that rows took, and of those left outside.
        `joined` are the source ids that got a row."""
        types = self.rows[SOLUTION_TYPE].to_pylist()
        left_out = self.rows[LEFT_OUT].to_pylist()
        took = np.isin(self.source_id, joined)
        rows = Counter(family(types[k]) for k in np.flatnonzero(took).tolist())
        pairs = Counter(
            f"{types[k]} over {other}"
            for k in np.flatnonzero(took).tolist()
            for other in left_out[k]
        )
        outside = Counter(family(types[k]) for k in np.flatnonzero(~took).tolist())
        has_masses = self.rows["m1"].is_valid().to_numpy(zero_copy_only=False)
        return {
            "joined": int(took.sum()),
            "joined_by_family": dict(rows),
            "with_masses": int((took & has_masses).sum()),
            "left_out": sum(pairs.values()),
            "left_out_by_pair": dict(pairs.most_common()),
            "outside": int((~took).sum()),
            "outside_by_family": dict(outside),
        }


def _terms(method: str) -> set[str]:
    return set(filter(None, METHOD_SEPARATORS.split(method)))


def _method_ranks(method: pa.Array) -> tuple[list[str], np.ndarray]:
    """ "<method>|<type>" for each combination method and each solution type
    that one of its terms names, and the place of the closest such term among
    the type's terms."""
    keys, ranks = [], []
    for m in pc.unique(method).drop_null().to_pylist():
        found = _terms(m)
        for kind, terms in METHOD_TERMS.items():
            places = [k for k, term in enumerate(terms) if term in found]
            if places:
                keys.append(f"{m}|{kind}")
                ranks.append(places[0])
    return keys, np.array(ranks, np.int64)


def _usable(masses: pa.Table, named: np.ndarray) -> np.ndarray:
    """Whether each mass row may stand for the kept solution. nss_masses also
    lists masses of resolved pairs, RVS orbits and multiple orbits: an unnamed
    row must name only two-body types, and no outer orbit's row is used."""
    method = masses["combination_method"].combine_chunks()
    two_body = [
        m
        for m in pc.unique(method).drop_null().to_pylist()
        if (_terms(m) - MASS_TERMS) and (_terms(m) - MASS_TERMS) <= TWO_BODY_TERMS
    ]
    only_two_body = pc.is_in(method, value_set=pa.array(two_body, pa.string()))
    only_two_body = only_two_body.to_numpy(zero_copy_only=False)
    outer = pc.starts_with(masses["m1_ref"], MULTIPLE_REF).fill_null(False)
    return (named | only_two_body) & ~outer.to_numpy(zero_copy_only=False)


def _counted(method: pa.Array, solution: pa.Array, rows: np.ndarray) -> dict:
    return dict(
        Counter(
            f"{m} for {t}"
            for m, t in zip(
                method.take(pa.array(rows)).to_pylist(),
                solution.take(pa.array(rows)).to_pylist(),
            )
        )
    )


def _masses(
    masses: pa.Table,
    kept_source: np.ndarray,
    kept_types: pa.Array,
    log: bool = True,
) -> tuple[dict[str, pa.Array], dict[str, int]]:
    """The mass columns for each kept solution, and counts of the mass rows.

    A source keeps the mass row whose method names its type most closely,
    else one that names another two-body solution of it.
    """
    at = find_sorted(kept_source, masses["source_id"].to_numpy())
    without = at < 0
    if log and without.any():
        logger.warning(
            "Gaia DR4 masses: %d rows of sources with no orbit solution, e.g. %s",
            int(without.sum()),
            masses["source_id"].to_numpy()[without][:10].tolist(),
        )
    masses = masses.filter(pa.array(~without))
    at = at[~without]
    method = masses["combination_method"].combine_chunks()
    solution = kept_types.take(pa.array(at))
    keys, ranks = _method_ranks(method)
    key = pc.index_in(
        pc.binary_join_element_wise(method, solution, "|"),
        value_set=pa.array(keys, pa.string()),
    )
    # -1 picks UNNAMED, the last entry.
    rank = np.r_[ranks, UNNAMED][key.fill_null(-1).to_numpy(zero_copy_only=False)]
    named = rank < UNNAMED
    unusable = ~_usable(masses, named)
    if log and unusable.any():
        logger.info(
            "Gaia masses: %d rows of no two-body solution left out: %s",
            int(unusable.sum()),
            _counted(method, solution, np.flatnonzero(unusable)),
        )
    candidates = np.flatnonzero(~unusable)
    order = candidates[np.lexsort((rank[candidates], at[candidates]))]
    first = starts(at[order])
    chosen = order[first]
    if log and (~first).any():
        logger.info(
            "Gaia masses: %d second rows of a source left out: %s",
            int((~first).sum()),
            _counted(method, solution, order[~first]),
        )
    unnamed = chosen[~named[chosen]]
    if log and unnamed.size:
        logger.info(
            "Gaia masses: %d rows kept from another solution of the source: %s",
            unnamed.size,
            _counted(method, solution, unnamed),
        )
    index = np.full(kept_source.size, -1, np.int64)
    index[at[chosen]] = chosen
    columns = _stored(
        masses.column,
        pa.array(index, mask=index < 0),
        list(MASS_GROUP.columns),
    )
    counts = {
        "mass_rows": int(masses.num_rows + without.sum()),
        "mass_rows_without_solution": int(without.sum()),
        "mass_rows_not_two_body": int(unusable.sum()),
        "mass_rows_left_out": int((~first).sum()),
        "masses_from_another_solution": int(unnamed.size),
    }
    return columns, counts
