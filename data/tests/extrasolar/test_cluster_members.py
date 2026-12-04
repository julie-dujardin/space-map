"""Tests for the member stars of the star clusters."""

import zipfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.extrasolar.clusters import members
from space_map_data.extrasolar.clusters.baumgardt import GLOBULAR_CATALOGUES
from space_map_data.extrasolar.clusters.match import ClusterMatcher
from space_map_data.extrasolar.clusters.members import Members
from space_map_data.extrasolar.clusters.rows import astrometry
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.tables import POPULATION
from tests.extrasolar.conftest import GAIA, claim, gaia_rows, id_of, offset
from tests.extrasolar.test_distances import cds_file, readme
from tests.extrasolar.test_galaxy_tree import (  # noqa: F401 (fixture)
    CL,
    DEC,
    RA,
    clusters,
    parent_of,
    row_of,
    run_tree,
)

HUNT_REFFERT = ("hunt-reffert-clusters", "2024")
UCC = ("ucc", "260615")
HEADER = "# source_id\tra\tdec\tx\ty\tplx\tpmra\tpmdec\tplxe\tpmrae\tpmdece"
HEADER += "\tpmcorr\tg_mag\tbp_rp\tSigma\tqflag\tmemberprob"


def write_vasiliev_baumgardt(path: Path, files: dict[str, list[tuple[int, float]]]):
    """`clusters.zip` with a member file of (source_id, probability) rows for
    each name."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("!readme.txt", "Catalogues of stars in 170 clusters.\n")
        archive.writestr("catalogues/", "")
        for name, rows in files.items():
            lines = [HEADER]
            for source_id, probability in rows:
                values = ["  6.0", "-72.0"] + ["  0.1"] * 13 + [f"{probability:.5f}"]
                lines.append("\t".join([str(source_id), *values]))
            archive.writestr(f"catalogues/{name}.txt", "\n".join(lines) + "\n")


def matcher_of(
    names: dict[str, list[str]], catalogue: tuple[str, str] = ("baumgardt", "4")
) -> ClusterMatcher:
    """A matcher that knows one cluster of `catalogue` per key, by its
    names."""
    matcher = ClusterMatcher()
    n = len(names)
    matcher.match(
        catalogue,
        list(names),
        pa.array(list(names.values()), pa.list_(pa.string())),
        np.zeros(n, np.int64),
        [None] * n,
        astrometry(
            np.arange(n, dtype=float) * 10, np.zeros(n), np.full(n, 0.1), ["g"] * n
        ),
    )
    return matcher


def listed(
    name: str,
    clusters_: list[str],
    rows: list[tuple[int, int, float]],
    g_mag: list[float] | None = None,
):
    """Members of the clusters of one test catalogue: (cluster index,
    source_id, probability), with no G unless given."""
    return Members(
        name,
        [("cl", "1", c) for c in clusters_],
        np.array([r[0] for r in rows], np.int32),
        np.array([r[1] for r in rows], np.int64),
        np.array([r[2] for r in rows], float),
        np.full(len(rows), np.nan) if g_mag is None else np.array(g_mag, float),
    )


def links(parents) -> dict[str, str]:
    return {
        row["child"]["catalogue_id"]: row["parent"]["catalogue_id"]
        for row in parents.links.to_pylist()
    }


class TestReaders:
    """Each catalogue's members at its probability cut."""

    def test_hunt_reffert_keeps_the_kept_clusters(self, tmp_path):
        section = cds_file(
            tmp_path,
            "members.dat.gz",
            [("Name", "A20"), ("GaiaDR3", "I19"), ("Prob", "F6.4"), ("Gmag", "F7.4")],
            [
                {"Name": "Melotte_22", "GaiaDR3": 11, "Prob": 0.9, "Gmag": 2.9},
                {"Name": "Melotte_22", "GaiaDR3": 12, "Prob": 0.3},
                {"Name": "Bad_1", "GaiaDR3": 13, "Prob": 1.0},
                {"Name": "HSC_1288", "GaiaDR3": 11, "Prob": 0.5},
            ],
        )
        readme(tmp_path, section)
        found = members.hunt_reffert(HUNT_REFFERT, ["Melotte_22", "HSC_1288"], tmp_path)
        assert found.clusters == [
            (*HUNT_REFFERT, "Melotte_22"),
            (*HUNT_REFFERT, "HSC_1288"),
        ]
        assert found.source_id.tolist() == [11, 11]
        assert found.cluster.tolist() == [0, 1]
        assert found.probability.tolist() == pytest.approx([0.9, 0.5])
        assert found.g_mag.tolist() == pytest.approx([2.9, np.nan], nan_ok=True)

    def test_ucc_keys_by_name(self, tmp_path):
        path = tmp_path / "UCC_members.parquet"
        pq.write_table(
            pa.table(
                {
                    "name": ["pleiades", "pleiades", "asterism1"],
                    "Source": pa.array([21, 22, 23], pa.int64()),
                    "probs": [0.6, 0.49, 0.9],
                    "Gmag": [10.0, 11.0, 12.0],
                }
            ),
            path,
        )
        found = members.ucc(UCC, ["pleiades"], path)
        assert found.source_id.tolist() == [21]
        assert found.g_mag.tolist() == [10.0]
        assert found.clusters[found.cluster[0]] == (*UCC, "pleiades")

    def test_vasiliev_baumgardt_finds_the_cluster_by_its_file_name(self, tmp_path):
        path = tmp_path / "clusters.zip"
        write_vasiliev_baumgardt(
            path,
            {
                "NGC_104_47Tuc": [(31, 0.99), (32, 0.1)],
                "Terzan_5_11": [(33, 0.8)],
                "Nowhere_1": [(34, 1.0)],
            },
        )
        matcher = matcher_of({"NGC_104": ["NGC 104"], "Ter_5": ["Terzan 5", "Ter 5"]})
        found = members.vasiliev_baumgardt(matcher, GLOBULAR_CATALOGUES, path)
        assert found.clusters == [
            ("baumgardt", "4", "NGC_104"),
            ("baumgardt", "4", "Ter_5"),
        ]
        assert found.source_id.tolist() == [31, 33]
        assert found.cluster.tolist() == [0, 1]
        assert found.g_mag.tolist() == pytest.approx([0.1, 0.1])

    def test_an_open_cluster_of_the_same_name_does_not_count(self, tmp_path):
        path = tmp_path / "clusters.zip"
        write_vasiliev_baumgardt(path, {"NGC_6121_M_4": [(41, 0.9)]})
        matcher = matcher_of({"NGC_6121": ["NGC 6121", "M 4"]})
        # Far from the globular cluster, so a cluster of its own.
        matcher.match(
            ("ucc", "260615"),
            ["ngc6121"],
            pa.array([["NGC 6121"]], pa.list_(pa.string())),
            np.zeros(1, np.int64),
            [None],
            astrometry(np.array([200.0]), np.array([60.0]), np.array([0.1]), ["o"]),
        )
        found = members.vasiliev_baumgardt(matcher, GLOBULAR_CATALOGUES, path)
        assert found.clusters == [("baumgardt", "4", "NGC_6121")]

    def test_the_names_of_a_file(self):
        assert members.file_names("NGC_104_47Tuc") == [
            "NGC 104 47Tuc",
            "NGC 104",
            "104 47Tuc",
            "47Tuc",
        ]
        assert members.file_names("Ton2_Pismis26") == [
            "Ton2 Pismis26",
            "Ton2",
            "Pismis26",
        ]
        assert members.file_names("Crater") == ["Crater"]


class TestIntegratedMagnitude:
    """A cluster's G is the summed flux of its members."""

    def test_the_fluxes_add(self):
        found = listed(
            "one",
            ["a", "b", "c"],
            [(0, 1, 0.9), (0, 2, 0.9), (0, 3, 0.9), (1, 4, 0.9)],
            [10.0, 10.0, np.nan, 12.0],
        )
        assert found.integrated_mag().tolist() == pytest.approx(
            [10.0 - 2.5 * np.log10(2), 12.0, np.nan], nan_ok=True
        )


class TestParents:
    """A star in two lists links to the cluster of higher probability."""

    def test_the_higher_probability_wins(self):
        first = listed("first", ["a", "b"], [(0, 1, 0.6), (1, 2, 0.9)])
        second = listed("second", ["c"], [(0, 1, 0.8), (0, 2, 0.7), (0, 3, 0.5)])
        found = members.parents([first, second])
        assert links(found) == {"1": "c", "2": "b", "3": "c"}
        assert not found.fallback

    def test_a_tie_goes_to_the_first_list(self):
        first = listed("first", ["a"], [(0, 1, 0.7)])
        second = listed("second", ["b"], [(0, 1, 0.7)])
        assert links(members.parents([first, second])) == {"1": "a"}
        assert links(members.parents([second, first])) == {"1": "b"}

    def test_each_link_has_the_g_of_its_winning_listing(self):
        first = listed("first", ["a"], [(0, 1, 0.6), (0, 2, 0.9)], [14.0, 11.0])
        second = listed("second", ["b"], [(0, 1, 0.8)], [13.5])
        found = members.parents([first, second])
        assert found.mags is not None
        ids = [row["child"]["catalogue_id"] for row in found.links.to_pylist()]
        assert dict(zip(ids, found.mags.tolist())) == {"1": 13.5, "2": 11.0}

    def test_two_clusters_of_one_list(self):
        one = listed("one", ["a", "b"], [(0, 5, 0.55), (1, 5, 0.95)])
        assert links(members.parents([one])) == {"5": "b"}

    def test_the_child_is_a_gaia_dr3_id(self):
        found = members.parents([listed("one", ["a"], [(0, 4295806720, 0.9)])])
        (row,) = found.links.to_pylist()
        assert row["child"] == {
            "catalogue": "gaia",
            "release": "dr3",
            "catalogue_id": "4295806720",
        }
        assert row["parent"] == {"catalogue": "cl", "release": "1", "catalogue_id": "a"}


class TestRegistry:
    """A member's DR3 id finds its star's registry ID."""

    def test_members_get_their_cluster(self, root, run_tree):  # noqa: F811 (fixture)
        stars = gaia_rows(
            [
                {"id": i, "ra": p[0], "dec": p[1]}
                for i, p in ((11, offset(RA, DEC, 60.0, 0.0)), (12, (RA, DEC)))
            ]
        )
        found = clusters([{"id": "k", "distance": 100.0}, {"id": "j"}])
        given = members.parents(
            [
                listed("first", ["k", "j"], [(0, 11, 0.6), (1, 12, 0.9)]),
                listed("second", ["k"], [(0, 12, 0.95), (0, 99, 0.9)]),
            ]
        )
        result = run_tree([(GAIA, stars), (CL, found)], [given])
        k, j = id_of(root, CL, "k"), id_of(root, CL, "j")
        s11, s12 = id_of(root, GAIA, "11"), id_of(root, GAIA, "12")
        assert parent_of(root, s11) == k and parent_of(root, s12) == k
        assert row_of(root, POPULATION.slug, k)["members"] == sorted([s11, s12])
        assert row_of(root, POPULATION.slug, j)["members"] is None
        # Star 99 is in no registry row.
        assert "child without ID 1" in result.report

    def test_dr4_stars_link_by_their_dr3_claims(
        self,
        root,
        run_tree,  # noqa: F811 (fixture)
    ):
        dr4 = Source(
            "gaia", "gaia", "dr4", home=1, kind="star", supersedes=(members.GAIA_DR3,)
        )
        stars = gaia_rows(
            [
                {
                    "id": 4011,
                    "ra": RA,
                    "dec": DEC,
                    "claims": [claim(*members.GAIA_DR3, 11)],
                },
                {
                    "id": 4012,
                    "ra": RA + 0.1,
                    "dec": DEC,
                    "claims": [claim(*members.GAIA_DR3, 12)],
                },
            ]
        )
        found = clusters([{"id": "k", "distance": 100.0}])
        given = members.parents([listed("first", ["k"], [(0, 11, 0.6), (0, 12, 0.9)])])
        run_tree([(dr4, stars), (CL, found)], [given])
        k = id_of(root, CL, "k")
        s11, s12 = id_of(root, dr4, 4011), id_of(root, dr4, 4012)
        assert s11 and s12
        assert parent_of(root, s11) == k and parent_of(root, s12) == k
        assert row_of(root, POPULATION.slug, k)["members"] == sorted([s11, s12])
