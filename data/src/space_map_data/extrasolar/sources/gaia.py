"""Gaia DR4 stars.

The DR4 rows are the positionable stars of DR4 `gaia_source`, the members of
the Magellanic Clouds (`magellanic.Members`), and the certain matches of DR3
stars without a 5σ parallax, which never mint: an old ID stays only when
another pass references the star. A DR4 known issue
leaves some rows without a parallax: they take the astrometry of their NSS
solution, and then the 5σ cut applies. The DR4 parameter tables (ap_xp,
ap_rvs with ap_chem, ap_hot and ap_emission) join by DR4 source_id, under the
names of the DR3 columns. Rows keep their positions at their own `ref_epoch`;
their match positions are at `sky.GAIA_EPOCH`.

A DR4 row and a DR3 star are one star when `dr3_neighbourhood` pairs them with
certainty (see `Neighbourhood`). The DR4 row then claims the DR3 id, so the
star keeps its ID. The DR3 id is a link: it gives the Hipparcos best
neighbour and the catalogues held as `SourceTable`s. No DR3 value joins a DR4
row. A DR4 row takes its DR4 orbit of table 2 (`gaia_orbits`). Cloud members
need a valid position and G magnitude. Other positionable stars
must pass `dr4_quality` to mint.

The weak DR4 rows of the SIMBAD stars (`gaia_named`) and of the planet hosts
(`exoplanets.gaia`) join the pass where the regions lack them. A DR3 star
without a certain DR4 match has no Gaia row.

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
"""

import json
import logging
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import reduce
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pcsv
import pyarrow.parquet as pq

from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_cross_match,
    gaia_dr3,
    gaia_dr4,
    gaia_named,
    gaia_source,
)
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.sources import gaia_orbits
from space_map_data.extrasolar.sources.gaia_orbits import (
    Orbits,
    merge_reports,
)
from space_map_data.extrasolar.tables import CROSS_ID, POINT_SOURCE
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

if TYPE_CHECKING:
    from space_map_data.extrasolar.sources.magellanic import Members

logger = logging.getLogger(__name__)

DR3 = ("gaia", "dr3")
HIP = ("hip", "2007")
# Only the positionable stars and the members of the Clouds are stored. A row
# with a 5σ parallax can be a duplicate of a stored star that another
# catalogue names.
GAIA_DR4 = Source(
    name="gaia-dr4",
    catalogue="gaia",
    release="dr4",
    home=1,
    kind="star",
    subset=True,
    supersedes=(DR3,),
)
# The DR3-era passes. Registry positions of their IDs keep them as sources.
DR3_PASS, DR3_NAMED_PASS = "gaia-dr3", "gaia-dr3-named"

DR4_DIR = gaia_bulk.OUT_DIR / gaia_dr4.RELEASE
SOURCE_TABLE = gaia_source.BASE_TABLE
NEIGHBOURHOOD_TABLE = "dr3_neighbourhood"
AP_TABLES = ("ap_xp", "ap_rvs", "ap_hot", "ap_emission")
NSS_TABLES = gaia_source.NSS_ORIGINS_WITHOUT_PARALLAX
# The NSS tables that the ingest reads.
NSS_READ = (*NSS_TABLES, gaia_orbits.MASSES_TABLE)
DR3_SOURCE_DIR = gaia_bulk.OUT_DIR / gaia_dr3.TABLE_PATH
BEST_NEIGHBOUR = (
    gaia_bulk.OUT_DIR
    / gaia_cross_match.TREE
    / "hipparcos2_best_neighbour"
    / "Hipparcos2BestNeighbour.csv.gz"
)

# The reference epoch of Gaia DR3 positions.
DR3_EPOCH = 2016.0
# The interim cut of `dr4_quality`.
MAX_RUWE = 1.4
# The stored columns of a Gaia row, by their DR3 names. parallax_over_error
# is parallax / parallax_error, so it is not kept.
COLUMNS = tuple(name for name in gaia_dr3.COLUMNS if name != "parallax_over_error")
GSPSPEC_COLUMNS = (
    *(
        f"{name}_gspspec{bound}"
        for name in ("mh", "fem", "logg")
        for bound in ("", "_lower", "_upper")
    ),
    "flags_gspspec",
)
FLAME_COLUMNS = tuple(POINT_SOURCE.group("flame").names)
FLAME_SPEC_COLUMNS = tuple(POINT_SOURCE.group("flame_spec").names)
ESPHS_COLUMNS = tuple(POINT_SOURCE.group("esphs").names)
GSPPHOT_COLUMNS = tuple(POINT_SOURCE.group("gspphot").names)
ASTROPHYSICAL_COLUMNS = (
    "radius_gspphot",
    "radius_gspphot_lower",
    "radius_gspphot_upper",
    *ESPHS_COLUMNS,
    *FLAME_COLUMNS,
    *GSPSPEC_COLUMNS,
    "spectraltype_espels",
    "flags_espels_spectraltype",
    "flags_esphs",
    "classlabel_espels",
    "classlabel_espels_flag",
)
GSPSPEC_CALIBRATED = ("mh_gspspec_calibrated", "feh_gspspec_calibrated")
# Characters of the DR4 flags_gspspec, from 0 (DR4 data model, ap_rvs).
DR4_FLUX_NOISE, DR4_EXTRAPOL, DR4_M_FLAG = 6, 7, 14
DR4_FE_UPPER_LIMIT, DR4_FE_UNCERTAINTY = 30, 31
# The highest value of each flag that `gspspec_holds` keeps, by character:
# the vbroad and vrad biases, fluxNoise, extrapol, neg_flux, nanFlux,
# emission, nullFluxErr and Mflag.
DR4_GSPSPEC_LIMITS = {
    **dict.fromkeys(range(6), 1),
    DR4_FLUX_NOISE: 3,
    DR4_EXTRAPOL: 2,
    8: 1,
    **dict.fromkeys((9, 10, 11), 0),
    DR4_M_FLAG: 2,
}
# Groups whose values join the pass rows from a catalogue; null where none
# does. A group joins the Gaia rows from a `SourceTable` when Gaia is one of
# its sources.
JOINED_GROUPS = (
    "pastel",
    "apogee",
    "lamost",
    "gcvs",
    "spicy",
    "apokasc3",
    "xiang_rix",
    "david_hillenbrand",
    "mamajek_hillenbrand",
    "stock",
    "casagrande",
)
JOINED_COLUMNS = tuple(
    field.name
    for group in POINT_SOURCE.groups
    if group.name in JOINED_GROUPS and GAIA_DR4.name in group.sources
    for field in group.columns
)

# Stored columns that DR4 names otherwise, by stored name.
DR4_NAMES = {
    "astrometric_params_solved": "astrometric_params",
    "has_xp_continuous": "has_xp",
    "has_xp_sampled": "has_xp",
    "classlabel_espels_flag": "flags_espels_classlabel",
}
# Stored columns that no DR4 table gives.
DR4_NULL = (
    "phot_bp_rp_excess_factor",
    "astrometric_excess_noise_sig",
    "duplicated_source",
)
# The stored columns that each DR4 parameter table gives.
AP_COLUMNS = {
    "ap_xp": (
        *GSPPHOT_COLUMNS,
        *FLAME_COLUMNS,
        "spectraltype_espels",
        "flags_espels_spectraltype",
    ),
    "ap_rvs": (*GSPSPEC_COLUMNS, *FLAME_SPEC_COLUMNS),
    "ap_hot": (*ESPHS_COLUMNS, "flags_esphs"),
    "ap_emission": ("classlabel_espels", "classlabel_espels_flag"),
}
_FROM_AP = {name for names in AP_COLUMNS.values() for name in names}
# The DR4 columns of a parameter table that give a stored column by a rule.
AP_EXTRA = {
    "ap_rvs": (
        *(
            f"{name}_gspspec{bound}_calib"
            for name in ("teff", "logg", "mh")
            for bound in ("", "_lower", "_upper")
        ),
        "fem_gspspec_calib",
    )
}
# A stored column that only the crowded-field rows of the Clouds give.
PSEUDOCOLOUR_ERROR = "pseudocolour_error"
# The `astrometry_origin` of a crowded-field row of the Clouds.
CROWDED_ORIGIN = "crowded_field_source"
# The DR4 gaia_source columns that the ingest reads.
SOURCE_COLUMNS = tuple(
    dict.fromkeys(
        [
            *(
                DR4_NAMES.get(name, name)
                for name in COLUMNS
                if name not in _FROM_AP and name not in DR4_NULL
            ),
            "ref_epoch",
            "astrometry_origin",
            "unreliable_astrometry",
        ]
    )
)
# The astrometry that an NSS solution gives a row without a parallax.
NSS_ASTROMETRY = (
    "parallax",
    "parallax_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
)
NEIGHBOUR_COLUMNS = ["source_id", "dr3_source_id", "probable_match"]


def region_range(region: str) -> tuple[int, int]:
    """The level-12 pixels of a DR4 region, as a half-open range.

    The name is the base pixel in hex, then one digit 0-3 per level.
    """
    value = int(region[0], 16)
    for digit in region[1:]:
        value = 4 * value + int(digit)
    shift = 2 * (gaia_source.PIXEL_LEVEL - (len(region) - 1))
    return value << shift, (value + 1) << shift


def region_files(directory: Path, table: str) -> dict[str, Path]:
    """The file of each region that a DR4 provider wrote, in pixel order."""
    listing = directory / "_files.json"
    if not listing.exists():
        raise FileNotFoundError(f"{listing} is missing: download {table} first")
    names = gaia_dr4.by_region(table, json.loads(listing.read_text()))
    ordered = sorted(names, key=lambda region: region_range(region)[0])
    return {region: directory / names[region] for region in ordered}


def check_downloads(directory: Path = DR4_DIR) -> None:
    """Fail when a DR4 table that the ingest reads is not fully downloaded, or
    when an AP or NSS table was reduced from other `gaia_source` files. A
    missing region would retire the IDs of its stars for good."""
    metadata = {}
    for table in (SOURCE_TABLE, NEIGHBOURHOOD_TABLE, *AP_TABLES, *NSS_READ):
        path = directory / table / "metadata.json"
        metadata[table] = json.loads(path.read_text()) if path.exists() else {}
        if metadata[table].get("complete") is not True:
            raise FileNotFoundError(
                f"{directory / table}: no complete download; download {table} first"
            )
    digest = gaia_source.current_stars_digest(directory / SOURCE_TABLE)
    for table in (*AP_TABLES, *NSS_READ):
        if metadata[table].get("stars_digest") != digest:
            raise FileNotFoundError(
                f"{directory / table}: reduced from other gaia_source files;"
                f" download {table} again"
            )


@dataclass(frozen=True)
class Regions:
    """The level-12 pixel ranges of DR4 regions, for a lookup by pixel."""

    names: list[str]
    starts: np.ndarray
    ends: np.ndarray

    @classmethod
    def of(cls, names: Iterable[str]) -> Regions:
        names = sorted(names, key=lambda region: region_range(region)[0])
        ranges = np.array([region_range(n) for n in names], np.int64).reshape(-1, 2)
        return cls(names, ranges[:, 0], ranges[:, 1])

    def index(self, source_id: np.ndarray) -> np.ndarray:
        """The index of the region of each source's pixel, -1 where none."""
        pixel = np.asarray(source_id, np.int64) >> gaia_source.PIXEL_SHIFT
        at = np.searchsorted(self.starts, pixel, "right") - 1
        inside = (at >= 0) & (pixel < self.ends[np.maximum(at, 0)])
        return np.where(inside, at, -1)

    def dr3_ranges(self, regions: Iterable[str]) -> list[tuple[int, int]]:
        """The closed level-8 pixel ranges of `regions`, as DR3 chunks name them."""
        shift = 2 * (gaia_source.PIXEL_LEVEL - gaia_dr3.PIXEL_LEVEL)
        found = []
        for region in regions:
            low, high = region_range(region)
            found.append((low >> shift, (high >> shift) - 1))
        return found


def _counts(values: np.ndarray) -> np.ndarray:
    """How often each value occurs in `values`, for each element."""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    return counts[inverse]


def _probable(path: Path) -> pa.Table:
    rows = pq.read_table(path, columns=NEIGHBOUR_COLUMNS)
    return rows.filter(rows["probable_match"].fill_null(False))


@dataclass(frozen=True)
class Neighbourhood:
    """The certain DR3 match of each DR4 source, from `dr3_neighbourhood`.

    A pair is certain when it is a probable match, its DR4 source has no other
    probable match, and its DR3 source has no other probable match in the
    whole table. The file of a region holds the pairs of its DR4 sources.
    The other probable matches of a DR3 source are in the file of the region
    of its DR3 pixel, or are listed in `split`.
    """

    files: dict[str, Path]
    # The DR3 sources with probable matches in more than one region file.
    split: np.ndarray

    @classmethod
    def read(cls, directory: Path, workers: int = 8) -> Neighbourhood:
        files = region_files(directory, NEIGHBOURHOOD_TABLE)
        regions = Regions.of(files)
        with ThreadPoolExecutor(workers) as pool:
            away = list(
                pool.map(lambda item: _away(item[0], item[1], regions), files.items())
            )
        ids = np.concatenate([np.zeros(0, np.int64), *away])
        unique, counts = np.unique(ids, return_counts=True)
        home = regions.index(unique)
        total = counts.copy()
        wanted = {at: unique[home == at] for at in np.unique(home[home >= 0]).tolist()}

        def count_home(at: int) -> tuple[np.ndarray, np.ndarray]:
            rows = _probable(files[regions.names[at]])
            found = rows["dr3_source_id"].filter(
                pc.is_in(rows["dr3_source_id"], pa.array(wanted[at]))
            )
            return np.unique(found.to_numpy(), return_counts=True)

        with ThreadPoolExecutor(workers) as pool:
            for found, n in pool.map(count_home, wanted):
                total[find_sorted(unique, found)] += n
        split = unique[total > 1]
        logger.info(
            "DR3 neighbourhood: %d region files, %d DR3 sources matched across"
            " regions, %d of them with two matches",
            len(files),
            unique.size,
            split.size,
        )
        return cls(files, split)

    def certain(self, region: str) -> tuple[pa.Table, Counter]:
        """The certain pairs of the DR4 sources of `region`: `source_id`,
        `dr3_source_id`. Also the counts of the region's probable pairs."""
        path = self.files.get(region)
        if path is None:
            raise FileNotFoundError(
                f"dr3_neighbourhood has no file for region {region}"
            )
        rows = _probable(path)
        dr4 = rows["source_id"].to_numpy()
        dr3 = rows["dr3_source_id"].to_numpy()
        one_dr4 = _counts(dr4) == 1
        one_dr3 = (_counts(dr3) == 1) & (find_sorted(self.split, dr3) < 0)
        counts = Counter(
            pairs=dr4.size,
            dr4_with_two=int(np.unique(dr4[~one_dr4]).size),
            dr3_with_two=int(np.unique(dr3[~one_dr3]).size),
        )
        keep = one_dr4 & one_dr3
        pairs = pa.table({"source_id": dr4[keep], "dr3_source_id": dr3[keep]})
        return pairs, counts


def _away(region: str, path: Path, regions: Regions) -> np.ndarray:
    """The DR3 sources of a region file's probable pairs whose DR3 pixel is
    in another region.

    The certain match counts the pairs of a DR4 source in its own region
    file only, so a DR4 source of another region fails.
    """
    rows = _probable(path)
    mine = regions.names.index(region)
    dr4 = rows["source_id"].to_numpy()
    stray = dr4[regions.index(dr4) != mine]
    if stray.size:
        raise ValueError(
            f"{path}: {stray.size} DR4 sources outside region {region},"
            f" such as {stray[0]}"
        )
    dr3 = rows["dr3_source_id"].to_numpy()
    return dr3[regions.index(dr3) != mine]


@dataclass(frozen=True)
class BestNeighbours:
    """The best Gaia source of each Hipparcos star, sorted by source."""

    source_id: np.ndarray
    hip: np.ndarray

    @classmethod
    def read(cls, path: Path = BEST_NEIGHBOUR) -> BestNeighbours:
        table = pcsv.read_csv(
            path,
            convert_options=pcsv.ConvertOptions(
                include_columns=["source_id", "original_ext_source_id"],
                column_types={
                    "source_id": pa.int64(),
                    "original_ext_source_id": pa.int64(),
                },
            ),
        )
        source_id = table["source_id"].to_numpy()
        hip = table["original_ext_source_id"].to_numpy()
        order = np.argsort(source_id)
        logger.info("%d Hipparcos best neighbours", source_id.size)
        return cls(source_id[order], hip[order])

    def hip_of(self, source_id: np.ndarray) -> np.ndarray:
        """The Hipparcos number of each source, 0 where none."""
        return map_sorted(self.source_id, self.hip, source_id, 0)

    def source_of_hip(self, hip: np.ndarray) -> np.ndarray:
        """The best Gaia source of each HIP number, 0 where none."""
        order = np.argsort(self.hip)
        return map_sorted(self.hip[order], self.source_id[order], hip, 0)

    def source_of(self) -> dict[int, int]:
        return dict(zip(self.hip.tolist(), self.source_id.tolist()))

    def without(self, hips: frozenset[int]) -> BestNeighbours:
        """The pairs whose HIP number is not in `hips`."""
        keep = ~np.isin(self.hip, np.array(sorted(hips), np.int64))
        return BestNeighbours(self.source_id[keep], self.hip[keep])

    def with_pairs(self, pairs: dict[int, int]) -> BestNeighbours:
        """These pairs too: HIP number → Gaia DR3 source."""
        source_id = np.r_[self.source_id, np.array(list(pairs.values()), np.int64)]
        hip = np.r_[self.hip, np.array(list(pairs), np.int64)]
        order = np.argsort(source_id)
        return BestNeighbours(source_id[order], hip[order])


def id_claims(claims: Sequence[tuple[str, str, np.ndarray]]) -> pa.Array:
    """A list of claims for each row, one for each (catalogue, release, ids)
    whose id is not 0. Null where a row has none."""
    has = np.stack([ids != 0 for _, _, ids in claims], axis=1)
    row, at = np.nonzero(has)
    ids = np.stack([ids for _, _, ids in claims], axis=1)[row, at]
    values = pa.StructArray.from_arrays(
        [
            pa.array(np.array([c for c, _, _ in claims])[at], pa.string()),
            pa.array(np.array([r for _, r, _ in claims])[at], pa.string()),
            pc.cast(pa.array(ids, pa.int64()), pa.string()),
        ],
        fields=list(CROSS_ID),
    )
    count = has.sum(axis=1)
    offsets = pa.array(np.r_[0, np.cumsum(count)].astype(np.int32))
    return pa.ListArray.from_arrays(
        offsets, values, type=pa.list_(CROSS_ID), mask=pa.array(count == 0)
    )


def join_rows(
    stars: pa.Table, rows: pa.Table, names: Iterable[str], key: str = "source_id"
) -> pa.Table:
    """`stars` with the columns `names` of the row whose source_id is the
    star's `key`.

    A star without a row stays, with null values: no default may stand in for
    a missing radius or metallicity.
    """
    at = pc.index_in(stars[key], value_set=rows["source_id"])
    for name in names:
        stars = stars.append_column(name, rows[name].take(at))
    return stars


def with_values(rows: pa.Table, values: pa.Table) -> pa.Table:
    """`rows` with the columns of `values` (by source_id) in place of theirs,
    and a row for each source of `values` that `rows` lacks; null where
    `values` has no column."""
    at = pc.index_in(rows["source_id"], value_set=values["source_id"])
    found = pc.is_valid(at)
    columns = {}
    for name in rows.column_names:
        kind = rows.schema.field(name).type
        if name == "source_id" or name not in values.column_names:
            columns[name] = rows[name]
        else:
            taken = values[name].cast(kind).take(at)
            columns[name] = pc.if_else(found, taken, rows[name])
    more = values.filter(
        pc.invert(pc.is_in(values["source_id"], value_set=rows["source_id"]))
    )
    added = {
        name: (
            more[name].cast(rows.schema.field(name).type)
            if name in more.column_names
            else pa.nulls(more.num_rows, rows.schema.field(name).type)
        )
        for name in rows.column_names
    }
    return pa.concat_tables(
        [pa.table(columns, schema=rows.schema), pa.table(added, schema=rows.schema)]
    )


def usable_member(stars: pa.Table) -> np.ndarray:
    """Crowding spoils the parallax fit without preventing surface placement."""
    ra, dec = floats(stars, "ra"), floats(stars, "dec")
    return (
        (ra >= 0)
        & (ra < 360)
        & (np.abs(dec) <= 90)
        & np.isfinite(floats(stars, "phot_g_mean_mag"))
    )


def dr4_quality(stars: pa.Table) -> np.ndarray:
    """Whether each DR4 star passes the cut against spurious stars:
    astrometry not flagged unreliable and RUWE at most MAX_RUWE. A weak
    parallax is no sign of a spurious star. A DR4 fidelity catalogue would
    replace this cut.

    A null RUWE passes: DR4 computes none for NSS, crowded-field and
    two-parameter astrometry, so it says nothing about the fit.
    """
    unreliable = (
        stars["unreliable_astrometry"].fill_null(False).to_numpy(zero_copy_only=False)
    )
    return ~unreliable & ~(floats(stars, "ruwe") > MAX_RUWE)


def first_solutions(rows: pa.Table) -> pa.Table:
    """One NSS solution per source: the one with the smallest parallax error."""
    rows = rows.filter(pc.is_valid(rows["parallax"]))
    order = pc.sort_indices(
        rows, sort_keys=[("source_id", "ascending"), ("parallax_error", "ascending")]
    )
    rows = rows.take(order)
    ids = rows["source_id"].to_numpy()
    first = np.r_[True, ids[1:] != ids[:-1]] if ids.size else np.zeros(0, bool)
    return rows.filter(pa.array(first))


def fill_nss(stars: pa.Table, solutions: dict[str, pa.Table]) -> tuple[pa.Table, int]:
    """`stars` with the astrometry of their NSS solution where a DR4 known
    issue left none, and the number of rows filled.

    `solutions` holds the rows of each NSS table that `astrometry_origin`
    names.
    """
    origin = stars["astrometry_origin"]
    filled = 0
    for table, rows in solutions.items():
        rows = first_solutions(rows)
        hole = pc.and_(
            pc.equal(origin, table).fill_null(False), pc.is_null(stars["parallax"])
        )
        at = pc.index_in(stars["source_id"], value_set=rows["source_id"])
        take = pc.and_(hole, pc.is_valid(at))
        filled += pc.sum(take).as_py() or 0
        for name in NSS_ASTROMETRY:
            values = rows[name].take(at).cast(stars.schema.field(name).type)
            stars = stars.set_column(
                stars.schema.get_field_index(name),
                name,
                pc.if_else(take, values, stars[name]),
            )
    return stars, filled


def positionable(stars: pa.Table) -> np.ndarray:
    """Whether each row has a parallax over MIN_PARALLAX_OVER_ERROR times its
    error."""
    with np.errstate(divide="ignore", invalid="ignore"):
        over_error = floats(stars, "parallax") / floats(stars, "parallax_error")
    return over_error > gaia_bulk.MIN_PARALLAX_OVER_ERROR


def dr4_stars(
    stars: pa.Table, parameters: dict[str, pa.Table], pairs: pa.Table
) -> pa.Table:
    """DR4 gaia_source rows as stored columns, with the DR4 parameters and
    `dr3_source_id`, the certain DR3 match or null.

    `parameters` holds the rows of each of AP_TABLES, by DR4 names.
    """
    n = stars.num_rows
    columns: dict[str, pa.ChunkedArray | pa.Array] = {}
    for name in COLUMNS:
        if name in DR4_NULL:
            columns[name] = pa.nulls(n, POINT_SOURCE.schema.field(name).type)
        elif name not in _FROM_AP:
            columns[name] = stars[DR4_NAMES.get(name, name)]
    for table, names in AP_COLUMNS.items():
        rows = parameters[table]
        at = pc.index_in(stars["source_id"], value_set=rows["source_id"])
        for name in names:
            columns[name] = rows[DR4_NAMES.get(name, name)].take(at)
        if table == "ap_rvs":
            columns["mh_gspspec_calibrated"] = dr4_mh(rows).take(at)
            columns["feh_gspspec_calibrated"] = dr4_feh(rows).take(at)
    for name in DR4_NULL:
        columns.setdefault(name, pa.nulls(n, POINT_SOURCE.schema.field(name).type))
    at = pc.index_in(stars["source_id"], value_set=pairs["source_id"])
    columns["dr3_source_id"] = pairs["dr3_source_id"].take(at)
    columns["epoch"] = stars["ref_epoch"]
    columns["unreliable_astrometry"] = stars["unreliable_astrometry"]
    columns[PSEUDOCOLOUR_ERROR] = (
        stars[PSEUDOCOLOUR_ERROR]
        if PSEUDOCOLOUR_ERROR in stars.column_names
        else pa.nulls(n, pa.float32())
    )
    return pa.table(columns)


def gaia_epoch_positions(
    stars: pa.Table, epoch: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """ra and dec in degrees moved from `epoch` to sky.GAIA_EPOCH, and the
    position error there in arcsec."""
    pmra, pmdec = floats(stars, "pmra"), floats(stars, "pmdec")
    ra, dec = sky.to_gaia_epoch(
        floats(stars, "ra"), floats(stars, "dec"), pmra, pmdec, epoch
    )
    years = sky.GAIA_EPOCH - epoch
    error = np.hypot(
        np.hypot(
            floats(stars, "ra_error"),
            years * np.nan_to_num(floats(stars, "pmra_error")),
        ),
        np.hypot(
            floats(stars, "dec_error"),
            years * np.nan_to_num(floats(stars, "pmdec_error")),
        ),
    )
    return ra, dec, error / 1000


def _flag(flags: pa.ChunkedArray, at: int) -> np.ndarray:
    """One character of each flag chain as a number, 9 where there is none."""
    padded = pc.utf8_rpad(flags.fill_null(""), at + 1, "9")
    chars = pc.utf8_slice_codeunits(padded, at, at + 1)
    return pc.cast(chars, pa.int8()).to_numpy()


def joined_columns(stars: pa.Table, names: Iterable[str]) -> dict[str, pa.Array]:
    """The columns `names` of `stars`, typed as Point source; null where absent."""
    n = stars.num_rows
    return {
        name: (
            stars[name].cast(POINT_SOURCE.schema.field(name).type)
            if name in stars.column_names
            else pa.nulls(n, POINT_SOURCE.schema.field(name).type)
        )
        for name in names
    }


@dataclass(frozen=True)
class SourceTable:
    """Rows of one catalogue keyed by Gaia DR3 source_id, for the joins."""

    rows: pa.Table
    columns: tuple[str, ...]

    @classmethod
    def of(cls, rows: pa.Table, columns: Iterable[str]) -> SourceTable:
        rows = rows.take(pc.sort_indices(rows["source_id"]))
        ids = rows["source_id"].to_numpy()
        if np.any(ids[1:] == ids[:-1]):
            raise ValueError("a source_id has two rows")
        return cls(rows, tuple(columns))

    def part(self, source_id: np.ndarray) -> pa.Table:
        """The rows of these DR3 sources."""
        at = find_sorted(self.rows["source_id"].to_numpy(), source_id)
        return self.rows.take(pa.array(np.unique(at[at >= 0])))


def engine_rows(stars: pa.Table, best: BestNeighbours, mint: np.ndarray) -> pa.Table:
    """Pass rows of joined DR4 rows, with their claims.

    A row claims its certain DR3 match, and the Hipparcos star whose best
    neighbour is that DR3 source.
    """
    ids = pc.cast(stars["source_id"], pa.string())
    dr3 = stars["dr3_source_id"].fill_null(0).to_numpy()
    epoch = floats(stars, "epoch")
    ra, dec, error = gaia_epoch_positions(stars, epoch)
    claims = [(*DR3, dr3), (*HIP, best.hip_of(dr3))]
    columns = {
        "catalogue_id": ids,
        "mint": pa.array(mint),
        "match_ra": pa.array(ra),
        "match_dec": pa.array(dec),
        "match_pmra": stars["pmra"],
        "match_pmdec": stars["pmdec"],
        "match_mag": stars["phot_g_mean_mag"],
        "match_error": pa.array(error, pa.float32()),
        "claims": id_claims(claims),
        "epoch": pa.array(epoch, pa.float32()),
        "name": pc.binary_join_element_wise("Gaia DR4", ids, " "),
        "class": pa.array(np.full(stars.num_rows, "star"), pa.string()),
    }
    names = (
        *COLUMNS[1:],
        "unreliable_astrometry",
        PSEUDOCOLOUR_ERROR,
        *ASTROPHYSICAL_COLUMNS,
        *FLAME_SPEC_COLUMNS,
        *GSPSPEC_CALIBRATED,
        *gaia_orbits.COLUMNS,
    )
    columns |= {name: stars[name] for name in names}
    columns |= joined_columns(stars, JOINED_COLUMNS)
    return pa.table(columns)


def read_named_dr4(directory: Path = gaia_named.OUT_DIR) -> pa.Table:
    """The DR4 rows of gaia_named: SOURCE_COLUMNS and `dr3_source_id`."""
    return pq.read_table(
        directory / gaia_named.DR4_FILE, columns=[*SOURCE_COLUMNS, "dr3_source_id"]
    )


def weak_rows(*tables: pa.Table) -> pa.Table:
    """The weak DR4 rows of `tables` (SOURCE_COLUMNS and `dr3_source_id`),
    one per DR4 source."""
    columns = [*SOURCE_COLUMNS, "dr3_source_id"]
    rows = pa.concat_tables(
        [table.select(columns) for table in tables], promote_options="permissive"
    )
    _, first = np.unique(rows["source_id"].to_numpy(), return_index=True)
    return rows.take(pa.array(np.sort(first)))


def unclaimed(reader: GaiaReader) -> pa.Table:
    """The `named_dr4` rows of DR3 sources that no positionable DR4 row
    claims, with the DR3 id as `source_id`."""
    rows = reader.named_dr4
    if rows is None:
        raise RuntimeError("the named DR4 rows are not read yet")
    dr3 = rows["dr3_source_id"]
    rows = rows.filter(pa.array(~reader.positioned(dr3.to_numpy())))
    at = rows.schema.get_field_index("source_id")
    return rows.set_column(at, "source_id", rows["dr3_source_id"])


def never_mint(rows: pa.Table) -> pa.Table:
    """Pass rows that get an ID only when a minting catalogue claims them."""
    mint = pa.array(np.zeros(rows.num_rows, bool))
    return rows.set_column(rows.schema.get_field_index("mint"), "mint", mint)


def in_ranges(
    ra: np.ndarray, dec: np.ndarray, ranges: list[tuple[int, int]]
) -> np.ndarray:
    """Whether each position is in one of the half-open level-12 pixel ranges."""
    pixel = sky.cells(ra, dec, gaia_source.PIXEL_LEVEL)
    inside = np.zeros(pixel.size, bool)
    for low, high in ranges:
        inside |= (pixel >= low) & (pixel < high)
    return inside


def _ordered[T, R](
    pool: ThreadPoolExecutor, work: Callable[[T], R], items: Iterable[T], ahead: int
) -> Iterator[R]:
    """`map` over a pool with at most `ahead` results waiting, in order."""
    queue = iter(items)
    pending: deque[Future[R]] = deque()
    try:
        for item in queue:
            pending.append(pool.submit(work, item))
            if len(pending) >= ahead:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()
    finally:
        for future in pending:
            future.cancel()


def _optional(path: Path | None, columns: Sequence[str]) -> pa.Table | None:
    return None if path is None else pq.read_table(path, columns=list(columns))


def ap_schema(table: str) -> pa.Schema:
    """The columns of a DR4 parameter table that the ingest reads, by DR4
    names: its AP_COLUMNS and AP_EXTRA."""
    names, extra = AP_COLUMNS[table], AP_EXTRA.get(table, ())
    fields = [(DR4_NAMES.get(n, n), POINT_SOURCE.schema.field(n).type) for n in names]
    fields += [(name, pa.float32()) for name in extra]
    return pa.schema([("source_id", pa.int64()), *fields])


def _ap_rows(path: Path | None, table: str) -> pa.Table:
    """The `ap_schema` rows of a DR4 parameter table. A region without a file
    has no rows."""
    if path is None:
        return ap_schema(table).empty_table()
    return pq.read_table(path, columns=ap_schema(table).names)


def _half_width(rows: pa.Table, name: str) -> np.ndarray:
    return (
        floats(rows, f"{name}_gspspec_upper_calib")
        - floats(rows, f"{name}_gspspec_lower_calib")
    ) / 2


def gspspec_holds(rows: pa.Table) -> np.ndarray:
    """The ap_rvs rows of the Medium Quality sample of GSP-Spec (DR4
    documentation, Eq. 16.28), on the calibrated values.

    The vbroad flags apply at every S/N, because the ingest does not read the
    RVS S/N. The neg_flux, nanFlux, emission and nullFluxErr flags of the HQ
    sample apply too, because they mark a bad spectrum. The Teff and log g
    terms remove the cool giants, where the parameters are poor.
    """
    flags = rows["flags_gspspec"]
    holds = np.ones(rows.num_rows, bool)
    for at, limit in DR4_GSPSPEC_LIMITS.items():
        holds &= _flag(flags, at) <= limit
    teff, logg = floats(rows, "teff_gspspec_calib"), floats(rows, "logg_gspspec_calib")
    holds &= (teff > 3500) & (logg > 0) & (logg < 5)
    holds &= floats(rows, "mh_gspspec_calib") <= 0.75
    holds &= (logg >= 3.6) | (teff >= 4150) | ((logg <= 2.4) & (teff >= 3800))
    holds &= (teff >= 3800) | (logg <= 3.5)
    holds &= _half_width(rows, "teff") < 375
    holds &= _half_width(rows, "logg") < 0.5
    return holds & (_half_width(rows, "mh") < 0.25)


def _float32(values: np.ndarray) -> pa.Array:
    return pa.array(values, pa.float32(), from_pandas=True)


def _mh(rows: pa.Table) -> np.ndarray:
    holds = gspspec_holds(rows) & np.isfinite(floats(rows, "mh_gspspec"))
    return np.where(holds, floats(rows, "mh_gspspec_calib"), np.nan)


def dr4_mh(rows: pa.Table) -> pa.Array:
    """The calibrated [M/H] of ap_rvs rows where `gspspec_holds`. Null where
    the uncalibrated [M/H] is null (a DR4 known issue)."""
    return _float32(_mh(rows))


def dr4_feh(rows: pa.Table) -> pa.Array:
    """The calibrated [Fe/H] of ap_rvs rows with the ap_chem columns: the
    calibrated [Fe/M] plus the `dr4_mh` [M/H].

    Null where `dr4_mh` is null, and where the flags mark an extrapolation,
    an upper limit or a poor [Fe/M], or the uncalibrated [Fe/M] is null (a
    DR4 known issue).
    """
    flags = rows["flags_gspspec"]
    holds = (
        (_flag(flags, DR4_EXTRAPOL) == 0)
        & (_flag(flags, DR4_FE_UPPER_LIMIT) == 0)
        & (_flag(flags, DR4_FE_UNCERTAINTY) <= 1)
        & np.isfinite(floats(rows, "fem_gspspec"))
    )
    feh = floats(rows, "fem_gspspec_calib") + _mh(rows)
    return _float32(np.where(holds, feh, np.nan))


class RegionRead(NamedTuple):
    """The pass rows of a DR4 region and what the batches collect of it."""

    rows: pa.Table
    counts: Counter
    # The DR3 sources that its positionable rows claim, sorted.
    claimed: np.ndarray
    # The subset of `claimed` whose row fails `dr4_quality`.
    failing: np.ndarray
    # The DR3 sources that its rows without a 5σ parallax claim, sorted.
    weak: np.ndarray
    orbit_report: dict
    # Its orbits, with `source_id` and `GaiaReader.orbit_columns`.
    orbits: pa.Table
    # Its members of the Magellanic Clouds that their surface places
    # (`magellanic.PLACED`), None without `GaiaReader.members`.
    placed: pa.Table | None


@dataclass
class GaiaReader:
    """Reads the Gaia DR4 regions on a thread pool and counts what it gives."""

    best: BestNeighbours
    dr4_dir: Path = DR4_DIR
    # The catalogues that join by DR3 source_id from memory.
    joined: tuple[SourceTable, ...] = ()
    workers: int = 8
    counts: dict[str, int] = field(default_factory=dict)
    orbit_report: dict = field(default_factory=dict)
    # The table-2 columns that `system_orbits` gives.
    orbit_columns: tuple[str, ...] = ()
    # The DR3 sources that a positionable DR4 row claims, sorted; None until
    # `batches` ends.
    claimed: np.ndarray | None = None
    # The subset of `claimed` whose DR4 row fails `dr4_quality`.
    failing: np.ndarray | None = None
    # The DR3 sources that a certain DR4 match without a 5σ parallax claims,
    # sorted. The `named_dr4` rows count too.
    weak: np.ndarray | None = None
    # The orbits of the regions read, with `orbit_columns`; None until
    # `batches` ends.
    orbits: pa.Table | None = None
    # Weak DR4 rows read apart from the regions: SOURCE_COLUMNS and
    # `dr3_source_id`. The pass adds those that the regions lack.
    named_dr4: pa.Table | None = None
    # The rows of each of AP_TABLES for `named_dr4`, by DR4 names.
    named_parameters: dict[str, pa.Table] = field(default_factory=dict)
    # The members of the Magellanic Clouds. Their rows join the regions.
    members: Members | None = None
    # The members that their surface places (`magellanic.PLACED`), in region
    # order; None until `batches` ends.
    placed: list[pa.Table] | None = None

    def table_files(self, table: str) -> dict[str, Path]:
        return region_files(self.dr4_dir / table, table)

    def regions(self, limit: int | None = None) -> dict[str, Path]:
        """The gaia_source file of each region in pixel order, or of the first
        regions that hold `limit` rows."""
        files = self.table_files(SOURCE_TABLE)
        if not files:
            raise FileNotFoundError(f"no Gaia DR4 regions in {self.dr4_dir}")
        if limit is None:
            return files
        picked, rows = {}, 0
        for region, path in files.items():
            picked[region] = path
            rows += pq.ParquetFile(path).metadata.num_rows
            if rows >= limit:
                break
        return picked

    def positioned(self, dr3_ids: np.ndarray) -> np.ndarray:
        """Whether a positionable DR4 row claims each DR3 source: the ingest
        stores it by DR4."""
        if self.claimed is None:
            raise RuntimeError("the DR4 regions are not read yet")
        return find_sorted(self.claimed, np.asarray(dr3_ids, np.int64)) >= 0

    def flagged(self, dr3_ids: np.ndarray) -> np.ndarray:
        """Whether a positionable DR4 row that fails `dr4_quality` claims each
        DR3 source."""
        if self.failing is None:
            raise RuntimeError("the DR4 regions are not read yet")
        return find_sorted(self.failing, np.asarray(dr3_ids, np.int64)) >= 0

    def weakly_claimed(self, dr3_ids: np.ndarray) -> np.ndarray:
        """Whether a certain DR4 match without a 5σ parallax claims each DR3
        source."""
        if self.weak is None:
            raise RuntimeError("the DR4 regions are not read yet")
        return find_sorted(self.weak, np.asarray(dr3_ids, np.int64)) >= 0

    def system_orbits(self) -> pa.Table:
        """The orbits of the star systems: the DR4 orbits of the regions read,
        with `dr4_source_id` and `orbit_columns`."""
        if self.orbits is None:
            raise RuntimeError("the DR4 regions are not read yet")
        return self.orbits.rename_columns(["dr4_source_id", *self.orbit_columns])

    def dr3_joins(self, stars: pa.Table, joined: list[pa.Table]) -> pa.Table:
        """`stars` with the catalogues that key on their `dr3_source_id`.

        `joined` holds the rows of each table of `self.joined`, in that order.
        """
        key = "dr3_source_id"
        for table, rows in zip(self.joined, joined, strict=True):
            stars = join_rows(stars, rows, table.columns, key)
        return stars

    def named_dr4_rows(self, stars: pa.Table) -> pa.Table:
        """Never-mint pass rows of `named_dr4` rows, with their
        `named_parameters`. Their NSS solutions are not read, so their orbit
        columns stay null."""
        pairs = stars.select(["source_id", "dr3_source_id"])
        stars = stars.drop_columns(["dr3_source_id"])
        parameters = {
            table: self.named_parameters.get(table, _ap_rows(None, table))
            for table in AP_COLUMNS
        }
        stars = dr4_stars(stars, parameters, pairs)
        ids = stars["dr3_source_id"].to_numpy()
        stars = self.dr3_joins(stars, [table.part(ids) for table in self.joined])
        stars = Orbits.empty().join(stars)
        return engine_rows(stars, self.best, np.zeros(stars.num_rows, bool))

    def read_region(
        self,
        region: str,
        path: Path,
        files: dict[str, dict[str, Path]],
        neighbourhood: Neighbourhood,
    ) -> RegionRead:
        """The pass rows of one DR4 region and what the batches collect of it.

        `files` holds the region files of the AP and NSS tables.
        """
        stars = pq.read_table(path, columns=list(SOURCE_COLUMNS))
        clouds = (
            None
            if self.members is None
            else self.members.region(
                region, stars["source_id"].to_numpy(), list(SOURCE_COLUMNS)
            )
        )
        if clouds is not None and clouds.rows.num_rows:
            stars = pa.concat_tables([stars, clouds.rows], promote_options="permissive")
        orbit_path = files[gaia_orbits.ORBIT_TABLE].get(region)
        masses_path = files[gaia_orbits.MASSES_TABLE].get(region)
        orbit_rows = None if orbit_path is None else pq.read_table(orbit_path)
        solutions = {
            table: rows.select(["source_id", *NSS_ASTROMETRY])
            for table in NSS_TABLES
            if (
                rows := orbit_rows
                if table == gaia_orbits.ORBIT_TABLE
                else _optional(files[table].get(region), ["source_id", *NSS_ASTROMETRY])
            )
            is not None
        }
        orbits = Orbits.region(
            orbit_rows, None if masses_path is None else pq.read_table(masses_path)
        )
        holes = pc.sum(pc.is_null(stars["parallax"])).as_py() or 0
        stars, filled = fill_nss(stars, solutions)
        pairs, counts = neighbourhood.certain(region)
        # A certain match without a 5σ parallax still claims its DR3 id, so
        # that another pass can keep the ID of a star it references.
        positioned = positionable(stars)
        matched = pc.is_in(stars["source_id"], value_set=pairs["source_id"])
        member = (
            np.zeros(stars.num_rows, bool)
            if clouds is None
            else clouds.holds(stars["source_id"].to_numpy())
        )
        kept = positioned | matched.to_numpy(zero_copy_only=False) | member
        stars, positioned = stars.filter(pa.array(kept)), positioned[kept]
        member = member[kept]
        parameters = {
            table: _ap_rows(files[table].get(region), table) for table in AP_COLUMNS
        }
        if clouds is not None:
            # Standard GSP-Phot puts most members in the foreground.
            parameters["ap_xp"] = with_values(parameters["ap_xp"], clouds.gspphot)
        stars = dr4_stars(stars, parameters, pairs)
        ids = stars["dr3_source_id"].drop_null().to_numpy()
        stars = self.dr3_joins(stars, [table.part(ids) for table in self.joined])
        stars = orbits.join(stars)
        passes = dr4_quality(stars)
        if member.any():
            positioned &= ~member | passes
            passes = np.where(member, usable_member(stars), passes)
        mint = (positioned | member) & passes
        rows = engine_rows(stars, self.best, mint)
        placed = None
        if clouds is not None and self.members is not None:
            on_surface = member & ~positioned & passes
            found = stars.filter(pa.array(on_surface))
            placed = self.members.placed(
                found, clouds.cloud_of(found["source_id"].to_numpy())
            )
            counts.update(
                members=int(member.sum()),
                members_positionable=int((member & positioned).sum()),
                members_flagged=int((member & ~passes).sum()),
                members_placed=found.num_rows,
                members_added=clouds.rows.num_rows,
                members_crowded=int(
                    pc.sum(
                        pc.equal(clouds.rows["astrometry_origin"], CROWDED_ORIGIN)
                    ).as_py()
                    or 0
                ),
            )
        dr3_ids = stars["dr3_source_id"].fill_null(0).to_numpy()
        claims = positioned & (dr3_ids > 0)
        claimed = np.sort(dr3_ids[claims])
        report = merge_reports(
            orbits.report(stars["source_id"].to_numpy()), orbits.counts
        )
        counts.update(
            rows=rows.num_rows,
            claims_hip=int((self.best.hip_of(dr3_ids) != 0).sum()),
            nss_holes=holes,
            nss_filled=filled,
            certain=ids.size,
            certain_unpositionable=int((~positioned & ~member).sum()),
            dr4_cut_flagged=int((positioned & ~passes).sum()),
        )
        return RegionRead(
            rows,
            counts,
            claimed,
            np.sort(dr3_ids[claims & ~passes]),
            np.sort(dr3_ids[~positioned & (dr3_ids > 0)]),
            report,
            orbits.rows.select(["source_id", *self.orbit_columns]),
            placed,
        )

    def batches(self, regions: dict[str, Path]) -> Iterator[pa.Table]:
        """The pass rows of `regions`, one table per region."""
        files = {table: self.table_files(table) for table in (*AP_TABLES, *NSS_READ)}
        neighbourhood = Neighbourhood.read(
            self.dr4_dir / NEIGHBOURHOOD_TABLE, self.workers
        )
        joined = [table.columns[0] for table in self.joined]
        counts: Counter = Counter()
        claimed = [np.zeros(0, np.int64)]
        failing = [np.zeros(0, np.int64)]
        weak = [np.zeros(0, np.int64)]
        orbits = [Orbits.empty().rows.select(["source_id", *self.orbit_columns])]
        placed: list[pa.Table] = []
        orbit_report: dict = {}
        named = self.named_dr4
        named_ids = pa.array([], pa.string())
        if named is not None:
            inside = Regions.of(regions).index(named["source_id"].to_numpy()) >= 0
            named = named.filter(pa.array(inside))
            named_ids = pc.cast(named["source_id"], pa.string())
        seen: set[str] = set()
        with ThreadPoolExecutor(self.workers) as pool:

            def read(item: tuple[str, Path]) -> RegionRead:
                return self.read_region(*item, files, neighbourhood)

            work = _ordered(pool, read, regions.items(), 2 * self.workers)
            for found in work:
                rows = found.rows
                claimed.append(found.claimed)
                failing.append(found.failing)
                weak.append(found.weak)
                orbits.append(found.orbits)
                if found.placed is not None:
                    placed.append(found.placed)
                orbit_report = merge_reports(orbit_report, found.orbit_report)
                counts["regions"] += 1
                counts.update(found.counts)
                counts["flagged"] += (
                    rows.num_rows
                    - (pc.sum(rows["mint"]).as_py() or 0)
                    - found.counts["certain_unpositionable"]
                )
                # The rule the download keeps a row by.
                flame_spec = reduce(
                    pc.or_, (rows[name].is_valid() for name in FLAME_SPEC_COLUMNS)
                )
                counts["flame_spec"] += pc.sum(flame_spec).as_py() or 0
                orbit = rows["solution_id"].is_valid()
                counts["orbits"] += pc.sum(orbit).as_py() or 0
                counts["flagged_orbits"] += (
                    pc.sum(pc.and_(orbit, pc.invert(rows["mint"]))).as_py() or 0
                )
                for name in joined:
                    counts[name] += rows.num_rows - rows[name].null_count
                ids = rows["catalogue_id"]
                seen.update(ids.filter(pc.is_in(ids, value_set=named_ids)).to_pylist())
                if counts["regions"] % 100 == 0:
                    logger.info(
                        "Gaia: %d/%d regions read", counts["regions"], len(regions)
                    )
                yield rows
        if named is not None:
            read = pa.array(sorted(seen), pa.string())
            named = named.filter(pc.invert(pc.is_in(named_ids, value_set=read)))
            counts["named_in_regions"] = len(named_ids) - named.num_rows
            counts["named_added"] = named.num_rows
            if named.num_rows:
                weak.append(named["dr3_source_id"].to_numpy())
                yield self.named_dr4_rows(named)
        self.counts = {key: int(value) for key, value in counts.items()}
        self.claimed = np.sort(np.concatenate(claimed))
        self.failing = np.sort(np.concatenate(failing))
        self.weak = np.sort(np.concatenate(weak))
        self.orbits = pa.concat_tables(orbits)
        self.placed = placed
        logger.info("Gaia DR4: %s", self.counts)
        self.orbit_report = orbit_report
        gaia_orbits.log_report(orbit_report)
