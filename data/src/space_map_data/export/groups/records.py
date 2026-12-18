"""Record cards and discovery years of the kind pages of the compact
objects, the galaxies and the nebulae, from the served extrasolar export.

A record is the member of a page with the most or the least of a value, over
every member that has the value. It names a published member only: an
estimate puts an object on a page, but it does not support a claim about
that object. The home galaxy holds no record. A page shows its records in
the order of its list:
- a page of the compact objects takes the records of each subtree that holds
  its family (SUBTREE_RECORDS). The root page takes the nearest member of
  each of NEAREST_KINDS;
- a galaxy page: GALAXY_RECORDS; a nebula page: NEBULA_RECORDS.

Each record reads one quantity, with its unit in the bundle (QUANTITIES).
The pools of values:
- White-dwarf fit: the fit of the atmosphere that the spectral class shows,
  as the object page shows it, of the white dwarfs with a spectral class
  (`class_basis` confirmed);
- Pulsar timing: the spin period, the surface field and the distance;
- the held stars of System with a `class_basis` (the black holes): the mass
  that no rule fills, and the distance; Black-hole mass: mass and adopted
  distance;
- X-ray binary: the orbital period that no model assumes, and the mass of
  the compact object;
- the `mw` and `gx` render trees: the distance of the nearest member of each
  white-dwarf and galaxy page, walking the tree outwards (`_nearest`). A
  white-dwarf family whose list of brightest stars holds every member takes
  it from that list;
- Redshift: the stellar mass of each galaxy with an entry, as the masses come
  from papers on named galaxies;
- Extended: the adopted distance, the size at it and the H-alpha flux.
A distance is that of the object page: a star of `mw` and a galaxy of `gx`
are at their place in the tree, a pulsar's Point source row places it by
`extrasolar.placement`, else its timing distance does. A distance of low
accuracy places no record (LOW_ACCURACY, `adopted_low_accuracy`), nor does a
suspect parallax. Pulsar
timing and Black-hole mass are the only pools of a neutron star's or a
supermassive black hole's distance.

The discovery years of a page count each member of the X-ray binary rows by
its `discovery_year`, and of the ULX rows by the year of `first_detection`.
"""

import heapq
import json
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Container, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.stars.class_basis import CONFIRMED
from space_map_data.constants.stars.families import COMPACT_ROOT, MASK_COLUMNS, TREES
from space_map_data.export.extrasolar import galaxy_tree, render
from space_map_data.export.extrasolar.build import families_file, served
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.export.extrasolar.render import TreeShape
from space_map_data.export.groups import galaxy_family, nebula_family, star_family
from space_map_data.export.groups.distributions import Members
from space_map_data.export.groups.family_pages import served_metadata
from space_map_data.export.names import (
    HELD_NAMES,
    Names,
    ObjectNames,
    central_black_hole_names,
    held_names,
)
from space_map_data.export.objects.stars import GALAXY_TYPE, PREFIX, StarObject
from space_map_data.extrasolar import placement
from space_map_data.extrasolar.galaxies.depth import DISC, HALO
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.pulsars.distance import BOUNDS, YMW16
from space_map_data.extrasolar.sources.distances import GALAXY
from space_map_data.extrasolar.sources.magellanic import SURFACE
from space_map_data.extrasolar.sources.xray_binaries import STAR
from space_map_data.extrasolar.tables import (
    BINARY_ORBIT,
    BLACK_HOLE_MASS,
    EXTENDED,
    METADATA,
    POINT_SOURCE,
    PULSAR_TIMING,
    REDSHIFT,
    SYSTEM,
    SYSTEM_TABLE,
    ULX,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

NEAREST = "nearest"
HOTTEST = "hottest"
MOST_MASSIVE = "most_massive"
LIGHTEST = "lightest"
FASTEST_SPIN = "fastest_spin"
SLOWEST_SPIN = "slowest_spin"
STRONGEST_FIELD = "strongest_field"
SHORTEST_ORBIT = "shortest_orbit"
MOST_MASSIVE_COMPACT = "most_massive_compact"
LARGEST = "largest"
BRIGHTEST_HALPHA = "brightest_halpha"

# The quantity of each record, and whether its largest value wins. Units:
# distance pc, teff K, mass and compact_mass M☉, spin s, field T, orbit d,
# size pc (the major axis), halpha W m⁻².
QUANTITIES: dict[str, tuple[str, bool]] = {
    NEAREST: ("distance", False),
    HOTTEST: ("teff", True),
    MOST_MASSIVE: ("mass", True),
    LIGHTEST: ("mass", False),
    FASTEST_SPIN: ("spin", False),
    SLOWEST_SPIN: ("spin", True),
    STRONGEST_FIELD: ("field", True),
    SHORTEST_ORBIT: ("orbit", False),
    MOST_MASSIVE_COMPACT: ("compact_mass", True),
    LARGEST: ("size", True),
    BRIGHTEST_HALPHA: ("halpha", True),
}
# The records of each page, most telling first: a client shows the first that
# fit its row of cards.
SUBTREE_RECORDS: dict[str, tuple[str, ...]] = {
    "white-dwarf": (NEAREST, HOTTEST, MOST_MASSIVE),
    "neutron-star": (NEAREST, FASTEST_SPIN, STRONGEST_FIELD, SLOWEST_SPIN),
    "black-hole": (MOST_MASSIVE, NEAREST, LIGHTEST),
    "x-ray-binary": (SHORTEST_ORBIT, MOST_MASSIVE_COMPACT),
}
NEAREST_KINDS = ("white-dwarf", "black-hole", "neutron-star")
GALAXY_RECORDS = (NEAREST, MOST_MASSIVE)
NEBULA_RECORDS = (NEAREST, LARGEST, BRIGHTEST_HALPHA)

PC_PER_MPC = 1e6
# The rows of a tree whose pages `_nearest` looks up at first, doubling at
# each look: one Metadata read per tile they fall in, and most pages have a
# member near.
NEAREST_BATCH = 256
# The candidates whose distance `_nearest` checks at a time: one Point source
# read per tile, and the nearest are almost always trusted.
TRUST_BATCH = 32
# The nodes `_by_distance` reads at most: a node is a read of about 0.2 s over
# NFS, and a page none of whose members is found within them has no nearest.
NEAREST_NODES = 2000
LOW_ACCURACY = frozenset({BOUNDS, YMW16, GALAXY, SURFACE, DISC, HALO})
GAUSS_PER_TESLA = 1e4
W_M2_PER_ERG_CM2 = 1e-3
ARCSEC_PER_RADIAN = 648000 / math.pi
ARCSEC_PER_DEG = 3600.0
MJD_ZERO = datetime(1858, 11, 17)
# The tables and the trees that the records read.
TABLES = (
    METADATA,
    POINT_SOURCE,
    BINARY_ORBIT,
    SYSTEM,
    REDSHIFT,
    PULSAR_TIMING,
    X_RAY_BINARY,
    WHITE_DWARF_FIT,
    EXTENDED,
    BLACK_HOLE_MASS,
    ULX,
)
TREE_SHAPES = (render.MW, galaxy_tree.TREE)

# Quantity: object ID: value.
Values = dict[str, dict[int, float]]
# Page: its records as (record, ID, value, the family of a compact root card).
Found = dict[str, list[tuple[str, int, float, str | None]]]


@dataclass
class KindRecords:
    """The records of each page as {record, primary_type, primary_id, name,
    value}, with `family` on the compact root, the names of their objects,
    and the discovery years of each page."""

    records: dict[str, list[dict]] = field(default_factory=dict)
    names: dict[str, dict[str, Names]] = field(default_factory=dict)
    discovery_histograms: dict[str, dict[int, int]] = field(default_factory=dict)


def served_kind_records_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The tokens of the tables and trees that the records read, None with no
    export served."""
    with served(extrasolar_dir):
        metadata = served_metadata(extrasolar_dir)
        if metadata is None:
            return None
        tables = metadata["tables"]
        return {
            "tables": {
                t.slug: tables[t.slug]["token"] for t in TABLES if t.slug in tables
            },
            "trees": {
                s.name: metadata["trees"][s.name]["token"]
                for s in TREE_SHAPES
                if s.name in metadata["trees"]
            },
            "home_galaxy": metadata.get("home_galaxy"),
        }


def best(
    values: Mapping[int, float], pages: Mapping[int, Iterable[str]], largest: bool
) -> dict[str, int]:
    """The ID of the best value on each page, from the pages of each ID. A tie
    goes to the smaller ID."""
    sign = -1 if largest else 1
    out: dict[str, int] = {}
    for id_ in sorted(values, key=lambda i: (sign * values[i], i)):
        for page in pages.get(id_, ()):
            out.setdefault(page, id_)
    return out


def page_records(
    values: Values,
    pages: Mapping[int, list[str]],
    order: tuple[str, ...],
    within: set[str] | None = None,
) -> dict[str, list[tuple[str, int]]]:
    """The (record, ID) of each page, in `order`. `within` keeps the pages of
    a subtree."""
    if within is not None:
        pages = {i: [p for p in found if p in within] for i, found in pages.items()}
    winners = {
        record: best(
            values.get(QUANTITIES[record][0], {}), pages, QUANTITIES[record][1]
        )
        for record in order
    }
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for record in order:
        for page, id_ in winners[record].items():
            out[page].append((record, id_))
    return dict(out)


def histograms(years: Mapping[int, int], pages: Mapping[int, list[str]]) -> dict:
    """How many objects of each page have each year."""
    out: dict[str, Counter] = defaultdict(Counter)
    for id_, year in years.items():
        for page in pages.get(id_, ()):
            out[page][year] += 1
    return {page: dict(sorted(counts.items())) for page, counts in out.items()}


def build_kind_records(
    reader: ExportReader,
    members: Members,
    star_objects: list[StarObject],
    names: ObjectNames,
) -> KindRecords:
    """The records and the discovery years of the compact, galaxy and nebula
    pages, with the `members` of the Metadata scan."""
    out = KindRecords()
    entries = {star.id: star for star in star_objects}
    found: Found = {}
    _compact(reader, members, found, out.discovery_histograms)
    _galaxies(reader, members, entries, found)
    _nebulae(reader, found)
    ids = sorted({id_ for cards in found.values() for _, id_, _, _ in cards})
    card_names = _names(reader, ids, entries, names)
    for slug, cards in found.items():
        out.records[slug] = []
        for record, id_, value, family in cards:
            primary_id = f"{PREFIX}{id_}"
            card = {
                "record": record,
                "primary_type": "object",
                "primary_id": primary_id,
                "name": card_names[id_].name,
                "value": float(f"{value:.4g}"),
            }
            if family:
                card["family"] = family
            out.records[slug].append(card)
            out.names.setdefault(slug, {})[primary_id] = card_names[id_]
    logger.info(
        "Kind records: %d pages with records, %d with discovery years",
        len(out.records),
        len(out.discovery_histograms),
    )
    return out


def _add(found: Found, values: Values, records: Mapping[str, list[tuple[str, int]]]):
    for page, cards in records.items():
        found.setdefault(page, []).extend(
            (record, id_, values[QUANTITIES[record][0]][id_], None)
            for record, id_ in cards
        )


class _Pages:
    """The pages of each object from its mask of `column` in `members`."""

    def __init__(
        self,
        reader: ExportReader,
        members: Members,
        column: str,
        pages_of: Callable[[list[str]], list[str]],
        estimated: bool = False,
    ) -> None:
        self.members = members
        self.column = column
        self.estimated = estimated
        self.families = [entry["slug"] for entry in reader.metadata[column]]
        self.pages_of = pages_of
        self.known: dict[int, list[str]] = {}

    def __call__(self, ids: Iterable[int]) -> dict[int, list[str]]:
        ids = set(ids)
        if wanted := sorted(ids - self.known.keys()):
            masks = self.members.masks(np.array(wanted), self.column, self.estimated)
            by_mask: dict[int, list[str]] = {}
            for id_, mask in zip(wanted, masks.tolist(), strict=True):
                if mask not in by_mask:
                    by_mask[mask] = self.pages_of(
                        [f for bit, f in enumerate(self.families) if mask >> bit & 1]
                    )
                self.known[id_] = by_mask[mask]
        return {id_: self.known[id_] for id_ in ids}


def _scan(reader: ExportReader, table, columns: list[str]) -> pa.Table | None:
    """The `columns` and the IDs of every row of a served table, None for a
    table that the export does not serve."""
    if table.slug not in reader.metadata["tables"]:
        return None
    leaves = range(len(reader.split(table.slug).level))
    with ThreadPoolExecutor(8) as pool:
        parts = list(
            pool.map(
                lambda leaf: (
                    reader.leaf(table.slug, leaf).table().select(["id", *columns])
                ),
                leaves,
            )
        )
    return pa.concat_tables(parts) if parts else None


def _numbers(table: pa.Table, name: str) -> np.ndarray:
    return table[name].to_numpy(zero_copy_only=False).astype(np.float64)


def _values(ids: np.ndarray, values: np.ndarray, keep: np.ndarray) -> dict[int, float]:
    keep = keep & np.isfinite(values)
    return dict(zip(ids[keep].tolist(), values[keep].tolist()))


def _compact(reader: ExportReader, members: Members, found: Found, years: dict) -> None:
    """The records of the compact pages, and the discovery years of the X-ray
    binaries and the ULXs."""
    values, binaries = _compact_values(reader)
    pages = _Pages(reader, members, MASK_COLUMNS[COMPACT_ROOT], star_family.star_pages)
    slug = star_family.PAGES.slug
    values["distance"].update(_nearest_white_dwarfs(reader, pages))
    on_pages = pages({id_ for value in values.values() for id_ in value})
    for kind, order in SUBTREE_RECORDS.items():
        subtree = {
            slug(f)
            for f in TREES[COMPACT_ROOT]
            if slug(kind) in star_family.PAGES.pages_of([f])
        }
        _add(found, values, page_records(values, on_pages, order, subtree))
    for kind in NEAREST_KINDS:
        for record, id_, value, _ in found.get(slug(kind), []):
            if record == NEAREST:
                found.setdefault(slug(COMPACT_ROOT), []).append(
                    (record, id_, value, kind)
                )
    # The root page counts every compact object, so its timeline would read
    # as theirs.
    everyone = _Pages(
        reader,
        members,
        MASK_COLUMNS[COMPACT_ROOT],
        lambda families: [
            page
            for page in star_family.star_pages(families)
            if page != slug(COMPACT_ROOT)
        ],
        estimated=True,
    )
    found_years: dict[int, int] = {}
    if binaries is not None:
        known = binaries.filter(pc.is_valid(binaries["discovery_year"]))
        found_years |= dict(
            zip(known["id"].to_pylist(), known["discovery_year"].to_pylist())
        )
    ulxs = _scan(reader, ULX, ["first_detection"])
    if ulxs is not None:
        known = ulxs.filter(pc.is_valid(ulxs["first_detection"]))
        found_years |= {
            id_: (MJD_ZERO + timedelta(days=mjd)).year
            for id_, mjd in zip(
                known["id"].to_pylist(), known["first_detection"].to_pylist()
            )
        }
    years.update(histograms(found_years, everyone(found_years)))


def _compact_values(
    reader: ExportReader,
) -> tuple[Values, pa.Table | None]:
    """The values of the compact objects of each pool but the tree, and the
    X-ray binary rows."""
    values: Values = defaultdict(dict)
    fits = _scan(
        reader,
        WHITE_DWARF_FIT,
        ["teff_h", "teff_he", "mass_h", "mass_he", "spectral_class", "class_basis"],
    )
    if fits is not None:
        for quantity, found in _white_dwarf_fits(fits).items():
            values[quantity].update(found)
    timing = _scan(
        reader, PULSAR_TIMING, ["period", "b_surface", *placement.TIMING_COLUMNS[1:]]
    )
    if timing is not None:
        ids, period = timing["id"].to_numpy(), _numbers(timing, "period")
        tesla = _numbers(timing, "b_surface") / GAUSS_PER_TESLA
        values["spin"].update(_values(ids, period, period > 0))
        values["field"].update(_values(ids, tesla, tesla > 0))
        values["distance"].update(_pulsar_distances(reader, timing))
    for quantity, found in _held_compact(reader).items():
        values[quantity].update(found)
    holes = _scan(
        reader, BLACK_HOLE_MASS, ["mass", "adopted_distance", "adopted_method"]
    )
    if holes is not None:
        mass = _numbers(holes, "mass")
        values["mass"].update(_values(holes["id"].to_numpy(), mass, mass > 0))
        values["distance"].update(_adopted(holes))
    binaries = _scan(
        reader,
        X_RAY_BINARY,
        [
            "orbital_period",
            "orbital_period_assumed",
            "compact_mass",
            "compact_type",
            "discovery_year",
        ],
    )
    if binaries is not None:
        ids = binaries["id"].to_numpy()
        assumed = binaries["orbital_period_assumed"].fill_null(False)
        orbit = _numbers(binaries, "orbital_period")
        mass = _numbers(binaries, "compact_mass")
        modelled = assumed.to_numpy(zero_copy_only=False)
        values["orbit"].update(_values(ids, orbit, ~modelled & (orbit > 0)))
        # A paper found the compact object of a STAR binary to be a star.
        compact = pc.not_equal(binaries["compact_type"], STAR).fill_null(True)
        compact = compact.to_numpy(zero_copy_only=False)
        values["compact_mass"].update(_values(ids, mass, compact & (mass > 0)))
    return values, binaries


def atmosphere(spectral_class: str | None) -> str:
    """The fit that the object page shows first: helium for a class of main
    letter B, O, C, Q or Z, else hydrogen."""
    found = re.search(r"D([A-Z])", spectral_class or "")
    return "he" if found and found[1] in "BOCQZ" else "h"


def _white_dwarf_fits(fits: pa.Table) -> Values:
    """Teff and mass of each white dwarf of a spectral class, from its fit."""
    fits = fits.filter(pc.equal(fits["class_basis"], CONFIRMED))
    helium = np.array(
        [atmosphere(c) == "he" for c in fits["spectral_class"].to_pylist()]
    )
    ids = fits["id"].to_numpy()
    out: Values = {}
    for quantity in ("teff", "mass"):
        value = np.where(
            helium, _numbers(fits, f"{quantity}_he"), _numbers(fits, f"{quantity}_h")
        )
        out[quantity] = _values(ids, value, value > 0)
    return out


def _adopted(table: pa.Table) -> dict[int, float]:
    """The adopted distance of each row, in pc, but one of low accuracy."""
    distance = _numbers(table, "adopted_distance")
    methods = table["adopted_method"].to_pylist()
    good = np.array([method not in LOW_ACCURACY for method in methods], bool)
    return _values(table["id"].to_numpy(), distance, good & (distance > 0))


def _pulsar_distances(reader: ExportReader, timing: pa.Table) -> dict[int, float]:
    """The distance in pc that places each pulsar, but one of low accuracy. A
    pulsar with a Point source row is placed as `_placed` places the row, with
    its timing distance, if it has one, as the distance group."""
    ids = timing["id"].to_numpy()
    point = table_of(ids) == POINT_SOURCE.number
    alone = timing.filter(pa.array(~point))
    methods = np.array(
        [m not in LOW_ACCURACY for m in alone["distance_method"].to_pylist()], bool
    )
    out = _values(alone["id"].to_numpy(), _numbers(alone, "distance"), methods)
    groups = timing.select(list(placement.TIMING_COLUMNS))
    out.update(_placed(reader, ids[point].tolist(), groups))
    return out


def _placed(
    reader: ExportReader, ids: list[int], groups: pa.Table | None = None
) -> dict[int, float]:
    """The distance in pc where `extrasolar.placement` places each Point
    source row of `ids`, with the distance group of `groups` on a row with
    none, but one from a suspect parallax or a distance group of low
    accuracy."""
    points = _rows(reader, POINT_SOURCE, ids, placement.COLUMNS)
    if not points.num_rows:
        return {}
    orbits = _rows(
        reader,
        BINARY_ORBIT,
        points["id"].to_pylist(),
        placement.ORBIT_PARALLAX_COLUMNS[1:],
    )
    table = placement.with_orbit_parallax(points, orbits)
    table = placement.with_distance_group(table, groups)
    where = placement.placement(table)
    distance, _ = placement.star_distance(table, where)
    methods = np.array(
        [m in LOW_ACCURACY for m in table["distance_method"].to_pylist()], bool
    )
    good = ~where.by_suspect & ~(where.by_group & methods)
    return _values(table["id"].to_numpy(), distance, good & (distance > 0))


def _star_distances(reader: ExportReader, ids: list[int]) -> dict[int, float]:
    """The distance in pc of each star of `ids` but one of low accuracy: a
    Point source row's as `_placed` gives it, a held star's System
    `distance`."""
    held = [id_ for id_ in ids if table_of(id_) == SYSTEM_TABLE]
    rows = reader.rows(SYSTEM.slug, held, ["distance", "distance_method"])
    points = [id_ for id_ in ids if table_of(id_) == POINT_SOURCE.number]
    return _placed(reader, points) | {
        id_: row["distance"]
        for id_, row in rows.items()
        if row["distance"] and row["distance_method"] not in LOW_ACCURACY
    }


def _nearest_white_dwarfs(reader: ExportReader, pages: _Pages) -> dict[int, float]:
    """The distance in pc of the nearest member of each white-dwarf page. A
    family whose list of brightest members (FAMILIES_FILE) holds every
    published member takes it from that list; the walk out through `mw`
    finds the others, over the published compact objects: a white dwarf
    with no White-dwarf fit row is a member too."""
    slug = star_family.PAGES.slug
    listed = json.loads(families_file(reader.root).read_text())["brightest"]
    families = [
        entry
        for entry in reader.metadata[MASK_COLUMNS[COMPACT_ROOT]]
        if entry["published"]
        and slug("white-dwarf") in star_family.PAGES.pages_of([entry["slug"]])
    ]
    whole = [
        entry["slug"]
        for entry in families
        if len(listed.get(entry["slug"], [])) == entry["published"]
    ]
    out = _star_distances(
        reader, [star["id"] for family in whole for star in listed[family]]
    )
    walked = {slug(entry["slug"]) for entry in families if entry["slug"] not in whole}
    return out | _nearest(
        reader,
        render.MW,
        lambda ids: pages.members.masks(ids, pages.column, estimated=False) != 0,
        pages,
        walked,
        partial(_star_distances, reader),
    )


def _rows(reader: ExportReader, table, ids: list[int], columns) -> pa.Table:
    """The `columns` of the rows of `ids` of a served table, as a table of its
    schema's types, with the IDs."""
    names = ["id", *(c for c in columns if c != "id")]
    schema = pa.schema([table.schema.field(name) for name in names])
    rows = reader.rows(table.slug, ids, names[1:]) if ids else {}
    return pa.Table.from_pylist(
        [{"id": id_, **row} for id_, row in rows.items()], schema=schema
    )


def _held_compact(reader: ExportReader) -> Values:
    """Mass and distance of each held star of System with a `class_basis`,
    the black holes of binary orbits and of X-ray binaries, but a distance of
    low accuracy and a mass that a rule fills (`assumed`), as the middle of
    an X-ray binary's mass range."""

    def held(leaf: int) -> pa.Table | None:
        tile = reader.leaf(SYSTEM.slug, leaf).table()
        stars = tile["star"]
        flat = pc.list_flatten(stars)
        keep = pc.is_valid(pc.struct_field(flat, "class_basis"))
        if not pc.any(keep).as_py():
            return None
        at = pc.filter(pc.list_parent_indices(stars), keep)
        assumed = pc.filter(pc.struct_field(flat, "assumed"), keep).to_pylist()
        return pa.table(
            {
                "id": pc.take(tile["id"], at),
                "mass": pc.filter(pc.struct_field(flat, "mass"), keep),
                "mass_filled": [bool(a) and "mass" in a for a in assumed],
                "distance": pc.take(tile["distance"], at),
                "method": pc.take(tile["distance_method"], at),
            }
        )

    with ThreadPoolExecutor(8) as pool:
        parts = [
            part
            for part in pool.map(held, range(len(reader.split(SYSTEM.slug).level)))
            if part is not None
        ]
    if not parts:
        return {}
    table = pa.concat_tables(parts)
    ids = table["id"].to_numpy()
    mass, distance = _numbers(table, "mass"), _numbers(table, "distance")
    good = np.array([m not in LOW_ACCURACY for m in table["method"].to_pylist()], bool)
    filled = table["mass_filled"].to_numpy(zero_copy_only=False)
    return {
        "mass": _values(ids, mass, ~filled & (mass > 0)),
        "distance": _values(ids, distance, good & (distance > 0)),
    }


def _by_distance(
    reader: ExportReader, tree: TreeShape, keep: Callable[[np.ndarray], np.ndarray]
) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """The IDs of the rows of a render tree that `keep` takes and their
    distances from the barycentre in the tree's unit, nearest first, in
    batches of NEAREST_BATCH rows or more, twice as many each time, but the
    last. Nodes are read in the order of their boxes' distance, so the walk
    reads no further than the farthest row taken, and NEAREST_NODES at most:
    the rows it has read that a node left unread could undercut are dropped."""
    shape = reader.metadata["trees"][tree.name]
    nodes = [(_box_distance(np.array(shape["centre"]), shape["half_size"]), "r")]
    ids, distances = np.zeros(0, np.int64), np.zeros(0)
    ready_ids: list[np.ndarray] = []
    ready_distances: list[np.ndarray] = []
    batch_size = NEAREST_BATCH
    for _ in range(NEAREST_NODES):
        if not nodes:
            break
        _, name = heapq.heappop(nodes)
        node = reader.node(name, tree)
        info = NodeInfo.of(node)
        origin = np.array(render.offsets_origin(tree, info.centre, info.half))
        place = np.stack([node.numpy(axis) for axis in "xyz"], axis=1) + origin
        found = reader.node_ids(name, tree)
        kept = keep(found)
        ids = np.concatenate([ids, found[kept]])
        distances = np.concatenate([distances, np.linalg.norm(place[kept], axis=1)])
        centre, quarter = np.array(info.centre), info.half / 2
        for octant in range(8):
            if info.child_mask >> octant & 1:
                sides = np.array([1 if octant >> axis & 1 else -1 for axis in range(3)])
                child = centre + sides * quarter
                heapq.heappush(
                    nodes, (_box_distance(child, quarter), name + str(octant))
                )
        # No row of a node still to read is nearer than its box.
        done = distances <= (nodes[0][0] if nodes else np.inf)
        ready_ids.append(ids[done])
        ready_distances.append(distances[done])
        ids, distances = ids[~done], distances[~done]
        if sum(map(len, ready_ids)) >= batch_size or not nodes:
            batch, at = np.concatenate(ready_ids), np.concatenate(ready_distances)
            order = np.argsort(at, kind="stable")
            yield batch[order], at[order]
            ready_ids, ready_distances = [], []
            batch_size *= 2
    if ready_ids:
        batch, at = np.concatenate(ready_ids), np.concatenate(ready_distances)
        order = np.argsort(at, kind="stable")
        yield batch[order], at[order]


def _box_distance(centre: np.ndarray, half: float) -> float:
    """The distance from the barycentre to the nearest point of a box."""
    return float(np.linalg.norm(np.maximum(np.abs(centre) - half, 0.0)))


def _nearest(
    reader: ExportReader,
    tree: TreeShape,
    keep: Callable[[np.ndarray], np.ndarray],
    pages: _Pages,
    targets: set[str],
    trusted: Callable[[list[int]], Container[int]] | None = None,
) -> dict[int, float]:
    """The distance in pc of the nearest row of `tree` on each page of
    `targets`, over the rows that `keep` takes and whose distance `trusted`
    holds (all with none given)."""
    scale = PC_PER_MPC if tree is galaxy_tree.TREE else 1.0
    out: dict[int, float] = {}
    left = set(targets)
    for ids, distances in _by_distance(reader, tree, keep):
        if not left:
            return out
        found = pages(ids.tolist())
        rows = [
            (id_, distance)
            for id_, distance in zip(ids.tolist(), distances.tolist())
            if left.intersection(found[id_])
        ]
        for start in range(0, len(rows), TRUST_BATCH):
            if not left:
                break
            wanted = [
                row
                for row in rows[start : start + TRUST_BATCH]
                if left.intersection(found[row[0]])
            ]
            good = trusted([id_ for id_, _ in wanted]) if trusted else None
            for id_, distance in wanted:
                if (good is None or id_ in good) and (
                    hit := left.intersection(found[id_])
                ):
                    out[id_] = distance * scale
                    left -= hit
    if left:
        logger.info("Kind records: no nearest in %s for %s", tree.name, sorted(left))
    return out


def _galaxies(
    reader: ExportReader,
    members: Members,
    entries: Mapping[int, StarObject],
    found: Found,
) -> None:
    if galaxy_tree.TREE.name not in reader.metadata["trees"]:
        return
    home = reader.metadata.get("home_galaxy")
    pages = _Pages(reader, members, "galaxy_families", galaxy_family.galaxy_pages)
    targets = galaxy_family.PAGES.pages_of(
        entry["slug"]
        for entry in reader.metadata["galaxy_families"]
        if entry["page"] and entry["published"]
    )
    # `gx` also holds the star clusters of other galaxies.
    distance = _nearest(
        reader,
        galaxy_tree.TREE,
        lambda ids: (table_of(ids) == REDSHIFT.number) & (ids != home),
        pages,
        set(targets),
    )
    named = [
        id_
        for id_, entry in entries.items()
        if entry.object_type == GALAXY_TYPE and id_ != home
    ]
    masses = reader.rows(REDSHIFT.slug, named, ["stellar_mass"])
    values: Values = {
        "distance": distance,
        "mass": {
            id_: row["stellar_mass"]
            for id_, row in masses.items()
            if row["stellar_mass"] and row["stellar_mass"] > 0
        },
    }
    on_pages = pages({id_ for value in values.values() for id_ in value})
    _add(found, values, page_records(values, on_pages, GALAXY_RECORDS))


def _nebulae(reader: ExportReader, found: Found) -> None:
    mask = nebula_family.FAMILY_MASKS.name
    if "nebula_families" not in reader.metadata:
        return
    rows = _scan(
        reader,
        EXTENDED,
        [
            mask,
            "major_axis",
            "radius",
            "area",
            "adopted_distance",
            "adopted_low_accuracy",
            "log_halpha_flux",
            "halpha_confused",
        ],
    )
    if rows is None:
        return
    listed = nebula_family.listed_nebula_families(reader.metadata, reader.root)
    ids = rows["id"].to_numpy()
    distance = _numbers(rows, "adopted_distance")
    good = ~rows["adopted_low_accuracy"].fill_null(False).to_numpy(zero_copy_only=False)
    good &= distance > 0
    flux = _numbers(rows, "log_halpha_flux")
    clean = ~rows["halpha_confused"].fill_null(False).to_numpy(zero_copy_only=False)
    values: Values = {
        "distance": _values(ids, distance, good),
        "size": _values(ids, angular_size(rows) / ARCSEC_PER_RADIAN * distance, good),
        "halpha": _values(ids, 10**flux * W_M2_PER_ERG_CM2, clean),
    }
    members = {
        id_: nebula_family.nebula_pages(bits or 0, listed)
        for id_, bits in zip(ids.tolist(), rows[mask].to_pylist())
        if bits
    }
    _add(found, values, page_records(values, members, NEBULA_RECORDS))


def angular_size(rows: pa.Table) -> np.ndarray:
    """The major axis of each nebula on the sky in arcsec, as its page takes
    it: the major axis, else twice the radius, else the diameter of a disc of
    its area. NaN with none."""
    major = _numbers(rows, "major_axis")
    radius = _numbers(rows, "radius")
    disc = 2 * np.sqrt(_numbers(rows, "area") / np.pi) * ARCSEC_PER_DEG
    return np.where(
        np.isfinite(major), major, np.where(np.isfinite(radius), 2 * radius, disc)
    )


def _names(
    reader: ExportReader,
    ids: list[int],
    entries: Mapping[int, StarObject],
    names: ObjectNames,
) -> dict[int, Names]:
    """The names of each object of `ids`: those of its entry, else its
    Metadata name, else, for a held compact object, its class in its system,
    and for a central black hole its galaxy's."""
    out = {id_: names.star(entries[id_]) for id_ in ids if id_ in entries}
    rows = reader.rows(
        METADATA.slug,
        [i for i in ids if i not in out],
        ["name", "class", "system", "parent"],
    )
    central = {
        id_
        for id_, row in rows.items()
        if table_of(id_) == BLACK_HOLE_MASS.number and row["parent"]
    }
    hosts = {
        id_: row["parent"] if id_ in central else row["system"]
        for id_, row in rows.items()
        if row["name"] is None
        and (id_ in central or (row["class"] in HELD_NAMES and row["system"]))
    }
    host_names = (
        _names(reader, sorted(set(hosts.values())), entries, names) if hosts else {}
    )
    for id_ in ids:
        if id_ in out:
            continue
        row = rows.get(id_, {})
        host = host_names.get(hosts.get(id_))
        if row.get("name"):
            out[id_] = Names(row["name"])
        elif host is not None and id_ in central:
            out[id_] = central_black_hole_names(host)
        elif host is not None:
            out[id_] = held_names(row["class"], host)
        else:
            out[id_] = Names(str(id_))
    return out
