"""Magakian's merged catalogue of reflection nebulae, 2003 (J/A+A/399/141).

`table1.tsv` is the VizieR TSV of the 913 rows, keyed by the running number
(`[M2003] n` in SIMBAD). The point is J2000, to 1 s and 1″ (the paper's
Table 1 prints 0.1 s): a bright star's from the BD/CD/CPD cross index, a
vdBH star's from Rousseau & Périé 1996, else measured on the DSS (§2). The
row gives the nebula's numbers in the older lists (vdB, vdBH, DG, RK,
Bernes, NGC/IC, Neckel's atlas, BRAN, Cederblad, SS), other designations of
the nebula or its stars, and the BD/CD/CPD and HD numbers of its stars; `*`
is a star too faint for them. It gives no size and no distance.

The class (§2) is `C` for a reflection nebula (the ReadMe writes `N`), `CN`
for a cometary one, `CN?` for a nebulous object in a dark cloud that young
stars may light, and `C+E` for reflection plus emission. A row whose class
has `E` also emits, so it is a generic nebula; the others are reflection
nebulae. A `?` marks a doubt, and the row keeps its class. The rows that the
class (`gal?`) or the comment (`galaxy?`) marks as perhaps a galaxy are left
out.

A row claims the vdBH or vdB nebula that it names. A vdB number with letters
is Magakian's part of a vdB nebula ("7a" is "in the same nebula with VdB7"):
it is that nebula only where the row lists vdB's star (64b, not 64a). The
row's other names are its number and its numbers in the other lists, in
SIMBAD's spelling; its NGC or IC number, where it has one, names it. A row
that gives two numbers of one list (IC 59 and IC 63, Re 7 and 8) spans two
nebulae of that list, and a number that two rows give names a larger nebula
that holds both, so such a number names no row. Two numbers joined by `=`
(IC 446 = IC 2167) are one nebula. Of the other designations, only those of
the lists of small nebulae that SIMBAD knows are read (RNO, CG, GM,
Parsamian, Reipurth). Sharpless and RCW number the H II region about the
nebula, and the rest name stars. A number marked `?` is left out.

The connected stars link the nebula to its star (`illuminating_stars`), so
the star's distance can place it. The paper ranks no star of a row; the
order taken is the first HD number, else a BD, CD or CPD number or a star
name of the other designations that names a star of SIMBAD's well-known
stars (`simbad_stars`, the ingest's SIMBAD rows) near the row, else the next
HD number. The local SIMBAD tables of the galaxy ingest hold no ordinary
stars, and the star list only the stars that are well known.

Licence: none stated. Cite Magakian 2003, A&A 399, 141.
"""

import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pcsv

from space_map_data.download.cds import read_asu_tsv
from space_map_data.download.providers.stars import simbad_stars
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import (
    BASIC,
    SIMBAD_OID,
    Idents,
    spelling,
)
from space_map_data.extrasolar.galaxies.tree import parent_links
from space_map_data.extrasolar.nebulae import rows, van_den_bergh
from space_map_data.extrasolar.nebulae.match import NEBULA, REFLECTION, CrossId
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.sources.simbad import GREEK
from space_map_data.extrasolar.tables import MAGAKIAN

logger = logging.getLogger(__name__)

PATH = rows.DIRECTORY / "magakian-2003" / "table1.tsv"
SOURCE = rows.source(MAGAKIAN, "magakian", "2003")
# deg. 1 s of RA at the equator.
POSITION_ERROR = 15.0 / 3600
COLUMNS = {
    "Seq": "id",
    "RAJ2000": "ra",
    "DEJ2000": "dec",
    "VdB": "vdb",
    "VdBH": "vdbh",
    "DG": "dg",
    "DG2": "dg2",
    "[RK68]": "rk",
    "u_[RK68]": "rk_doubt",
    "[B77]": "bernes",
    "NGC/IC": "ngc",
    "GN": "gn",
    "Bran": "bran",
    "Ced": "ced",
    "[SS62]": "ss",
    "Other": "other",
    "DM": "dm",
    "HD": "hd",
    "Class": "class",
    "Comments": "comments",
}
# The lists of one number, and SIMBAD's word before the number.
_NUMBERED = (
    ("bernes", "[B77]"),
    ("gn", "GN"),
    ("ss", "[SS62]"),
)
_NGC = re.compile(r"^(N|IC)(\d+)([a-z]?)(?:-(\d+))?$")
_VDBH = re.compile(r"^\d+[a-z]?$")
_OTHER = (
    (re.compile(r"^RNO(\d+)(?:-(\d+))?$"), "RNO {}"),
    (re.compile(r"^CG(\d+[A-Z]?)$"), "CG {}"),
    (re.compile(r"^GM([123]-\d+)$"), "GM {}"),
    (re.compile(r"^P(\d+)$"), "Parsamian {}"),
    (re.compile(r"^Re(\d+)$"), "Reipurth {}"),
)
_REGION = re.compile(r"^(Sh|RCW)\d")
# A DM number: "57o9" is BD+57 9, "CPD-41o2431" CPD-41 2431.
_DM = re.compile(r"^(CPD)?([+-]?)(\d+)o(\d+)")
_VARIABLE = re.compile(r"[A-Z]{1,2} ([A-Z][a-z]{2})")
_BAYER = {name.casefold(): letter for letter, name in GREEK.items()}


def listed(text: str | None) -> list[list[str]]:
    """The items of a list field, each with its aliases ("IC446=IC2167" is
    one item). An item of letters alone takes the number before it ("4a,b"
    is 4a and 4b), a bare number the list before it ("Re7,8" is Re7 and Re8,
    "GM1-7,20" GM1-7 and GM1-20), and a variable star's letters the
    constellation after them ("FM,CW Tau" is FM Tau and CW Tau)."""
    found: list[list[str]] = []
    for item in (text or "").split(","):
        item = item.strip()
        if item and found:
            before = found[-1][-1]
            if item.isalpha() and (number := re.match(r"\d+", before)):
                item = number[0] + item
            elif item.isdigit():
                item = re.sub(r"\d+[A-Za-z]?$", "", before) + item
        if item:
            found.append([alias.strip() for alias in item.split("=")])
    for before, after in pairwise(found):
        star = _VARIABLE.fullmatch(after[0])
        if star and re.fullmatch(r"[A-Z]{1,2}", before[-1]):
            before[-1] += f" {star[1]}"
    return found


def _range(first: str, last: str | None = None) -> list[str]:
    """A number, or both ends of a range written with the last digits only
    ("4954-5")."""
    return [first] if last is None else [first, first[: -len(last)] + last]


def _nebulae(
    items: list[list[str]], read: Callable[[str], list[str]]
) -> list[list[str]]:
    """The names of each nebula of the items, `read` giving those of an
    alias: an item of aliases is one nebula, a range one per number."""
    found = []
    for aliases in items:
        names = [n for n in map(read, aliases) if n]
        if len(names) == 1:
            found += [[name] for name in names[0]]
        elif names:
            found.append([name for given in names for name in given])
    return found


def _ngc(alias: str) -> list[str]:
    if not (found := _NGC.match(alias)):
        return []
    prefix = "NGC" if found[1] == "N" else "IC"
    return [f"{prefix} {n}{found[3]}" for n in _range(found[2], found[4])]


def _other(pattern: re.Pattern[str], form: str) -> Callable[[str], list[str]]:
    """The reader of the names of one list of the other designations."""

    def read(alias: str) -> list[str]:
        found = pattern.match(alias)
        return [form.format(n) for n in _range(*found.groups())] if found else []

    return read


def names_of(row: dict[str, str | None], vdb: str | None) -> list[str]:
    """The row's own name, then its number in each list that it gives one
    nebula of, in SIMBAD's spelling. `vdb` is the vdB nebula that the row is
    (`_vdb_of`)."""
    other = listed(row["other"])
    lists = [
        _nebulae(listed(row["ngc"]), _ngc),
        [[f"vdB {vdb}"]] if vdb else [],
        _nebulae(
            listed(row["vdbh"]), lambda i: [f"vdBH {i}"] if _VDBH.match(i) else []
        ),
        _nebulae(listed(row["ced"]), lambda i: [f"Ced {i}"]),
        _nebulae(listed(row["bran"]), lambda i: [f"BRAN {i}"]),
        [[f"DG {n}"] for n in (row["dg"], row["dg2"]) if n],
        [[f"[RK68] {row['rk']}"]] if row["rk"] and not row["rk_doubt"] else [],
        *(
            [[f"{word} {row[column]}"]] if row[column] else []
            for column, word in _NUMBERED
        ),
        *(_nebulae(other, _other(pattern, form)) for pattern, form in _OTHER),
    ]
    return [
        f"[M2003] {row['id']}",
        *(n for found in lists if len(found) == 1 for n in found[0]),
    ]


def claim_of(row: dict[str, str | None], vdb: str | None) -> CrossId | None:
    """The vdBH nebula that the row names alone, else the vdB nebula `vdb`."""
    items = listed(row["vdbh"])
    if len(items) == 1 and len(items[0]) == 1 and _VDBH.match(items[0][0]):
        source = van_den_bergh.HERBST_SOURCE
        return (source.catalogue, source.release, items[0][0])
    if vdb:
        source = van_den_bergh.SOURCE
        return (source.catalogue, source.release, vdb)
    return None


def _hd(row: dict[str, str | None]) -> list[str]:
    """The row's HD numbers, the first of a pair ("144667-8"); a number
    marked `?` is left out."""
    return [
        str(int(number[0]))
        for (item, *_) in listed(row["hd"])
        if "?" not in item and (number := re.match(r"\d+", item))
    ]


def _vdb_stars(path: Path = van_den_bergh.PATH) -> dict[str, set[str]]:
    """The HD and DM names of each vdB nebula's star, in SIMBAD's spelling."""
    found = {}
    for line in rows.read_lines(path):
        # "BD+57   22", "CD-2611359", "CP-27 1408".
        dm = field_of(line, 6, 15)
        hd = field_of(line, 17, 22)
        found[field_of(line, 2, 4)] = {
            *([f"HD {int(hd)}"] if hd.isdigit() else []),
            *(
                [f"{'CPD' if dm[:2] == 'CP' else dm[:2]}{dm[2:5]} {int(dm[5:])}"]
                if dm
                else []
            ),
        }
    return found


def _vdb_of(row: dict[str, str | None], stars: dict[str, set[str]]) -> str | None:
    """The vdB nebula that the row is: its vdB number, or the number of a
    part of it ("7a") whose row lists vdB's star (`_vdb_stars`)."""
    found = re.match(r"(\d+)(.*)", row["vdb"] or "")
    if not found:
        return None
    given = {
        *(n for (item, *_) in listed(row["dm"]) for (n,) in _durchmusterung(item)),
        *(f"HD {n}" for n in _hd(row)),
    }
    return found[1] if not found[2] or given & stars.get(found[1], set()) else None


def _degrees(text: str, scale: float) -> float:
    sign = -1 if text.startswith("-") else 1
    parts = [float(p) for p in text.lstrip("+-").split()]
    return sign * scale * rows.sexagesimal(*parts)


def _galaxy(row: dict[str, str | None]) -> bool:
    """Whether the row marks the nebula as perhaps a galaxy."""
    return (
        "gal?" in (row["class"] or "")
        or "galaxy?" in (row["comments"] or "").casefold()
    )


def read(path: Path = PATH) -> tuple[list[dict[str, Any]], int]:
    """The rows that are no galaxy, and the count of those that may be."""
    table = read_asu_tsv(path, COLUMNS).to_pylist()
    kept = [r for r in table if not _galaxy(r)]
    return kept, len(table) - len(kept)


@dataclass
class Magakian(NebulaCatalogue):
    """The merged reflection nebulae of Magakian."""

    source: Source = SOURCE
    path: Path = PATH
    vdb: Path = van_den_bergh.PATH

    def stage(self) -> Staged:
        table, galaxies = read(self.path)
        logger.info(
            "%s: %d rows that may be galaxies are left out", self.source.name, galaxies
        )
        stars = _vdb_stars(self.vdb)
        vdb = [_vdb_of(r, stars) for r in table]
        names = [names_of(r, v) for r, v in zip(table, vdb)]
        rows_of = Counter(n for found in names for n in set(found[1:]))
        kept = [[n for n in found[1:] if rows_of[n] == 1] for found in names]
        given = rows.staged(
            self.source,
            [r["id"] for r in table],
            np.array([_degrees(r["ra"], 15) for r in table]),
            np.array([_degrees(r["dec"], 1) for r in table]),
            np.full(len(table), np.nan),
            POSITION_ERROR,
            [NEBULA if "E" in (r["class"] or "") else REFLECTION for r in table],
            {},
            [
                [*others[:1], own[0], *others[1:]]
                if others and others[0].startswith(("NGC ", "IC "))
                else [own[0], *others]
                for own, others in zip(names, kept)
            ],
        )
        return given._replace(claims=[claim_of(r, v) for r, v in zip(table, vdb)])


def _durchmusterung(item: str) -> list[list[str]]:
    """SIMBAD's names of a DM number, one star each. The zones −22° and −23°
    are in both the BD and the CD."""
    if "?" in item or not (found := _DM.match(item)):
        return []
    cpd, sign, zone, number = found.groups()
    sign = sign or "+"
    south = int(zone) if sign == "-" else 0
    lists = ["CPD"] if cpd else ["BD"] * (south <= 23) + ["CD"] * (south >= 22)
    return [[f"{given}{sign}{int(zone):02d} {number}"] for given in lists]


def _star(item: str) -> list[str]:
    """SIMBAD's spellings of a star name: as written ("LkHa198", "Merope"), a
    variable ("V* FU Ori") or a Bayer letter ("* gam Cas", "* mu. Tau")."""
    word, _, rest = item.partition(" ")
    letter = _BAYER.get(word.casefold())
    return [item, f"V* {item}", f"* {letter} {rest}" if letter else f"* {item}"]


def star_idents(directory: Path = simbad_stars.OUT_DIR) -> Idents:
    """SIMBAD's well-known stars by their main identifier and identifiers,
    with their points."""
    basic = pcsv.read_csv(
        directory / simbad_stars.BASIC_FILE,
        convert_options=pcsv.ConvertOptions(
            include_columns=list(BASIC),
            column_types={"main_id": pa.string(), "otype": pa.string()},
        ),
    ).select(BASIC)
    basic = basic.take(pc.sort_indices(basic["oid"]))
    ident = pcsv.read_csv(
        directory / simbad_stars.IDENT_FILE,
        convert_options=pcsv.ConvertOptions(column_types={"id": pa.string()}),
    )
    names = pa.concat_arrays(
        [basic["main_id"].combine_chunks(), ident["id"].combine_chunks()]
    )
    oids = np.concatenate([basic["oid"].to_numpy(), ident["oidref"].to_numpy()])
    empty = np.zeros(0, np.int64)
    return Idents.of(spelling(names), oids, empty, empty, basic, empty)


def illuminating_stars(path: Path = PATH, stars: Idents | None = None) -> pa.Table:
    """PARENTS rows from each nebula to its connected stars, in the order
    that they light it: the first HD number, the `stars` (`star_idents`
    when not given) that a DM number or star name names within reach of the
    row, then the other HD numbers. The first that the registry holds wins."""
    table, _ = read(path)
    hd = [_hd(r) for r in table]
    asked = [
        (at, names)
        for at, r in enumerate(table)
        for names in (
            *(n for (item, *_) in listed(r["dm"]) for n in _durchmusterung(item)),
            *(
                _star(item)
                for (item, *_) in listed(r["other"])
                if not _REGION.match(item) and not any(p.match(item) for p, _ in _OTHER)
            ),
        )
    ]
    at = np.array([a for a, _ in asked], np.int64)
    names = pa.array([n for _, n in asked], pa.list_(pa.string()))
    stars = star_idents() if stars is None else stars
    ra = np.array([_degrees(r["ra"], 15) for r in table])
    dec = np.array([_degrees(r["dec"], 1) for r in table])
    oid, near = stars.placed(names, ra[at], dec[at], np.full(at.size, np.nan))
    found = (oid > 0) & near
    own = (SOURCE.catalogue, SOURCE.release)
    ids = [r["id"] for r in table]
    rest = [(ids[a], n) for a, given in enumerate(hd) for n in given[1:]]
    return pa.concat_tables(
        [
            parent_links(own, ids, van_den_bergh.HD, [h[0] if h else None for h in hd]),
            parent_links(
                own,
                [ids[a] for a in at[found].tolist()],
                SIMBAD_OID,
                [str(o) for o in oid[found].tolist()],
            ),
            parent_links(
                own, [i for i, _ in rest], van_den_bergh.HD, [n for _, n in rest]
            ),
        ]
    )
