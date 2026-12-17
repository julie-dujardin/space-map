"""Value distributions of the extrasolar kind pages.

A chart counts every member of a page that has the value, also the members
that the page does not list. The export bins the values, so the page needs no
member list. A numeric chart counts the values in bins of a fixed grid: on a
log axis a number of bins to a decade, else bins of one width. Each page cuts
the grid to the bins between its smallest and its largest value, so the pages
of one tree share their bin edges. A categorical chart counts each label.

CHARTS says which charts each tree of pages gets: a chart goes on the page
`under` and on each page below it. A source reads the rows of a served table
and says which pages each row is on: the members of a page are those that its
member count counts. For the compact-object and the galaxy pages, those are
the Metadata rows with the page's bit in the published or the estimated mask,
which the kind pages' scan of the Metadata tiles finds (`Members`). A page gets a chart
with MIN_VALUES values or more, and a categorical chart with two labels or
more.
"""

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from astropy import units as u

from space_map_data.constants.categories import (
    GALAXIES_SLUG,
    NEBULAE_SLUG,
    PLANETS_SLUG,
    STAR_SYSTEMS_SLUG,
)
from space_map_data.constants.stars.families import COMPACT_ROOT, MASK_COLUMNS
from space_map_data.export.extrasolar.container import Container
from space_map_data.export.extrasolar.nebulae import FAMILY_MASKS, semi_axes
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import (
    galaxy_family,
    nebula_family,
    planet_family,
    star_family,
)
from space_map_data.export.groups.family_pages import FamilyPages, served_metadata
from space_map_data.extrasolar.exoplanets.iau import PLANET
from space_map_data.extrasolar.galaxies.kinds import FIELDS as GALAXY_MASKS
from space_map_data.extrasolar.tables import (
    BLACK_HOLE_MASS,
    EXTENDED,
    METADATA,
    REDSHIFT,
    SYSTEM,
    ULX,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)
from space_map_data.utils.arrays import find_sorted, floats
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

# Fewer values make a chart of noise.
MIN_VALUES = 20
# Significant digits of a bin edge.
EDGE_DIGITS = 4
LIGHT_YEARS_PER_PC = (1 * u.pc).to(u.lyr).value
WATTS_PER_ERG_S = (1 * u.erg / u.s).to(u.W).value


@dataclass(frozen=True)
class Measure:
    """What a chart counts. A numeric measure has a unit and its bins:
    `per_decade` bins to a decade on a log axis, else bins `width` wide. A
    categorical measure has neither; its `labels` give the order of its bars,
    else the bars go most first and "other" last."""

    key: str
    unit: str | None = None
    per_decade: int | None = None
    width: float | None = None
    labels: tuple[str, ...] | None = None

    @property
    def numeric(self) -> bool:
        return self.unit is not None

    def bins(self, values: np.ndarray) -> np.ndarray:
        """The bin of each value: bin k holds the values from edge k to edge
        k + 1."""
        if self.per_decade is not None:
            place = np.log10(values) * self.per_decade
        else:
            assert self.width is not None
            place = values / self.width
        # Rounded first, so a value on an edge is in the bin that starts there:
        # float32 0.7 / 0.05 is 13.9999997.
        return np.floor(np.round(place, 6)).astype(np.int64)

    def edge(self, k: int) -> float:
        if self.per_decade is not None:
            value = 10 ** (k / self.per_decade)
        else:
            assert self.width is not None
            value = k * self.width
        return float(f"{value:.{EDGE_DIGITS}g}")


# The members


@dataclass(frozen=True)
class Tree:
    """A family mask of the Metadata rows: the published `column`, with
    "_estimated" the estimated one, and the page of each bit, None for a
    family with no page."""

    column: str
    pages: tuple[str | None, ...]

    @property
    def estimated(self) -> str:
        return f"{self.column}_estimated"


COMPACT_MASK = MASK_COLUMNS[COMPACT_ROOT]
GALAXY_MASK = GALAXY_MASKS[0].name
assert GALAXY_MASKS[1].name == f"{GALAXY_MASK}_estimated"


def _trees(reader: ExportReader) -> tuple[Tree, ...]:
    """The compact-object and the galaxy masks of the served export, with the
    pages that count their bits."""
    metadata = reader.metadata
    galaxies = galaxy_family.listed_galaxy_families(metadata, reader.root)
    return (
        Tree(
            COMPACT_MASK,
            tuple(star_family.PAGES.slug(e["slug"]) for e in metadata[COMPACT_MASK]),
        ),
        Tree(
            GALAXY_MASK,
            tuple(
                galaxy_family.PAGES.slug(e["slug"]) if e["page"] else None
                for e in galaxies
            ),
        ),
    )


class Members:
    """The Metadata rows with a family of the compact-object or the galaxy
    tree, and their published and estimated masks, one column per tree. A
    `kind_pages.MetadataConsumer`: the rows are there once the scan ends."""

    def __init__(self, reader: ExportReader) -> None:
        self.trees = _trees(reader)
        self.ids = np.zeros(0, np.int64)
        self.published = np.zeros((0, len(self.trees)), np.uint64)
        self.estimated = np.zeros((0, len(self.trees)), np.uint64)
        self._parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []

    def add(self, ids: np.ndarray, tile: Container) -> None:
        def masks(name: str) -> np.ndarray:
            return tile.column(name).fill_null(0).to_numpy().astype(np.uint64)

        published = np.stack([masks(t.column) for t in self.trees], axis=1)
        estimated = np.stack([masks(t.estimated) for t in self.trees], axis=1)
        kept = (published | estimated).any(axis=1)
        if kept.any():
            self._parts.append((ids[kept], published[kept], estimated[kept]))

    def finish(self) -> None:
        if not self._parts:
            return
        ids, published, estimated = (np.concatenate(p) for p in zip(*self._parts))
        order = np.argsort(ids, kind="stable")
        self.ids, self.published, self.estimated = (
            ids[order],
            published[order],
            estimated[order],
        )
        self._parts = []
        logger.info("Kind pages: %d compact or galaxy family members", self.ids.size)

    def masks(self, ids: np.ndarray, column: str, estimated: bool) -> np.ndarray:
        """The mask of the tree of `column` of each of `ids`: the published
        one, or with `estimated` the published or the estimated one. 0 for
        an ID that is no member."""
        n = next(n for n, tree in enumerate(self.trees) if tree.column == column)
        at = find_sorted(self.ids, np.asarray(ids, np.int64))
        found = at >= 0
        out = np.zeros(at.size, np.uint64)
        out[found] = self.published[at[found], n]
        if estimated:
            out[found] |= self.estimated[at[found], n]
        return out

    def pages(self, ids: np.ndarray, column: str) -> dict[str, np.ndarray]:
        """Whether each of `ids` is on each page of the tree of `column`, as
        its count counts it, for the pages with one of them."""
        masks = self.masks(ids, column, estimated=True)
        tree = next(tree for tree in self.trees if tree.column == column)
        out = {}
        for bit, page in enumerate(tree.pages):
            on = (masks >> np.uint64(bit) & np.uint64(1)).astype(bool)
            if page is not None and on.any():
                out[page] = on
        return out


Batches = Iterator[tuple[pa.Table, dict[str, np.ndarray]]]


@dataclass(frozen=True, eq=False)
class Source:
    """The rows of a served `table` in batches, each with the pages that each
    row is on. The planets have no table: their files are a section of their
    own."""

    name: str
    table: str | None
    batches: Callable[[ExportReader, Members], Batches]


@dataclass(frozen=True)
class Chart:
    """A measure of the rows of a source on the page `under` and the pages
    below it in `tree`, None for `under` alone. `value` gives each row's
    value: a float, NaN for none, or a label, None for none."""

    measure: Measure
    source: Source
    value: Callable[[pa.Table], np.ndarray]
    under: str
    tree: FamilyPages | None = None

    def on(self, page: str) -> bool:
        if page == self.under:
            return True
        tree = self.tree
        if tree is None or page == tree.root:
            return False
        return self.under in tree.pages_of([page.removeprefix(tree.prefix)])


# The sources


def _compact(slug: str) -> Callable[[ExportReader, Members], Batches]:
    """The tiles of a compact-object table, each row on the pages of its
    object's families."""

    def batches(reader: ExportReader, members: Members) -> Batches:
        for tile in reader.tiles(slug):
            rows = tile.table()
            yield rows, members.pages(tile.numpy("id"), COMPACT_MASK)

    return batches


def _systems(reader: ExportReader, members: Members) -> Batches:
    """The System tiles: a root on the Star systems page, a held star on the
    pages of its families."""
    for tile in reader.tiles(SYSTEM.slug):
        rows = pa.table(
            {name: tile.column(name) for name in ("depth", "stars", "star")}
        )
        pages = members.pages(tile.numpy("id"), COMPACT_MASK)
        pages[STAR_SYSTEMS_SLUG] = tile.numpy("depth") == 0
        yield rows, pages


def _galaxies(reader: ExportReader, members: Members) -> Batches:
    """The Redshift tiles: every row on the Galaxies page."""
    for tile in reader.tiles(REDSHIFT.slug):
        rows = pa.table({"light_travel_time": tile.column("light_travel_time")})
        pages = members.pages(tile.numpy("id"), GALAXY_MASK)
        pages[GALAXIES_SLUG] = np.ones(rows.num_rows, bool)
        yield rows, pages


def _nebulae(reader: ExportReader, _members: Members) -> Batches:
    """The Extended tiles, on the pages of their `nebula_families`, which the
    nebula pages count. A part of a nebula is on no page. An export from
    before the nebula families puts every nebula on the Nebulae page alone."""
    rows = pa.concat_tables(tile.table() for tile in reader.tiles(EXTENDED.slug))
    parts = pc.list_flatten(rows["parts"]).drop_null()
    whole = ~pc.is_in(rows["id"], parts).to_numpy(zero_copy_only=False)
    out = {NEBULAE_SLUG: whole}
    if FAMILY_MASKS.name in rows.column_names:
        masks = rows[FAMILY_MASKS.name].fill_null(0).to_numpy()
        for bit, entry in enumerate(reader.metadata["nebula_families"]):
            slug = nebula_family.PAGES.slug(entry["slug"])
            out[slug] = (masks >> np.uint64(bit) & np.uint64(1)).astype(bool)
    yield rows, out


def _planets(reader: ExportReader, _members: Members) -> Batches:
    """The served planets of the IAU class planet, on the pages of their
    published and estimated families, as the page counts them."""
    if "planets" not in reader.metadata:
        return
    keys = sorted({host["system"] for host in reader.planet_hosts().values()})
    methods: list[str | None] = []
    pages: dict[str, list[int]] = defaultdict(list)
    for key in keys:
        for planet in reader.system(key)["planets"]:
            if planet["class"] != PLANET:
                continue
            for slug in planet_family.PAGES.pages_of(
                (*planet["families"], *planet["families_estimated"])
            ):
                pages[slug].append(len(methods))
            methods.append(planet["values"].get("discovery_method"))
    out = {}
    for slug, at in pages.items():
        out[slug] = np.zeros(len(methods), bool)
        out[slug][at] = True
    yield pa.table({"discovery_method": pa.array(methods, pa.string())}), out


WHITE_DWARFS = Source(
    "white dwarfs", WHITE_DWARF_FIT.slug, _compact(WHITE_DWARF_FIT.slug)
)
X_RAY_BINARIES = Source(
    "X-ray binaries", X_RAY_BINARY.slug, _compact(X_RAY_BINARY.slug)
)
CENTRAL_BLACK_HOLES = Source(
    "central black holes", BLACK_HOLE_MASS.slug, _compact(BLACK_HOLE_MASS.slug)
)
ULXS = Source("ULXs", ULX.slug, _compact(ULX.slug))
SYSTEMS = Source("star systems", SYSTEM.slug, _systems)
GALAXIES = Source("galaxies", REDSHIFT.slug, _galaxies)
NEBULAE = Source("nebulae", EXTENDED.slug, _nebulae)
PLANETS = Source("planets", None, _planets)


# The values


def _labels(rows: pa.Table, name: str, mapping: Mapping[Any, str]) -> np.ndarray:
    """The label that `mapping` gives each value of the column `name`."""
    return np.array([mapping.get(v) for v in rows[name].to_pylist()], object)


# The main letter of a white-dwarf class is the one after the D ("DAB", "hotDQ").
_MAIN_LETTER = re.compile(r"D([A-Z])")
# The atmosphere of each main letter: helium for these, else hydrogen, as the
# pages show it.
HELIUM_LETTERS = frozenset("BOCQZ")
WHITE_DWARF_CLASSES = ("DA", "DB", "DC", "DO", "DQ", "DZ")
OTHER = "other"


def _main_letter(cls: str | None) -> str | None:
    found = _MAIN_LETTER.search(cls) if cls else None
    return found[1] if found else None


def white_dwarf_mass(rows: pa.Table) -> np.ndarray:
    """The mass of the fit with the atmosphere of the spectral class, else
    of the hydrogen fit, which most white dwarfs have."""
    helium = np.array(
        [_main_letter(c) in HELIUM_LETTERS for c in rows["spectral_class"].to_pylist()]
    )
    return np.where(helium, floats(rows, "mass_he"), floats(rows, "mass_h"))


def white_dwarf_class(classes: pa.Array | pa.ChunkedArray) -> np.ndarray:
    """The main spectral class of each of `classes`: DA, DB and the others of
    WHITE_DWARF_CLASSES, else OTHER, None with no class."""
    out = []
    for cls in classes.to_pylist():
        main = f"D{letter}" if (letter := _main_letter(cls)) else None
        out.append(main if main in WHITE_DWARF_CLASSES else (OTHER if cls else None))
    return np.array(out, object)


def _held(rows: pa.Table, name: str) -> pa.Array:
    """A value of the held star of each System row, null for a node. A tile
    holds the star as a list of one."""
    return pc.struct_field(pc.list_element(rows["star"].combine_chunks(), 0), name)


def held_mass(rows: pa.Table) -> np.ndarray:
    """The mass of each held star, NaN for a node and where a rule fills it:
    the middle of the mass range of an X-ray binary's compact object."""
    mass = _held(rows, "mass").cast(pa.float64()).fill_null(np.nan).to_numpy()
    assumed = _held(rows, "assumed")
    named = pc.equal(pc.list_flatten(assumed), "mass").to_numpy(zero_copy_only=False)
    filled = np.zeros(mass.size, bool)
    filled[pc.list_parent_indices(assumed).to_numpy()[named]] = True
    return np.where(filled, np.nan, mass)


def central_black_hole_mass(rows: pa.Table) -> np.ndarray:
    """The mass at the host's distance, else the paper's mass."""
    mass = floats(rows, "mass")
    return np.where(np.isfinite(mass), mass, floats(rows, "paper_mass"))


def ulx_peak_luminosity(rows: pa.Table) -> np.ndarray:
    """The largest peak luminosity of the three catalogues, in W."""
    peaks = [floats(rows, f"peak_luminosity_{c}") for c in ("csc2", "4xmm", "2sxps")]
    return np.fmax.reduce(peaks) * WATTS_PER_ERG_S


def nebula_size(rows: pa.Table) -> np.ndarray:
    """The major axis at the adopted distance, in light years."""
    major, _ = semi_axes(rows)
    return 2 * major * floats(rows, "adopted_distance") * LIGHT_YEARS_PER_PC


# The compact object of an X-ray binary. A catalogue's "compact object" is
# one of unknown kind. A binary whose newest paper finds a star in its place
# ("star") has no compact object, so it counts in no bar.
COMPACT_LABELS = {
    "black hole": "black-hole",
    "neutron star": "neutron-star",
    "compact object": "unknown",
}
# Most catalogues do not say whether a binary is transient: those count in no bar.
VARIABILITY_LABELS = {"transient": "transient", "persistent": "persistent"}
OPACITY_LABELS = {n: str(n) for n in range(1, 7)}
# Stars per system: 5 or more share a bar.
SYSTEM_SIZES = ("2", "3", "4", "5+")


def star_system_size(rows: pa.Table) -> np.ndarray:
    stars = rows["stars"].to_numpy()
    return np.where(stars >= 5, "5+", stars.astype(str)).astype(object)


def discovery_method(rows: pa.Table) -> np.ndarray:
    # One catalogue writes "disk kinematics", another "Disk Kinematics".
    return np.array(
        [m.lower() if m else None for m in rows["discovery_method"].to_pylist()], object
    )


SOLAR_MASS = "solar_mass"
WHITE_DWARF = star_family.PAGES.slug("white-dwarf")
BLACK_HOLE = star_family.PAGES.slug("black-hole")
X_RAY_BINARY_PAGE = star_family.PAGES.slug("x-ray-binary")
WHITE_DWARF_MASS = Measure("white_dwarf_mass", SOLAR_MASS, width=0.05)
WHITE_DWARF_CLASS = Measure("white_dwarf_class")
BLACK_HOLE_MASS_MEASURE = Measure("black_hole_mass", SOLAR_MASS, per_decade=4)
COMPACT_PAGES = star_family.PAGES

# A held star of a page has the values of its System row, the others those of
# their table. The masses of the held white dwarfs are left out: most are
# ATNF's companion masses from the mass function, or MSC's estimates.
CHARTS: tuple[Chart, ...] = (
    Chart(WHITE_DWARF_MASS, WHITE_DWARFS, white_dwarf_mass, WHITE_DWARF, COMPACT_PAGES),
    Chart(
        WHITE_DWARF_CLASS,
        WHITE_DWARFS,
        lambda rows: white_dwarf_class(rows["spectral_class"]),
        WHITE_DWARF,
        COMPACT_PAGES,
    ),
    Chart(
        WHITE_DWARF_CLASS,
        SYSTEMS,
        lambda rows: white_dwarf_class(_held(rows, "spectral_type")),
        WHITE_DWARF,
        COMPACT_PAGES,
    ),
    # One axis for the stellar and the supermassive holes, so the gap shows.
    Chart(BLACK_HOLE_MASS_MEASURE, SYSTEMS, held_mass, BLACK_HOLE, COMPACT_PAGES),
    Chart(
        BLACK_HOLE_MASS_MEASURE,
        CENTRAL_BLACK_HOLES,
        central_black_hole_mass,
        BLACK_HOLE,
        COMPACT_PAGES,
    ),
    Chart(
        Measure("x_ray_binary_compact_object", labels=tuple(COMPACT_LABELS.values())),
        X_RAY_BINARIES,
        lambda rows: _labels(rows, "compact_type", COMPACT_LABELS),
        X_RAY_BINARY_PAGE,
        COMPACT_PAGES,
    ),
    Chart(
        Measure("x_ray_binary_variability", labels=tuple(VARIABILITY_LABELS.values())),
        X_RAY_BINARIES,
        lambda rows: _labels(rows, "variability", VARIABILITY_LABELS),
        X_RAY_BINARY_PAGE,
        COMPACT_PAGES,
    ),
    Chart(
        Measure("ulx_peak_luminosity", "watt", per_decade=4),
        ULXS,
        ulx_peak_luminosity,
        star_family.PAGES.slug("ultraluminous-x-ray-source"),
        COMPACT_PAGES,
    ),
    # The light travel time, not the distance: the galaxy pages show it, and
    # it stays below the age of the Universe at any redshift.
    Chart(
        Measure("galaxy_light_travel_time", "year", per_decade=4),
        GALAXIES,
        lambda rows: floats(rows, "light_travel_time"),
        GALAXIES_SLUG,
        galaxy_family.PAGES,
    ),
    Chart(
        Measure("nebula_size", "light_year", per_decade=4),
        NEBULAE,
        nebula_size,
        NEBULAE_SLUG,
        nebula_family.PAGES,
    ),
    Chart(
        Measure("nebula_opacity_class", labels=tuple(OPACITY_LABELS.values())),
        NEBULAE,
        lambda rows: _labels(rows, "opacity_class", OPACITY_LABELS),
        nebula_family.PAGES.slug("dark"),
        nebula_family.PAGES,
    ),
    Chart(
        Measure("star_system_size", labels=SYSTEM_SIZES),
        SYSTEMS,
        star_system_size,
        STAR_SYSTEMS_SLUG,
    ),
    Chart(
        Measure("planet_discovery_method"),
        PLANETS,
        discovery_method,
        PLANETS_SLUG,
        planet_family.PAGES,
    ),
)


def _numeric(measure: Measure, bins: Counter[int]) -> dict:
    first, last = min(bins), max(bins)
    return {
        "key": measure.key,
        "unit": measure.unit,
        "scale": "log" if measure.per_decade else "linear",
        "edges": [measure.edge(k) for k in range(first, last + 2)],
        "counts": [bins[k] for k in range(first, last + 1)],
    }


def _categorical(measure: Measure, counts: Counter[str]) -> dict:
    labels = (
        [label for label in measure.labels if counts[label]]
        if measure.labels
        else sorted(counts, key=lambda label: (label == OTHER, -counts[label], label))
    )
    return {
        "key": measure.key,
        "labels": labels,
        "counts": [counts[label] for label in labels],
    }


def tally(
    batches: Mapping[Source, Batches],
    charts: tuple[Chart, ...] = CHARTS,
) -> dict[str, list[dict]]:
    """The charts of each page from the `batches` of each source, in `charts`
    order. A page gets a chart with MIN_VALUES values, and a categorical
    chart with two labels."""
    counts: dict[tuple[Measure, str], Counter] = defaultdict(Counter)
    for source, rows_and_pages in batches.items():
        mine: list[tuple[Chart, dict[str, bool]]] = [
            (chart, {}) for chart in charts if chart.source == source
        ]
        for rows, pages in rows_and_pages:
            for chart, shown in mine:
                for page in pages.keys() - shown.keys():
                    shown[page] = chart.on(page)
                wanted = [page for page in pages if shown[page]]
                if not wanted:
                    continue
                values = chart.value(rows)
                for page in wanted:
                    found = values[pages[page]]
                    if chart.measure.numeric:
                        found = found[np.isfinite(found) & (found > 0)]
                        bins, n = np.unique(
                            chart.measure.bins(found), return_counts=True
                        )
                        counts[chart.measure, page].update(
                            dict(zip(bins.tolist(), n.tolist()))
                        )
                    else:
                        counts[chart.measure, page].update(
                            v for v in found if v is not None
                        )
    order = list(dict.fromkeys(chart.measure for chart in charts))
    out: dict[str, list[dict]] = defaultdict(list)
    for (measure, page), found in sorted(
        counts.items(), key=lambda item: order.index(item[0][0])
    ):
        if found.total() < MIN_VALUES:
            continue
        if measure.numeric:
            out[page].append(_numeric(measure, found))
        elif len(found) >= 2:
            out[page].append(_categorical(measure, found))
    return dict(out)


def build_distributions(
    reader: ExportReader, members: Members
) -> dict[str, list[dict]]:
    """The charts of each page from the served extrasolar export, with the
    `members` of its Metadata scan. A source whose table is not served gives
    none."""
    tables = reader.metadata["tables"]
    sources = dict.fromkeys(chart.source for chart in CHARTS)
    missing = [s.name for s in sources if s.table and s.table not in tables]
    out = tally(
        {s: s.batches(reader, members) for s in sources if s.name not in missing}
    )
    logger.info(
        "Kind page distributions: %d charts on %d pages; not served: %s",
        sum(len(charts) for charts in out.values()),
        len(out),
        ", ".join(missing) or "none",
    )
    return out


def served_distributions_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The tokens of the tables that the charts read, of the Metadata, which
    holds the members, and of the planets, None with no export served."""
    metadata = served_metadata(extrasolar_dir)
    if metadata is None:
        return None
    tables = metadata["tables"]
    read = [METADATA.slug, *dict.fromkeys(chart.source.table for chart in CHARTS)]
    return {
        "tables": {slug: tables[slug]["token"] for slug in read if slug in tables},
        "nebula_families": metadata.get("nebula_families"),
        "planets": metadata.get("planets", {}).get("token"),
    }
