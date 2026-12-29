"""The galaxy, star-cluster, nebula, central black-hole and ULX passes of
the star ingest and their tree.

`prepare` runs before the Gaia passes. It reads SIMBAD's identifiers of the
names that the catalogues and the Wikidata items give, once for each set of
SIMBAD families, matches the star clusters and the nebulae of all catalogues
and links the rows of each catalogue. A galaxy row that sits within a star
cluster of the cluster catalogues that its names name, or on the centre of
a globular cluster, is the cluster: it mints nothing (LVG's Crater is
Baumgardt's, its Bol520 the Bologna Catalogue's MGC1), unless SIMBAD links
it or it claims an id of another catalogue. The centres of the galaxy rows
are the nuclei, so that the Gaia rows at a centre never stage. A row that
SIMBAD calls a star, or that sits far from its PGC number, is no galaxy row
and so no centre. The surveys' rows stay on disk until their pass reads them
(`RegionBatches`); their centres come from the surveys' index. `add_passes`
runs the passes of `catalogues()` after the galaxy list, in their order, then
the list's values of catalogued galaxies, and adds the tree extension. The
passes of the central black holes and of the ULX candidates take their rows
from the objects of the passes before them (`BlackHoles.settle`,
`Ulxs.settle`). The galaxy list gives the parents of its galaxies first, and
the star clusters' member stars and the parts of nebulae come after the
catalogues' own parents. The Wikidata rows of the galaxies, the clusters and
the central black holes (`items`) go into the Wikidata pass, which runs
later.
"""

import logging
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import cache, partial
from typing import NamedTuple, Protocol

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.literature import (
    GALAXIES,
    Galaxy,
    galaxy_qids,
)
from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.clusters import ingest as cluster_ingest
from space_map_data.extrasolar.clusters.match import ClusterMatcher
from space_map_data.extrasolar.clusters.rows import CLOUD_HOSTS, ClusterCatalogue
from space_map_data.extrasolar.engine import IngestRun, Source, best_limits
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.idents import (
    Idents,
    group_parents,
)
from space_map_data.extrasolar.galaxies.items import item_rows, linked_objects
from space_map_data.extrasolar.galaxies.nuclei import Nuclei
from space_map_data.extrasolar.galaxies.sources import (
    bass,
    buta,
    bzcat,
    centres,
    clusters,
    cosmicflows,
    desivast,
    fermi_4lac,
    galaxy_zoo,
    hecate,
    herrera_endoqui,
    iye,
    kinematics,
    nair_abraham,
    openngc,
    pustilnik,
    superclusters,
    three_crr,
    tully,
)
from space_map_data.extrasolar.galaxies.sources.allwise import Allwise
from space_map_data.extrasolar.galaxies.sources.black_holes import (
    BlackHoles,
    Masses,
)
from space_map_data.extrasolar.galaxies.sources.cosmicflows import Cosmicflows4
from space_map_data.extrasolar.galaxies.sources.desi import Desi
from space_map_data.extrasolar.galaxies.sources.groups import GroupCatalogue, Membership
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.lvdb import Lvdb
from space_map_data.extrasolar.galaxies.sources.lvg import Lvg
from space_map_data.extrasolar.galaxies.sources.ned_lvs import NedLvs
from space_map_data.extrasolar.galaxies.sources.places import Namesakes, Places
from space_map_data.extrasolar.galaxies.sources.salo import Salo
from space_map_data.extrasolar.galaxies.sources.sdss import Limits, Sdss, specobjids
from space_map_data.extrasolar.galaxies.sources.sga import Sga
from space_map_data.extrasolar.galaxies.sources.tempel import TempelGroups
from space_map_data.extrasolar.galaxies.sources.ulx import Ulxs
from space_map_data.extrasolar.galaxies.tree import (
    PARENTS,
    GalaxyTreeExtension,
    Parents,
    Systems,
    cmb_redshifts,
    parent_links,
)
from space_map_data.extrasolar.nebulae import ingest as nebula_ingest
from space_map_data.extrasolar.report import Tally
from space_map_data.extrasolar.sources import galaxies as galaxy_list
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST, ITEM_SCHEMA
from space_map_data.extrasolar.systems.pairs import el_badry_members
from space_map_data.extrasolar.tables import REDSHIFT_TABLE
from space_map_data.utils.arrays import floats, map_sorted

logger = logging.getLogger(__name__)


class Catalogue(Protocol):
    """A catalogue of galaxies, groups or star clusters."""

    source: Source
    # The SIMBAD families of its objects (`idents.py`).
    families: frozenset[str]

    def names(self) -> pa.Array:
        """Every name that the catalogue looks up in SIMBAD."""
        ...

    def batches(self, idents: Idents) -> Iterable[pa.Table]:
        """The pass rows, linked through SIMBAD."""
        ...

    def parents(self) -> list[Parents]:
        """The parents of the rows, read after `batches`."""
        ...


def catalogues() -> tuple[Catalogue, ...]:
    """The catalogues of one ingest, in pass order. The group catalogues share
    one membership, in its order, and the clusters of galaxies take their
    groups. LVDB and LVG share their names and places (`Namesakes`). HECATE
    and Cosmicflows-4 claim PGC numbers and share their places, which NED-LVS,
    Salo 2015 and SGA-2020 check their rows against. A HECATE or NED-LVS row
    with the velocity of an SDSS star spectrum on its centre loses that
    redshift (`rows.finish`). Then a redshift of theirs that is SDSS's gives
    way to the DR17 galaxy spectrum on its centre, and claims it
    (`sdss.Dr17`). DESI comes before SDSS, so an SDSS spectrum joins the
    galaxy of a DESI one. Tempel 2017 comes after the groups that it
    joins, and the clusters can be its groups. The superclusters come before
    the associations, so a group takes its supercluster first. AllWISE adds a
    W1 to the survey galaxies through their spectra's ids, Salo 2015 the
    bulges and THINGS and LITTLE THINGS the tilted rings to the galaxies of
    their names, SGA-2020 the g and r to the galaxies of its PGC numbers, and
    the catalogues of kinds their flags and classes to the galaxies that the
    others place (`centres.Centres`), and the sources of black-hole masses
    their masses to the central black holes, which BlackHoles mints in the
    galaxies that the others place. Ulxs mints the ULX candidates in the
    galaxies that the others place. They are not permanent, so they come
    last (`IngestRun.add`)."""
    membership = Membership(
        (tully.kt17_listing, tully.t15_listing, cosmicflows.listing), group_parents
    )
    places = Places((hecate.positions, cosmicflows.positions))
    lvdb, lvg, desi, sdss = Lvdb(), Lvg(), Desi(), Sdss()
    lvdb.namesakes = lvg.namesakes = Namesakes(
        ((lvdb.source, lvdb.staged), (lvg.source, lvg.staged))
    )
    cf4 = Cosmicflows4(places=places)
    ned = NedLvs(places=places, dr17=sdss.dr17)
    groups = (
        tully.kourkchi_tully_2017(membership),
        tully.tully_2015(membership),
        cosmicflows.cosmicflows_4_groups(membership),
    )
    tempel = TempelGroups(membership)
    placed = centres.Centres(
        places,
        (
            lambda: centres.survey_centres(
                desi.source,
                desi.survey,
                lambda table, at: table.read("TARGETID", at).astype(str),
            ),
            lambda: centres.survey_centres(
                sdss.source,
                sdss.survey,
                lambda table, at: specobjids(table.read("SPECOBJID", at)).astype(str),
            ),
        ),
    )
    holes = BlackHoles(placed)
    return (
        lvdb,
        lvg,
        Hecate(places=places, dr17=sdss.dr17, cited=ned.cited),
        cf4,
        ned,
        desi,
        sdss,
        *groups,
        tempel,
        *clusters.galaxy_clusters(membership, groups, tempel),
        *superclusters.superclusters(),
        tully.AssociationCatalogue(membership),
        *cluster_ingest.catalogues(),
        holes,
        Ulxs(placed),
        *nebula_ingest.catalogues(),
        Allwise(),
        Salo(places=places),
        kinematics.de_blok(places),
        kinematics.little_things(places),
        iye.iye(places),
        Sga(places=places),
        buta.catalogue(placed),
        herrera_endoqui.catalogue(placed),
        nair_abraham.catalogue(placed),
        openngc.catalogue(placed),
        galaxy_zoo.catalogue(placed),
        pustilnik.catalogue(placed),
        desivast.catalogue(placed),
        bass.catalogue(placed),
        three_crr.catalogue(placed),
        fermi_4lac.catalogue(placed),
        bzcat.catalogue(placed),
        *holes.masses(),
    )


class Prepared(NamedTuple):
    """The linked rows of the catalogues, before any pass runs."""

    catalogues: Sequence[Catalogue]
    # The pass rows of each catalogue.
    batches: list[list[pa.Table] | RegionBatches]
    # The centres of the rows of the catalogues whose home is Redshift. The
    # galaxy list is not among them: the Milky Way's point is no nucleus.
    nuclei: Nuclei
    # The rows of the Wikidata pass for the galaxies of the catalogues.
    items: pa.Table
    # The per-row events of linking the rows, for the ingest report.
    events: list[Tally]
    # The rows of the list's values of catalogued galaxies (`claim_rows`).
    claims: pa.Table


def list_parents() -> Parents:
    """The parents that the galaxy list gives its galaxies."""
    tables = [
        parent_links(
            (GALAXY_LIST.catalogue, GALAXY_LIST.release),
            [key],
            galaxy.parent[:2],
            [galaxy.parent[2]],
        )
        for key, galaxy in GALAXIES.items()
        if galaxy.parent is not None
    ]
    return Parents(
        "galaxy list", pa.concat_tables(tables) if tables else PARENTS.empty_table()
    )


def prepare(
    given: Sequence[Catalogue] | None = None,
    items: Sequence[SimbadItem] | None = None,
    idents: Callable[[frozenset[str], pa.Array], Idents] = Idents.read,
    galaxies: Mapping[str, Galaxy] = GALAXIES,
) -> Prepared:
    """Link the rows of the catalogues. `given` are the catalogues,
    `catalogues()` when not given. `items` are the Wikidata items with a
    SIMBAD identifier, read from the download when not given. The entries of
    `galaxies` that claim a PGC number stage at its first catalogue row."""
    found = catalogues() if given is None else given
    items = wikidata_simbad.read_items() if items is None else items
    item_names = pa.array([item.simbad for item in items], pa.string())
    families = list(dict.fromkeys(catalogue.families for catalogue in found))
    read = {
        family: idents(
            family,
            pa.concat_arrays(
                [item_names, *(c.names() for c in found if c.families == family)]
            ),
        )
        for family in families
    }
    cluster_ingest.match(found, read)
    nebula_ingest.match(found, read)
    clusters = next((c.matcher for c in found if isinstance(c, ClusterCatalogue)), None)
    off_clusters: set[str] = set()
    held_by: dict[int, list[pa.Table] | RegionBatches] = {}

    def read_so_far() -> tuple[list[Catalogue], list[list[pa.Table] | RegionBatches]]:
        """The catalogues read so far and their batches, in pass order."""
        done = sorted(held_by)
        return [found[at] for at in done], [held_by[at] for at in done]

    given_redshifts: set[int] = set()
    for at in _read_order(found):
        catalogue = found[at]
        # The galaxy catalogues are read before the groups, so their rows give
        # the groups and Tempel's listed galaxies their redshifts.
        if isinstance(catalogue, GroupCatalogue | TempelGroups):
            membership = catalogue.membership
            if id(membership) not in given_redshifts:
                given_redshifts.add(id(membership))
                membership.set_redshifts(*galaxy_redshifts(*read_so_far(), read))
                membership.set_names(*galaxy_names(*read_so_far(), read))
        if isinstance(catalogue, centres.Values | BlackHoles | Ulxs):
            # Read at the first place only: the catalogues share their centres.
            limits = cache(partial(galaxy_limits, *read_so_far(), read))
            catalogue.centres.place(
                (
                    (c.source, given)
                    for c, given in zip(*read_so_far())
                    if not isinstance(given, RegionBatches)
                ),
                partial(_row_limits, limits=limits, idents=read[catalogue.families]),
            )
        if isinstance(catalogue, Hecate | NedLvs):
            catalogue.limits = galaxy_limits(*read_so_far(), read)
        held = _held(catalogue.batches(read[catalogue.families]))
        source = catalogue.source
        if (
            clusters is not None
            and not isinstance(held, RegionBatches)
            and source.home == REDSHIFT_TABLE
            and source.permanent
        ):
            held = _off_clusters(source, held, clusters, off_clusters)
        held_by[at] = held
    batches = [held_by[at] for at in range(len(found))]
    # Free the index of the catalogues of values before the passes.
    for catalogue in found:
        if isinstance(catalogue, centres.Values | BlackHoles | Ulxs):
            catalogue.centres.close()
    tables: dict[frozenset[str], list[pa.Table]] = {family: [] for family in families}
    ra: list[np.ndarray] = [np.zeros(0)]
    dec: list[np.ndarray] = [np.zeros(0)]
    for catalogue, given_batches in zip(found, batches, strict=True):
        # A source that is not permanent only adds data at another row's centre.
        galaxy = catalogue.source.home == REDSHIFT_TABLE and catalogue.source.permanent
        if isinstance(given_batches, RegionBatches):
            if galaxy:
                ra.append(given_batches.ra)
                dec.append(given_batches.dec)
            continue
        tables[catalogue.families] += given_batches
        if galaxy:
            ra += [floats(b, "match_ra") for b in given_batches]
            dec += [floats(b, "match_dec") for b in given_batches]
    nuclei = Nuclei(np.concatenate(ra), np.concatenate(dec), el_badry_members)
    # A group's row links a SIMBAD group, whose item the group families hold.
    linked = linked_objects([table for given in tables.values() for table in given])
    # The items of holes compete for their SIMBAD objects: `BlackHoles.settle`
    # gives a hole only an item that no row here carries.
    taken = galaxy_qids()
    rows = [item_rows(items, read[family], linked, taken) for family in families]
    places = _pgc_places(found, batches, read, set(galaxy_list.claimed(galaxies)))
    claims = galaxy_list.claim_rows(places, galaxies)
    return Prepared(
        found,
        batches,
        nuclei,
        _first_of_each_item(rows),
        [idents.events for idents in read.values()],
        claims,
    )


def _read_order(found: Sequence[Catalogue]) -> list[int]:
    """The order in which `prepare` reads the catalogues: pass order, but the
    catalogues whose redshifts give way (`Dr17.supersede`) are read after the
    other galaxy catalogues, before the first catalogue that reads the rows
    read before it, and the later in pass order first. Each takes the
    redshift limits of the catalogues read before it (`galaxy_limits`): so
    HECATE, whose distances set none, takes those of Cosmicflows-4 and
    NED-LVS."""
    giving = [at for at, c in enumerate(found) if isinstance(c, Hecate | NedLvs)]
    rest = [at for at in range(len(found)) if at not in giving]
    readers = GroupCatalogue | TempelGroups | centres.Values | BlackHoles | Ulxs
    first = next(
        (k for k, at in enumerate(rest) if isinstance(found[at], readers)), len(rest)
    )
    return rest[:first] + giving[::-1] + rest[first:]


def _pgc_places(
    found: Sequence[Catalogue],
    batches: Sequence[list[pa.Table] | RegionBatches],
    read: dict[frozenset[str], Idents],
    wanted: set[int],
) -> dict[int, tuple[float, float]]:
    """The match position of the first galaxy row in pass order of each
    PGC number of `wanted` that a row has (`Idents.pgc_numbers`)."""
    places: dict[int, tuple[float, float]] = {}
    for catalogue, given in zip(found, batches):
        source = catalogue.source
        if (
            source.home != REDSHIFT_TABLE
            or not source.permanent
            or isinstance(given, RegionBatches)
        ):
            continue
        for table in given:
            if len(places) == len(wanted):
                return places
            numbers = read[catalogue.families].pgc_numbers(table)
            ra, dec = floats(table, "match_ra"), floats(table, "match_dec")
            for at in np.flatnonzero(np.isin(numbers, list(wanted - set(places)))):
                places.setdefault(int(numbers[at]), (float(ra[at]), float(dec[at])))
    return places


def galaxy_limits(
    found: Sequence[Catalogue],
    batches: Sequence[list[pa.Table] | RegionBatches],
    read: dict[frozenset[str], Idents],
) -> Limits:
    """The redshift limit of each galaxy key (`Idents.galaxy_keys`) of the
    catalogues whose home is Redshift: that of its best-ranked measured
    distance (`best_limits`), as the Redshift table takes it, the first in
    pass order of one rank."""
    keys, limit, rank = [np.zeros(0, np.int64)], [np.zeros(0)], [np.zeros(0)]
    for table, idents in _redshift_tables(found, batches, read):
        rows, given = idents.galaxy_keys(table)
        keys.append(given)
        for out, column in ((limit, "match_z_limit"), (rank, "match_z_limit_rank")):
            out.append(
                floats(table, column)[rows]
                if column in table.column_names
                else np.full(rows.size, np.nan)
            )
    every, ranks = np.concatenate(keys), np.concatenate(rank)
    order = np.arange(every.size)
    sorted_keys, values = best_limits(every, ranks, np.concatenate(limit), order)
    return Limits(sorted_keys, values, best_limits(every, ranks, ranks, order)[1])


def _row_limits(
    table: pa.Table, limits: Callable[[], Limits], idents: Idents
) -> np.ndarray:
    """The redshift limit of the galaxy of each row of `table` (`Limits.of`)."""
    return limits().of(table, *idents.galaxy_keys(table))


def galaxy_redshifts(
    found: Sequence[Catalogue],
    batches: Sequence[list[pa.Table] | RegionBatches],
    read: dict[frozenset[str], Idents],
) -> tuple[np.ndarray, np.ndarray]:
    """The PGC numbers and the CMB z of the galaxies of the catalogues whose
    home is Redshift, from the first in pass order that gives a galaxy a z
    that its limit allows (`galaxy_limits`), as the Redshift table takes it.
    A row whose redshift gave way (`Dr17.supersede`) gives the spectrum's
    after them all: the SDSS row brings it to Redshift, last in pass order.
    The surveys name no PGC number."""
    numbers, redshifts = [np.zeros(0, np.int64)], [np.zeros(0)]
    spectra, spectra_z = [np.zeros(0, np.int64)], [np.zeros(0)]
    for table, idents in _redshift_tables(found, batches, read):
        pgc = idents.pgc_numbers(table)
        known = pgc > 0
        given = np.isnan(floats(table, "z")) & np.isfinite(floats(table, "match_z"))
        numbers.append(pgc[known & ~given])
        redshifts.append(cmb_redshifts(table)[known & ~given])
        spectra.append(pgc[known & given])
        spectra_z.append(
            cosmology.cmb_redshift(
                *(floats(table, c)[known & given] for c in ("match_z", "ra", "dec"))
            )
        )
    pgc = np.concatenate(numbers + spectra)
    z = np.concatenate(redshifts + spectra_z)
    limits = galaxy_limits(found, batches, read)
    above = z > map_sorted(limits.keys, limits.limit, pgc, np.nan)
    keep = np.isfinite(z) & ~above
    numbers, first = np.unique(pgc[keep], return_index=True)
    logger.info(
        "Galaxy groups: %d PGC galaxies have a redshift. %d redshifts are above"
        " the one that their galaxy's measured distance allows",
        numbers.size,
        int(above.sum()),
    )
    return numbers, z[keep][first]


def _redshift_tables(
    found: Sequence[Catalogue],
    batches: Sequence[list[pa.Table] | RegionBatches],
    read: dict[frozenset[str], Idents],
) -> Iterator[tuple[pa.Table, Idents]]:
    """The tables of the catalogues whose home is Redshift, in pass order,
    with the SIMBAD objects of their families. The surveys, read by region,
    are left out."""
    for catalogue, given in zip(found, batches):
        if catalogue.source.home != REDSHIFT_TABLE or isinstance(given, RegionBatches):
            continue
        for table in given:
            yield table, read[catalogue.families]


def galaxy_names(
    found: Sequence[Catalogue],
    batches: Sequence[list[pa.Table] | RegionBatches],
    read: dict[frozenset[str], Idents],
) -> tuple[np.ndarray, list[str]]:
    """The PGC numbers and the names of the galaxies of the catalogues whose
    home is Redshift, from the first in pass order that names a galaxy, as
    Metadata takes it. The PGC number of a row is that of
    `galaxy_redshifts`."""
    pgc: list[np.ndarray] = [np.zeros(0, np.int64)]
    names: list[str] = []
    for catalogue, given in zip(found, batches):
        source = catalogue.source
        if source.home != REDSHIFT_TABLE or isinstance(given, RegionBatches):
            continue
        for table in given:
            if "name" not in table.column_names:
                continue
            numbers = read[catalogue.families].pgc_numbers(table)
            keep = (numbers > 0) & table["name"].is_valid().to_numpy(
                zero_copy_only=False
            )
            pgc.append(numbers[keep])
            names += table["name"].filter(pa.array(keep)).to_pylist()
    numbers, first = np.unique(np.concatenate(pgc), return_index=True)
    return numbers, [names[at] for at in first.tolist()]


def _off_clusters(
    source: Source, tables: list[pa.Table], clusters: ClusterMatcher, gone: set[str]
) -> list[pa.Table]:
    """The rows of `tables` less those that are a star cluster
    (`ClusterMatcher.holds`) by their id or name and place, unless SIMBAD
    links them or they claim an id of another catalogue: that object is
    theirs. A claim of a row left out earlier, as in `gone`, is dropped
    first. The ids of the rows left out join `gone`."""
    out = []
    dropped: list[str] = []
    for table in tables:
        table = _without_claims(table, gone)
        columns = [c for c in ("catalogue_id", "name") if c in table.column_names]
        names = pa.array(
            [list(row) for row in zip(*(table[c].to_pylist() for c in columns))],
            pa.list_(pa.string()),
        )
        own = [
            (source.catalogue, source.release, i)
            for i in table["catalogue_id"].to_pylist()
        ]
        held = clusters.holds(
            names, own, floats(table, "match_ra"), floats(table, "match_dec")
        )
        held &= table["links"].is_null().to_numpy(zero_copy_only=False)
        held &= pc.fill_null(pc.list_value_length(table["claims"]), 0).to_numpy() == 0
        ids = table["catalogue_id"].filter(pa.array(held)).to_pylist()
        gone.update(f"{source.catalogue}\t{source.release}\t{i}" for i in ids)
        dropped += ids
        out.append(table.filter(pa.array(~held)))
    if dropped:
        logger.warning(
            "%s: %d rows are a star cluster of the cluster catalogues, so they"
            " mint nothing: %s",
            source.name,
            len(dropped),
            ", ".join(dropped[:20]),
        )
    return out


def _without_claims(table: pa.Table, gone: set[str]) -> pa.Table:
    """`table` less its claims of the ids of `gone`; a row left with none
    claims nothing."""
    claims = table["claims"].combine_chunks()
    flat = pc.list_flatten(claims)
    keys = pc.binary_join_element_wise(
        flat.field("catalogue"), flat.field("release"), flat.field("catalogue_id"), "\t"
    )
    keep = ~pc.is_in(keys, pa.array(list(gone), pa.string())).to_numpy(
        zero_copy_only=False
    )
    if keep.all():
        return table
    parents = pc.list_parent_indices(claims).to_numpy()
    counts = np.bincount(parents[keep], minlength=len(claims))
    offsets = np.concatenate([[0], np.cumsum(counts)]).astype(np.int32)
    kept = pa.ListArray.from_arrays(
        pa.array(offsets), flat.filter(pa.array(keep)), mask=pa.array(counts == 0)
    )
    at = table.schema.get_field_index("claims")
    return table.set_column(at, "claims", kept.cast(table.schema.field(at).type))


def _held(batches: Iterable[pa.Table]) -> list[pa.Table] | RegionBatches:
    """The batches of a catalogue in memory, unless they are read by region."""
    return batches if isinstance(batches, RegionBatches) else list(batches)


def add_passes(
    run: IngestRun,
    complete: bool,
    prepared: Prepared,
    systems: Systems | None = None,
    given: Sequence[Parents] = (),
) -> GalaxyTreeExtension:
    """Run the catalogue passes and add the tree extension, after the pass of
    the galaxy list. `given` are the parents of the objects of earlier
    passes, after those of the catalogues."""
    found = prepared.catalogues
    run.events += prepared.events
    parents = [list_parents()]
    for catalogue, batches in zip(found, prepared.batches, strict=True):
        # The holes and the candidates are in the objects that the galaxy
        # passes made.
        if isinstance(catalogue, BlackHoles):
            batches = catalogue.settle(run, prepared.items)
        elif isinstance(catalogue, Masses | Ulxs):
            batches = catalogue.settle(run)
        run.add(catalogue.source, batches, complete)
        parents += catalogue.parents()
    galaxy_list.add_claims(run, prepared.claims, complete)
    parents += cluster_ingest.member_parents(found)
    parents += nebula_ingest.part_parents(found)
    parents += given
    (home,) = [key for key, galaxy in GALAXIES.items() if galaxy.holds_sun]
    tree = GalaxyTreeExtension(
        (GALAXY_LIST, *(catalogue.source for catalogue in found)),
        parents,
        systems,
        (GALAXY_LIST.catalogue, GALAXY_LIST.release, home),
        prepared.nuclei.counts,
        clouds={name.lower(): key for name, key in CLOUD_HOSTS.items()},
        links=nebula_ingest.links(found),
    )
    run.extend(tree)
    return tree


def items(prepared: Prepared) -> pa.Table:
    """The rows of the Wikidata pass for the objects of the catalogues, after
    `add_passes`, which keys the central black holes."""
    holes = [c.items for c in prepared.catalogues if isinstance(c, BlackHoles)]
    return pa.concat_tables([prepared.items, *holes])


def _first_of_each_item(tables: list[pa.Table]) -> pa.Table:
    """The rows of the items, an item once: its object of the first family
    that has one."""
    rows = pa.concat_tables([ITEM_SCHEMA.empty_table(), *tables])
    ids = rows["catalogue_id"].to_pylist()
    first = sorted({qid: at for at, qid in reversed(list(enumerate(ids)))}.values())
    if len(first) < len(ids):
        logger.info(
            "Wikidata: %d items reach objects of two families; each keeps the first",
            len(ids) - len(first),
        )
    return rows.take(np.array(first, np.int64))
