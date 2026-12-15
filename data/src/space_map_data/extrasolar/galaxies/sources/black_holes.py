"""The central black holes of galaxies, as objects of their own.

Three sources give masses that count (`constants.galaxies.black_holes`):

- the paper table of `constants.galaxies.black_holes`;
- the AGN Black Hole Mass Database (Bentz & Katz 2015): reverberation
  masses with <f> = 4.3, and each AGN's position, redshift and other names.
  The page of each AGN names the papers of the lags and line widths that
  give its mass;
- van den Bosch 2016 (ApJ 831, 134), tables 2 and 3: masses from stellar
  and gas dynamics, masers and reverberation, with the distance of each.
  Its upper limits are no masses. Of its two rows of one galaxy, the better
  method stays. Its table 4 (globular clusters) is not read.

An entry finds the galaxy rows that it claims as a catalogue of values does
(`centres.Centres.rows`): by its names through SIMBAD, else by its position
within RADIUS at a redshift within MAX_DZ. van den Bosch gives no position,
so only its names place its entries. An entry whose host is in the galaxy
list claims the list's key: the Milky Way, "MW" in van den Bosch.

A hole is the hole of one galaxy. After the galaxy passes, `settle` finds the
object that each entry's claims reach in the run (`hosts`), and the entries
that reach one object are one hole. An entry whose claims reach no object
gives no hole. The hole's key is its galaxy's first cross id by `_priority`,
so it does not depend on the claim that reached the galaxy. GALAXY_BLACK_HOLES
mints the hole at its galaxy's position, with the galaxy as its parent. The
hole takes the mass of the best method, then of the first source of
BLACK_HOLE_MASS_SOURCES. Only that entry stages a row of its source, which
claims the hole.

A hole takes the Wikidata item of a supermassive black hole that is tied to
the item of its galaxy (`wikidata_simbad.read_holes`, `hole_items`). The
galaxy's item is a row of the Wikidata pass: the galaxy list's, or the item
of the galaxy's SIMBAD object. A hole with no such item has none. An item
that the pass puts on an object, such as a galaxy's own, keeps that object
and is no hole's.

Both catalogues ask for a citation. The AGN database also asks for the papers
of each measurement, which each of its masses cites (`mass_reference`).
"""

import csv
import html
import logging
import math
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies import black_holes
from space_map_data.constants.galaxies.literature import GALAXIES, MILKY_WAY
from space_map_data.constants.stars.class_basis import CONFIRMED
from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import HoleItem
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    PGC,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed
from space_map_data.extrasolar.galaxies.tree import PARENTS, Parents
from space_map_data.extrasolar.match import BLACK_HOLE_KIND
from space_map_data.extrasolar.sources.galaxies import (
    GALAXY_LIST,
    ITEM_SCHEMA,
    list_items,
    position,
)
from space_map_data.extrasolar.tables import (
    AGN_BLACK_HOLE_MASSES,
    BLACK_HOLE_LITERATURE,
    BLACK_HOLE_MASS_SOURCES,
    BLACK_HOLE_TABLE,
    CROSS_ID,
    GALAXY_BLACK_HOLES,
    VAN_DEN_BOSCH_2016,
)
from space_map_data.utils.arrays import find_sorted, floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "black-holes"
VAN_DEN_BOSCH_DIR = DIRECTORY / "van-den-bosch-2016"
AGN_DIR = DIRECTORY / "agn-black-hole-mass-database"
# arcsec, and the largest |Δz| of a position match.
RADIUS = 5.0
MAX_DZ = 0.01
# The number of example ids that a log line names.
EXAMPLES = 5
CLASS = "black hole"
HOST = ("black-hole", "host")
HOLES = Source(
    name=GALAXY_BLACK_HOLES,
    catalogue=HOST[0],
    release=HOST[1],
    home=BLACK_HOLE_TABLE,
    kind=BLACK_HOLE_KIND,
)
MASS_SOURCES = {
    name: Source(
        name=name,
        catalogue=name,
        release="name",
        home=BLACK_HOLE_TABLE,
        permanent=False,
        labels=True,
    )
    for name in BLACK_HOLE_MASS_SOURCES
}
HOLE_COLUMNS = (
    "catalogue_id",
    "mint",
    "match_ra",
    "match_dec",
    "name",
    "class",
    "class_basis",
)
MASS_COLUMNS = (
    "catalogue_id",
    "mint",
    "match_ra",
    "match_dec",
    "claims",
    "paper_mass",
    "paper_mass_lower",
    "paper_mass_upper",
    "mass_method",
    "paper_distance",
    "paper_distance_fitted",
    "mass_reference",
)
# The cross ids that name a galaxy best, in order (`_priority`).
NAMING = ((GALAXY_LIST.catalogue, GALAXY_LIST.release), PGC, SIMBAD_OID)
# van den Bosch's name of the Milky Way.
VAN_DEN_BOSCH_MILKY_WAY = "MW"
VAN_DEN_BOSCH_METHODS = {
    "maser": black_holes.MASER,
    "star": black_holes.STELLAR_DYNAMICS,
    "stars": black_holes.STELLAR_DYNAMICS,
    "gas": black_holes.GAS_DYNAMICS,
    "CO": black_holes.GAS_DYNAMICS,
    "reverb": black_holes.REVERBERATION,
}
# The 1-based bytes of each field of tables 2 and 3 and of refs.dat (ReadMe).
NAME = (1, 14)
DISTANCE = (18, 25)
LOG_MASS = (32, 36)
LOG_UPPER = (38, 41)
LOG_LOWER = (43, 46)
METHOD = (105, 110)
REFS = (112, 119)
REF_CODE = (1, 3)
BIBCODE = (5, 23)
PC_PER_MPC = 1e6
# A row of the AGN database's HTML table: the page of the AGN, its name, then
# the other names in the last cell, apart by &emsp;.
_AGN_ROW = re.compile(
    r"details\.php\?varname=(?P<page>\d+)'>\s*(?P<name>[^<]+?)\s*</a>"
    r".*<td>(?P<alt>[^<]*)</td>\s*$",
    re.DOTALL,
)
# The cells of a row of the table of measurements on an AGN's page: the line,
# its dates, the JAVELIN lag and its reference, the centroid and peak lags,
# the line dispersion and FWHM, their references, and the luminosity and its
# reference.
_MEASUREMENT_CELLS = 11
_CENTROID_LAG, _LINE_DISPERSION, _MEASUREMENT_REFERENCES = 4, 6, 8
_ROW = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_BIBCODE_LINK = re.compile(r"href='[^']*/abs/([^'/]+)")
_MEASUREMENTS = "Reverberation Measurements"
# A cell with no value.
_NONE = "..."
Claim = tuple[str, str, str]


def cross_id(claim: Claim) -> dict[str, str]:
    """A CROSS_ID item of `claim`."""
    return dict(zip(CROSS_ID.names, claim))


class Entry(NamedTuple):
    """A mass of one source. Masses in M☉ with their 1σ bounds; `distance`
    in pc, NaN for none; `references`, the keys or bibcodes of its works;
    `host`, a key of the galaxy list or None; `fits_distance`, true where
    the work fits `distance` with the mass."""

    id: str
    names: list[str]
    ra: float
    dec: float
    z: float
    mass: float
    lower: float
    upper: float
    method: str
    distance: float
    references: tuple[str, ...]
    host: str | None = None
    fits_distance: bool = False


class Reached(NamedTuple):
    """An entry that claims galaxy rows, with its host's position."""

    source: str
    entry: Entry
    claims: list[Claim]
    ra: float
    dec: float


def _logs(log_mass: float, plus: float, minus: float) -> tuple[float, float, float]:
    return 10.0**log_mass, 10.0 ** (log_mass - minus), 10.0 ** (log_mass + plus)


def _rank(entry: Entry) -> int:
    return black_holes.METHODS.index(entry.method)


def read_literature() -> list[Entry]:
    found = []
    for key, hole in black_holes.LITERATURE.items():
        found.append(
            Entry(
                key,
                list(hole.host_names),
                math.nan,
                math.nan,
                math.nan,
                hole.mass,
                hole.mass - hole.mass_error,
                hole.mass + hole.mass_error,
                hole.method,
                hole.distance,
                (hole.reference,),
                hole.host,
                hole.fits_distance,
            )
        )
    return found


def read_van_den_bosch(directory: Path = VAN_DEN_BOSCH_DIR) -> list[Entry]:
    """The masses of tables 2 and 3, the better methods first."""
    refs = rows.read_lines(directory / "refs.dat")
    bibcodes = dict(
        zip(rows.texts(refs, *REF_CODE), rows.texts(refs, *BIBCODE), strict=True)
    )
    best: dict[str, Entry] = {}
    limits = 0
    for name in ("table2.dat", "table3.dat"):
        lines = rows.read_lines(directory / name)
        log_mass, plus, minus = (
            rows.numbers(lines, *at) for at in (LOG_MASS, LOG_UPPER, LOG_LOWER)
        )
        distance = rows.numbers(lines, *DISTANCE) * PC_PER_MPC
        methods = rows.texts(lines, *METHOD)
        for at, galaxy in enumerate(rows.texts(lines, *NAME)):
            # A lower error that reaches zero mass marks an upper limit.
            if not log_mass[at] > 0 or not minus[at] < log_mass[at]:
                limits += 1
                continue
            # Codes apart by commas or semicolons; "56a" is reference 56.
            codes = re.findall(r"\d+", rows.texts(lines, *REFS)[at])
            entry = Entry(
                galaxy,
                [galaxy],
                math.nan,
                math.nan,
                math.nan,
                *_logs(log_mass[at], plus[at], minus[at]),
                VAN_DEN_BOSCH_METHODS[methods[at]],
                float(distance[at]),
                tuple(bibcodes[code] for code in codes),
                MILKY_WAY if galaxy == VAN_DEN_BOSCH_MILKY_WAY else None,
            )
            if galaxy not in best or _rank(entry) < _rank(best[galaxy]):
                best[galaxy] = entry
    logger.info(
        "%s: %d masses, %d upper limits left out", VAN_DEN_BOSCH_2016, len(best), limits
    )
    return sorted(best.values(), key=_rank)


def read_agn_references(page: Path) -> tuple[str, ...]:
    """The bibcodes of the measurements of an AGN's page that have both a
    centroid lag and a line dispersion, which give its mass, each once."""
    text = page.read_text(encoding="latin-1")
    found: dict[str, None] = {}
    for row in _ROW.findall(text[text.find(_MEASUREMENTS) :]):
        cells = _CELL.findall(row)
        if len(cells) != _MEASUREMENT_CELLS:
            continue
        values = [re.sub(r"<[^>]+>", " ", cells[at]).strip() for at in range(8)]
        if values[_CENTROID_LAG].startswith(_NONE) or values[
            _LINE_DISPERSION
        ].startswith(_NONE):
            continue
        for bibcode in _BIBCODE_LINK.findall(cells[_MEASUREMENT_REFERENCES]):
            found[unquote(bibcode)] = None
    return tuple(found)


def read_agn(directory: Path = AGN_DIR) -> list[Entry]:
    """The reverberation masses, with the other names of the HTML table and
    the works of each AGN's page. An AGN with no page or no downloaded page
    has no works."""
    page = (directory / "agnmass.html").read_text(encoding="ascii")
    others: dict[str, list[str]] = {}
    pages: dict[str, str] = {}
    for row in re.findall(r"<tr>(.*?)</tr>", page, re.DOTALL):
        found = _AGN_ROW.search(row)
        if found is not None:
            others[found["name"]] = html.unescape(found["alt"]).split()
            pages[found["name"]] = found["page"]
    lines = rows.read_lines(directory / "mbh.csv")
    header = next(at for at, line in enumerate(lines) if line.startswith("Object,"))
    entries = []
    unpaged = 0
    for name, ra, dec, z, log_mass, plus, minus in csv.reader(lines[header + 1 :]):
        if log_mass.upper() == "NAN":
            continue
        details = directory / f"details-{pages.get(name)}.html"
        paged = name in pages and details.exists()
        unpaged += not paged
        entries.append(
            Entry(
                name,
                [name, *others.get(name, [])],
                rows.degrees(ra, True),
                rows.degrees(dec, False),
                float(z),
                *_logs(float(log_mass), float(plus), float(minus)),
                black_holes.REVERBERATION,
                math.nan,
                read_agn_references(details) if paged else (),
            )
        )
    if unpaged:
        logger.warning(
            "%s: %d AGN with no page of works", AGN_BLACK_HOLE_MASSES, unpaged
        )
    return entries


READERS: dict[str, Callable[[], list[Entry]]] = {
    BLACK_HOLE_LITERATURE: read_literature,
    AGN_BLACK_HOLE_MASSES: read_agn,
    VAN_DEN_BOSCH_2016: read_van_den_bosch,
}


def _priority(claim: Claim) -> tuple[int, int, str]:
    """The order of a galaxy's cross ids: those of NAMING, then the others;
    the smaller number first."""
    kind = claim[:2]
    rank = NAMING.index(kind) if kind in NAMING else len(NAMING)
    number = int(claim[2]) if kind in (PGC, SIMBAD_OID) else 0
    return rank, number, "/".join(claim)


def _host_place(
    entry: Entry, claims: list[Claim], idents: Idents
) -> tuple[float, float]:
    """The position of an entry's host: the galaxy list's, the entry's own,
    else its SIMBAD object's or its PGC number's; NaN for none."""
    if entry.host is not None:
        return position(GALAXIES[entry.host])
    if math.isfinite(entry.ra):
        return entry.ra, entry.dec
    for catalogue, release, given in sorted(claims, key=_priority):
        if (catalogue, release) == SIMBAD_OID:
            oids = idents.basic["oid"].to_numpy()
            at = int(find_sorted(oids, np.array([int(given)]))[0])
            if at >= 0:
                return (
                    float(idents.basic["ra"][at].as_py()),
                    float(idents.basic["dec"][at].as_py()),
                )
        if (catalogue, release) == PGC:
            ra, dec = idents.place_of(np.array([int(given)]))
            if np.isfinite(ra[0]):
                return float(ra[0]), float(dec[0])
    return math.nan, math.nan


def hosts(
    run: IngestRun, claims: Sequence[list[Claim]], ra: np.ndarray, dec: np.ndarray
) -> tuple[np.ndarray, dict[int, Claim]]:
    """The object that each entry's `claims` reach in the run, 0 for none,
    and the cross id that names each object. `ra` and `dec` (deg) are each
    entry's host place, NaN for none.

    As in the engine, the newest link in a region holds. The entry's region
    comes before its neighbours, and its first claim by `_priority` that
    reaches an object holds. An object's name is its first cross id by
    `_priority`, of the catalogues of NAMING and of the claims, in the regions
    where a claim reaches it.
    """
    placed = np.flatnonzero(np.isfinite(ra))
    homes = dict(
        zip(
            placed.tolist(),
            sky.region_of(sky.cells(ra[placed], dec[placed])).tolist(),
            strict=True,
        )
    )
    hoods = {home: [home, *sky.neighbour_regions(home)] for home in homes.values()}
    wanted = {claim for given in claims for claim in given}
    ids = pa.array(sorted({claim[2] for claim in wanted}), pa.string())
    kinds = sorted({claim[:2] for claim in wanted} | set(NAMING))
    # Region → claim → the key of its newest link there.
    found: dict[int, dict[Claim, int]] = {}
    named: dict[int, set[Claim]] = defaultdict(set)
    for region in sorted({near for hood in hoods.values() for near in hood}):
        links = run.links(region, kinds)
        hit = links.filter(pc.is_in(links["catalogue_id"], value_set=ids))
        here: dict[Claim, int] = {}
        for catalogue, release, catalogue_id, key in zip(
            *(hit[name].to_pylist() for name in (*CROSS_ID.names, "key"))
        ):
            if (catalogue, release, catalogue_id) in wanted:
                here[catalogue, release, catalogue_id] = key
        found[region] = here
        reaching = pa.array(sorted(set(here.values())), pa.int64())
        mine = links.filter(pc.is_in(links["key"], value_set=reaching))
        for catalogue, release, catalogue_id, key in zip(
            *(mine[name].to_pylist() for name in (*CROSS_ID.names, "key"))
        ):
            named[key].add((catalogue, release, catalogue_id))
    keys = np.zeros(len(claims), np.int64)
    for at, home in homes.items():
        for claim in sorted(claims[at], key=_priority):
            held = [found[near][claim] for near in hoods[home] if claim in found[near]]
            if held:
                keys[at] = held[0]
                break
    names = {
        int(key): min(named[int(key)], key=_priority)
        for key in np.unique(keys[keys != 0])
    }
    return keys, names


def hole_items(
    items: Iterable[HoleItem],
    galaxy_holes: Mapping[str, int],
    galaxies: Collection[str],
) -> tuple[dict[int, HoleItem], list[str]]:
    """The item of each hole, by its key, and the items that reach two holes
    or more.

    `galaxy_holes` gives the key of the hole of each galaxy item. An item reaches
    the hole of each galaxy item that it is tied to. An item of `galaxies`,
    the items that the Wikidata pass puts on objects, reaches nothing. An
    item that reaches two holes claims none. Of the items on one hole, the
    item with the most articles keeps it, then the lowest QID.
    """
    reached: dict[str, set[int]] = defaultdict(set)
    of: dict[str, HoleItem] = {}
    for item in items:
        of[item.qid] = item
        if item.qid not in galaxies and item.host in galaxy_holes:
            reached[item.qid].add(galaxy_holes[item.host])
    found: dict[int, HoleItem] = {}
    for qid in sorted(reached, key=lambda qid: (-of[qid].articles, int(qid[1:]))):
        if len(reached[qid]) == 1:
            found.setdefault(next(iter(reached[qid])), of[qid])
    return found, sorted(qid for qid, keys in reached.items() if len(keys) > 1)


def _galaxy_keys(run: IngestRun, items: pa.Table, wanted: set[str]) -> dict[str, int]:
    """The key of the object of each galaxy item of `wanted` in the run."""
    items = items.filter(
        pc.is_in(items["catalogue_id"], value_set=pa.array(sorted(wanted), pa.string()))
    )
    if not items.num_rows:
        return {}
    keys, _ = hosts(
        run,
        [[tuple(c.values()) for c in claims] for claims in items["claims"].to_pylist()],
        floats(items, "match_ra"),
        floats(items, "match_dec"),
    )
    return {
        qid: key
        for qid, key in zip(items["catalogue_id"].to_pylist(), keys.tolist())
        if key
    }


def _staged(source: Source, found: list[dict], keys: Sequence[str]) -> pa.Table:
    return rows.staged(source, {k: [row[k] for row in found] for k in keys}, None, None)


@dataclass
class Masses:
    """The pass of one source of masses: the rows that `BlackHoles.settle`
    stages."""

    owner: BlackHoles
    source: Source
    families: frozenset[str] = GALAXY_FAMILIES

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        return []

    def settle(self, run: IngestRun) -> list[pa.Table]:
        return [self.owner.staged.pop(self.source.name)]

    def parents(self) -> list[Parents]:
        return []


@dataclass
class BlackHoles:
    """The pass that mints the holes. `batches` finds the galaxy rows that
    the entries of all sources claim, and `settle`, after the galaxy passes,
    gives the hole rows. The passes of the sources (`masses`) add the
    masses."""

    centres: Centres
    readers: dict[str, Callable[[], list[Entry]]] = field(
        default_factory=lambda: dict(READERS)
    )
    # The Wikidata items of supermassive black holes, read by `batches`.
    read_items: Callable[[], list[HoleItem]] = wikidata_simbad.read_holes
    source: Source = HOLES
    families: frozenset[str] = GALAXY_FAMILIES
    # The rows of each source of masses, set by `settle`.
    staged: dict[str, pa.Table] = field(default_factory=dict)
    # (source, id) of the entries that claim no galaxy row, and of those whose
    # claims reach no object of the run.
    unmatched: list[tuple[str, str]] = field(default_factory=list)
    unreached: list[tuple[str, str]] = field(default_factory=list)
    # (source, id) of the entries whose galaxy an earlier entry of the same
    # source reaches, by method.
    shared: list[tuple[str, str]] = field(default_factory=list)
    # The rows of the Wikidata pass for the items of the holes, set by `settle`.
    items: pa.Table = field(default_factory=ITEM_SCHEMA.empty_table)
    _entries: dict[str, list[Entry]] | None = None
    _reached: list[Reached] = field(default_factory=list)
    _holes: list[HoleItem] = field(default_factory=list)
    _parents: list[Parents] = field(default_factory=list)

    def masses(self) -> list[Masses]:
        """The passes of the sources of masses, in source order."""
        return [Masses(self, source) for source in MASS_SOURCES.values()]

    def _read(self) -> dict[str, list[Entry]]:
        if self._entries is None:
            self._entries = {
                name: self.readers[name]() for name in BLACK_HOLE_MASS_SOURCES
            }
        return self._entries

    def names(self) -> pa.Array:
        return pa.array(
            [n for found in self._read().values() for e in found for n in e.names],
            pa.string(),
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        """No rows: `settle` gives them. Finds the claims of the entries and
        reads the items of holes, so that a missing list fails before the
        passes."""
        self._holes = self.read_items()
        claimed: list[tuple[str, Entry, list[Claim]]] = []
        for name, entries in self._read().items():
            listed = [e for e in entries if e.host is None]
            claimed += [
                (name, e, [(GALAXY_LIST.catalogue, GALAXY_LIST.release, e.host)])
                for e in entries
                if e.host is not None
            ]
            if not listed:
                continue
            found = self.centres.rows(
                MASS_SOURCES[name],
                idents,
                Listed(
                    ids=[e.id for e in listed],
                    ra=np.array([e.ra for e in listed]),
                    dec=np.array([e.dec for e in listed]),
                    values={},
                    names=[e.names for e in listed],
                    z=np.array([e.z for e in listed]),
                ),
                RADIUS,
                MAX_DZ,
                twins=True,
            )
            claims = dict(
                zip(found["catalogue_id"].to_pylist(), found["claims"].to_pylist())
            )
            for entry in listed:
                if entry.id in claims:
                    given = [tuple(c.values()) for c in claims[entry.id]]
                    claimed.append((name, entry, given))
                else:
                    self.unmatched.append((name, entry.id))
        self._reached = [
            Reached(name, entry, claims, *_host_place(entry, claims, idents))
            for name, entry, claims in claimed
        ]
        self._entries = None
        return []

    def settle(self, run: IngestRun, galaxy_items: pa.Table) -> list[pa.Table]:
        """The hole rows, one for each object of the run that the entries
        reach. Sets the rows of the sources of masses and the items of the
        holes. `galaxy_items` are the rows of the Wikidata pass for the
        objects of the catalogues."""
        reached = self._reached
        keys, names = hosts(
            run,
            [r.claims for r in reached],
            np.array([r.ra for r in reached], np.float64),
            np.array([r.dec for r in reached], np.float64),
        )
        placeless = [r.entry.id for r in reached if not math.isfinite(r.ra)]
        self.unreached += [
            (r.source, r.entry.id)
            for r, key in zip(reached, keys.tolist(), strict=True)
            if key == 0 and math.isfinite(r.ra)
        ]
        groups: dict[int, list[Reached]] = defaultdict(list)
        for found, key in zip(reached, keys.tolist(), strict=True):
            if key:
                groups[key].append(found)
        galaxies = pa.concat_tables(
            [list_items(), galaxy_items.select(ITEM_SCHEMA.names)]
        )
        held = {
            qid: key
            for qid, key in _galaxy_keys(
                run, galaxies, {item.host for item in self._holes}
            ).items()
            if key in groups
        }
        found_items, two = hole_items(
            self._holes, held, set(galaxies["catalogue_id"].to_pylist())
        )
        places = run.positions(np.array(sorted(groups), np.int64))
        at = dict(
            zip(
                places["key"].to_pylist(),
                zip(places["ra"].to_pylist(), places["dec"].to_pylist()),
            )
        )
        holes: list[dict] = []
        values: dict[str, list[dict]] = {name: [] for name in BLACK_HOLE_MASS_SOURCES}
        links: list[dict] = []
        items: list[dict] = []
        for key, found in groups.items():
            found = sorted(
                found,
                key=lambda r: (_rank(r.entry), BLACK_HOLE_MASS_SOURCES.index(r.source)),
            )
            best = found[0]
            sources: set[str] = set()
            for r in found:
                if r.source in sources:
                    self.shared.append((r.source, r.entry.id))
                sources.add(r.source)
            ra, dec = at.get(key, (best.ra, best.dec))
            hole = cross_id((*HOST, ":".join(names[key])))
            papers = [
                black_holes.LITERATURE[r.entry.id]
                for r in found
                if r.source == BLACK_HOLE_LITERATURE
            ]
            named = [paper.name for paper in papers if paper.name]
            if key in found_items:
                items.append(
                    {
                        "catalogue_id": found_items[key].qid,
                        "match_ra": ra,
                        "match_dec": dec,
                        "claims": [hole],
                        "name": None,
                        "mint": False,
                    }
                )
            holes.append(
                {
                    "catalogue_id": hole["catalogue_id"],
                    "mint": True,
                    "match_ra": ra,
                    "match_dec": dec,
                    "name": named[0] if named else None,
                    "class": CLASS,
                    "class_basis": CONFIRMED,
                }
            )
            entry = best.entry
            values[best.source].append(
                {
                    "catalogue_id": entry.id,
                    "mint": False,
                    "match_ra": ra,
                    "match_dec": dec,
                    "claims": [hole],
                    "paper_mass": entry.mass,
                    "paper_mass_lower": entry.lower,
                    "paper_mass_upper": entry.upper,
                    "mass_method": entry.method,
                    "paper_distance": entry.distance,
                    "paper_distance_fitted": entry.fits_distance,
                    "mass_reference": [
                        {"source": best.source, "reference": reference}
                        for reference in entry.references
                    ]
                    or None,
                }
            )
            links.append({"child": hole, "parent": cross_id(names[key])})
        self._parents = [
            Parents("central black holes", pa.Table.from_pylist(links, schema=PARENTS))
        ]
        self.items = pa.Table.from_pylist(items, ITEM_SCHEMA)
        self.staged = {
            name: _staged(MASS_SOURCES[name], found, MASS_COLUMNS)
            for name, found in values.items()
        }
        logger.info(
            "Central black holes: %d entries claim galaxy rows, %d claim none;"
            " %d holes; %d share the galaxy of another entry of their source%s;"
            " %d reach no object of the run%s; %d have no position%s; masses: %s",
            len(reached),
            len(self.unmatched),
            len(holes),
            len(self.shared),
            _examples(id_ for _, id_ in self.shared),
            len(self.unreached),
            _examples(id_ for _, id_ in self.unreached),
            len(placeless),
            _examples(placeless),
            ", ".join(f"{name} {len(found)}" for name, found in values.items()),
        )
        kept = {item.qid for item in found_items.values()}
        left = sorted({item.qid for item in self._holes} - kept - set(two))
        logger.info(
            "Central black holes: %d Wikidata items of holes keep a hole%s; %d"
            " reach two%s; %d reach none, are items of objects or lose theirs to"
            " an item with more articles%s",
            len(kept),
            _examples(sorted(kept)),
            len(two),
            _examples(two),
            len(left),
            _examples(left),
        )
        return [_staged(self.source, holes, HOLE_COLUMNS)]

    def parents(self) -> list[Parents]:
        return self._parents


def _examples(ids: Iterable[str]) -> str:
    found = list(ids)
    return f" ({', '.join(found[:EXAMPLES])})" if found else ""
