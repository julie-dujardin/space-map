import csv
import gzip
import logging
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.galaxies.idents import (
    CLUSTER_FAMILIES,
    GALAXY_FAMILIES,
    PGC,
    SIMBAD_OID,
    Idents,
    group_parents,
    spelling,
)
from space_map_data.extrasolar.galaxies.sources import lvg, rows

TYPES = [("G", "G"), ("GiG", "G > GiG"), ("GlC", "Cl* > GlC"), ("*", "*")]
OBJECTS = [
    (1, "M 31", "G", ["M 31", "NGC 224", "LEDA 2557", "NAME Andromeda Galaxy"]),
    (2, "M 32", "GiG", ["M 32", "NGC 221", "LEDA 2555"]),
    (3, "NGC 104", "GlC", ["NGC 104", "NAME 47 Tuc"]),
    (4, "* alf Cen", "*", ["* alf Cen", "NAME Rigil Kentaurus"]),
    (5, "NAME LMC", "G", ["NAME LMC", "LEDA 17223"]),
    (6, "Cl Stock   23", "GlC", ["Cl Stock   23"]),
]
NAMES = pa.list_(pa.string())
# The names that the rows of the tests give.
WANTED = pa.array(
    ["MESSIER031", "NGC0224", "M 31", "PGC 2557", "NGC 221", "47 Tuc", "LMC"]
    + ["Rigil Kentaurus", "Nowhere 1", "Stock_23"]
)


def write(path: Path, header: list[str], rows: list[tuple]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


@pytest.fixture
def simbad(tmp_path: Path) -> Path:
    with (tmp_path / "otypedef.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["otype", "path"])
        writer.writerows(TYPES)
    write(
        tmp_path / "basic" / "00000001-00000010.csv.gz",
        ["main_id", "otype", "ra", "dec", "oid"],
        [(main, otype, 10.0 * oid, 1.0, oid) for oid, main, otype, _ in OBJECTS],
    )
    write(
        tmp_path / "ident" / "00000001-00000010.csv.gz",
        ["id", "oidref"],
        [(name, oid) for oid, _, _, names in OBJECTS for name in names],
    )
    return tmp_path


class TestSpelling:
    """Names compare without spaces, padding, NAME or long catalogue forms."""

    def test_spelling(self):
        given = {
            "MESSIER031": "M31",
            "NGC0224": "NGC224",
            "PGC 2557": "LEDA2557",
            "NAME Andromeda IV": "ANDROMEDAIV",
            "And IV": "ANDROMEDAIV",
            "ESO409-015": "ESO409-15",
            "ESO 287- G 042": "ESO287-42",
            "ESO 325- G?011": "ESO325-11",
            "CGCG 456-032": "Z456-32",
            "Z 456-32": "Z456-32",
            "TOLOLO 1232+052": "TOL1232+52",
            "Tol 1232+052": "TOL1232+52",
            "VIII Zw 189": "ZWVIII189",
            "ZW VIII 189": "ZWVIII189",
            "6dF J0436115-323739": "6DFGSGJ43611.5-323739",
            "6dFGS gJ043611.5-323739": "6DFGSGJ43611.5-323739",
            "NAME Carina Dwarf Galaxy": "CARINA",
            "NAME Canes Venatici I dSph": "CANESVENATICII",
            "NAME Sagittarius dIrr": "SAGITTARIUSDIRR",
            "KK 77": "[KK98A]77",
            "[KK98a]  77": "[KK98A]77",
            "KKH5": "[KKH2001]5",
            "KDG 052": "K6852",
            "HolmII": "HOLMBERGII",
            "NAME Dwarf Galaxy": "",
            # HyperLEDA numbers the dwarfs of a constellation in Arabic.
            "ANDROMEDA31": "ANDROMEDAXXXI",
            "Hydrus 1 dw": "HYDRUSI",
            "NAME Andromeda XXXI": "ANDROMEDAXXXI",
            "BOOTES 3": "BOOTESIII",
            "CANESVENATICI2": "CANESVENATICIII",
            "Antlia 2": "ANTLIAII",
            "Andromeda 49": "ANDROMEDAXLIX",
            "UGC 1": "UGC1",
            "LEO 0004": "LEOIV",
            "Cl Stock   23": "STOCK23",
            "Cl 0024+17": "CL24+17",
            "ClG J0328-2140": "CLGJ328-2140",
        }
        assert spelling(pa.array(list(given))).to_pylist() == list(given.values())


def link(idents: Idents, names: list, ra=None, size=None):
    """The links of rows at RA 10° (at the object of oid 1) unless given."""
    n = len(names)
    return idents.link(
        "test",
        [f"row {i}" for i in range(n)],
        pa.array(names, NAMES),
        np.full(n, 10.0) if ra is None else np.asarray(ra, float),
        np.full(n, 1.0),
        np.full(n, np.nan) if size is None else np.asarray(size, float),
    )


class TestIdents:
    """Names reach one SIMBAD object; a far one links nothing."""

    def test_one_galaxy_by_many_names(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        found = link(idents, [["MESSIER031"], ["NGC0224", "M 31"], ["PGC 2557"]])
        assert found.oid.tolist() == [1, 1, 1]
        expected = [
            {"catalogue": PGC[0], "release": PGC[1], "catalogue_id": "2557"},
            {"catalogue": SIMBAD_OID[0], "release": SIMBAD_OID[1], "catalogue_id": "1"},
        ]
        assert found.links.to_pylist() == [expected] * 3

    def test_a_cluster_name(self, simbad):
        idents = Idents.read(CLUSTER_FAMILIES, WANTED, simbad)
        assert link(idents, [["Stock_23"]], ra=[60.0]).oid.tolist() == [6]

    def test_a_far_object_links_nothing(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        # The object of M 31 is at RA 10°: 1° away, 0.05° away, and 1° away
        # from a row whose extent reaches it.
        found = link(idents, [["M 31"]] * 3, ra=[11.0, 10.05, 11.0], size=[0, 0, 4000])
        assert found.oid.tolist() == [0, 1, 1]
        assert found.far.tolist() == [True, False, False]
        assert idents.events.texts()[0].startswith(
            "row 0: its SIMBAD object M 31 is 3599″ away"
        )

    def test_unknown_names(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        found = link(idents, [["Nowhere 1"], None])
        assert found.oid.tolist() == [0, 0]
        assert not found.conflict.any()
        assert found.links.to_pylist() == [None, None]

    def test_families(self, simbad):
        galaxies = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        clusters = Idents.read(CLUSTER_FAMILIES, WANTED, simbad)
        names = pa.array([["47 Tuc"], ["Rigil Kentaurus"], ["LMC"]], NAMES)
        assert galaxies.objects(names)[0].tolist() == [0, 0, 5]
        assert clusters.objects(names)[0].tolist() == [3, 0, 0]
        # Galaxy families come with the stars, which link nothing.
        assert galaxies.basic["oid"].to_pylist() == [1, 2, 4, 5]
        assert clusters.basic["oid"].to_pylist() == [3, 6]

    def test_only_the_wanted_names(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, pa.array(["NGC 224"]), simbad)
        assert idents.names.to_pylist() == ["NGC224"]
        assert link(idents, [["M 31"], ["NGC0224"]]).oid.tolist() == [0, 1]
        # PGC numbers come with every object.
        assert idents.pgc_of(np.array([2])) == [[2555]]

    def test_pgc_numbers(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        assert idents.pgc_of(np.array([1, 2, 5, 9])) == [[2557], [2555], [17223], []]
        ra, dec = idents.place_of(np.array([2555, 17223, 9]))
        assert ra[:2].tolist() == [20.0, 50.0] and np.isnan(ra[2])
        assert dec[:2].tolist() == [1.0, 1.0]


class TestTwoObjects:
    """Of two SIMBAD objects that a row's names reach, the one of its own name
    links, else the only one within its reach, else none."""

    def test_its_own_name_decides(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        # Between M 31 at RA 10° and M 32 at 20°, both within reach.
        for names, oid in ((["M 31", "NGC 221"], 1), (["NGC 221", "M 31"], 2)):
            found = link(idents, [names], ra=[15.0], size=[20000])
            assert found.oid.tolist() == [oid] and not found.conflict.any()
        assert idents.events.texts()[0] == (
            "row 0: its names reach two or more SIMBAD objects, and it links M 31,"
            " the one of its own name"
        )

    def test_its_own_object_far(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        # The row is at M 32; its own name reaches M 31, 10° away.
        found = link(idents, [["M 31", "NGC 221"]], ra=[20.0])
        assert found.oid.tolist() == [0]
        assert found.far.tolist() == [True] and not found.conflict.any()

    def test_the_only_one_within_reach(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        found = link(idents, [["Nowhere 1", "M 31", "NGC 221"]])
        assert found.oid.tolist() == [1] and not found.conflict.any()
        assert idents.events.texts()[0].endswith(
            "it links M 31, the only one within its reach"
        )

    def test_two_within_reach_conflict(self, simbad, caplog):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        with caplog.at_level(logging.WARNING):
            found = link(idents, [["Nowhere 1", "M 31", "NGC 221"]], size=[40000])
        assert found.oid.tolist() == [0] and found.conflict.tolist() == [True]
        assert found.links.to_pylist() == [None]
        assert idents.events.texts() == [
            "row 0: its names reach 2 SIMBAD objects, M 31, M 32, so it links nothing"
        ]
        assert (
            "catalogue rows: test: its names reach two or more SIMBAD objects, so it"
            " links nothing: 1, e.g. row 0"
        ) in caplog.text

    def test_another_rows_own_object(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        # Row 1 lists M 31 among its names, as a catalogue that crossmatched
        # one galaxy to two rows does; M 31 is row 0's.
        found = link(idents, [["M 31"], ["Nowhere 1", "NGC 224"], ["NGC 224"]])
        assert found.oid.tolist() == [1, 0, 1]
        assert idents.events.texts() == [
            (
                "row 1: a name reaches M 31, the SIMBAD object of another row's"
                " own name, which it leaves to that row"
            )
        ]


class TestStars:
    """A galaxy row whose names reach one SIMBAD star near it and no galaxy is
    a star."""

    def test_a_star(self, simbad):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        # alf Cen is at RA 40°; row 1 also reaches M 31, row 2 is 1° away.
        found = link(
            idents,
            [["Rigil Kentaurus"], ["Rigil Kentaurus", "M 31"], ["Rigil Kentaurus"]],
            ra=[40.0, 10.0, 41.0],
        )
        assert found.star.tolist() == [True, False, False]
        assert found.oid.tolist() == [0, 1, 0]
        assert not found.conflict.any()
        assert found.links.to_pylist()[0] is None
        assert "row 0: its SIMBAD object * alf Cen is a star" in idents.events.texts()

    def test_clusters_have_no_stars(self, simbad):
        idents = Idents.read(CLUSTER_FAMILIES, WANTED, simbad)
        found = link(idents, [["Rigil Kentaurus"]], ra=[40.0])
        assert found.star.tolist() == [False]

    def test_a_star_mints_nothing(self, simbad, caplog):
        idents = Idents.read(GALAXY_FAMILIES, WANTED, simbad)
        staged = rows.staged(
            lvg.SOURCE,
            {
                "catalogue_id": ["alf Cen", "M 31"],
                "match_ra": [40.0, 10.0],
                "match_dec": [1.0, 1.0],
            },
            [["Rigil Kentaurus"], ["M 31"]],
            ["alf Cen", "M 31"],
        )
        with caplog.at_level(logging.WARNING):
            finished = rows.finish(lvg.SOURCE, staged, idents)
        assert finished["catalogue_id"].to_pylist() == ["M 31"]
        assert "lvg: 1 rows are SIMBAD stars" in caplog.text


class TestGroupParents:
    """SIMBAD's hierarchy gives the groups of the galaxies, without the
    clusters."""

    def test_group_parents(self, simbad):
        with (simbad / "otypedef.csv").open("a", newline="") as handle:
            csv.writer(handle).writerows(
                [("GrG", "GrG"), ("CGG", "GrG > CGG"), ("ClG", "ClG")]
            )
        write(
            simbad / "basic" / "00000011-00000020.csv.gz",
            ["main_id", "otype", "ra", "dec", "oid"],
            [
                ("NAME Local Group", "GrG", "", "", 11),
                ("HCG 1", "CGG", 1.0, 1.0, 12),
                ("ACO 1", "ClG", 1.0, 1.0, 13),
            ],
        )
        write(
            simbad / "h_link" / "00000001-00000020.csv.gz",
            ["child", "link_bibcode", "membership", "parent"],
            [
                (1, "x", 100, 11),
                (1, "y", 100, 11),
                (2, "x", 100, 11),
                (2, "x", 100, 12),
                (2, "x", 100, 13),
                # A galaxy that no row asks for.
                (5, "x", 100, 11),
                # A galaxy is no group.
                (2, "x", 100, 1),
            ],
        )
        child, parent = group_parents(np.array([1, 2, 2]), simbad)
        assert list(zip(child.tolist(), parent.tolist())) == [(1, 11), (2, 11), (2, 12)]
