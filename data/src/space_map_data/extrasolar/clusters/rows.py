"""The pass of a star-cluster catalogue.

A reader stages its rows (`Staged`): the pass rows with their names
(`galaxies/sources/rows.py`), the astrometry that the matcher compares, the
id that the catalogue gives each row in another catalogue, and the host
that it names. `ClusterCatalogue.match` links the names through SIMBAD and
matches the rows to the clusters of the catalogues before it
(`ClusterMatcher`). The ingest matches every catalogue before it takes the
batches (`ingest.match`), so a rule on a cluster sees all of its rows.
`ClusterCatalogue.batches` makes each matched row claim the first id of its
cluster, staged at that cluster's centre. A row keeps its SIMBAD link only
when no other cluster holds that object. The host of a row is the one that
its catalogue names, else the Milky Way, which any other catalogue's host
overrules.

Classes follow the IAU: globular cluster, open cluster, stellar association,
OB association, moving group, and star cluster for a cluster too far to
classify.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.extrasolar.clusters.match import (
    MIN_RADIUS,
    Astrometry,
    ClusterMatcher,
    CrossId,
    Matched,
)
from space_map_data.extrasolar.clusters.members import Members
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import (
    CLUSTER_FAMILIES,
    Idents,
    Linked,
)
from space_map_data.extrasolar.galaxies.sources import lvdb, rows
from space_map_data.extrasolar.galaxies.tree import Parents, parent_links
from space_map_data.extrasolar.match import CLUSTER_KIND
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST
from space_map_data.extrasolar.tables import (
    CROSS_ID,
    DISC_CLUSTER_SOURCES,
    POPULATION_TABLE,
)

logger = logging.getLogger(__name__)

GLOBULAR = "globular cluster"
OPEN = "open cluster"
STAR_CLUSTER = "star cluster"
ASSOCIATION = "stellar association"
OB_ASSOCIATION = "OB association"
MOVING_GROUP = "moving group"
ASSOCIATIONS = frozenset({ASSOCIATION, OB_ASSOCIATION})
PC_PER_KPC = 1000.0
# The radius that holds half the members of a round Gaussian, in its σ.
HALF_RADIUS_SIGMA = 1.1774
# mas. The systematic error of a compact cluster's mean Gaia parallax, which
# more members do not lower (Vasiliev & Baumgardt 2021, MNRAS 505, 5978,
# Sect. 3).
PARALLAX_SYSTEMATIC = 0.011
# The host galaxies of the catalogues of other galaxies, by their keys in the
# Local Volume Database, whose pass mints them.
LMC, SMC, FORNAX, M31 = (
    (lvdb.SOURCE.catalogue, lvdb.SOURCE.release, key)
    for key in ("lmc", "smc", "fornax_1", "m_031")
)
# The galaxy of each Magellanic Cloud of `sources.distances.CLOUDS`, by name.
CLOUD_HOSTS = {"LMC": LMC, "SMC": SMC}
# deg. The smallest match radius of a cluster of the Magellanic Clouds, and of
# a cluster of any other galaxy (`min_radius`). Two catalogues of the Clouds
# put 95% of the clusters that they share by name within 0.4′; the median
# nearest neighbour in Bica's catalogues is 1.8′ to 2′. The catalogues of M 31
# agree within 0.05′, and its globular cluster BH03 is 0.4′ from the nucleus
# of NGC 205.
CLOUDS_MIN_RADIUS = 0.5 / 60
GALAXY_MIN_RADIUS = 0.1 / 60


def cloud_links(
    child: tuple[str, str], ids: Sequence[str], clouds: Sequence[str]
) -> pa.Table:
    """PARENTS rows from the catalogue ids of `child` to the galaxy of each
    one's Cloud, a name of CLOUD_HOSTS."""
    # Both hosts are LVDB keys.
    return parent_links(child, ids, LMC[:2], [CLOUD_HOSTS[c][2] for c in clouds])


def source(name: str, catalogue: str, release: str) -> Source:
    """A cluster catalogue: home Population, matched by `ClusterMatcher`."""
    return Source(
        name=name,
        catalogue=catalogue,
        release=release,
        home=POPULATION_TABLE,
        kind=CLUSTER_KIND,
    )


def parsec(angle_arcmin: np.ndarray, distance_pc: np.ndarray) -> np.ndarray:
    """The length in pc of an angle in arcmin at a distance."""
    return np.radians(np.asarray(angle_arcmin, float) / 60) * distance_pc


def degrees(length_pc: np.ndarray, distance_pc: np.ndarray) -> np.ndarray:
    """The angle in deg of a length at a distance."""
    return np.degrees(np.asarray(length_pc, float) / distance_pc)


def parallax_error(distance_pc: np.ndarray, error_pc: np.ndarray) -> np.ndarray:
    """The error in pc of a distance from the members' mean parallax, with
    PARALLAX_SYSTEMATIC in quadrature. A distance with no error keeps none."""
    systematic = np.asarray(distance_pc, float) ** 2 * PARALLAX_SYSTEMATIC / 1000
    return np.hypot(error_pc, systematic)


def numbers(values) -> np.ndarray:
    """Floats from text or numbers, NaN for a blank, `nan` or `NULL`."""
    return np.array(
        [
            np.nan if v is None or v == "" or str(v).lower() in ("nan", "null") else v
            for v in values
        ],
        float,
    )


def limits(
    flags: Sequence[str | None], values: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The value, lower and upper bound of each row of a column with a CDS
    limit flag: a row flagged `>` or `<` has that bound and no value."""
    marks = np.array(
        ["" if flag is None else flag.strip() for flag in flags], dtype=object
    )
    unknown = set(marks) - {"", "<", ">"}
    if unknown:
        raise ValueError(f"limit flags {sorted(unknown)}")
    values = np.asarray(values, float)
    return (
        np.where(marks == "", values, np.nan),
        np.where(marks == ">", values, np.nan),
        np.where(marks == "<", values, np.nan),
    )


class Staged(NamedTuple):
    """A catalogue's rows, staged."""

    # `rows.staged` rows: pass columns and the staging name columns.
    rows: pa.Table
    astrometry: Astrometry
    # An id that the catalogue gives the row in another catalogue.
    claims: list[CrossId | None]
    # The host galaxy that the catalogue names, None for none.
    hosts: list[CrossId | None]
    # The member lists that the reader reads with its rows.
    members: tuple[Members, ...] = ()


def min_radius(hosts: Sequence[CrossId | None]) -> np.ndarray:
    """The smallest match radius of each cluster by its host: MIN_RADIUS in
    the Milky Way (no host), CLOUDS_MIN_RADIUS in the Magellanic Clouds,
    GALAXY_MIN_RADIUS in another galaxy."""
    return np.array(
        [
            MIN_RADIUS
            if host is None
            else CLOUDS_MIN_RADIUS
            if host in (LMC, SMC)
            else GALAXY_MIN_RADIUS
            for host in hosts
        ],
        float,
    )


def astrometry(
    ra: np.ndarray,
    dec: np.ndarray,
    radius: np.ndarray,
    classes: list[str],
    parallax: np.ndarray | None = None,
    parallax_error: np.ndarray | None = None,
    pmra: np.ndarray | None = None,
    pmra_error: np.ndarray | None = None,
    pmdec: np.ndarray | None = None,
    pmdec_error: np.ndarray | None = None,
    *,
    hosts: Sequence[CrossId | None] | None = None,
) -> Astrometry:
    """The matcher's view of the rows; an array not given is unknown, and no
    `hosts` is the Milky Way."""
    n = len(ra)
    hosts = [None] * n if hosts is None else hosts

    def given(values: np.ndarray | None) -> np.ndarray:
        return np.full(n, np.nan) if values is None else np.asarray(values, float)

    # Filled one by one: numpy would make the tuples a second axis.
    host = np.empty(n, object)
    for at, galaxy in enumerate(hosts):
        host[at] = galaxy

    return Astrometry(
        np.asarray(ra, float),
        np.asarray(dec, float),
        np.asarray(radius, float),
        given(parallax),
        given(parallax_error),
        given(pmra),
        given(pmra_error),
        given(pmdec),
        given(pmdec_error),
        np.array([c in ASSOCIATIONS for c in classes], bool),
        np.array([c == MOVING_GROUP for c in classes], bool),
        np.array([c == GLOBULAR for c in classes], bool),
        host,
        min_radius(hosts),
    )


@dataclass
class ClusterCatalogue:
    """A star-cluster catalogue as a pass of the galaxy ingest. A reader
    gives `source` and `stage`."""

    source: Source
    matcher: ClusterMatcher = field(default_factory=ClusterMatcher)
    families: frozenset[str] = CLUSTER_FAMILIES
    # Whether the catalogue's distances count for a globular cluster.
    globular_distances: bool = True
    # The matcher's result and the SIMBAD links, once `match` ran.
    matched: Matched | None = None
    _linked: Linked | None = None
    _staged: Staged | None = None

    def stage(self) -> Staged:
        raise NotImplementedError

    def staged(self) -> Staged:
        """The staged rows that have a position. A row with no distance has no
        distance method: the merge takes a method alone as a distance."""
        if self._staged is None:
            given = self.stage()
            a = given.astrometry
            placed = np.isfinite(a.ra) & np.isfinite(a.dec)
            if not placed.all():
                logger.warning(
                    "%s: %d rows have no position and are left out: %s",
                    self.source.name,
                    int((~placed).sum()),
                    given.rows["catalogue_id"].filter(pa.array(~placed)).to_pylist(),
                )
            at = np.flatnonzero(placed)
            table = given.rows.take(at)
            method = pc.if_else(
                pc.is_valid(table["distance"]),
                table["distance_method"],
                pa.scalar(None, pa.string()),
            )
            table = table.set_column(
                table.schema.get_field_index("distance_method"),
                "distance_method",
                method,
            )
            self._staged = Staged(
                table,
                a.take(at),
                [given.claims[i] for i in at.tolist()],
                [given.hosts[i] for i in at.tolist()],
                given.members,
            )
        return self._staged

    def names(self) -> pa.Array:
        return pc.list_flatten(self.staged().rows[rows.NAMES]).combine_chunks()

    def match(self, idents: Idents) -> None:
        """Link the rows through SIMBAD and match them to the clusters of the
        catalogues before."""
        staged = self.staged()
        table = staged.rows
        self._linked = rows.link(self.source.name, table, idents)
        self.matched = self.matcher.match(
            (self.source.catalogue, self.source.release),
            table["catalogue_id"].to_pylist(),
            table[rows.NAMES].combine_chunks(),
            self._linked.oid,
            staged.claims,
            staged.astrometry,
            self._linked.star,
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        """The pass rows, once every catalogue of the matcher has matched."""
        matched, linked = self.matched, self._linked
        if matched is None or linked is None:
            raise ValueError(f"{self.source.name}: batches before match")
        table = self.staged().rows
        foreign = matched.foreign_oid
        if foreign.any():
            logger.info(
                "%s: %d rows link a SIMBAD object of another cluster, so they"
                " link nothing",
                self.source.name,
                int(foreign.sum()),
            )
        linked = replace(
            linked,
            oid=np.where(foreign, 0, linked.oid),
            links=pc.if_else(pa.array(foreign), None, linked.links),
        )
        claims = pa.array(
            [
                None if claim is None else [dict(zip(CROSS_ID.names, claim))]
                for claim in matched.claims
            ],
            pa.list_(CROSS_ID),
        )
        table = table.set_column(
            table.schema.get_field_index("claims"), "claims", claims
        )
        for name, values in (("match_ra", matched.ra), ("match_dec", matched.dec)):
            at = table.schema.get_field_index(name)
            table = table.set_column(at, name, pa.array(values, pa.float64()))
        globular, hosted = self.matcher.kinds(matched.cluster)
        if not self.globular_distances:
            table = self._without(table, globular, "globular cluster")
        if self.source.name in DISC_CLUSTER_SOURCES:
            # A Milky Way catalogue fits the foreground stars of another galaxy.
            table = self._without(
                table, hosted, "cluster of another galaxy", ("class",)
            )
        logger.info("%s: %s", self.source.name, matched.counts())
        return [rows.finish(self.source, table, idents, linked)]

    def _without(
        self, table: pa.Table, where: np.ndarray, what: str, more: tuple[str, ...] = ()
    ) -> pa.Table:
        """The rows with no distance, no size in pc and no `more` columns
        where `where` is true."""
        dropped = where & table["distance"].is_valid().to_numpy(zero_copy_only=False)
        if dropped.any():
            logger.info(
                "%s: %d rows of a %s lose their distance, e.g. %s",
                self.source.name,
                int(dropped.sum()),
                what,
                table["catalogue_id"].filter(pa.array(dropped)).to_pylist()[:10],
            )
        mask = pa.array(where)
        for name in (
            "distance",
            "distance_error",
            "distance_method",
            "radius_50",
            *more,
        ):
            at = table.schema.get_field_index(name)
            blank = pa.nulls(len(table), table.schema.field(at).type)
            table = table.set_column(at, name, pc.if_else(mask, blank, table[name]))
        return table

    def members(self) -> list[Members]:
        """The member lists of the catalogue's clusters. The ingest asks for
        them after every pass."""
        return list(self.staged().members)

    def parents(self) -> list[Parents]:
        staged = self.staged()
        own = (self.source.catalogue, self.source.release)
        ids = staged.rows["catalogue_id"].to_pylist()
        named: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
        for id_, host in zip(ids, staged.hosts):
            if host is not None:
                children, parents = named.setdefault(host[:2], ([], []))
                children.append(id_)
                parents.append(host[2])
        given = [
            Parents(
                f"{self.source.name} hosts",
                parent_links(own, children, release, parents),
            )
            for release, (children, parents) in named.items()
        ]
        milky_way = parent_links(
            own,
            ids,
            (GALAXY_LIST.catalogue, GALAXY_LIST.release),
            [MILKY_WAY] * len(ids),
        )
        return [*given, Parents(f"{self.source.name} Milky Way", milky_way, True)]
