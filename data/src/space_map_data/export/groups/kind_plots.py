"""The scatter plots of the extrasolar kind pages.

Each plotted table has one gzipped JSON file under groups/, with columns of
one row per point (docs/export-format/groups.md). A file has a background: a
random sample of its table, or every row of a small table. A page draws the
background in grey and lights the points of its family.

A family page lights its members of the background, and up to FAMILY_SAMPLE
more of its members. These come after the background in `extra`, and a page
draws an extra point only when it lights it. A hash of the ID picks the
members, so each page lights a random sample of its family, and a family of
FAMILY_SAMPLE members or fewer lights every member that has the values.

The families of a member are in the Metadata masks. The kind pages' scan of
every Metadata tile finds the members of each family (`PlotScan`), as no
smaller file lists them. A page has a plot with MIN_LIT lit points or more.
"""

import gzip
import logging
import math
import random
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import orjson
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.categories import (
    GALAXIES_SLUG,
    NEBULAE_SLUG,
    PLANETS_SLUG,
    STAR_SYSTEMS_SLUG,
    STARS_SLUG,
)
from space_map_data.constants.galaxies.literature import GALAXIES
from space_map_data.constants.stars.families import (
    COMPACT_ROOT,
    MASK_COLUMNS,
    ROOT_FAMILY,
    SUN_ABSOLUTE_G,
    SUN_BP_RP,
)
from space_map_data.export.extrasolar import galaxy_tree
from space_map_data.export.extrasolar.build import DISTRIBUTION
from space_map_data.export.extrasolar.container import Container
from space_map_data.export.extrasolar.nebulae import FAMILY_MASKS
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import galaxy_family, nebula_family, star_family
from space_map_data.export.groups.family_pages import served_metadata
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import PREFIX, StarObject
from space_map_data.extrasolar.galaxies import appearance, brightness, cosmology
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.tables import (
    BLACK_HOLE_MASS,
    EXTENDED,
    METADATA,
    POINT_SOURCE,
    PULSAR_TIMING,
    REDSHIFT,
    SYSTEM,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
    TableDef,
)
from space_map_data.skycultures.licences import combined
from space_map_data.utils.arrays import find_sorted, floats, unique_sorted
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Plot:
    """A scatter plot: its key in a page's `scatter_plots`, its file under
    groups/, the columns of its axes, and the pages it belongs to: those of
    `subjects` and the pages under them, and those of `own` alone."""

    key: str
    file: str
    x: str
    y: str
    subjects: tuple[str, ...]
    # The compact-object page sums up its kinds; its other kinds keep their
    # own plots.
    own: tuple[str, ...] = ()


STAR_FILE = "__star_plot__.json.gz"
PLANET_FILE = "__planet_plot__.json.gz"
PULSAR_FILE = "__pulsar_plot__.json.gz"
WHITE_DWARF_FILE = "__white_dwarf_plot__.json.gz"
X_RAY_BINARY_FILE = "__x_ray_binary_plot__.json.gz"
BLACK_HOLE_FILE = "__black_hole_plot__.json.gz"
GALAXY_FILE = "__galaxy_plot__.json.gz"
NEBULA_FILE = "__nebula_plot__.json.gz"
SYSTEM_FILE = "__system_plot__.json.gz"
# Most relevant first: a page shows the first MAX_PLOTS of its plots.
PLOTS = (
    Plot("planet-mass-radius", PLANET_FILE, "mass", "radius", (PLANETS_SLUG,)),
    Plot("planet-mass-axis", PLANET_FILE, "semi_major_axis", "mass", (PLANETS_SLUG,)),
    Plot(
        "x-ray-binary-corbet",
        X_RAY_BINARY_FILE,
        "orbital_period",
        "spin_period",
        (
            star_family.PAGES.slug("x-ray-binary"),
            star_family.PAGES.slug("x-ray-pulsar"),
        ),
    ),
    Plot(
        "x-ray-binary-donor",
        X_RAY_BINARY_FILE,
        "orbital_period",
        "donor_mass",
        (
            star_family.PAGES.slug("x-ray-binary"),
            star_family.PAGES.slug("x-ray-pulsar"),
        ),
    ),
    Plot(
        "pulsar-companion",
        PULSAR_FILE,
        "binary_period",
        "companion_mass",
        (star_family.PAGES.slug("binary-pulsar"),),
    ),
    Plot(
        "pulsar-p-pdot",
        PULSAR_FILE,
        "period",
        "period_derivative",
        (star_family.PAGES.slug("neutron-star"),),
        (star_family.PAGES.slug(COMPACT_ROOT),),
    ),
    Plot(
        "white-dwarf-teff-mass",
        WHITE_DWARF_FILE,
        "teff",
        "mass",
        (star_family.PAGES.slug("white-dwarf"),),
        (star_family.PAGES.slug(COMPACT_ROOT),),
    ),
    Plot(
        "black-hole-host-mass",
        BLACK_HOLE_FILE,
        "host_stellar_mass",
        "mass",
        (star_family.PAGES.slug("black-hole"),),
    ),
    Plot(
        "black-hole-host-ks",
        BLACK_HOLE_FILE,
        "host_abs_ks",
        "mass",
        (star_family.PAGES.slug("black-hole"),),
    ),
    Plot("star-hr", STAR_FILE, "bp_rp", "abs_g", (STARS_SLUG,)),
    Plot("galaxy-colour-magnitude", GALAXY_FILE, "abs_r", "g_r", (GALAXIES_SLUG,)),
    Plot(
        "nebula-sigma-d",
        NEBULA_FILE,
        "diameter",
        "surface_brightness",
        (NEBULAE_SLUG,),
    ),
    Plot(
        "system-e-period", SYSTEM_FILE, "period", "eccentricity", (STAR_SYSTEMS_SLUG,)
    ),
)

# The most members that a family page lights beyond the background.
FAMILY_SAMPLE = 300
# The fewest lit points with both values that put a plot on a page.
MIN_LIT = 5
# The most plots of a page.
MAX_PLOTS = 2
# Random tiles of the background. A tile of Point source holds about 400
# stars, of Redshift and System about 650 rows; the export sizes the tiles by
# row count, so random tiles are a random sample of the rows. One System row
# in 13 has a pair orbit.
STAR_TILES = 40
GALAXY_TILES = 30
SYSTEM_TILES = 160
TILE_SEED = 1
# The white dwarfs of the background, a random sample of the fits.
WHITE_DWARF_BACKGROUND = 6000
# The name sources whose name is the survey's number of the row. A point
# with such a name has none in the file: it says nothing that the ID does not.
SURVEY_NAMES = frozenset({"gaia-dr4", "desi-dr1", "sdss-dr17"})
# Significant digits of a plotted value.
DIGITS = 4
# Decimals of the star plot's colour and magnitude.
STAR_DECIMALS = 3
# The stage of a star of the HR diagram: the first of these that it has.
STAGES = ("white-dwarf", "supergiant", "giant", "subgiant", "main-sequence")
# The pulsar mass of ATNF's minimum companion mass (its derived MINMASS).
PULSAR_MASS = 1.35
# G M☉ / c³ in seconds.
SOLAR_MASS_SECONDS = 4.925490947e-6
# How a plot knows a value, in a `<column>_flag` column. The page leaves an
# estimate out.
MEASURED, MINIMUM, ESTIMATED = 0, 1, 2
JANSKY = 1e-26
ARCSEC = math.pi / 180 / 3600


@dataclass(frozen=True)
class _Tree:
    """The families of one Metadata mask: `column`, and `column`_estimated.
    `pages` has the page of each bit, None for a family with no page.
    `keep` is the share of each family's members that a page lights beyond
    the background."""

    column: str
    pages: tuple[str | None, ...]
    keep: np.ndarray

    @property
    def estimated(self) -> str:
        return f"{self.column}_estimated"

    def allowed(self, share: np.ndarray) -> np.ndarray:
        """The mask of the families that light a row of hash `share` beyond
        the background."""
        order = np.argsort(-self.keep, kind="stable")
        bits = np.left_shift(np.uint64(1), order.astype(np.uint64))
        cumulative = np.concatenate(
            [[np.uint64(0)], np.bitwise_or.accumulate(bits)]
        ).astype(np.uint64)
        above = np.searchsorted(np.sort(self.keep), share, side="right")
        return cumulative[self.keep.size - above]


def _tree(
    column: str, entries: list[dict], page: Callable[[dict], str | None]
) -> _Tree:
    """The tree of the metadata.json `entries` of a mask `column`. `page`
    gives the page slug of an entry, None for none."""
    pages = tuple(page(entry) for entry in entries)
    counts = np.array([e["published"] + e["estimated"] for e in entries], float)
    keep = np.minimum(1.0, FAMILY_SAMPLE / np.maximum(counts, 1))
    keep[[p is None for p in pages]] = 0.0
    return _Tree(column, pages, keep)


def _trees(reader: ExportReader) -> dict[str, _Tree]:
    """The Metadata trees, by root: the star classification, the compact
    objects and the galaxies."""
    metadata = reader.metadata
    star = MASK_COLUMNS[ROOT_FAMILY]
    compact = MASK_COLUMNS[COMPACT_ROOT]
    galaxies = "galaxy_families"
    return {
        ROOT_FAMILY: _tree(
            star,
            metadata[star],
            lambda e: (
                None if e["slug"] == ROOT_FAMILY else star_family.PAGES.slug(e["slug"])
            ),
        ),
        COMPACT_ROOT: _tree(
            compact, metadata[compact], lambda e: star_family.PAGES.slug(e["slug"])
        ),
        galaxies: _tree(
            galaxies,
            galaxy_family.listed_galaxy_families(metadata, reader.root),
            lambda e: galaxy_family.PAGES.slug(e["slug"]) if e["page"] else None,
        ),
    }


def unit_hash(ids: np.ndarray) -> np.ndarray:
    """A hash of each ID, uniform in [0, 1): SplitMix64's finaliser."""
    z = np.asarray(ids).astype(np.uint64) + np.uint64(0x9E3779B97F4A7C15)
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    z = z ^ (z >> np.uint64(31))
    return (z >> np.uint64(11)).astype(np.float64) / 2.0**53


def _masks(tile: Container, column: str) -> np.ndarray:
    return tile.column(column).fill_null(0).to_numpy().astype(np.uint64)


@dataclass
class _Scan:
    """The Metadata rows that the plots read, sorted by ID: those of the
    wanted IDs, and those that a tree lights beyond the background (`beyond`,
    by tree root)."""

    ids: np.ndarray
    names: list[str | None]
    parents: np.ndarray
    masks: dict[str, np.ndarray]
    beyond: dict[str, np.ndarray]


def _joined(trees: dict[str, _Tree], parts: list[dict]) -> _Scan:
    """The scan of the kept `parts` of the Metadata tiles."""
    columns = [c for tree in trees.values() for c in (tree.column, tree.estimated)]
    ids = np.concatenate([p["ids"] for p in parts]) if parts else np.zeros(0, np.int64)
    order = np.argsort(ids, kind="stable")

    def joined(get) -> np.ndarray:
        return np.concatenate([get(p) for p in parts])[order] if parts else np.zeros(0)

    names = [n for p in parts for n in p["names"]]
    return _Scan(
        ids=ids[order],
        names=[names[i] for i in order.tolist()],
        parents=joined(lambda p: p["parents"]).astype(np.int64),
        masks={
            c: joined(lambda p, c=c: p["masks"][c]).astype(np.uint64) for c in columns
        },
        beyond={
            root: joined(lambda p, r=root: p["beyond"][r]).astype(bool)
            for root in trees
        },
    )


def _names(names: list[str | None], sources: list[str | None]) -> list[str | None]:
    """The names that a plot shows, of Metadata `names` from `sources`."""
    return [
        None if source in SURVEY_NAMES else name
        for name, source in zip(names, sources, strict=True)
    ]


def _metadata_names(reader: ExportReader, ids: list[int]) -> list[str | None]:
    """The names that a plot shows of the Metadata rows of `ids`."""
    rows = reader.rows(METADATA.slug, ids, ["name", "name_source"])
    found = [rows.get(id_, {}) for id_ in ids]
    return _names(
        [row.get("name") for row in found], [row.get("name_source") for row in found]
    )


class FamilySets:
    """The distinct sets of lit pages of a file, and the index of each."""

    def __init__(self) -> None:
        self.sets: list[dict] = []
        self._index: dict[tuple, int] = {}

    def index(self, published: Iterable[str], estimated: Iterable[str]) -> int | None:
        """The index of a point that lights the pages `published` and
        `estimated`, None for a point that lights none."""
        lit = set(published)
        key = (tuple(sorted(lit)), tuple(sorted(set(estimated) - lit)))
        if key == ((), ()):
            return None
        if key not in self._index:
            self._index[key] = len(self.sets)
            self.sets.append({"published": list(key[0]), "estimated": list(key[1])})
        return self._index[key]

    def of_masks(
        self,
        pages: tuple[str | None, ...],
        published: np.ndarray,
        estimated: np.ndarray,
    ) -> list[int | None]:
        """The index of each point of the masks `published` and `estimated`
        of a tree with the page of each bit in `pages`."""
        pairs = np.stack([published, estimated], axis=1).astype(np.uint64)
        unique, inverse = np.unique(pairs, axis=0, return_inverse=True)

        def slugs(mask: int) -> list[str]:
            return [
                page
                for bit, page in enumerate(pages)
                if page is not None and mask >> bit & 1
            ]

        indexes = [self.index(slugs(int(p)), slugs(int(e))) for p, e in unique]
        return [indexes[i] for i in np.ravel(inverse).tolist()]


def lit_masks(
    tree: _Tree, scan: _Scan, at: np.ndarray, background: bool
) -> tuple[np.ndarray, np.ndarray]:
    """The published and the estimated masks of the families that light the
    scanned rows `at` (-1 for none). A background point lights each of its
    families, an extra point those that sample it (`_Tree.allowed`)."""
    found = at >= 0
    rows = at[found]
    out = []
    for column in (tree.column, tree.estimated):
        masks = np.zeros(at.size, np.uint64)
        masks[found] = scan.masks[column][rows]
        out.append(masks)
    if not background:
        allowed = tree.allowed(unit_hash(scan.ids[rows]))
        for masks in out:
            masks[found] &= allowed
    return out[0], out[1]


def _values(values: np.ndarray, digits: int = DIGITS) -> list[float | None]:
    """A plotted column: `digits` significant digits, null for no value."""
    return [
        float(f"{v:.{digits}g}") if math.isfinite(v) else None
        for v in np.asarray(values, float).tolist()
    ]


def _number(table: pa.Table | Container, name: str) -> np.ndarray:
    """A numeric column as a new float array, NaN for null."""
    values = pc.cast(table.column(name), pa.float64()).fill_null(np.nan)
    return np.array(values.to_numpy(zero_copy_only=False), float)


def _block(
    ids: np.ndarray,
    names: list[str | None],
    columns: Mapping[str, list],
    family_set: list[int | None] | None,
) -> dict:
    """The columns of a block of points."""
    out = {"id": ids.tolist(), "name": names, **columns}
    if family_set is not None:
        out["family_set"] = family_set
    return out


def _random_leaves(reader: ExportReader, slug: str, count: int) -> list[int]:
    leaves = len(reader.split(slug).level)
    return sorted(random.Random(TILE_SEED).sample(range(leaves), min(count, leaves)))


def _table(reader: ExportReader, slug: str, columns: list[str]) -> pa.Table:
    """The `columns` of every row of a table."""
    return pa.concat_tables(
        [pa.table({c: tile.column(c) for c in columns}) for tile in reader.tiles(slug)],
        promote_options="permissive",
    )


def _tier(reader: ExportReader, *slugs: str) -> str:
    tables = reader.metadata["tables"]
    return combined(*(tables[slug]["distribution"] for slug in (METADATA.slug, *slugs)))


@dataclass
class KindPlots:
    """The plot files by name, and the lit points of each plot by page."""

    files: dict[str, dict] = field(default_factory=dict)
    lit: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, name: str, content: dict, roots: Iterable[str] = ()) -> None:
        """Add the file `name`. A family page has each plot of the file that
        lights a point with both values on it, neither an estimate. A page of
        `roots` has each plot of the file, and counts its background points."""
        self.files[name] = content
        sets = content.get("family_sets", [])
        for plot in (p for p in PLOTS if p.file == name):
            for block in (content, content.get("extra")):
                if not block:
                    continue
                rows = len(block["id"])
                for x, y, x_flag, y_flag, index in zip(
                    block[plot.x],
                    block[plot.y],
                    block.get(f"{plot.x}_flag", [None] * rows),
                    block.get(f"{plot.y}_flag", [None] * rows),
                    block.get("family_set", [None] * rows),
                    strict=True,
                ):
                    if x is None or y is None or ESTIMATED in (x_flag, y_flag):
                        continue
                    pages = list(roots) if block is content else []
                    if index is not None:
                        pages += sets[index]["published"] + sets[index]["estimated"]
                    for slug in pages:
                        counts = self.lit.setdefault(slug, {})
                        counts[plot.key] = counts.get(plot.key, 0) + 1

    @property
    def pages(self) -> dict[str, list[str]]:
        """The plot keys of each page: of the plots it belongs to, those with
        MIN_LIT lit points or more, the first MAX_PLOTS of PLOTS."""
        out = {}
        for slug, counts in self.lit.items():
            above = _lineage(slug)
            keys = [
                plot.key
                for plot in PLOTS
                if counts.get(plot.key, 0) >= MIN_LIT
                and (slug in plot.own or not above.isdisjoint(plot.subjects))
            ][:MAX_PLOTS]
            if keys:
                out[slug] = keys
        return out


def _lineage(slug: str) -> set[str]:
    """`slug` and the pages above it."""
    # planet_family imports this module.
    from space_map_data.export.groups import planet_family

    trees = (star_family.PAGES, galaxy_family.PAGES, nebula_family.PAGES)
    pages = next(
        (p for p in (*trees, planet_family.PAGES) if slug.startswith(p.prefix)),
        None,
    )
    out = set()
    waiting = [slug]
    while waiting:
        page = waiting.pop()
        if page not in out:
            out.add(page)
            waiting.extend(pages.parent_slugs(page) if pages else [])
    return out


# The tables that the plots read.
PLOTTED_TABLES = (
    METADATA,
    POINT_SOURCE,
    REDSHIFT,
    PULSAR_TIMING,
    X_RAY_BINARY,
    WHITE_DWARF_FIT,
    BLACK_HOLE_MASS,
    EXTENDED,
    SYSTEM,
)


def _plotted_tables(metadata: dict, root: Path) -> dict[str, dict]:
    """The metadata.json entry of each table that the plots read; an export
    from before Black-hole mass lacks one."""
    tables = metadata["tables"]
    if missing := [t.slug for t in PLOTTED_TABLES if t.slug not in tables]:
        raise FileNotFoundError(
            f"{root / 'metadata.json'} has no {', '.join(missing)}: run"
            " `space-map-export --only extrasolar` before the full export"
        )
    return {t.slug: tables[t.slug] for t in PLOTTED_TABLES}


def served_kind_plots_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The token and the tier of each table that the plots read, None with no
    export served. A file takes its `distribution` from the tiers."""
    metadata = served_metadata(extrasolar_dir)
    if metadata is None:
        return None
    return {
        slug: {"token": table["token"], "distribution": table["distribution"]}
        for slug, table in _plotted_tables(
            metadata, extrasolar_dir / "v1" / "x"
        ).items()
    }


class PlotScan:
    """The plots of the extrasolar kind pages. A `kind_pages.MetadataConsumer`:
    it reads the tables of the plots first, then keeps the Metadata rows
    that they need in the scan, and `plots` builds the files."""

    def __init__(self, reader: ExportReader) -> None:
        _plotted_tables(reader.metadata, reader.root)
        self.reader = reader
        self.trees = _trees(reader)
        self.stars = _star_background(reader)
        self.galaxies = _galaxy_background(reader)
        self.pulsars = _table(reader, PULSAR_TIMING.slug, PULSAR_COLUMNS)
        self.binaries = _table(reader, X_RAY_BINARY.slug, X_RAY_BINARY_COLUMNS)
        self.binary_members = _members(reader, self.binaries["id"].to_numpy())
        self.white_dwarfs = _table(reader, WHITE_DWARF_FIT.slug, WHITE_DWARF_COLUMNS)
        self.holes = _table(reader, BLACK_HOLE_MASS.slug, BLACK_HOLE_COLUMNS)
        dwarf_ids = self.white_dwarfs["id"].to_numpy()
        self.dwarf_background = unit_hash(dwarf_ids) < WHITE_DWARF_BACKGROUND / max(
            dwarf_ids.size, 1
        )
        self.wanted = unique_sorted(
            np.concatenate(
                [
                    self.stars["id"],
                    self.galaxies["id"],
                    self.pulsars["id"].to_numpy(),
                    self.binaries["id"].to_numpy(),
                    self.binary_members[1],
                    dwarf_ids[self.dwarf_background],
                    self.holes["id"].to_numpy(),
                ]
            ).astype(np.int64)
        )
        self._columns = [
            c for tree in self.trees.values() for c in (tree.column, tree.estimated)
        ]
        self._parts: list[dict] = []
        self.scan = _joined(self.trees, [])

    def add(self, ids: np.ndarray, tile: Container) -> None:
        """Keep the rows of the wanted IDs and the members that a tree
        lights beyond the background."""
        share = unit_hash(ids)
        masks = {c: _masks(tile, c) for c in self._columns}
        beyond = {
            root: ((masks[tree.column] | masks[tree.estimated]) & tree.allowed(share))
            != 0
            for root, tree in self.trees.items()
        }
        keep = find_sorted(self.wanted, ids) >= 0
        for found in beyond.values():
            keep |= found
        rows = np.flatnonzero(keep)
        if not rows.size:
            return
        taken = pa.array(rows)
        self._parts.append(
            {
                "ids": ids[rows],
                "names": _names(
                    tile.column("name").take(taken).to_pylist(),
                    tile.column("name_source").take(taken).to_pylist(),
                ),
                "parents": tile.column("parent").take(taken).fill_null(0).to_numpy(),
                "masks": {c: m[rows] for c, m in masks.items()},
                "beyond": {root: found[rows] for root, found in beyond.items()},
            }
        )

    def finish(self) -> None:
        self.scan = _joined(self.trees, self._parts)
        self._parts = []
        logger.info(
            "Kind plots: %d Metadata rows kept, %s beyond the background",
            self.scan.ids.size,
            ", ".join(
                f"{root} {int(found.sum())}" for root, found in self.scan.beyond.items()
            ),
        )

    def plots(
        self, listed_stars: list[NotableObject], star_objects: Iterable[StarObject]
    ) -> KindPlots:
        """Every plot file and the plots of each page. `listed_stars` are the
        stars that the Stars page lists, which its diagram names.
        `star_objects` are the object entries, of which the galaxy plot names
        the galaxies with a colour in the galaxy list."""
        reader, scan, trees = self.reader, self.scan, self.trees
        compact = trees[COMPACT_ROOT]
        out = KindPlots()
        out.add(
            STAR_FILE,
            _star_plot(reader, scan, trees, self.stars, listed_stars),
            [STARS_SLUG],
        )
        out.add(
            GALAXY_FILE,
            _galaxy_plot(reader, scan, trees, self.galaxies, star_objects),
            [GALAXIES_SLUG],
        )
        out.add(PULSAR_FILE, _pulsar_plot(reader, scan, compact, self.pulsars))
        out.add(
            X_RAY_BINARY_FILE,
            _x_ray_binary_plot(
                reader, scan, compact, self.binaries, self.binary_members
            ),
        )
        out.add(
            WHITE_DWARF_FILE,
            _white_dwarf_plot(
                reader, scan, compact, self.white_dwarfs, self.dwarf_background
            ),
        )
        out.add(BLACK_HOLE_FILE, _black_hole_plot(reader, scan, compact, self.holes))
        out.add(NEBULA_FILE, nebula_plot(reader), [NEBULAE_SLUG])
        out.add(SYSTEM_FILE, system_plot(reader), [STAR_SYSTEMS_SLUG])
        logger.info(
            "Kind plots: %s; %d pages with a plot",
            ", ".join(
                f"{name} {len(c['id']) + len(c.get('extra', {}).get('id', []))}"
                for name, c in out.files.items()
            ),
            len(out.pages),
        )
        return out


def write_kind_plots(out_dir: Path, files: Mapping[str, dict]) -> None:
    """Write each plot file under groups/."""
    folder = out_dir / "groups"
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(gzip.compress(orjson.dumps(content)))


# --- stars -----------------------------------------------------------------

STAR_COLUMNS = ["parallax", "phot_g_mean_mag", "phot_bp_mean_mag", "phot_rp_mean_mag"]


def _colour_and_magnitude(rows: pa.Table | Container) -> tuple[np.ndarray, np.ndarray]:
    """BP−RP and absolute G of each Point source row, NaN without a positive
    parallax or a colour. No extinction is removed: Gaia's estimate of it is
    missing for one star in eight."""
    parallax = _number(rows, "parallax")
    parallax[parallax <= 0] = np.nan
    return (
        _number(rows, "phot_bp_mean_mag") - _number(rows, "phot_rp_mean_mag"),
        _number(rows, "phot_g_mean_mag") + 5 * np.log10(parallax / 100),
    )


def _star_background(reader: ExportReader) -> dict[str, np.ndarray]:
    """The stars of STAR_TILES random Point source tiles with a colour and an
    absolute magnitude."""
    leaves = _random_leaves(reader, POINT_SOURCE.slug, STAR_TILES)
    ids, colours, magnitudes = [], [], []
    for tile in reader.tiles(POINT_SOURCE.slug, leaves):
        colour, magnitude = _colour_and_magnitude(tile)
        at = np.flatnonzero(np.isfinite(colour) & np.isfinite(magnitude))
        ids.append(tile.numpy("id")[at])
        colours.append(colour[at])
        magnitudes.append(magnitude[at])
    return {
        "id": np.concatenate(ids).astype(np.int64),
        "bp_rp": np.concatenate(colours),
        "abs_g": np.concatenate(magnitudes),
    }


def _rows_of(
    reader: ExportReader, table: TableDef, ids: np.ndarray, columns: list[str]
) -> tuple[np.ndarray, pa.Table]:
    """The IDs of `ids` with a row of `table`, and their `columns`, of the
    table's types."""
    found = reader.rows(table.slug, ids.tolist(), columns)
    kept = np.array([i for i in ids.tolist() if i in found], np.int64)
    schema = pa.schema([table.schema.field(c) for c in columns])
    return kept, pa.Table.from_pylist([found[i] for i in kept.tolist()], schema=schema)


def _extra_ids(scan: _Scan, root: str, background: np.ndarray) -> np.ndarray:
    """The members that tree `root` lights beyond the background, less the
    IDs of `background`."""
    ids = scan.ids[scan.beyond[root]]
    return ids[~np.isin(ids, background)]


def _star_plot(
    reader: ExportReader,
    scan: _Scan,
    trees: dict[str, _Tree],
    background: dict[str, np.ndarray],
    listed: list[NotableObject],
) -> dict:
    """The HR diagram of the star classification: BP−RP, absolute G and the
    stage of each star."""
    stage_bits = _stage_bits(reader.metadata)
    sets = FamilySets()
    tree = trees[ROOT_FAMILY]
    extra_ids, rows = _rows_of(
        reader,
        POINT_SOURCE,
        _extra_ids(scan, ROOT_FAMILY, background["id"]),
        STAR_COLUMNS,
    )
    colour, magnitude = _colour_and_magnitude(rows)
    plotted = np.isfinite(colour) & np.isfinite(magnitude)
    extra = {
        "id": extra_ids[plotted],
        "bp_rp": colour[plotted],
        "abs_g": magnitude[plotted],
    }

    def block(points: dict[str, np.ndarray], is_background: bool) -> dict:
        at = find_sorted(scan.ids, points["id"])
        published, estimated = lit_masks(tree, scan, at, is_background)
        return _block(
            points["id"],
            [scan.names[i] if i >= 0 else None for i in at.tolist()],
            {
                "bp_rp": np.round(points["bp_rp"], STAR_DECIMALS).tolist(),
                "abs_g": np.round(points["abs_g"], STAR_DECIMALS).tolist(),
                "stage": _stages(scan, at, stage_bits),
            },
            sets.of_masks(tree.pages, published, estimated),
        )

    named = [{"id": "naif-10", "bp_rp": SUN_BP_RP, "abs_g": SUN_ABSOLUTE_G}]
    found = [
        int(member.object_id.removeprefix(PREFIX))
        for member in listed
        if member.object_id.startswith(PREFIX)
    ]
    named_ids, named_rows = _rows_of(
        reader, POINT_SOURCE, np.array(found, np.int64), STAR_COLUMNS
    )
    colours, magnitudes = _colour_and_magnitude(named_rows)
    for id_, c, m in zip(
        named_ids.tolist(), colours.tolist(), magnitudes.tolist(), strict=True
    ):
        if math.isfinite(c) and math.isfinite(m):
            named.append(
                {
                    "id": f"{PREFIX}{id_}",
                    "bp_rp": round(c, STAR_DECIMALS),
                    "abs_g": round(m, STAR_DECIMALS),
                }
            )
    return {
        **block(background, True),
        "stages": list(STAGES),
        "named": named,
        "extra": block(extra, False),
        "family_sets": sets.sets,
        "distribution": DISTRIBUTION,
    }


def _stage_bits(metadata: dict) -> list[tuple[str, int]]:
    """The (Metadata mask column, bit) of each of STAGES."""
    by_slug = {e["slug"]: e for e in star_family.served_families(metadata)}
    return [(by_slug[s]["column"], by_slug[s]["bit"]) for s in STAGES]


def _stages(
    scan: _Scan, at: np.ndarray, bits: list[tuple[str, int]]
) -> list[int | None]:
    """The index into STAGES of each scanned row `at`: the first stage of a
    published or an estimated family, null for none."""
    out = np.full(at.size, -1)
    found = at >= 0
    for n, (column, bit) in reversed(list(enumerate(bits))):
        masks = np.zeros(at.size, np.uint64)
        masks[found] = (
            scan.masks[column][at[found]] | scan.masks[f"{column}_estimated"][at[found]]
        )
        out[(masks >> np.uint64(bit)) & np.uint64(1) == 1] = n
    return [None if n < 0 else n for n in out.tolist()]


# --- galaxies --------------------------------------------------------------

GALAXY_COLUMNS = ["g_mag", "r_mag", "adopted_distance", "z", *brightness.COLUMNS]


def galaxy_values(rows: pa.Table) -> dict[str, np.ndarray]:
    """g − r (AB) and absolute r of each Redshift row, and its redshift. The
    r is the survey's, or the r of the galaxy's W1, Ks or V where that is
    brighter, as the `gx` tree takes it (`galaxy_tree.band_v`): a survey's
    g and r of a large galaxy measure a part of it. V converts to r by
    V = g + 0.045 − 0.629 (g − r). No extinction is applied, and the survey's
    g and r are not K-corrected."""
    distance = _number(rows, "adopted_distance")
    distance[~(distance > 0)] = np.nan
    z = cosmology.redshift_of_comoving(distance / PC_PER_MPC)
    colour = floats(rows, "g_mag") - floats(rows, "r_mag")
    rest = appearance.rest_colour(colour, z)
    rest = np.where(np.isfinite(rest), rest, appearance.typical_rest_colour())
    v, _ = galaxy_tree.band_v(rows, z, rest)
    whole = v - appearance.V_G[0] - (1 + appearance.V_G[1]) * rest
    return {
        "g_r": colour,
        "abs_r": galaxy_tree.absolute(np.fmin(floats(rows, "r_mag"), whole), distance),
        "z": floats(rows, "z"),
    }


def _galaxy_background(reader: ExportReader) -> dict[str, np.ndarray]:
    """The galaxies of GALAXY_TILES random Redshift tiles with a colour and
    an absolute magnitude."""
    leaves = _random_leaves(reader, REDSHIFT.slug, GALAXY_TILES)
    parts = []
    for tile in reader.tiles(REDSHIFT.slug, leaves):
        values = galaxy_values(pa.table({c: tile.column(c) for c in GALAXY_COLUMNS}))
        at = np.isfinite(values["g_r"]) & np.isfinite(values["abs_r"])
        parts.append(
            {"id": tile.numpy("id")[at], **{k: v[at] for k, v in values.items()}}
        )
    return {
        k: np.concatenate([p[k] for p in parts]) for k in ("id", "g_r", "abs_r", "z")
    }


def _galaxy_plot(
    reader: ExportReader,
    scan: _Scan,
    trees: dict[str, _Tree],
    background: dict[str, np.ndarray],
    star_objects: Iterable[StarObject],
) -> dict:
    """The colour-magnitude diagram of the galaxies, with its landmarks."""
    tree = trees["galaxy_families"]
    extra_ids, rows = _rows_of(
        reader,
        REDSHIFT,
        _extra_ids(scan, "galaxy_families", background["id"]),
        GALAXY_COLUMNS,
    )
    values = galaxy_values(rows)
    plotted = np.isfinite(values["g_r"]) & np.isfinite(values["abs_r"])
    extra = {"id": extra_ids[plotted], **{k: v[plotted] for k, v in values.items()}}
    return _mask_plot(
        scan,
        tree,
        background,
        extra,
        {"g_r": DIGITS, "abs_r": DIGITS, "z": DIGITS},
        _tier(reader, REDSHIFT.slug),
    ) | {"landmarks": _galaxy_landmarks(reader, star_objects)}


def _galaxy_landmarks(reader: ExportReader, star_objects: Iterable[StarObject]) -> dict:
    """The entries of the galaxy list with a whole-galaxy colour, from their
    Redshift rows through `galaxy_values`, so on the footing of the plot."""
    listed = {
        star.id: star.name
        for star in star_objects
        if star.galaxy in GALAXIES and GALAXIES[star.galaxy].colour is not None
    }
    ids, rows = _rows_of(
        reader, REDSHIFT, np.array(sorted(listed), np.int64), GALAXY_COLUMNS
    )
    values = galaxy_values(rows)
    at = np.isfinite(values["g_r"]) & np.isfinite(values["abs_r"])
    return _block(
        ids[at],
        [listed[i] for i in ids[at].tolist()],
        {k: _values(values[k][at]) for k in ("g_r", "abs_r")},
        None,
    )


def _mask_plot(
    scan: _Scan,
    tree: _Tree,
    background: dict[str, np.ndarray],
    extra: dict[str, np.ndarray] | None,
    digits: Mapping[str, int],
    distribution: str,
    members: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict:
    """A plot file of points whose families are in a Metadata mask:
    `background` and `extra` hold the IDs and the values of `digits`. A
    background point also lights the families of its `members` (`_members`),
    as their pages count the members."""
    sets = FamilySets()

    def block(points: dict[str, np.ndarray], is_background: bool) -> dict:
        at = find_sorted(scan.ids, np.asarray(points["id"], np.int64))
        published, estimated = lit_masks(tree, scan, at, is_background)
        if members is not None and is_background:
            point, member = members
            held = lit_masks(tree, scan, find_sorted(scan.ids, member), True)
            np.bitwise_or.at(published, point, held[0])
            np.bitwise_or.at(estimated, point, held[1])
        return _block(
            np.asarray(points["id"], np.int64),
            [scan.names[i] if i >= 0 else None for i in at.tolist()],
            {name: _values(points[name], n) for name, n in digits.items()},
            sets.of_masks(tree.pages, published, estimated),
        )

    out = block(background, True)
    if extra is not None:
        out["extra"] = block(extra, False)
    return {**out, "family_sets": sets.sets, "distribution": distribution}


# --- compact objects -------------------------------------------------------

PULSAR_COLUMNS = [
    "id",
    "period",
    "period_derivative",
    "binary_period",
    "projected_semi_major_axis",
    "companion_mass",
]


def minimum_companion_mass(x: np.ndarray, period_days: np.ndarray) -> np.ndarray:
    """ATNF's minimum companion mass (M☉): the mass function of the projected
    semi-major axis `x` (light-seconds) and the orbital period, solved for an
    orbit seen edge-on about a pulsar of PULSAR_MASS. NaN without both."""
    period = np.asarray(period_days, float) * 86400.0
    f = 4 * math.pi**2 * np.asarray(x, float) ** 3 / (SOLAR_MASS_SECONDS * period**2)
    out = np.full(f.shape, np.nan)
    for n, value in enumerate(f.tolist()):
        if not (math.isfinite(value) and value > 0):
            continue
        # Newton's method on m³ − f (M + m)², from an upper bound of the root
        # where the cubic is convex, so each step stays above the root.
        m = max(4 * value, PULSAR_MASS)
        for _ in range(100):
            step = (m**3 - value * (PULSAR_MASS + m) ** 2) / (
                3 * m**2 - 2 * value * (PULSAR_MASS + m)
            )
            m -= step
            if abs(step) < 1e-12 * m:
                break
        out[n] = m
    return out


def _pulsar_plot(
    reader: ExportReader, scan: _Scan, tree: _Tree, pulsars: pa.Table
) -> dict:
    """The P–Ṗ diagram and the companion mass against the orbital period, of
    every pulsar and magnetar of Pulsar timing."""
    measured = _number(pulsars, "companion_mass")
    minimum = minimum_companion_mass(
        _number(pulsars, "projected_semi_major_axis"), _number(pulsars, "binary_period")
    )
    companion = np.where(np.isfinite(measured), measured, minimum)
    flag = np.where(
        np.isfinite(measured), MEASURED, np.where(np.isfinite(minimum), MINIMUM, -1)
    )
    content = _mask_plot(
        scan,
        tree,
        {
            "id": pulsars["id"].to_numpy(),
            "period": _number(pulsars, "period"),
            "period_derivative": _number(pulsars, "period_derivative"),
            "binary_period": _number(pulsars, "binary_period"),
            "companion_mass": companion,
        },
        None,
        dict.fromkeys(
            ("period", "period_derivative", "binary_period", "companion_mass"), DIGITS
        ),
        _tier(reader, PULSAR_TIMING.slug),
    )
    content["companion_mass_flag"] = [None if f < 0 else f for f in flag.tolist()]
    return content


X_RAY_BINARY_COLUMNS = [
    "id",
    "spin_period",
    "orbital_period",
    "orbital_period_assumed",
    "donor_mass",
    "donor_mass_assumed",
]


def _members(reader: ExportReader, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The members of the System rows of `ids`: the index in `ids` of each
    member's system, and the member's ID."""
    rows = reader.rows(SYSTEM.slug, ids.tolist(), ["members"])
    pairs = [
        (n, member["id"])
        for n, id_ in enumerate(ids.tolist())
        for member in (rows.get(id_) or {}).get("members") or []
        if member["id"] is not None
    ]
    at, found = zip(*pairs, strict=True) if pairs else ((), ())
    return np.array(at, np.int64), np.array(found, np.int64)


def _x_ray_binary_plot(
    reader: ExportReader,
    scan: _Scan,
    tree: _Tree,
    binaries: pa.Table,
    members: tuple[np.ndarray, np.ndarray],
) -> dict:
    """The Corbet diagram and the donor mass against the orbital period, of
    every X-ray binary. An assumed value is no value. A binary lights the
    families of its members too: a neutron star held in it is on the X-ray
    pulsar page."""

    def unless_assumed(name: str) -> np.ndarray:
        values = _number(binaries, name)
        assumed = (
            binaries[f"{name}_assumed"].fill_null(False).to_numpy(zero_copy_only=False)
        )
        values[assumed] = np.nan
        return values

    return _mask_plot(
        scan,
        tree,
        {
            "id": binaries["id"].to_numpy(),
            "orbital_period": unless_assumed("orbital_period"),
            "spin_period": _number(binaries, "spin_period"),
            "donor_mass": unless_assumed("donor_mass"),
        },
        None,
        dict.fromkeys(("orbital_period", "spin_period", "donor_mass"), DIGITS),
        _tier(reader, X_RAY_BINARY.slug),
        members,
    )


WHITE_DWARF_COLUMNS = ["id", "teff_h", "mass_h"]


def _white_dwarf_plot(
    reader: ExportReader,
    scan: _Scan,
    tree: _Tree,
    fits: pa.Table,
    background: np.ndarray,
) -> dict:
    """Teff against mass of the pure-hydrogen fits of Gentile Fusillo et al.
    2021: a random sample of WHITE_DWARF_BACKGROUND fits, and the members
    that the families light beyond it."""
    ids = fits["id"].to_numpy().astype(np.int64)
    teff, mass = _number(fits, "teff_h"), _number(fits, "mass_h")
    plotted = np.isfinite(teff) & np.isfinite(mass)
    sampled = np.isin(ids, scan.ids[scan.beyond[COMPACT_ROOT]])

    def points(rows: np.ndarray) -> dict[str, np.ndarray]:
        return {"id": ids[rows], "teff": teff[rows], "mass": mass[rows]}

    return _mask_plot(
        scan,
        tree,
        points(background & plotted),
        points(~background & sampled & plotted),
        {"teff": DIGITS, "mass": DIGITS},
        _tier(reader, WHITE_DWARF_FIT.slug),
    )


BLACK_HOLE_COLUMNS = ["id", "mass", "paper_mass"]
HOST_COLUMNS = ["stellar_mass", "ks_mag", "adopted_distance"]


def _black_hole_plot(
    reader: ExportReader, scan: _Scan, tree: _Tree, holes: pa.Table
) -> dict:
    """The mass of each central black hole of Black-hole mass against the
    stellar mass and the absolute Ks of its host galaxy, its Metadata
    parent."""
    ids = holes["id"].to_numpy().astype(np.int64)
    at = find_sorted(scan.ids, ids)
    hosts = np.where(at >= 0, scan.parents[np.maximum(at, 0)], 0)
    found, rows = _rows_of(reader, REDSHIFT, np.unique(hosts[hosts > 0]), HOST_COLUMNS)
    place = {id_: n for n, id_ in enumerate(found.tolist())}
    pick = np.array([place.get(h, -1) for h in hosts.tolist()], int)

    def host(values: np.ndarray) -> np.ndarray:
        out = np.full(ids.size, np.nan)
        out[pick >= 0] = values[pick[pick >= 0]]
        return out

    distance = _number(rows, "adopted_distance")
    distance[~(distance > 0)] = np.nan
    mass = _number(holes, "mass")
    return _mask_plot(
        scan,
        tree,
        {
            "id": ids,
            "mass": np.where(np.isfinite(mass), mass, _number(holes, "paper_mass")),
            "host_stellar_mass": host(_number(rows, "stellar_mass")),
            "host_abs_ks": host(
                galaxy_tree.absolute(_number(rows, "ks_mag"), distance)
            ),
        },
        None,
        dict.fromkeys(("mass", "host_stellar_mass", "host_abs_ks"), DIGITS),
        _tier(reader, BLACK_HOLE_MASS.slug, REDSHIFT.slug),
    )


# --- nebulae ---------------------------------------------------------------

NEBULA_COLUMNS = [
    "id",
    "flux_1ghz",
    "flux_1ghz_lower_limit",
    "major_axis",
    "minor_axis",
    "adopted_distance",
    FAMILY_MASKS.name,
]


def sigma_and_diameter(rows: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """The 1 GHz surface brightness (W m⁻² Hz⁻¹ sr⁻¹) over the ellipse of the
    axes, and the diameter (pc) of the geometric mean of the axes at the
    adopted distance. A lower limit of the flux is no value; a minor axis
    defaults to the major one."""
    flux = _number(rows, "flux_1ghz")
    limit = (
        rows["flux_1ghz_lower_limit"].fill_null(False).to_numpy(zero_copy_only=False)
    )
    flux[limit] = np.nan
    major = _number(rows, "major_axis") * ARCSEC
    minor = _number(rows, "minor_axis") * ARCSEC
    minor = np.where(np.isfinite(minor), minor, major)
    solid_angle = math.pi / 4 * major * minor
    return (
        flux * JANSKY / solid_angle,
        _number(rows, "adopted_distance") * np.sqrt(major * minor),
    )


def nebula_plot(reader: ExportReader) -> dict:
    """Σ–D of every nebula with a 1 GHz flux. Its families are those of its
    Extended row."""
    listed = nebula_family.listed_nebula_families(reader.metadata, reader.root)
    pages = tuple(nebula_family.PAGES.slug(entry["slug"]) for entry in listed)
    rows = _table(reader, EXTENDED.slug, NEBULA_COLUMNS)
    rows = rows.filter(rows["flux_1ghz"].is_valid())
    surface, diameter = sigma_and_diameter(rows)
    sets = FamilySets()
    masks = rows[FAMILY_MASKS.name].fill_null(0).to_numpy().astype(np.uint64)
    return {
        **_block(
            rows["id"].to_numpy(),
            _metadata_names(reader, rows["id"].to_pylist()),
            {
                "surface_brightness": _values(surface),
                "diameter": _values(diameter),
            },
            sets.of_masks(pages, masks, np.zeros_like(masks)),
        ),
        "family_sets": sets.sets,
        "distribution": _tier(reader, EXTENDED.slug),
    }


# --- star systems ----------------------------------------------------------


def system_plot(reader: ExportReader) -> dict:
    """The eccentricity against the period of the pair orbits of the System
    nodes of SYSTEM_TILES random tiles. An assumed element is no value."""
    leaves = _random_leaves(reader, SYSTEM.slug, SYSTEM_TILES)
    ids, periods, eccentricities = [], [], []
    for tile in reader.tiles(SYSTEM.slug, leaves):
        orbits = tile.column("orbit")
        rows = pc.list_parent_indices(orbits).to_numpy()
        flat = pc.list_flatten(orbits)
        period, eccentricity = (
            np.array(
                pc.cast(flat.field(name), pa.float64()).fill_null(np.nan).to_numpy(),
                float,
            )
            for name in ("period", "eccentricity")
        )
        for n, assumed in enumerate(flat.field("assumed").to_pylist()):
            if assumed and "period" in assumed:
                period[n] = np.nan
            if assumed and "eccentricity" in assumed:
                eccentricity[n] = np.nan
        plotted = np.isfinite(period) & np.isfinite(eccentricity)
        at = rows[plotted]
        ids.append(tile.numpy("id")[at])
        periods.append(period[plotted])
        eccentricities.append(eccentricity[plotted])
    found = np.concatenate(ids).astype(np.int64)
    return {
        **_block(
            found,
            _metadata_names(reader, found.tolist()),
            {
                "period": _values(np.concatenate(periods)),
                "eccentricity": _values(np.concatenate(eccentricities)),
            },
            None,
        ),
        "distribution": _tier(reader, SYSTEM.slug),
    }
