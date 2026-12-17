"""The passes of the nebula catalogues, in their order.

The modern catalogues of one class each come first: HASH's planetary
nebulae, Green's supernova remnants, then the remnants of the Magellanic
Clouds and Bica's emission nebulae of the Clouds, the WISE H II regions,
Wang et al.'s molecular clouds, the reflection nebulae of van den Bergh, of
van den Bergh & Herbst and of Magakian, and Reipurth's Herbig-Haro objects.
Magakian's merged list comes after the two lists that it names, so its rows
claim their nebulae. The classic lists follow (Sharpless, RCW, LBN,
Cederblad, LDN, Barnard), then Dobashi's dark clouds, which reach south of
the Lynds and Barnard surveys. The nebulae of OpenNGC come last, so that
each NGC and IC nebula holds its designation. Each catalogue mints only
what the catalogues before it lack. The first catalogue of a nebula mints
its ID and gives its point and class.

The value catalogues (`values.py`) come after the passes and mint nothing.
The catalogues of one ingest share one matcher, so each call gives new
catalogues. `match` matches all of them before the passes; `part_parents`
and `links` read the matchers after.
"""

import logging
from collections.abc import Mapping, Sequence

import pyarrow as pa

from space_map_data.extrasolar.clusters.rows import ClusterCatalogue
from space_map_data.extrasolar.galaxies.idents import Idents
from space_map_data.extrasolar.galaxies.tree import Parents, parent_links
from space_map_data.extrasolar.nebulae import bica, magakian, remnants
from space_map_data.extrasolar.nebulae.barnard import Barnard
from space_map_data.extrasolar.nebulae.cederblad import Cederblad
from space_map_data.extrasolar.nebulae.clouds import Zucker2019, Zucker2020
from space_map_data.extrasolar.nebulae.distances import (
    CENTRAL_STAR,
    ILLUMINATING_STAR,
    IONISING_CLUSTER,
    PULSAR,
    Links,
)
from space_map_data.extrasolar.nebulae.dobashi import Dobashi
from space_map_data.extrasolar.nebulae.green import Green
from space_map_data.extrasolar.nebulae.hash import Hash
from space_map_data.extrasolar.nebulae.hii import Reid2019, Shen2025, ionising_clusters
from space_map_data.extrasolar.nebulae.lynds import LyndsBright, LyndsDark
from space_map_data.extrasolar.nebulae.match import Big, NebulaMatcher
from space_map_data.extrasolar.nebulae.openngc import OpenNgc
from space_map_data.extrasolar.nebulae.planetary import (
    Acker1992,
    Deng2026,
    Frew2016,
    Tylenda2003,
    central_stars,
)
from space_map_data.extrasolar.nebulae.rcw import Rcw
from space_map_data.extrasolar.nebulae.reipurth import Reipurth
from space_map_data.extrasolar.nebulae.remnants import SNRCAT_PATH, pulsars
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue
from space_map_data.extrasolar.nebulae.sharpless import Sharpless
from space_map_data.extrasolar.nebulae.values import NebulaValues
from space_map_data.extrasolar.nebulae.van_den_bergh import (
    VanDenBergh,
    VanDenBerghHerbst,
    illuminating_stars,
)
from space_map_data.extrasolar.nebulae.wang import Wang
from space_map_data.extrasolar.nebulae.wise import Wise
from space_map_data.extrasolar.tables import DISC_CLUSTER_SOURCES

logger = logging.getLogger(__name__)

# The parts of a nebula that get IDs of their own: the Veil's five NGC parts
# of the Cygnus Loop and IC 1340 (OpenNGC: "Bright knot in the Veil Nebula"),
# the Rosette's NGC 2238 and 2246, and the Eagle's IC 4703. Each name maps to
# a name of its whole.
PARTS = {
    "IC 1340": "Cygnus Loop",
    "NGC 6960": "Cygnus Loop",
    "NGC 6974": "Cygnus Loop",
    "NGC 6979": "Cygnus Loop",
    "NGC 6992": "Cygnus Loop",
    "NGC 6995": "Cygnus Loop",
    "NGC 2238": "Rosette",
    "NGC 2246": "Rosette",
    "IC 4703": "M 16",
}


def catalogues(
    parts: Mapping[str, str] = PARTS,
) -> tuple[NebulaCatalogue | NebulaValues, ...]:
    matcher = NebulaMatcher(parts)
    return (
        Hash(matcher=matcher, central_stars=True),
        Green(matcher=matcher, pulsars=SNRCAT_PATH),
        remnants.bozzetto(matcher),
        remnants.maggi(matcher),
        bica.bica_2020(matcher),
        bica.bica_2008(matcher),
        Wise(matcher=matcher),
        Wang(matcher=matcher),
        VanDenBergh(matcher=matcher),
        VanDenBerghHerbst(matcher=matcher),
        magakian.Magakian(matcher=matcher),
        Reipurth(matcher=matcher),
        Sharpless(matcher=matcher),
        Rcw(matcher=matcher),
        LyndsBright(matcher=matcher),
        Cederblad(matcher=matcher),
        LyndsDark(matcher=matcher),
        Barnard(matcher=matcher),
        Dobashi(matcher=matcher),
        OpenNgc(matcher=matcher),
        Reid2019(matcher=matcher),
        Shen2025(matcher=matcher),
        remnants.RanasingheLeahy2022(matcher=matcher),
        Zucker2020(matcher=matcher),
        Zucker2019(matcher=matcher),
        Frew2016(matcher=matcher),
        Deng2026(matcher=matcher),
        Tylenda2003(matcher=matcher),
        Acker1992(matcher=matcher),
    )


def _found(found: Sequence[object]) -> list[NebulaCatalogue]:
    return [c for c in found if isinstance(c, NebulaCatalogue)]


def match(found: Sequence[object], idents: Mapping[frozenset[str], Idents]) -> None:
    """Match the rows of the nebula catalogues among `found`, in pass order,
    with the SIMBAD identifiers of their families, and log the inventory."""
    nebulae = _found(found)
    for catalogue in nebulae:
        catalogue.match(idents[catalogue.families])
    for given in found:
        if isinstance(given, NebulaValues):
            given.match()
    for matcher in {id(c.matcher): c.matcher for c in nebulae}.values():
        for big in matcher.inventory():
            logger.info("nebula inventory: %s", describe(big))


def describe(big: Big) -> str:
    return (
        f"{'/'.join(big.first)} {big.name or ''}: {big.nebula_class},"
        f" {big.radius:.2f}° at ({big.ra:.3f}, {big.dec:.3f})"
    )


def part_parents(found: Sequence[object]) -> list[Parents]:
    """The whole of each part. It runs after every pass, so the matcher
    knows every nebula."""
    nebulae = _found(found)
    links = [
        parent_links(link.part[:2], [link.part[2]], link.whole[:2], [link.whole[2]])
        for matcher in {id(c.matcher): c.matcher for c in nebulae}.values()
        for link in matcher.part_links()
    ]
    return [Parents("nebula parts", pa.concat_tables(links))] if links else []


def links(found: Sequence[object]) -> list[Links]:
    """The IDs that the sources name in the Extended link columns: central
    stars, pulsars, illuminating stars and ionising clusters. It runs after
    every pass, so the matchers know every nebula and cluster."""
    disc = [
        c
        for c in found
        if isinstance(c, ClusterCatalogue) and c.source.name in DISC_CLUSTER_SOURCES
    ]
    given = []
    for c in found:
        if isinstance(c, Hash) and c.central_stars:
            given.append(Links(CENTRAL_STAR, "central stars", central_stars(c.matcher)))
        elif isinstance(c, Green) and c.pulsars is not None:
            given.append(Links(PULSAR, "SNRcat pulsars", pulsars(c.matcher, c.pulsars)))
        elif isinstance(c, VanDenBergh):
            stars = illuminating_stars(c.path)
            given.append(Links(ILLUMINATING_STAR, "van den Bergh stars", stars))
        elif isinstance(c, magakian.Magakian):
            stars = magakian.illuminating_stars(c.path)
            given.append(Links(ILLUMINATING_STAR, "Magakian stars", stars))
        elif isinstance(c, Wise) and disc:
            catalogues = [(d.source.catalogue, d.source.release) for d in disc]
            clusters = ionising_clusters(c.matcher, disc[0].matcher, catalogues)
            given.append(Links(IONISING_CLUSTER, "ionising clusters", clusters))
    return given
