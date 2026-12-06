"""The catalogues of clusters of galaxies, one ID per cluster.

The catalogues, in pass order:
- Abell, Corwin & Olowin 1989 (ACO): tables 3 to 5, the 4,076 rich clusters
  and the 1,174 supplementary southern ones, with Struble & Rood's
  redshifts. Table 6 repeats 274 clusters of table 3 from the southern
  plates and adds no redshift, so it is not read.
- The clusters of Andernach's redshift compilation that Chow-Martínez et al.
  2014 list as the input of MSCC and SSCC (`cat.dat`): each line-of-sight
  component of an Abell cluster below z = 0.15, at the Abell cluster's
  centre. The component with the most spectroscopic members is Abell's
  cluster. An estimated redshift (flag e) does not count.
- MCXC-II (Sadibekova et al. 2024): X-ray centre, M500, R500, other names.
- PSZ2 (Planck Collaboration 2016): SZ mass and the counterpart of the
  redshift.
- eRASS1 (Bulbul et al. 2024): X-ray centre, M500, R500, the names of
  counterparts. The authors give each cluster the probability that it is a
  contaminant. A row with Pcont of MAX_PCONT or more does not count: the rest
  is 95% pure (their Table 1).

`GalaxyClusters` matches the rows of all catalogues before the first batch
(`cluster_match`), then gives each cluster the group of galaxies inside it:
a group of the Tully catalogues first, else a Tempel 2017 group of its own
of CLUSTER_MIN_MEMBERS or more galaxies. Every other group, of the Tully
catalogues or a Tempel group of its own, whose centre is inside a cluster
that mints at its redshift is a member of that cluster: Tempel can split one
cluster into groups that a Tully group does not hold. The cluster reaches
its R500, else its group's radius, else DEFAULT_R500. One ID holds one id of
a catalogue, so such a group keeps its own ID.
A matched row claims the key of its group, staged where the group stages,
else the id of its cluster's first row, staged at that row. A cluster mints
when it is a group or a row of it has a redshift that counts. The rows of a
cluster that does not mint are left out. Each row's frame is heliocentric.
A redshift that does not count only matches: the row gives no `z`.

A row links its SIMBAD object within LINK_RADIUS or its R500. It links only
the oid: SIMBAD's PGC numbers are the keys of galaxies. A row whose object
another cluster that mints also links takes no link and no SIMBAD name.

Licences: none stated. Abell is open (made in the United States). PSZ2 and
eRASS1 ask only for credit, so they are open. MCXC-II is under the EU
database right. MSCC is open (made in Mexico).
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.cluster_match import (
    CrossId,
    GalaxyClusterMatcher,
    Matched,
    Rows,
    cluster_name,
    radius,
)
from space_map_data.extrasolar.galaxies.idents import (
    GROUP_FAMILIES,
    SIMBAD_OID,
    Idents,
    Linked,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.groups import (
    GROUP_KEY,
    GroupCatalogue,
    Membership,
)
from space_map_data.extrasolar.galaxies.sources.tempel import (
    CLUSTER_MIN_MEMBERS,
    TEMPEL_KEY,
    TempelGroups,
)
from space_map_data.extrasolar.galaxies.tree import (
    HELIOCENTRIC,
    PARENTS,
    Parents,
    parent_links,
)
from space_map_data.extrasolar.match import GROUP_KIND
from space_map_data.extrasolar.tables import (
    ABELL,
    CROSS_ID,
    ERASS1,
    GALAXY_GROUP_TABLE,
    MCXC_II,
    MSCC_CLUSTERS,
    PSZ2,
)
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies"
CLUSTER_CLASS = "galaxy cluster"
M500 = "m500"
PC_PER_MPC = 1e6
# The probability of a contaminant at which an eRASS1 row stops counting.
MAX_PCONT = 0.5
# Solar masses per Mpc³ of the critical density at H = 100 km/s/Mpc.
CRITICAL_DENSITY_100 = 2.775e11


def group_source(name: str, catalogue: str, release: str) -> Source:
    """A source whose rows are groups, clusters or superclusters of galaxies."""
    return Source(
        name=name,
        catalogue=catalogue,
        release=release,
        home=GALAXY_GROUP_TABLE,
        kind=GROUP_KIND,
    )


ABELL_SOURCE = group_source(ABELL, "aco", "1989")
MSCC_CLUSTERS_SOURCE = group_source(MSCC_CLUSTERS, "mscc-cluster", "2014")
MCXC_SOURCE = group_source(MCXC_II, "mcxc", "ii")
PSZ2_SOURCE = group_source(PSZ2, "psz2", "2016")
ERASS1_SOURCE = group_source(ERASS1, "erass1", "dr1")


class Staged(NamedTuple):
    """A catalogue's rows: the pass rows with their names (`rows.staged`),
    the matcher's view, and whether each row mints its cluster alone."""

    rows: pa.Table
    matcher: Rows
    mints: np.ndarray


def _nan(values: np.ndarray, missing: float) -> np.ndarray:
    """NaN for the catalogue's value of a missing number."""
    return np.where(values == missing, np.nan, values)


def r500_of_mass(m500: np.ndarray, z: np.ndarray) -> np.ndarray:
    """R500 in Mpc of M500 in solar masses at the redshift z."""
    density = CRITICAL_DENSITY_100 * (cosmology.hubble(z) / 100) ** 2
    return np.cbrt(3 * np.asarray(m500, float) / (4 * np.pi * 500 * density))


def _stage(
    source: Source,
    columns: dict[str, Sequence | np.ndarray],
    names: list[list[str]],
    own_names: list[str],
    matcher: Rows,
    mints: np.ndarray,
) -> Staged:
    n = len(names)
    # SIMBAD and the matcher read the names in the form that they share.
    names = [list(dict.fromkeys(map(cluster_name, given))) for given in names]
    matcher = matcher._replace(names=names)
    cmb = cosmology.cmb_redshift(matcher.z, matcher.ra, matcher.dec)
    columns = {
        "mint": np.ones(n, bool),
        "match_ra": matcher.ra,
        "match_dec": matcher.dec,
        # arcsec. The extent within which a row links its SIMBAD object.
        "match_size": radius(matcher.r500, cmb) * 3600,
        "class": [CLUSTER_CLASS] * n,
        "z": matcher.z,
        "z_error": matcher.z_error,
        **columns,
    }
    columns["z_frame"] = [None if np.isnan(z) else HELIOCENTRIC for z in columns["z"]]
    held = set(rows.schema(source).names)
    table = rows.staged(
        source, {k: v for k, v in columns.items() if k in held}, names, own_names
    )
    return Staged(table, matcher, np.asarray(mints, bool))


def _rows(
    ids: list[str],
    names: list[list[str]],
    ra: np.ndarray,
    dec: np.ndarray,
    z: np.ndarray,
    z_error: np.ndarray | None = None,
    r500: np.ndarray | None = None,
    claims: list | None = None,
) -> Rows:
    n = len(ids)
    nothing = np.full(n, np.nan)
    return Rows(
        ids,
        names,
        np.zeros(n, np.int64),
        claims or [None] * n,
        np.asarray(ra, float),
        np.asarray(dec, float),
        np.asarray(z, float),
        nothing if z_error is None else np.asarray(z_error, float),
        nothing if r500 is None else np.asarray(r500, float),
    )


def _sexagesimal(
    hours: np.ndarray, minutes: np.ndarray, sign: list[str], deg: np.ndarray, arcmin
) -> tuple[np.ndarray, np.ndarray]:
    """ra and dec in deg of h, min and ±deg, arcmin."""
    signs = np.where(np.array(sign) == "-", -1.0, 1.0)
    return 15 * (hours + minutes / 60), signs * (deg + arcmin / 60)


def abell_name(number: int, supplementary: bool) -> str:
    """SIMBAD's form of an Abell cluster's name."""
    return f"ACO S {number}" if supplementary else f"ACO {number}"


def read_abell(directory: Path = DIRECTORY / "abell-aco") -> Staged:
    """The clusters of tables 3 (north), 4 (south) and 5 (supplementary)."""
    lines, supplementary = [], []
    for table, is_supplementary in (
        ("table3", False),
        ("table4", False),
        ("table5", True),
    ):
        found = rows.read_lines(directory / f"{table}.dat.gz")
        lines += found
        supplementary += [is_supplementary] * len(found)
    # Table 5 puts an S before its number.
    numbers = [
        int(line[1:5] if s else line[0:4]) for line, s in zip(lines, supplementary)
    ]
    ids = [abell_name(n, s) for n, s in zip(numbers, supplementary)]
    own = [f"Abell S{n}" if s else f"Abell {n}" for n, s in zip(numbers, supplementary)]
    ra, dec = _sexagesimal(
        rows.numbers(lines, 87, 88),
        rows.numbers(lines, 90, 93),
        rows.texts(lines, 95, 95),
        rows.numbers(lines, 96, 97),
        rows.numbers(lines, 99, 100),
    )
    z = rows.numbers(lines, 134, 138)
    names = [[name] for name in ids]
    return _stage(
        ABELL_SOURCE,
        {
            "catalogue_id": ids,
            "ra": ra,
            "dec": dec,
            "richness": rows.numbers(lines, 53, 55),
            "richness_class": rows.numbers(lines, 141, 141),
        },
        names,
        own,
        _rows(ids, names, ra, dec, z),
        np.isfinite(z),
    )


class Component(NamedTuple):
    """A line-of-sight component of an Abell cluster in `cat.dat`."""

    # The Abell cluster as in `cat.dat` (A0001, S0005) and the component
    # letter, blank for a cluster of one component or an estimated redshift.
    cluster: str
    letter: str
    z: float
    estimated: bool
    # The percentage of the spectroscopic members along the line of sight.
    spectroscopic: float

    @property
    def id(self) -> str:
        return self.cluster + self.letter


def read_components(directory: Path = DIRECTORY / "mscc") -> list[Component]:
    lines = rows.read_lines(directory / "cat.dat")
    flags = rows.texts(lines, 6, 6)
    return [
        Component(
            cluster,
            "" if flag == "e" else flag,
            float(z),
            flag == "e",
            float(share),
        )
        for cluster, flag, z, share in zip(
            rows.texts(lines, 1, 5),
            flags,
            rows.numbers(lines, 8, 13),
            np.nan_to_num(rows.numbers(lines, 25, 26), nan=-1.0),
            strict=True,
        )
    ]


def abell_of(cluster: str) -> str:
    """SIMBAD's name of a cluster of `cat.dat` (A0001, S0005)."""
    return abell_name(int(cluster[1:]), cluster[0] == "S")


def main_components(found: Sequence[Component]) -> dict[str, Component]:
    """Abell's cluster of each Abell name: its component with the most
    spectroscopic members, else the first."""
    best: dict[str, Component] = {}
    for component in found:
        name = abell_of(component.cluster)
        held = best.get(name)
        if held is None or component.spectroscopic > held.spectroscopic:
            best[name] = component
    return best


def read_mscc_clusters(abell: Staged, directory: Path = DIRECTORY / "mscc") -> Staged:
    """The components of `cat.dat`, each at its Abell cluster's centre. The
    main component (`main_components`) is Abell's cluster: it claims it."""
    found = read_components(directory)
    best = main_components(found)
    at = {name: i for i, name in enumerate(abell.matcher.ids)}
    missing = [c.id for c in found if abell_of(c.cluster) not in at]
    if missing:
        logger.warning(
            "mscc-clusters: %d components of no Abell cluster are left out: %s",
            len(missing),
            missing[:10],
        )
    found = [c for c in found if abell_of(c.cluster) in at]
    main = [best[abell_of(c.cluster)] is c for c in found]
    place = [at[abell_of(c.cluster)] for c in found]
    ids = [c.id for c in found]
    names = [
        [abell_of(c.cluster)] * is_main
        + [f"{abell_of(c.cluster)} {c.letter}"] * bool(c.letter)
        for c, is_main in zip(found, main)
    ]
    own = [f"{abell_of(c.cluster)} {c.letter}".strip() for c in found]
    ra, dec = abell.matcher.ra[place], abell.matcher.dec[place]
    z = np.array([c.z for c in found])
    counts = np.array([not c.estimated for c in found])
    claims = [
        (ABELL_SOURCE.catalogue, ABELL_SOURCE.release, abell_of(c.cluster))
        if is_main
        else None
        for c, is_main in zip(found, main)
    ]
    logger.info(
        "mscc-clusters: %d components of %d Abell clusters, %d with an estimated"
        " redshift",
        len(found),
        len(best),
        sum(c.estimated for c in found),
    )
    return _stage(
        MSCC_CLUSTERS_SOURCE,
        {
            "catalogue_id": ids,
            "ra": ra,
            "dec": dec,
            "z": np.where(counts, z, np.nan),
        },
        names,
        own,
        _rows(ids, names, ra, dec, z, claims=claims),
        counts,
    )


def _split(text: str, separator: str = ",") -> list[str]:
    return [part.strip() for part in text.split(separator) if part.strip()]


def read_mcxc(directory: Path = DIRECTORY / "mcxc-ii") -> Staged:
    """The clusters of MCXC-II. A redshift that it calls estimated (E) or of
    unknown type (U) does not count."""
    lines = rows.read_lines(directory / "mcxcii.dat.gz")
    ids = rows.texts(lines, 6, 22)
    names = [
        [mcxc, other, *_split(aliases)]
        for mcxc, other, aliases in zip(
            ids, rows.texts(lines, 24, 41), rows.texts(lines, 43, 96)
        )
    ]
    z = rows.numbers(lines, 182, 189)
    kind = rows.texts(lines, 191, 192)
    counts = np.isfinite(z) & np.isin(kind, ["S", "SP", "P"])
    r500 = rows.numbers(lines, 330, 335)
    mass = rows.numbers(lines, 337, 343) * 1e14
    lower = _nan(rows.numbers(lines, 345, 353), -1) * 1e14
    upper = _nan(rows.numbers(lines, 355, 363), -1) * 1e14
    ra, dec = rows.numbers(lines, 120, 127), rows.numbers(lines, 129, 136)
    return _stage(
        MCXC_SOURCE,
        {
            "catalogue_id": ids,
            "ra": ra,
            "dec": dec,
            "z": np.where(counts, z, np.nan),
            "mass": mass,
            "mass_lower": mass - lower,
            "mass_upper": mass + upper,
            "mass_definition": [M500] * len(ids),
            "r500": r500 * PC_PER_MPC,
        },
        names,
        ids,
        _rows(ids, names, ra, dec, z, r500=r500),
        counts,
    )


def read_psz2(directory: Path = DIRECTORY / "planck-psz2") -> Staged:
    """The SZ sources of PSZ2. A source with no redshift has no counterpart
    and mints nothing. R500 for the matcher comes from the SZ mass."""
    lines = rows.read_lines(directory / "psz2.dat")
    ids = rows.texts(lines, 6, 23)
    mcxc = [f"MCXC {name}" if name else "" for name in rows.texts(lines, 206, 217)]
    names = [
        [n for n in given if n]
        for given in zip(
            ids,
            rows.texts(lines, 142, 166),
            mcxc,
            rows.texts(lines, 219, 238),
            rows.texts(lines, 240, 258),
            rows.texts(lines, 260, 275),
        )
    ]
    z = _nan(rows.numbers(lines, 168, 176), -1)
    mass = _nan(rows.numbers(lines, 178, 186), 0) * 1e14
    upper = rows.numbers(lines, 188, 195) * 1e14
    lower = rows.numbers(lines, 197, 204) * 1e14
    ra, dec = rows.numbers(lines, 49, 59), rows.numbers(lines, 61, 71)
    return _stage(
        PSZ2_SOURCE,
        {
            "catalogue_id": ids,
            "ra": ra,
            "dec": dec,
            "mass": mass,
            "mass_lower": mass - lower,
            "mass_upper": mass + upper,
            "mass_definition": [None if np.isnan(m) else M500 for m in mass],
        },
        names,
        ids,
        _rows(ids, names, ra, dec, z, r500=r500_of_mass(mass, z)),
        np.isfinite(z),
    )


def erass1_name(match: str) -> str:
    """The name of a counterpart in eRASS1's `MatchName` (`CATALOGUE_name`):
    the name where it starts with its own acronym, else `CATALOGUE name`."""
    catalogue, _, name = match.partition("_")
    if catalogue in ("ABELL", "PSZ2") or (name[:2].isalpha() and name[:2].isupper()):
        return name
    return f"{catalogue} {name}"


def read_erass1(directory: Path = DIRECTORY / "erass1-clusters") -> Staged:
    """The clusters and groups of eRASS1's primary catalogue."""
    lines = rows.read_lines(directory / "emain.dat.gz")
    ids = rows.texts(lines, 34, 56)
    names = [
        [name, *(erass1_name(m) for m in _split(matches))]
        for name, matches in zip(ids, rows.texts(lines, 788, 1027))
    ]
    z = rows.numbers(lines, 141, 146)
    z_error = _nan(rows.numbers(lines, 148, 154), -1)
    r500 = _nan(rows.numbers(lines, 770, 774), -1) / 1000
    mass = _nan(rows.numbers(lines, 725, 731), -1) * 1e13
    lower = _nan(rows.numbers(lines, 733, 739), -1) * 1e13
    upper = _nan(rows.numbers(lines, 741, 747), -1) * 1e13
    # The first and the last mass of the grid of the mass PDF.
    grid = rows.numbers(lines, 3628, 3640), rows.numbers(lines, 6215, 6227)
    # A mass at the grid's edge or with no spread is no measurement, nor its R500.
    edge = (
        (mass <= grid[0] * (1 + 1e-3))
        | (mass >= grid[1] * (1 - 1e-3))
        | ((lower == mass) & (upper == mass))
    )
    if edge.any():
        logger.info(
            "erass1-clusters: %d rows give M500 at the edge of its grid or with"
            " no spread, so their M500 and R500 are left out: %s",
            int(edge.sum()),
            [ids[at] for at in np.flatnonzero(edge)[:5]],
        )
    mass, lower, upper, r500 = (
        np.where(edge, np.nan, values) for values in (mass, lower, upper, r500)
    )
    pcont = rows.numbers(lines, 168, 172)
    ra, dec = rows.numbers(lines, 58, 72), rows.numbers(lines, 74, 88)
    logger.info(
        "erass1-clusters: %d of %d rows have Pcont ≥ %.1f and mint nothing alone",
        int((pcont >= MAX_PCONT).sum()),
        len(ids),
        MAX_PCONT,
    )
    return _stage(
        ERASS1_SOURCE,
        {
            "catalogue_id": ids,
            "ra": ra,
            "dec": dec,
            "mass": mass,
            "mass_lower": lower,
            "mass_upper": upper,
            "mass_definition": [None if np.isnan(m) else M500 for m in mass],
            "r500": r500 * PC_PER_MPC,
        },
        names,
        ids,
        _rows(ids, names, ra, dec, z, z_error, r500),
        np.isfinite(z) & (pcont < MAX_PCONT),
    )


class Result(NamedTuple):
    """What the matcher gives the rows of one catalogue."""

    matched: Matched
    claims: list[list[tuple[str, str, str]] | None]
    ra: np.ndarray
    dec: np.ndarray
    # Whether the row's cluster mints.
    kept: np.ndarray
    # Whether another cluster that mints links the row's SIMBAD object.
    foreign: np.ndarray
    # The SIMBAD object and its oid link of each row, none where `foreign`.
    linked: Linked


class GroupPlaces(NamedTuple):
    """The groups that a cluster can be: the id that its rows claim, where
    they stage, and the group's centre in deg, CMB z, member count and radius
    in Mpc (NaN for none)."""

    claims: list[tuple[str, str, str]]
    stage_ra: np.ndarray
    stage_dec: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    z: np.ndarray
    members: np.ndarray
    radius: np.ndarray
    # Whether the group can be a cluster; any can be a cluster's member.
    can_be: np.ndarray


@dataclass
class GalaxyClusters:
    """The cluster catalogues of one ingest, matched together. `groups`
    give the centre, the redshift and the size of the groups that
    `membership` mints, first catalogue first; `tempel` its groups that mint
    their own."""

    membership: Membership
    groups: Sequence[GroupCatalogue]
    readers: Sequence[tuple[Source, Callable[..., Staged]]] = ()
    tempel: TempelGroups | None = None
    _staged: dict[str, Staged] = field(default_factory=dict)
    _results: dict[str, Result] = field(default_factory=dict)
    # (group, cluster) of each group inside a cluster that it is not; the
    # cluster by its group, else by its first row.
    _twins: list[tuple[CrossId, CrossId]] = field(default_factory=list)

    def staged(self) -> dict[str, Staged]:
        if not self._staged:
            for source, read in self.readers:
                if source is MSCC_CLUSTERS_SOURCE:
                    self._staged[source.name] = read(self._staged[ABELL])
                else:
                    self._staged[source.name] = read()
        return self._staged

    def catalogues(self) -> tuple[GalaxyClusterCatalogue, ...]:
        return tuple(GalaxyClusterCatalogue(self, source) for source, _ in self.readers)

    def twin_parents(self) -> Parents:
        """Each member group of a cluster (`_more_groups`) under that cluster,
        after `match`."""
        tables = [
            parent_links(child[:2], [child[2]], parent[:2], [parent[2]])
            for child, parent in self._twins
        ]
        return Parents(
            "galaxy clusters",
            pa.concat_tables(tables) if tables else PARENTS.empty_table(),
        )

    def _group_places(self) -> list[GroupPlaces]:
        """Each group that mints, from the first of `groups` that lists it;
        then each Tempel group that mints its own. A cluster takes a group of
        the first list before one of the second."""
        minted = set(self.membership.minted().tolist())
        found = {}
        for catalogue in self.groups:
            for group in catalogue.read():
                if group.pgc in minted:
                    found.setdefault(group.pgc, group)
        if len(found) < len(minted):
            logger.info(
                "galaxy clusters: %d groups that mint have no centre",
                len(minted) - len(found),
            )
        given = list(found.values())
        keys = np.array([g.pgc for g in given], np.int64)
        ra = np.array([g.ra for g in given], float)
        dec = np.array([g.dec for g in given], float)
        z = rows.redshift(np.array([g.velocity for g in given], float))
        helio = np.array([g.frame == HELIOCENTRIC for g in given], bool)
        stage_ra, stage_dec = self.membership.staging(keys)
        found = [
            GroupPlaces(
                [(*GROUP_KEY, str(key)) for key in keys.tolist()],
                stage_ra,
                stage_dec,
                ra,
                dec,
                np.where(helio, cosmology.cmb_redshift(z, ra, dec), z),
                np.array([g.members for g in given], np.int64),
                np.array([g.radius for g in given], float),
                np.ones(len(given), bool),
            )
        ]
        if self.tempel is not None:
            own = self.tempel.own_groups()
            found.append(
                GroupPlaces(
                    [(*TEMPEL_KEY, str(int(key))) for key in own["GroupID"]],
                    own["RAJ2000"],
                    own["DEJ2000"],
                    own["RAJ2000"],
                    own["DEJ2000"],
                    own["zcmb"],
                    own["Ngal"].astype(np.int64),
                    own["R200"],
                    own["Ngal"] >= CLUSTER_MIN_MEMBERS,
                )
            )
        return found

    @staticmethod
    def _more_groups(
        matcher: GalaxyClusterMatcher,
        group: np.ndarray,
        mints: np.ndarray,
        group_radius: np.ndarray,
        places_of: list[GroupPlaces],
    ) -> list[list[int]]:
        """The positions in the claims of the member groups of each cluster
        that mints: the groups that no cluster is whose centre and redshift
        fall inside the cluster. Its reach is its R500, else its group's
        radius, else DEFAULT_R500."""
        known = matcher.arrays()
        size = np.where(np.isfinite(known[4]), known[4], group_radius)
        held = group > 0
        more: list[list[int]] = [[] for _ in range(len(matcher))]
        start = 0
        for places in places_of:
            count = len(places.claims)
            positions = np.arange(start, start + count)
            free = ~np.isin(positions + 1, group[held])
            found = matcher.more_groups(
                mints, size, places.ra[free], places.dec[free], places.z[free]
            )
            for at, c in zip(positions[free].tolist(), found.tolist()):
                if c >= 0:
                    more[c].append(at)
            logger.info(
                "galaxy clusters: %d groups of %s are members of a cluster",
                int((found >= 0).sum()),
                places.claims[0][0] if places.claims else "no catalogue",
            )
            start += count
        return more

    def match(self, idents: Idents) -> None:
        """Match the rows of every catalogue, once."""
        if self._results:
            return
        staged = self.staged()
        matcher = GalaxyClusterMatcher()
        matched, linked = {}, {}
        for source, _ in self.readers:
            given = staged[source.name]
            linked[source.name] = rows.link(source.name, given.rows, idents)
            view = given.matcher._replace(oids=linked[source.name].oid)
            matched[source.name] = matcher.match(
                source.name, (source.catalogue, source.release), view
            )
            logger.info("%s: %s", source.name, matched[source.name].counts())
        # The position in `claims_of` of each cluster's group, plus 1; 0 for none.
        group = np.zeros(len(matcher), np.int64)
        group_radius = np.full(len(matcher), np.nan)
        claims_of: list[tuple[str, str, str]] = []
        stage = [np.zeros(0), np.zeros(0)]
        places_of = self._group_places()
        for places in places_of:
            first_key = len(claims_of) + 1
            can = np.flatnonzero(places.can_be)
            found = matcher.groups(
                first_key + can,
                places.ra[can],
                places.dec[can],
                places.z[can],
                places.members[can],
                free=group == 0,
            )
            logger.info(
                "galaxy clusters: %d of %d clusters are a group of galaxies of %s",
                int((found > 0).sum()),
                len(matcher),
                places.claims[0][0] if places.claims else "no catalogue",
            )
            taken = (group == 0) & (found > 0)
            group_radius[taken] = places.radius[found[taken] - first_key]
            group = np.where(group > 0, group, found)
            claims_of += places.claims
            stage = [
                np.concatenate([stage[0], places.stage_ra]),
                np.concatenate([stage[1], places.stage_dec]),
            ]
        mints = group > 0
        first = np.full(len(matcher), -1, np.int64)
        first_source = np.full(len(matcher), -1, np.int64)
        for order, (source, _) in enumerate(self.readers):
            cluster = matched[source.name].cluster
            mints[cluster[staged[source.name].mints]] = True
            free = first[cluster] < 0
            # A cluster takes one row of a catalogue, so `cluster` is unique.
            first[cluster[free]] = np.flatnonzero(free)
            first_source[cluster[free]] = order
        firsts = [staged[source.name] for source, _ in self.readers]

        def head_id(c: int) -> CrossId:
            source, _ = self.readers[first_source[c]]
            return (
                source.catalogue,
                source.release,
                firsts[first_source[c]].matcher.ids[first[c]],
            )

        more = self._more_groups(matcher, group, mints, group_radius, places_of)
        self._twins = [
            (claims_of[m], claims_of[group[c] - 1] if group[c] else head_id(c))
            for c, found in enumerate(more)
            for m in found
        ]
        for order, (source, _) in enumerate(self.readers):
            given = staged[source.name]
            cluster = matched[source.name].cluster
            claims: list[list[tuple[str, str, str]] | None] = [None] * len(cluster)
            ra = floats(given.rows, "match_ra").copy()
            dec = floats(given.rows, "match_dec").copy()
            for at, c in enumerate(cluster.tolist()):
                if group[c]:
                    g = group[c] - 1
                    claims[at] = [claims_of[g]]
                    ra[at], dec[at] = stage[0][g], stage[1][g]
                elif (first_source[c], first[c]) != (order, at):
                    head = firsts[first_source[c]]
                    claims[at] = [head_id(c)]
                    ra[at] = head.matcher.ra[first[c]]
                    dec[at] = head.matcher.dec[first[c]]
            oids = linked[source.name].oid
            foreign = np.array(
                [
                    bool(oid) and any(mints[h] for h in matcher.holders(int(oid)) - {c})
                    for oid, c in zip(oids.tolist(), cluster.tolist())
                ],
                bool,
            )
            oids = np.where(foreign, 0, oids)
            links = [
                [dict(zip(CROSS_ID.names, (*SIMBAD_OID, str(oid))))] if oid else None
                for oid in oids.tolist()
            ]
            self._results[source.name] = Result(
                matched[source.name],
                claims,
                ra,
                dec,
                mints[cluster],
                foreign,
                replace(
                    linked[source.name],
                    oid=oids,
                    links=pa.array(links, pa.list_(CROSS_ID)),
                ),
            )

    def batch(self, source: Source, idents: Idents) -> pa.Table:
        """The pass rows of `source`, once every catalogue has matched."""
        self.match(idents)
        result = self._results[source.name]
        table = self.staged()[source.name].rows
        claims = pa.array(
            [
                None if given is None else [dict(zip(CROSS_ID.names, c)) for c in given]
                for given in result.claims
            ],
            pa.list_(CROSS_ID),
        )
        table = table.set_column(
            table.schema.get_field_index("claims"), "claims", claims
        )
        for name, values in (("match_ra", result.ra), ("match_dec", result.dec)):
            at = table.schema.get_field_index(name)
            table = table.set_column(at, name, pa.array(values, pa.float64()))
        if result.foreign.any():
            logger.info(
                "%s: %d rows link a SIMBAD object of another cluster, so they"
                " link nothing and keep their own name",
                source.name,
                int(result.foreign.sum()),
            )
        dropped = ~result.kept
        if dropped.any():
            logger.info(
                "%s: %d rows are in a cluster with no redshift that counts, so"
                " they mint nothing, e.g. %s",
                source.name,
                int(dropped.sum()),
                table["catalogue_id"].filter(pa.array(dropped)).to_pylist()[:5],
            )
        found = rows.finish(source, table, idents, result.linked)
        return found.filter(pa.array(result.kept))


@dataclass
class GalaxyClusterCatalogue:
    """One cluster catalogue as a pass of the galaxy ingest."""

    clusters: GalaxyClusters
    source: Source
    families: frozenset[str] = GROUP_FAMILIES

    def names(self) -> pa.Array:
        table = self.clusters.staged()[self.source.name].rows
        return pc.list_flatten(table[rows.NAMES]).combine_chunks()

    def batches(self, idents: Idents) -> list[pa.Table]:
        return [self.clusters.batch(self.source, idents)]

    def parents(self) -> list[Parents]:
        """The cluster of each of its member groups, once for all
        catalogues. The superclusters give the clusters their parents."""
        if self.source is not self.clusters.readers[0][0]:
            return []
        return [self.clusters.twin_parents()]


READERS: tuple[tuple[Source, Callable[..., Staged]], ...] = (
    (ABELL_SOURCE, read_abell),
    (MSCC_CLUSTERS_SOURCE, read_mscc_clusters),
    (MCXC_SOURCE, read_mcxc),
    (PSZ2_SOURCE, read_psz2),
    (ERASS1_SOURCE, read_erass1),
)


def galaxy_clusters(
    membership: Membership,
    groups: Sequence[GroupCatalogue],
    tempel: TempelGroups | None = None,
) -> tuple[GalaxyClusterCatalogue, ...]:
    """The cluster catalogues of one ingest, in pass order."""
    return GalaxyClusters(membership, groups, READERS, tempel).catalogues()
