"""Tests for the matching of star clusters across catalogues."""

import logging

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.clusters.match import (
    CLAIM,
    MIN_RADIUS,
    NAME,
    NEW,
    POSITION,
    Astrometry,
    ClusterMatcher,
)
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.sources import lvdb, lvg
from space_map_data.extrasolar.tables import CROSS_ID

FIRST, SECOND, THIRD = ("first", "1"), ("second", "1"), ("third", "1")


def clusters(*rows: dict) -> Astrometry:
    """One row per dict; a value not given is unknown."""

    def column(name: str, default=np.nan) -> np.ndarray:
        return np.array([row.get(name, default) for row in rows], float)

    # Filled one by one: numpy would make the tuples a second axis.
    host = np.empty(len(rows), object)
    for at, row in enumerate(rows):
        host[at] = row.get("host")

    return Astrometry(
        column("ra"),
        column("dec"),
        column("radius"),
        column("parallax"),
        column("parallax_error"),
        column("pmra"),
        column("pmra_error"),
        column("pmdec"),
        column("pmdec_error"),
        np.array([row.get("association", False) for row in rows], bool),
        np.array([row.get("moving_group", False) for row in rows], bool),
        np.array([row.get("globular", False) for row in rows], bool),
        host,
        column("min_radius", MIN_RADIUS),
    )


def match(
    matcher: ClusterMatcher,
    catalogue: tuple[str, str],
    rows: list[dict],
):
    return matcher.match(
        catalogue,
        [row["id"] for row in rows],
        pa.array([row.get("names", []) for row in rows], pa.list_(pa.string())),
        np.array([row.get("oid", 0) for row in rows], np.int64),
        [row.get("claim") for row in rows],
        clusters(*rows),
        np.array([row.get("star", False) for row in rows], bool),
    )


PLEIADES = {
    "id": "Melotte_22",
    "names": ["Melotte_22", "Pleiades", "M45"],
    "ra": 56.68,
    "dec": 24.11,
    "radius": 1.15,
    "parallax": 7.36,
    "parallax_error": 0.01,
    "pmra": 19.96,
    "pmra_error": 0.03,
    "pmdec": -45.44,
    "pmdec_error": 0.03,
}


class TestNames:
    """Claims and names come before positions."""

    def test_a_name_in_another_spelling(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        found = match(
            matcher, SECOND, [{"id": "x", "names": ["Melotte 22"], "ra": 57, "dec": 24}]
        )
        assert found.how.tolist() == [NAME]
        assert found.claims == [(*FIRST, "Melotte_22")]

    def test_a_simbad_object(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [{**PLEIADES, "oid": 7}])
        found = match(
            matcher,
            SECOND,
            [{"id": "x", "names": ["Cl 1"], "oid": 7, "ra": 56.7, "dec": 24.1}],
        )
        assert found.how.tolist() == [NAME]
        assert not found.foreign_oid.any()

    def test_a_claim_reaches_a_cluster_by_any_of_its_ids(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        match(matcher, SECOND, [{**PLEIADES, "id": "pleiades"}])
        found = match(
            matcher,
            THIRD,
            [{"id": "PLE", "claim": (*SECOND, "pleiades"), "ra": 60.0, "dec": 24.0}],
        )
        assert found.how.tolist() == [CLAIM]
        assert found.claims == [(*FIRST, "Melotte_22")]

    def test_names_that_reach_two_clusters_go_by_position(self):
        matcher = ClusterMatcher()
        other = {"id": "HSC_1288", "names": ["HSC_1288", "Pleiades"], "ra": 58.0}
        match(matcher, FIRST, [PLEIADES, {**other, "dec": 23.0, "radius": 0.5}])
        found = match(
            matcher,
            SECOND,
            [{**PLEIADES, "id": "pleiades", "names": ["Pleiades"], "ra": 56.8}],
        )
        assert found.conflict.tolist() == [True]
        assert found.how.tolist() == [POSITION]
        assert found.claims == [(*FIRST, "Melotte_22")]

    def test_a_name_far_away_is_another_cluster(self):
        matcher = ClusterMatcher()
        match(
            matcher,
            FIRST,
            [{"id": "Gran_3", "names": ["Gran 3"], "ra": 256.25, "dec": 0}],
        )
        found = match(
            matcher,
            SECOND,
            [{"id": "Gran_3", "names": ["Gran_3"], "ra": 279.0, "dec": 0.0}],
        )
        assert found.how.tolist() == [NEW]
        assert found.conflict.tolist() == [True]

    def test_a_row_of_a_globular_cluster(self):
        matcher = ClusterMatcher()
        pal_5 = {"id": "Pal_5", "names": ["Pal 5"], "ra": 229.0, "dec": -0.1}
        match(matcher, FIRST, [{**pal_5, "globular": True}])
        found = match(
            matcher,
            SECOND,
            [{**pal_5, "id": "PAL5"}, {"id": "x", "ra": 10.0, "dec": 0.0}],
        )
        assert found.how.tolist() == [NAME, NEW]
        assert matcher.kinds(found.cluster)[0].tolist() == [True, False]

    def test_a_moving_group_claims_a_globular_cluster_only_nearby(self):
        matcher = ClusterMatcher()
        pal = {"ra": 172.32, "dec": 28.97, "pmra": -0.46, "pmdec": -0.29}
        pal_4 = {**pal, "id": "Pal_4", "names": ["Pal 4"], "globular": True}
        pal_5 = {**pal_4, "id": "Pal_5", "names": ["Pal 5"], "ra": 229.02}
        match(matcher, FIRST, [pal_4, pal_5])
        match(matcher, SECOND, [{**pal_4, "id": "Pal_4"}, {**pal_5, "id": "Pal_5"}])
        uma = {
            "id": "UMA",
            "names": ["UMa moving group", "Pal 4"],
            "claim": (*SECOND, "Pal_4"),
            "ra": 187.32,
            "dec": 55.26,
            "pmra": 106.26,
            "pmdec": -3.84,
            "moving_group": True,
        }
        own = {**pal_5, "id": "PAL5", "claim": (*SECOND, "Pal_5"), "globular": False}
        found = match(matcher, THIRD, [uma, {**own, "moving_group": True}])
        assert found.how.tolist() == [NEW, CLAIM]
        assert found.conflict.tolist() == [True, False]

    def test_the_row_that_the_cluster_names_first_wins(self):
        matcher = ClusterMatcher()
        match(
            matcher,
            FIRST,
            [{"id": "Lynga_7", "names": ["Lynga 7"], "ra": 242.8, "dec": 0}],
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "HSC_1", "names": ["HSC 1", "Lynga 7"], "ra": 242.8, "dec": 0},
                {"id": "Lynga_7", "names": ["Lynga_7"], "ra": 242.81, "dec": 0},
            ],
        )
        assert found.how.tolist() == [NEW, NAME]
        assert found.conflict.tolist() == [True, False]


class TestPosition:
    """Rows that no name links match by position, parallax and motion."""

    def test_inside_the_radius_with_the_same_motion(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        row = {**PLEIADES, "id": "x", "names": [], "ra": 57.0, "pmra": 20.1}
        found = match(matcher, SECOND, [row])
        assert found.how.tolist() == [POSITION]

    def test_another_parallax_is_another_cluster(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        row = {**PLEIADES, "id": "x", "names": [], "parallax": 2.0}
        assert match(matcher, SECOND, [row]).how.tolist() == [NEW]

    def test_outside_both_radii(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        row = {**PLEIADES, "id": "x", "names": [], "ra": 59.5, "radius": 0.1}
        assert match(matcher, SECOND, [row]).how.tolist() == [NEW]

    def test_an_association_never_matches_a_cluster(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        row = {**PLEIADES, "id": "Per OB3", "names": [], "association": True}
        assert match(matcher, SECOND, [row]).how.tolist() == [NEW]

    def test_a_globular_cluster_never_matches_a_moving_group(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [{**PLEIADES, "moving_group": True}])
        row = {**PLEIADES, "id": "x", "names": [], "globular": True}
        assert match(matcher, SECOND, [row]).how.tolist() == [NEW]

    def test_without_motion_each_is_within_the_other_s_radius(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10.0, "dec": 0.0, "radius": 4.0}])
        far = {"id": "b", "ra": 12.0, "dec": 0.0, "radius": 0.1}
        near = {"id": "c", "ra": 10.05, "dec": 0.0, "radius": 0.1}
        found = match(matcher, SECOND, [far, near])
        assert found.how.tolist() == [NEW, POSITION]

    def test_a_cluster_of_another_galaxy_has_a_smaller_radius(self):
        matcher = ClusterMatcher()
        floor = 0.1 / 60
        match(
            matcher, FIRST, [{"id": "a", "ra": 10.0, "dec": 0.0, "min_radius": floor}]
        )
        # 0.3′ away: within MIN_RADIUS, outside the smaller radius.
        row = {"id": "b", "ra": 10.005, "dec": 0.0, "min_radius": floor}
        assert match(matcher, SECOND, [row]).how.tolist() == [NEW]

    def test_a_name_clash_takes_the_milky_way_s_radius(self):
        matcher = ClusterMatcher()
        floor = 0.5 / 60
        given = {"id": "NGC_2136", "names": ["NGC 2136"], "dec": -69.5}
        match(matcher, FIRST, [{**given, "ra": 88.24, "min_radius": floor}])
        # 5′ off: under CLASH_RADII of MIN_RADIUS, over that of its own.
        found = match(matcher, SECOND, [{**given, "ra": 88.49, "min_radius": floor}])
        assert found.how.tolist() == [NAME]

    def test_a_cluster_takes_one_row_of_a_catalogue(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [PLEIADES])
        rows = [
            {**PLEIADES, "id": "near", "names": [], "ra": 56.7},
            {**PLEIADES, "id": "farther", "names": [], "ra": 57.2},
        ]
        assert match(matcher, SECOND, rows).how.tolist() == [POSITION, NEW]


class TestSimbadLinks:
    """A SIMBAD object that two clusters share links neither."""

    def test_an_object_of_an_earlier_cluster(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [{**PLEIADES, "oid": 7}])
        row = {"id": "x", "names": [], "oid": 7, "ra": 200.0, "dec": -40.0}
        found = match(matcher, SECOND, [row])
        assert found.how.tolist() == [NEW]
        assert found.foreign_oid.tolist() == [True]

    def test_an_object_of_two_rows_of_a_catalogue(self):
        rows = [
            {"id": "a", "oid": 7, "ra": 10.0, "dec": 0.0},
            {"id": "b", "oid": 7, "ra": 50.0, "dec": 0.0},
        ]
        found = match(ClusterMatcher(), FIRST, rows)
        assert found.foreign_oid.tolist() == [True, True]


# The id of a galaxy row that hosts no cluster.
OTHER = ("ned-lvs", "name", "x")
CRATER = {"id": "Crater", "names": ["Crater"], "ra": 174.06875, "dec": -10.877}
M31 = ("lvdb", "key", "m_031")
# The Bologna Catalogue's MGC1, which LVG lists as the galaxy Bol520.
MGC1 = {
    "id": "MGC1",
    "names": ["MGC1"],
    "ra": 12.6769125,
    "dec": 32.9163278,
    "globular": True,
    "host": M31,
    "min_radius": 0.1 / 60,
}
# LVG's Bol520, 0.77″ from MGC1.
BOL520 = (12.6766667, 32.9163889)


def see_m31(matcher: ClusterMatcher) -> None:
    """Show the matcher LVDB's row of M 31, the host of MGC1."""
    names = pa.array([["m_031", "M 31"]], pa.list_(pa.string()))
    matcher.holds(names, [M31], np.array([10.6847]), np.array([41.2690]))


class TestHolds:
    """A row of another kind of catalogue that names a cluster and sits in it."""

    def test_a_name_of_a_cluster_that_the_row_sits_in(self):
        matcher = ClusterMatcher()
        crater = {"id": "Crater", "names": ["Crater"], "ra": 174.06875, "dec": -10.877}
        match(matcher, FIRST, [PLEIADES, crater])
        names = pa.array(
            [["Crater"], ["Crater"], ["Pleiades"], ["M 31"], ["Melotte 22", "M45"]],
            pa.list_(pa.string()),
        )
        # 11″ from Crater, 2′ from it, 0.5° inside the Pleiades, at Crater.
        ra = np.array([174.0658, 174.0688, 57.18, 174.06875, 56.68])
        dec = np.array([-10.8778, -10.844, 24.11, -10.877, 24.11])
        held = matcher.holds(names, [OTHER] * 5, ra, dec)
        assert held.tolist() == [True, False, True, False, True]

    def test_an_association_holds_nothing(self):
        # The Carina dwarf sits 1° from the centre of an association of its
        # constellation's name.
        matcher = ClusterMatcher()
        carina = {
            "id": "Carina",
            "names": ["Carina"],
            "ra": 101.4,
            "dec": -51.0,
            "radius": 3.0,
            "association": True,
        }
        match(matcher, FIRST, [carina])
        names = pa.array([["Carina"]], pa.list_(pa.string()))
        held = matcher.holds(names, [OTHER], np.array([100.4]), np.array([-50.97]))
        assert held.tolist() == [False]

    def test_a_cluster_that_mints_nothing_holds_nothing(self):
        # SIMBAD calls the cluster's one row a star, so it mints nothing.
        matcher = ClusterMatcher()
        match(matcher, FIRST, [{**CRATER, "star": True}])
        names = pa.array([["Crater"]], pa.list_(pa.string()))
        held = matcher.holds(names, [OTHER], np.array([174.0658]), np.array([-10.8778]))
        assert held.tolist() == [False]

    def test_a_nucleus_named_as_its_galaxy_holds_none_of_its_rows(self):
        # A catalogue of Fornax's clusters lists its nucleus as "Fornax", and
        # an LMC cluster keeps its own name.
        fornax = ("lvdb", "key", "fornax_1")
        lmc = ("lvdb", "key", "lmc")
        matcher = ClusterMatcher()
        nucleus = {"id": "Fornax", "names": ["Fornax"], "ra": 39.99, "dec": -34.45}
        ngc_1775 = {"id": "NGC 1775", "names": ["NGC 1775"], "ra": 74.78, "dec": -66.0}
        match(matcher, FIRST, [nucleus | {"host": fornax}, ngc_1775 | {"host": lmc}])
        rows = [(["fornax_1", "Fornax"], fornax), (["LMC"], lmc)]
        names = pa.array([n for n, _ in rows], pa.list_(pa.string()))
        ra, dec = np.array([39.99, 80.89]), np.array([-34.45, -69.76])
        assert matcher.holds(names, [o for _, o in rows], ra, dec).tolist() == [
            False,
            False,
        ]
        # Another catalogue's rows of Fornax, seen later, and of the cluster.
        names = pa.array([["Fornax"], ["NGC 1775"]], pa.list_(pa.string()))
        ra, dec = np.array([39.99, 74.78]), np.array([-34.45, -66.0])
        assert matcher.holds(names, [OTHER, OTHER], ra, dec).tolist() == [False, True]

    def test_a_row_on_a_globular_cluster_whatever_its_name(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [MGC1, {**CRATER, "id": "Open", "names": ["Open"]}])
        see_m31(matcher)
        names = pa.array([["Bol520"], ["Bol520"], ["X"]], pa.list_(pa.string()))
        # Bol520; 3″ from MGC1; 1″ from a cluster that is not globular.
        ra = np.array([BOL520[0], 12.6766667, 174.06875])
        dec = np.array([BOL520[1], 32.9171611, -10.8767])
        held = matcher.holds(names, [OTHER] * 3, ra, dec)
        assert held.tolist() == [True, False, False]

    def test_a_globular_cluster_of_a_host_not_seen_holds_no_row_by_position(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [MGC1])
        names = pa.array([["Bol520"]], pa.list_(pa.string()))
        ra, dec = np.array([BOL520[0]]), np.array([BOL520[1]])
        assert matcher.holds(names, [OTHER], ra, dec).tolist() == [False]
        see_m31(matcher)
        assert matcher.holds(names, [OTHER], ra, dec).tolist() == [True]

    def test_a_row_with_no_position_holds_nothing(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [MGC1])
        see_m31(matcher)
        names = pa.array([["X"], ["Bol520"]], pa.list_(pa.string()))
        ra, dec = np.array([np.nan, BOL520[0]]), np.array([np.nan, BOL520[1]])
        assert matcher.holds(names, [OTHER] * 2, ra, dec).tolist() == [False, True]

    def test_a_nucleus_holds_no_row_by_position(self):
        # KKs 58's nuclear cluster sits on the centre of its galaxy, which
        # another catalogue names otherwise.
        kks_58 = ("lvdb", "key", "kks_58")
        matcher = ClusterMatcher()
        nucleus = {**MGC1, "id": "kks_58-nsc", "names": ["kks_58-nsc"]}
        match(matcher, FIRST, [nucleus | {"host": kks_58}])
        ra, dec = np.array([MGC1["ra"]]), np.array([MGC1["dec"]])
        names = pa.array([["kks_58", "KKs 58"]], pa.list_(pa.string()))
        assert matcher.holds(names, [kks_58], ra, dec).tolist() == [False]
        names = pa.array([["[KK2000] 58"]], pa.list_(pa.string()))
        assert matcher.holds(names, [OTHER], ra, dec).tolist() == [False]


SIMBAD = {"catalogue": "simbad", "release": "oid", "catalogue_id": "1"}


def galaxy_rows(rows: list[dict]) -> pa.Table:
    """Galaxy rows at Crater unless placed elsewhere."""
    return pa.table(
        {
            "catalogue_id": [row["id"] for row in rows],
            "name": [row.get("name", row["id"]) for row in rows],
            "match_ra": [row.get("ra", 174.0658) for row in rows],
            "match_dec": [row.get("dec", -10.8778) for row in rows],
            "claims": pa.array([row.get("claims") for row in rows], pa.list_(CROSS_ID)),
            "links": pa.array([row.get("links") for row in rows], pa.list_(CROSS_ID)),
        }
    )


class TestOffClusters:
    """Galaxy rows that are a star cluster of the cluster catalogues."""

    def test_a_row_that_names_a_cluster_it_sits_in_mints_nothing(self, caplog):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [CRATER])
        pgc = {"catalogue": "pgc", "release": "leda", "catalogue_id": "5"}
        table = galaxy_rows(
            [
                {"id": "Crater"},
                {"id": "Crater 2", "ra": 177.31, "dec": -18.41},
                # SIMBAD links it to a galaxy, or it claims a PGC number.
                {"id": "CRATER", "name": "NGC 1", "links": [SIMBAD]},
                {"id": "Crater I", "claims": [pgc]},
            ]
        )
        gone: set[str] = set()
        with caplog.at_level(logging.WARNING):
            (kept,) = galaxy_ingest._off_clusters(lvg.SOURCE, [table], matcher, gone)
        assert kept["catalogue_id"].to_pylist() == ["Crater 2", "CRATER", "Crater I"]
        assert gone == {"lvg\tname\tCrater"}
        assert "lvg: 1 rows are a star cluster of the cluster catalogues" in caplog.text

    def test_a_row_on_a_globular_cluster_mints_nothing(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [MGC1])
        see_m31(matcher)
        table = galaxy_rows([{"id": "Bol520", "ra": BOL520[0], "dec": BOL520[1]}])
        gone: set[str] = set()
        (kept,) = galaxy_ingest._off_clusters(lvg.SOURCE, [table], matcher, gone)
        assert kept.num_rows == 0
        assert gone == {"lvg\tname\tBol520"}

    def test_a_claim_of_a_row_left_out_is_dropped(self):
        matcher = ClusterMatcher()
        match(matcher, FIRST, [CRATER])
        gone: set[str] = set()
        galaxy_ingest._off_clusters(
            lvdb.SOURCE, [galaxy_rows([{"id": "crater"}])], matcher, gone
        )
        crater = {"catalogue": "lvdb", "release": "key", "catalogue_id": "crater"}
        other = {"catalogue": "lvdb", "release": "key", "catalogue_id": "leo_1"}
        table = galaxy_rows(
            [
                # Its one claim goes, so the cluster that it names holds it.
                {"id": "Crater", "claims": [crater]},
                {"id": "Leo I", "ra": 152.1, "dec": 12.3, "claims": [crater, other]},
            ]
        )
        (kept,) = galaxy_ingest._off_clusters(lvg.SOURCE, [table], matcher, gone)
        assert kept["catalogue_id"].to_pylist() == ["Leo I"]
        assert kept["claims"].to_pylist() == [[other]]
