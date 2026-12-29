"""The record tables and the merge of several sources into one row.

A table is a set of properties that nearly every one of its rows has. Every
row is keyed by an ID. Its columns come in groups. Each group has a fixed
source order: the group takes the values of the first source in that order
that has a value in the group, and its source column names that source. The
values of the other sources are dropped. Their catalogue ids stay in the
registry, and Metadata lists them as cross-ids. A group can first rank its
values by their method or source and their relative error (`Ranking`), or by
one of its columns, such as a flag. A group that lists no source holds no
values. A source must carry every column of each group that lists it.

Metadata has a row for every live ID. It has no table number, because it
never mints. A data table has a number from 1 to 30, the `table` field of the
IDs it mints. To add a table, define it here and add it to TABLES.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.download.providers.stars.gaia_bulk import MIN_PARALLAX_OVER_ERROR
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.ids import CELL_MASK, FIRST_TABLE, LAST_TABLE

ID_FIELD = pa.field("id", pa.int64(), nullable=False)
SOURCE_COLUMN = "source"


@dataclass(frozen=True)
class Demotion:
    """The values of one source that rank at another place in the source
    order of a group, because they say less than its other values."""

    source: str
    # Whether each row of the group holds such values; null counts as false.
    matches: Callable[[pa.Table], pa.ChunkedArray]
    # The name in the group's sources at whose place they rank. No source
    # has this name.
    place: str


def first_column_matches(
    column: str, pattern: str
) -> Callable[[pa.Table], pa.ChunkedArray]:
    """A `Demotion.matches` for the rows whose `column` matches an RE2 pattern."""
    return lambda rows: pc.match_substring_regex(rows[column], pattern)


def without_parallax(rows: pa.Table) -> pa.ChunkedArray:
    """Whether each row has no parallax over MIN_PARALLAX_OVER_ERROR times its
    error."""
    over = pc.divide(rows["parallax"], rows["parallax_error"])
    return pc.invert(pc.greater(over, MIN_PARALLAX_OVER_ERROR).fill_null(False))


@dataclass(frozen=True)
class Ranking:
    """The order of a group's values before its source order: the best rank
    first (`distance.METHOD_RANKS`), then the smallest error relative to the
    value, then the best rank before the error. A value with no error or a
    relative error past `limit` ranks `floor` at best (`distance.demoted`),
    and one with no error comes last in its rank. An error of 0 counts as
    none. With `unsound_last`, a value that is not larger than its error
    comes after every other, as in `distance.adopt`. With `bounds`, a row with
    no value and a bound (a range or a limit) comes after every value: the
    narrowest range by the ratio of its bounds first, a limit after it, then
    the source order."""

    # The rank of each row of the merge input, by its method or source.
    rank: Callable[[pa.Table], np.ndarray]
    error: str
    # The column that `error` is relative to. None for the error in mag of a
    # distance modulus.
    value: str | None = None
    limit: float = distance.WEAK_ERROR
    floor: int = distance.BROAD
    # Sources whose error is a typical one that a reader gives, not theirs:
    # their values rank as having none.
    errorless: tuple[str, ...] = ()
    # False for a value whose error can pass it and still measure it, such
    # as an age: half the 16-84% width of a log-normal posterior passes the
    # age from a spread of 0.38 dex.
    unsound_last: bool = True
    # The lower and upper bound columns of a value that a source gives only
    # as a range or a limit.
    bounds: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        if self.bounds is not None and self.value is None:
            raise ValueError("bounds need the value column")

    def ranks(
        self, rows: pa.Table
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Per row: the rank before the error, the relative error (inf for
        none; for a range, the log of the ratio of its bounds), the rank, and
        whether the row comes after every other."""
        error = _floats(rows, self.error)
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.value is None:
                relative = np.log(10.0) / 5.0 * error
            else:
                relative = error / _floats(rows, self.value)
        typical = pc.is_in(rows[SOURCE_COLUMN], pa.array(self.errorless, pa.string()))
        typical = typical.fill_null(False).to_numpy(zero_copy_only=False)
        last = (relative >= 1.0) & self.unsound_last
        stated = np.isfinite(relative) & (relative > 0) & ~typical
        relative = np.where(stated, relative, np.inf)
        before = self.rank(rows)
        rank = distance.demoted(before, relative, self.limit, self.floor)
        if self.bounds is not None and self.value is not None:
            lower, upper = (_floats(rows, name) for name in self.bounds)
            bounded = np.isnan(_floats(rows, self.value)) & ~(
                np.isnan(lower) & np.isnan(upper)
            )
            with np.errstate(divide="ignore", invalid="ignore"):
                width = np.nan_to_num(np.log(upper / lower), nan=np.inf)
            relative = np.where(bounded, width, relative)
            before = np.where(bounded, 0, before)
            rank = np.where(bounded, 0, rank)
            last |= bounded
        return before, relative, rank, last


def method_rank(
    column: str, by_source: Mapping[str, int] | None = None
) -> Callable[[pa.Table], np.ndarray]:
    """A `Ranking.rank`: the rank of the method in `column`, or of the
    source in `by_source`."""

    def rank(rows: pa.Table) -> np.ndarray:
        found = distance.method_ranks(rows[column], rows.num_rows)
        return _by_source(rows, found, by_source or {})

    return rank


def source_rank(by_source: Mapping[str, int]) -> Callable[[pa.Table], np.ndarray]:
    """A `Ranking.rank`: the rank of each source in `by_source`, else BROAD."""
    return lambda rows: _by_source(
        rows, np.full(rows.num_rows, distance.BROAD), by_source
    )


def _by_source(
    rows: pa.Table, rank: np.ndarray, by_source: Mapping[str, int]
) -> np.ndarray:
    sources = rows[SOURCE_COLUMN]
    for source, value in by_source.items():
        rank = np.where(
            pc.equal(sources, source).fill_null(False).to_numpy(zero_copy_only=False),
            value,
            rank,
        )
    return rank


@dataclass(frozen=True)
class Bound:
    """The largest value of the first column of a group, for each ID, from
    the merged columns of another group. A value above it is left out."""

    # The group whose merged columns give the bound. It merges first.
    group: str
    limit: Callable[[Mapping[str, pa.Array]], np.ndarray]


@dataclass(frozen=True)
class ColumnGroup:
    name: str
    columns: tuple[pa.Field, ...]
    # The source names, first wins.
    sources: tuple[str, ...]
    # Values of the first column that say nothing specific. They rank after
    # every other value, then by source order.
    generic: frozenset[str] = frozenset()
    demoted: tuple[Demotion, ...] = ()
    ranking: Ranking | None = None
    # A column of the group whose smallest value wins before the source
    # order, such as a flag (false wins). A value with none ranks after
    # those with one.
    best_by: str | None = None
    # Sources whose value counts only when no other source has one.
    last_resort: tuple[str, ...] = ()
    bound: Bound | None = None

    def __post_init__(self) -> None:
        if self.best_by is not None and self.best_by not in self.names:
            raise ValueError(f"{self.name}: best_by {self.best_by} is no column")
        if self.ranking is not None:
            for column in (
                self.ranking.error,
                self.ranking.value,
                *(self.ranking.bounds or ()),
            ):
                if column is not None and column not in self.names:
                    raise ValueError(f"{self.name}: ranking by {column}, no column")

    @property
    def source_column(self) -> str:
        return f"{self.name}_source"

    @property
    def names(self) -> list[str]:
        return [field.name for field in self.columns]


@dataclass(frozen=True)
class TableDef:
    number: int | None
    slug: str
    groups: tuple[ColumnGroup, ...]
    # Columns that the engine fills, not a source.
    computed: tuple[pa.Field, ...] = ()
    # The new IDs of a cell take their serials largest extent (the match
    # size) first, then brightest first.
    largest_first: bool = False

    def __post_init__(self) -> None:
        if self.number is not None and not FIRST_TABLE <= self.number <= LAST_TABLE:
            raise ValueError(f"{self.slug}: table number {self.number}")
        names = [ID_FIELD.name] + [field.name for field in self.computed]
        for group in self.groups:
            names += [*group.names, group.source_column]
        if len(names) != len(set(names)):
            raise ValueError(f"{self.slug}: a column name is used twice")
        unbounded = {group.name for group in self.groups if group.bound is None}
        for group in self.groups:
            if group.bound is not None and group.bound.group not in unbounded:
                raise ValueError(
                    f"{self.slug}: {group.name} is bounded by {group.bound.group},"
                    " which is no unbounded group"
                )

    @property
    def schema(self) -> pa.Schema:
        fields = [ID_FIELD]
        for group in self.groups:
            fields += [*group.columns, pa.field(group.source_column, pa.string())]
        return pa.schema(fields + list(self.computed))

    @property
    def group_fields(self) -> list[pa.Field]:
        return [field for group in self.groups for field in group.columns]

    def groups_of(self, source: str) -> list[ColumnGroup]:
        return [group for group in self.groups if source in group.sources]

    def group(self, name: str) -> ColumnGroup:
        (group,) = (group for group in self.groups if group.name == name)
        return group


CROSS_ID = pa.struct(
    [
        pa.field("catalogue", pa.string()),
        pa.field("release", pa.string()),
        pa.field("catalogue_id", pa.string()),
    ]
)


def _fields(kind: pa.DataType, *names: str) -> tuple[pa.Field, ...]:
    return tuple(pa.field(name, kind) for name in names)


def _ages(catalogue: str) -> tuple[pa.Field, ...]:
    """The age of a catalogue with its lower and upper bound."""
    return _fields(
        pa.float32(),
        f"age_{catalogue}",
        f"age_{catalogue}_lower",
        f"age_{catalogue}_upper",
    )


def _flame(run: str) -> tuple[pa.Field, ...]:
    """The columns of one FLAME run, whose names end in `run`, with the 16th
    and 84th percentiles: radius in nominal solar radii, luminosity in nominal
    solar luminosities, mass in solar masses, age in Gyr, gravitational
    redshift in km/s, the bolometric correction in mag. The stage and the
    flags are as published; DR4 gives the stage as a float."""
    return (
        *_fields(
            pa.float32(),
            *(
                f"{name}_flame{run}{bound}"
                for name in ("radius", "lum", "mass", "age", "gravredshift")
                for bound in ("", "_lower", "_upper")
            ),
            f"bc_flame{run}",
        ),
        pa.field(f"evolstage_flame{run}", pa.float32()),
        pa.field(f"flags_flame{run}", pa.string()),
    )


# The Point source columns of a planet host's values, one group each.
HOST_VALUES = (
    "host_teff",
    "host_radius",
    "host_mass",
    "host_metallicity",
    "host_logg",
    "host_age",
)
# The other columns of a group of HOST_VALUES.
HOST_ERRORS = {"host_radius": ("host_radius_error",)}
# The source of the star systems. It mints the resolved systems in the
# System table.
STAR_SYSTEMS = "star-systems"
SYSTEM_TABLE = 3
# The sources of the galaxy list (`constants/galaxies/literature.py`): the
# galaxies that it mints in the Redshift table, and the cited values that it
# adds to galaxies of the catalogues, which win each group that they fill
# (`sources/galaxies.py`).
GALAXY_LITERATURE = "galaxy-literature"
GALAXY_LITERATURE_CLAIMS = "galaxy-literature-claims"
REDSHIFT_TABLE = 4
# The galaxy catalogues (`galaxies/sources/`), in their pass order, and the
# group catalogues, in their order of membership (`galaxies/sources/groups.py`).
LVDB = "lvdb"
LVG = "lvg"
HECATE = "hecate"
COSMICFLOWS_4 = "cosmicflows-4"
NED_LVS = "ned-lvs"
DESI_DR1 = "desi-dr1"
SDSS_DR17 = "sdss-dr17"
GALAXY_SOURCES = (LVDB, LVG, HECATE, COSMICFLOWS_4, NED_LVS, DESI_DR1, SDSS_DR17)
# The AllWISE W1 of survey galaxies that the other catalogues give none.
ALLWISE = "allwise"
# The g, r and light moments of the galaxies of the Siena Galaxy Atlas
# (`galaxies/sources/sga.py`).
SGA_2020 = "sga-2020"
# The bulges of the S4G decompositions (`galaxies/sources/salo.py`).
SALO_2015 = "salo-2015"
# The HI tilted rings of THINGS and LITTLE THINGS (`galaxies/sources/kinematics.py`).
DE_BLOK_2008 = "de-blok-2008"
OH_2015 = "oh-2015"
# The near sides of spiral discs (`galaxies/sources/iye.py`).
IYE_2019 = "iye-2019"
# The catalogues of the kind values (`constants/galaxies/families.py`): bars,
# rings, interactions, voids and the classes of the nucleus. OPENNGC_GALAXIES
# reads the galaxy rows of OpenNGC, whose other rows the nebula pass
# OPENNGC_NEBULAE reads.
BUTA_2015 = "buta-2015"
HERRERA_ENDOQUI_2015 = "herrera-endoqui-2015"
NAIR_ABRAHAM_2010 = "nair-abraham-2010"
OPENNGC_GALAXIES = "openngc-galaxies"
GALAXY_ZOO_DESI = "galaxy-zoo-desi"
PUSTILNIK_2019 = "pustilnik-2019"
DESIVAST = "desivast"
BASS_DR2 = "bass-dr2"
THREE_CRR = "3crr"
FERMI_4LAC = "fermi-4lac-dr3"
ROMA_BZCAT = "roma-bzcat-5"
KIND_SOURCES = (
    BUTA_2015,
    HERRERA_ENDOQUI_2015,
    NAIR_ABRAHAM_2010,
    OPENNGC_GALAXIES,
    GALAXY_ZOO_DESI,
    PUSTILNIK_2019,
    DESIVAST,
    BASS_DR2,
    THREE_CRR,
    FERMI_4LAC,
    ROMA_BZCAT,
)
KOURKCHI_TULLY_2017 = "kourkchi-tully-2017"
TULLY_2015 = "tully-2015"
COSMICFLOWS_4_GROUPS = "cosmicflows-4-groups"
TEMPEL_2017 = "tempel-2017"
GROUP_SOURCES = (KOURKCHI_TULLY_2017, TULLY_2015, COSMICFLOWS_4_GROUPS, TEMPEL_2017)
# The catalogues of clusters of galaxies, in their pass order
# (`galaxies/sources/clusters.py`): Abell's clusters, the clusters of
# Andernach's redshift compilation that the supercluster catalogues of
# Chow-Martínez et al. 2014 list, and the X-ray and SZ catalogues.
ABELL = "abell-aco"
MSCC_CLUSTERS = "mscc-clusters"
MCXC_II = "mcxc-ii"
PSZ2 = "planck-psz2"
ERASS1 = "erass1-clusters"
GALAXY_CLUSTER_SOURCES = (ABELL, MSCC_CLUSTERS, MCXC_II, PSZ2, ERASS1)
# The superclusters (`galaxies/sources/superclusters.py`) and Kourkchi &
# Tully's associations of groups, in their pass order.
MSCC = "mscc"
SSCC = "sscc"
EINASTO_2001 = "einasto-2001"
SUPERCLUSTER_SOURCES = (MSCC, SSCC, EINASTO_2001)
KOURKCHI_TULLY_ASSOCIATIONS = "kourkchi-tully-2017-associations"
# The sources of the names of clusters and superclusters. Einasto 2001 gives
# the names in common use ("Shapley").
NAMED_GROUP_SOURCES = (
    EINASTO_2001,
    MSCC,
    SSCC,
    ABELL,
    MCXC_II,
    PSZ2,
    ERASS1,
    MSCC_CLUSTERS,
)
# The star-cluster catalogues (`extrasolar/clusters/`), in their pass order:
# the globular clusters with Baumgardt's massive clusters of the Local Group,
# the open clusters and moving groups, the OB associations, then Bica's
# clusters of the Magellanic Clouds and the globular clusters of M 31 (the
# Revised Bologna Catalogue, then the outer halo of Huxor et al. 2014).
BAUMGARDT = "baumgardt"
BAUMGARDT_LOCAL_GROUP = "baumgardt-local-group"
LVDB_CLUSTERS = "lvdb-clusters"
HARRIS = "harris"
HUNT_REFFERT_CLUSTERS = "hunt-reffert-clusters"
MOCADB = "mocadb"
UCC = "ucc"
QUINTANA = "quintana"
WRIGHT = "wright"
BICA_2020 = "bica-2020"
BICA_2008 = "bica-2008"
BOLOGNA = "bologna-rbc"
HUXOR = "huxor"
# The catalogues of the Gaia clusters of the Milky Way. A distance that they
# give a cluster of another galaxy fits the foreground stars (the UCC puts
# NGC 1785 of the LMC at 3 kpc), so they give such a cluster nothing.
DISC_CLUSTER_SOURCES = (HUNT_REFFERT_CLUSTERS, MOCADB, UCC)
CLUSTER_SOURCES = (
    BAUMGARDT,
    BAUMGARDT_LOCAL_GROUP,
    LVDB_CLUSTERS,
    HARRIS,
    HUNT_REFFERT_CLUSTERS,
    MOCADB,
    UCC,
    QUINTANA,
    WRIGHT,
    BICA_2020,
    BICA_2008,
    BOLOGNA,
    HUXOR,
)
# The pulsar catalogues (`pulsars`). They mint their pulsars in the Pulsar
# timing table.
ATNF_PSRCAT = "atnf-psrcat"
MCGILL_MAGNETARS = "mcgill-magnetars"
FREIRE_NS_MASSES = "freire-ns-masses"
IOFFE_COOLING = "ioffe-cooling-neutron-stars"
FAST_GPPS = "fast-gpps"
PULSAR_TABLE = 7
# Fortin's catalogues of low-mass and high-mass X-ray binaries, the
# black-hole catalogues for their black holes that Fortin lacks, and the
# binaries of other galaxies from papers (`sources.xray_binaries`).
FORTIN_LMXB = "fortin-lmxb"
FORTIN_HMXB = "fortin-hmxb"
WATCHDOG = "watchdog"
BLACKCAT = "blackcat"
XRB_PAPERS = "xrb-papers"
X_RAY_BINARIES = (FORTIN_LMXB, FORTIN_HMXB, WATCHDOG, BLACKCAT, XRB_PAPERS)
X_RAY_BINARY_TABLE = 8
# The white-dwarf catalogues (`sources.white_dwarfs`). Their table never
# mints. WHITE_DWARF_SPECTRA is in the source order of a spectral class.
WHITE_DWARF_FIT_TABLE = 9
OBRIEN_2024 = "obrien-2024"
GENTILE_FUSILLO_2021 = "gentile-fusillo-2021"
DESI_DR1_WHITE_DWARFS = "desi-dr1-white-dwarfs"
VINCENT_2024 = "vincent-2024"
# The central black holes of galaxies (`galaxies/sources/black_holes.py`).
# GALAXY_BLACK_HOLES mints them in the Black-hole mass table. The catalogues
# of masses, in source order, add the mass to the hole that they claim.
GALAXY_BLACK_HOLES = "galaxy-black-holes"
BLACK_HOLE_LITERATURE = "black-hole-literature"
AGN_BLACK_HOLE_MASSES = "agn-black-hole-mass-database"
VAN_DEN_BOSCH_2016 = "van-den-bosch-2016"
BLACK_HOLE_MASS_SOURCES = (
    BLACK_HOLE_LITERATURE,
    AGN_BLACK_HOLE_MASSES,
    VAN_DEN_BOSCH_2016,
)
BLACK_HOLE_TABLE = 11
# The ultraluminous X-ray source candidates of Walton et al. 2022
# (`galaxies/sources/ulx.py`).
WALTON_2022_ULX = "walton-2022-ulx"
ULX_TABLE = 12
WHITE_DWARF_SPECTRA = (OBRIEN_2024, GENTILE_FUSILLO_2021, DESI_DR1_WHITE_DWARFS)
# The nebula catalogues (`extrasolar/nebulae/`), in their pass order: the
# modern catalogues of one class each, with the remnants and then the emission
# nebulae of the Magellanic Clouds after Green's, and the southern and the
# merged reflection nebulae after van den Bergh's, then the classic lists,
# which mint only what the catalogues before them lack. Dobashi's dark clouds
# come next, for the clouds south of the Lynds and Barnard surveys, then the
# nebulae of OpenNGC, so that each NGC and IC nebula holds its designation.
HASH = "hash"
GREEN = "green-2024"
WISE_HII = "wise-hii"
WANG_2025 = "wang-2025"
VAN_DEN_BERGH = "van-den-bergh-1966"
VAN_DEN_BERGH_HERBST = "van-den-bergh-herbst-1975"
MAGAKIAN = "magakian-2003"
REIPURTH = "reipurth-1999"
SHARPLESS = "sharpless-1959"
RCW = "rcw-1960"
LYNDS_BRIGHT = "lynds-bright-1965"
CEDERBLAD = "cederblad-1946"
LYNDS_DARK = "lynds-dark-1962"
BARNARD = "barnard-1927"
DOBASHI = "dobashi-2005"
BOZZETTO_2017 = "bozzetto-2017"
MAGGI_2019 = "maggi-2019"
BICA_2020_NEBULAE = "bica-2020-nebulae"
BICA_2008_NEBULAE = "bica-2008-nebulae"
OPENNGC_NEBULAE = "openngc"
NEBULA_SOURCES = (
    HASH,
    GREEN,
    BOZZETTO_2017,
    MAGGI_2019,
    BICA_2020_NEBULAE,
    BICA_2008_NEBULAE,
    WISE_HII,
    WANG_2025,
    VAN_DEN_BERGH,
    VAN_DEN_BERGH_HERBST,
    MAGAKIAN,
    REIPURTH,
    SHARPLESS,
    RCW,
    LYNDS_BRIGHT,
    CEDERBLAD,
    LYNDS_DARK,
    BARNARD,
    DOBASHI,
    OPENNGC_NEBULAE,
)
NEBULA_NAME_SOURCES = (
    HASH,
    GREEN,
    BOZZETTO_2017,
    MAGGI_2019,
    BICA_2020_NEBULAE,
    BICA_2008_NEBULAE,
    VAN_DEN_BERGH,
    REIPURTH,
    SHARPLESS,
    RCW,
    LYNDS_BRIGHT,
    CEDERBLAD,
    BARNARD,
    LYNDS_DARK,
    VAN_DEN_BERGH_HERBST,
    MAGAKIAN,
    WISE_HII,
    WANG_2025,
    DOBASHI,
    OPENNGC_NEBULAE,
)
# The pass order, with Magakian's points (to 1 s and 1″) before van den
# Bergh's (l and b to 0.1°, a median 2.4′ from Magakian's).
_BEFORE_VAN_DEN_BERGH = NEBULA_SOURCES.index(VAN_DEN_BERGH)
NEBULA_POSITION_SOURCES = (
    *NEBULA_SOURCES[:_BEFORE_VAN_DEN_BERGH],
    MAGAKIAN,
    *(s for s in NEBULA_SOURCES[_BEFORE_VAN_DEN_BERGH:] if s != MAGAKIAN),
)
# The nebula catalogues that only add values to the nebulae of those above
# (`nebulae/values.py`): distances, sizes and brightness.
REID_2019 = "reid-2019"
SHEN_2025 = "shen-2025"
RANASINGHE_LEAHY_2022 = "ranasinghe-leahy-2022"
ZUCKER_2020 = "zucker-2020"
ZUCKER_2019 = "zucker-2019"
FREW_2016 = "frew-2016"
DENG_2026 = "deng-2026"
TYLENDA_2003 = "tylenda-2003"
ACKER_1992 = "acker-1992"
NEBULA_VALUE_SOURCES = (
    REID_2019,
    SHEN_2025,
    RANASINGHE_LEAHY_2022,
    ZUCKER_2020,
    ZUCKER_2019,
    FREW_2016,
    DENG_2026,
    TYLENDA_2003,
    ACKER_1992,
)
# The exoplanet catalogues, in their source order.
EXOPLANET_SOURCES = (
    "nasa-exoplanet-archive",
    "exoplanet-eu",
    "open-exoplanet-catalogue",
)

# A catalogue number names nothing that the Hipparcos designation or the Gaia
# id does not. Other catalogues (Gliese, Wolf, Kepler, variable stars) give
# the names that people use. An RE2 and Python pattern.
CATALOGUE_NUMBER = (
    r"^(HR|HDE?|HIP|HIC|SAO|PPM|BD|CD|CPD|TYC|UCAC\d|GSC\d?|IRAS|2MASS\w?)"
    r"\s*[-+]?[\dJ]"
)
# The place of a Wikidata label that is a catalogue number.
WIKIDATA_CATALOGUE_NUMBER = "wikidata-catalogue-number"
# The place of DR4 astrometry without a 5σ parallax. Hipparcos gives a
# better parallax for these stars.
GAIA_WEAK_ASTROMETRY = "gaia-dr4-weak"
# The place of an LVG diameter at a level fainter than the Holmberg isophote,
# which is no isophotal diameter (`galaxies/sources/lvg.py`).
LVG_BELOW_HOLMBERG = "lvg-below-holmberg"

# The name is the IAU proper name, because the IAU names the stars. Else a
# planet host takes the name of its exoplanet catalogues, because its
# planets' designations come from them. Other stars take the Wikidata label,
# else a Bayer or Flamsteed designation, a WR number, a GCVS name, an HD or
# HIP number, a SIMBAD NAME, SIMBAD's main identifier, a Wikidata label that
# is a catalogue number or the Gaia number, in that order. Each source
# gives its best one. SIMBAD comes before Hipparcos because it knows more
# designations. A catalogue number from Wikidata ("2MASS J0532+8246") beats
# only the Gaia number, which is the last resort. A resolved system takes
# the Wikidata label, else the name of its trees. A galaxy takes its name in
# the galaxy list, else the Wikidata label, else SIMBAD's main identifier or
# its catalogue's name (`galaxies/sources/rows.py`). A cluster or a
# supercluster of galaxies takes the Wikidata label, else the name of its
# catalogues in NAMED_GROUP_SOURCES. A galaxy's or cluster's Wikidata label
# that repeats a SIMBAD designation names nothing (`galaxies/items.py`).
# A group takes the Wikidata label, else the name that its catalogues in
# GROUP_SOURCES give it after its brightest galaxy ("NGC 4697 Group",
# `rows.group_name`). An association of groups takes its name after the
# brightest galaxy of its most luminous group ("M 81 Association"). A nebula
# takes the Wikidata label, else the name of its catalogues in
# NEBULA_NAME_SOURCES: the classic designations before the survey ones.
# A pulsar that SIMBAD does not list takes the name of its pulsar catalogue:
# McGill names the magnetars as people know them. The point of a resolved
# binary pulsar takes the pulsar's name from the star systems.
# An X-ray binary takes the Wikidata label, else its catalogue name, as
# SIMBAD's best name is often its donor's.
# A central black hole takes the Wikidata label, else its name in the paper
# table. A client names a hole with neither after its host.
# A node of a star system is a "binary star" or a "multiple star", also when
# a catalogue gives its point another class. Its members tell what its
# objects are. A point of two stars that is an X-ray binary is an "X-ray
# binary". Any other object takes a specific class of any source: white
# dwarf, brown dwarf, pulsar, binary pulsar, magnetar, galaxy, globular
# cluster, "X-ray binary" for one whose compact object is not known, or black
# hole. The star systems give the class black hole to a held star, and
# GALAXY_BLACK_HOLES to the central black hole of a galaxy. A group that is a
# cluster of galaxies is a "galaxy cluster". A nebula takes the class of the
# catalogue that minted it. The pulsar catalogues come before SIMBAD, which
# knows no binary pulsar or magnetar, and McGill before ATNF, whose twin of a
# magnetar may lack the AXP code. The generic "star", "star cluster" and
# "nebula" of any source come last. STAR_SYSTEMS gives the class of a node
# and of a held star.
# A white-dwarf catalogue gives its confirmed and candidate white dwarfs the
# class `white dwarf` (`constants.stars.white_dwarfs`).
METADATA = TableDef(
    number=None,
    slug="metadata",
    groups=(
        ColumnGroup(
            "name",
            (pa.field("name", pa.string()),),
            (
                "iau-wgsn",
                *EXOPLANET_SOURCES,
                "wikidata",
                STAR_SYSTEMS,
                GALAXY_LITERATURE,
                GALAXY_BLACK_HOLES,
                *GALAXY_SOURCES,
                *CLUSTER_SOURCES,
                *NAMED_GROUP_SOURCES,
                *GROUP_SOURCES,
                KOURKCHI_TULLY_ASSOCIATIONS,
                *X_RAY_BINARIES,
                *NEBULA_NAME_SOURCES,
                "simbad",
                MCGILL_MAGNETARS,
                ATNF_PSRCAT,
                FAST_GPPS,
                WALTON_2022_ULX,
                "hipparcos-2007",
                "hipparcos-1997",
                WIKIDATA_CATALOGUE_NUMBER,
                "gaia-dr4",
            ),
            demoted=(
                Demotion(
                    "wikidata",
                    first_column_matches("name", CATALOGUE_NUMBER),
                    WIKIDATA_CATALOGUE_NUMBER,
                ),
            ),
        ),
        ColumnGroup(
            "class",
            (pa.field("class", pa.string()),),
            (
                STAR_SYSTEMS,
                GALAXY_LITERATURE,
                GALAXY_BLACK_HOLES,
                *GALAXY_SOURCES,
                *GALAXY_CLUSTER_SOURCES,
                *SUPERCLUSTER_SOURCES,
                KOURKCHI_TULLY_ASSOCIATIONS,
                *GROUP_SOURCES,
                *CLUSTER_SOURCES,
                *X_RAY_BINARIES,
                *NEBULA_SOURCES,
                *EXOPLANET_SOURCES,
                MCGILL_MAGNETARS,
                ATNF_PSRCAT,
                FAST_GPPS,
                "simbad",
                WALTON_2022_ULX,
                *WHITE_DWARF_SPECTRA,
                "gaia-dr4",
                "hipparcos-2007",
                "hipparcos-1997",
            ),
            generic=frozenset({"star", "star cluster", "nebula"}),
        ),
    ),
    computed=(
        # The root of the ID's star system. Null for a root and for an ID in
        # no system.
        pa.field("system", pa.int64()),
        # The next level up in the tree of galaxies and clusters: a host
        # galaxy, a cluster, a group or a supercluster. A star of a system
        # reaches its cluster through the system's root.
        pa.field("parent", pa.int64()),
        pa.field("cross_ids", pa.list_(CROSS_ID)),
        # Bit n is set when data table n has a row for the ID.
        pa.field("mask", pa.uint32()),
        # True when the site's object files hold an entry for the ID.
        pa.field("object", pa.bool_()),
        pa.field("alias_target", pa.int64()),
    ),
)

# The catalogue of the keys of the galaxy list.
GALAXY_CATALOGUE = "galaxy"
# An ID with an id of one of these catalogues has an entry in the site's
# object files, which is built from that catalogue.
OBJECT_CATALOGUES = frozenset({"wikidata", "literature", GALAXY_CATALOGUE})

# Every Gaia field of the positionable stars with its error or range, and
# the Hipparcos astrometry and photometry. A group that one catalogue fills
# keeps that catalogue's names. The Gaia groups keep the DR3 names, and a DR3
# column that DR4 does not give is null. The groups after them hold
# metallicities from spectra, then classes, then ages, one catalogue each.
# These catalogues join at each ingest, so they hold no catalogue id in the
# registry. Most join the Gaia rows by DR3 source_id. PASTEL and the GCVS
# also join the Hipparcos rows by HIP number. The age catalogues of bright
# stars join only the Hipparcos rows.
MAGELLANIC_DEPTH = (
    *_fields(pa.string(), "magellanic_cloud", "magellanic_population"),
    pa.field("magellanic_floored", pa.bool_()),
    pa.field("magellanic_warp", pa.float32()),
)

POINT_SOURCE = TableDef(
    number=1,
    slug="point-source",
    groups=(
        # ICRS at `epoch` (Julian year): deg, errors in mas (ra_error is on
        # ra·cos dec), parallax in mas, proper motions in mas/yr (pmra is
        # on ra·cos dec). A row of hipparcos-1997 has only a rough ra and dec.
        # SIMBAD's errors are the major axis of its error ellipses.
        ColumnGroup(
            "astrometry",
            (
                *_fields(pa.float64(), "ra", "dec"),
                *_fields(
                    pa.float32(),
                    "ra_error",
                    "dec_error",
                    "parallax",
                    "parallax_error",
                    "pmra",
                    "pmra_error",
                    "pmdec",
                    "pmdec_error",
                    "epoch",
                ),
            ),
            (
                "gaia-dr4",
                "hipparcos-2007",
                GAIA_WEAK_ASTROMETRY,
                *EXOPLANET_SOURCES,
                "simbad",
                "hipparcos-1997",
            ),
            demoted=(Demotion("gaia-dr4", without_parallax, GAIA_WEAK_ASTROMETRY),),
        ),
        # A distance in pc from a paper, a SIMBAD parallax or a distance
        # catalogue, with bounds and their percentiles where published.
        # `distance_method`: `parallax`, `photometric`, `cluster` (of
        # the host cluster), `association` (of the star's association or
        # cloud), `galaxy` (of the host galaxy), `geometric` (parallax with a
        # Galaxy prior), `expansion` (expansion parallax of a nebula),
        # `dynamical` (parallax from a binary's orbit and masses), `model` (a
        # fit to the object), `surface` (the depth of a Magellanic Cloud at
        # the star's position, `sources.magellanic`), or for the distance of
        # the star's system, what gives it (`systems.distance.METHODS`). A
        # value from a paper comes first: it is chosen for that star. The
        # system distance comes next: it is better than any one star's value
        # (`placement`).
        ColumnGroup(
            "distance",
            (
                *_fields(pa.float32(), "distance", "distance_lower", "distance_upper"),
                *_fields(
                    pa.float32(),
                    "distance_lower_percentile",
                    "distance_upper_percentile",
                ),
                pa.field("distance_method", pa.string()),
            ),
            (
                "literature",
                STAR_SYSTEMS,
                *X_RAY_BINARIES,
                "simbad-parallax",
                "reyle-2021",
                "ultracoolsheet",
                "hunt-reffert-2024",
                "magellanic-clouds",
            ),
        ),
        # What a `surface` distance rests on (`sources.magellanic`): the Cloud
        # (`lmc`, `smc`), the population whose surface places the star
        # (`young`, `old`), whether the thickness is the surface's floor (an
        # upper bound), and the share of the depth that the papers of the LMC's
        # warps give (0 none, 1 all).
        ColumnGroup(
            "magellanic_depth",
            MAGELLANIC_DEPTH,
            ("magellanic-clouds",),
        ),
        ColumnGroup(
            "gaia_photometry",
            (
                *_fields(
                    pa.float32(),
                    "phot_g_mean_mag",
                    "phot_bp_mean_mag",
                    "phot_rp_mean_mag",
                    "phot_g_mean_flux_over_error",
                    "phot_bp_mean_flux_over_error",
                    "phot_rp_mean_flux_over_error",
                    "phot_bp_rp_excess_factor",
                ),
                pa.field("phot_variable_flag", pa.string()),
            ),
            ("gaia-dr4",),
        ),
        # From the Hipparcos catalogue of 1997 (I/239): magnitudes in mag,
        # sp_type as published.
        ColumnGroup(
            "hipparcos_photometry",
            (
                *_fields(
                    pa.float32(),
                    "hp_mag",
                    "hp_mag_error",
                    "v_mag",
                    "b_v",
                    "b_v_error",
                    "v_i",
                    "v_i_error",
                ),
                pa.field("sp_type", pa.string()),
            ),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        # Compiled by SIMBAD from the literature: B, V and Gaia G in mag, the
        # spectral type as SIMBAD gives it, and SIMBAD's object type. Every
        # SIMBAD row has an object type, so the source column marks the stars
        # that SIMBAD lists. The system columns hold the types that the star
        # takes from its SIMBAD system.
        ColumnGroup(
            "simbad_photometry",
            (
                *_fields(pa.float32(), "simbad_b_mag", "simbad_v_mag", "simbad_g_mag"),
                pa.field("simbad_sp_type", pa.string()),
                pa.field("simbad_otype", pa.string()),
                pa.field("simbad_system_sp_type", pa.string()),
                pa.field("simbad_system_otype", pa.string()),
            ),
            ("simbad",),
        ),
        ColumnGroup(
            "rvs",
            (
                *_fields(pa.float32(), "radial_velocity", "radial_velocity_error"),
                pa.field("rv_nb_transits", pa.int16()),
                *_fields(
                    pa.float32(),
                    "rv_expected_sig_to_noise",
                    "vbroad",
                    "vbroad_error",
                    "grvs_mag",
                    "grvs_mag_error",
                ),
            ),
            ("gaia-dr4",),
        ),
        # Lower and upper are the 16th and 84th percentiles.
        ColumnGroup(
            "gspphot",
            (
                *_fields(
                    pa.float32(),
                    *(
                        f"{name}_gspphot{bound}"
                        for name in (
                            "teff",
                            "radius",
                            "logg",
                            "mh",
                            "distance",
                            "azero",
                            "ag",
                            "ebpminrp",
                        )
                        for bound in ("", "_lower", "_upper")
                    ),
                ),
                pa.field("libname_gspphot", pa.string()),
            ),
            ("gaia-dr4",),
        ),
        # ESP-HS of the hot stars, from DR4 `ap_hot`: Teff in K and log g in
        # log(cm/s²).
        ColumnGroup(
            "esphs",
            _fields(pa.float32(), "teff_esphs", "logg_esphs"),
            ("gaia-dr4",),
        ),
        # What a star's size was measured at, above the model radii. A paper's
        # radius in solar radii, and JMDC's angular diameter in mas, which the
        # reader takes to a radius at the star's distance.
        ColumnGroup(
            "paper_radius",
            (pa.field("radius_literature", pa.float32()),),
            ("literature",),
        ),
        ColumnGroup(
            "angular_diameter",
            (
                pa.field("angular_diameter", pa.float32()),
                pa.field("angular_diameter_count", pa.int16()),
            ),
            ("jmdc",),
        ),
        # A paper's Teff in K and log g in log(cm/s²) with the 1σ error, and
        # its mass in M☉ with the lower and upper bound. Gaia fits no white
        # dwarf, so the Teff and log g are for white dwarfs.
        *(
            ColumnGroup(
                f"paper_{name}",
                _fields(pa.float32(), f"{name}_literature", f"{name}_literature_error"),
                ("literature",),
            )
            for name in ("teff", "logg")
        ),
        ColumnGroup(
            "paper_mass",
            _fields(
                pa.float32(),
                "mass_literature",
                "mass_literature_lower",
                "mass_literature_upper",
            ),
            ("literature",),
        ),
        # A paper's age in Gyr with the lower and upper bound. A range has
        # bounds and no value, and a limit has one bound. `age_literature_system`
        # is true where the age is the age of the star's system.
        ColumnGroup(
            "paper_age",
            (
                *_fields(
                    pa.float32(),
                    "age_literature",
                    "age_literature_lower",
                    "age_literature_upper",
                ),
                pa.field("age_literature_system", pa.bool_()),
            ),
            ("literature",),
        ),
        # A paper's optical magnitude of a neutron star that Gaia does not see,
        # in the band and system that the paper prints (the system null where
        # it names none): the value with its 1σ error, or for a variable
        # source the middle of its brightest and faintest detections.
        ColumnGroup(
            "paper_mag",
            (
                *_fields(
                    pa.float32(),
                    "mag_literature",
                    "mag_literature_error",
                    "mag_literature_brightest",
                    "mag_literature_faintest",
                ),
                *_fields(pa.string(), "mag_literature_band", "mag_literature_system"),
            ),
            ("literature",),
        ),
        # A paper's estimates from empirical relations
        # (`constants/stars/relations.py`), each with the bounds of its 68%
        # interval: Teff in K, luminosity in nominal solar luminosities,
        # radius in nominal solar radii, mass in M☉.
        *(
            ColumnGroup(
                f"relation_{name}",
                _fields(
                    pa.float32(),
                    *(f"{name}_relation{bound}" for bound in ("", "_lower", "_upper")),
                ),
                ("literature",),
            )
            for name in ("teff", "luminosity", "radius", "mass")
        ),
        # FLAME, from the GSP-Phot temperature and the G luminosity.
        ColumnGroup("flame", _flame(""), ("gaia-dr4",)),
        # FLAME again, from the GSP-Spec parameters of the RVS spectra.
        ColumnGroup("flame_spec", _flame("_spec"), ("gaia-dr4",)),
        # GSP-Spec from the RVS spectra: [M/H] and [Fe/M] in dex, log g in
        # log(cm/s²), and the 58-character DR4 flag chain as published. The
        # calibrated [M/H] and [Fe/H] are DR4's, kept only where
        # `gaia.gspspec_holds`.
        ColumnGroup(
            "gspspec",
            (
                *_fields(
                    pa.float32(),
                    *(
                        f"{name}_gspspec{bound}"
                        for name in ("mh", "fem", "logg")
                        for bound in ("", "_lower", "_upper")
                    ),
                    "mh_gspspec_calibrated",
                    "feh_gspspec_calibrated",
                ),
                pa.field("flags_gspspec", pa.string()),
            ),
            ("gaia-dr4",),
        ),
        # XHIP [Fe/H] (Anderson & Francis 2012). Quality A and B are
        # calibrated, C is not.
        ColumnGroup(
            "xhip_metallicity",
            (
                *_fields(pa.float32(), "feh_xhip", "feh_xhip_error"),
                pa.field("feh_xhip_quality", pa.string()),
            ),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        # PASTEL: the designation, the median [Fe/H] of the star's
        # determinations, their range and number, and the bibcode of each,
        # space-separated.
        ColumnGroup(
            "pastel",
            (
                pa.field("pastel_designation", pa.string()),
                *_fields(
                    pa.float32(), "feh_pastel", "feh_pastel_min", "feh_pastel_max"
                ),
                pa.field("feh_pastel_count", pa.int16()),
                pa.field("pastel_bibcodes", pa.string()),
            ),
            ("gaia-dr4", "hipparcos-2007", "hipparcos-1997"),
        ),
        # APOGEE DR17: the APOGEE id and the named ASPCAP values, [M/H] and
        # [Fe/H] in dex, Teff in K, log g in log(cm/s²), with their errors,
        # and the S/N per pixel.
        ColumnGroup(
            "apogee",
            (
                pa.field("apogee_id", pa.string()),
                *_fields(
                    pa.float32(),
                    *(
                        f"{name}_apogee{suffix}"
                        for name in ("mh", "feh", "teff", "logg")
                        for suffix in ("", "_error")
                    ),
                    "snr_apogee",
                ),
            ),
            ("gaia-dr4",),
        ),
        # The LAMOST DR10 M dwarfs of Zhang et al. 2025, from the spectrum
        # with the best S/N in i: its LAMOST designation, [M/H] in dex, Teff
        # in K, log g in log(cm/s²), with their errors, the Hα activity flag
        # and the variability or binarity flag (0 none, 1 variable, 2 binary).
        ColumnGroup(
            "lamost",
            (
                pa.field("lamost_id", pa.string()),
                *_fields(
                    pa.float32(),
                    *(
                        f"{name}_lamost{suffix}"
                        for name in ("mh", "teff", "logg")
                        for suffix in ("", "_error")
                    ),
                    "snr_i_lamost",
                ),
                pa.field("activity_lamost", pa.bool_()),
                pa.field("vbflag_lamost", pa.int8()),
            ),
            ("gaia-dr4",),
        ),
        # GCVS 5.1: the designation in SIMBAD's spelling and the variability
        # type as published.
        ColumnGroup(
            "gcvs",
            _fields(pa.string(), "gcvs_name", "vartype_gcvs"),
            ("gaia-dr4", "hipparcos-2007", "hipparcos-1997"),
        ),
        # SPICY (Kuhn et al. 2021): the SPICY number, the YSO class as
        # published and the spectral index of the SED that gives the class.
        ColumnGroup(
            "spicy",
            (
                pa.field("spicy_id", pa.int32()),
                pa.field("class_spicy", pa.string()),
                pa.field("alpha_spicy", pa.float32()),
            ),
            ("gaia-dr4",),
        ),
        # The age catalogues: each age in Gyr with its lower and upper bound,
        # for the stars that the catalogue's authors validate. The sources
        # (`extrasolar/sources/`) state the cuts and what the bounds are.
        # APOKASC-3 (Pinsonneault et al. 2025): the KIC number, the
        # asteroseismic age of a red giant of one known state (`RGB` or `RC`),
        # its sample (`Gold` or `Silver`) and νmax in µHz.
        ColumnGroup(
            "apokasc3",
            (
                pa.field("apokasc3_id", pa.int32()),
                *_ages("apokasc3"),
                *_fields(pa.string(), "state_apokasc3", "category_apokasc3"),
                pa.field("numax_apokasc3", pa.float32()),
            ),
            ("gaia-dr4",),
        ),
        # Xiang & Rix 2022: the LAMOST spectrum and the isochrone age of a
        # subgiant, ∓ its error.
        ColumnGroup(
            "xiang_rix",
            (pa.field("xiang_rix_id", pa.string()), *_ages("xiang_rix")),
            ("gaia-dr4",),
        ),
        # David & Hillenbrand 2015: the age of a B0-F5 star of class IV or V.
        # The median of the posterior with its interval, and the percentage
        # that the interval holds (68 unless the paper flags it). Below the
        # main sequence: the interpolated age, with no bounds.
        ColumnGroup(
            "david_hillenbrand",
            (
                *_ages("david_hillenbrand"),
                pa.field("age_david_hillenbrand_interval", pa.int8()),
                pa.field("age_david_hillenbrand_interpolated", pa.bool_()),
            ),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        # Mamajek & Hillenbrand 2008: the activity age of an F7-K2 dwarf, with
        # the B − V and log R'HK that it is from. The table prints no error.
        ColumnGroup(
            "mamajek_hillenbrand",
            _fields(
                pa.float32(),
                "age_mamajek_hillenbrand",
                "bv_mamajek_hillenbrand",
                "rhk_mamajek_hillenbrand",
            ),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        # Stock et al. 2018: the age of a giant in its more probable stage
        # (`RGB` or `HB`), the mode with its 1σ limits, and that stage's
        # probability.
        ColumnGroup(
            "stock",
            (
                *_ages("stock"),
                pa.field("stage_stock", pa.string()),
                pa.field("stage_probability_stock", pa.float32()),
            ),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        # Casagrande et al. 2011: the BaSTI expectation age of an F, G or K
        # dwarf with its 16% and 84% ages, where the paper calls the age good.
        ColumnGroup(
            "casagrande",
            _ages("casagrande"),
            ("hipparcos-2007", "hipparcos-1997"),
        ),
        ColumnGroup(
            "astrometric_quality",
            (
                pa.field("ruwe", pa.float32()),
                # DR4 adds bits for acceleration and NSS models, up to 6175.
                pa.field("astrometric_params_solved", pa.int16()),
                *_fields(
                    pa.float32(),
                    "astrometric_excess_noise",
                    "astrometric_excess_noise_sig",
                ),
                pa.field("visibility_periods_used", pa.int16()),
                pa.field("ipd_frac_multi_peak", pa.int8()),
                pa.field("ipd_gof_harmonic_amplitude", pa.float32()),
                pa.field("duplicated_source", pa.bool_()),
                *_fields(
                    pa.float32(),
                    "nu_eff_used_in_astrometry",
                    "pseudocolour",
                    "pseudocolour_error",
                ),
                pa.field("unreliable_astrometry", pa.bool_()),
            ),
            ("gaia-dr4",),
        ),
        # The class tags of Gaia DR4 as published: the spectral type tag of
        # ESP-ELS with its quality (1 best to 6, 0 for a golden carbon star,
        # 7 for a tag set from a GSP-Phot Teff over 7,500 K), the ESP-HS
        # flags, and the emission-line class with its flag.
        ColumnGroup(
            "gaia_classification",
            (
                pa.field("non_single_star", pa.int16()),
                *_fields(pa.bool_(), "in_qso_candidates", "in_galaxy_candidates"),
                *_fields(
                    pa.float32(),
                    "classprob_dsc_combmod_quasar",
                    "classprob_dsc_combmod_galaxy",
                    "classprob_dsc_combmod_star",
                ),
                *_fields(
                    pa.string(),
                    "spectraltype_espels",
                    "flags_espels_spectraltype",
                    "flags_esphs",
                    "classlabel_espels",
                    "classlabel_espels_flag",
                ),
            ),
            ("gaia-dr4",),
        ),
        ColumnGroup(
            "gaia_products",
            _fields(
                pa.bool_(),
                "has_xp_continuous",
                "has_xp_sampled",
                "has_rvs",
                "has_epoch_photometry",
                "has_epoch_rv",
            ),
            ("gaia-dr4",),
        ),
        # The star as an exoplanet catalogue gives it: its name there, the
        # distance (pc) with its larger error, V, G and K magnitudes, its
        # spectral type and SIMBAD type. The distance places a star that
        # neither a 5σ parallax nor the distance group places.
        ColumnGroup(
            "host_star",
            (
                pa.field("host_name", pa.string()),
                *_fields(
                    pa.float32(),
                    "host_distance",
                    "host_distance_error",
                    "host_v_mag",
                    "host_g_mag",
                    "host_k_mag",
                ),
                pa.field("host_spectral_type", pa.string()),
                pa.field("host_simbad_otype", pa.string()),
            ),
            EXOPLANET_SOURCES,
        ),
        # True where a spectrum confirms a white dwarf: the star is real, so
        # its parallax places it also when its astrometry fails the cut
        # against spurious stars.
        ColumnGroup(
            "white_dwarf_spectrum",
            (pa.field("white_dwarf_spectrum", pa.bool_()),),
            WHITE_DWARF_SPECTRA,
        ),
        # The values of the star in the exoplanet catalogues, each from the
        # first catalogue that has it: Teff (K), radius and mass (solar),
        # metallicity (dex), log g (cgs) and age (Gyr). The radius has its
        # larger error, which tells whether a card can show it.
        *(
            ColumnGroup(
                name,
                _fields(pa.float32(), name, *HOST_ERRORS.get(name, ())),
                EXOPLANET_SOURCES,
            )
            for name in HOST_VALUES
        ),
        # A star of a resolved system whose own spectral type is the
        # composite type of its system. That type moves to the System row,
        # and the star takes `member_spectral_type`, its type in the trees.
        # Null: no type of its own.
        ColumnGroup(
            "member",
            (
                pa.field("composite_moved", pa.bool_()),
                pa.field("member_spectral_type", pa.string()),
            ),
            (STAR_SYSTEMS,),
        ),
    ),
)

# Point source holds these names, so the orbit solution's astrometry takes the
# suffix `_nss`. A column of a source feeds every table that has its name.
NSS_ASTROMETRY = {
    name: name.replace(base, f"{base}_nss")
    for base in ("ra", "dec", "parallax", "pmra", "pmdec")
    for name in (base, f"{base}_error")
}

# One Gaia DR4 orbit solution per star (nss_two_body_orbit) and the masses of
# its two stars (nss_masses). Some columns keep their DR3 names
# (gaia_orbits.PUBLISHED). Units as published: angles in deg, times in d
# (t_periastron and the eclipse times from J2017.5), semi-major axis and
# Thiele-Innes A, B, F, G in mas. `corr_vec` is the published correlation
# vector with its NaN entries. `mass_function`, `n_significant_periods` and
# `highest_peaks_ratio` are the published two-value arrays: the first value is
# for the first model of the radial velocities, the second for the model of its
# residuals (DR4 documentation 11.5.7). The second is NaN or 0 when there is no
# second model. A value is float32 when float32 rounding stays under 1% of each
# published error, else float64.
BINARY_ORBIT = TableDef(
    number=2,
    slug="binary-orbit",
    groups=(
        ColumnGroup(
            "orbit",
            (
                pa.field("solution_id", pa.uint64()),
                pa.field("nss_solution_type", pa.string()),
                pa.field("original_solution_types", pa.list_(pa.string())),
                pa.field("subtype", pa.string()),
                pa.field(NSS_ASTROMETRY["ra"], pa.float64()),
                pa.field(NSS_ASTROMETRY["ra_error"], pa.float32()),
                pa.field(NSS_ASTROMETRY["dec"], pa.float64()),
                *_fields(
                    pa.float32(),
                    *(
                        NSS_ASTROMETRY[name]
                        for name in (
                            "dec_error",
                            "parallax",
                            "parallax_error",
                            "pmra",
                            "pmra_error",
                            "pmdec",
                            "pmdec_error",
                        )
                    ),
                    *(
                        f"{element}_thiele_innes{suffix}"
                        for element in "abfg"
                        for suffix in ("", "_error")
                    ),
                ),
                pa.field("period", pa.float64()),
                *_fields(
                    pa.float32(),
                    "period_error",
                    *(
                        f"{name}{suffix}"
                        for name in (
                            "t_periastron",
                            "eccentricity",
                            "center_of_mass_velocity",
                            "semi_amplitude_primary",
                            "semi_amplitude_secondary",
                            "mass_ratio",
                            "fill_factor_primary",
                            "fill_factor_secondary",
                        )
                        for suffix in ("", "_error")
                    ),
                ),
                pa.field("inclination", pa.float64()),
                *_fields(
                    pa.float32(),
                    "inclination_error",
                    "arg_periastron",
                    "arg_periastron_error",
                    "pos_ascending_node",
                    "pos_ascending_node_error",
                    "semi_major_axis",
                    "semi_major_axis_error",
                ),
                pa.field("temperature_ratio", pa.float64()),
                pa.field("temperature_ratio_error", pa.float32()),
                pa.field("temperature_ratio_definition", pa.int8()),
                *_fields(
                    pa.int32(),
                    *(
                        f"{kind}_n_{good}obs_{side}"
                        for kind, side in (
                            ("astrometric", "al"),
                            ("rv", "primary"),
                            ("rv", "secondary"),
                        )
                        for good in ("", "good_")
                    ),
                    "phot_g_n_obs",
                    "phot_g_n_good_obs",
                ),
                pa.field("bit_index", pa.uint32()),
                pa.field("corr_vec", pa.list_(pa.float32())),
                *_fields(
                    pa.float32(),
                    "obj_func",
                    "goodness_of_fit",
                    "efficiency",
                    "significance",
                ),
                pa.field("flags", pa.uint64()),
                *_fields(
                    pa.float32(),
                    "conf_spectro_period",
                    "r_pole_sum",
                    "r_l1_point_sum",
                    "r_spher_sum",
                    "ecl_time_primary",
                    "ecl_time_secondary",
                    "ecl_dur_primary",
                    "ecl_dur_secondary",
                    "g_luminosity_ratio",
                    "g_rank",
                    "astrometric_jitter",
                    "astrometric_jitter_error",
                    "bic",
                    "ref_flux_g",
                    "tuwe",
                    "rv_used_in_astrometry",
                    *(
                        f"velocity_scan_angle_{term}{suffix}"
                        for term in ("sine1", "cosine1", "sine2", "cosine2")
                        for suffix in ("", "_error")
                    ),
                    "f_statistics",
                    "sb2_orth_corr_coeff",
                    "bootstrap_probability",
                    *(
                        f"temperature_{side}{suffix}"
                        for side in ("primary", "secondary")
                        for suffix in ("", "_error")
                    ),
                    "bp_rank",
                    "rp_rank",
                    "flux_factor_cms_vim_error",
                    "esinw_error",
                    "ecosw_error",
                ),
                *_fields(
                    pa.float64(),
                    "flux_factor_cms_vim",
                    "largest_gap_in_phase",
                    "esinw",
                    "ecosw",
                ),
                pa.field("tuwe_uncertainty_rescaled", pa.bool_()),
                pa.field("rv_used", pa.int16()),
                *_fields(
                    pa.int32(),
                    "n_sucessive_empty_bins",
                    "n_edge_observations",
                ),
                *_fields(
                    pa.list_(pa.float32()), "mass_function", "highest_peaks_ratio"
                ),
                pa.field("n_significant_periods", pa.list_(pa.int32())),
            ),
            ("gaia-dr4",),
        ),
        # Masses in solar masses, bounds at the 16th and 84th percentiles. The
        # flux ratio is the secondary over the primary in G.
        ColumnGroup(
            "masses",
            (
                *_fields(
                    pa.float32(),
                    *(
                        f"{name}{bound}"
                        for name in ("m1", "m2", "fluxratio")
                        for bound in ("", "_lower", "_upper")
                    ),
                    "exoplanet_candidate_hrd_proba",
                    "lowmass_candidate_hrd_proba",
                ),
                *_fields(pa.string(), "combination_method", "m1_ref", "flag"),
                pa.field("mass_correlations", pa.list_(pa.float32())),
            ),
            ("gaia-dr4",),
        ),
    ),
)

# A direct member of a system node: a star (a point that holds one star), a
# system (an inner node), a held star or an entry. A held star and an entry
# have no point of their own: they are inside their node's point or known
# from a catalogue only. A held star has an ID and a System row, an entry has
# neither. `letter` is its component letter, `inner` the inner pair of an
# entry inside a point ("Ca" in "Cab"). The values are those of the catalogue
# that `source` names:
# V and G in mag, mass in solar masses, and the orbit about the node's
# primary: separation and semi-major axis in arcsec, position angle in deg,
# period in d. `known` says how the member is known (spectroscopic,
# eclipsing, astrometric orbit, visual, common proper motion and so on).
# `ids` are the catalogue ids of an entry.
SYSTEM_MEMBER = pa.struct(
    [
        pa.field("id", pa.int64()),
        pa.field("kind", pa.string()),
        pa.field("letter", pa.string()),
        pa.field("inner", pa.string()),
        pa.field("label", pa.string()),
        pa.field("source", pa.string()),
        pa.field("spectral_type", pa.string()),
        pa.field("v_mag", pa.float32()),
        pa.field("g_mag", pa.float32()),
        pa.field("mass", pa.float32()),
        pa.field("separation", pa.float64()),
        pa.field("position_angle", pa.float32()),
        pa.field("period", pa.float64()),
        pa.field("eccentricity", pa.float32()),
        pa.field("semi_major_axis", pa.float32()),
        pa.field("known", pa.list_(pa.string())),
        pa.field("ids", pa.list_(CROSS_ID)),
    ]
)
# A source and its citation: a key of a paper table, a catalogue's reference
# code, bibcode or note, or a Gaia DR3 solution id.
REFERENCE = pa.struct(
    [pa.field("source", pa.string()), pa.field("reference", pa.string())]
)
# The orbit of a pair: member `second` about member `first`, by their places
# in the node's `members`, ready to draw. A point of three stars holds a pair
# of two of them. The scene's elements are on the ecliptic and equinox of J2000, as for the
# planets: a in AU, angles in deg, the mean motion n in deg/d, the mean
# anomaly ma at `epoch` (JD), and `phase`, where ma comes from: periastron,
# eclipse, osculating or assumed. The sky's elements are on the plane of the
# sky (`frame`): P in d, a in AU and arcsec, ω the second member's, Ω either
# node where `node_ascending` is false, the periastron time in JD.
# `barycentre` is the place of the barycentre on the line from the first
# member to the second, as a share of their separation. With no mass ratio it
# is 0 and `centre` is "primary": the first member stays at the centre. Each
# element names its source. `assumed` and `computed` list the elements that a
# rule fills or that other values give, as in the planets table.
SYSTEM_ORBIT = pa.struct(
    [
        *_fields(pa.int8(), "first", "second"),
        *_fields(pa.float64(), "a", "e", "i", "om", "w", "ma", "n", "epoch"),
        pa.field("phase", pa.string()),
        *_fields(
            pa.float64(),
            "period",
            "semi_major_axis",
            "semi_major_axis_arcsec",
            "eccentricity",
            "inclination",
            "node",
        ),
        pa.field("node_ascending", pa.bool_()),
        *_fields(pa.float64(), "arg_periastron", "periastron_time", "barycentre"),
        *_fields(
            pa.string(),
            "centre",
            "mass_ratio_source",
            "period_source",
            "semi_major_axis_source",
            "eccentricity_source",
            "inclination_source",
            "node_source",
            "arg_periastron_source",
            "epoch_source",
        ),
        pa.field("assumed", pa.list_(pa.string())),
        pa.field("computed", pa.list_(pa.string())),
        pa.field("references", pa.list_(REFERENCE)),
    ]
)
# The values of a held star, each with its source: solar masses, nominal
# solar radii, K, dex, log(cm/s²), Gyr.
# - `host_radius` is the first radius of a planet catalogue, with its larger
#   error, also when a paper gives `radius`: a transit host takes it first.
# - `v_mag` and `g_mag` are its member's: the export reads them for the star
#   families, which should not read every member.
# - `dark` is true for a dark companion of a Gaia orbit and for a black hole:
#   it has none of its point's light. `dominant` is true for the first member
#   of a point that dominates the point's light, dark members left out
#   (`host_stars.dominates`): the point's measurements are then its own. The
#   ingest decides it, as the members' own V and mass codes are not here.
# - `class_basis` is what the class of a black hole rests on
#   (`constants.stars.black_holes`): `candidate` for its Gaia orbit,
#   `confirmed` for a paper's masses, which `references` cites, or the
#   `compact_status` of an X-ray binary's. Null for a star and a neutron star.
# - `assumed` lists the values that a rule fills: `mass` when it is the
#   middle of the mass range of an X-ray binary's compact object.
SYSTEM_STAR = pa.struct(
    [
        pa.field("mass", pa.float32()),
        pa.field("mass_source", pa.string()),
        pa.field("radius", pa.float32()),
        pa.field("radius_source", pa.string()),
        pa.field("host_radius", pa.float32()),
        pa.field("host_radius_error", pa.float32()),
        pa.field("host_radius_source", pa.string()),
        pa.field("teff", pa.float32()),
        pa.field("teff_source", pa.string()),
        pa.field("metallicity", pa.float32()),
        pa.field("metallicity_source", pa.string()),
        pa.field("logg", pa.float32()),
        pa.field("logg_source", pa.string()),
        pa.field("age", pa.float32()),
        pa.field("age_source", pa.string()),
        pa.field("spectral_type", pa.string()),
        pa.field("spectral_type_source", pa.string()),
        pa.field("references", pa.list_(REFERENCE)),
        pa.field("v_mag", pa.float32()),
        pa.field("g_mag", pa.float32()),
        pa.field("dominant", pa.bool_()),
        pa.field("class_basis", pa.string()),
        pa.field("dark", pa.bool_()),
        pa.field("assumed", pa.list_(pa.string())),
    ]
)
# A node of a whole system, in the root's row.
SYSTEM_NODE = pa.struct(
    [
        pa.field("id", pa.int64()),
        pa.field("parent", pa.int64()),
        pa.field("point", pa.bool_()),
        pa.field("stars", pa.int32()),
        pa.field("class", pa.string()),
        pa.field("label", pa.string()),
    ]
)

# A node of a star system: a point that holds two or more stars, a resolved
# system, which has no point of its own, or a held star, a star with no point
# of its own. A point keeps its ID. A resolved system and a held star have an
# ID of this table, with the cell of the position of the primary point of
# their node. `depth` is 0 at the root, and `stars` counts the stars below the
# node: 1 for a held star only. `ra` and `dec` are the ICRS position of the
# primary point at sky.GAIA_EPOCH, in deg. `label` holds the component letters ("AB",
# "Ab"), `spectral_type` the composite type of the stars, `evidence` the
# source that shows that a point holds several stars, `sources` the trees
# that list the node, first in source order. The links to other IDs come once
# every ID is minted: `parent` (null at the root), `root`, `primary`,
# `members` and, in the root's row, `tree`, every node of the system.
# `distance` is the distance of the primary point in pc, else the system
# distance that it takes. A held star has the values of its node. With `ra`
# and `dec` it places a row that has no Point source row. The root of a
# system with a shared distance also says what the distance rests on, so a
# client can qualify and credit it (`systems.distance.BASIS`, with the ID of
# the star of the paper in `distance_paper`). A pair, a node of two members
# or a point of three stars, has its `orbit` when one can be drawn
# (`systems.drawn`). A held star has its values in `star`.
SYSTEM = TableDef(
    number=SYSTEM_TABLE,
    slug="system",
    groups=(
        ColumnGroup(
            "tree",
            (
                pa.field("point", pa.bool_()),
                pa.field("depth", pa.int16()),
                pa.field("stars", pa.int32()),
                *_fields(pa.float64(), "ra", "dec"),
                *_fields(pa.string(), "label", "spectral_type", "evidence"),
                pa.field("sources", pa.list_(pa.string())),
            ),
            (STAR_SYSTEMS,),
        ),
    ),
    computed=(
        *_fields(pa.int64(), "parent", "root", "primary"),
        pa.field("distance", pa.float64()),
        pa.field("distance_method", pa.string()),
        pa.field("distance_paper", pa.int64()),
        pa.field("distance_sources", pa.list_(pa.string())),
        pa.field("members", pa.list_(SYSTEM_MEMBER)),
        pa.field("tree", pa.list_(SYSTEM_NODE)),
        pa.field("orbit", SYSTEM_ORBIT),
        pa.field("star", SYSTEM_STAR),
    ),
)


def _bounded(name: str) -> tuple[pa.Field, ...]:
    return _fields(pa.float32(), name, f"{name}_lower", f"{name}_upper")


# Disc placements credit the selected orientation and warp.
DEPTH_CREDITS = _fields(
    pa.string(), "depth_pa", "depth_tilt", "depth_side", "depth_rings"
)
# Comoving pc. The methods disc, halo and surface indicate modelled depths.
ADOPTED_DISTANCE = (
    *_fields(pa.float64(), "adopted_distance", "adopted_distance_error"),
    pa.field("adopted_method", pa.string()),
)
# The IDs of the members of a cluster, an association or a group, and the
# satellites and star clusters of a galaxy. A member's parent is the row. A
# Galaxy group row also lists the satellites of its member galaxies.
MEMBERS = pa.field("members", pa.list_(pa.int64()))


def _redshift_limit(merged: Mapping[str, pa.Array]) -> np.ndarray:
    return distance.redshift_limit(
        merged["distance_modulus"].cast(pa.float64()).to_numpy(zero_copy_only=False),
        merged["distance_modulus_error"]
        .cast(pa.float64())
        .to_numpy(zero_copy_only=False),
        merged["measured_distance_method"],
    )


# A galaxy. Its point is one chosen place inside it; the Milky Way's point is
# Sgr A*. `ra` and `dec` are the ICRS position of the point at
# sky.GAIA_EPOCH, in deg. `distance` is from the Sun to the point, in pc,
# with its 1σ bounds. `distance_method` is `dynamical`: the orbits of stars
# about the central black hole, in angle and in velocity.
#
# `z` is the published redshift with its 1σ error, `z_frame` is
# `heliocentric` or `cmb`, and `z_technique` is the method that the source
# names. A redshift above the one that the measured distance allows
# (`distance.redshift_limit`) is of another galaxy, so it is left out.
# `distance_modulus` is a luminosity distance from one method, in mag
# with its 1σ error. The method of the best rank wins across the sources
# (`Ranking`).
# `measured_distance_method` is a method of `galaxies/distance.py` or of the
# catalogue's own list, `measured` when the catalogue names none.
# `measured_distance_reference` is the paper that the catalogue cites for the
# distance, null for none.
#
# W1 (WISE 3.4 µm), V, 2MASS Ks and total B are in Vega mag, g and r in AB
# mag. Each band is a group of its own. The brightness sets how far away the
# point stays drawn (`gx` tree), and g − r sets its colour. The Milky Way's W1
# and r are absolute magnitudes at the distance of its point, and its g is r
# plus the published g − r. A paper's magnitudes of a catalogued galaxy are
# apparent, and its g − r gives the other band of g and r. `w1_partial` marks
# a W1 that misses part of the light: HECATE's forced photometry of a point
# source or of a D25 semi-major axis of 1′ or more, NED-LVS's AllWISE W1 of a
# diameter of 1.5′ or more, and an AllWISE profile fit of a resolved source
# (`galaxies/sources/allwise.py`). `ks_estimated` marks an LVG Ks that the
# catalogue estimates from B and the type.
#
# `diameter` is the major axis in arcmin, and `diameter_definition` is what
# it measures (`galaxies/sources/rows.py`): `d25` (HECATE, NED-LVS's plates),
# `d25-r` (NED-LVS's Siena Galaxy Atlas and SDSS), `total-ks` (NED-LVS's
# 2MASS), `holmberg` and `below-holmberg` (the LVG), `half-light` (the LVDB,
# DESI's Tractor profile). `axis_ratio` is b/a. `position_angle` is east of
# north and `inclination` is from face-on, in deg. `morphological_type` is a
# revised Hubble type as published, or an LVG dwarf class (Ir, Im, BCD, Tr,
# Sph, dE ...). `disc_axis_ratio` and `disc_position_angle` are the outer-disc
# isophotes of Salo et al. 2015 at 3.6 µm. The axis ratio is there only where
# the paper flags a reliable inclination (`ok`). `moment_axis_ratio` and
# `moment_position_angle` are the second moments of the light in the Siena
# Galaxy Atlas, where it measured them. `kinematic_inclination` and
# `kinematic_position_angle` are the mean tilted rings of an HI velocity
# field. The angle is that of the receding side. `bulge_share` is B/T of a
# 3.6 µm model of Salo et al. 2015, 0 for a model with no bulge.
# `bulge_sersic_index` is the bulge's Sérsic n, `bulge_radius_ratio` its
# half-light radius over the disc's scale length, and `bulge_fit_quality` the
# paper's quality flag of the model, 3 to 5 (5 the most reliable).
# `near_side` is the direction on the sky (deg east of north) of the side of
# the disc nearer to us. `near_side_inferred` is true where the source infers
# it from the rotation and the winding of the arms, and false where it
# measures the dust there: its lanes, or the reddening of what lies behind it.
#
# The masses are in solar masses. `total_mass` is the mass inside the radius
# where the mean density is 200 times the critical density.
# `star_formation_rate` is in solar masses per year. `*_lower` and `*_upper`
# are the bounds that the source prints. A value of the galaxy list is a
# paper's, and the galaxy's object entry cites it by group.
#
# The kind values are catalogue flags and classes. The first source with a
# value wins. Expert classifications come before the machine votes of Galaxy
# Zoo DESI. `bar` is a bar of SAB or stronger. `ring` is an inner, outer or
# nuclear ring or pseudoring. `interacting` is a tidal feature or a merger
# vote. `in_void` is a galaxy in a cosmic void. `activity_class` is the
# optical class of the nucleus: `seyfert-<type>` (1, 1.9, 2 ...), `seyfert`
# for a Seyfert of no type, or `liner`. `radio_class` is the class of a
# radio-loud nucleus. A radio galaxy is `fr-i`, `fr-ii` (Fanaroff-Riley) or
# `radio-galaxy` (no FR class). A blazar is `bl-lac`, `fsrq` or `blazar` (of
# uncertain type). A catalogue gives a source one of these classes, so they
# share one column. A radio galaxy of an earlier catalogue then blocks the
# blazar class of a later one. A `blazar` ranks after the other classes.
# `dwarf_sample` is the LVDB table of a dwarf (`dwarf_mw`, `dwarf_m31`,
# `dwarf_local_field`, `dwarf_local_field_distant`), and `absolute_v_mag` is
# its absolute V.
REDSHIFT = TableDef(
    number=REDSHIFT_TABLE,
    slug="redshift",
    groups=(
        ColumnGroup(
            "position",
            _fields(pa.float64(), "ra", "dec"),
            (GALAXY_LITERATURE, *GALAXY_SOURCES),
        ),
        ColumnGroup(
            "distance",
            (
                *_fields(pa.float64(), "distance", "distance_lower", "distance_upper"),
                pa.field("distance_method", pa.string()),
            ),
            (GALAXY_LITERATURE,),
        ),
        ColumnGroup(
            "redshift",
            (
                pa.field("z", pa.float64()),
                pa.field("z_error", pa.float32()),
                *_fields(pa.string(), "z_frame", "z_technique"),
            ),
            GALAXY_SOURCES,
            bound=Bound("measured_distance", _redshift_limit),
        ),
        ColumnGroup(
            "measured_distance",
            (
                *_fields(pa.float32(), "distance_modulus", "distance_modulus_error"),
                *_fields(
                    pa.string(),
                    "measured_distance_method",
                    "measured_distance_reference",
                ),
            ),
            (LVDB, LVG, COSMICFLOWS_4, NED_LVS, HECATE),
            ranking=Ranking(
                method_rank("measured_distance_method"), "distance_modulus_error"
            ),
            # HECATE's is a cluster-membership distance: a galaxy's own
            # measurement stands before it.
            last_resort=(HECATE,),
        ),
        # A W1 that is not partial wins before the source order. AllWISE is
        # for the galaxies that only SDSS holds.
        ColumnGroup(
            "w1",
            (
                *_fields(pa.float32(), "w1_mag", "w1_mag_error"),
                pa.field("w1_partial", pa.bool_()),
            ),
            (
                GALAXY_LITERATURE,
                GALAXY_LITERATURE_CLAIMS,
                HECATE,
                NED_LVS,
                DESI_DR1,
                ALLWISE,
            ),
            best_by="w1_partial",
            last_resort=(ALLWISE,),
        ),
        *(
            ColumnGroup(
                band,
                (*_fields(pa.float32(), f"{band}_mag", f"{band}_mag_error"), *flags),
                sources,
            )
            for band, sources, flags in (
                ("v", (LVDB,), ()),
                (
                    "ks",
                    (HECATE, LVG, NED_LVS),
                    (pa.field("ks_estimated", pa.bool_()),),
                ),
                ("b", (HECATE,), ()),
            )
        ),
        # The g and r of HECATE (SDSS) and DESI (Tractor) are of one survey
        # source, which in a large galaxy is a part of it.
        ColumnGroup(
            "colour",
            _fields(pa.float32(), "g_mag", "r_mag"),
            (GALAXY_LITERATURE, GALAXY_LITERATURE_CLAIMS, SGA_2020, HECATE, DESI_DR1),
        ),
        # HECATE gives the position angle, which the LVG lacks. An isophotal
        # diameter wins over a half-light one, which measures a smaller part
        # of the galaxy (DESI's is 0.39 of HECATE's D25, median of 47,553).
        # An LVG size below the Holmberg isophote is not isophotal:
        # NED-LVS and the LVDB's fitted half-light radius win over it, DESI's
        # does not.
        ColumnGroup(
            "shape",
            (
                *_fields(
                    pa.float32(),
                    "diameter",
                    "axis_ratio",
                    "position_angle",
                    "inclination",
                ),
                pa.field("diameter_definition", pa.string()),
            ),
            (HECATE, LVG, NED_LVS, LVDB, LVG_BELOW_HOLMBERG, DESI_DR1),
            demoted=(
                Demotion(
                    LVG,
                    first_column_matches("diameter_definition", "^below-holmberg$"),
                    LVG_BELOW_HOLMBERG,
                ),
            ),
        ),
        ColumnGroup(
            "morphology",
            (pa.field("morphological_type", pa.string()),),
            (GALAXY_LITERATURE, GALAXY_LITERATURE_CLAIMS, LVG, HECATE),
        ),
        ColumnGroup(
            "disc",
            _fields(pa.float32(), "disc_axis_ratio", "disc_position_angle"),
            (SALO_2015,),
        ),
        ColumnGroup(
            "moments",
            _fields(pa.float32(), "moment_axis_ratio", "moment_position_angle"),
            (SGA_2020,),
        ),
        ColumnGroup(
            "kinematics",
            _fields(pa.float32(), "kinematic_inclination", "kinematic_position_angle"),
            (DE_BLOK_2008, OH_2015),
        ),
        ColumnGroup(
            "near_side",
            (
                pa.field("near_side", pa.float32()),
                pa.field("near_side_inferred", pa.bool_()),
            ),
            (GALAXY_LITERATURE, GALAXY_LITERATURE_CLAIMS, IYE_2019),
        ),
        ColumnGroup(
            "bulge",
            (
                *_fields(
                    pa.float32(),
                    "bulge_share",
                    "bulge_sersic_index",
                    "bulge_radius_ratio",
                ),
                pa.field("bulge_fit_quality", pa.int8()),
            ),
            (SALO_2015,),
        ),
        ColumnGroup(
            "bar",
            (pa.field("bar", pa.bool_()),),
            (
                BUTA_2015,
                HERRERA_ENDOQUI_2015,
                NAIR_ABRAHAM_2010,
                OPENNGC_GALAXIES,
                GALAXY_ZOO_DESI,
            ),
        ),
        ColumnGroup(
            "ring",
            (pa.field("ring", pa.bool_()),),
            (BUTA_2015, HERRERA_ENDOQUI_2015, NAIR_ABRAHAM_2010),
        ),
        ColumnGroup(
            "interaction",
            (pa.field("interacting", pa.bool_()),),
            (NAIR_ABRAHAM_2010, GALAXY_ZOO_DESI),
        ),
        ColumnGroup(
            "void", (pa.field("in_void", pa.bool_()),), (PUSTILNIK_2019, DESIVAST)
        ),
        ColumnGroup(
            "activity",
            (pa.field("activity_class", pa.string()),),
            (BASS_DR2, HECATE),
        ),
        ColumnGroup(
            "radio",
            (pa.field("radio_class", pa.string()),),
            (THREE_CRR, FERMI_4LAC, ROMA_BZCAT, BASS_DR2),
            generic=frozenset({"blazar"}),
        ),
        ColumnGroup(
            "local_volume",
            (
                pa.field("dwarf_sample", pa.string()),
                pa.field("absolute_v_mag", pa.float32()),
            ),
            (LVDB,),
        ),
        # One group each: a catalogue can hold one value and not the others.
        *(
            ColumnGroup(
                name, _bounded(name), (GALAXY_LITERATURE, GALAXY_LITERATURE_CLAIMS)
            )
            for name in ("stellar_mass", "total_mass", "star_formation_rate")
        ),
    ),
    # The light-travel time in years, at the adopted distance.
    computed=(
        *ADOPTED_DISTANCE,
        pa.field("light_travel_time", pa.float64()),
        MEMBERS,
    ),
)

POPULATION_TABLE = 5
# The rank of a cluster's distance by source, before the rank of its method.
# Baumgardt & Vasiliev 2021 average each globular cluster's Gaia EDR3
# parallax with its kinematic and literature distances.
CLUSTER_DISTANCE_RANKS = {BAUMGARDT: distance.GEOMETRIC}
# The rank of a cluster's age by source, best first: a paper's age of the
# cluster, then the isochrone fits of a Gaia survey (Hunt & Reffert, the UCC)
# and MOCAdb, which compiles such fits with other ages. A paper's age with no
# error or one past half the age says no more than a survey's: the median
# relative error of the Hunt & Reffert and MOCAdb ages is 53 and 55%, on the
# same scale (0.21 dex for a log-normal). A range or a limit with no age, of
# any source, stands only where no source gives an age (`Ranking.bounds`).
PAPER_AGE, SURVEY_AGE = range(2)
WEAK_AGE_ERROR = 0.5
CLUSTER_AGE_RANKS = {
    BAUMGARDT_LOCAL_GROUP: PAPER_AGE,
    LVDB_CLUSTERS: PAPER_AGE,
    MOCADB: SURVEY_AGE,
    QUINTANA: PAPER_AGE,
    WRIGHT: PAPER_AGE,
    BICA_2020: PAPER_AGE,
    HUNT_REFFERT_CLUSTERS: SURVEY_AGE,
    UCC: SURVEY_AGE,
}


def _nebula_rank(rows: pa.Table) -> np.ndarray:
    """The rank of a nebula's distance by its method. A distance that its
    source marks low accuracy ranks BROAD at best."""
    low = rows["distance_low_accuracy"].fill_null(False)
    return distance.method_ranks(
        rows["distance_method"], rows.num_rows, low.to_numpy(zero_copy_only=False)
    )


# A star cluster or an association. `ra` and `dec` are the ICRS centre in deg
# as the catalogue gives it, not moved to an epoch. `distance` is in pc with
# its 1σ error. `distance_method` is `parallax` (the members' mean parallax),
# `kinematic-model` (the centre of a model of the members), `isochrone`,
# `sed-fitting` (of the members), `host` (the host galaxy's distance) or a
# method of a galaxy distance. The method of the best rank wins across the
# sources, and the age of the best rank of source (`Ranking`). A distance from
# the members' mean parallax holds the parallax systematic
# (`clusters/rows.parallax_error`) in its error. Parallax and
# proper motions are the members' mean in mas and mas/yr (pmra on ra·cos
# dec), the radial velocity is in km/s. The radii are in pc: `radius_50` holds
# half the members, `radius_half_light` half the light. `diameter` is the
# major axis in arcmin of a catalogue that gives the size on the sky,
# `axis_ratio` b/a, `position_angle` east of north in deg. The age is in Myr:
# a source that publishes only a range has the bounds `age_lower` and
# `age_upper` and no age, and one that publishes a limit has one bound.
# [Fe/H] is in dex ([M/H] of Bica 2020), A_V in mag, the mass in solar masses.
# `integrated_v_mag` is the integrated apparent V of a catalogue.
# `integrated_g_mag` is the summed G of the members of a member list
# (`clusters/members.py`), the brighter of two lists. `member_count` is the
# catalogue's count of members, also those with no ID.
POPULATION = TableDef(
    number=POPULATION_TABLE,
    slug="population",
    groups=(
        ColumnGroup("position", _fields(pa.float64(), "ra", "dec"), CLUSTER_SOURCES),
        ColumnGroup(
            "distance",
            (
                *_fields(pa.float64(), "distance", "distance_error"),
                pa.field("distance_method", pa.string()),
            ),
            CLUSTER_SOURCES,
            ranking=Ranking(
                method_rank("distance_method", CLUSTER_DISTANCE_RANKS),
                "distance_error",
                "distance",
                errorless=(MOCADB,),
            ),
        ),
        ColumnGroup(
            "motion",
            _fields(
                pa.float32(),
                "parallax",
                "parallax_error",
                "pmra",
                "pmra_error",
                "pmdec",
                "pmdec_error",
            ),
            (
                BAUMGARDT,
                BAUMGARDT_LOCAL_GROUP,
                LVDB_CLUSTERS,
                HUNT_REFFERT_CLUSTERS,
                MOCADB,
                UCC,
            ),
        ),
        ColumnGroup(
            "radial_velocity",
            _fields(pa.float32(), "radial_velocity", "radial_velocity_error"),
            (
                BAUMGARDT,
                BAUMGARDT_LOCAL_GROUP,
                LVDB_CLUSTERS,
                HARRIS,
                HUNT_REFFERT_CLUSTERS,
                MOCADB,
                UCC,
                BOLOGNA,
            ),
        ),
        ColumnGroup(
            "radii",
            _fields(
                pa.float32(),
                "radius_core",
                "radius_50",
                "radius_half_light",
                "radius_tidal",
            ),
            (
                BAUMGARDT,
                BAUMGARDT_LOCAL_GROUP,
                LVDB_CLUSTERS,
                HARRIS,
                HUNT_REFFERT_CLUSTERS,
                UCC,
                MOCADB,
                QUINTANA,
            ),
        ),
        ColumnGroup(
            "shape",
            _fields(pa.float32(), "diameter", "axis_ratio", "position_angle"),
            (BICA_2020, BICA_2008),
        ),
        ColumnGroup(
            "age",
            _fields(pa.float32(), "age", "age_error", "age_lower", "age_upper"),
            (
                BAUMGARDT_LOCAL_GROUP,
                LVDB_CLUSTERS,
                HUNT_REFFERT_CLUSTERS,
                MOCADB,
                UCC,
                QUINTANA,
                WRIGHT,
                BICA_2020,
            ),
            ranking=Ranking(
                source_rank(CLUSTER_AGE_RANKS),
                "age_error",
                "age",
                WEAK_AGE_ERROR,
                SURVEY_AGE,
                unsound_last=False,
                bounds=("age_lower", "age_upper"),
            ),
        ),
        ColumnGroup(
            "metallicity",
            _fields(pa.float32(), "metallicity", "metallicity_error"),
            (LVDB_CLUSTERS, HARRIS, MOCADB, UCC, BICA_2020, BOLOGNA),
        ),
        ColumnGroup(
            "extinction",
            _fields(pa.float32(), "extinction", "extinction_error"),
            (HARRIS, HUNT_REFFERT_CLUSTERS, UCC, QUINTANA),
        ),
        ColumnGroup(
            "mass",
            _fields(pa.float32(), "mass", "mass_error"),
            (BAUMGARDT, BAUMGARDT_LOCAL_GROUP, HUNT_REFFERT_CLUSTERS, UCC, QUINTANA),
        ),
        ColumnGroup(
            "brightness",
            (pa.field("integrated_v_mag", pa.float32()),),
            (BAUMGARDT, BAUMGARDT_LOCAL_GROUP, LVDB_CLUSTERS, HARRIS, BOLOGNA),
        ),
        # A member list only misses light, so the brighter sum wins.
        ColumnGroup(
            "member_brightness",
            (pa.field("integrated_g_mag", pa.float32()),),
            (HUNT_REFFERT_CLUSTERS, UCC),
            best_by="integrated_g_mag",
        ),
        ColumnGroup(
            "member_count",
            (pa.field("member_count", pa.int32()),),
            (HUNT_REFFERT_CLUSTERS, UCC, QUINTANA),
        ),
    ),
    computed=(*ADOPTED_DISTANCE, *DEPTH_CREDITS, *MAGELLANIC_DEPTH, MEMBERS),
)

GALAXY_GROUP_TABLE = 6
# A group, a cluster, a supercluster of galaxies or an association of groups.
# `ra` and `dec` are the ICRS centre in deg as the catalogue gives it, not
# moved to an epoch: the X-ray centre of a cluster first. `z` is the group's
# redshift from its members, as for a galaxy: their mean, or for Tully 2015
# the median of the galaxy catalogues' z (`galaxies/sources/tully.py`).
# `distance_modulus` is the group's luminosity distance in mag with its 1σ
# error, from the members with a measured distance: Cosmicflows-4's of a
# group, Kourkchi & Tully 2017's of an association. `member_count` is the
# catalogue's count of members: the galaxies of a group (all of them for
# Kourkchi & Tully 2017, the 2MASS ones for Tully 2015, those of table 2 for
# Cosmicflows-4, the SDSS ones for Tempel 2017) or of an association, the
# clusters of a supercluster. `velocity_dispersion` is in km/s along the line
# of sight. The mass is in solar masses with its bounds, `mass_definition` as
# published (`m500`, `virial`, `luminosity`, or Tempel's `m200` inside 200
# times the mean density of the Universe). R500 is in pc. `radius` is the
# catalogue's own size in pc, `radius_definition` as published:
# `second-turnaround` (Kourkchi & Tully 2017, Tully 2015), `first-turnaround`
# (the associations), `r200` (Tempel 2017), `half-largest-separation` (half
# MSCC's or SSCC's largest separation of two member clusters). `richness` is
# the count or the weighted count the catalogue gives, `richness_class`
# Abell's class.
GALAXY_GROUP = TableDef(
    number=GALAXY_GROUP_TABLE,
    slug="galaxy-group",
    groups=(
        ColumnGroup(
            "centre",
            _fields(pa.float64(), "ra", "dec"),
            (
                ERASS1,
                MCXC_II,
                *GROUP_SOURCES,
                PSZ2,
                ABELL,
                MSCC_CLUSTERS,
                *SUPERCLUSTER_SOURCES,
                KOURKCHI_TULLY_ASSOCIATIONS,
            ),
        ),
        ColumnGroup(
            "redshift",
            (
                pa.field("z", pa.float64()),
                pa.field("z_error", pa.float32()),
                pa.field("z_frame", pa.string()),
            ),
            (
                *GROUP_SOURCES,
                MSCC_CLUSTERS,
                MCXC_II,
                ERASS1,
                PSZ2,
                ABELL,
                *SUPERCLUSTER_SOURCES,
                KOURKCHI_TULLY_ASSOCIATIONS,
            ),
        ),
        ColumnGroup(
            "group_distance",
            _fields(pa.float32(), "distance_modulus", "distance_modulus_error"),
            (COSMICFLOWS_4_GROUPS, KOURKCHI_TULLY_ASSOCIATIONS),
        ),
        ColumnGroup(
            "member_count",
            (pa.field("member_count", pa.int32()),),
            (*GROUP_SOURCES, *SUPERCLUSTER_SOURCES, KOURKCHI_TULLY_ASSOCIATIONS),
        ),
        ColumnGroup(
            "velocity_dispersion",
            (pa.field("velocity_dispersion", pa.float32()),),
            (KOURKCHI_TULLY_2017, TULLY_2015, TEMPEL_2017),
        ),
        ColumnGroup(
            "mass",
            (*_bounded("mass"), pa.field("mass_definition", pa.string())),
            (
                ERASS1,
                MCXC_II,
                PSZ2,
                KOURKCHI_TULLY_2017,
                TULLY_2015,
                TEMPEL_2017,
                KOURKCHI_TULLY_ASSOCIATIONS,
            ),
        ),
        ColumnGroup("r500", (pa.field("r500", pa.float32()),), (ERASS1, MCXC_II)),
        ColumnGroup(
            "radius",
            (
                pa.field("radius", pa.float32()),
                pa.field("radius_definition", pa.string()),
            ),
            (
                KOURKCHI_TULLY_2017,
                TULLY_2015,
                TEMPEL_2017,
                KOURKCHI_TULLY_ASSOCIATIONS,
                MSCC,
                SSCC,
            ),
        ),
        ColumnGroup(
            "richness",
            (pa.field("richness", pa.float32()), pa.field("richness_class", pa.int8())),
            (ABELL,),
        ),
    ),
    computed=(*ADOPTED_DISTANCE, MEMBERS),
)

# A pulsar or a magnetar, as its timing gives it. It is the home of a pulsar that no
# earlier pass holds (`pulsars.ingest`). `ra` and `dec` are ICRS at `epoch` (Julian
# year), their errors in mas (ra_error on ra·cos dec), proper motions in mas/yr (pmra on
# ra·cos dec). `period` is in s, `period_derivative` in s/s, `dm` in pc cm⁻³. `age`
# (yr), `b_surface` (G) and `edot` (erg/s) are the characteristic age P/2Ṗ, the surface
# field 3.2·10¹⁹ (PṖ)^½ and the spin-down luminosity 4π²·10⁴⁵ Ṗ/P³ (I = 10⁴⁵ g cm²), as
# ATNF defines them, for Ṗ > 0; McGill gives its own. `binary_period` is in d,
# `projected_semi_major_axis` in light-seconds, `companion_mass` the companion mass
# that the timing measures in M☉ (M2), `binary_model` and `companion_type` as ATNF
# publishes them (BINARY, BINCOMP). `distance_ymw16` is ATNF's DM distance from the
# YMW16 free-electron model, in pc; `pulsars.distance.YMW16_EDGE` is the model's edge
# and means "beyond".
# `distance`, with its 1σ bounds in pc, is where the pulsar is placed (see
# `pulsars.distance`): `distance_method` is what it rests on, `distance_catalogue` the
# catalogue that gives it and `distance_reference` that catalogue's reference code or
# paper. Bounds with no `distance` are known bounds that place nothing. `type_atnf` is
# ATNF's type as published; `radio` is false for ATNF's NRAD (no pulsed radio emission),
# `gamma_ray` true for a pulsar of the Fermi LAT third pulsar catalogue, `x_ray` true
# for an AXP, an XINS or a McGill magnetar, `axp` true for a magnetar.
# `soft_gamma_repeater` is true for a McGill magnetar of an SGR name, false for its
# other magnetars, null in ATNF and GPPS.
# The neutron star's own values (`pulsars.neutron_stars`), each with its 1σ bounds and
# its `_reference` (`REFERENCE`). `mass` in M☉: Freire's table of pulsar masses
# (`freire-ns-masses`), else a NICER paper (`literature`, `constants.stars.nicer`).
# `radius` in km: a NICER paper. `surface_temperature` in K is T∞, the effective
# temperature that a distant observer sees, and `surface_temperature_basis` tells what
# it rests on. `measured`: a fit to the whole surface in the Ioffe table of Potekhin et
# al. 2020 (`ioffe-cooling-neutron-stars`, its reference the ADS bibcodes of the fit's
# papers, else none for the 2020 paper), else McGill's blackbody kT
# (`mcgill-magnetars`, its reference McGill's code of the paper). `age`: an estimate
# from the characteristic age of a normal pulsar, from a fit to the Ioffe table; its
# reference names that table.
PULSAR_TIMING = TableDef(
    number=PULSAR_TABLE,
    slug="pulsar-timing",
    groups=(
        ColumnGroup(
            "timing",
            (
                *_fields(pa.string(), "pulsar_name", "pulsar_b_name"),
                *_fields(pa.float64(), "ra", "dec"),
                *_fields(
                    pa.float32(),
                    "ra_error",
                    "dec_error",
                    "pmra",
                    "pmra_error",
                    "pmdec",
                    "pmdec_error",
                    "epoch",
                ),
            ),
            (ATNF_PSRCAT, MCGILL_MAGNETARS, FAST_GPPS),
        ),
        ColumnGroup(
            "spin",
            (
                pa.field("period", pa.float64()),
                *_fields(
                    pa.float32(),
                    "period_error",
                    "period_derivative",
                    "period_derivative_error",
                    "age",
                    "b_surface",
                ),
                pa.field("edot", pa.float64()),
            ),
            (ATNF_PSRCAT, MCGILL_MAGNETARS, FAST_GPPS),
        ),
        ColumnGroup(
            "dispersion",
            _fields(pa.float32(), "dm", "dm_error", "distance_ymw16"),
            (ATNF_PSRCAT, FAST_GPPS),
        ),
        ColumnGroup(
            "binary",
            (
                pa.field("binary_model", pa.string()),
                pa.field("binary_period", pa.float64()),
                *_fields(
                    pa.float32(),
                    "projected_semi_major_axis",
                    "eccentricity",
                    "companion_mass",
                ),
                pa.field("companion_type", pa.string()),
            ),
            (ATNF_PSRCAT,),
        ),
        # McGill first: it is the catalogue of the magnetars' distances.
        ColumnGroup(
            "distance",
            (
                *_fields(pa.float32(), "distance", "distance_lower", "distance_upper"),
                *_fields(
                    pa.string(),
                    "distance_method",
                    "distance_catalogue",
                    "distance_reference",
                ),
            ),
            (MCGILL_MAGNETARS, ATNF_PSRCAT, FAST_GPPS),
        ),
        # McGill first: a magnetar keeps its flags over its ATNF twin's.
        ColumnGroup(
            "emission",
            (
                pa.field("type_atnf", pa.string()),
                *_fields(
                    pa.bool_(),
                    "radio",
                    "gamma_ray",
                    "x_ray",
                    "axp",
                    "soft_gamma_repeater",
                ),
            ),
            (MCGILL_MAGNETARS, ATNF_PSRCAT, FAST_GPPS),
        ),
        *(
            ColumnGroup(
                name,
                (*_bounded(name), pa.field(f"{name}_reference", REFERENCE)),
                (ATNF_PSRCAT,),
            )
            for name in ("mass", "radius")
        ),
        # ATNF first: a measured temperature of Ioffe's comes before McGill's.
        ColumnGroup(
            "surface_temperature",
            (
                *_bounded("surface_temperature"),
                pa.field("surface_temperature_basis", pa.string()),
                pa.field("surface_temperature_reference", REFERENCE),
            ),
            (ATNF_PSRCAT, MCGILL_MAGNETARS),
        ),
    ),
)

# An X-ray binary: the facts of its X-rays, of its orbit and of its compact
# object, in the row of the point or the root that is the binary
# (`sources.xray_binaries`).
# - `kind` is `low-mass` or `high-mass`, the Fortin catalogue that lists it,
#   null for a black hole that only WATCHDOG or BlackCAT lists. `donor_class`
#   is the high-mass catalogue's class of the donor (Be, sg, SFXT, …).
# - `orbital_period` is in d, `spin_period` in s, with 1σ errors, null where
#   no source gives one. `orbital_period_assumed` and `donor_mass_assumed` are
#   true where Fortin flags the value as assumed in a model.
#   `orbital_period_reference` is the paper's key of a period from
#   `constants.stars.xray_ephemerides`, else Fortin's bibcode.
#   `spin_period_reference` cites the spin period: Fortin's bibcode, or the
#   paper's key for a binary of `xrb-papers`. `donor_mass_reference` is the
#   paper's key of a donor's mass from `constants.stars.compact_masses`. A
#   paper's value comes before the catalogue's.
# - `bursts` is the low-mass catalogue's flag of type I bursts, null for a
#   binary of another catalogue.
# - `inclination` is the orbit's, in deg, with its 1σ bounds. A range has the
#   bounds and no value, a limit one bound. `inclination_source` is
#   `literature`, with the paper's key of `constants.stars.compact_masses` in
#   `inclination_reference`, else `watchdog` or `blackcat`.
# - `variability` is `transient` or `persistent` (WATCHDOG; a BlackCAT binary
#   is transient). `discovery_year`, and `outbursts` with WATCHDOG's label and
#   the MJDs of their start and end (null where not covered). `peak_flux` is
#   BlackCAT's 2-10 keV flux at the peak of the discovery outburst, in
#   erg s⁻¹ cm⁻². `mean_luminosity` is WATCHDOG's bolometric luminosity
#   averaged over 1996-2015, in erg s⁻¹, with its 1σ bounds.
# - `outburst_mag` and `quiescent_mag` are BlackCAT's AB magnitudes at the
#   peak of the outburst and in quiescence, each in its `_band`, with a 1σ
#   error. A limit has no value. `reddening` is BlackCAT's E(B−V): a range
#   has the bounds and no value, a limit one bound.
# - `disk_axis` is the position angle of the axis of the accretion disk, in
#   deg east of north, with its 1σ error: the end of the axis on the Sun's
#   side of the plane of the sky. `disk_axis_kind` is `orbit` or `jet`, and
#   `disk_axis_references` has the papers' keys (`constants.stars.disk_axes`).
# - `compact_type` is `black hole`, `neutron star`, `compact object` or
#   `star` (a paper finds one there). `compact_status` is `confirmed` or
#   `candidate` for a black hole. `compact_evidence` lists what each source
#   says, with a paper's key of `constants.stars.compact_masses` as
#   `reference`. `compact_mass` is in solar masses, with its 1σ bounds or a
#   range (no value), from a paper or Fortin, whose reference code
#   `compact_mass_reference` keeps.
# - `distance_catalogue` names the catalogue of the catalogue distance:
#   `literature` for a paper's (`constants.stars.compact_masses.DISTANCES`).
#   `distance_reference` is that catalogue and its reference: the paper's
#   key, Fortin's bibcode or the key of the paper of a Magellanic Cloud's
#   distance.
#   `gaia_association` is Fortin's flag of how the Gaia counterpart was
#   found: 0 a secure position, 1 a Swift position, 2 a historical one.
# - The commit sets the adopted distance of a binary with no catalogue
#   distance in a galaxy that does not hold the Sun: its galaxy's, with the
#   method `galaxy` (`galaxies/tree.py`). `placement.read_region` gives it to
#   the binary's point as its distance group.
OUTBURST = pa.struct(
    [
        pa.field("label", pa.string()),
        pa.field("start", pa.float64()),
        pa.field("end", pa.float64()),
    ]
)
X_RAY_EVIDENCE = pa.struct(
    [
        pa.field("source", pa.string()),
        pa.field("evidence", pa.string()),
        pa.field("reference", pa.string()),
    ]
)
X_RAY_BINARY = TableDef(
    number=X_RAY_BINARY_TABLE,
    slug="x-ray-binary",
    groups=(
        ColumnGroup(
            "x_ray_binary",
            (
                *_fields(pa.string(), "kind", "donor_class", "donor_spectral_type"),
                pa.field("donor_mass", pa.float32()),
                *_fields(pa.float64(), "orbital_period", "orbital_period_error"),
                pa.field("eccentricity", pa.float32()),
                *_fields(pa.float64(), "spin_period", "spin_period_error"),
                pa.field("spin_period_reference", REFERENCE),
                pa.field("bursts", pa.bool_()),
                pa.field("variability", pa.string()),
                pa.field("discovery_year", pa.int16()),
                pa.field("outbursts", pa.list_(OUTBURST)),
                pa.field("peak_flux", pa.float32()),
                *_fields(pa.string(), "compact_type", "compact_status"),
                pa.field("compact_evidence", pa.list_(X_RAY_EVIDENCE)),
                *_fields(
                    pa.float32(),
                    "compact_mass",
                    "compact_mass_lower",
                    "compact_mass_upper",
                ),
                *_fields(
                    pa.string(),
                    "compact_mass_source",
                    "compact_mass_reference",
                    "distance_catalogue",
                ),
                pa.field("distance_reference", REFERENCE),
                pa.field("gaia_association", pa.int8()),
                *_bounded("inclination"),
                *_fields(pa.string(), "inclination_source", "inclination_reference"),
                *_fields(pa.bool_(), "orbital_period_assumed", "donor_mass_assumed"),
                *_fields(
                    pa.string(), "orbital_period_reference", "donor_mass_reference"
                ),
                *_fields(
                    pa.float64(),
                    "mean_luminosity",
                    "mean_luminosity_lower",
                    "mean_luminosity_upper",
                ),
                *_fields(pa.float32(), "outburst_mag", "outburst_mag_error"),
                pa.field("outburst_band", pa.string()),
                *_fields(pa.float32(), "quiescent_mag", "quiescent_mag_error"),
                pa.field("quiescent_band", pa.string()),
                *_bounded("reddening"),
                *_fields(pa.float32(), "disk_axis", "disk_axis_error"),
                pa.field("disk_axis_kind", pa.string()),
                pa.field("disk_axis_references", pa.list_(pa.string())),
            ),
            X_RAY_BINARIES,
        ),
    ),
    computed=ADOPTED_DISTANCE,
)

# The confirmed and candidate white dwarfs of the white-dwarf catalogues,
# with their `class_basis` (`constants.stars.white_dwarfs`): the fits of
# Gentile Fusillo et al. 2021 and a spectral class. `pwd` is the probability
# of being a white dwarf. Teff in K, log g in log(cm/s²) and mass in M☉ come
# from a fit of the Gaia EDR3 photometry and parallax with pure-H (`_h`) and
# pure-He (`_he`) atmospheres, with 1σ errors. `spectral_class` is as its
# catalogue prints it.
WHITE_DWARF_FIT = TableDef(
    number=WHITE_DWARF_FIT_TABLE,
    slug="white-dwarf-fit",
    groups=(
        ColumnGroup(
            "fit",
            _fields(
                pa.float32(),
                "pwd",
                *(
                    f"{name}_{atmosphere}{suffix}"
                    for atmosphere in ("h", "he")
                    for name in ("teff", "logg", "mass")
                    for suffix in ("", "_error")
                ),
            ),
            (GENTILE_FUSILLO_2021,),
        ),
        ColumnGroup(
            "spectral_class",
            (pa.field("spectral_class", pa.string()),),
            (*WHITE_DWARF_SPECTRA, VINCENT_2024),
        ),
        ColumnGroup(
            "class_basis",
            (pa.field("class_basis", pa.string()),),
            WHITE_DWARF_SPECTRA,
        ),
    ),
)

EXTENDED_TABLE = 10
# A nebula. `ra` and `dec` are the ICRS centre in deg as the first of its
# catalogues in NEBULA_POSITION_SOURCES gives it, not moved to an epoch; a big
# nebula keeps its first catalogue's point (`nebulae/match.py`). The sky shape
# is the catalogue's own: `major_axis` and `minor_axis` in arcsec with
# `position_angle` east of north in deg, else `radius` in arcsec, else `area`
# in deg². A catalogue that gives one diameter of a round nebula gives it as
# both axes, one that gives only the largest extent as the major axis. The
# catalogues that measure sizes (HASH, Tylenda 2003) rank before the one that
# compiles them (Acker 1992). A `*_reference` column holds the works that a
# compiling catalogue cites for the value, joined by `;`: their bibcodes where
# the catalogue gives them or they follow from its reference, else its own
# words for them. It is null for the catalogue's own value; HASH names Parker
# 2016 for its own. A value whose catalogue neither cites a work for it nor
# claims it is left out. `distance` is in pc with its 1σ error (half the bounds
# where they differ); a limit is never a distance. `distance_method` is
# `parallax` (of a maser or of the nebula's stars), `kinematic` (a velocity
# through a rotation curve), `association` (the catalogue's distance of a
# nearby object or complex), `dust` (the rise of extinction along the line of
# sight), `statistical` (Frew 2016's H-alpha surface brightness-radius
# relation) or another method that its catalogue names. `distance_low_accuracy`
# marks the kinematic and statistical distances, a planetary nebula's dust
# distance (the extinction jump fitted at the nebula, Deng 2026), and the
# remnant distances of other indirect methods (`nebulae/remnants.py`). The dust
# distance of a cloud (Zucker, Wang) is its own dust's, so it is not marked.
# The method of the best rank wins across the sources, and a marked distance
# ranks BROAD at best (`Ranking`). `status` is `confirmed` or `candidate`, and
# `catalogue_status` the catalogue's own word for it (HASH: `true`, `likely`,
# `possible` of a planetary nebula, `post-AGB or pre-PN` and `possible pre-PN`
# of a protoplanetary one, `symbiotic star` and `possible symbiotic star` of a
# symbiotic one). `morphology` is the catalogue's class of the shape: HASH's main
# class (E, B, R, I, A, S) with its sub-classes in `morphology_detail`, Green's
# radio type (`shell`, `composite`, `filled`, a `?` when uncertain),
# Sharpless's form (`circular`, `elliptical`, `irregular`) with its structure.
# The brightness is as each catalogue gives it and never converted: the log10
# H-alpha flux in erg cm⁻² s⁻¹ with its error, without [N II]
# (`halpha_confused` when a nearby object adds light), the log10 H-alpha
# surface brightness in erg cm⁻² s⁻¹ sr⁻¹ corrected for extinction with the
# axes in arcsec and the E(B-V) it rests on (Frew 2016's own, so not the
# nebula's size), the log10 H-beta flux in erg cm⁻² s⁻¹ with its error, the 1
# GHz flux density in Jy (`flux_1ghz_lower_limit` for a lower limit) with the
# radio spectral index, the brightness class on its catalogue's own scale
# (Sharpless 1–3, brightest last; LBN 1–6, brightest first; RCW `vb`, `b`, `m`,
# `f`; van den Bergh and vdBH `vBr` to `vF`, and vdBH 71's `mBr`, which that
# scale lacks), Lynds's opacity class (1 lightest to 6 darkest) and Dobashi's
# peak A_V in mag. `local_bubble_wall` marks a molecular cloud of Wang et al.
# 2025 on the boundary of the Local Bubble. The links are IDs: the central star
# of a planetary nebula, the pulsar of a remnant, the star that lights a
# reflection nebula and the cluster that ionises an H II region, each only
# where a source names it, and a central star only where its nebula does not
# disprove it. The adopted distance is the better of the nebula's own and the
# trigonometric distance of its central or illuminating star: the best rank of
# method, then the smallest relative error. A nebula with neither takes its
# whole's, for a part, or its host's, for a nebula of another galaxy
# (`nebulae/distances.py`). `adopted_low_accuracy` carries the mark of the
# distance it takes, and `adopted_source` and `adopted_reference` the catalogue
# and the paper that gave it. The export adds the 3D shape and the citations
# (`export/extrasolar/shapes.py`).
EXTENDED = TableDef(
    number=EXTENDED_TABLE,
    slug="extended",
    groups=(
        ColumnGroup(
            "position", _fields(pa.float64(), "ra", "dec"), NEBULA_POSITION_SOURCES
        ),
        ColumnGroup(
            "sky_shape",
            (
                *_fields(
                    pa.float32(),
                    "major_axis",
                    "minor_axis",
                    "position_angle",
                    "radius",
                    "area",
                ),
                *_fields(pa.string(), "axes_reference", "position_angle_reference"),
            ),
            (HASH, TYLENDA_2003, ACKER_1992, *NEBULA_SOURCES[1:]),
        ),
        ColumnGroup(
            "distance",
            (
                *_fields(pa.float64(), "distance", "distance_error"),
                pa.field("distance_method", pa.string()),
                pa.field("distance_low_accuracy", pa.bool_()),
                pa.field("distance_reference", pa.string()),
            ),
            (
                REID_2019,
                SHEN_2025,
                WISE_HII,
                RANASINGHE_LEAHY_2022,
                ZUCKER_2020,
                ZUCKER_2019,
                WANG_2025,
                FREW_2016,
                DENG_2026,
            ),
            ranking=Ranking(_nebula_rank, "distance_error", "distance"),
        ),
        ColumnGroup(
            "status",
            _fields(pa.string(), "status", "catalogue_status"),
            (HASH, BOZZETTO_2017, MAGGI_2019),
        ),
        ColumnGroup(
            "morphology",
            _fields(
                pa.string(), "morphology", "morphology_detail", "morphology_reference"
            ),
            (HASH, GREEN, SHARPLESS),
        ),
        ColumnGroup(
            "halpha",
            (
                *_fields(pa.float32(), "log_halpha_flux", "log_halpha_flux_error"),
                pa.field("halpha_reference", pa.string()),
                pa.field("halpha_confused", pa.bool_()),
            ),
            (HASH,),
        ),
        ColumnGroup(
            "halpha_surface",
            _fields(
                pa.float32(),
                "log_halpha_surface_brightness",
                "log_halpha_surface_brightness_error",
                "halpha_surface_major_axis",
                "halpha_surface_minor_axis",
                "halpha_surface_ebv",
            ),
            (FREW_2016,),
        ),
        ColumnGroup(
            "hbeta",
            (
                *_fields(pa.float32(), "log_hbeta_flux", "log_hbeta_flux_error"),
                pa.field("hbeta_reference", pa.string()),
            ),
            (ACKER_1992,),
        ),
        ColumnGroup(
            "radio",
            (
                pa.field("flux_1ghz", pa.float32()),
                pa.field("flux_1ghz_lower_limit", pa.bool_()),
                pa.field("spectral_index", pa.float32()),
            ),
            (GREEN, BOZZETTO_2017, MAGGI_2019),
        ),
        ColumnGroup(
            "brightness_class",
            (pa.field("brightness_class", pa.string()),),
            (SHARPLESS, RCW, LYNDS_BRIGHT, VAN_DEN_BERGH, VAN_DEN_BERGH_HERBST),
        ),
        ColumnGroup("opacity", (pa.field("opacity_class", pa.int8()),), (LYNDS_DARK,)),
        ColumnGroup(
            "extinction", (pa.field("peak_extinction", pa.float32()),), (DOBASHI,)
        ),
        ColumnGroup(
            "local_bubble",
            (pa.field("local_bubble_wall", pa.bool_()),),
            (WANG_2025,),
        ),
    ),
    computed=(
        *_fields(
            pa.int64(),
            "central_star",
            "pulsar",
            "illuminating_star",
            "ionising_cluster",
        ),
        *ADOPTED_DISTANCE,
        *DEPTH_CREDITS,
        *MAGELLANIC_DEPTH,
        pa.field("adopted_low_accuracy", pa.bool_()),
        *_fields(pa.string(), "adopted_source", "adopted_reference"),
    ),
    largest_first=True,
)

# The central black hole of a galaxy, with a mass from the motions around it
# or from reverberation (`galaxies/sources/black_holes.py`). Its parent is
# its host galaxy. `class_basis` is `confirmed`.
# - `paper_mass` is the mass that its work gives, in M☉, with its 1σ bounds.
#   `paper_distance` is the distance in pc that the work adopts or fits, null
#   for the AGN Black Hole Mass Database. `paper_distance_fitted` is true
#   where the work fits that distance with the mass. `mass_method` is one of
#   `constants.galaxies.black_holes.METHODS`. `mass_reference` lists the
#   works of the mass: keys of the paper table, else bibcodes.
# - The commit sets the computed columns from the host (`galaxies/holes.py`):
#   `ra` and `dec` are the host's point at sky.GAIA_EPOCH in deg, the adopted
#   distance is the host's, with the method `host`, and `mass` with its bounds
#   is the paper's mass at the host's distance where the method allows it.
BLACK_HOLE_MASS = TableDef(
    number=BLACK_HOLE_TABLE,
    slug="black-hole-mass",
    groups=(
        ColumnGroup(
            "class_basis",
            (pa.field("class_basis", pa.string()),),
            (GALAXY_BLACK_HOLES,),
        ),
        ColumnGroup(
            "mass",
            (
                *_bounded("paper_mass"),
                pa.field("mass_method", pa.string()),
                pa.field("paper_distance", pa.float64()),
                pa.field("paper_distance_fitted", pa.bool_()),
                pa.field("mass_reference", pa.list_(REFERENCE)),
            ),
            BLACK_HOLE_MASS_SOURCES,
        ),
    ),
    computed=(
        *_fields(pa.float64(), "ra", "dec"),
        *ADOPTED_DISTANCE,
        *_bounded("mass"),
    ),
)

# An ultraluminous X-ray source candidate of Walton et al. 2022: a point
# source in a galaxy that one of Swift, XMM-Newton or Chandra saw over
# 10³⁹ erg s⁻¹ at its galaxy's distance (`galaxies/sources/ulx.py`). Its
# parent is its host galaxy. `class_basis` is `candidate`: about a fifth of
# the catalogue are unknown sources in front of or behind the galaxy.
# - `ra` and `dec` are the best position (J2000, deg): Chandra's, else
#   XMM-Newton's, else Swift's, which `position_catalogue` names (`csc2`,
#   `4xmm-dr10`, `2sxps`). `position_error` is its 1σ error on each axis in
#   arcsec, converted from the catalogue's own convention
#   (`galaxies/sources/ulx.py`, CATALOGUE_LABELS).
# - `csc2_name`, `xmm_name` and `swift_name` are its sources in the three
#   catalogues. `peak_luminosity_csc2` (0.5-7 keV), `_4xmm` (0.2-12 keV) and
#   `_2sxps` (0.3-10 keV) are each catalogue's peak luminosity in erg s⁻¹ at
#   `paper_distance`, the host's distance in pc that the paper adopts, from
#   `distance_origin`. `peak_flux_csc2`, `_4xmm` and `_2sxps` are the
#   measured peak fluxes in the same bands, in W m⁻².
# - `ulx_missions` counts the missions that saw it over 10³⁹ erg s⁻¹.
#   `first_detection` is the MJD of its first detection by any of them.
# - `swift_xmm_match`, `swift_chandra_match` and `xmm_chandra_match` are the
#   paper's codes of the match between two catalogues: 0 one source, 1 the
#   best of several, 2 unclear, 3 a blend. `archival_catalogues` lists the
#   ULX catalogues before it that hold it, by the paper's flag (`CP02`, `S04`,
#   …, `I21`).
# - The commit sets the adopted distance from the host, with the method
#   `galaxy` (`galaxies/tree.py`).
ULX = TableDef(
    number=ULX_TABLE,
    slug="ulx",
    groups=(
        ColumnGroup(
            "ulx",
            (
                pa.field("class_basis", pa.string()),
                *_fields(pa.float64(), "ra", "dec"),
                pa.field("position_error", pa.float32()),
                *_fields(
                    pa.string(),
                    "position_catalogue",
                    "csc2_name",
                    "xmm_name",
                    "swift_name",
                ),
                *_fields(
                    pa.float64(),
                    "peak_luminosity_csc2",
                    "peak_luminosity_4xmm",
                    "peak_luminosity_2sxps",
                    "peak_flux_csc2",
                    "peak_flux_4xmm",
                    "peak_flux_2sxps",
                    "paper_distance",
                ),
                pa.field("distance_origin", pa.string()),
                pa.field("ulx_missions", pa.int8()),
                pa.field("first_detection", pa.float64()),
                *_fields(
                    pa.int8(),
                    "swift_xmm_match",
                    "swift_chandra_match",
                    "xmm_chandra_match",
                ),
                pa.field("archival_catalogues", pa.list_(pa.string())),
            ),
            (WALTON_2022_ULX,),
        ),
    ),
    computed=ADOPTED_DISTANCE,
)

TABLES: tuple[TableDef, ...] = (
    POINT_SOURCE,
    BINARY_ORBIT,
    SYSTEM,
    REDSHIFT,
    POPULATION,
    GALAXY_GROUP,
    PULSAR_TIMING,
    X_RAY_BINARY,
    WHITE_DWARF_FIT,
    EXTENDED,
    BLACK_HOLE_MASS,
    ULX,
)


def merge_by_source_order(table: TableDef, rows: pa.Table) -> pa.Table:
    """One row per ID from the rows of several sources.

    `rows` has the columns `id`, `source` and every group column of `table`
    (null where a source has no value). A source of last resort of a group
    gives its value only to an ID that no other source gives one. A group
    with a `ranking` takes the best rank, the smallest relative error and
    the best rank before the error first, and with `unsound_last` a value
    that is not larger than its error, or with `bounds` a range or a limit,
    only where it has no other. A group with `best_by` takes the smallest
    value first. A group with a `bound` leaves out the values above it. A
    group's generic values rank after its other values, and its demoted
    values at their place. An ID with no value in any group gets no row. The
    result is sorted by cell, then ID, and has the group columns and source
    columns of `table.schema`; computed columns are left out.
    """
    if not rows.num_rows:
        return pa.schema(
            [f for f in table.schema if f.name not in {c.name for c in table.computed}]
        ).empty_table()
    # `rows` stays in its order: only the column values picked are taken,
    # which spares a sorted copy of every column.
    ids = rows["id"].to_numpy()
    order = np.lexsort((ids, ids & CELL_MASK))
    ids = ids[order]
    starts = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]])
    group_of_row = np.repeat(np.arange(starts.size), np.diff(np.r_[starts, ids.size]))
    sources = rows[SOURCE_COLUMN].take(order).combine_chunks()

    columns: dict[str, pa.Array] = {}
    any_value = np.zeros(starts.size, bool)
    for group in sorted(table.groups, key=lambda g: g.bound is not None):
        last = 2 * len(group.sources)
        rank = np.full(rows.num_rows, last, np.int64)
        for position, name in enumerate(group.sources):
            rank[pc.equal(sources, name).to_numpy(zero_copy_only=False)] = position
        for demotion in group.demoted:
            matches = pc.and_(
                pc.equal(sources, demotion.source), demotion.matches(rows).take(order)
            ).fill_null(False)
            rank[matches.to_numpy(zero_copy_only=False)] = group.sources.index(
                demotion.place
            )
        has = np.zeros(rows.num_rows, bool)
        for name in group.names:
            has |= rows[name].is_valid().to_numpy(zero_copy_only=False)[order]
        has &= rank < last
        if group.bound is not None:
            limit = group.bound.limit(columns)[group_of_row]
            has &= ~(_floats(rows, group.names[0])[order] > limit)
        if group.generic:
            generic = pc.is_in(
                rows[group.names[0]].take(order),
                value_set=pa.array(sorted(group.generic)),
            ).fill_null(False)
            rank += len(group.sources) * generic.to_numpy(zero_copy_only=False)
        # In each ID, a value that `ranking` puts last loses, then a source of
        # last resort; then the best `ranking` wins, then the smallest
        # `best_by`, then the source order.
        keys = [np.where(has, rank, last)]
        after = np.zeros(rows.num_rows, bool)
        if group.best_by is not None:
            best_by = _floats(rows, group.best_by)[order]
            keys.append(np.where(has & ~np.isnan(best_by), best_by, np.inf))
        if group.ranking is not None:
            ranked = group.ranking.ranks(rows)
            before, relative, by_method, after = (key[order] for key in ranked)
            keys += [before, relative, by_method]
        resort = pc.is_in(sources, value_set=pa.array(group.last_resort, pa.string()))
        best = np.lexsort(
            (*keys, resort.to_numpy(zero_copy_only=False), after, ~has, group_of_row)
        )
        pick = best[starts]
        chosen = has[pick]
        any_value |= chosen
        mask = pa.array(~chosen)
        for field in group.columns:
            values = (
                rows[field.name].take(order[pick]).combine_chunks().cast(field.type)
            )
            columns[field.name] = pc.if_else(
                mask, pa.nulls(starts.size, field.type), values
            )
        columns[group.source_column] = pc.if_else(
            mask, pa.nulls(starts.size, pa.string()), sources.take(pick)
        )

    keep = np.flatnonzero(any_value)
    out = {"id": pa.array(ids[starts][keep], pa.int64())}
    # Popped one by one in the order of the schema, so a column is not held
    # twice for long.
    for name in [n for g in table.groups for n in (*g.names, g.source_column)]:
        array = columns.pop(name)
        out[name] = array if keep.size == starts.size else array.take(keep)
    return pa.table(out)


def merge_rank(table: TableDef, group: str, source: str, rows: pa.Table) -> np.ndarray:
    """The place of each row's value in the merge of the ranked `group` of
    `table` (`merge_by_source_order`) as one number, lower first. It is NaN
    for a row with no value or a source outside the group. A value that comes
    after every other (`Ranking.ranks`) comes last, then a source of last
    resort, then the rank and the relative error decide. The rank before the
    error and the source order are left out: they decide only between values
    of one rank and one relative error."""
    found = next(g for g in table.groups if g.name == group)
    if found.ranking is None:
        raise ValueError(f"{table.slug}: {group} has no ranking")
    if source not in found.sources:
        return np.full(rows.num_rows, np.nan)
    sources = pa.array([source] * rows.num_rows, pa.string())
    _, relative, rank, after = found.ranking.ranks(
        rows.append_column(SOURCE_COLUMN, sources)
    )
    has = np.zeros(rows.num_rows, bool)
    for name in found.names:
        has |= rows[name].is_valid().to_numpy(zero_copy_only=False)
    level = (2 * after + (source in found.last_resort)) * (distance.BROAD + 1)
    # Under 1, so the relative error orders values only within one rank.
    share = (1.0 - 1.0 / (1.0 + relative)) / 2
    return np.where(has, level + rank + share, np.nan)


def _floats(rows: pa.Table, name: str) -> np.ndarray:
    return rows[name].cast(pa.float64()).to_numpy(zero_copy_only=False)
