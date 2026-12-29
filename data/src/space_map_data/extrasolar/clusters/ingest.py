"""The passes of the star-cluster catalogues, in their order.

The globular clusters come first (Baumgardt, then Baumgardt's massive
clusters of the Local Group, the Local Volume Database, Harris). Then come
the open clusters and moving groups (Hunt & Reffert, MOCAdb, UCC), the OB
associations (Quintana, Wright), the clusters and associations of the
Magellanic Clouds (Bica 2020, then Bica 2008) and the globular clusters of
M 31 (the Revised Bologna Catalogue, then Huxor et al. 2014's of its outer
halo). The first catalogue of a cluster mints its ID and gives its
position. The catalogues of one ingest share one matcher, so each call
gives new catalogues. `match` matches all of them before the passes, and
`member_parents` links the member stars of all of them after.
"""

from collections.abc import Mapping, Sequence

from space_map_data.extrasolar.clusters.baumgardt import Baumgardt
from space_map_data.extrasolar.clusters.baumgardt_lg import BaumgardtLocalGroup
from space_map_data.extrasolar.clusters.bica import Bica2008, Bica2020
from space_map_data.extrasolar.clusters.bologna import Bologna
from space_map_data.extrasolar.clusters.harris import Harris
from space_map_data.extrasolar.clusters.hunt_reffert import HuntReffert
from space_map_data.extrasolar.clusters.huxor import Huxor
from space_map_data.extrasolar.clusters.lvdb_gc import LvdbClusters
from space_map_data.extrasolar.clusters.match import ClusterMatcher
from space_map_data.extrasolar.clusters.members import parents
from space_map_data.extrasolar.clusters.mocadb import Mocadb
from space_map_data.extrasolar.clusters.ob_associations import Quintana, Wright
from space_map_data.extrasolar.clusters.rows import ClusterCatalogue
from space_map_data.extrasolar.clusters.ucc import Ucc
from space_map_data.extrasolar.galaxies.idents import Idents
from space_map_data.extrasolar.galaxies.tree import Parents


def catalogues() -> tuple[ClusterCatalogue, ...]:
    matcher = ClusterMatcher()
    return (
        Baumgardt(matcher=matcher),
        BaumgardtLocalGroup(matcher=matcher),
        LvdbClusters(matcher=matcher),
        Harris(matcher=matcher),
        HuntReffert(matcher=matcher),
        Mocadb(matcher=matcher),
        Ucc(matcher=matcher),
        Quintana(matcher=matcher),
        Wright(matcher=matcher),
        Bica2020(matcher=matcher),
        Bica2008(matcher=matcher),
        Bologna(matcher=matcher),
        Huxor(matcher=matcher),
    )


def match(found: Sequence[object], idents: Mapping[frozenset[str], Idents]) -> None:
    """Match the rows of the cluster catalogues among `found`, in pass order,
    with the SIMBAD identifiers of their families."""
    for catalogue in found:
        if isinstance(catalogue, ClusterCatalogue):
            catalogue.match(idents[catalogue.families])


def member_parents(found: Sequence[object]) -> list[Parents]:
    """The members of the cluster catalogues among `found`, one link per
    star. It runs after every pass, so the matcher knows every cluster."""
    lists = [
        members
        for catalogue in found
        if isinstance(catalogue, ClusterCatalogue)
        for members in catalogue.members()
    ]
    return [parents(lists)] if lists else []
