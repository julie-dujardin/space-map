"""The stars that the nodes hold, and the orbits of the pairs.

A held star is an entry of a node: a star with no point of its own, inside
the node's point or known from a catalogue only. It is a held star, with an
ID, when we draw its pair, or when a source gives it a letter or a name and we
know more of it: a name of its own (SIMBAD, the planet catalogues), a mass, a
radius, a temperature or a spectral type. A star that is only a letter stays
an entry: a magnitude or a separation earns no ID. An entry whose only values
are the masses of its Gaia orbit stays an entry too, and its pair keeps the
masses. The planets of a point that holds several stars orbit one of its
stars (`host_stars`), which takes the planet catalogues' values of their
host and is a held star. A planet that OEC puts around both stars (P-type),
or whose name or host name names two stars ("Kepler-451 (AB) b"), stays on
the point. Each value comes from the first source that has it: a paper, the
planet catalogues in their order, OEC's binaries and stars, the entry's tree
source, then the masses of its Gaia orbit. Its letter comes from the same
sources, but not from the planet catalogues. A held star of a pair with no
letter takes A when it is the heavier star, else B, and the other letter when
the other member has A or B.

A planet record whose star is an entry of its host's point, with no point
of its own, is drawn once (`match_records`): as that held star when it is
drawn as its star (`drawn_as_star`), else as a planet, and the entry stays
an entry and its pair is not drawn. The double-star catalogues list many
imaged companions with no id that the planet catalogues share, so an imaged
record with no such id is the one entry of its host whose separation agrees
with its own, when that entry is not plainly a star.

The catalogues do not share letters, so a letter stays with one member of a
system, an entry too: a star before a node, then the earlier tree source
(`_letter_order`). The other member gives it up. A held star keeps its claim,
which reads the source's letter.

A pair is a node of two members. Its orbit is that of its second member
about its first (`elements`), and the row names both by their places among
the node's members. The orbit sources reach a pair so:
- msc, orb6: the WDS id and the secondary's letters, which a member holds
  as its WDS or MSC id `<WDS id> <letters>` (an ORB6 orbit with no
  components is of A and B); else a pair whose members have
  the letters of the two sides, found by the primary's id or by the node's
  own WDS or MSC id;
- sbx: the same with its WDS alias and its component letters, else its
  Gaia DR3, HIP and HD ids, which name the point that holds the pair;
- literature and Gaia DR3: the point that holds the pair;
- oec: the OEC ids of the binary's stars on the members, else the point
  of one of its stars.
The MSC and the WDS share ids, and their separations tell whether an id names
one star (`Systems.two_stars`). An id of two stars reads the source's own
catalogue: the MSC its MSC id, ORB6 and SBX their WDS id. A member holds the
ids of its tree source only, so either catalogue reaches a star that an id
names. When it stands in both trees, the MSC's member comes first, as in the
trees, unless only the WDS's is in a pair.

A brown dwarf's pair has no point, so an orbit that names its host reaches the
pair only at the period of the record: the host can have a companion that we
do not see.

A point of three stars of two sides, as Aa and Ab1, Ab2, is the pair of its
lone star and the first star of the other side (`_outer_pairs`). The lone
star's side is none or the point's own: the MSC gives γ Cas Ac the side A of
the point, which holds Aa, Ab of Aab. Gaia DR3 sees that outer pair of a close
triple. The inner pair has no node of its own, so an orbit at its period stays
off, unless a paper gives it, as papers win: then the point is the inner pair.
A resolved X-ray binary at the inner pair's period makes the point that pair
before any orbit (`take_xray_inner`), and the pair takes the orbits of every
source. The third star takes no value of the pair.

An orbit whose secondary is the node's first member is turned round, unless
the other member is not its primary: the MSC calls a pair by the letter of its
first star, as A,B for A and BC, so the orbit goes on the pair above. Through
a point, the letters of the orbit's stars and of the members tell this, and
the stars of a paper or of OEC go to the members by them. With no letters
that agree, the orbit's primary is the first member.

Each element comes from the first orbit that has it: papers, the MSC, ORB6,
SBX, OEC, then Gaia DR3, and inside a source the orbit with the most
elements first. A measured e or ω goes before an assumed one. A node that
may be either node is settled by an orbit whose ω is fixed: when the two ω
are more than 90° apart, Ω and ω turn by 180°. An assumed ω, on either side,
settles nothing. The mass ratio comes from the papers' masses, then the K1
and K2 of the MSC and SBX, then the Gaia DR3 masses, then OEC's, then the
MSC's two masses of the pair (sys.tsv).

The second member of a pair is a black hole when its masses pass the rule of
`constants.stars.black_holes`. A paper that gives both masses decides, as
papers win, and its black hole is `confirmed`. Else the Gaia masses of a dark
companion (`dark`) decide, and the black hole is a `candidate`. Its held star
has the class BLACK_HOLE, a star STAR_CLASS. A dark companion adds no light to
its point's, and its star takes the letter A. The compact object of an X-ray
binary or a pulsar adds none either: the point's light is the other star's.

The point of a resolved X-ray binary, or its root where Gaia does not see
it (`catalogue`), holds its donor and its compact object (`match_xray`). The
compact object takes the kind and status that `sources.xray_binaries` gives
it, and no name and no letter: a page names it by the binary. The donor
takes its point's name, as the binary's name replaces it on the point. Where
another source gives the point its stars, the binary is the pair at its
measured period, and the point and its stars keep that source's names
(`_on_tree`).
The pair's orbit is a model, `elements.xray_elements`, from its period, its two
masses and its disk's plane, else the catalogue's typical ones, where no other
source gives one. A velocity orbit has a measured P, e, ω and epoch, but no
inclination. The model then gives only the plane and the masses
(`elements.with_model`).
The point of a resolved binary pulsar (`pulsars.binaries`) holds the pulsar
and its companion (`match_pulsars`) in the same way: the pulsar with no
name, the companion of the class that ATNF gives and with its point's name.
Its timing orbit, where ATNF gives one, is the orbit of the pair, with its
two masses. Where they rest on an assumed pulsar mass, the orbit names
ASSUMED_MASSES in `assumed`.

An orbit is drawn when it has P, a, i and, unless it is circular, ω. a in
arcsec takes the node's distance, else Kepler's third law gives it from the
total mass of the papers, Gaia DR3 or OEC; the MSC's masses give only the
barycentre. A circular orbit with no ω takes CIRCULAR_OMEGA, and an orbit with
no epoch has its periastron at J2000, each named in `assumed`. With no Ω the
node is assumed at the commit, as the planets' node (`assumed_node`).
"""

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.stars.black_holes import BLACK_HOLE, is_black_hole
from space_map_data.constants.stars.class_basis import CANDIDATE, CONFIRMED
from space_map_data.extrasolar import frame
from space_map_data.extrasolar.exoplanets.catalogues import OEC, P_TYPE, larger_error
from space_map_data.extrasolar.exoplanets.iau import SEEN_BY, drawn_as_star
from space_map_data.extrasolar.exoplanets.table import default_node
from space_map_data.extrasolar.pulsars.ingest import PULSAR
from space_map_data.extrasolar.sources.gaia_orbits import ASTROMETRIC
from space_map_data.extrasolar.sources.simbad import star_name
from space_map_data.extrasolar.sources.xray_binaries import STAR as XRAY_STAR
from space_map_data.extrasolar.sources.xray_binaries import XrayBinary
from space_map_data.extrasolar.systems import host_stars
from space_map_data.extrasolar.systems.assemble import ENTRY, STAR, SYSTEM, Systems
from space_map_data.extrasolar.systems.elements import (
    ASSUMED_MASSES,
    Elements,
    Typical,
    catalogue_elements,
    gaia_elements,
    typical_xray,
    with_model,
    xray_elements,
)
from space_map_data.extrasolar.systems.nodes import (
    GAIA_DR3,
    GAIA_ORBITS,
    HD,
    HIP,
    MSC_ID,
    PLANETS,
    SIMBAD,
    TREE_SOURCES,
    WDS,
    WDS_ID,
)
from space_map_data.extrasolar.systems.orbits import (
    LITERATURE,
    MSC,
    OEC_STAR,
    ORB6,
    ORBIT_SOURCES,
    SBX,
)
from space_map_data.extrasolar.systems.planets import HOST_COLUMNS
from space_map_data.extrasolar.systems.prepare import MEMBER, Inputs, same_period
from space_map_data.extrasolar.systems.resolve import Resolver
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    REFERENCE,
    SYSTEM_STAR,
    X_RAY_BINARIES,
)

logger = logging.getLogger(__name__)

# Papers and pulsar timing come first, X-ray models last.
DRAW_SOURCES = (
    LITERATURE,
    ATNF_PSRCAT,
    *ORBIT_SOURCES[1:],
    GAIA_ORBITS,
    *X_RAY_BINARIES,
)
# The MSC's code of a mass from the absolute V magnitude.
MSC_V_MASS = "v"
# What gives a pair's mass ratio, first to last: two masses of a source, or
# the K1 and K2 of its orbits.
MASSES, VELOCITIES = "masses", "velocities"
MASS_RATIO_SOURCES = (
    (LITERATURE, MASSES),
    (ATNF_PSRCAT, MASSES),
    (MSC, VELOCITIES),
    (SBX, VELOCITIES),
    (GAIA_ORBITS, MASSES),
    (OEC, MASSES),
    (MSC, MASSES),
)
TOTAL_MASS_SOURCES = (LITERATURE, GAIA_ORBITS, OEC)
# The tree sources whose letter is a component label as it stands ("Aab").
LETTER_SOURCES = frozenset({WDS, MSC})
PAIR_LETTERS = ("A", "B")
BARYCENTRE, PRIMARY = "barycentre", "primary"
# The tags of the two stars of a Gaia DR3 orbit, of an X-ray binary and of a
# binary pulsar.
GAIA_SIDES = ("primary", "secondary")
X_RAY_SIDES = ("donor", "compact object")
PULSAR_SIDES = ("pulsar", "companion")
# The start of the name of a star that only Gaia names (`sources.gaia`).
GAIA_NAME = "Gaia DR4 "
ASSUMED_PHASE = "assumed"
# The elements that an orbit can fill itself (`Elements.assumed`).
ASSUMABLE = ("period", "eccentricity", "inclination", "node", "arg_periastron")
ELEMENTS = (
    "period",
    "semi_major_axis",
    "eccentricity",
    "inclination",
    "node",
    "arg_periastron",
    "epoch",
)
STAR_VALUES = (
    "mass",
    "radius",
    "teff",
    "metallicity",
    "logg",
    "age",
    "spectral_type",
)
MASS_ERRORS = ("mass_error_upper", "mass_error_lower")
STAR_CLASS = "star"
# A component letter of the WDS and the MSC, and one at the end of a name,
# after a space or a number ("HD 27028A").
COMPONENT = re.compile(r"^[A-Z][a-z]?\d?$")
NAME_LETTER = re.compile(r"(?:\s|(?<=\d))(?P<letter>[A-Z][a-z]?\d?)$")
# A name of two or more stars, with or without a planet letter after it:
# "Kepler-451 (AB)b", "TOI-1338 AB b", "DI Tau (AB)".
PAIR_NAME = re.compile(r"(?:\s|\()\(?[A-D]{2,}\)?\s?[b-z]?$")
# The ids of an SBX system that name a point.
SBX_KEYS = (GAIA_DR3, HIP, HD)
JULIAN_YEAR = 365.25
# How far an entry's separation and an imaged record's semi-major axis over
# the distance can differ and still be one companion: a separation is
# projected.
SEPARATION_RATIO = 1.25
# The spectral types of a star, not a brown dwarf: O to M6, and white dwarfs.
STELLAR_TYPE = re.compile(r"^(?:[OBAFGK]|M[0-6](?!\d)|D[ABCOQZ])")

PAIR_ORBITS = pa.schema(
    [
        ("number", pa.int64()),
        # The places of the pair's two members among its node's members: a
        # point of three stars holds a pair of two of them.
        ("first", pa.int8()),
        ("second", pa.int8()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("period", pa.float64()),
        ("semi_major_axis", pa.float64()),
        ("semi_major_axis_arcsec", pa.float64()),
        ("eccentricity", pa.float64()),
        ("inclination", pa.float64()),
        ("node", pa.float64()),
        ("node_ascending", pa.bool_()),
        ("arg_periastron", pa.float64()),
        ("epoch", pa.float64()),
        ("mean_anomaly", pa.float64()),
        ("phase", pa.string()),
        ("barycentre", pa.float64()),
        ("mass_ratio_source", pa.string()),
        *((f"{name}_source", pa.string()) for name in ELEMENTS),
        ("assumed", pa.list_(pa.string())),
        ("computed", pa.list_(pa.string())),
        ("references", pa.list_(REFERENCE)),
    ]
)
HELD_STARS = pa.schema(
    [
        # The row of the entry in `Systems.members`, and its node.
        ("member", pa.int64()),
        ("number", pa.int64()),
        # Names the star in its node, for its claim (`_tag`). Null when
        # nothing of its own names it.
        ("tag", pa.string()),
        ("letter", pa.string()),
        # True when the letter is A or B of its pair, not a source's.
        ("pair_letter", pa.bool_()),
        # The name that SIMBAD or a planet catalogue gives the star.
        ("own_name", pa.string()),
        # Its Metadata class: STAR_CLASS, or BLACK_HOLE with its
        # `class_basis`, or the kind of an X-ray binary's compact object.
        ("class", pa.string()),
        *((f.name, f.type) for f in SYSTEM_STAR),
    ]
)


@dataclass
class Drawn:
    held: pa.Table
    orbits: pa.Table
    counts: Counter = field(default_factory=Counter)
    # Planet record → the member row of the held star that it orbits.
    hosts: dict[int, int] = field(default_factory=dict)
    # Each planet that moves to a held star or stays on its point, and why.
    host_lines: list[str] = field(default_factory=list)
    # Planet record → the member row of the held star that it is drawn as.
    stars: dict[int, int] = field(default_factory=dict)
    # The catalogue name of the point of each resolved X-ray binary and
    # binary pulsar, by node.
    names: dict[int, str] = field(default_factory=dict)
    # The Main_ID of each X-ray binary whose point holds its pair.
    xray_points: frozenset[str] = frozenset()
    # The name of each binary pulsar's point, by node, which the point's row
    # of the star-systems pass gives.
    pulsar_points: dict[int, str] = field(default_factory=dict)


@dataclass
class _Pair:
    first: int
    second: int
    orbits: list[Elements] = field(default_factory=list)
    # The two stars of a paper or of OEC, first member first: source →
    # (first, second), each with the keys of STAR_VALUES, `label` and
    # `spectral_type_reference`.
    stars: dict[str, tuple[dict, dict]] = field(default_factory=dict)
    reference: str | None = None
    # The MSC's two masses of the pair, first member first, and their codes.
    msc_masses: tuple[float, float] | None = None
    msc_codes: str | None = None
    # Its Gaia orbit's companion gives no light, and the Gaia masses make it
    # a black hole (`dark`).
    dark: bool = False
    gaia_black_hole: bool = False


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _order(item: Elements) -> tuple:
    return (
        DRAW_SOURCES.index(item.source),
        -item.drawn_elements(),
        item.grade or 99,
        item.row,
    )


def _star(row: dict) -> dict:
    """A star of a paper or of OEC, which give no metallicity, log g or age,
    with the errors of its mass and the larger error of its radius and of its
    Teff."""
    names = (*STAR_VALUES, "label", "spectral_type_reference", *MASS_ERRORS)
    return {name: row.get(name) for name in names} | {
        f"{name}_error": larger_error(
            row.get(f"{name}_error_upper"), row.get(f"{name}_error_lower")
        )
        for name in ("radius", "teff")
    }


def _two(stars: list[dict]) -> tuple[dict, dict]:
    """The first two stars of a binary."""
    found = [_star(s) for s in stars[:2]]
    found += [{}] * (2 - len(found))
    return found[0], found[1]


def _letter(text: str | None) -> str | None:
    """The component letter of a label, or of a name that ends in one."""
    if not text:
        return None
    if COMPONENT.match(text):
        return text
    found = NAME_LETTER.search(text)
    return found["letter"] if found else None


def _source_letter(entry: dict, labels: Iterable[str | None] = ()) -> str | None:
    """The component letter that a source gives a member: one at the end of
    one of `labels` or of its own letter or label, else its letter as the WDS
    or the MSC gives it ("Aab", "S17")."""
    texts = [*labels, entry["letter"], entry["label"]]
    found = next((letter for text in texts if (letter := _letter(text))), None)
    if found is None and entry["source"] in LETTER_SOURCES:
        found = entry["letter"]
    return found


def _letter_order(entry: dict, row: int) -> tuple[bool, int, int]:
    """Which member of a system keeps a letter that several have, lowest
    first. A node's letter is that of its main star, so a star goes first.
    Then the order is the tree sources, then the members."""
    source = entry["source"]
    rank = TREE_SOURCES.index(source) if source in TREE_SOURCES else len(TREE_SOURCES)
    return entry["kind"] == SYSTEM, rank, row


def without_letters(members: pa.Table, rows: set[int]) -> pa.Table:
    """`members` with no letter on `rows`. `inner` goes too, and a `label`
    that only repeats the letter, because a client reads them as the letter."""
    keep = np.ones(members.num_rows, bool)
    keep[list(rows)] = False
    mask = pa.array(keep)
    only_letter = pc.equal(members["label"], members["letter"]).fill_null(False)
    kept = {
        "letter": mask,
        "inner": mask,
        "label": pc.or_(mask, pc.invert(only_letter)),
    }
    for name, stays in kept.items():
        column = pc.if_else(stays, members[name], pa.scalar(None, pa.string()))
        members = members.set_column(members.schema.get_field_index(name), name, column)
    return members


def _tag(entry: dict, letter: str | None) -> str | None:
    """What names a held star in its node, the same in each ingest: its own
    letter or label, else its side of its Gaia DR3 orbit, else the letter of
    a paper or of OEC (`letter`). None when nothing does: its place among
    the members can change."""
    if entry["letter"] or entry["label"]:
        return entry["letter"] or entry["label"]
    # Only the companion has the kind of the orbit (`assemble`).
    if entry["source"] == GAIA_ORBITS:
        return GAIA_SIDES[entry["known"] is not None]
    if entry["source"] in X_RAY_BINARIES:
        return X_RAY_SIDES[entry["known"] is not None]
    if entry["source"] == ATNF_PSRCAT:
        return PULSAR_SIDES[entry["known"] is not None]
    return letter


def _ids_of(items: list[dict] | None) -> frozenset[tuple[str, str, str]]:
    """A CROSS_ID list as (catalogue, release, catalogue id)."""
    return frozenset(
        (i["catalogue"], i["release"], i["catalogue_id"]) for i in items or []
    )


def _host_ids(planet: dict) -> frozenset[tuple[str, str, str]]:
    return _ids_of(planet["host_ids"])


def host_of(planet: dict, key_of: dict[tuple[str, str, str], int]) -> host_stars.Host:
    """The planets' star of a PLANETS_INPUT row: each value of its first
    catalogue that has it, the letters at the end of its names, its ids
    whose key (`key_of`) is not its point's, and whether its ids with a key
    are all its point's."""
    values = planet["host_values"] or []

    def first(name: str) -> dict | None:
        return next((v for v in values if v[name] is not None), None)

    teff, mass = first("teff"), first("mass")
    keys = {key_of[i] for i in _host_ids(planet)} - {0}
    return host_stars.Host(
        ids=frozenset(i for i in _host_ids(planet) if key_of[i] != planet["host"]),
        of_point=keys == {planet["host"]},
        letters=frozenset(
            letter for name in planet["host_names"] or [] if (letter := _letter(name))
        ),
        teff=None if teff is None else teff["teff"],
        mass=None if mass is None else mass["mass"],
        mass_error=None if mass is None else mass["mass_error"],
    )


def _teff_error(values: dict) -> float | None:
    """The Teff error of a source. A catalogue's 0 is no error given."""
    return values.get("teff_error") or None


def _named(entry: dict, values: dict) -> bool:
    """Whether a source names an entry, so that it can be a held star."""
    return values["letter"] is not None or bool(entry["label"])


def _own_name(entry: dict) -> str | None:
    """The name that SIMBAD or a planet catalogue gives an entry, spelled as
    the name of a star."""
    label = entry["label"]
    if not label:
        return None
    if entry["source"] == SIMBAD:
        return star_name([label], label)
    return label if entry["source"] == PLANETS else None


def _missing(values: dict) -> str | None:
    """The first element that the orbit needs and lacks."""
    if not values["period"] or values["period"] <= 0:
        return "period"
    if values["semi_major_axis"] is None:
        return "semi-major axis"
    if values["inclination"] is None:
        return "inclination"
    e = values["eccentricity"]
    if e is None or not 0 <= e < 1:
        return "eccentricity in [0, 1)"
    if values["arg_periastron"] is None:
        return "argument of periastron"
    return None


class Drawer:
    """Matches the orbit sources to the pairs of `systems` and draws them."""

    def __init__(self, systems: Systems, inputs: Inputs, resolver: Resolver) -> None:
        self.systems = systems
        self.inputs = inputs
        self.resolver = resolver
        self.counts: Counter = Counter()
        nodes = systems.nodes.take(pc.sort_indices(systems.nodes["node"]))
        self.number = nodes["node"].to_numpy()
        self.parent = nodes["parent"].fill_null(0).to_numpy()
        self.root = nodes["root"].to_numpy()
        self.ra = nodes["ra"].fill_null(np.nan).to_numpy()
        self.dec = nodes["dec"].fill_null(np.nan).to_numpy()
        self.distance = nodes["distance"].fill_null(np.nan).to_numpy()
        self.member_node = systems.members["node"].to_numpy()
        starts = np.searchsorted(self.member_node, self.number)
        ends = np.searchsorted(self.member_node, self.number, "right")
        two = np.flatnonzero(ends - starts == 2)
        self.pairs = {
            int(self.number[at]): _Pair(int(starts[at]), int(starts[at] + 1))
            for at in two.tolist()
        }
        keys = nodes["key"].to_numpy()
        self.point_node = {
            int(key): int(number)
            for key, number in zip(keys[two].tolist(), self.number[two].tolist())
            if key
        }
        # The periods of the records of each pair of a host and its brown dwarf.
        self.record_periods: dict[int, list[float]] = {}
        self.point_node = self._host_pairs() | self.point_node
        # The node of each point, by its key.
        self.node_of = {
            key: number
            for key, number in zip(
                systems.nodes["key"].to_pylist(),
                systems.nodes["node"].to_pylist(),
                strict=True,
            )
            if key
        }
        # The points of three stars with their outer pair, and the letters of
        # the side that their second member stands for.
        self.outer: set[int] = set()
        self.sides: dict[int, str] = {}
        # The member rows and the period of the inner pair of these points.
        self.inner_pairs: dict[int, tuple[int, int]] = {}
        self.inner_periods: dict[int, float] = {}
        self._outer_pairs(keys, starts, ends)
        # The points that hold three or more stars.
        self.other_points = set(keys[keys != 0].tolist()) - set(self.point_node)
        # The nodes that are points, and their members as `host_stars`
        # compares them.
        self.points = set(self.number[keys != 0].tolist())
        self.compared: dict[int, list[host_stars.Member]] = {}
        self.msc_members = self._member_ids((MSC_ID,))
        self.wds_members = self._member_ids((WDS_ID,))
        self.by_node = self._node_ids(nodes)
        self.by_oec = self._member_ids((OEC_STAR,))
        self.oec_of = {row: name for name, row in self.by_oec.items()}
        self.oec_stars: dict[str, dict] = {}
        # The member rows that give up their letter.
        self.repeated: set[int] = set()
        # Planet record → member row, and the planet catalogues' values of
        # each member that planets orbit, in catalogue order.
        self.planet_hosts: dict[int, int] = {}
        self.host_values: dict[int, list[tuple[str, dict]]] = {}
        self.host_lines: list[str] = []
        # Member row → the planet records that are that entry, and whether
        # each is drawn as its star (`match_records`); then record → the row
        # of the held star that it is drawn as.
        self.record_entries: dict[int, list[tuple[int, bool]]] = {}
        self.record_stars: dict[int, int] = {}
        # The class, its basis and its paper of each member of an X-ray
        # binary or a binary pulsar, by member row (`match_xray`,
        # `match_pulsars`).
        self.classes: dict[int, tuple[str, str | None, str | None]] = {}
        # The own name of such a member, by member row. A page names a member
        # with no name by its pair.
        self.own_names: dict[int, str | None] = {}
        # The catalogue name of each point that holds an X-ray binary or a
        # binary pulsar, by node.
        self.binary_names: dict[int, str] = {}
        # The X-ray binary of each held compact object, by member row.
        self.compact_binaries: dict[int, XrayBinary] = {}
        # The name of each point of a binary pulsar, by node.
        self.pulsar_points: dict[int, str] = {}
        # The Main_IDs of the X-ray binaries whose point holds their pair.
        self.xray_points: set[str] = set()
        stars = inputs.catalogue_stars
        if stars is not None:
            for star in stars.filter(pc.equal(stars["source"], OEC)).to_pylist():
                if star["label"]:
                    self.oec_stars.setdefault(star["label"], _star(star))

    def _host_pairs(self) -> dict[int, int]:
        """The pair of each host whose brown dwarf is its partner. An orbit
        that names the host can be of that pair (`_of_pair`)."""
        overlaps = self.systems.overlaps
        records: dict[int, list[dict]] = defaultdict(list)
        for item in overlaps.filter(pc.equal(overlaps["outcome"], MEMBER)).to_pylist():
            records[item["key"]].append(item)
        keys = self.systems.members["key"].to_numpy()
        found: dict[int, int] = {}
        for row in np.flatnonzero(np.isin(keys, list(records))).tolist():
            number = int(self.member_node[row])
            pair = self.pairs.get(number)
            if pair is None:
                continue
            for item in records[int(keys[row])]:
                if item["host"] in (keys[pair.first], keys[pair.second]):
                    found[item["host"]] = number
                    periods = self.record_periods.setdefault(number, [])
                    if item["period"]:
                        periods.append(item["period"])
        return found

    def _outer_pairs(
        self, keys: np.ndarray, starts: np.ndarray, ends: np.ndarray
    ) -> None:
        """Give each point of three stars of two sides its outer pair."""
        three = np.flatnonzero((ends - starts == 3) & (keys != 0))
        rows = pa.array(np.repeat(starts[three], 3) + np.tile([0, 1, 2], three.size))
        members = self.systems.members.select(["inner", "period"]).take(rows)
        inner = members["inner"].to_pylist()
        period = members["period"].to_pylist()
        for index, at in enumerate(three.tolist()):
            first, second, third = inner[3 * index : 3 * index + 3]
            if second is not None and second == third and _level_of(first, second):
                other = 1
            elif first is not None and first == second and _level_of(third, first):
                other = 2
            else:
                continue
            number = int(self.number[at])
            start = int(starts[at])
            self.pairs[number] = _Pair(start, start + other)
            self.point_node[int(keys[at])] = number
            self.outer.add(number)
            self.inner_pairs[number] = (start + 2 - other, start + 3 - other)
            if other == 1:
                self.sides[number] = second
            if (found := period[3 * index + 3 - other]) is not None:
                self.inner_periods[number] = found

    def _member_ids(self, catalogues: tuple[tuple[str, str], ...]) -> dict[str, int]:
        """The member row of each id of these catalogues on a member."""
        ids = self.systems.members["ids"].combine_chunks()
        flat = pc.list_flatten(ids)
        hit = pa.array(np.zeros(len(flat), bool))
        for catalogue, release in catalogues:
            hit = pc.or_(
                hit,
                pc.and_(
                    pc.equal(flat.field("catalogue"), catalogue),
                    pc.equal(flat.field("release"), release),
                ),
            )
        hit = hit.fill_null(False)
        texts = flat.field("catalogue_id").filter(hit).to_pylist()
        rows = pc.list_parent_indices(ids).filter(hit).to_pylist()
        found: dict[str, int] = {}
        for text, row in zip(texts, rows):
            if found.setdefault(text, row) != row:
                self.counts["member ids that two members hold"] += 1
        return found

    def _node_ids(self, nodes: pa.Table) -> dict[str, int]:
        """The node of each of its WDS and MSC ids."""
        ids = nodes["catalogue_ids"].combine_chunks()
        flat = pc.list_flatten(ids)
        hit = pc.or_(
            pc.equal(flat.field("catalogue"), WDS_ID[0]),
            pc.equal(flat.field("catalogue"), MSC_ID[0]),
        ).fill_null(False)
        texts = flat.field("catalogue_id").filter(hit).to_pylist()
        rows = pc.list_parent_indices(ids).filter(hit).to_numpy()
        found: dict[str, int] = {}
        for text, number in zip(texts, self.number[rows].tolist()):
            found.setdefault(text, number)
        return found

    def _letters(self, row: int) -> str | None:
        members = self.systems.members
        return _letter(members["letter"][row].as_py() or members["label"][row].as_py())

    # Matching

    def _add(self, number: int, item: Elements, flipped: bool) -> None:
        self.pairs[number].orbits.append(item.flipped() if flipped else item)
        self.counts[f"{item.source}: orbits on a pair"] += 1

    def _component(self, source: str, text: str) -> int | None:
        """The member row with the component id `text`, for an orbit source.
        An id of two stars reads its own catalogue. An id of one star takes
        the MSC's member, unless only the WDS's is in a pair."""
        msc, wds = self.msc_members.get(text), self.wds_members.get(text)
        if text in self.systems.two_stars:
            return msc if source == MSC else wds
        if msc is None or (wds is not None and self.member_node[msc] not in self.pairs):
            return wds
        return msc

    def _by_component(self, source: str, text: str) -> tuple[int, int] | None:
        """The node of the member that has the id `text`, and its row."""
        row = self._component(source, text)
        return None if row is None else (int(self.member_node[row]), row)

    def _by_letters(
        self, source: str, wds: str, primary: str | None, secondary: str
    ) -> tuple[int, bool] | None:
        """A pair whose members have the letters of the two sides, reached by
        the primary's id or by the node's own id, and whether its first
        member is the secondary. A letter of two stars tells nothing."""
        if not primary or f"{wds} {secondary}" in self.systems.two_stars:
            return None
        numbers = []
        row = self._component(source, f"{wds} {primary}")
        if row is not None:
            numbers.append(int(self.member_node[row]))
        for text in (f"{wds} {primary}{secondary}", wds):
            if (number := self.by_node.get(text)) is not None:
                numbers.append(number)
        for number in numbers:
            pair = self.pairs.get(number)
            if pair is None:
                continue
            side = self.sides.get(number) or self._letters(pair.second)
            found = (self._letters(pair.first), side)
            if found in ((primary, secondary), (secondary, primary)):
                return number, found[0] == secondary
        return None

    def _heads_another_pair(self, pair: _Pair, row: int, primary: str | None) -> bool:
        """Whether the member `row`, an orbit's secondary, is the first star
        of a pair with a star that is not the orbit's primary. The other
        member can be a pair, as CD."""
        members = self.systems.members
        other = members["letter"][pair.second].as_py() or self._letters(pair.second)
        if row != pair.first or not primary or not other:
            return False
        return not (other.startswith(primary) or primary.startswith(other))

    def _pair_above(self, number: int) -> tuple[int, bool] | None:
        """The pair that holds the node `number`, and whether that node is its
        first member."""
        above = int(self.parent[np.searchsorted(self.number, number)])
        pair = self.pairs.get(above)
        if pair is None:
            return None
        return above, self.systems.members["member"][pair.first].as_py() == number

    def _secondary_pair(
        self, number: int, pair: _Pair, row: int, primary: str | None, what: str
    ) -> tuple[int, bool] | None:
        """The pair of an orbit whose secondary is the member `row` of `pair`,
        the node `number`, or the pair above when that member heads another
        pair, and whether its first member is the secondary. None with no
        pair above. `what` names the count."""
        if not self._heads_another_pair(pair, row, primary):
            return number, row == pair.first
        self.counts[f"{what} of a star that heads a pair"] += 1
        return self._pair_above(number)

    def _on_component(
        self, item: Elements, text: str, primary: str | None = None
    ) -> bool:
        """Put the orbit on the pair whose member has the id `text`, or on the
        pair above when that member heads another pair. False when no such
        pair is there."""
        hit = self._by_component(item.source, text)
        if hit is None:
            return False
        number, row = hit
        pair = self.pairs.get(number)
        if pair is None or row not in (pair.first, pair.second):
            self.counts[f"{item.source}: orbits of a node that is no pair"] += 1
            return True
        found = self._secondary_pair(
            number, pair, row, primary, f"{item.source}: orbits"
        )
        if found is None:
            return False
        self._add(found[0], item, found[1])
        return True

    def _on_letters(
        self, item: Elements, wds: str, primary: str | None, secondary: str
    ) -> bool:
        """Put the orbit on a pair whose members have the letters of its two
        sides."""
        found = self._by_letters(item.source, wds, primary, secondary)
        if found is None:
            return False
        self._add(found[0], item, found[1])
        self.counts[f"{item.source}: orbits on a pair by its letters"] += 1
        return True

    def _points(
        self, wanted: list[tuple[int, tuple[str, str], str]]
    ) -> tuple[dict[int, int], set[int]]:
        """The pair of the point of each (index, catalogue, id), by index, and
        the indexes whose point holds more than two stars."""
        by_catalogue: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        for index, catalogue, text in wanted:
            by_catalogue[catalogue].append((index, text))
        found: dict[int, int] = {}
        larger: set[int] = set()
        for catalogue, items in sorted(by_catalogue.items()):
            texts = pa.array([text for _, text in items], pa.string())
            keys = self.resolver.keys(*catalogue, texts)
            for (index, _), key in zip(items, keys.tolist()):
                number = self.point_node.get(int(key))
                if number is not None:
                    found.setdefault(index, number)
                elif key in self.other_points:
                    larger.add(index)
        return found, larger

    def _of_pair(self, number: int, item: Elements) -> bool:
        """Whether an orbit that names a point is of its pair. The pair of a
        host and its brown dwarf takes only the orbit of the record's period.
        A point of three stars takes the orbit of its inner pair from a paper
        only, and then no other (`take_xray_inner` takes it first)."""
        period = item.period
        assert period is not None
        inner = self.inner_periods.get(number)
        if inner is not None and same_period(period, inner):
            if item.source != LITERATURE:
                self.counts[f"{item.source}: orbits of an inner pair"] += 1
                return False
            self._take_inner(number)
        periods = self.record_periods.get(number)
        if periods is None:
            return True
        if any(same_period(period, found) for found in periods):
            return True
        self.counts[f"{item.source}: orbits of a host at another period"] += 1
        return False

    def _take_inner(self, number: int) -> None:
        """Make the point of three stars `number` the pair of its inner two."""
        self.pairs[number] = _Pair(*self.inner_pairs[number])
        self.record_periods[number] = [self.inner_periods.pop(number)]
        self.outer.discard(number)
        self.sides.pop(number, None)

    def match_catalogues(self) -> None:
        table = self.inputs.catalogue_orbits
        if table is None:
            return
        rows = table.to_pylist()
        stars: dict[tuple[str, str | None], list[dict]] = defaultdict(list)
        if self.inputs.catalogue_stars is not None:
            for star in self.inputs.catalogue_stars.to_pylist():
                stars[(star["source"], star["system"])].append(star)
        wanted: list[tuple[int, tuple[str, str], str]] = []
        items: dict[int, Elements] = {}
        for at, row in enumerate(rows):
            item = catalogue_elements(row)
            source = row["source"]
            if item is None:
                self.counts[f"{source}: orbits with no period"] += 1
                continue
            items[at] = item
            before = len(wanted)
            ids = [
                ((i["catalogue"], i["release"]), i["catalogue_id"])
                for i in row["ids"] or []
            ]
            wds = [text for pair, text in ids if pair == WDS_ID]
            primary, letters = row["primary"], row["secondary"]
            if source == ORB6 and not row["pair"]:
                # As in the WDS, no components name the only pair, A and B.
                primary, letters = "A", "B"
            if source not in (MSC, ORB6, SBX):
                letters = None
            text = f"{wds[0]} {letters}" if wds else ""
            if letters and wds and self._on_component(item, text, primary):
                continue
            if letters and wds and self._on_letters(item, wds[0], primary, letters):
                continue
            if source == SBX:
                wanted += [(at, pair, text) for pair, text in ids if pair in SBX_KEYS]
            elif source == LITERATURE:
                wanted += [(at, pair, text) for pair, text in ids]
            elif source == OEC:
                binary = [
                    s
                    for s in stars[(OEC, row["system"])]
                    if s["designation"] == row["designation"]
                ]
                if self._oec_members(item, binary):
                    continue
                wanted += [(at, OEC_STAR, s["label"]) for s in binary if s["label"]]
            if len(wanted) == before:
                self.counts[f"{source}: orbits of pairs in no tree"] += 1
        found, larger = self._points(wanted)
        for at in sorted({index for index, _, _ in wanted}):
            item = items[at]
            number = found.get(at)
            if number is None:
                where = "a node that is no pair" if at in larger else "pairs in no tree"
                self.counts[f"{item.source}: orbits of {where}"] += 1
                continue
            if not self._of_pair(number, item):
                continue
            pair, row = self.pairs[number], rows[at]
            two = _two(
                [
                    s
                    for s in stars[(item.source, row["system"])]
                    if s["designation"] == row["designation"]
                ]
            )
            labels = (row["primary"], row["secondary"])
            if item.source == OEC:
                labels = (two[0].get("label"), two[1].get("label"))
            turned = self._turned(pair, labels)
            self._add(number, item, turned)
            if turned:
                two = (two[1], two[0])
                self.counts[f"{item.source}: orbits turned by the letters"] += 1
            if item.source == LITERATURE:
                pair.stars[LITERATURE] = two
                pair.reference = row["reference"]
            elif item.source == OEC:
                pair.stars.setdefault(OEC, two)

    def _turned(self, pair: _Pair, labels: tuple[str | None, str | None]) -> bool:
        """Whether the secondary of an orbit whose two stars have these
        labels is the pair's first member, by their letters. With no letters
        that agree, its primary is the first member."""
        first, second = self._letters(pair.first), self._letters(pair.second)
        primary, secondary = (_letter(label) for label in labels)
        return (secondary is not None and secondary == first) or (
            primary is not None and primary == second
        )

    def _oec_members(self, item: Elements, binary: list[dict]) -> bool:
        """Put an OEC binary on the pair whose members are its two stars."""
        rows = [self.by_oec.get(s["label"]) for s in binary if s["label"]]
        if len(binary) != 2 or len(rows) != 2 or None in rows:
            return False
        first, second = rows
        assert first is not None
        number = int(self.member_node[first])
        pair = self.pairs.get(number)
        if pair is None or {first, second} != {pair.first, pair.second}:
            return False
        flipped = first == pair.second
        self._add(number, item, flipped)
        stars = _two(binary)
        pair.stars[OEC] = (stars[1], stars[0]) if flipped else stars
        return True

    def match_msc_masses(self) -> None:
        """Put the MSC's two masses of each pair on the pair, as its orbits
        reach it."""
        table = self.inputs.catalogue_stars
        if table is None:
            return
        by_row: dict[int, list[dict]] = defaultdict(list)
        for star in table.filter(pc.equal(table["source"], MSC)).to_pylist():
            by_row[star["row"]].append(star)
        for first, second in by_row.values():
            wds, primary, secondary = (
                first["system"],
                first["primary"],
                first["secondary"],
            )
            hit = self._by_component(MSC, f"{wds} {secondary}")
            if hit is None:
                found = self._by_letters(MSC, wds, primary, secondary)
                if found is None:
                    self.counts["msc: masses of pairs in no tree"] += 1
                    continue
            else:
                number, row = hit
                pair = self.pairs.get(number)
                if pair is None or row not in (pair.first, pair.second):
                    self.counts["msc: masses of a node that is no pair"] += 1
                    continue
                found = self._secondary_pair(number, pair, row, primary, "msc: masses")
                if found is None:
                    continue
            number, flipped = found
            pair = self.pairs[number]
            if pair.msc_masses is not None:
                continue
            stars = (second, first) if flipped else (first, second)
            pair.msc_masses = (stars[0]["mass"], stars[1]["mass"])
            pair.msc_codes = "/".join(s["mass_method"] or "-" for s in stars)
            self.counts["msc: masses on a pair"] += 1

    def match_gaia(self) -> None:
        table = self.inputs.orbit_elements
        keys = self.systems.orbit_keys
        if table is None or not keys.size:
            return
        at = np.flatnonzero(np.isin(keys, np.array(list(self.point_node), np.int64)))
        rows = table.take(pa.array(at)).to_pylist()
        for index, key, row in zip(at.tolist(), keys[at].tolist(), rows):
            item = gaia_elements(row, index)
            number = self.point_node[int(key)]
            if item is None or not self._of_pair(number, item):
                continue
            self._add(number, item, False)
            pair = self.pairs[number]
            pair.dark, pair.gaia_black_hole = row["dark"], row["black_hole"]
            if row["nss_solution_type"] in ASTROMETRIC:
                case = "a relative orbit" if item.a_au else "a photocentre only"
                self.counts[f"Gaia astrometric orbits on a pair: {case}"] += 1

    def match_xray(self) -> None:
        """The resolved X-ray binaries whose point or root holds their pair.
        The donor's own name is its point's, unless that is a Gaia number or
        the binary's: the binary takes the point's name in Metadata. A donor
        with no point has no name of its own. The star systems give the point
        of a binary the class "X-ray binary" (`ingest.pass_rows`)."""
        typical = typical_xray(self.inputs.xray.values())
        for number, main_id in self.systems.xray_nodes.items():
            pair = self.pairs.get(number)
            if pair is None:
                continue
            binary = self.inputs.xray[main_id]
            compact = binary.compact
            self.compact_binaries[pair.second] = binary
            self.classes[pair.second] = (
                compact.kind,
                compact.status,
                compact.reference,
            )
            self.own_names[pair.first] = None
            self.counts[f"x-ray binaries held, {compact.kind}"] += 1
            self._add_xray(number, binary, typical)
        if not self.inputs.xray:
            return
        for system, number, own, built in self._point_pairs(
            X_RAY_BINARIES, "x-ray binaries"
        ):
            binary = self.inputs.xray[system]
            if not built and not self._on_tree(number, binary):
                self.counts["x-ray binaries whose point holds another pair"] += 1
                continue
            pair = self.pairs[number]
            compact = binary.compact
            self.compact_binaries[pair.second] = binary
            self.classes[pair.second] = (
                compact.kind,
                compact.status,
                compact.reference,
            )
            if built:
                self.own_names[pair.first] = None if own == binary.name else own
                self.binary_names[number] = binary.name
            self.xray_points.add(binary.main_id)
            self.counts[f"x-ray binaries held, {compact.kind}"] += 1
            self._add_xray(number, binary, typical)

    def take_xray_inner(self) -> None:
        """Make each point of three stars whose inner pair is a resolved X-ray
        binary, by its measured period, the pair of its inner two, before any
        orbit reaches it: the inner pair then takes the orbits of every source,
        as a paper's orbit would make it."""
        if not self.inputs.xray:
            return
        for system, number, _, _ in self._point_pairs(X_RAY_BINARIES):
            inner = self.inner_periods.get(number)
            period = self.inputs.xray[system].measured_period
            if inner is not None and period is not None and same_period(period, inner):
                self._take_inner(number)
                self.counts["x-ray binaries on the inner pair of a point"] += 1

    def _on_tree(self, number: int, binary: XrayBinary) -> bool:
        """Whether the pair that another source gives the point `number` is
        the binary's, by its measured period. The binary names its two stars,
        the donor and the X-ray source, as a paper does; the donor keeps its
        name of that source."""
        period = binary.measured_period
        found = self.systems.members["period"][self.pairs[number].second].as_py()
        if period is None or found is None or not same_period(period, found):
            return False
        self.counts["x-ray binaries on the pair of another source"] += 1
        return True

    def _add_xray(self, number: int, binary: XrayBinary, typical: Typical) -> None:
        item = xray_elements(binary, len(self.compact_binaries), typical)
        if item is None:
            self.counts["x-ray binaries held with no orbit"] += 1
        elif self._of_pair(number, item):
            self._add(number, item, False)

    def match_pulsars(self) -> None:
        """The binary pulsars whose point holds their pair: the pulsar, with
        no name of its own, and its companion, of the class that ATNF gives.
        The companion's own name is its point's, unless that is a Gaia number
        or the pulsar's: the point takes the pulsar's name
        (`pulsar_points`)."""
        if not self.inputs.pulsars:
            return
        for system, number, own, built in self._point_pairs(
            (ATNF_PSRCAT,), "binary pulsars"
        ):
            if not built:
                self.counts["binary pulsars whose point holds another pair"] += 1
                continue
            pulsar = self.inputs.pulsars[system]
            pair = self.pairs[number]
            self.classes[pair.first] = (PULSAR, None, None)
            self.classes[pair.second] = (pulsar.companion, None, None)
            self.own_names[pair.first] = None
            self.own_names[pair.second] = None if own == pulsar.name else own
            self.binary_names[number] = pulsar.name
            self.pulsar_points[number] = pulsar.name
            self.counts[f"binary pulsars held, with a {pulsar.companion}"] += 1
            item = pulsar.elements
            if item is not None and self._of_pair(number, item):
                self._add(number, item, False)

    def _point_pairs(
        self, sources: tuple[str, ...], what: str | None = None
    ) -> list[tuple[str, int, str | None, bool]]:
        """The rows of `Inputs.orbits` of `sources` whose point holds a pair:
        the row's `system`, the point's node, the point's name, None for a
        Gaia number, and whether the source built that pair. Counts the rows
        on no point as `what`, when given."""
        orbits = self.inputs.orbits
        if orbits is None:
            return []
        found = []
        rows = orbits["source"].to_numpy(zero_copy_only=False)
        systems = orbits["system"].to_pylist()
        keys = self.systems.orbit_keys
        sides = self.systems.members["source"].to_pylist()
        names = dict(
            zip(
                self.systems.points["key"].to_pylist(),
                self.systems.points["name"].to_pylist(),
            )
        )
        for at in np.flatnonzero(np.isin(rows, sources)).tolist():
            number = self.point_node.get(int(keys[at])) if keys[at] else None
            if number is None:
                if what is not None:
                    where = (
                        "that the builder holds on no point"
                        if not keys[at]
                        else "whose point holds no pair"
                    )
                    self.counts[f"{what} {where}"] += 1
                continue
            own = names.get(int(keys[at]))
            if own is not None and own.startswith(GAIA_NAME):
                own = None
            built = sides[self.pairs[number].second] == rows[at]
            found.append((systems[at], number, own, built))
        return found

    # Orbits

    def orbit(self, number: int, pair: _Pair) -> dict | None:
        """The PAIR_ORBITS row of a pair, None when it cannot be drawn."""
        at = int(np.searchsorted(self.number, number))
        if not (math.isfinite(self.ra[at]) and math.isfinite(self.dec[at])):
            self.counts["pairs with orbits and no position"] += 1
            return None
        regular, xray = [], []
        for item in sorted(pair.orbits, key=_order):
            (xray if item.source in X_RAY_BINARIES else regular).append(item)
        found = self._orbit(number, pair, at, regular)
        if isinstance(found, str):
            for model in xray:
                binary = self.compact_binaries[pair.second]
                period = binary.measured_period
                same = [
                    i
                    for i in regular
                    if period and i.period and same_period(i.period, period)
                ]
                if completed := with_model(same, model, binary):
                    found = self._orbit(number, pair, at, completed)
                    if isinstance(found, dict):
                        self.counts["pairs drawn, a measured orbit on a model"] += 1
                        break
                found = self._orbit(number, pair, at, [model])
                if isinstance(found, dict):
                    break
        if isinstance(found, str):
            self.counts[f"pairs with orbits and no {found}"] += 1
            return None
        return found

    def _orbit(
        self, number: int, pair: _Pair, at: int, items: list[Elements]
    ) -> dict | str:
        """Build an orbit or return the first missing element."""
        distance = float(self.distance[at])
        chosen: dict[str, Elements] = {}

        def first(name: str, measured: bool = False) -> Elements | None:
            return next(
                (
                    i
                    for i in items
                    if getattr(i, name) is not None
                    and not (measured and name in i.assumed)
                ),
                None,
            )

        for name in ("period", "inclination", "node", "epoch"):
            if (hit := first(name)) is not None:
                chosen[name] = hit
        for name in ("eccentricity", "arg_periastron"):
            if (hit := first(name, measured=True) or first(name)) is not None:
                chosen[name] = hit
        values = {
            name: getattr(chosen[name], name) if name in chosen else None
            for name in ELEMENTS
        }
        assumed = [
            name
            for name in ASSUMABLE
            if name in chosen and name in chosen[name].assumed
        ]
        if (
            values["eccentricity"]
            and "arg_periastron" in assumed
            and chosen["arg_periastron"].source not in X_RAY_BINARIES
        ):
            # A circular orbit's argument can't orient another source's ellipse.
            values["arg_periastron"] = None
        arcsec = None
        for item in items:
            a = item.a_au
            if a is None and item.a_arcsec is not None and distance > 0:
                a, arcsec = item.a_arcsec * distance, item.a_arcsec
            if a is not None:
                values["semi_major_axis"] = a
                chosen["semi_major_axis"] = item
                break
        ratio, ratio_from, total, total_source = self._masses(pair, items)
        computed = []
        axis = chosen.get("semi_major_axis")
        if axis is not None and axis.source == ATNF_PSRCAT:
            computed.append("semi_major_axis")
        elif axis is None and total and values["period"]:
            years = values["period"] / JULIAN_YEAR
            values["semi_major_axis"] = (total * years * years) ** (1 / 3)
            computed.append("semi_major_axis")
        reason = _missing(values)
        if reason:
            return reason
        node = chosen.get("node")
        ascending = node is not None and node.node_ascending
        fixed = next((i for i in items if i.omega_fixed), None)
        own = None
        if node is not None and "arg_periastron" not in node.assumed:
            own = node.arg_periastron
        if node is not None and not ascending and fixed and own is not None:
            assert fixed.arg_periastron is not None and values["node"] is not None
            # The node's own ω goes with it: far from the fixed ω, both turn.
            if _angle(fixed.arg_periastron, own) > 90:
                values["node"] = (values["node"] + 180) % 360
                if chosen["arg_periastron"] is node:
                    values["arg_periastron"] = (own + 180) % 360
                self.counts["nodes turned by an orbit with a fixed ω"] += 1
            else:
                self.counts["nodes kept by an orbit with a fixed ω"] += 1
            ascending = True
        epoch = chosen.get("epoch")
        if epoch is None:
            values["epoch"], anomaly, phase = frame.J2000, 0.0, ASSUMED_PHASE
            assumed.append("epoch")
        else:
            anomaly, phase = epoch.mean_anomaly, epoch.phase
        if node is None:
            assumed.append("node")
        ratio_source = None if ratio_from is None else ratio_from[0]
        if any(
            ASSUMED_MASSES in item.assumed
            and (
                chosen.get("semi_major_axis") is item
                or (computed and total_source == item.source)
                or ratio_source == item.source
            )
            for item in items
        ):
            assumed.append(ASSUMED_MASSES)
        sources = {
            f"{name}_source": chosen[name].source if name in chosen else None
            for name in ELEMENTS
        }
        if computed and axis is None:
            sources["semi_major_axis_source"] = total_source
        used = {item.source: item for item in chosen.values()}
        references = [
            {"source": source, "reference": work}
            for source in DRAW_SOURCES
            if source in used
            for work in used[source].references
        ]
        self.counts[f"pairs drawn, period from {chosen['period'].source}"] += 1
        if ratio_from is not None:
            self.counts[f"pairs drawn, mass ratio from {' '.join(ratio_from)}"] += 1
            if ratio_from == (MSC, MASSES):
                self.counts[f"pairs drawn, MSC mass codes {pair.msc_codes}"] += 1
        start = self._member_rows(number).start
        return {
            "number": number,
            "first": pair.first - start,
            "second": pair.second - start,
            "ra": float(self.ra[at]),
            "dec": float(self.dec[at]),
            **values,
            "semi_major_axis_arcsec": arcsec,
            "node_ascending": ascending,
            "mean_anomaly": anomaly,
            "phase": phase,
            "barycentre": ratio,
            "mass_ratio_source": ratio_source,
            **sources,
            "assumed": sorted(assumed),
            "computed": computed,
            "references": references,
        }

    def _two_masses(
        self, pair: _Pair, items: list[Elements], source: str
    ) -> tuple[float, float] | None:
        """The masses of the pair's two stars that `source` gives, first
        member first."""
        found: tuple | None = None
        if source in (GAIA_ORBITS, ATNF_PSRCAT):
            hit = next(
                (i for i in items if i.source == source and i.mass1 and i.mass2),
                None,
            )
            found = None if hit is None else (hit.mass1, hit.mass2)
        elif source == MSC:
            found = pair.msc_masses
        elif source in pair.stars:
            found = tuple(star.get("mass") for star in pair.stars[source])
        if found is None:
            return None
        m1, m2 = found
        return (m1, m2) if m1 and m2 and m1 > 0 and m2 > 0 else None

    def _masses(
        self, pair: _Pair, items: list[Elements]
    ) -> tuple[float | None, tuple[str, str] | None, float | None, str | None]:
        """The barycentre's share of the separation and what gave it (an
        item of MASS_RATIO_SOURCES), and the total mass with its source. An
        X-ray model alone gives both. With other orbits, it gives what they
        lack."""
        model = modelled = None
        if items and items[-1].source in X_RAY_BINARIES:
            model = items[-1]
            assert model.mass1 is not None and model.mass2 is not None
            modelled = model.mass1 + model.mass2
            if len(items) == 1:
                share = model.mass2 / modelled
                return share, (model.source, MASSES), modelled, model.source
        ratio = ratio_from = None
        for name, kind in MASS_RATIO_SOURCES:
            if kind == VELOCITIES:
                k = next(
                    ((i.k1, i.k2) for i in items if i.source == name and i.k1 and i.k2),
                    None,
                )
                share = None if k is None else k[0] / (k[0] + k[1])
            else:
                masses = self._two_masses(pair, items, name)
                share = None if masses is None else masses[1] / sum(masses)
            if share is not None:
                ratio, ratio_from = share, (name, kind)
                break
        total = total_source = None
        for name in TOTAL_MASS_SOURCES:
            if (masses := self._two_masses(pair, items, name)) is not None:
                total, total_source = sum(masses), name
                break
        if model is not None and modelled is not None:
            if ratio is None and model.mass2 is not None:
                ratio, ratio_from = model.mass2 / modelled, (model.source, MASSES)
            if total is None:
                total, total_source = modelled, model.source
        return ratio, ratio_from, total, total_source

    # Held stars

    def _member(self, row: int, gaia: dict[int, float]) -> host_stars.Member:
        """A member as `host_stars` compares it, by its values before any
        planet catalogue's. A WDS type is one type for a pair, often of their
        combined light, and an MSC mass from V can come from a magnitude in
        another band: neither is a check."""
        entry = self.systems.members.slice(row, 1).to_pylist()[0]
        values = self._values(row, entry, gaia, hosts=False)
        mass = values["mass"]
        if values["mass_source"] == MSC and entry["mass_method"] == MSC_V_MASS:
            mass = None
        spectral_type = values["spectral_type"]
        if values["spectral_type_source"] == WDS:
            spectral_type = None
        return host_stars.Member(
            row=row,
            named=entry["kind"] == ENTRY and _named(entry, values),
            letter=values["letter"],
            g_mag=entry["g_mag"],
            own_v_mag=entry["own_v_mag"],
            v_mag=entry["v_mag"],
            mass=mass,
            teff=values["teff"],
            spectral_type=spectral_type,
            ids=_ids_of(entry["ids"]),
        )

    def _compared(self, number: int, gaia: dict[int, float]) -> list[host_stars.Member]:
        """The members of node `number` as `host_stars` compares them."""
        if number not in self.compared:
            self.compared[number] = [
                self._member(r, gaia) for r in self._member_rows(number)
            ]
        return self.compared[number]

    def _member_rows(self, number: int) -> range:
        """The member rows of node `number`."""
        start = int(np.searchsorted(self.member_node, number))
        return range(start, int(np.searchsorted(self.member_node, number, "right")))

    def _keys_of(
        self, ids: Iterable[frozenset[tuple[str, str, str]]]
    ) -> dict[tuple[str, str, str], int]:
        """The key of each (catalogue, release, id), 0 where none."""
        texts: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
        for group in ids:
            for catalogue, release, text in group:
                texts[(catalogue, release)].add(text)
        found = {}
        for (catalogue, release), group in sorted(texts.items()):
            ordered = sorted(group)
            keys = self.resolver.keys(
                catalogue, release, pa.array(ordered, pa.string())
            )
            for text, key in zip(ordered, keys.tolist(), strict=True):
                found[(catalogue, release, text)] = key
        return found

    def choose_hosts(self) -> None:
        """The member that each planet orbits, for a planet whose host is a
        point that holds several stars, and the values that it takes. Two
        catalogue stars that pick one member both stay on their point."""
        planets = self.inputs.planets
        if planets is None:
            return
        gaia = self._gaia_masses()
        chosen: list[tuple[int, dict, str, int, tuple, host_stars.Choice]] = []
        columns = ["host", "designation", "binary_type", *HOST_COLUMNS]
        rows = planets.select(columns).to_pylist()
        key_of = self._keys_of(_host_ids(p) for p in rows if p["host"] in self.node_of)
        for record, planet in enumerate(rows):
            number = self.node_of.get(planet["host"])
            if number is None:
                continue
            name = planet["designation"]
            names = [name or "", *(planet["host_names"] or [])]
            planet_text = f"{name} (point {planet['host']})"
            if planet["binary_type"] == P_TYPE or any(map(PAIR_NAME.search, names)):
                why = "P-type" if planet["binary_type"] == P_TYPE else "named so"
                self.counts["planets around both stars of their point"] += 1
                self.host_lines.append(f"{planet_text}: stays on its pair, {why}")
                continue
            host = host_of(planet, key_of)
            ids = _host_ids(planet)
            star = (ids, frozenset(planet["host_names"] or []))
            choice = host_stars.choose(host, self._compared(number, gaia))
            if host.ids != ids:
                self.counts["planets whose host has an id of its point"] += 1
                own = ", ".join(f"{c} {i}" for c, _, i in sorted(ids - host.ids))
                if choice.row is None:
                    choice = replace(choice, reason=f"{choice.reason}; point has {own}")
            chosen.append((record, planet, planet_text, number, star, choice))
        stars: defaultdict[int, set[tuple]] = defaultdict(set)
        for *_, star, choice in chosen:
            if choice.row is not None:
                stars[choice.row].add(star)
        for record, planet, planet_text, number, _, choice in chosen:
            if choice.row is not None and len(stars[choice.row]) > 1:
                choice = host_stars.Choice(
                    None,
                    choice.evidence.split(":")[0],
                    f"{len(stars[choice.row])} catalogue stars pick its member",
                )
            if choice.row is None:
                self.counts[f"planets kept on their point: {choice.evidence}"] += 1
                self.host_lines.append(
                    f"{planet_text}: stays on its point"
                    f" ({choice.evidence}: {choice.reason})"
                )
                continue
            self.planet_hosts[record] = choice.row
            self.host_values[choice.row] = [
                (values["source"], values) for values in planet["host_values"] or []
            ]
            kind = choice.evidence.split(":")[0]
            self.counts[f"planets moved to a star of their point, by {kind}"] += 1
            member = next(
                m for m in self._compared(number, gaia) if m.row == choice.row
            )
            label = member.letter or self.systems.members["label"][choice.row].as_py()
            self.host_lines.append(
                f"{planet_text}: moves to its star {label} ({choice.evidence})"
            )

    def match_records(self) -> None:
        """The entry that a planet record is, when its star is no point of
        its own: none of the record's star ids reaches another point, and one
        member of its host's point carries one of them and no id of the
        host. With no member that carries one, an imaged record is the one
        entry of its host's point or of a node that its host leads whose
        separation agrees with its own (`_at_separation`), unless another
        record matches that entry too. Such a record and its entry are one
        object, drawn once (`held`)."""
        planets = self.inputs.planets
        if planets is None:
            return
        led = self._led_nodes()
        # Only these hosts have entries to match.
        searched = self.node_of.keys() | led.keys()
        columns = ["host", "host_ids", "class", "mass", "discovery_method"]
        columns += ["star_ids", "semi_major_axis"]
        rows = planets.select(columns).to_pylist()
        star_ids = [_ids_of(row["star_ids"]) for row in rows]
        key_of = self._keys_of(
            ids for ids, row in zip(star_ids, rows) if row["host"] in searched
        )
        by_separation: defaultdict[int, list[int]] = defaultdict(list)
        for record, (row, ids) in enumerate(zip(rows, star_ids)):
            host = row["host"]
            if host not in searched or {key_of[i] for i in ids} - {0, host}:
                continue
            host_ids = _ids_of(row["host_ids"])
            number = self.node_of.get(host)
            found = [] if number is None else self._carried(number, ids, host_ids)
            if len(found) > 1:
                self.counts["planet records that several entries carry"] += 1
            elif found:
                self._match(found[0], record, row)
            elif row["discovery_method"] in SEEN_BY:
                numbers = [number] if number is not None else []
                numbers += [n for n in led.get(host, []) if n != number]
                found = self._at_separation(numbers, row["semi_major_axis"], host_ids)
                if len(found) > 1:
                    self.counts[
                        "planet records that several entries match by separation"
                    ] += 1
                elif found:
                    by_separation[found[0]].append(record)
        for entry, records in by_separation.items():
            if len(records) > 1 or entry in self.record_entries:
                self.counts["planet records whose entry another record matches"] += len(
                    records
                )
                continue
            self.counts["planet records that match an entry by separation"] += 1
            self._match(entry, records[0], rows[records[0]])

    def _match(self, entry: int, record: int, row: dict) -> None:
        as_star = drawn_as_star(row["class"], row["mass"], row["discovery_method"])
        self.record_entries.setdefault(entry, []).append((record, as_star))

    def _led_nodes(self) -> dict[int, list[int]]:
        """The nodes whose first member is each point, or the node of a point
        that holds several stars, by the point's key."""
        members = self.systems.members
        kinds = members["kind"].to_numpy(zero_copy_only=False)
        keys = members["key"].fill_null(0).to_numpy()
        inner = members["member"].fill_null(0).to_numpy()
        point_of = {number: key for key, number in self.node_of.items()}
        first = np.ones(self.member_node.size, bool)
        first[1:] = self.member_node[1:] != self.member_node[:-1]
        led: defaultdict[int, list[int]] = defaultdict(list)
        for row in np.flatnonzero(first).tolist():
            if kinds[row] == STAR:
                key = int(keys[row])
            elif kinds[row] == SYSTEM:
                key = point_of.get(int(inner[row]), 0)
            else:
                continue
            if key:
                led[key].append(int(self.member_node[row]))
        return dict(led)

    def _members(self, number: int) -> tuple[range, pa.Table]:
        """The member rows of node `number`, and those members."""
        rows = self._member_rows(number)
        return rows, self.systems.members.slice(rows.start, len(rows))

    def _carried(
        self,
        number: int,
        ids: frozenset[tuple[str, str, str]],
        host_ids: frozenset[tuple[str, str, str]],
    ) -> list[int]:
        """The entries of a node that carry one of `ids` and none of
        `host_ids`."""
        rows, part = self._members(number)
        return [
            row
            for row, kind, member_ids in zip(
                rows, part["kind"].to_pylist(), part["ids"].to_pylist()
            )
            if kind == ENTRY
            and ids & (mine := _ids_of(member_ids))
            and not host_ids & mine
        ]

    def _at_separation(
        self,
        numbers: list[int],
        axis: float | None,
        host_ids: frozenset[tuple[str, str, str]],
    ) -> list[int]:
        """The entries of these nodes whose separation agrees with the
        semi-major axis `axis` in au over the node's distance. An entry with
        an id of the host, an entry that planets orbit or one of a star's
        spectral type is a star."""
        found: list[int] = []
        if not axis:
            return found
        hosts = set(self.planet_hosts.values())
        for number in numbers:
            distance = self.distance[np.searchsorted(self.number, number)]
            if not distance > 0:
                continue
            rows, part = self._members(number)
            for row, kind, separation, spectral_type, member_ids in zip(
                rows,
                part["kind"].to_pylist(),
                part["separation"].to_pylist(),
                part["spectral_type"].to_pylist(),
                part["ids"].to_pylist(),
            ):
                ratio = (separation or 0.0) * distance / axis
                if (
                    kind == ENTRY
                    and 1 / SEPARATION_RATIO <= ratio <= SEPARATION_RATIO
                    and row not in hosts
                    and not STELLAR_TYPE.match(spectral_type or "")
                    and not host_ids & _ids_of(member_ids)
                ):
                    found.append(row)
        return found

    def _planet_entries(self) -> set[int]:
        """The entries that a planet record is, drawn as a planet: no record
        is drawn as the star and no planet orbits it."""
        hosts = set(self.planet_hosts.values())
        return {
            row
            for row, records in self.record_entries.items()
            if not any(as_star for _, as_star in records) and row not in hosts
        }

    def without_planet_pairs(self, orbits: pa.Table) -> pa.Table:
        """`orbits` without the pairs of an entry that a planet record is,
        drawn as a planet: the planet's own orbit draws it."""
        entries = self._planet_entries()
        off = [
            number
            for number in orbits["number"].to_pylist()
            if {self.pairs[number].first, self.pairs[number].second} & entries
        ]
        self.counts["pairs not drawn: a member is a planet record"] += len(off)
        return orbits.filter(
            pc.invert(pc.is_in(orbits["number"], pa.array(off, pa.int64())))
        )

    def held(self, drawn: Iterable[int] = ()) -> pa.Table:
        """The held stars: the entries of the pairs with these node numbers,
        which are drawn, the entries that a source names and that we know
        more of, and the entries that planets orbit (`choose_hosts`). The
        first member of a point is `dominant` when it dominates the point's
        light, by the values that `choose_hosts` compares.

        An entry that a planet record is (`match_records`) is that record's
        held star when the record is drawn as its star (`drawn_as_star`), or
        when planets orbit it: the trees need the star. Else the record is
        drawn as a planet, the entry stays an entry and its pair is not drawn
        (`without_planet_pairs`)."""
        in_drawn = {
            row
            for number in drawn
            for row in (self.pairs[number].first, self.pairs[number].second)
        }
        # The members of an X-ray binary or a binary pulsar hold its classes.
        in_drawn |= set(self.classes) | set(self.own_names)
        members = self.systems.members
        kinds = members["kind"].to_numpy(zero_copy_only=False)
        rows = np.flatnonzero(kinds == ENTRY)
        part = members.take(pa.array(rows)).select(
            [
                "node",
                "letter",
                "label",
                "source",
                "mass",
                "spectral_type",
                "known",
                "v_mag",
                "g_mag",
            ]
        )
        gaia = self._gaia_masses()
        black_holes = self._black_holes()
        # A dark companion adds no light to its point, nor ranks first.
        dark = (
            set(black_holes)
            | self._compact_rows()
            | {
                pair.second
                for number, pair in self.pairs.items()
                if pair.dark and number not in self.outer
            }
        )
        hosts = set(self.planet_hosts.values())
        planet_entries = self._planet_entries()
        out: dict[str, list] = defaultdict(list)
        # The letters of the entries with no ID, which a page lists too.
        lines: dict[int, str | None] = {}
        for row, entry in zip(rows.tolist(), part.to_pylist()):
            values = self._values(row, entry, gaia)
            named = _named(entry, values)
            known = any(values[name] is not None for name in STAR_VALUES)
            if not named and row not in in_drawn:
                self.counts["entries that no source names, in no drawn pair"] += 1
                if known:
                    self.counts[
                        "entries that no source names, in no drawn pair, with values"
                    ] += 1
                continue
            records = self.record_entries.get(row, [])
            if row in planet_entries:
                self.counts["entries that a planet record is, drawn as the planet"] += 1
                continue
            own = self.own_names[row] if row in self.own_names else _own_name(entry)
            if row in hosts and not (known or own):
                self.counts["held stars that are only a letter, kept for planets"] += 1
            elif records and not (known or own):
                self.counts[
                    "held stars that are only a letter, kept for a planet record"
                ] += 1
            elif row not in in_drawn and not (known or own):
                self.counts[
                    f"entries that are only a letter, of {entry['source']}"
                ] += 1
                lines[row] = values["letter"]
                continue
            tag = _tag(entry, values["letter"])
            if tag is None:
                self.counts["held stars that nothing of their own names"] += 1
            out["member"].append(row)
            out["number"].append(entry["node"])
            out["tag"].append(tag)
            out["pair_letter"].append(False)
            out["own_name"].append(own)
            kind, basis, paper = self._class(row, black_holes)
            out["class"].append(kind)
            values["class_basis"] = basis
            binary = self.compact_binaries.get(row)
            ranged = (
                binary is not None
                and binary.mass_from_range
                and values["mass_source"] == entry["source"]
            )
            values["assumed"] = ["mass"] if ranged else []
            # The middle of a range cites the paper of the range.
            range_paper = binary.facts.get("compact_mass_reference") if ranged else None
            for work in (paper, range_paper):
                cited = {"source": LITERATURE, "reference": work}
                if work and cited not in values["references"]:
                    values["references"].append(cited)
            if basis is not None:
                self.counts[f"black holes, {basis}"] += 1
            for name, value in values.items():
                out[name].append(value)
            own_values = values
            if row in self.host_values:
                own_values = self._values(row, entry, gaia, hosts=False)
            out["own_mass"].append(own_values["mass"])
            number = entry["node"]
            dominant = (
                number in self.points
                and row == self._member_rows(number).start
                and host_stars.dominates(
                    [m for m in self._compared(number, gaia) if m.row not in dark]
                )[0]
            )
            out["dominant"].append(dominant)
            out["dark"].append(row in dark)
            self.counts["held stars that dominate their point's light"] += dominant
            for record, _ in records:
                self.record_stars[record] = row
                self.counts["planet records drawn as their held star"] += 1
            self.counts[f"held stars of {entry['source'] or 'no source'} entries"] += 1
            self.counts[
                "held stars that a source names"
                if named
                else "held stars that no source names, of drawn pairs"
            ] += 1
            if row in in_drawn:
                self.counts["held stars of drawn pairs"] += 1
            for source in {values[f"{n}_source"] for n in STAR_VALUES} - {
                None,
                entry["source"],
            }:
                self.counts[f"held stars with values from {source}"] += 1
        self.repeated = self._repeated_letters(
            lines | dict(zip(out["member"], out["letter"]))
        )
        for i, row in enumerate(out["member"]):
            if row in self.repeated:
                out["letter"][i] = None
        self._pair_letters(out, dark)
        return pa.table(
            {name: out[name] for name in HELD_STARS.names}, schema=HELD_STARS
        )

    def _repeated_letters(self, letters: dict[int, str | None]) -> set[int]:
        """The member rows whose letter another member of their system keeps
        (`_letter_order`). `letters` gives those of the entries."""
        members = self.systems.members
        kinds = members["kind"].to_numpy(zero_copy_only=False)
        lettered = members["letter"].is_valid().to_numpy(zero_copy_only=False)
        rows = np.flatnonzero(lettered & (kinds != ENTRY))
        part = members.take(pa.array(rows)).select(["letter", "label", "source"])
        letters |= zip(rows.tolist(), map(_source_letter, part.to_pylist()))
        given = {row: text for row, text in letters.items() if text}
        rows = np.array(list(given), np.int64)
        part = members.take(pa.array(rows)).select(["node", "kind", "source"])
        holders: defaultdict[tuple[int, str], list] = defaultdict(list)
        for row, entry in zip(rows.tolist(), part.to_pylist()):
            root = self.root[np.searchsorted(self.number, entry["node"])]
            holders[int(root), given[row]].append(
                (_letter_order(entry, row), row, entry["kind"])
            )
        repeated: set[int] = set()
        for found in holders.values():
            for _, row, kind in sorted(found)[1:]:
                repeated.add(row)
                self.counts[f"letters given up by {kind} members"] += 1
        logger.info("systems: %d members give up a letter", len(repeated))
        return repeated

    def _compact_rows(self) -> set[int]:
        """The member rows of the compact objects of X-ray binaries and of
        pulsars: their point's light is the other star's."""
        found = {
            row
            for row, binary in self.compact_binaries.items()
            if binary.compact.kind != XRAY_STAR
        }
        return found | {
            row for row, (kind, _, _) in self.classes.items() if kind == PULSAR
        }

    def _pair_letters(self, out: dict[str, list], dark: set[int]) -> None:
        """A or B for each held star of a pair with no letter: the other
        letter when the other member has A or B, else A for the heavier star
        by the masses of the stars' own sources, else for the first member.
        A pair with a `dark` member row, its second, gives A to its star, as
        the papers do. The members of an X-ray binary have none: a page names
        them by the binary and their kind."""
        at = {row: i for i, row in enumerate(out["member"])}
        given = list(out["letter"])
        members = self.systems.members
        for i, (row, number) in enumerate(zip(out["member"], out["number"])):
            pair = self.pairs.get(number)
            if (
                given[i] is not None
                or pair is None
                or row not in (pair.first, pair.second)
                or row in self.classes
                or row in self.own_names
            ):
                continue
            other = pair.second if row == pair.first else pair.first
            if other in at:
                theirs, their_mass = given[at[other]], out["own_mass"][at[other]]
            else:
                entry = members.slice(other, 1).to_pylist()[0]
                their_mass = entry["mass"]
                theirs = None if other in self.repeated else _source_letter(entry)
            mine = out["own_mass"][i]
            if theirs in PAIR_LETTERS:
                letter = PAIR_LETTERS[1 - PAIR_LETTERS.index(theirs)]
            elif (
                pair.second in dark or None in (mine, their_mass) or mine == their_mass
            ):
                letter = PAIR_LETTERS[0 if row == pair.first else 1]
            else:
                letter = PAIR_LETTERS[0 if mine > their_mass else 1]
            out["letter"][i] = letter
            out["pair_letter"][i] = True
            self.counts["held stars with a letter of their pair"] += 1

    def _class(
        self, row: int, black_holes: dict[int, tuple[str, str | None]]
    ) -> tuple[str, str | None, str | None]:
        """The Metadata class of a held star, the basis of a black hole's,
        and the paper that confirms it: a dark companion's (`_black_holes`),
        else that of a member of an X-ray binary or a binary pulsar
        (`classes`), else STAR_CLASS."""
        if row in black_holes:
            return (BLACK_HOLE, *black_holes[row])
        return self.classes.get(row, (STAR_CLASS, None, None))

    def _black_holes(self) -> dict[int, tuple[str, str | None]]:
        """The basis of each black hole, the second member of a pair, by
        member row, with the paper that confirms it. A paper that gives both
        masses decides, also when the Gaia flux ratio fails the darkness test
        (Gaia BH2 passes it only narrowly). Else the Gaia masses of a dark
        companion (`dark`) do."""
        found: dict[int, tuple[str, str | None]] = {}
        for number, pair in self.pairs.items():
            if number in self.outer:
                continue
            star, companion = pair.stars.get(LITERATURE, ({}, {}))
            if star.get("mass") and companion.get("mass"):
                upper = star["mass"] + (star["mass_error_upper"] or 0.0)
                lower = companion["mass"] - (companion["mass_error_lower"] or 0.0)
                if is_black_hole(upper, lower):
                    found[pair.second] = (CONFIRMED, pair.reference)
            elif pair.gaia_black_hole:
                found[pair.second] = (CANDIDATE, None)
        return found

    def _gaia_masses(self) -> dict[int, float]:
        """The Gaia DR3 mass of each member of a pair with a Gaia orbit."""
        found: dict[int, float] = {}
        for number, pair in self.pairs.items():
            hit = next((i for i in pair.orbits if i.source == GAIA_ORBITS), None)
            if hit is None or number in self.outer:
                continue
            for row, mass in ((pair.first, hit.mass1), (pair.second, hit.mass2)):
                if mass is not None:
                    found[row] = mass
        return found

    def _values(
        self, row: int, entry: dict, gaia: dict[int, float], hosts: bool = True
    ) -> dict:
        """The SYSTEM_STAR values of an entry, and its letter, with the values
        of its planets' host unless `hosts` is false. The letter reads the
        sources of the star only, so that host does not change what names
        it."""
        pair = self.pairs.get(entry["node"])
        sources: list[tuple[str, dict]] = []
        stars: dict[str, tuple[dict, dict]] = {}
        side = 0
        if (
            pair is not None
            and entry["node"] not in self.outer
            and row in (pair.first, pair.second)
        ):
            stars, side = pair.stars, int(row != pair.first)
        if LITERATURE in stars:
            sources.append((LITERATURE, stars[LITERATURE][side]))
        if OEC in stars:
            sources.append((OEC, stars[OEC][side]))
        own = self.oec_stars.get(self.oec_of.get(row, ""))
        if own is not None and OEC not in stars:
            sources.append((OEC, own))
        tree = {"mass": entry["mass"], "spectral_type": entry["spectral_type"]}
        sources.append((entry["source"], tree))
        if row in gaia and entry["source"] != GAIA_ORBITS:
            sources.append((GAIA_ORBITS, {"mass": gaia[row]}))
        paper = int(LITERATURE in stars)
        planets = self.host_values.get(row, []) if hosts else []
        given = [*sources[:paper], *planets, *sources[paper:]]
        values: dict = {}
        for name in STAR_VALUES:
            hit = next(
                ((v[name], s) for s, v in given if v.get(name) is not None), None
            )
            values[name], values[f"{name}_source"] = hit or (None, None)
        if values["teff_source"] == LITERATURE:
            # Between a paper and its planets' catalogues, the Teff of the
            # smallest error.
            paper = _teff_error(stars[LITERATURE][side])
            hosted = min(
                (
                    (error, s, v["teff"])
                    for s, v in planets
                    if v.get("teff") is not None
                    and (error := _teff_error(v)) is not None
                ),
                default=None,
                key=lambda hit: hit[0],
            )
            if hosted is not None and (paper is None or hosted[0] < paper):
                _, values["teff_source"], values["teff"] = hosted
        by, sized = next(
            (
                (s, v)
                for s, v in given
                if s != LITERATURE and v.get("radius") is not None
            ),
            (None, {}),
        )
        values["host_radius"] = sized.get("radius")
        values["host_radius_error"] = sized.get("radius_error")
        values["host_radius_source"] = by
        works = []
        if pair is not None:
            paper = dict(given).get(LITERATURE, {})
            works = [
                paper["spectral_type_reference"]
                if name == "spectral_type"
                else pair.reference
                for name in STAR_VALUES
                if values[f"{name}_source"] == LITERATURE
            ]
        values["references"] = [
            {"source": LITERATURE, "reference": work}
            for work in dict.fromkeys(works)
            if work
        ]
        values["letter"] = _source_letter(entry, [v.get("label") for _, v in sources])
        values["v_mag"], values["g_mag"] = entry["v_mag"], entry["g_mag"]
        return values


def draw(systems: Systems, inputs: Inputs, resolver: Resolver) -> Drawn:
    """The held stars and the orbits of the pairs of `systems`, and the held
    star of each planet of a point that holds several stars. The repeated
    letters leave `systems.members`, after the orbits have used them.
    `inputs.planets` has the hosts as keys of `systems`."""
    drawer = Drawer(systems, inputs, resolver)
    drawer.counts["pairs"] = len(drawer.pairs)
    drawer.take_xray_inner()
    drawer.match_catalogues()
    drawer.match_msc_masses()
    drawer.match_gaia()
    drawer.match_xray()
    drawer.match_pulsars()
    drawer.choose_hosts()
    drawer.match_records()
    rows = []
    for number, pair in sorted(drawer.pairs.items()):
        if pair.orbits:
            drawer.counts["pairs with orbits"] += 1
            if (found := drawer.orbit(number, pair)) is not None:
                rows.append(found)
    orbits = drawer.without_planet_pairs(pa.Table.from_pylist(rows, schema=PAIR_ORBITS))
    held = drawer.held(orbits["number"].to_pylist())
    systems.members = without_letters(systems.members, drawer.repeated)
    counts = drawer.counts
    centred = orbits["barycentre"].is_valid().to_numpy(zero_copy_only=False)
    counts["pairs drawn about their barycentre"] = int(centred.sum())
    counts["pairs drawn about their primary"] = int((~centred).sum())
    counts["pairs drawn with an assumed node"] = sum(
        "node" in assumed for assumed in orbits["assumed"].to_pylist()
    )
    logger.info(
        "systems: %d held stars, %d pairs drawn", held.num_rows, orbits.num_rows
    )
    return Drawn(
        held,
        orbits,
        counts,
        drawer.planet_hosts,
        drawer.host_lines,
        drawer.record_stars,
        drawer.binary_names,
        frozenset(drawer.xray_points),
        drawer.pulsar_points,
    )


def _level_of(lone: str | None, side: str) -> bool:
    """Whether a member of side `lone` is at the level of the point whose
    other two members are of `side`: no side, or one that holds `side`, as A
    holds Aab and AB holds A."""
    if lone is None:
        return True
    return lone != side and (
        side.startswith(lone) or (lone.isupper() and side[0] in lone)
    )


def assumed_node(root: int) -> float:
    """The node of a pair that has none: the planets' assumed node of its
    system, so a circumbinary planet and its pair share it."""
    return default_node(root)


def scene(row: dict, node: float) -> dict:
    """The SYSTEM_ORBIT value of a PAIR_ORBITS row, with its node."""
    direction = frame.direction(row["ra"], row["dec"])
    i, om, w = frame.ecliptic_angles(
        direction, row["inclination"], node, row["arg_periastron"]
    )
    n = 360.0 / row["period"]
    ratio = row["barycentre"]
    return {
        "first": row["first"],
        "second": row["second"],
        "a": row["semi_major_axis"],
        "e": row["eccentricity"],
        "i": i,
        "om": om,
        "w": w,
        "ma": row["mean_anomaly"],
        "n": n,
        "epoch": row["epoch"],
        "phase": row["phase"],
        **{
            name: row[name]
            for name in (
                "period",
                "semi_major_axis",
                "semi_major_axis_arcsec",
                "eccentricity",
                "inclination",
                "node_ascending",
                "arg_periastron",
                "mass_ratio_source",
                *(f"{name}_source" for name in ELEMENTS),
                "assumed",
                "computed",
                "references",
            )
        },
        "node": node,
        "periastron_time": row["epoch"] - row["mean_anomaly"] / n,
        "barycentre": 0.0 if ratio is None else ratio,
        "centre": PRIMARY if ratio is None else BARYCENTRE,
    }
