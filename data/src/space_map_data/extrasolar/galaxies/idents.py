"""SIMBAD's identifiers as the links between the galaxy and cluster catalogues.

HECATE, Cosmicflows-4 and the Tully catalogues number their galaxies by PGC.
LVG, LVDB and NED-LVS name them. SIMBAD's identifier table ties a name to one
SIMBAD object, and that object to its PGC numbers (SIMBAD writes them as
LEDA). The names of a row thus give its object, and the object gives the row
its links: its PGC numbers and its SIMBAD oid. The engine follows links as it
follows claims, but a link never joins two objects. The oid links galaxies
that SIMBAD gives no PGC number, 15% of the Local Volume.

SIMBAD links, it never decides. A row whose names reach two objects gets no
links, and the conflict is logged. A name that SIMBAD gives to two objects
reaches both. A row whose object is farther than LINK_RADIUS and than the
row's extent gets no links either: the two catalogues give one name to two
galaxies, or one of them has a wrong position. SIMBAD is never a source of
objects: an object that no row names gives nothing.

Names compare in one spelling (`spelling`): upper case, no spaces, no SIMBAD
`NAME` prefix, no leading zeros in a number, and SIMBAD's short form of some
catalogue names (MESSIER031 is M 31, PGC 2557 is LEDA 2557).

Licence: ODbL. Acknowledge "the SIMBAD database, CDS, Strasbourg Astronomical
Observatory, France" and cite Wenger et al. 2000, A&AS 143, 9.
"""

import csv
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pa_csv

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.catalogues import simbad as provider
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import find_sorted, floats

logger = logging.getLogger(__name__)

SIMBAD_DIR = provider.OUT_DIR
# Top nodes of SIMBAD's type tree. An object is of a family when its main
# type is the node or below it.
GALAXY_FAMILIES = frozenset({"G", "IG", "PaG"})
GROUP_FAMILIES = frozenset({"GrG", "ClG", "PCG", "SCG"})
CLUSTER_FAMILIES = frozenset({"Cl*", "As*"})
# The PGC numbers of HyperLEDA, which every PGC catalogue shares.
PGC = ("pgc", "leda")
SIMBAD_OID = ("simbad", "oid")
# Applied in order to upper-case names. RE2 has no look-behind, so a
# stripped zero keeps the character before it as a group.
_SPELLINGS = (
    (r"^NAME\s+", ""),
    (r"[\s_]+", ""),
    (r"^MESSIER", "M"),
    (r"^PGC", "LEDA"),
    # NED's ESO names carry a type letter: ESO 287- G 042.
    (r"^ESO(\d+)-[A-Z]+", r"ESO\1-"),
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
_PGC_IDENT = r"^LEDA\s+(?P<pgc>\d+)$"
BASIC = ("oid", "main_id", "otype", "ra", "dec")
# SIMBAD's oids stay below 2^32, so a name or row index and an oid share an
# int64.
_OID_BITS = 32
# Arcsec. Of the Local Volume and HECATE links, the far ones are degrees
# away. Under 300″ most are HI sources with rough positions.
LINK_RADIUS = 300.0


def spelling(names: pa.Array | pa.ChunkedArray) -> pa.Array:
    """The names in the spelling that compares them."""
    found = pc.utf8_upper(names)
    for pattern, replacement in _SPELLINGS:
        found = pc.replace_substring_regex(found, pattern, replacement)
    return found.combine_chunks() if isinstance(found, pa.ChunkedArray) else found


def otypes(families: Iterable[str], directory: Path = SIMBAD_DIR) -> frozenset[str]:
    """The SIMBAD types at or below the nodes of `families`."""
    wanted = set(families)
    with (directory / provider.OTYPEDEF_FILE).open(newline="") as handle:
        return frozenset(
            row["otype"]
            for row in csv.DictReader(handle)
            if row["path"].split(" > ")[0] in wanted
        )


def _files(directory: Path) -> list[Path]:
    paths = sorted(directory.glob("*.csv.gz"))
    if not paths:
        raise DownloadError(f"{directory} has no files, run the simbad provider")
    return paths


@dataclass(frozen=True)
class Linked:
    """The SIMBAD object of each row and its links."""

    # 0 where the row's names reach no object, or two, or a far one.
    oid: np.ndarray
    # Whether the row's names reach two or more objects.
    conflict: np.ndarray
    # Whether the row's object is too far from the row to link it.
    far: np.ndarray
    # list<CROSS_ID>, null where the row has no object.
    links: pa.Array
    # One line for each row that links nothing although a name reaches an
    # object.
    lines: list[str]


@dataclass(frozen=True)
class Idents:
    """The names and PGC numbers of the SIMBAD objects of some families.

    It holds only the names that the rows give, so that it stays small.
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
        types = pa.array(sorted(otypes(families, directory)), pa.string())
        parts = []
        for path in _files(directory / "basic"):
            table = pa_csv.read_csv(
                path, convert_options=pa_csv.ConvertOptions(include_columns=BASIC)
            )
            parts.append(table.filter(pc.is_in(table["otype"], value_set=types)))
        basic = pa.concat_tables(parts).select(BASIC)
        basic = basic.take(pc.sort_indices(basic["oid"]))
        kept = basic["oid"].combine_chunks()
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
        )

    @classmethod
    def of(
        cls,
        names: pa.Array,
        oids: np.ndarray,
        pgc_oid: np.ndarray,
        pgc: np.ndarray,
        basic: pa.Table,
    ) -> Self:
        """The index of spelled names, each with the oid of its object."""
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
        )

    def _reached(self, names: pa.ListArray) -> np.ndarray:
        """Each (row, oid) that a name of the row reaches, once, sorted."""
        flat = spelling(pc.list_flatten(names))
        parent = pc.list_parent_indices(names).to_numpy()
        at = pc.index_in(flat, value_set=self.names).fill_null(-1).to_numpy()
        parent, at = parent[at >= 0], at[at >= 0]
        count = self.starts[at + 1] - self.starts[at]
        offsets = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        oids = self.oids[np.repeat(self.starts[at], count) + offsets]
        pairs = np.unique((np.repeat(parent, count) << _OID_BITS) | oids)
        return np.stack([pairs >> _OID_BITS, pairs & ((1 << _OID_BITS) - 1)], 1)

    def objects(self, names: pa.ListArray) -> tuple[np.ndarray, np.ndarray]:
        """The object of each row from its list of names: (oid, 0 for none
        or two; whether the names reach two objects)."""
        n = len(names)
        found = self._reached(names)
        per_row = np.bincount(found[:, 0], minlength=n)
        oid = np.zeros(n, np.int64)
        single = per_row[found[:, 0]] == 1
        oid[found[single, 0]] = found[single, 1]
        return oid, per_row > 1

    def pgc_of(self, oids: np.ndarray) -> list[list[int]]:
        """The PGC numbers of each object."""
        low = np.searchsorted(self.pgc_oid, oids, "left")
        high = np.searchsorted(self.pgc_oid, oids, "right")
        return [self.pgc[a:b].tolist() for a, b in zip(low, high)]

    def main_ids(self, oids: np.ndarray) -> list[str | None]:
        at = find_sorted(self.basic["oid"].to_numpy(), oids)
        found = self.basic["main_id"].take(np.maximum(at, 0)).to_pylist()
        return [m if a >= 0 else None for m, a in zip(found, at.tolist())]

    def link(
        self,
        labels: list[str],
        names: pa.ListArray,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        radius: float = LINK_RADIUS,
    ) -> Linked:
        """The links of each row from its names, its position (deg) and the
        radius of its extent (arcsec, NaN where unknown). An object farther
        from the row than `radius` and than its extent links nothing.
        `labels` name the rows in the log lines."""
        oid, conflict = self.objects(names)
        linked = np.flatnonzero(oid)
        at = find_sorted(self.basic["oid"].to_numpy(), oid[linked])
        apart = sky.separation(
            ra[linked],
            dec[linked],
            floats(self.basic, "ra")[at],
            floats(self.basic, "dec")[at],
        )
        far = linked[apart > np.fmax(radius, size[linked])]
        main_ids = self.main_ids(oid[far])
        lines = [
            f"{labels[row]}: its SIMBAD object {main_id} is {gap:.0f}″ away,"
            " so it links nothing"
            for row, main_id, gap in zip(
                far.tolist(), main_ids, apart[np.isin(linked, far)].tolist()
            )
        ]
        oid[far] = 0
        linked = np.flatnonzero(oid)
        links: list[list[dict] | None] = [None] * len(oid)
        for row, numbers in zip(linked.tolist(), self.pgc_of(oid[linked])):
            given = [(*PGC, str(p)) for p in numbers]
            given.append((*SIMBAD_OID, str(oid[row])))
            links[row] = [dict(zip(CROSS_ID.names, link)) for link in given]
        both = np.flatnonzero(conflict)
        reached = self._reached(names.take(both))
        reached_ids = np.array(self.main_ids(reached[:, 1]), object)
        ends = np.searchsorted(reached[:, 0], np.arange(1, both.size))
        lines += [
            f"{labels[row]}: its names reach {len(objects)} SIMBAD objects,"
            f" {', '.join(map(str, objects))}, so it links nothing"
            for row, objects in zip(both.tolist(), np.split(reached_ids, ends))
        ]
        for line in lines:
            logger.warning("SIMBAD link: %s", line)
        far_rows = np.zeros(len(oid), bool)
        far_rows[far] = True
        return Linked(
            oid, conflict, far_rows, pa.array(links, pa.list_(CROSS_ID)), lines
        )
