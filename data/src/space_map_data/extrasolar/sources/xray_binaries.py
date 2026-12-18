"""The X-ray binaries of Fortin et al.: the low-mass (2024) and high-mass
(2023) catalogues, with what WATCHDOG and BlackCAT add to their black holes,
the black holes of WATCHDOG and BlackCAT that Fortin lacks, and the binaries
of other galaxies that papers resolve (`constants.stars.xray_papers`).

A row is one X-ray binary. It gives the X-ray binary table its facts and
its object a name (after a Wikidata label) and a class. A binary in both
catalogues is read once, from the low-mass one, which lists more of its
facts: a high-mass row is left out when a low-mass row shares its Gaia id,
or a name or a position within MATCH_RADIUS. A shared name farther apart is
one that Fortin gives a neighbour (MAXI J1631-479 and AX J1631.9-4752).
- A Fortin row lies at the position of its Main_ID when that is a J2000
  designation to the arcsecond and the row's own position is over
  DESIGNATION_SLACK from it (`_placed`). Fortin's position, Gaia star and
  best_ID then belong to another source (1E 1740.7-2942 on the row of
  2CXO J174445.4-295045).
- Gaia sees it when the Gaia DR3 counterpart that Fortin names is the one
  Gaia star of the run within COUNTERPART_RADIUS of the catalogue position
  (`keep_counterparts`): a catalogue can name a neighbour, or an id that
  Gaia DR3 lacks. OTHER_COUNTERPARTS (`constants.stars.compact_masses`)
  drops a counterpart that a paper shows to be another star. That star is
  then no SIMBAD object of the binary either (`XrayBinary.other_star`).
- Else SIMBAD sees it when a SIMBAD row of the run is the object of its
  Main_ID, SIMBAD's main identifier. Else that row is the object whose main
  identifier, as `name_key` compares, is its Main_ID or an alias, within
  MATCH_RADIUS. Else it is the one SIMBAD row within SIMBAD_RADIUS or within
  its own position error, at most MATCH_RADIUS (`simbad_counterparts`).
- Else SIMBAD sees it as a node of several stars, an object with children
  that is no row, by a name, else within its reach. The binary takes the
  node, and SIMBAD's trees drop it (`systems.simbad.read_simbad`): the
  donor's row is the binary's point when DONORS names it, and the node's
  other stars are no members of the binary. A binary of the papers gives
  them its galaxy as their parent. A binary with no named donor is a system
  of its own that claims the node.
- The point that Gaia or SIMBAD sees is the binary: the row claims it, and
  gives it the catalogue distance. The star systems, which come before the
  pass, read that distance too (`systems.ingest.RunResolver`). A Gaia star
  that fails the cut against spurious stars, which no other row mints, takes
  an ID by the binary (`gaia_counterparts`).
- Else the binary is a system of its own (`systems.catalogue`): a root of
  the System table at the catalogue position, with the catalogue distance,
  that the row claims through its catalogue id. It has no Point source row.

The compact object (`compact`):
- a star when the newest paper finds one in its place: the binary has none.
- else a black hole when a catalogue or a paper says so. It is `confirmed` when a
  dynamical mass puts it over 3 M☉: WATCHDOG class A, BlackCAT's dynamical
  flag, or a paper (`constants.stars.compact_masses`). It is a `candidate`
  when nothing confirms it, or when a source disagrees: a paper's mass under
  3 M☉ or an older paper's star, or a neutron star in Fortin, pulsations or
  type I bursts. Fortin's
  status says whether the binary is real, not its black hole.
- else a neutron star when it pulses or bursts;
- else a compact object: the catalogues do not know.
A binary is resolved when its compact object is a black hole or a neutron
star, or a compact object of a measured orbital period: its point or its root
holds the donor and the compact object (`system_pairs`). Else it is unresolved, and its point's class is "X-ray
binary", as is that of a resolved point that holds no pair of its own
(`engine_rows`). A point whose compact object is a star keeps the class of
its other sources.

WATCHDOG and BlackCAT join a Fortin row by a name of their object, else by
position: within 3σ of Fortin's position error, at least JOIN_FLOOR, at most
MATCH_RADIUS. A black hole that joins none is a binary of its own
catalogue, WATCHDOG's before BlackCAT's, which joins it the same way. Its
other names are its aliases. Such a binary is in a Magellanic Cloud when it
is in the Cloud's field, its distance does not put it nearer, and its point
has no 5σ parallax that passes `gaia.dr4_quality` (`_cloud`). The field is
`sources.distances.CLOUDS`. The Cloud's galaxy is its parent (`galaxy_parents`). Fortin's catalogues hold
Galactic binaries only, some of them in the field of a Cloud.

A binary of the papers (XRB_PAPERS) is a high-mass binary in a galaxy, its
parent by PGC number. Its row has the values of its constants in the
columns of a Fortin row. With no distance of its own, it takes its galaxy's
adopted distance at the commit (`galaxies.tree`).

The distance of a binary is a paper's when DISTANCES
(`constants.stars.compact_masses`) has one: a radio parallax (`parallax`)
or another method (`independent`). The catalogues name no method, so a
paper settles their disagreements and labels their radio parallaxes.
OTHER_STARS drops a catalogue distance of another star. A radio parallax
and a 5σ Gaia parallax of the point are one kind of measurement: the
smaller relative error wins (`placement`). The cluster's distance outranks
that parallax. Every other distance ranks below it. Without a paper, the
distance is the best of WATCHDOG's (not its assumed 5 ± 3 kpc), BlackCAT's
and Fortin's (not an assumed one), by kind (`_RANKS`):
- the distance of the binary's globular cluster (`cluster`), when Fortin's
  cites a catalogue of clusters (CLUSTER_REFERENCES) and the cluster has a
  mean parallax (Vasiliev & Baumgardt 2021). Fortin links a binary to a
  cluster by its position alone. So a point with a 5σ parallax that passes
  `gaia.dr4_quality` and is more than CLUSTER_SIGMA from the cluster's mean
  parallax is a star of the field: the binary takes its best other distance
  (`keep_cluster_members`). A point with no such parallax keeps the
  cluster's distance. Fortin's distance of a cluster with no mean parallax
  is a measure;
- a measure;
- an estimate (ESTIMATE): a value with no error, one that the catalogue
  marks approximate (`~`) or uncertain (`:`), or the middle of a range as
  narrow as the pulsars' (`pulsars.distance.MAX_BOUNDS_WIDTH`), whose ends
  are its bounds. It has no bounds without an error;
- Fortin's Gaia distance (GEOMETRIC): Bailer-Jones's from the DR3 parallax
  of the star that Fortin names.
In a kind, the catalogue of PREFERENCE wins. Fortin cites a paper for its
other distance (`distance_reference`). A limit or a wider range is no
distance. A cell of the online BlackCAT can hold several values: the best
kind counts, then the smallest relative error. Fortin writes -1 or -99, and
the high-mass catalogue 0, for no error. A binary in a Cloud takes the
Cloud's surface distance. The catalogues give it an
older distance of the Cloud. WATCHDOG's 48.1 kpc of LMC X-3 is the LMC
distance modulus of 18.41 that Orosz et al. adopt.

The other facts:
- The orbital period is in days: a paper's ephemeris
  (`constants.stars.xray_ephemerides`), else Fortin's. Fortin's low-mass
  catalogue gives hours, the high-mass one days. The donor's mass is that of
  the paper that gives the compact object's mass, range or limit, else
  Fortin's. A period or a donor mass that Fortin flags as assumed in a model
  keeps its value, with `orbital_period_assumed` or `donor_mass_assumed`.
- A paper's range of the compact object's mass is kept, and its middle is
  the mass of the held star (`XrayBinary.mass_from_range`). A lower limit
  gives no mass.
- The orbital inclination (`_inclination`) is a paper's
  (`constants.stars.compact_masses`), else WATCHDOG's or BlackCAT's with the
  tightest bounds: a value with its 1σ error, then a range, then a value
  with no error, then a limit. WATCHDOG's comes first among equals.
- For the accretion disk of the export (`export.extrasolar.disks`):
  BlackCAT's optical and infrared AB magnitudes at the peak of the outburst
  and in quiescence, but no limit and none that BlackCAT did not bring to
  AB; its E(B−V); WATCHDOG's bolometric luminosity averaged over 1996-2015;
  and the axis of the disk on the sky where a paper measures it
  (`constants.stars.disk_axes`).
"""

import html
import json
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.constants.stars.black_holes import BLACK_HOLE
from space_map_data.constants.stars.class_basis import CANDIDATE, CONFIRMED
from space_map_data.constants.stars.compact_masses import (
    BLACKCAT_CATALOGUE,
    DISTANCES,
    DONORS,
    HMXB_CATALOGUE,
    INCLINATIONS,
    LMXB_CATALOGUE,
    MEASUREMENTS,
    OTHER_COUNTERPARTS,
    OTHER_STARS,
    PAPERS_CATALOGUE,
    WATCHDOG_CATALOGUE,
    Distance,
    Inclination,
    Measurement,
    says_black_hole,
)
from space_map_data.constants.stars.disk_axes import AXES
from space_map_data.constants.stars.families import NEUTRON_STAR, X_RAY_TRANSIENT
from space_map_data.constants.stars.literature import StarKey
from space_map_data.constants.stars.xray_ephemerides import EPHEMERIDES
from space_map_data.constants.stars.xray_papers import BINARIES, PaperBinary
from space_map_data.download.cds import README, read_fixed_width
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.clusters.baumgardt import (
    PARALLAX_FILE,
    cluster_key,
    mean_parallaxes,
)
from space_map_data.extrasolar.clusters.rows import cloud_links
from space_map_data.extrasolar.engine import (
    MATCH_FIELDS,
    IngestRun,
    Source,
    key_region,
)
from space_map_data.extrasolar.galaxies.idents import PGC
from space_map_data.extrasolar.galaxies.tree import Parents, parent_links
from space_map_data.extrasolar.placement import GEOMETRIC, MIN_PARALLAX_SNR
from space_map_data.extrasolar.pulsars.distance import CLUSTER, MAX_BOUNDS_WIDTH
from space_map_data.extrasolar.sources.distances import (
    CLOUDS,
    MAGELLANIC_CLOUDS,
    Cloud,
)
from space_map_data.extrasolar.sources.gaia import (
    DR3_EPOCH,
    DR3_NAMED_PASS,
    DR3_PASS,
    GAIA_DR4,
    dr4_quality,
)
from space_map_data.extrasolar.sources.hipparcos import claim_lists
from space_map_data.extrasolar.sources.literature import LITERATURE
from space_map_data.extrasolar.sources.magellanic import (
    OLD,
    SURFACE,
    YOUNG,
    compact_depth,
)
from space_map_data.extrasolar.sources.simbad import (
    SIMBAD,
    SimbadList,
    SimbadObject,
    star_name,
)
from space_map_data.extrasolar.sources.xray_orbits import HIGH_MASS, LOW_MASS
from space_map_data.extrasolar.systems.nodes import SYSTEM_CLAIMS
from space_map_data.extrasolar.systems.pairs import PAIRS
from space_map_data.extrasolar.tables import (
    BLACKCAT,
    FORTIN_HMXB,
    FORTIN_LMXB,
    METADATA,
    POINT_SOURCE,
    SYSTEM_TABLE,
    WATCHDOG,
    X_RAY_BINARY,
    XRB_PAPERS,
)
from space_map_data.utils.arrays import find_sorted
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

GAIA_DR3 = ("gaia", "dr3")
CATALOGUES = {
    FORTIN_LMXB: LMXB_CATALOGUE,
    FORTIN_HMXB: HMXB_CATALOGUE,
    WATCHDOG: WATCHDOG_CATALOGUE,
    BLACKCAT: BLACKCAT_CATALOGUE,
    XRB_PAPERS: PAPERS_CATALOGUE,
}
# A binary that no point is mints a root of the System table, in the
# star-systems pass.
SOURCES = {
    name: Source(name=name, catalogue=catalogue, release=release, home=SYSTEM_TABLE)
    for name, (catalogue, release) in CATALOGUES.items()
}

DIRECTORY = SOURCES_CATALOGUES_DIR / "black-holes"
LMXB_FILE = DIRECTORY / "fortin-lmxb" / "LMXBwebcat_latest.csv"
HMXB_FILE = DIRECTORY / "fortin-hmxb" / "HMXBwebcat_latest.csv"
WATCHDOG_DIR = DIRECTORY / "watchdog"
BLACKCAT_DIR = DIRECTORY / "blackcat-2016"
BLACKCAT_ONLINE_FILE = DIRECTORY / "blackcat" / "transients.html"
INPUT_DIRS = (
    LMXB_FILE.parent,
    HMXB_FILE.parent,
    WATCHDOG_DIR,
    BLACKCAT_DIR,
    BLACKCAT_ONLINE_FILE.parent,
)
# The distribution tiers of the catalogues read.
TIERS = tuple(
    catalogue.distribution
    for catalogue in load_catalogues(DIRECTORY.name)
    if catalogue.key in {found.name for found in INPUT_DIRS}
)

# The class of a point that holds an unresolved X-ray binary.
X_RAY_BINARY_CLASS = "X-ray binary"
COMPACT_OBJECT = "compact object"
# The compact object that the newest paper finds to be a star.
STAR = "star"
RESOLVED = frozenset({BLACK_HOLE, NEUTRON_STAR})
# The `known` word of the compact object of a resolved binary.
X_RAY = "x-ray"
# Arcsec: the radius of the research's own cross-match of these catalogues.
MATCH_RADIUS = 30.0
# Arcsec: an object joins a Fortin row that gives a position error within 3σ,
# and at least this close: its own position may be coarser. Fortin's precise
# positions tell apart the transients of crowded fields, such as MAXI
# J1744-294, 19″ from a Fortin binary near Sgr A*.
JOIN_FLOOR = 4.0
# Arcsec: the Gaia counterpart is the one Gaia star this close to the
# catalogue position. The stars within REACH are looked up, as one moves
# well under the difference between the epochs.
COUNTERPART_RADIUS = 2.0
REACH = 2 * COUNTERPART_RADIUS
# Arcsec: SIMBAD's object of a binary that Gaia does not see is the one SIMBAD
# row this close, or within its own position error, when its Main_ID names
# none.
SIMBAD_RADIUS = 1.0
# SIMBAD's prefix of an X-ray source's main identifier ("X LMC X-3").
SIMBAD_X_RAY = re.compile(r"^X\s+")
# A J2000 designation that gives the second of RA and the arcsecond of Dec:
# "2CXO J174445.4-295045", "2MASS J17325067-2730015".
DESIGNATION = re.compile(
    r"\bJ(\d{2})(\d{2})(\d{2})\.?(\d*)([+-])(\d{2})(\d{2})(\d{2})\.?(\d*)\b"
)
# Arcsec: a row farther than this from its designation is at another source.
# It is well over the truncation of a designation and the errors of the
# X-ray catalogues that give one.
DESIGNATION_SLACK = 60.0
SIMBAD_OID = (SIMBAD.catalogue, SIMBAD.release)
# The sources of the positions of the Gaia stars of the run.
GAIA_STARS = (GAIA_DR4.name, DR3_PASS, DR3_NAMED_PASS)
# Fortin's flag of a value assumed in a model.
ASSUMED = 2
# WATCHDOG's stand-in distance (kpc), its error, where none is known.
WATCHDOG_STAND_IN = (5.0, 3.0)
# Fortin's catalogues and BlackCAT give kpc, Fortin's Gaia distances pc.
PC_PER_KPC = 1000.0
# The `distance_method` of a catalogue distance of low accuracy.
ESTIMATE = "estimate"
_RANKS = {CLUSTER: 0, None: 1, ESTIMATE: 2, GEOMETRIC: 3}
# A point whose parallax differs from its cluster's mean parallax by more
# than this many σ of the two errors in quadrature is not in the cluster.
CLUSTER_SIGMA = 3.0
# The cluster catalogues that Fortin cites for the distance of a member:
# Baumgardt & Vasiliev 2021 (globular), Cantat-Gaudin & Anders 2020 (open).
CLUSTER_REFERENCES = frozenset({"2021MNRAS.505.5957B", "2020A&A...633A..99C"})
# The catalogues of a distance, best first in a kind: the papers of each
# binary, the online BlackCAT, which is kept current, Fortin's catalogues of
# 2023 and 2024, and WATCHDOG of 2016.
PREFERENCE = (XRB_PAPERS, BLACKCAT, FORTIN_LMXB, FORTIN_HMXB, WATCHDOG)
KIND = {FORTIN_LMXB: LOW_MASS, FORTIN_HMXB: HIGH_MASS, XRB_PAPERS: HIGH_MASS}
# Days in the unit of each catalogue's `Period`.
PERIOD_DAYS = {FORTIN_LMXB: 1 / 24, FORTIN_HMXB: 1.0, XRB_PAPERS: 1.0}
# WATCHDOG gives luminosities in 10³⁶ erg/s.
WATCHDOG_LUMINOSITY = 1e36
# BlackCAT's note of a magnitude that is not in the AB system.
NOT_AB = "N"
# What each source says of the compact object (`compact_evidence`).
SAYS_BLACK_HOLE = "black hole"
SAYS_NEUTRON_STAR = "neutron star"
PULSATIONS = "pulsations"
BURSTS = "type I bursts"
DYNAMICAL = "dynamical"
CONFIRMS, DISAGREES, TELLS_NOTHING = "confirms", "disagrees", "mass"
NOT_COMPACT = "not compact"
# WATCHDOG's classes: A confirmed, B strong and C weak candidates.
CLASS_A, CLASSES = "class A", ("class A", "class B", "class C")
# A Bayer designation that has lost SIMBAD's "* " ("gam Cas").
BAYER = re.compile(r"^[a-z]{2,3}(0[1-9])? [A-Z][a-z]{2}$")
# The LaTeX of a Fortin donor class.
_LATEX = (("$\\gamma$\\,", "γ "), ("$\\gamma$", "γ"))


class Quoted(NamedTuple):
    """A catalogue distance in kpc with its 1σ errors, None when it has
    none, and its `distance_method`: None for a measure."""

    value: float
    minus: float | None
    plus: float | None
    method: str | None = None

    @property
    def columns(self) -> tuple[float, float | None, float | None]:
        """The Point source distance and its bounds, in pc."""
        value = self.value * PC_PER_KPC
        if self.minus is None or self.plus is None:
            return value, None, None
        return value, value - self.minus * PC_PER_KPC, value + self.plus * PC_PER_KPC


def _quoted(
    value: float, minus: float | None, plus: float | None, approximate: bool = False
) -> Quoted:
    measured = minus is not None and plus is not None and not approximate
    return Quoted(value, minus, plus, None if measured else ESTIMATE)


def _range(low: float, high: float) -> Quoted | None:
    """The middle of a range, None when it is wider than MAX_BOUNDS_WIDTH or
    its middle is not positive."""
    middle = (low + high) / 2
    if middle <= 0 or (high - low) / middle > MAX_BOUNDS_WIDTH:
        return None
    return Quoted(middle, middle - low, high - middle, ESTIMATE)


def _rank(item: Quoted) -> tuple[int, float]:
    if item.minus is None or item.plus is None:
        return _RANKS[item.method], math.inf
    return _RANKS[item.method], max(item.minus, item.plus) / item.value


class Sourced(NamedTuple):
    """A distance, the catalogue that gives it and its reference."""

    distance: Quoted
    catalogue: str
    reference: str | None = None


class Compact(NamedTuple):
    kind: str
    # CONFIRMED or CANDIDATE for a black hole, else None.
    status: str | None
    evidence: list[dict]
    # The paper that confirms a black hole, or that finds a star.
    reference: str | None


@dataclass
class XrayBinary:
    source: str
    main_id: str
    name: str
    gaia: int
    ra: float
    dec: float
    compact: Compact
    # Point source distance columns (pc), None when no catalogue gives one.
    distance: tuple[float, float | None, float | None] | None
    # Its `distance_method` (`Quoted`).
    distance_method: str | None = None
    # The X_RAY_BINARY columns.
    facts: dict = field(default_factory=dict)
    # Solar masses, for the pair of a resolved binary.
    donor_mass: float | None = None
    compact_mass: float | None = None
    # The oid of the SIMBAD object that is a binary Gaia does not see, else 0.
    simbad: int = 0
    # The run key of its Gaia star when no row of the run mints that star,
    # as its DR4 row fails the cut against spurious stars. Else 0.
    unminted: int = 0
    # The name of the Magellanic Cloud that holds it.
    cloud: str | None = None
    # The other names of a black hole that Fortin lacks.
    aliases: tuple[str, ...] = ()
    # The mean parallax of the globular cluster that gives its distance, and
    # its error, in mas (`clusters.baumgardt.mean_parallaxes`).
    cluster_parallax: tuple[float, float] | None = None
    # Its best distance that is not its cluster's.
    field_distance: Sourced | None = None
    # The Gaia DR3 id of the star of OTHER_COUNTERPARTS, else 0.
    other_star: int = 0
    # The PGC number of the galaxy of a binary of the papers, else 0.
    host: int = 0
    # The oid of the SIMBAD node of several stars that is the binary, else 0,
    # and the oids of its stars that are no donor.
    node: int = 0
    neighbours: tuple[int, ...] = ()

    @property
    def measured_period(self) -> float | None:
        """The orbital period in d, None where none is known or a model
        assumes it."""
        period = self.facts.get("orbital_period")
        if not period or period <= 0 or self.facts.get("orbital_period_assumed"):
            return None
        return period

    @property
    def resolved(self) -> bool:
        return self.compact.kind in RESOLVED or (
            self.compact.kind == COMPACT_OBJECT and self.measured_period is not None
        )

    @property
    def key(self) -> StarKey:
        """The key of its row in the paper tables (`compact_masses`)."""
        return (*CATALOGUES[self.source], self.main_id)

    @property
    def mass_from_range(self) -> bool:
        """Whether `compact_mass` is the middle of the row's range."""
        return None not in (
            self.compact_mass,
            self.facts.get("compact_mass_upper"),
        ) and (self.facts.get("compact_mass") is None)

    @property
    def point(self) -> bool:
        """Whether a point of the run is the binary."""
        return bool(self.gaia or self.simbad)

    @property
    def point_columns(self) -> dict[str, float | str | None]:
        """The Point source columns of its row: the catalogue distance of a
        binary that is a point, and its method."""
        found = (self.distance if self.point else None) or (None,) * 3
        method = self.distance_method if self.point and self.distance else None
        return {**dict(zip(_POINT, found)), "distance_method": method}

    @property
    def claim(self) -> tuple[str, str, str]:
        """What the binary's row claims: its point, else its system, which
        makes the same claim."""
        if self.gaia:
            return (*GAIA_DR3, str(self.gaia))
        if self.simbad:
            return (*SIMBAD_OID, str(self.simbad))
        return (SYSTEM_CLAIMS, CATALOGUES[self.source][0], self.main_id)


class Near(NamedTuple):
    """A Gaia star of the run near a binary."""

    ids: frozenset[int]
    # Arcsec from the catalogue position, at DR3_EPOCH.
    separation: float
    # Its key in the run, and whether a row of the run mints it.
    key: int = 0
    minted: bool = True


@dataclass
class XrayBinaries:
    rows: list[XrayBinary]
    counts: Counter


def _number(value: float | str | None) -> float | None:
    if value is None or isinstance(value, str):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _error(value: float | str | None) -> float | None:
    """An error, None where the catalogue writes none as 0 or less."""
    error = _number(value)
    return error if error is not None and error > 0 else None


type Bounded = tuple[float | None, float | None, float | None]


def _bounded(
    value: float | None,
    minus: float | None = None,
    plus: float | None = None,
    top: float | None = None,
    limit: str | None = None,
) -> Bounded | None:
    """A catalogue value as (value, lower, upper): with its 1σ bounds, where
    `plus` is `minus` when the catalogue gives one error; a range from
    `value` to `top`, with no value; or a limit, with one bound."""
    if value is None:
        return None
    if limit and "<" in limit:
        return None, None, value
    if limit and ">" in limit:
        return None, value, None
    if top is not None:
        return None, value, top
    if minus is None:
        return value, None, None
    return value, value - minus, value + (minus if plus is None else plus)


def _looseness(found: Bounded) -> tuple[int, float]:
    """The rank of a bounded value: a value with bounds, a range, a value
    alone, a limit; then the width of its bounds."""
    value, lower, upper = found
    if lower is None or upper is None:
        return (2 if value is not None else 3), 0.0
    return (0 if value is not None else 1), upper - lower


def _text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def name_key(name: str) -> str:
    """A name as names compare: no SIMBAD prefix, case or spaces."""
    name = re.sub(r"^(V\*|\*|EM\*|NAME)\s+", "", name.strip())
    return re.sub(r"[\s_-]", "", name).lower()


def _separation(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Arcsec."""
    a, b = math.radians(dec1), math.radians(dec2)
    cos = math.sin(a) * math.sin(b) + math.cos(a) * math.cos(b) * math.cos(
        math.radians(ra1 - ra2)
    )
    return math.degrees(math.acos(min(1.0, max(-1.0, cos)))) * 3600


def _position(row: dict) -> tuple[float, float]:
    """Degrees. A part that a coarse position leaves out is 0."""
    ra = 15 * (row["RAh"] + (row["RAm"] or 0) / 60 + (row["RAs"] or 0) / 3600)
    dec = row["DEd"] + (row["DEm"] or 0) / 60 + (row["DEs"] or 0) / 3600
    return ra, -dec if row["DE-"] == "-" else dec


def check_inputs(directory: Path = DIRECTORY, parallaxes: Path = PARALLAX_FILE) -> None:
    """Fail before the ingest starts when a catalogue that it reads is not
    downloaded, or the clusters' mean parallaxes (`mean_parallaxes`)."""
    path = directory / "metadata.json"
    fetched = (
        json.loads(path.read_text()).get("catalogues", {}) if path.exists() else {}
    )
    for name in (found.name for found in INPUT_DIRS):
        if name not in fetched:
            raise FileNotFoundError(
                f"{directory / name}: not downloaded; run space-map-download"
                " --sources black_hole_catalogues"
            )
    if not parallaxes.exists():
        raise FileNotFoundError(
            f"{parallaxes}: not downloaded; run space-map-download"
            " --sources star_cluster_catalogues"
        )


def _readme(directory: Path) -> str:
    return (directory / README).read_text(encoding="latin-1")


def read_watchdog(directory: Path = WATCHDOG_DIR) -> list[dict]:
    """The WATCHDOG black holes (Tetarenko et al. 2016): names, class,
    position, transient or persistent, discovery year, distance, orbital
    inclination, mean bolometric luminosity (erg/s, with its 1σ bounds) and
    outbursts."""
    readme = _readme(directory)
    objects = read_fixed_width(
        directory / "table12.dat",
        readme,
        [
            "Name",
            "OName",
            "Class",
            "Type",
            "RAh",
            "RAm",
            "RAs",
            "DE-",
            "DEd",
            "DEm",
            "DEs",
            "Obs.Y",
        ],
    ).to_pylist()
    distances = read_fixed_width(
        directory / "table13.dat",
        readme,
        ["Name", "Dist1", "e_Dist", "B_Dist", "l_i", "i", "B_i", "e_i", "e_i2"],
    ).to_pylist()
    luminosities = read_fixed_width(
        directory / "table9.dat",
        readme,
        {"Name": "name", "<Lbol>t": "value", "E_<Lbol>t": "plus", "e_<Lbol>t": "minus"},
    ).to_pylist()
    luminosity = {row["name"]: row for row in luminosities}
    outbursts = read_fixed_width(
        directory / "table14.dat", readme, ["Name", "tBeg", "tEnd", "ID"]
    ).to_pylist()
    by_name = {row["Name"]: row for row in distances}
    found: dict[str, list[dict]] = defaultdict(list)
    for row in outbursts:
        found[row["Name"]].append(
            {"label": row["ID"], "start": row["tBeg"], "end": row["tEnd"]}
        )
    out = []
    for row in objects:
        ra, dec = _position(row)
        distance = by_name.get(row["Name"], {})
        value, error = distance.get("Dist1"), distance.get("e_Dist")
        upper = distance.get("B_Dist")
        quoted = None
        if value is not None and upper is not None:
            quoted = _range(value, upper)
        elif value is not None and (value, error) != WATCHDOG_STAND_IN:
            quoted = _quoted(value, error, error)
        types = (row["Type"] or "").split(",")
        mean = luminosity.get(row["Name"])
        out.append(
            {
                "names": [
                    row["Name"],
                    *(n.strip() for n in (row["OName"] or "").split(";") if n.strip()),
                ],
                "class": row["Class"],
                "ra": ra,
                "dec": dec,
                "variability": X_RAY_TRANSIENT
                if "T" in types
                else "persistent"
                if "P" in types
                else None,
                "year": row["Obs.Y"],
                "distance": quoted,
                # The first error of an uneven pair is the lower one: the
                # paper prints e_i 9.0 and e_i2 11.0 of 4U 2030+40 as 43 +11 -9.
                "inclination": _bounded(
                    distance.get("i"),
                    distance.get("e_i"),
                    distance.get("e_i2"),
                    distance.get("B_i"),
                    distance.get("l_i"),
                ),
                "luminosity": mean
                and tuple(
                    WATCHDOG_LUMINOSITY * v
                    for v in (
                        mean["value"],
                        mean["value"] - mean["minus"],
                        mean["value"] + mean["plus"],
                    )
                ),
                "outbursts": found.get(row["Name"], []),
            }
        )
    return out


def read_blackcat(
    directory: Path = BLACKCAT_DIR, online: Path = BLACKCAT_ONLINE_FILE
) -> list[dict]:
    """The BlackCAT transients (Corral-Santana et al. 2016): names, the
    dynamical flag, position, discovery year, distance, the peak flux of the
    discovery outburst, the magnitudes in outburst and in quiescence
    (`_magnitude`), the reddening and the orbital inclination. The online
    table is the current edition of the catalogue, and the paper's tables the
    first. Each value is the online table's, else the paper's. A limit is no
    value, so a measurement comes before it. The two join by name, else by
    position. A transient of the paper keeps the paper's name first: its
    catalogue id."""
    paper = _read_blackcat_paper(directory)
    newer = _read_blackcat_online(online)
    counts: Counter = Counter()
    found = _join([_catalogue_row(item) for item in paper], newer, BLACKCAT, counts)
    out = []
    for at, old in enumerate(paper):
        new = found.get(at)
        if new is None:
            if old["ra"] is None:
                counts["BlackCAT transients with no position, left out"] += 1
                logger.info(
                    "x-ray binaries: BlackCAT %s has no position", old["names"][0]
                )
                continue
            out.append(old)
            continue
        merged = {name: old[name] if new[name] is None else new[name] for name in old}
        merged["names"] = list(dict.fromkeys([*old["names"], *new["names"]]))
        out.append(merged)
    taken = {id(item) for item in found.values()}
    lone = [item for item in newer if id(item) not in taken]
    counts["BlackCAT transients only online"] = len(lone)
    _log(counts)
    return out + lone


# What the paper's tables of photometry and of dynamics give a transient.
_LIGHT = ("peak_flux", "outburst", "quiescent", "reddening", "inclination")


def _read_blackcat_paper(directory: Path) -> list[dict]:
    """The transients of the paper's tables: those of its table of
    positions, then those that only its table of photometry lists, which
    have no position."""
    readme = _readme(directory)
    photometry = read_fixed_width(
        directory / "tablea2.dat",
        readme,
        [
            "Name",
            "FX",
            "BandOut",
            "l_magOut",
            "magOut",
            "e_magOut",
            "n_magOut",
            "BandQui",
            "l_magQui",
            "magQui",
            "e_magQui",
            "l_E(B-V)",
            "E(B-V)",
            "E(B-V)u",
        ],
    ).to_pylist()
    dynamics = read_fixed_width(
        directory / "tablea4.dat", readme, ["Name", "l_i", "i", "e_i", "iu"]
    ).to_pylist()
    orbit = {name_key(row["Name"]): row for row in dynamics}
    light = {}
    for row in photometry:
        tilt = orbit.get(name_key(row["Name"]), {})
        light[row["Name"]] = {
            # mW/m², which is erg/s/cm².
            "peak_flux": row["FX"],
            "outburst": _magnitude(
                f"{row['BandOut'] or ''}{row['l_magOut'] or ''}",
                None if row["n_magOut"] == NOT_AB else row["magOut"],
                row["e_magOut"],
            ),
            "quiescent": _magnitude(
                f"{row['BandQui'] or ''}{row['l_magQui'] or ''}",
                row["magQui"],
                row["e_magQui"],
            ),
            "reddening": _bounded(
                row["E(B-V)"], top=row["E(B-V)u"], limit=row["l_E(B-V)"]
            ),
            "inclination": _bounded(
                tilt.get("i"),
                tilt.get("e_i"),
                top=tilt.get("iu"),
                limit=tilt.get("l_i"),
            ),
        }
    names = {name_key(name): name for name in light}
    no_light = dict.fromkeys(_LIGHT)
    objects = read_fixed_width(
        directory / "tablea1.dat",
        readme,
        [
            "Year",
            "Name",
            "f_Name",
            "Ctp",
            "RAh",
            "RAm",
            "RAs",
            "DE-",
            "DEd",
            "DEm",
            "DEs",
            "l_Dist",
            "Dist",
            "e_Dist",
            "u_Dist",
        ],
    ).to_pylist()
    out = []
    for row in objects:
        ra, dec = _position(row)
        limit = row["l_Dist"] in (">", "<")
        error = row["e_Dist"] or None
        # "(N. Oph 1993=V2293 Oph)": the counterpart's names.
        others = (row["Ctp"] or "").strip("()").split("=")
        name = names.pop(name_key(row["Name"]), None)
        out.append(
            {
                "names": [row["Name"], *(n.strip() for n in others if n.strip())],
                "dynamical": row["f_Name"] == "*",
                "ra": ra,
                "dec": dec,
                "year": row["Year"],
                "distance": None
                if limit or row["Dist"] is None
                else _quoted(
                    row["Dist"],
                    error,
                    error,
                    row["l_Dist"] == "~" or row["u_Dist"] == ":",
                ),
            }
            | (no_light if name is None else light[name])
        )
    placed = dict.fromkeys(("dynamical", "ra", "dec", "year", "distance"))
    return out + [{"names": [name]} | placed | light[name] for name in names.values()]


def _middle(found: Bounded) -> float | None:
    """The value, else the middle of a range, None for a limit."""
    value, lower, upper = found
    if value is not None or lower is None or upper is None:
        return value
    return (lower + upper) / 2


# A band and the sign before its magnitude ("r'>", "V∼", "K (not AB)=").
_BAND = re.compile(r"^([A-Za-z0-9']+)\s*(\(not AB\))?\s*([=~<>≥≤]*)$")


def _magnitude(band: str, value: float | None, error: float | None) -> dict | None:
    """A BlackCAT magnitude in the AB system: `mag`, `error` and `band`.
    `band` holds the sign before the value too. None for a limit and for a
    magnitude that is not in the AB system."""
    found = _BAND.match(band.replace("’", "'").replace("∼", "~").strip())
    if value is None or found is None or found[2] or set(found[3]) & set("<>≥≤"):
        return None
    return {"mag": value, "error": error, "band": found[1]}


_ROW = re.compile(r"<tr style=font-weight:(\w+)>(.*?)</tr>", re.DOTALL)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
# A magnitude of the online table: its band and sign, its value, its error.
_ONLINE_MAG = re.compile(r"^(.*?[=∼~<>≥≤])\s*([\d.]+)(?:±([\d.]+))?$")
# A distance of the online table. A "~" before it marks it approximate.
_SYMMETRIC = re.compile(r"^([∼~])?([\d.]+)±([\d.]+)$")
_ASYMMETRIC = re.compile(r"^([∼~])?([\d.]+)\+([\d.]+)-([\d.]+)$")
_BARE = re.compile(r"^[∼~]?([\d.]+)$")
_RANGE = re.compile(r"^([\d.]+)-([\d.]+)$")


def _sexagesimal(text: str, scale: float) -> float:
    sign = -1 if text.startswith("-") else 1
    parts = [abs(float(part)) for part in text.split(":")]
    return sign * scale * sum(part / 60**at for at, part in enumerate(parts))


def _online_distance(cell: list[str]) -> Quoted | None:
    """The best distance of a distance cell of the online table, whose lines
    and the parts between its slashes are alternatives."""
    found = []
    for part in (p.strip() for line in cell for p in line.split("/")):
        if hit := _SYMMETRIC.match(part):
            value, error = map(float, hit.groups()[1:])
            found.append(_quoted(value, error, error, bool(hit[1])))
        elif hit := _ASYMMETRIC.match(part):
            value, plus, minus = map(float, hit.groups()[1:])
            found.append(_quoted(value, minus, plus, bool(hit[1])))
        elif hit := _BARE.match(part):
            found.append(_quoted(float(hit[1]), None, None))
        elif (hit := _RANGE.match(part)) and (
            narrow := _range(*map(float, hit.groups()))
        ):
            found.append(narrow)
    return min(found, key=_rank, default=None)


def _read_blackcat_online(path: Path) -> list[dict]:
    """The transients of the online BlackCAT's table: names, the dynamical
    flag, position, magnitudes, distance and peak flux."""
    out = []
    for weight, row in _ROW.findall(path.read_text(encoding="utf-8")):
        cells = [
            [
                " ".join(html.unescape(_TAG.sub("", part)).split())
                for part in cell.split("<br>")
            ]
            for cell in _CELL.findall(row)
        ]
        name, counterpart = cells[1][0], " ".join(cells[1][1:]).strip("() ")
        outburst, quiescent = (
            found
            and _magnitude(
                found[1], float(found[2]), float(found[3]) if found[3] else None
            )
            for found in (_ONLINE_MAG.match(cells[at][0]) for at in (6, 7))
        )
        flux = cells[9][0]
        out.append(
            {
                "names": [
                    name,
                    *(n.strip() for n in counterpart.split("=") if n.strip()),
                ],
                # The site gives no legend: its bold rows are the paper's
                # dynamical ones, and those confirmed since.
                "dynamical": weight == "bold",
                "ra": _sexagesimal(cells[2][0], 15),
                "dec": _sexagesimal(cells[3][0], 1),
                "year": None,
                "distance": _online_distance(cells[8]),
                "peak_flux": float(flux) if flux else None,
                "outburst": outburst,
                "quiescent": quiescent,
                # The online table gives neither.
                "reddening": None,
                "inclination": None,
            }
        )
    return out


def read_fortin(path: Path) -> list[dict]:
    return pacsv.read_csv(path).to_pylist()


def _designated(name: str) -> tuple[float, float] | None:
    """Degrees: the position of a DESIGNATION in `name`, else None."""
    found = DESIGNATION.search(name)
    if found is None:
        return None
    h, m, s, s_part, sign, d, dm, ds, ds_part = found.groups()
    ra = 15 * (int(h) + int(m) / 60 + float(f"{s}.{s_part or 0}") / 3600)
    dec = int(d) + int(dm) / 60 + float(f"{ds}.{ds_part or 0}") / 3600
    return ra, -dec if sign == "-" else dec


def _placed(row: dict, counts: Counter) -> dict:
    """The Fortin row at the position of its Main_ID's designation, with no
    position error, Gaia star or best_ID, when its own position is over
    DESIGNATION_SLACK from it. Else the row."""
    at = _designated(row["Main_ID"])
    if at is None or row["RAdeg"] is None:
        return row
    apart = _separation(row["RAdeg"], row["DEdeg"], *at)
    if apart <= DESIGNATION_SLACK:
        return row
    counts["rows at the position of their Main_ID, not their own"] += 1
    logger.info(
        "x-ray binaries: %s is %.0f″ from its own position; it takes its Main_ID's",
        row["Main_ID"],
        apart,
    )
    return row | {
        "RAdeg": at[0],
        "DEdeg": at[1],
        "PosErr": None,
        "Gaia_ID": 0,
        "Gaia_flag": None,
        "best_ID": None,
    }


def _names(row: dict) -> set[str]:
    """The `name_key` of each name of a Fortin row."""
    names = (row["Main_ID"], row.get("Popular_ID"), row.get("best_ID"))
    return {name_key(name) for name in names if name}


def _join(
    rows: list[dict], others: list[dict], what: str, counts: Counter
) -> dict[int, dict]:
    """The object of `others`, the catalogue `what`, that is each Fortin row,
    by row: a shared name, else the nearest within the row's reach
    (`_reach`). A row joins one object: one that names a row that another
    object took tries by position."""
    names: dict[str, int] = {}
    for at, row in enumerate(rows):
        for name in _names(row):
            names.setdefault(name, at)
    found: dict[int, dict] = {}
    left = []
    for other in others:
        hit = next(
            (names[k] for n in other["names"] if (k := name_key(n)) in names), None
        )
        if hit is not None and hit in found:
            counts[f"{what}: objects that name a binary that another took"] += 1
            logger.info(
                "x-ray binaries: %s %s names %s, which %s took",
                what,
                other["names"][0],
                rows[hit]["Main_ID"],
                found[hit]["names"][0],
            )
            hit = None
        if hit is None:
            left.append(other)
        else:
            found[hit] = other
    for other in left:
        near = [
            (_separation(other["ra"], other["dec"], row["RAdeg"], row["DEdeg"]), at)
            for at, row in enumerate(rows)
            if at not in found and row["RAdeg"] is not None
        ]
        best = min(
            ((apart, at) for apart, at in near if apart <= _reach(rows[at])),
            default=None,
        )
        if best is not None:
            found[best[1]] = other
    return found


def _reach(row: dict) -> float:
    """Arcsec: how far from a Fortin row an object joins it by position."""
    error = _error(row.get("PosErr"))
    if error is None:
        return MATCH_RADIUS
    return min(MATCH_RADIUS, max(JOIN_FLOOR, 3 * error * 3600))


def _evidence(source: str, says: str, reference: str | None = None) -> dict:
    return {"source": source, "evidence": says, "reference": reference}


def _paper_says(item: Measurement) -> str:
    verdict = says_black_hole(item)
    if not item.compact:
        return NOT_COMPACT
    return {True: CONFIRMS, False: DISAGREES, None: TELLS_NOTHING}[verdict]


def compact_object(
    source: str,
    row: dict,
    watchdog: dict | None,
    blackcat: dict | None,
    papers: tuple[Measurement, ...],
) -> Compact:
    """The compact object of a Fortin row, by the rule of the module
    docstring."""
    evidence = []
    tokens = {t.strip() for t in (row.get("Compact") or "").split("/") if t.strip()}
    if tokens == {"BH"}:
        evidence.append(_evidence(source, SAYS_BLACK_HOLE))
    if tokens == {"NS"}:
        evidence.append(_evidence(source, SAYS_NEUTRON_STAR))
    if _number(row.get("Spin_period")):
        evidence.append(_evidence(source, PULSATIONS))
    if row.get("Bursts") == "yes":
        evidence.append(_evidence(source, BURSTS))
    if watchdog is not None:
        evidence.append(_evidence(WATCHDOG, f"class {watchdog['class']}"))
    if blackcat is not None:
        says = DYNAMICAL if blackcat["dynamical"] else SAYS_BLACK_HOLE
        evidence.append(_evidence(BLACKCAT, says))
    for item in papers:
        evidence.append(_evidence(LITERATURE.name, _paper_says(item), item.reference))
    said = {e["evidence"] for e in evidence}
    confirming = [
        e for e in evidence if e["evidence"] in (CONFIRMS, DYNAMICAL, CLASS_A)
    ]
    against = said & {SAYS_NEUTRON_STAR, PULSATIONS, BURSTS, DISAGREES, NOT_COMPACT}
    black = bool(confirming) or bool(said & {SAYS_BLACK_HOLE, *CLASSES, DISAGREES})
    if papers and not papers[-1].compact:
        return Compact(STAR, None, evidence, papers[-1].reference)
    if black:
        if confirming and not against:
            papers_confirming = [e for e in confirming if e["reference"]]
            reference = (
                papers_confirming[-1]["reference"] if papers_confirming else None
            )
            return Compact(BLACK_HOLE, CONFIRMED, evidence, reference)
        return Compact(BLACK_HOLE, CANDIDATE, evidence, None)
    if said & {PULSATIONS, BURSTS}:
        return Compact(NEUTRON_STAR, None, evidence, None)
    return Compact(COMPACT_OBJECT, None, evidence, None)


def _distances(
    source: str,
    row: dict,
    watchdog: dict | None,
    blackcat: dict | None,
    paper: Distance | None,
    cluster: bool = False,
) -> list[Sourced]:
    """The paper's distance, else the catalogue distances, best first by kind
    and then PREFERENCE, but none of OTHER_STARS. Fortin cites a paper for its
    other distance. A cluster's distance is `cluster` only when `cluster`: the
    cluster has a mean parallax to test the point against."""
    if paper is not None:
        value = paper.value
        minus = value.upper if value.lower is None else value.lower
        quoted = Quoted(value.value, minus, value.upper, paper.method.value)
        return [Sourced(quoted, LITERATURE.name, paper.reference)]
    found = [
        Sourced(item["distance"], catalogue)
        for item, catalogue in ((watchdog, WATCHDOG), (blackcat, BLACKCAT))
        if item is not None
        and item["distance"]
        and (*CATALOGUES[catalogue], item["names"][0]) not in OTHER_STARS
    ]
    value = _number(row.get("Other_Distance"))
    if value and row.get("Other_Distance_flag") != ASSUMED:
        error = _error(row.get("Other_Distance_err"))
        reference = _text(row.get("Other_Distance_ref"))
        quoted = _quoted(value, error, error)
        if cluster and reference in CLUSTER_REFERENCES:
            quoted = quoted._replace(method=CLUSTER)
        found.append(Sourced(quoted, source, reference))
    if (gaia := _gaia_distance(row)) is not None:
        found.append(Sourced(gaia, source))
    return sorted(
        found, key=lambda f: (_RANKS[f.distance.method], PREFERENCE.index(f.catalogue))
    )


def _cited(source: str, reference: str | None) -> dict | None:
    """The `tables.REFERENCE` of a value of `source`, None with no reference."""
    reference = _text(reference)
    return {"source": source, "reference": reference} if reference else None


def _with_distance(item: XrayBinary, found: Sourced | None) -> XrayBinary:
    """`item` at the distance `found`, or at none. Its reference is a
    `tables.REFERENCE` of the catalogue."""
    return replace(
        item,
        distance=None if found is None else found.distance.columns,
        distance_method=None if found is None else found.distance.method,
        facts=item.facts
        | {
            "distance_catalogue": None if found is None else found.catalogue,
            "distance_reference": None
            if found is None
            else _cited(found.catalogue, found.reference),
        },
    )


def _gaia_distance(row: dict) -> Quoted | None:
    """Fortin's Gaia distance of the row's Gaia star: `Gaia_Distance` in the
    low-mass catalogue, `Distance` in the high-mass one."""
    if not row.get("Gaia_ID"):
        return None
    for name in ("Gaia_Distance", "Distance"):
        value = _number(row.get(name))
        if value:
            lower, upper = (
                _number(row.get(f"{name}_err_{side}")) for side in ("lo", "up")
            )
            return Quoted(
                value / PC_PER_KPC,
                None if lower is None else abs(lower) / PC_PER_KPC,
                None if upper is None else upper / PC_PER_KPC,
                GEOMETRIC,
            )
    return None


def _compact_mass(source: str, row: dict, papers: tuple[Measurement, ...]) -> dict:
    """The mass of the compact object, with its 1σ bounds or its range, from
    the latest paper that gives one, else from Fortin unless it is assumed.
    A paper that finds a star there gives the star's mass. After such a paper
    or a dispute, no older mass of a compact object stands. The donor's mass
    of the paper that gives the mass, range or limit replaces Fortin's."""
    for item in reversed(papers):
        mass = item.mass
        found: dict = {
            "compact_mass_source": LITERATURE.name,
            "compact_mass_reference": item.reference,
        }
        if item.donor is not None:
            found |= {
                "donor_mass": item.donor.value,
                "donor_mass_assumed": False,
                "donor_mass_reference": item.reference,
            }
        if item.disputed:
            return {}
        if mass is not None:
            upper = mass.upper
            lower = upper if mass.lower is None else mass.lower
            return found | {
                "compact_mass": mass.value,
                "compact_mass_lower": None if lower is None else mass.value - lower,
                "compact_mass_upper": None if upper is None else mass.value + upper,
            }
        if item.low is not None:
            return found | {
                "compact_mass_lower": item.low,
                "compact_mass_upper": item.high,
            }
        if not item.compact:
            return {}
    value = _number(row.get("Mx"))
    if value is None or row.get("Mx_flag") == ASSUMED:
        return {}
    error = _error(row.get("Mx_err"))
    return {
        "compact_mass": value,
        "compact_mass_lower": None if error is None else value - error,
        "compact_mass_upper": None if error is None else value + error,
        "compact_mass_source": source,
        "compact_mass_reference": _text(row.get("Mx_ref")),
    }


def _inclination(
    paper: Inclination | None, watchdog: dict | None, blackcat: dict | None
) -> dict:
    """The orbital inclination, in deg, and its source: `paper`'s, else the
    catalogue's with the tightest bounds (`_looseness`)."""
    names = ("inclination", "inclination_lower", "inclination_upper")
    if paper is not None:
        found = (None, paper.low, paper.high)
        if (value := paper.value) is not None:
            minus = value.upper if value.lower is None else value.lower
            found = _bounded(value.value, minus, value.upper)
        # `_bounded` of a value is not None, which the type does not say.
        return dict(zip(names, found)) | {  # ty: ignore[invalid-argument-type]
            "inclination_source": LITERATURE.name,
            "inclination_reference": paper.reference,
        }
    given = [
        (item["inclination"], catalogue)
        for catalogue, item in ((WATCHDOG, watchdog), (BLACKCAT, blackcat))
        if item is not None and item["inclination"] is not None
    ]
    if not given:
        return {}
    found, catalogue = min(given, key=lambda f: _looseness(f[0]))
    return dict(zip(names, found)) | {"inclination_source": catalogue}


def _light(watchdog: dict | None, blackcat: dict | None) -> dict:
    """WATCHDOG's mean luminosity, and BlackCAT's magnitudes and reddening."""
    out: dict = {}
    if watchdog is not None and watchdog["luminosity"]:
        names = ("mean_luminosity", "mean_luminosity_lower", "mean_luminosity_upper")
        out |= dict(zip(names, watchdog["luminosity"]))
    if blackcat is None:
        return out
    for state in ("outburst", "quiescent"):
        if found := blackcat[state]:
            out |= {
                f"{state}_mag": found["mag"],
                f"{state}_mag_error": found["error"],
                f"{state}_band": found["band"],
            }
    if reddening := blackcat["reddening"]:
        out |= dict(zip(("reddening", "reddening_lower", "reddening_upper"), reddening))
    return out


def _name(source: str, row: dict) -> str:
    """The catalogue name: the popular one of a low-mass binary, else the
    SIMBAD main identifier, spelled as a star's."""
    popular = _text(row.get("Popular_ID"))
    if source in (FORTIN_LMXB, XRB_PAPERS) and popular:
        return popular
    main = row["Main_ID"]
    if BAYER.match(main):
        main = f"* {main}"
    return star_name([main], main) or re.sub(r"\s+", " ", main)


def _donor_class(text: object) -> str | None:
    text = _text(text)
    if text is None:
        return None
    for latex, plain in _LATEX:
        text = text.replace(latex, plain)
    return text


def _binary(
    source: str,
    row: dict,
    watchdog: dict | None,
    blackcat: dict | None,
    parallaxes: dict[str, tuple[float, float]],
) -> XrayBinary:
    key = (*CATALOGUES[source], row["Main_ID"])
    other_star = 0
    if key in OTHER_COUNTERPARTS:
        other_star = int(row.get("Gaia_ID") or 0)
        row = row | {"Gaia_ID": None, "Gaia_flag": None}
    papers = MEASUREMENTS.get(key, ())
    axis = AXES.get(key)
    compact = compact_object(source, row, watchdog, blackcat, papers)
    cluster = parallaxes.get(cluster_key(_text(row.get("Globular_cluster")) or ""))
    ranked = _distances(
        source, row, watchdog, blackcat, DISTANCES.get(key), cluster is not None
    )
    distance = next(iter(ranked), None)
    if distance is None or distance.distance.method != CLUSTER:
        cluster = None
    mass = _compact_mass(source, row, papers)
    spin = _number(row.get("Spin_period"))
    period = _number(row.get("Period"))
    period_error = _error(row.get("Period_err"))
    orbit = {
        "orbital_period": period and period * PERIOD_DAYS[source],
        "orbital_period_error": period_error and period_error * PERIOD_DAYS[source],
        "orbital_period_assumed": row.get("Period_flag") == ASSUMED,
    }
    if (ephemeris := EPHEMERIDES.get(key)) is not None:
        orbit = {
            "orbital_period": ephemeris.period.value,
            "orbital_period_error": ephemeris.period.upper,
            "orbital_period_assumed": False,
            "orbital_period_reference": ephemeris.reference,
        }
    elif reference := row.get("Period_ref"):
        orbit["orbital_period_reference"] = reference
    facts = {
        "kind": KIND.get(source),
        "donor_class": _donor_class(row.get("Class")),
        "donor_spectral_type": _text(row.get("Spectype")),
        "donor_mass": _number(row.get("Mo")),
        "donor_mass_assumed": row.get("Mo_flag") == ASSUMED,
        **orbit,
        "eccentricity": _number(row.get("Eccentricity")),
        "spin_period": spin,
        "spin_period_error": _error(row.get("Spin_period_err")) if spin else None,
        "spin_period_reference": _cited(source, row.get("Spin_period_ref"))
        if spin
        else None,
        "bursts": row.get("Bursts") == "yes" if source == FORTIN_LMXB else None,
        "variability": (watchdog or {}).get("variability")
        or (X_RAY_TRANSIENT if blackcat is not None else None),
        "discovery_year": (watchdog or {}).get("year") or (blackcat or {}).get("year"),
        "outbursts": (watchdog or {}).get("outbursts") or None,
        "peak_flux": (blackcat or {}).get("peak_flux"),
        "compact_type": compact.kind,
        "compact_status": compact.status,
        "compact_evidence": compact.evidence,
        **mass,
        "gaia_association": row.get("Gaia_flag"),
        **_inclination(INCLINATIONS.get(key), watchdog, blackcat),
        **_light(watchdog, blackcat),
        "disk_axis": axis and axis.angle,
        "disk_axis_error": axis and axis.error,
        "disk_axis_kind": axis and axis.kind.value,
        "disk_axis_references": axis and list(axis.references),
    }
    found = XrayBinary(
        source=source,
        main_id=row["Main_ID"],
        name=_name(source, row),
        gaia=int(row.get("Gaia_ID") or 0),
        ra=row["RAdeg"],
        dec=row["DEdeg"],
        compact=compact,
        distance=None,
        facts=facts,
        donor_mass=facts["donor_mass"],
        compact_mass=_middle(
            (
                mass.get("compact_mass"),
                mass.get("compact_mass_lower"),
                mass.get("compact_mass_upper"),
            )
        ),
        aliases=row.get("aliases", ()),
        cluster_parallax=cluster,
        field_distance=next((f for f in ranked if f.distance.method != CLUSTER), None),
        other_star=other_star,
        host=row.get("host", 0),
    )
    return _with_distance(found, distance)


def _in_low_mass(
    row: dict, lmxb: list[dict], gaia: set[int], names: list[set[str]]
) -> bool:
    """Whether a high-mass row is a binary of the low-mass catalogue: the same
    Gaia id, or a name or a position within MATCH_RADIUS."""
    if int(row["Gaia_ID"] or 0) in gaia:
        return True
    own = _names(row)
    for low, known in zip(lmxb, names):
        if row["RAdeg"] is None or low["RAdeg"] is None:
            if own & known:
                return True
            continue
        apart = _separation(row["RAdeg"], row["DEdeg"], low["RAdeg"], low["DEdeg"])
        if apart <= MATCH_RADIUS:
            return True
    return False


def paper_row(item: PaperBinary) -> dict:
    """The row of a binary of the papers, in the columns of a Fortin row."""
    period, spin = item.period, item.spin_period
    return {
        "Main_ID": item.name,
        "Popular_ID": item.name,
        "RAdeg": item.ra,
        "DEdeg": item.dec,
        "Compact": item.compact,
        "Spectype": item.donor_spectral_type,
        "Period": period and period.value,
        "Period_err": period and period.upper,
        "Period_ref": item.period_reference,
        "Eccentricity": item.eccentricity,
        "Spin_period": spin and spin.value,
        "Spin_period_err": spin and spin.upper,
        "Spin_period_ref": item.spin_period_reference,
        "host": item.host,
    }


def _catalogue_row(item: dict) -> dict:
    """The Fortin row of a black hole of WATCHDOG or BlackCAT that Fortin
    lacks: its names and its position."""
    return {
        "Main_ID": item["names"][0],
        "best_ID": next(iter(item["names"][1:]), None),
        "aliases": tuple(item["names"][1:]),
        "RAdeg": item["ra"],
        "DEdeg": item["dec"],
    }


def _cloud(
    item: XrayBinary,
    star: SimbadObject | None,
    trusted: Callable[[np.ndarray], np.ndarray],
) -> Cloud | None:
    """The Magellanic Cloud of a black hole that Fortin lacks: the one in
    whose field it is, unless its distance puts it nearer or its point has a
    5σ parallax. That point is the Gaia star of `star`, its SIMBAD object,
    when a positionable DR4 row that passes `gaia.dr4_quality` claims it
    (`trusted`)."""
    if item.source not in (WATCHDOG, BLACKCAT):
        return None
    if star is not None and star.gaia and trusted(np.array([int(star.gaia)]))[0]:
        return None
    reach = item.distance and (item.distance[2] or item.distance[0])
    for cloud in CLOUDS:
        if _separation(item.ra, item.dec, cloud.ra, cloud.dec) > cloud.radius * 3600:
            continue
        if reach is None or reach >= cloud.distance - cloud.error:
            return cloud
    return None


def _in_cloud(item: XrayBinary, cloud: Cloud) -> XrayBinary:
    kind = OLD if item.facts.get("kind") == LOW_MASS else YOUNG
    centre, error = compact_depth(cloud.name, item.ra, item.dec, kind)
    there = Quoted(centre, error, error, SURFACE)
    found = Sourced(there, MAGELLANIC_CLOUDS.name, cloud.reference)
    return _with_distance(replace(item, cloud=cloud.name), found)


def read_xray_binaries(
    lmxb: list[dict] | None = None,
    hmxb: list[dict] | None = None,
    watchdog: list[dict] | None = None,
    blackcat: list[dict] | None = None,
    parallaxes: dict[str, tuple[float, float]] | None = None,
    papers: list[dict] | None = None,
) -> XrayBinaries:
    """Every binary of Fortin's catalogues, every black hole of WATCHDOG and
    BlackCAT that they lack, and every binary of the papers, judged
    (`compact_object`), with counts. The arguments stand in for the files
    and constants in tests."""
    parallaxes = mean_parallaxes() if parallaxes is None else parallaxes
    lmxb = read_fortin(LMXB_FILE) if lmxb is None else lmxb
    hmxb = read_fortin(HMXB_FILE) if hmxb is None else hmxb
    watchdog = read_watchdog() if watchdog is None else watchdog
    blackcat = read_blackcat() if blackcat is None else blackcat
    counts: Counter = Counter()
    lmxb = [_placed(row, counts) for row in lmxb]
    hmxb = [_placed(row, counts) for row in hmxb]
    low_gaia = {int(row["Gaia_ID"] or 0) for row in lmxb} - {0}
    low_names = [_names(row) for row in lmxb]
    twice = [_in_low_mass(row, lmxb, low_gaia, low_names) for row in hmxb]
    counts["high-mass binaries also in the low-mass catalogue, left out"] = sum(twice)
    hmxb = [row for row, left_out in zip(hmxb, twice) if not left_out]
    both = [(FORTIN_LMXB, row) for row in lmxb] + [(FORTIN_HMXB, row) for row in hmxb]
    rows = [row for _, row in both]
    by_watchdog = _join(rows, watchdog, WATCHDOG, counts)
    by_blackcat = _join(rows, blackcat, BLACKCAT, counts)
    counts["WATCHDOG black holes on a Fortin binary"] = len(by_watchdog)
    counts["BlackCAT transients on a Fortin binary"] = len(by_blackcat)
    entries = [
        (source, row, by_watchdog.get(at), by_blackcat.get(at))
        for at, (source, row) in enumerate(both)
    ]
    # A black hole that Fortin lacks: WATCHDOG's, with the BlackCAT transient
    # that is it, then BlackCAT's own.
    taken = {id(item) for item in (*by_watchdog.values(), *by_blackcat.values())}
    lone_watchdog = [item for item in watchdog if id(item) not in taken]
    lone_blackcat = [item for item in blackcat if id(item) not in taken]
    watchdog_rows = [_catalogue_row(item) for item in lone_watchdog]
    on_watchdog = _join(watchdog_rows, lone_blackcat, BLACKCAT, counts)
    taken = {id(item) for item in on_watchdog.values()}
    lone = [
        (WATCHDOG, row, item, on_watchdog.get(at))
        for at, (row, item) in enumerate(zip(watchdog_rows, lone_watchdog))
    ] + [
        (BLACKCAT, _catalogue_row(item), None, item)
        for item in lone_blackcat
        if id(item) not in taken
    ]
    for source, row, of_watchdog, of_blackcat in lone:
        counts[f"{source}: black holes on no Fortin binary"] += 1
        entries.append((source, row, of_watchdog, of_blackcat))
    papers = [paper_row(item) for item in BINARIES] if papers is None else papers
    entries += [(XRB_PAPERS, row, None, None) for row in papers]
    out = []
    for source, row, of_watchdog, of_blackcat in entries:
        found = _binary(source, row, of_watchdog, of_blackcat, parallaxes)
        named = "a Gaia DR3 id" if found.gaia else "no Gaia DR3 id"
        counts[f"{source}: with {named}"] += 1
        if found.ra is None:
            counts[f"{source}: no position, left out"] += 1
            continue
        what = found.compact.kind
        if found.compact.status:
            what += f", {found.compact.status}"
        counts[f"{source}: {what}"] += 1
        if found.compact.kind == BLACK_HOLE:
            counts[f"black holes with {_mass_kind(found)}"] += 1
        out.append(found)
    keys = {item.key for item in out}
    tables = (MEASUREMENTS, INCLINATIONS, AXES, EPHEMERIDES, DISTANCES, DONORS)
    lost = set(OTHER_COUNTERPARTS).union(*tables) - keys
    # OTHER_STARS keys a row of WATCHDOG or BlackCAT by its first name.
    named = {
        (*CATALOGUES[catalogue], item["names"][0])
        for catalogue, items in ((WATCHDOG, watchdog), (BLACKCAT, blackcat))
        for item in items
    }
    lost = sorted(lost | (set(OTHER_STARS) - named))
    if lost:
        logger.info(
            "x-ray binaries: %d binaries of the paper tables have no row: %s",
            len(lost),
            ", ".join(key[2] for key in lost),
        )
    _log(counts)
    return XrayBinaries(out, counts)


def _mass_kind(binary: XrayBinary) -> str:
    if binary.mass_from_range:
        return "the middle of a mass range"
    if binary.compact_mass is not None:
        return "a mass"
    if binary.facts.get("compact_mass_lower") is not None:
        return "only a mass limit"
    return "no mass"


def _log(counts: Counter) -> None:
    for name, value in sorted(counts.items()):
        logger.info("x-ray binaries: %s: %d", name, value)


def gaia_counterparts(run: IngestRun, binaries: XrayBinaries) -> XrayBinaries:
    """`binaries` with the Gaia counterparts that `keep_counterparts` keeps
    among the stars of the run. Each kept star that no row of the run mints
    takes an ID, so the star systems, which read the run before the
    binaries' pass, hold the binary's pair on it."""
    found = keep_counterparts(binaries, gaia_near(run, binaries))
    run.mint(item.unminted for item in found.rows if item.unminted)
    return found


def gaia_near(run: IngestRun, binaries: XrayBinaries) -> dict[int, list[Near]]:
    """The Gaia stars of the run within REACH of each binary that names a Gaia
    DR3 counterpart, by its row of `binaries.rows`."""
    picked = [at for at, item in enumerate(binaries.rows) if item.gaia]
    if not picked:
        return {}
    ra = np.array([binaries.rows[at].ra for at in picked])
    dec = np.array([binaries.rows[at].dec for at in picked])
    hits: list[tuple[int, int]] = []
    for region, near in sorted(sky.regions_near(ra, dec, REACH).items()):
        stars = run.objects(region)
        stars = stars.filter(pc.is_in(stars["source"], pa.array(GAIA_STARS)))
        order = np.argsort(stars["dec"].to_numpy())
        star_ra = stars["ra"].to_numpy()[order]
        star_dec = stars["dec"].to_numpy()[order]
        keys = stars["key"].to_numpy()[order]
        for at in sorted(near):
            low, high = np.searchsorted(
                star_dec, [dec[at] - REACH / 3600, dec[at] + REACH / 3600]
            )
            apart = sky.separation(
                ra[at], dec[at], star_ra[low:high], star_dec[low:high]
            )
            hits += [(at, int(key)) for key in keys[low:high][apart <= REACH]]
    if not hits:
        return {}
    keys = np.unique([key for _, key in hits])
    # A registry position that no row of the run reaches is no star of the
    # run. The star systems drop its ID, so a claim of it reaches nothing.
    keys = np.setdiff1d(keys, run.unreached(keys))
    unminted = run.unminted()
    if not keys.size:
        return {}
    ids: dict[int, set[int]] = defaultdict(set)
    for region in np.unique(key_region(keys)).tolist():
        links = run.links(region, [GAIA_DR3])
        links = links.filter(pc.is_in(links["key"], pa.array(keys)))
        for key, value in zip(
            links["key"].to_pylist(), links["catalogue_id"].to_pylist()
        ):
            ids[key].add(int(value))
    # The run's positions are at the Gaia epoch; Fortin names Gaia DR3 stars.
    found = run.positions(keys)
    star_ra = found["ra"].to_numpy()
    star_dec = found["dec"].to_numpy()
    pmra = found["pmra"].cast(pa.float64()).fill_null(np.nan).to_numpy()
    pmdec = found["pmdec"].cast(pa.float64()).fill_null(np.nan).to_numpy()
    moving = np.isfinite(pmra) & np.isfinite(pmdec)
    star_ra[moving], star_dec[moving] = sky.propagate(
        star_ra[moving],
        star_dec[moving],
        pmra[moving],
        pmdec[moving],
        DR3_EPOCH - sky.GAIA_EPOCH,
    )
    position = {
        int(key): (a, d)
        for key, a, d in zip(found["key"].to_pylist(), star_ra, star_dec)
    }
    out: dict[int, list[Near]] = defaultdict(list)
    for at, key in hits:
        if key not in position:
            continue
        star = position[key]
        apart = float(sky.separation(ra[at], dec[at], *star))
        minted = bool(find_sorted(unminted, np.array([key]))[0] < 0)
        out[picked[at]].append(Near(frozenset(ids[key]), apart, key, minted))
    return dict(out)


def keep_counterparts(
    binaries: XrayBinaries, near: dict[int, list[Near]]
) -> XrayBinaries:
    """`binaries` with the Gaia DR3 counterpart that Fortin names kept only
    when it is the one Gaia star of `near` within COUNTERPART_RADIUS. Else
    the binary is not seen by Gaia, and loses Fortin's Gaia distance of that
    star. A kept star that no row of the run mints is `unminted`."""
    counts = Counter(binaries.counts)
    rows = []
    for at, item in enumerate(binaries.rows):
        if item.gaia:
            stars = [
                star
                for star in near.get(at, ())
                if star.separation <= COUNTERPART_RADIUS
            ]
            why = None
            if not any(item.gaia in star.ids for star in stars):
                why = "not a Gaia star of the run there"
            elif len(stars) > 1:
                why = "another Gaia star there"
            if why is not None:
                counts[f"{item.source}: Gaia counterparts dropped, {why}"] += 1
                item = replace(item, gaia=0)
                # It ranks last (`_distances`), so the binary has no other distance.
                if item.distance_method == GEOMETRIC:
                    counts[f"{item.source}: Gaia distances dropped"] += 1
                    item = _with_distance(item, None)
                field = item.field_distance
                if field is not None and field.distance.method == GEOMETRIC:
                    item = replace(item, field_distance=None)
            elif not stars[0].minted:
                counts[f"{item.source}: Gaia counterparts that the binary mints"] += 1
                item = replace(item, unminted=stars[0].key)
        counts[f"{item.source}: {'' if item.gaia else 'not '}seen by Gaia"] += 1
        rows.append(item)
    _log(counts - binaries.counts)
    return XrayBinaries(rows, counts)


def simbad_counterparts(
    binaries: XrayBinaries,
    stars: SimbadList,
    rows: dict[str, tuple[float, float]],
    trusted: Callable[[np.ndarray], np.ndarray],
) -> XrayBinaries:
    """`binaries` where each that Gaia does not see is the SIMBAD object of
    `rows`, SIMBAD's rows of the run by oid, whose main identifier is its
    Main_ID. Else it is the object whose main identifier, as `name_key`
    compares, is its Main_ID or an alias, within MATCH_RADIUS. Else it is the
    one row within its reach (`_simbad_reach`). An object is one binary's,
    the names first, and not the Gaia star of one that Gaia sees, nor the
    binary's `other_star`. Else it is a SIMBAD node of several stars
    (`_nodes_of`), whose donor row is the binary's object when DONORS names
    it (`_donor`). Then a black hole that Fortin lacks joins its
    Cloud (`_cloud`, with `trusted`, whether a positionable DR4 row that
    passes `gaia.dr4_quality` claims each Gaia DR3 id)."""
    counts = Counter(binaries.counts)
    seen = {str(item.gaia) for item in binaries.rows if item.gaia}
    oids = np.array(
        [int(oid) for oid in rows if stars.objects[int(oid)].gaia not in seen],
        np.int64,
    )
    unseen = [at for at, item in enumerate(binaries.rows) if not item.gaia]
    wanted = {
        name_key(name)
        for at in unseen
        for name in (binaries.rows[at].main_id, *binaries.rows[at].aliases)
    }
    main, keys = {}, {}
    for oid in oids.tolist():
        name = stars.objects[oid].main_id
        main[" ".join(name.split())] = oid
        if (key := name_key(SIMBAD_X_RAY.sub("", name))) in wanted:
            keys[key] = oid
    ra = np.array([rows[str(oid)][0] for oid in oids.tolist()], np.float64)
    dec = np.array([rows[str(oid)][1] for oid in oids.tolist()], np.float64)
    reach = np.array([_simbad_reach(stars.objects[oid]) for oid in oids.tolist()])
    order = np.argsort(dec)
    oids, ra, dec, reach = oids[order], ra[order], dec[order], reach[order]
    widest = float(reach.max(initial=SIMBAD_RADIUS))
    found: dict[int, tuple[int, str]] = {}
    taken: set[int] = set()

    def other(item: XrayBinary, oid: int) -> bool:
        return bool(item.other_star) and stars.objects[oid].gaia == str(item.other_star)

    for at in unseen:
        item = binaries.rows[at]
        named = [main.get(" ".join(item.main_id.split()))] + [
            oid
            for name in (item.main_id, *item.aliases)
            if (oid := keys.get(name_key(name))) is not None
            and _separation(item.ra, item.dec, *rows[str(oid)]) <= MATCH_RADIUS
        ]
        oid = next(
            (
                o
                for o in named
                if o is not None and o not in taken and not other(item, o)
            ),
            None,
        )
        if oid is not None:
            found[at] = (oid, "by name")
            taken.add(oid)
    for at in unseen:
        item = binaries.rows[at]
        if at in found:
            continue
        low, high = np.searchsorted(
            dec, [item.dec - widest / 3600, item.dec + widest / 3600]
        )
        apart = sky.separation(item.ra, item.dec, ra[low:high], dec[low:high])
        near = [
            oid
            for oid in oids[low:high][apart <= reach[low:high]].tolist()
            if not other(item, oid)
        ]
        if len(near) > 1:
            counts[f"{item.source}: several SIMBAD rows there"] += 1
        elif near and near[0] in taken:
            counts[f"{item.source}: SIMBAD objects that another binary took"] += 1
        elif near:
            found[at] = (near[0], "by position")
            taken.add(near[0])
    nodes = _nodes_of(binaries.rows, unseen, found, stars)
    out = []
    for at, item in enumerate(binaries.rows):
        if at in nodes:
            node = nodes[at]
            donor = _donor(item, stars, node, rows, taken)
            if donor:
                found[at] = (donor, "the donor of a node")
                taken.add(donor)
            else:
                counts[f"{item.source}: SIMBAD nodes with no named donor"] += 1
            item = replace(
                item,
                node=node,
                neighbours=tuple(c for c in sorted(stars.children[node]) if c != donor),
            )
        if at in found:
            oid, how = found[at]
            counts[f"{item.source}: SIMBAD objects, {how}"] += 1
            item = replace(item, simbad=oid)
        elif not item.gaia:
            counts[f"{item.source}: systems of their own"] += 1
        cloud = _cloud(item, stars.objects.get(item.simbad), trusted)
        if cloud is not None:
            counts[f"{item.source}: black holes in the {cloud.name}"] += 1
            item = _in_cloud(item, cloud)
        out.append(item)
    _log(counts - binaries.counts)
    return XrayBinaries(out, counts)


def _nodes_of(
    items: list[XrayBinary],
    unseen: list[int],
    found: dict[int, tuple[int, str]],
    stars: SimbadList,
) -> dict[int, int]:
    """The SIMBAD node of several stars of each binary of `unseen` that
    `found` lacks, by its index: a stellar object with children that is no
    row. It is the node whose main identifier or alias, as `name_key`
    compares, is the binary's Main_ID or an alias, within MATCH_RADIUS. Else
    it is the one node within its reach (`_simbad_reach`). A node is one
    binary's, the names first."""
    nodes = [
        oid
        for oid in sorted(stars.children)
        if stars.is_stellar(oid)
        and not stars.is_row(oid)
        and stars.objects[oid].ra is not None
        and stars.objects[oid].dec is not None
    ]
    by_name: dict[str, list[int]] = defaultdict(list)
    for oid in nodes:
        item = stars.objects[oid]
        for name in {item.main_id, *item.identifiers}:
            by_name[name_key(SIMBAD_X_RAY.sub("", name))].append(oid)
    ra = np.array([stars.objects[oid].ra for oid in nodes], np.float64)
    dec = np.array([stars.objects[oid].dec for oid in nodes], np.float64)
    reach = np.array([_simbad_reach(stars.objects[oid]) for oid in nodes])
    index = {oid: at for at, oid in enumerate(nodes)}
    out: dict[int, int] = {}
    wanted = [at for at in unseen if at not in found]
    for at in wanted:
        item = items[at]
        named = [
            oid
            for name in (item.main_id, *item.aliases)
            for oid in by_name.get(name_key(name), [])
            if _separation(item.ra, item.dec, ra[index[oid]], dec[index[oid]])
            <= MATCH_RADIUS
            and oid not in out.values()
        ]
        if named:
            out[at] = named[0]
    for at in wanted:
        if at in out or not nodes:
            continue
        item = items[at]
        near = np.flatnonzero(sky.separation(item.ra, item.dec, ra, dec) <= reach)
        if near.size == 1 and nodes[near[0]] not in out.values():
            out[at] = nodes[near[0]]
    return out


def _donor(
    item: XrayBinary,
    stars: SimbadList,
    node: int,
    rows: dict[str, tuple[float, float]],
    taken: set[int],
) -> int:
    """The star of `node` that DONORS names for `item`, when it is a SIMBAD
    row of the run that no other binary took, else 0."""
    named = DONORS.get(item.key)
    if named is None:
        return 0
    for oid in stars.children[node]:
        if (
            " ".join(stars.objects[oid].main_id.split()) == named.main_id
            and str(oid) in rows
            and oid not in taken
        ):
            return oid
    return 0


def cluster_counterparts(
    run: IngestRun, binaries: XrayBinaries, rows: dict[str, tuple[float, float]]
) -> XrayBinaries:
    """`binaries` where each at its cluster's distance keeps it only when its
    point is in the cluster (`keep_cluster_members`). `rows` are the SIMBAD
    positions of `simbad_counterparts`."""
    return keep_cluster_members(binaries, point_parallaxes(run, binaries, rows))


def point_parallaxes(
    run: IngestRun, binaries: XrayBinaries, rows: dict[str, tuple[float, float]]
) -> dict[int, tuple[float, float]]:
    """The Gaia parallax and its error in mas of the point of each binary
    at its cluster's distance, by its row of `binaries.rows`. A DR4 row that
    fails `gaia.dr4_quality` gives none: its parallax places nothing
    (`placement`). The point of a SIMBAD object is near `rows`, its SIMBAD
    position."""
    picked = [
        at
        for at, item in enumerate(binaries.rows)
        if item.cluster_parallax is not None and item.point
    ]
    if not picked:
        return {}
    claims = [binaries.rows[at].claim for at in picked]
    releases = sorted({claim[:2] for claim in claims})
    ra, dec = np.array(
        [
            rows[str(item.simbad)] if item.simbad else (item.ra, item.dec)
            for item in (binaries.rows[at] for at in picked)
        ],
        np.float64,
    ).T
    keys: dict[int, int] = {}
    for region, near in sorted(sky.regions_near(ra, dec, REACH).items()):
        links = run.links(region, releases)
        found = dict(
            zip(
                zip(
                    links["catalogue"].to_pylist(),
                    links["release"].to_pylist(),
                    links["catalogue_id"].to_pylist(),
                ),
                links["key"].to_pylist(),
            )
        )
        for at in near:
            if (key := found.get(claims[at])) is not None:
                keys[picked[at]] = key
    if not keys:
        return {}
    passes = run.pass_rows(
        np.array(sorted(set(keys.values())), np.int64),
        ["parallax", "parallax_error", "ruwe", "unreliable_astrometry"],
    )
    # DR4 comes last, so its row decides.
    by_key: dict[int, tuple[float, float] | None] = {}
    for name in reversed(GAIA_STARS):
        if name not in passes:
            continue
        table = passes[name]
        good = dr4_quality(table) if name == GAIA_DR4.name else [True] * len(table)
        for row, ok in zip(table.to_pylist(), good):
            if row["parallax"] is not None and row["parallax_error"]:
                by_key[row["key"]] = (row["parallax"], row["parallax_error"])
            if not ok:
                by_key[row["key"]] = None
    return {
        at: value for at, key in keys.items() if (value := by_key.get(key)) is not None
    }


def keep_cluster_members(
    binaries: XrayBinaries, parallaxes: dict[int, tuple[float, float]]
) -> XrayBinaries:
    """`binaries` where one at its cluster's distance takes its best other
    distance (`field_distance`) when `parallaxes` gives its point a 5σ
    parallax that differs from the cluster's by over CLUSTER_SIGMA. That
    point is a star of the field."""
    counts = Counter(binaries.counts)
    rows = []
    for at, item in enumerate(binaries.rows):
        if item.cluster_parallax is not None and at in parallaxes:
            parallax, error = parallaxes[at]
            mean, spread = item.cluster_parallax
            if parallax / error > MIN_PARALLAX_SNR:
                pull = abs(parallax - mean) / math.hypot(error, spread)
                inside = pull <= CLUSTER_SIGMA
                where = "in" if inside else "not in"
                counts[f"{item.source}: points {where} their cluster"] += 1
                if not inside:
                    item = _with_distance(item, item.field_distance)
        rows.append(item)
    _log(counts - binaries.counts)
    return XrayBinaries(rows, counts)


def _simbad_reach(star: SimbadObject) -> float:
    """Arcsec: how far from a SIMBAD row a binary is its object. SIMBAD
    gives its position error in mas."""
    error = float(star.row.get("coo_err_maj") or 0) / 1000
    return min(MATCH_RADIUS, max(SIMBAD_RADIUS, error))


_MATCH = {column.name: column for column in MATCH_FIELDS}
# The bounds of a catalogue distance are errors, so its percentiles are null.
_POINT = ("distance", "distance_lower", "distance_upper")
SCHEMA = pa.schema(
    [
        *(_MATCH[name] for name in ("catalogue_id", "mint", "match_ra", "match_dec")),
        _MATCH["claims"],
        *(c for g in METADATA.groups for c in g.columns),
        *POINT_SOURCE.group("distance").columns,
        *X_RAY_BINARY.group_fields,
    ]
)


def engine_rows(binaries: XrayBinaries, source: str, held: frozenset[str]) -> pa.Table:
    """A row for each binary of `source`, which claims its point or its
    system (`XrayBinary.claim`). A point takes the catalogue distance. A
    binary has the class X_RAY_BINARY_CLASS, unless it is one of `held`, the
    Main_IDs of the binaries whose point holds their pair
    (`drawn.Drawer.match_xray`), or a point whose compact object is a STAR:
    the point keeps the class of its other sources."""
    picked = [item for item in binaries.rows if item.source == source]
    rows = [
        {
            "catalogue_id": item.main_id,
            "mint": False,
            "match_ra": item.ra,
            "match_dec": item.dec,
            "name": item.name,
            "class": None
            if item.main_id in held or (item.point and item.compact.kind == STAR)
            else X_RAY_BINARY_CLASS,
            **item.point_columns,
            **item.facts,
        }
        for item in picked
    ]
    lost = sum(
        item.resolved and item.point and item.main_id not in held for item in picked
    )
    if lost:
        logger.info(
            "x-ray binaries: %s: %d resolved binaries whose point holds no pair of"
            " theirs, of the class %s",
            source,
            lost,
            X_RAY_BINARY_CLASS,
        )
    at = SCHEMA.get_field_index("claims")
    table = pa.Table.from_pylist(rows, SCHEMA.remove(at))
    claims = claim_lists([[item.claim] for item in picked])
    return table.add_column(at, SCHEMA.field("claims"), claims)


def pair_rows(items: list[XrayBinary]) -> pa.Table:
    """PAIRS rows of resolved binaries, the donor first: on the binary's Gaia
    DR3 star where Gaia sees it. The builder finds the SIMBAD object that is
    one (`prepare.point_keys`)."""
    n = len(items)
    table = pa.table(
        {
            "source": pa.array([item.source for item in items], pa.string()),
            "system": pa.array([item.main_id for item in items], pa.string()),
            "gaia1": pa.array([item.gaia or None for item in items], pa.int64()),
            "gaia2": pa.nulls(n, pa.int64()),
            "key1": pa.array(np.zeros(n, np.int64)),
            "key2": pa.array(np.zeros(n, np.int64)),
            "point": pa.array(np.ones(n, bool)),
            "mass1": pa.array([item.donor_mass for item in items], pa.float32()),
            "mass2": pa.array([item.compact_mass for item in items], pa.float32()),
            "period": pa.array(
                [item.facts["orbital_period"] for item in items], pa.float64()
            ),
            "eccentricity": pa.array(
                [item.facts["eccentricity"] for item in items], pa.float32()
            ),
            "known": pa.array([X_RAY] * n, pa.string()),
        }
    )
    columns = {
        name: table[name] if name in table.column_names else pa.nulls(n, kind)
        for name, kind in zip(PAIRS.names, PAIRS.types)
    }
    return pa.table(columns, schema=PAIRS)


def system_pairs(binaries: XrayBinaries) -> tuple[pa.Table, dict[str, XrayBinary]]:
    """The PAIRS of the resolved binaries that are a point, each a point that
    holds the donor and the compact object, and every binary by Main_ID."""
    seen = [item for item in binaries.rows if item.resolved and item.point]
    return pair_rows(seen), {item.main_id: item for item in binaries.rows}


def galaxy_parents(binaries: XrayBinaries) -> list[Parents]:
    """The Cloud of each binary in one, and the galaxy of each binary of the
    papers, by catalogue, and of the other stars of its SIMBAD node."""
    found = []
    for source, release in CATALOGUES.items():
        mine = [
            (item.main_id, item.cloud)
            for item in binaries.rows
            if item.source == source and item.cloud is not None
        ]
        if mine:
            ids, clouds = zip(*mine)
            found.append(
                Parents(
                    f"{source} Magellanic Clouds", cloud_links(release, ids, clouds)
                )
            )
    hosted = [item for item in binaries.rows if item.host]
    if hosted:
        links = parent_links(
            PAPERS_CATALOGUE,
            [item.main_id for item in hosted],
            PGC,
            [str(item.host) for item in hosted],
        )
        found.append(Parents(f"{XRB_PAPERS} galaxies", links))
    neighbours = [(oid, item.host) for item in hosted for oid in item.neighbours]
    if neighbours:
        links = parent_links(
            SIMBAD_OID,
            [str(oid) for oid, _ in neighbours],
            PGC,
            [str(host) for _, host in neighbours],
        )
        found.append(Parents(f"{XRB_PAPERS} node stars", links))
    return found
