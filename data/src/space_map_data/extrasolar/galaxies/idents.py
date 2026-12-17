"""SIMBAD's identifiers as the links between the galaxy and cluster catalogues.

HECATE, Cosmicflows-4 and the Tully catalogues number their galaxies by PGC.
LVG, LVDB and NED-LVS name them. SIMBAD's identifier table ties a name to one
SIMBAD object, and that object to its PGC numbers (SIMBAD writes them as
LEDA). The names of a row thus give its object, and the object gives the row
its links: its PGC numbers and its SIMBAD oid. The engine follows links as it
follows claims, but a link never joins two objects. The oid links galaxies
that SIMBAD gives no PGC number, 15% of the Local Volume.

Galaxy catalogues list some stars. For their rows the index also holds
SIMBAD's stars (STAR_FAMILIES), which link nothing. A row whose names reach
one star and no galaxy is that star (`Linked.star`).

SIMBAD links, it never decides. A row's first name is its catalogue's own,
its other names the catalogue's cross-identifications, which SIMBAD can keep
as objects of their own: a later survey's entry for the same cluster, a
pair and its members, a group and its galaxies. So of the objects that a
row's names reach, the one that its own name reaches is the row's. When its
own name reaches none or two of them, the only one within the row's reach
is: SIMBAD gives the names of the far ones to other objects. Else the row
gets no links, and the conflict is logged. An object that a row's own name
reaches is that row's alone: a catalogue that crossmatched one cluster to
many lists the cluster's name on each of them. A name that SIMBAD gives to
two objects reaches both. A row whose object is farther
than LINK_RADIUS and than the row's extent gets no links either: the two
catalogues give one name to two galaxies, or one of them has a wrong
position. SIMBAD is never a source of objects: an object that no row names
gives nothing.

Names compare in one spelling (`spelling`): upper case, no spaces, no SIMBAD
`NAME` or cluster `Cl` prefix, no leading zeros in a number, SIMBAD's short
form of some catalogue names (MESSIER031 is M 31, PGC 2557 is LEDA 2557,
CGCG 456-032 is Z 456-32), and a Roman number after a constellation name
(HyperLEDA's ANDROMEDA31 is SIMBAD's And XXXI, LVG's Hydrus 1 dw is
Hydrus I).

SIMBAD's hierarchy gives the parents of an object (`group_parents`): the
groups that a galaxy is a member of.

Licence: ODbL. Acknowledge "the SIMBAD database, CDS, Strasbourg Astronomical
Observatory, France" and cite Wenger et al. 2000, A&AS 143, 9.
"""

import csv
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pa_csv
from scipy.spatial import KDTree

from space_map_data.constants.stars.constellations import MODERN_IAU_CONSTELLATIONS
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.catalogues import simbad as provider
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.report import Tally
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

logger = logging.getLogger(__name__)

SIMBAD_DIR = provider.OUT_DIR
# Nodes of SIMBAD's type tree. An object is of a family when its main type
# is the node or below it.
GALAXY_FAMILIES = frozenset({"G", "IG", "PaG"})
GROUP_FAMILIES = frozenset({"GrG", "ClG", "PCG", "SCG"})
# The groups, without the clusters and superclusters, which their own
# catalogues name.
GALAXY_GROUP_FAMILIES = frozenset({"GrG"})
CLUSTER_FAMILIES = frozenset({"Cl*", "As*"})
# The interstellar medium, the planetary nebulae and the Herbig-Haro objects.
NEBULA_FAMILIES = frozenset({"ISM", "PN", "HH"})
# Every type of star, white dwarf and other stellar object, less the
# supernovae: a supernova sits in a galaxy, and a catalogue can give its host
# the name that SIMBAD gives the supernova.
STAR_FAMILIES = frozenset({"*"})
NO_STARS = frozenset({"SN*"})
# The PGC numbers of HyperLEDA, which every PGC catalogue shares.
PGC = ("pgc", "leda")
SIMBAD_OID = ("simbad", "oid")
# Applied in order to upper-case names. RE2 has no look-behind, so a
# stripped zero keeps the character before it as a group.
_SPELLINGS = (
    (r"^NAME\s+", ""),
    # SIMBAD's "Cl Stock 23". "Cl 0024+17" is a cluster's whole name.
    (r"^CL\s+([A-Z])", r"\1"),
    (r"[\s_]+", ""),
    (r"^MESSIER", "M"),
    (r"^PGC", "LEDA"),
    # NED's ESO names carry a type: ESO 287- G 042, ESO 325- G?011.
    (r"^ESO(\d+)-[A-Z?]+", r"ESO\1-"),
    # SIMBAD's acronyms of NED's CGCG, Tololo, Zwicky VIII and 6dF names.
    (r"^CGCG", "Z"),
    (r"^6DFJ(\d{6})(\d)", r"6DFGSGJ\1.\2"),
    (r"^TOLOLO", "TOL"),
    (r"^VIIIZW", "ZWVIII"),
    # SIMBAD names a dwarf "Carina Dwarf Galaxy" or "Canes Venatici I dSph".
    # An irregular keeps its type: "Sagittarius dIrr" is another galaxy.
    (r"(DWARF|SPHEROIDAL|GALAXY|GAL\.?|DSPH)+$", ""),
    (r"^AND([IVXL]+)$", r"ANDROMEDA\1"),
    (r"^HOLM([IVX]+)$", r"HOLMBERG\1"),
    (r"([A-Z+\-])0+(\d)", r"\1\2"),
    # The Local Volume's short names of SIMBAD's acronyms.
    (r"^KK(\d+)$", r"[KK98A]\1"),
    (r"^\[KK98\]", "[KK98A]"),
    (r"^KKH(\d+)$", r"[KKH2001]\1"),
    (r"^KKR(\d+)$", r"[KKR99]\1"),
    (r"^KDG(\d+)$", r"K68\1"),
    (r"^MB(\d+)$", r"[MB95]\1"),
)
# A constellation name and a number, as the names of dwarf galaxies are. LVG
# ends one with "dw" (Hydrus 1 dw).
_NUMBERED = re.compile(
    "^({})([1-9][0-9]?)(?:DW)?$".format(
        "|".join(name.replace("-", "").upper() for name in MODERN_IAU_CONSTELLATIONS)
    )
)
_ROMAN = (
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
)
_PGC_IDENT = r"^LEDA\s+(?P<pgc>\d+)$"
BASIC = ("oid", "main_id", "otype", "ra", "dec")
# SIMBAD's oids stay below 2^32, so a name or row index and an oid share an
# int64.
_OID_BITS = 32
# Arcsec. Of the Local Volume and HECATE links, the far ones are degrees
# away. Under 300″ most are HI sources with rough positions.
LINK_RADIUS = 300.0
# Why a row links one of the objects that its names reach.
_OWN, _NEAR = 1, 2
_WHY = {_OWN: "the one of its own name", _NEAR: "the only one within its reach"}


def spelling(names: pa.Array | pa.ChunkedArray) -> pa.Array:
    """The names in the spelling that compares them."""
    found = pc.utf8_upper(names)
    for pattern, replacement in _SPELLINGS:
        found = pc.replace_substring_regex(found, pattern, replacement)
    found = found.combine_chunks() if isinstance(found, pa.ChunkedArray) else found
    numbered = pc.match_substring_regex(found, _NUMBERED.pattern).fill_null(False)
    if not pc.any(numbered).as_py():
        return found
    roman = [
        _NUMBERED.sub(lambda m: m[1] + _roman(int(m[2])), name)
        for name in found.filter(numbered).to_pylist()
    ]
    return pc.replace_with_mask(found, numbered, pa.array(roman, found.type))


def _roman(number: int) -> str:
    """A number under 100 in Roman numerals."""
    out = ""
    for value, letters in _ROMAN:
        while number >= value:
            out += letters
            number -= value
    return out


def otypes(
    families: Iterable[str],
    directory: Path = SIMBAD_DIR,
    without: frozenset[str] = frozenset(),
) -> frozenset[str]:
    """The SIMBAD types at or below the nodes of `families`, and not at or
    below a node of `without`."""
    wanted = set(families)
    with (directory / provider.OTYPEDEF_FILE).open(newline="") as handle:
        paths = {
            row["otype"]: row["path"].split(" > ") for row in csv.DictReader(handle)
        }
    return frozenset(
        otype
        for otype, path in paths.items()
        if wanted & set(path) and not without & set(path)
    )


def group_parents(
    children: np.ndarray, directory: Path = SIMBAD_DIR
) -> tuple[np.ndarray, np.ndarray]:
    """Each (child, parent) of SIMBAD's hierarchy, once, whose child is an
    oid of `children` and whose parent is of GALAXY_GROUP_FAMILIES."""
    types = pa.array(sorted(otypes(GALAXY_GROUP_FAMILIES, directory)), pa.string())
    groups = []
    for path in _files(directory / "basic"):
        table = pa_csv.read_csv(
            path, convert_options=pa_csv.ConvertOptions(include_columns=BASIC)
        )
        groups.append(table["oid"].filter(pc.is_in(table["otype"], value_set=types)))
    parents = pa.chunked_array(groups, pa.int64()).combine_chunks()
    wanted = pa.array(np.unique(children), pa.int64())
    pairs = [np.zeros((0, 2), np.int64)]
    for path in _files(directory / "h_link"):
        table = pa_csv.read_csv(
            path,
            convert_options=pa_csv.ConvertOptions(include_columns=["child", "parent"]),
        )
        table = table.filter(
            pc.and_(
                pc.is_in(table["child"], value_set=wanted),
                pc.is_in(table["parent"], value_set=parents),
            )
        )
        pairs.append(
            np.stack(
                [table[n].to_numpy().astype(np.int64) for n in ("child", "parent")], 1
            )
        )
    found = np.unique(np.concatenate(pairs), axis=0)
    return found[:, 0], found[:, 1]


def _files(directory: Path) -> list[Path]:
    paths = sorted(directory.glob("*.csv.gz"))
    if not paths:
        raise DownloadError(f"{directory} has no files, run the simbad provider")
    return paths


@dataclass(frozen=True)
class Linked:
    """The SIMBAD object of each row and its links."""

    # 0 where the row's names reach no object, or two that neither its own
    # name nor its position tells apart, or a far one.
    oid: np.ndarray
    # Whether the row's names reach two or more objects that neither its own
    # name nor its position tells apart.
    conflict: np.ndarray
    # Whether the row's object is too far from the row to link it.
    far: np.ndarray
    # Whether the row's names reach one SIMBAD star near the row and no
    # galaxy.
    star: np.ndarray
    # list<CROSS_ID>, null where the row has no object.
    links: pa.Array


@dataclass(frozen=True)
class Idents:
    """The names and PGC numbers of the SIMBAD objects of some families.

    It holds only the names that the rows give, so that it stays small.
    The objects of galaxy families come with SIMBAD's stars.
    """

    # Each spelled name once.
    names: pa.Array
    # The objects of name i are oids[starts[i]:starts[i + 1]].
    starts: np.ndarray
    oids: np.ndarray
    # Sorted by oid, one row per number.
    pgc_oid: np.ndarray
    pgc: np.ndarray
    # Columns BASIC, sorted by oid.
    basic: pa.Table
    # The sorted oids of the stars.
    stars: np.ndarray
    # The rows that link nothing although a name reaches an object, and the
    # other per-row events of the rows that it links, for the ingest report.
    events: Tally = field(
        default_factory=lambda: Tally("catalogue rows"), compare=False
    )

    @classmethod
    def read(
        cls,
        families: Iterable[str],
        wanted: pa.Array | pa.ChunkedArray,
        directory: Path = SIMBAD_DIR,
    ) -> Self:
        """The objects of `families` and those of their names that are in
        `wanted`, the names of the rows."""
        wanted = pc.unique(spelling(wanted.drop_null()))
        stellar = (
            otypes(STAR_FAMILIES, directory, NO_STARS)
            if GALAXY_FAMILIES & set(families)
            else frozenset()
        )
        types = pa.array(sorted(otypes(families, directory) | stellar), pa.string())
        parts = []
        for path in _files(directory / "basic"):
            table = pa_csv.read_csv(
                path, convert_options=pa_csv.ConvertOptions(include_columns=BASIC)
            )
            parts.append(table.filter(pc.is_in(table["otype"], value_set=types)))
        basic = pa.concat_tables(parts).select(BASIC)
        basic = basic.take(pc.sort_indices(basic["oid"]))
        kept = basic["oid"].combine_chunks()
        is_star = pc.is_in(basic["otype"], pa.array(sorted(stellar), pa.string()))
        stars = kept.filter(is_star.combine_chunks()).to_numpy()
        names, oids, pgc_oid, pgc = [], [], [], []
        for path in _files(directory / "ident"):
            table = pa_csv.read_csv(path)
            table = table.filter(pc.is_in(table["oidref"], value_set=kept))
            spelled = spelling(table["id"])
            given = pc.is_in(spelled, value_set=wanted)
            names.append(spelled.filter(given))
            oids.append(table["oidref"].filter(given).to_numpy())
            number = pc.extract_regex(table["id"], _PGC_IDENT)
            is_pgc = number.is_valid().to_numpy(zero_copy_only=False)
            pgc_oid.append(table["oidref"].to_numpy()[is_pgc])
            pgc.append(
                pc.struct_field(number.filter(is_pgc), "pgc")
                .cast(pa.int64())
                .to_numpy()
            )
        logger.info(
            "SIMBAD: %d objects of %s, %d names",
            basic.num_rows,
            sorted(families),
            sum(map(len, names)),
        )
        return cls.of(
            pa.chunked_array(names, pa.string()).combine_chunks(),
            np.concatenate(oids),
            np.concatenate(pgc_oid),
            np.concatenate(pgc),
            basic,
            stars,
        )

    @classmethod
    def of(
        cls,
        names: pa.Array,
        oids: np.ndarray,
        pgc_oid: np.ndarray,
        pgc: np.ndarray,
        basic: pa.Table,
        stars: np.ndarray,
    ) -> Self:
        """The index of spelled names, each with the oid of its object.
        `stars` are the oids of the objects that are stars."""
        named = pc.not_equal(names, "").fill_null(False)
        names = names.filter(named)
        oids = oids[named.to_numpy(zero_copy_only=False)]
        encoded = pc.dictionary_encode(names)
        index = encoded.indices.to_numpy().astype(np.int64)
        pairs = np.unique((index << _OID_BITS) | oids.astype(np.int64))
        starts = np.searchsorted(
            pairs >> _OID_BITS, np.arange(len(encoded.dictionary) + 1)
        )
        order = np.lexsort((pgc, pgc_oid))
        return cls(
            encoded.dictionary,
            starts,
            pairs & ((1 << _OID_BITS) - 1),
            pgc_oid[order].astype(np.int64),
            pgc[order].astype(np.int64),
            basic,
            np.sort(stars).astype(np.int64),
        )

    def _reached(self, names: pa.ListArray) -> np.ndarray:
        """Each (row, oid, own) that a name of the row reaches, once, sorted
        by row and oid. `own` is 1 where the row's first name reaches it."""
        flat = spelling(pc.list_flatten(names))
        parent = pc.list_parent_indices(names).to_numpy()
        first = np.r_[True, parent[1:] != parent[:-1]][: parent.size]
        at = pc.index_in(flat, value_set=self.names).fill_null(-1).to_numpy()
        parent, at, first = parent[at >= 0], at[at >= 0], first[at >= 0]
        count = self.starts[at + 1] - self.starts[at]
        offsets = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        oids = self.oids[np.repeat(self.starts[at], count) + offsets]
        pairs = (np.repeat(parent, count) << _OID_BITS) | oids
        own = np.repeat(first, count)
        # The own pair of each (row, oid) first, so that unique keeps it.
        order = np.lexsort((~own, pairs))
        pairs, at = np.unique(pairs[order], return_index=True)
        return np.stack(
            [
                pairs >> _OID_BITS,
                pairs & ((1 << _OID_BITS) - 1),
                own[order][at].astype(np.int64),
            ],
            1,
        )

    def _stellar(self, found: np.ndarray) -> np.ndarray:
        """Whether each (row, oid) of `_reached` reaches a star."""
        return np.isin(found[:, 1], self.stars)

    def objects(self, names: pa.ListArray) -> tuple[np.ndarray, np.ndarray]:
        """The object of each row from its list of names, stars left out:
        (oid, 0 for none or two; whether the names reach two objects)."""
        found = self._reached(names)
        return _single(found[~self._stellar(found)], len(names))

    def pgc_of(self, oids: np.ndarray) -> list[list[int]]:
        """The PGC numbers of each object."""
        low = np.searchsorted(self.pgc_oid, oids, "left")
        high = np.searchsorted(self.pgc_oid, oids, "right")
        return [self.pgc[a:b].tolist() for a, b in zip(low, high)]

    def pgc_numbers(self, table: pa.Table) -> np.ndarray:
        """The PGC number of each row of `table`, 0 for none: its claim, else
        the one PGC number of the one SIMBAD object that it links."""
        out = np.zeros(table.num_rows, np.int64)
        for column, release in (("links", SIMBAD_OID), ("claims", PGC)):
            if column not in table.column_names:
                continue
            lists = table[column].combine_chunks()
            flat = pc.list_flatten(lists)
            row = pc.list_parent_indices(lists).to_numpy()
            mine = pc.and_(
                pc.equal(flat.field("catalogue"), release[0]),
                pc.equal(flat.field("release"), release[1]),
            ).to_numpy(zero_copy_only=False)
            row = row[mine]
            ids = flat.field("catalogue_id").to_numpy(zero_copy_only=False)[mine]
            ids = ids.astype(np.int64)
            if column == "links":
                single = np.bincount(row, minlength=table.num_rows)[row] == 1
                low = np.searchsorted(self.pgc_oid, ids, "left")
                high = np.searchsorted(self.pgc_oid, ids, "right")
                single &= high - low == 1
                out[row[single]] = self.pgc[low[single]]
            else:
                # A claim comes before a link.
                out[row] = ids
        return out

    def galaxy_keys(self, table: pa.Table) -> tuple[np.ndarray, np.ndarray]:
        """The (row, key) pairs that name the galaxy of each row of `table`:
        each PGC number that the row claims or links, and each SIMBAD object
        that it links, as minus its oid. The object's other PGC numbers are
        left out: a row drops a link to one that sits far from it
        (`Places.near_links`)."""
        found_rows, found_keys = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)]
        for column in ("claims", "links"):
            if column not in table.column_names:
                continue
            lists = table[column].combine_chunks()
            flat = pc.list_flatten(lists)
            row = pc.list_parent_indices(lists).to_numpy().astype(np.int64)
            ids = flat.field("catalogue_id")
            for (catalogue, release), sign in ((PGC, 1), (SIMBAD_OID, -1)):
                mine = pc.and_(
                    pc.equal(flat.field("catalogue"), catalogue),
                    pc.equal(flat.field("release"), release),
                ).to_numpy(zero_copy_only=False)
                given = ids.filter(pa.array(mine)).to_numpy(zero_copy_only=False)
                given = given.astype(np.int64)
                found_rows.append(row[mine])
                found_keys.append(sign * given)
        return np.concatenate(found_rows), np.concatenate(found_keys)

    def oid_of(self, pgc: np.ndarray) -> np.ndarray:
        """The oid of the object of each PGC number, 0 where no object has it."""
        order = np.argsort(self.pgc, kind="stable")
        return map_sorted(self.pgc[order], self.pgc_oid[order], pgc, 0)

    def place_of(self, pgc: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The position in deg of the object of each PGC number, NaN where no
        object has it."""
        oid = self.oid_of(pgc)
        oids = self.basic["oid"].to_numpy()
        ra, dec = (
            map_sorted(oids, floats(self.basic, c), oid, np.nan) for c in ("ra", "dec")
        )
        return ra, dec

    def nearest(self, ra: np.ndarray, dec: np.ndarray, radius: float) -> np.ndarray:
        """The oid of the nearest object that is no star within `radius`
        (arcsec) of each position (deg), 0 where none."""
        out = np.zeros(len(ra), np.int64)
        oids = self.basic["oid"].to_numpy()
        known = np.isfinite(floats(self.basic, "ra")) & np.isfinite(
            floats(self.basic, "dec")
        )
        keep = np.flatnonzero(known & ~np.isin(oids, self.stars))
        asked = np.flatnonzero(np.isfinite(ra) & np.isfinite(dec))
        if not keep.size or not asked.size:
            return out
        tree = KDTree(
            unit_vectors(
                floats(self.basic, "ra")[keep], floats(self.basic, "dec")[keep]
            )
        )
        chord, at = tree.query(
            unit_vectors(ra[asked], dec[asked]),
            distance_upper_bound=2 * np.sin(np.radians(radius / 3600) / 2),
        )
        hit = np.isfinite(chord)
        out[asked[hit]] = oids[keep[at[hit]]]
        return out

    def main_ids(self, oids: np.ndarray) -> list[str | None]:
        if not self.basic.num_rows:
            return [None] * len(oids)
        at = find_sorted(self.basic["oid"].to_numpy(), oids)
        found = self.basic["main_id"].take(np.maximum(at, 0)).to_pylist()
        return [m if a >= 0 else None for m, a in zip(found, at.tolist())]

    def _apart(self, oid: np.ndarray, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        """Arcsec from each row to its object, NaN where it has none."""
        apart = np.full(len(oid), np.nan)
        hit = np.flatnonzero(oid)
        at = find_sorted(self.basic["oid"].to_numpy(), oid[hit])
        apart[hit] = sky.separation(
            ra[hit],
            dec[hit],
            floats(self.basic, "ra")[at],
            floats(self.basic, "dec")[at],
        )
        return apart

    def placed(
        self,
        names: pa.ListArray,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        radius: float = LINK_RADIUS,
    ) -> tuple[np.ndarray, np.ndarray]:
        """The object of each row (`objects`), and whether the row is within
        the reach of `link` of it."""
        oid, _ = self.objects(names)
        return oid, self._apart(oid, ra, dec) <= np.fmax(radius, size)

    def link(
        self,
        source: str,
        labels: list[str],
        names: pa.ListArray,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        radius: float = LINK_RADIUS,
    ) -> Linked:
        """The links of each row from its names, the first its own, its
        position (deg) and the radius of its extent (arcsec, NaN where
        unknown), which is the row's reach with `radius`. Of two objects, the
        one that the row's own name reaches links, else the only one within
        its reach. An object farther than the reach links nothing. A row
        whose names reach no galaxy and one star within the reach is a star.
        `labels` name the rows of `source` in `events`."""
        found = self._reached(names)
        stellar = self._stellar(found)
        star_oid, _ = _single(found[stellar], len(names))
        star_oid[found[~stellar, 0]] = 0
        reach = np.fmax(radius, size)
        galaxies = self._owned(source, labels, found[~stellar])
        oid, conflict, why = self._chosen(galaxies, ra, dec, reach)
        apart = self._apart(oid, ra, dec)
        far = np.flatnonzero(apart > reach)
        star = self._apart(star_oid, ra, dec) <= reach
        for row, main_id, gap in zip(
            far.tolist(), self.main_ids(oid[far]), apart[far].tolist()
        ):
            self.events.add(
                f"{source}: its SIMBAD object is farther than its reach, so it"
                " links nothing",
                labels[row],
                f"{labels[row]}: its SIMBAD object {main_id} is {gap:.0f}″ away,"
                " so it links nothing",
            )
        stars = np.flatnonzero(star)
        for row, main_id in zip(stars.tolist(), self.main_ids(star_oid[stars])):
            self.events.add(
                f"{source}: its SIMBAD object is a star",
                labels[row],
                f"{labels[row]}: its SIMBAD object {main_id} is a star",
            )
        chosen = np.setdiff1d(np.flatnonzero(why), far)
        for row, main_id, by in zip(
            chosen.tolist(), self.main_ids(oid[chosen]), why[chosen].tolist()
        ):
            self.events.add(
                f"{source}: its names reach two or more SIMBAD objects, and it"
                f" links {_WHY[by]}",
                labels[row],
                f"{labels[row]}: its names reach two or more SIMBAD objects,"
                f" and it links {main_id}, {_WHY[by]}",
            )
        oid[far] = 0
        linked = np.flatnonzero(oid)
        links: list[list[dict] | None] = [None] * len(oid)
        for row, numbers in zip(linked.tolist(), self.pgc_of(oid[linked])):
            given = [(*PGC, str(p)) for p in numbers]
            given.append((*SIMBAD_OID, str(oid[row])))
            links[row] = [dict(zip(CROSS_ID.names, link)) for link in given]
        both = np.flatnonzero(conflict)
        reached = galaxies[np.isin(galaxies[:, 0], both)]
        reached_ids = np.array(self.main_ids(reached[:, 1]), object)
        ends = np.searchsorted(reached[:, 0], both[1:])
        for row, objects in zip(both.tolist(), np.split(reached_ids, ends)):
            self.events.add(
                f"{source}: its names reach two or more SIMBAD objects, so it"
                " links nothing",
                labels[row],
                f"{labels[row]}: its names reach {len(objects)} SIMBAD objects,"
                f" {', '.join(map(str, objects))}, so it links nothing",
            )
        self.events.log(logger)
        far_rows = np.zeros(len(oid), bool)
        far_rows[far] = True
        return Linked(
            oid,
            conflict,
            far_rows,
            star,
            pa.array(links, pa.list_(CROSS_ID)),
        )

    def _owned(self, source: str, labels: list[str], found: np.ndarray) -> np.ndarray:
        """`found` (`_reached`) without the pairs whose object another row's
        own name reaches."""
        owned = np.unique(found[found[:, 2] == 1, 1])
        lost = (found[:, 2] == 0) & np.isin(found[:, 1], owned)
        for (row, _, _), main_id in zip(
            found[lost].tolist(), self.main_ids(found[lost, 1])
        ):
            self.events.add(
                f"{source}: a name reaches the SIMBAD object of another row's own"
                " name, which it leaves to that row",
                labels[row],
                f"{labels[row]}: a name reaches {main_id}, the SIMBAD object of"
                " another row's own name, which it leaves to that row",
            )
        return found[~lost]

    def _chosen(
        self, found: np.ndarray, ra: np.ndarray, dec: np.ndarray, reach: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The object of each row from `found` (`_reached`), 0 for none;
        whether its names reach two objects and it has none; and why it has
        one of two: 0 when it reaches one, else _OWN or _NEAR."""
        n = len(reach)
        oid, two = _single(found, n)
        own = found[:, 2] == 1
        rows = found[:, 0]
        near = self._apart(found[:, 1], ra[rows], dec[rows]) <= reach[rows]
        by_own, _ = _single(found[own], n)
        by_near, _ = _single(found[near], n)
        why = np.zeros(n, np.int8)
        why[two & (np.bincount(rows[own], minlength=n) == 1)] = _OWN
        why[two & (why == 0) & (by_near > 0)] = _NEAR
        oid = np.where(why == _OWN, by_own, np.where(why == _NEAR, by_near, oid))
        return oid, two & (why == 0), why


def _single(found: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """The oid of each of `n` rows that reaches one object in `found`, (row,
    oid) pairs of `_reached`, else 0; and whether a row reaches two."""
    per_row = np.bincount(found[:, 0], minlength=n)
    oid = np.zeros(n, np.int64)
    single = per_row[found[:, 0]] == 1
    oid[found[single, 0]] = found[single, 1]
    return oid, per_row > 1
