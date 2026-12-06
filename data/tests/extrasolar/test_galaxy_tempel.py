"""Tempel 2017 groups and the AllWISE W1 of survey galaxies."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.cluster_match import GalaxyClusterMatcher
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents, spelling
from space_map_data.extrasolar.galaxies.sources import (
    allwise,
    clusters,
    desi,
    rows,
    sdss,
    tempel,
    tully,
)
from space_map_data.extrasolar.galaxies.sources.groups import (
    GROUP_KEY,
    Group,
    GroupCatalogue,
    Listing,
    Membership,
)
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.tree import CMB, HELIOCENTRIC
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    ALLWISE,
    GALAXY_GROUP,
    HECATE,
    METADATA,
    REDSHIFT,
)
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_clusters import abell_line, rows_of
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
from tests.extrasolar.test_lg_clusters import no_idents

# Heliocentric cz of the galaxies, km/s.
SPEED = 10_000.0
# (PGC, ra, dec, cz) of the HECATE galaxies.
GALAXIES = (
    (100, 10.00, 5.0, SPEED),
    (101, 10.01, 5.0, SPEED + 50),
    (102, 10.02, 5.0, SPEED + 100),
    (200, 20.00, 5.0, SPEED),
    (201, 20.01, 5.0, SPEED + 50),
    (202, 20.02, 5.0, SPEED + 100),
    (300, 30.00, 5.0, SPEED),
    (301, 30.01, 5.0, SPEED + 50),
)
PLACE = {pgc: (ra, dec, v / C) for pgc, ra, dec, v in GALAXIES}
GALAXY_HEADER = [
    "GalID",
    "GroupID",
    "Ngal",
    "Rank",
    "zobs",
    "e_zobs",
    "RAJ2000",
    "DEJ2000",
]
GROUP_HEADER = [
    "GroupID",
    "Ngal",
    "RAJ2000",
    "DEJ2000",
    "zcmb",
    "sig.v",
    "Rmax",
    "M200",
    "R200",
]


def tsv(path: Path, header: list[str], rows: Sequence[Sequence[object]]) -> None:
    """A VizieR ASU TSV file."""
    lines = [
        "#",
        "#   VizieR Astronomical Server",
        "#Table\tJ/A+A/602/A100/table1",
        "",
        "\t".join(header),
        "\t".join(" " for _ in header),
        "\t".join("------" for _ in header),
        *("\t".join(str(v) for v in row) for row in rows),
        "",
    ]
    path.write_text("\n".join(lines))


def member(galaxy: int, group: int, members: int, rank: int, pgc: int) -> list[object]:
    ra, dec, z = PLACE[pgc]
    return [galaxy, group, members, rank, z, 0.00002, ra, dec]


def cmb(pgc: int) -> float:
    ra, dec, z = PLACE[pgc]
    return float(
        cosmology.cmb_redshift(np.array([z]), np.array([ra]), np.array([dec]))[0]
    )


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    found = tmp_path / "tempel"
    found.mkdir()
    tsv(
        found / "galaxies.tsv",
        GALAXY_HEADER,
        [
            # Group 1: its brightest galaxy is PGC 100, which names a group.
            member(1, 1, 2, 1, 100),
            member(2, 1, 2, 2, 102),
            # Group 2: no listing lists its galaxies.
            member(3, 2, 3, 1, 200),
            member(4, 2, 3, 2, 201),
            member(5, 2, 3, 3, 202),
            # Group 3: a listing has its brightest galaxy alone.
            member(6, 3, 2, 1, 300),
            member(7, 3, 2, 2, 301),
        ],
    )
    tsv(
        found / "groups.tsv",
        GROUP_HEADER,
        [
            [1, 2, 10.01, 5.0, cmb(101), 120.0, 0.2, 5.0, 0.3],
            [2, 5, 20.01, 5.0, cmb(201), 150.0, 0.3, 9.0, 0.4],
            [3, 2, 30.005, 5.0, cmb(300), 90.0, 0.1, "", ""],
        ],
    )
    return found


def membership() -> Membership:
    """Galaxies 100 and 101 in group 100; 300 alone."""
    pgc = (100, 101, 300)
    return Membership(
        (
            lambda: Listing(
                tully.KT17_NAME,
                np.array(pgc, np.int64),
                np.array([100, 100, 300], np.int64),
                np.array([PLACE[p][0] for p in pgc]),
                np.array([PLACE[p][1] for p in pgc]),
                np.array([PLACE[p][2] * C for p in pgc]),
            ),
        )
    )


class TestReader:
    """VizieR's TSV and the decisions of each group."""

    def test_tsv(self, directory):
        groups = tempel.read_tsv(directory / "groups.tsv")
        assert groups["GroupID"].tolist() == [1, 2, 3]
        assert groups["sig.v"].tolist() == [120.0, 150.0, 90.0]
        assert np.isnan(groups["R200"][2])
        galaxies = tempel.read_galaxies(directory)
        assert galaxies.ids.tolist() == [1, 2, 3, 4, 5, 6, 7]
        assert galaxies.rank.tolist() == [1, 2, 1, 2, 3, 1, 2]

    def test_groups(self, directory):
        found = tempel.TempelGroups(membership(), directory).matched()
        # Galaxies 1 (PGC 100) and 6 (PGC 300) are listed.
        assert found.listed.tolist() == [True, False, False, False, False, True, False]
        assert found.joins.tolist() == [100, 0, 0]
        # Group 3 keeps one galaxy, so it mints nothing.
        assert found.own.tolist() == [False, True, False]

    def test_rows(self, directory):
        found = tempel.TempelGroups(membership(), directory)
        (table,) = found.batches(no_idents())
        assert table["catalogue_id"].to_pylist() == ["1", "2"]
        claims = table["claims"].to_pylist()
        assert claims[0] == [
            {"catalogue": GROUP_KEY[0], "release": GROUP_KEY[1], "catalogue_id": "100"}
        ]
        assert claims[1] is None
        # Group 1 stages at its group's dominant galaxy, group 2 at its centre.
        assert table["match_ra"].to_pylist() == [10.0, 20.01]
        assert table["z_frame"].to_pylist() == [CMB, CMB]
        assert table["mass"].to_pylist() == pytest.approx([5e12, 9e12])
        assert table["mass_definition"].to_pylist() == [tempel.M200] * 2
        assert table["radius"].to_pylist() == pytest.approx([3e5, 4e5])
        assert table["radius_definition"].to_pylist() == [tempel.R200] * 2

    def test_a_group_of_its_own_is_named_after_its_brightest_galaxy(self, directory):
        # SIMBAD has a galaxy 1″ from galaxy 3 (PGC 200), the brightest of
        # group 2, and one at galaxy 1, whose group joins KT17's.
        basic = pa.table(
            {
                "oid": pa.array([1, 2], pa.int64()),
                "main_id": ["LEDA  200", "NGC 1"],
                "otype": ["G", "G"],
                "ra": [20.0 + 1 / 3600, 10.0],
                "dec": [5.0, 5.0],
            }
        )
        idents = Idents.of(
            spelling(pa.array([], pa.string())),
            *(np.zeros(0, np.int64),) * 3,
            basic,
            np.zeros(0, np.int64),
        )
        (table,) = tempel.TempelGroups(membership(), directory).batches(idents)
        assert table["name"].to_pylist() == [None, "LEDA 200 Group"]
        (table,) = tempel.TempelGroups(membership(), directory).batches(no_idents())
        assert table["name"].to_pylist() == [None, None]

    def test_a_catalogue_whose_galaxies_are_all_listed(self, tmp_path):
        found = tmp_path / "tempel"
        found.mkdir()
        tsv(
            found / "galaxies.tsv",
            GALAXY_HEADER,
            [member(1, 1, 2, 1, 100), member(2, 1, 2, 2, 101)],
        )
        tsv(
            found / "groups.tsv",
            GROUP_HEADER,
            [[1, 2, 10.01, 5.0, cmb(101), 120.0, 0.2, 5.0, 0.3]],
        )
        (table,) = tempel.TempelGroups(membership(), found).batches(no_idents())
        assert table["name"].to_pylist() == [None]

    def test_a_group_is_named_after_its_own_brightest_galaxy(self, tmp_path):
        # Group 4's brightest galaxy (PGC 101) is in KT17's group 100, which
        # the larger group 1 joins, so group 4 is its own and PGC 200 names it.
        found = tmp_path / "tempel"
        found.mkdir()
        tsv(
            found / "galaxies.tsv",
            GALAXY_HEADER,
            [
                member(1, 1, 2, 1, 100),
                member(2, 1, 2, 2, 102),
                member(8, 4, 3, 1, 101),
                member(9, 4, 3, 2, 200),
                member(10, 4, 3, 3, 201),
            ],
        )
        tsv(
            found / "groups.tsv",
            GROUP_HEADER,
            [
                [1, 5, 10.01, 5.0, cmb(101), 120.0, 0.2, 5.0, 0.3],
                [4, 3, 15.0, 5.0, cmb(201), 150.0, 0.3, 9.0, 0.4],
            ],
        )
        basic = pa.table(
            {
                "oid": pa.array([1, 2], pa.int64()),
                "main_id": ["NGC 1", "LEDA  200"],
                "otype": ["G", "G"],
                "ra": [10.01, 20.0 + 1 / 3600],
                "dec": [5.0, 5.0],
            }
        )
        idents = Idents.of(
            spelling(pa.array([], pa.string())),
            *(np.zeros(0, np.int64),) * 3,
            basic,
            np.zeros(0, np.int64),
        )
        groups = tempel.TempelGroups(membership(), found)
        assert groups.matched().joins.tolist() == [100, 0]
        (table,) = groups.batches(idents)
        assert table["name"].to_pylist() == [None, "LEDA 200 Group"]

    def test_a_survey_designation_names_no_group(self, directory):
        basic = pa.table(
            {
                "oid": pa.array([1], pa.int64()),
                "main_id": ["2MASX J01200240+0500000"],
                "otype": ["G"],
                "ra": [20.0 + 1 / 3600],
                "dec": [5.0],
            }
        )
        idents = Idents.of(
            spelling(pa.array([], pa.string())),
            *(np.zeros(0, np.int64),) * 3,
            basic,
            np.zeros(0, np.int64),
        )
        (table,) = tempel.TempelGroups(membership(), directory).batches(idents)
        assert table["name"].to_pylist() == [None, None]

    def test_parents(self, directory):
        (given,) = tempel.TempelGroups(membership(), directory).parents()
        links = {
            row["child"]["catalogue_id"]: (
                row["parent"]["catalogue"],
                row["parent"]["catalogue_id"],
            )
            for row in given.links.to_pylist()
        }
        # Listed galaxies take no Tempel group, and group 3 mints nothing.
        assert links == {
            "2": (GROUP_KEY[0], "100"),
            "3": (tempel.TEMPEL_KEY[0], "2"),
            "4": (tempel.TEMPEL_KEY[0], "2"),
            "5": (tempel.TEMPEL_KEY[0], "2"),
        }
        assert given.places is not None
        assert given.places["ra"].to_pylist() == [10.02, 20.0, 20.01, 20.02]

    def test_the_larger_group_joins(self):
        joins = tempel._one_per_key(
            np.array([100, 100, 0, 7], np.int64), np.array([3, 9, 4, 2])
        )
        assert joins.tolist() == [0, 100, 0, 7]


class TestIngest:
    """A Tempel group joins the group of its brightest galaxy or mints its
    own, its members link by place, and a cluster can be its group."""

    @pytest.fixture
    def ingested(self, root, backup, tmp_path, directory):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [hecate_line(pgc, ra, dec, v) for pgc, ra, dec, v in GALAXIES],
        )
        abell_dir = tmp_path / "abell"
        abell_dir.mkdir()
        write_gz(
            abell_dir / "table3.dat.gz",
            [abell_line(20, "01 20.0", "+05 00", cmb(201), 50)],
        )
        write_gz(abell_dir / "table4.dat.gz", [])
        write_gz(abell_dir / "table5.dat.gz", [])
        given = membership()
        groups = GroupCatalogue(
            given,
            tully.KT17_NAME,
            tully.KT17_SOURCE,
            lambda: [
                Group(100, 2, 10.005, 5.0, SPEED + 25, HELIOCENTRIC),
                Group(300, 1, 30.0, 5.0, SPEED, HELIOCENTRIC),
            ],
        )
        tempel_groups = tempel.TempelGroups(given, directory)
        cluster_catalogues = clusters.GalaxyClusters(
            given,
            (groups,),
            ((clusters.ABELL_SOURCE, partial(clusters.read_abell, abell_dir)),),
            tempel_groups,
        ).catalogues()
        catalogues = (Hecate(hecate_dir), groups, tempel_groups, *cluster_catalogues)
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: no_idents(), galaxies={}
                ),
            )
            tree.flow = lambda: NO_FLOW
            run.commit()
        meta = {row["id"]: row for row in table_rows(root, METADATA.slug).to_pylist()}
        groups = {
            row["id"]: row for row in table_rows(root, GALAXY_GROUP.slug).to_pylist()
        }
        redshift = {
            row["id"]: row for row in table_rows(root, REDSHIFT.slug).to_pylist()
        }
        galaxy = {pgc: id_of(root, catalogues[0].source, pgc) for pgc, *_ in GALAXIES}
        return meta, groups, redshift, galaxy

    def test_a_group_joins_the_group_of_its_brightest_galaxy(self, root, ingested):
        meta, _, _, galaxy = ingested
        group = id_of(root, tully.KT17_SOURCE, 100)
        assert id_of(root, tempel.SOURCE, 1) == group
        # 100 and 101 by the listing, 102 by Tempel at its place.
        for pgc in (100, 101, 102):
            assert meta[galaxy[pgc]]["parent"] == group

    def test_members_link_by_place(self, root, ingested):
        _, groups, redshift, galaxy = ingested
        group = id_of(root, tempel.SOURCE, 2)
        assert sorted(groups[group]["members"]) == sorted(
            galaxy[pgc] for pgc in (200, 201, 202)
        )
        assert groups[group]["mass_definition"] == tempel.M200
        assert redshift[galaxy[201]]["adopted_method"] == "group-redshift"

    def test_a_cluster_is_the_tempel_group(self, root, ingested):
        assert id_of(root, clusters.ABELL_SOURCE, "ACO 20") == id_of(
            root, tempel.SOURCE, 2
        )

    def test_a_group_with_one_galaxy_left_mints_nothing(self, root, ingested):
        meta, _, _, galaxy = ingested
        assert id_of(root, tempel.SOURCE, 3) == 0
        assert meta[galaxy[301]]["parent"] is None


@dataclass
class Fixed:
    """A catalogue of given pass rows."""

    source: Source
    table: pa.Table
    families: frozenset[str] = GALAXY_FAMILIES

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents) -> list[pa.Table]:
        return [self.table]

    def parents(self) -> list:
        return []


def rows_of_sdss(found: list[tuple[str, float, float]], z: float) -> pa.Table:
    """SDSS pass rows: (SPECOBJID, ra, dec) at redshift `z`."""
    n = len(found)
    return rows.staged(
        sdss.SOURCE,
        {
            "catalogue_id": [given[0] for given in found],
            "mint": np.ones(n, bool),
            "match_ra": [given[1] for given in found],
            "match_dec": [given[2] for given in found],
            "match_error": np.full(n, desi.MATCH_ERROR),
            "match_z": np.full(n, z),
            "class": [rows.GALAXY_CLASS] * n,
            "ra": [given[1] for given in found],
            "dec": [given[2] for given in found],
            "z": np.full(n, z),
            "z_frame": [HELIOCENTRIC] * n,
        },
        None,
        None,
    )


ARCSEC = 1 / 3600
MATCH_SCHEMA = pa.schema(
    [
        ("n", pa.int64()),
        ("designation", pa.string()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("w1mpro", pa.float32()),
        ("w1sigmpro", pa.float32()),
        ("w1snr", pa.float32()),
        ("w1rchi2", pa.float32()),
        ("ext_flg", pa.int8()),
        ("cc_flags", pa.string()),
    ]
)


def source(n, name, ra, dec, mag=15.0, snr=20.0, rchi2=1.0, ext=0, flags="0000"):
    return (n, name, ra, dec, mag, 0.1, snr, rchi2, ext, flags)


def matches(rows: list[tuple]) -> pa.Table:
    return pa.table(
        {name: [row[at] for row in rows] for at, name in enumerate(MATCH_SCHEMA.names)},
        schema=MATCH_SCHEMA,
    )


class TestAllwise:
    """The nearest AllWISE source of each galaxy and its W1."""

    def test_nearest_source_within_the_radius(self):
        ra = np.array([10.0, 10.0 + 10 * ARCSEC, 20.0])
        dec = np.zeros(3)
        found = allwise.nearest(
            matches(
                [
                    source(0, "A", 10.0, 0.5 * ARCSEC),
                    source(0, "B", 10.0, 2.0 * ARCSEC),
                    # Past the radius.
                    source(2, "C", 20.0, 3.5 * ARCSEC),
                ]
            ),
            ra,
            dec,
        )
        assert found["n"].to_pylist() == [0]
        assert found["designation"].to_pylist() == ["A"]
        assert found["separation"].to_pylist() == pytest.approx([0.5])

    def test_a_source_goes_to_its_nearest_galaxy(self):
        ra, dec = np.array([10.0, 10.0]), np.array([0.0, 2.0 * ARCSEC])
        found = allwise.nearest(
            matches(
                [
                    source(0, "A", 10.0, 1.5 * ARCSEC),
                    source(1, "A", 10.0, 1.5 * ARCSEC),
                ]
            ),
            ra,
            dec,
        )
        assert found["n"].to_pylist() == [1]

    def test_a_source_nearer_another_galaxy_is_not_taken(self):
        ra, dec = np.array([10.0, 10.0]), np.array([0.0, 2.0 * ARCSEC])
        found = allwise.nearest(
            matches(
                [
                    # S is the nearest source of galaxy 0, but it is nearer 1.
                    source(0, "S", 10.0, 1.2 * ARCSEC),
                    source(1, "S", 10.0, 1.2 * ARCSEC),
                    source(1, "T", 10.0, 2.3 * ARCSEC),
                ]
            ),
            ra,
            dec,
        )
        assert found["designation"].to_pylist() == ["T"]

    def test_w1(self):
        found = matches(
            [
                # A point source: the profile fit, not partial.
                source(0, "A", 0, 0, mag=15.0),
                # Resolved by its extent flag or its fit.
                source(1, "B", 0, 0, mag=14.0, ext=1),
                source(2, "C", 0, 0, mag=13.0, rchi2=2.5),
                # Under S/N 3, and an artefact.
                source(3, "D", 0, 0, mag=17.5, snr=2.0),
                source(4, "E", 0, 0, flags="D000"),
            ]
        )
        mag, error, partial = allwise.w1(found)
        assert mag[:3].tolist() == pytest.approx([15.0, 14.0, 13.0])
        assert error[0] == pytest.approx(0.1)
        assert np.isnan(mag[3:]).all()
        assert partial[:3].tolist() == [False, True, True]

    def test_rows_claim_the_survey_spectra(self, tmp_path):
        positions = pa.table(
            {
                "catalogue": ["sdss", "sdss"],
                "release": ["specobjid", "specobjid"],
                "catalogue_id": ["11", "22"],
                "ra": [10.0, 20.0],
                "dec": [0.0, 0.0],
            },
            schema=allwise.UPLOAD_SCHEMA,
        )
        pq.write_table(positions, tmp_path / allwise.POSITIONS_FILE)
        (tmp_path / allwise.MATCHES_DIR).mkdir()
        pq.write_table(
            matches(
                [
                    source(0, "A", 10.0, 0.5 * ARCSEC),
                    source(1, "B", 20.0, 0.5 * ARCSEC, ext=1),
                ]
            ),
            tmp_path / allwise.MATCHES_DIR / "00000000-00000001.parquet",
        )
        (table,) = allwise.Allwise(tmp_path).batches(no_idents())
        assert table["claims"].to_pylist() == [
            [{"catalogue": "sdss", "release": "specobjid", "catalogue_id": "11"}],
            [{"catalogue": "sdss", "release": "specobjid", "catalogue_id": "22"}],
        ]
        assert table["match_ra"].to_pylist() == [10.0, 20.0]
        assert table["w1_partial"].to_pylist() == [False, True]
        assert not any(table["mint"].to_pylist())

    def test_a_download_in_progress(self, tmp_path, caplog):
        positions = pa.table(
            {
                "catalogue": ["sdss"],
                "release": ["specobjid"],
                "catalogue_id": ["11"],
                "ra": [10.0],
                "dec": [0.0],
            },
            schema=allwise.UPLOAD_SCHEMA,
        )
        pq.write_table(positions, tmp_path / allwise.POSITIONS_FILE)
        (tmp_path / allwise.MATCHES_DIR).mkdir()
        (tmp_path / allwise.MATCHES_DIR / "00000000-00000000.parquet.part").write_bytes(
            b"PAR1"
        )
        with caplog.at_level(logging.WARNING):
            assert allwise.Allwise(tmp_path).batches(no_idents()) == []
        assert "not complete" in caplog.text


class TestAllwiseIngest:
    """An AllWISE row adds its W1 to the galaxy of the SDSS spectrum that it
    claims, after the W1 of the other catalogues."""

    def test_no_permanent_pass_follows_one_that_is_not(self):
        permanent = [c.source.permanent for c in galaxy_ingest.catalogues()]
        assert permanent == sorted(permanent, reverse=True)

    def test_w1_order(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(100, 10.0, 5.0, SPEED, w1=12.0, major=0.2),
                hecate_line(101, 20.0, 5.0, SPEED),
            ],
        )
        positions = pa.table(
            {
                "catalogue": ["sdss"] * 2,
                "release": ["specobjid"] * 2,
                "catalogue_id": ["11", "22"],
                "ra": [10.0, 20.0],
                "dec": [5.0, 5.0],
            },
            schema=allwise.UPLOAD_SCHEMA,
        )
        allwise_dir = tmp_path / "allwise"
        (allwise_dir / allwise.MATCHES_DIR).mkdir(parents=True)
        pq.write_table(positions, allwise_dir / allwise.POSITIONS_FILE)
        pq.write_table(
            matches(
                [
                    source(0, "A", 10.0, 5.0, mag=14.0),
                    source(1, "B", 20.0, 5.0, mag=15.5),
                ]
            ),
            allwise_dir / allwise.MATCHES_DIR / "00000000-00000001.parquet",
        )
        spectra = rows_of_sdss([("11", 10.0, 5.0), ("22", 20.0, 5.0)], SPEED / C)
        catalogues = (
            Hecate(hecate_dir),
            Fixed(sdss.SOURCE, spectra),
            allwise.Allwise(allwise_dir),
        )
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: no_idents(), galaxies={}
                ),
            )
            tree.flow = lambda: NO_FLOW
            run.commit()
        redshift = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}
        first = redshift[id_of(root, sdss.SOURCE, 11)]
        second = redshift[id_of(root, sdss.SOURCE, 22)]
        # HECATE's W1 comes first; a galaxy with none takes AllWISE's.
        assert (first["w1_source"], first["w1_mag"]) == (HECATE, pytest.approx(12.0))
        assert (second["w1_source"], second["w1_mag"]) == (ALLWISE, pytest.approx(15.5))
        assert id_of(root, sdss.SOURCE, 22) == id_of(root, catalogues[0].source, 101)


class TestClusterTiers:
    """A cluster is a Tully group before it is a Tempel group."""

    def test_only_free_clusters_take_a_group(self):
        matcher = GalaxyClusterMatcher()
        matcher.match(
            "first",
            ("first", "1"),
            rows_of(["a", "b"], [10.0, 50.0], [0.0, 0.0], [0.02, 0.02], [1.0, 1.0]),
        )
        found = matcher.groups(
            np.array([7, 8]),
            np.array([10.01, 50.01]),
            np.zeros(2),
            np.array([0.02, 0.02]),
            np.array([90, 90]),
            free=np.array([False, True]),
        )
        assert found.tolist() == [0, 8]

    def test_another_group_inside_a_cluster_is_its_member(self, root, backup, tmp_path):
        # ACO 20 is KT17's group 100; Tempel group 2, of five galaxies that no
        # listing lists, is inside its R500 at its redshift.
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [hecate_line(pgc, ra, dec, v) for pgc, ra, dec, v in GALAXIES],
        )
        tempel_dir = tmp_path / "tempel"
        tempel_dir.mkdir()
        z = PLACE[101][2]
        tsv(
            tempel_dir / "galaxies.tsv",
            GALAXY_HEADER,
            [
                member(1, 1, 2, 1, 100),
                member(2, 1, 2, 2, 102),
                *(
                    [10 + at, 2, 5, at + 1, z, 0.00002, 10.10 + at / 100, 5.05]
                    for at in range(5)
                ),
                # Group 5, of two galaxies, is no cluster but is inside ACO 30.
                *(
                    [20 + at, 5, 2, at + 1, z, 0.00002, 30.02 + at / 100, 5.0]
                    for at in range(2)
                ),
            ],
        )
        tsv(
            tempel_dir / "groups.tsv",
            GROUP_HEADER,
            [
                [1, 2, 10.01, 5.0, cmb(101), 120.0, 0.2, 5.0, 0.3],
                [2, 5, 10.12, 5.05, cmb(101), 150.0, 0.3, 9.0, 0.4],
                [5, 2, 30.025, 5.0, cmb(101), 90.0, 0.1, 1.0, 0.2],
            ],
        )
        abell_dir = tmp_path / "abell"
        abell_dir.mkdir()
        write_gz(
            abell_dir / "table3.dat.gz",
            [
                abell_line(20, "00 40.0", "+05 00", cmb(101), 50),
                abell_line(30, "02 00.0", "+05 00", cmb(101), 50),
            ],
        )
        write_gz(abell_dir / "table4.dat.gz", [])
        write_gz(abell_dir / "table5.dat.gz", [])
        given = membership()
        groups = GroupCatalogue(
            given,
            tully.KT17_NAME,
            tully.KT17_SOURCE,
            lambda: [Group(100, 2, 10.005, 5.0, SPEED + 25, HELIOCENTRIC)],
        )
        tempel_groups = tempel.TempelGroups(given, tempel_dir)
        cluster_catalogues = clusters.GalaxyClusters(
            given,
            (groups,),
            ((clusters.ABELL_SOURCE, partial(clusters.read_abell, abell_dir)),),
            tempel_groups,
        ).catalogues()
        catalogues = (Hecate(hecate_dir), groups, tempel_groups, *cluster_catalogues)
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: no_idents(), galaxies={}
                ),
            )
            tree.flow = lambda: NO_FLOW
            run.commit()
        meta = {row["id"]: row for row in table_rows(root, METADATA.slug).to_pylist()}
        cluster = id_of(root, clusters.ABELL_SOURCE, "ACO 20")
        assert cluster == id_of(root, tully.KT17_SOURCE, 100)
        twin = id_of(root, tempel.SOURCE, 2)
        assert twin not in (0, cluster)
        assert meta[twin]["parent"] == cluster
        # A cluster that is no group takes its member groups too.
        assert meta[id_of(root, tempel.SOURCE, 5)]["parent"] == id_of(
            root, clusters.ABELL_SOURCE, "ACO 30"
        )

    def test_a_small_group_is_no_cluster(self, directory, monkeypatch):
        given = membership()
        found = clusters.GalaxyClusters(
            given, (), (), tempel.TempelGroups(given, directory)
        )
        # No Tully catalogue is given. Group 1 joins a Tully group, and group 3
        # mints nothing.
        _, places = found._group_places()
        assert [claim[2] for claim in places.claims] == ["2"]
        # Table 2 gives group 2 five galaxies: a cluster's member only.
        assert places.can_be.tolist() == [True]
        monkeypatch.setattr(clusters, "CLUSTER_MIN_MEMBERS", 6)
        _, places = found._group_places()
        assert places.can_be.tolist() == [False]
