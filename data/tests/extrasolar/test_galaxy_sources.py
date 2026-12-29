"""The Local Volume galaxy catalogues and Cosmicflows-4 as ingest sources."""

import csv
import gzip
import math
from functools import partial
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import cosmicflows, lvdb, lvg, rows
from space_map_data.extrasolar.galaxies.sources.cosmicflows import Cosmicflows4
from space_map_data.extrasolar.galaxies.sources.groups import Membership
from space_map_data.extrasolar.galaxies.sources.lvdb import Lvdb, method_of
from space_map_data.extrasolar.galaxies.sources.lvg import Lvg
from space_map_data.extrasolar.galaxies.sources.places import (
    Namesakes,
    Places,
    Positions,
)
from space_map_data.extrasolar.galaxies.tree import CMB, HELIOCENTRIC

# SIMBAD objects: oid, main id, ra, dec, names, PGC numbers.
OBJECTS = [
    (1, "M  31", 10.68, 41.27, ["M 31", "MESSIER031", "PGC 2557"], [2557]),
    (5, "NAME LMC", 80.89, -69.76, ["LMC"], [17223]),
    (7, "M 101", 210.80, 54.35, ["M 101"], [50063]),
    (9, "NGC 221", 10.67, 40.87, ["PGC 2555"], [2555]),
]


def fake_idents() -> Idents:
    names = [name for *_, given, _ in OBJECTS for name in given]
    oids = [oid for oid, *_, given, _ in OBJECTS for _ in given]
    pgc = [(oid, number) for oid, *_, numbers in OBJECTS for number in numbers]
    basic = pa.table(
        {
            "oid": pa.array([o[0] for o in OBJECTS], pa.int64()),
            "main_id": [o[1] for o in OBJECTS],
            "otype": ["G"] * len(OBJECTS),
            "ra": [o[2] for o in OBJECTS],
            "dec": [o[3] for o in OBJECTS],
        }
    )
    return Idents.of(
        spelling(pa.array(names)),
        np.array(oids),
        np.array([p[0] for p in pgc]),
        np.array([p[1] for p in pgc]),
        basic,
        np.zeros(0, np.int64),
    )


def links_of(table: pa.Table, key: str) -> set[str]:
    at = table["catalogue_id"].to_pylist().index(key)
    found = table["links"][at].as_py() or []
    return {f"{x['catalogue']}/{x['release']}/{x['catalogue_id']}" for x in found}


def claims_of(table: pa.Table, key: str) -> set[str]:
    at = table["catalogue_id"].to_pylist().index(key)
    found = table["claims"][at].as_py() or []
    return {f"{x['catalogue']}/{x['release']}/{x['catalogue_id']}" for x in found}


def parents_of(parents) -> dict[str, str]:
    (given,) = parents
    return {
        row["child"]["catalogue_id"]: "/".join(row["parent"].values())
        for row in given.links.to_pylist()
    }


def put(width: int, fields: dict[int, str]) -> str:
    """A fixed-width line with each text at its 0-based start."""
    line = [" "] * width
    for start, text in fields.items():
        line[start : start + len(text)] = text
    return "".join(line).rstrip()


LVDB_COLUMNS = [
    "key",
    "ra",
    "dec",
    "name",
    "host",
    "confirmed_galaxy",
    "rhalf",
    "ellipticity",
    "position_angle",
    "distance_modulus",
    "distance_modulus_em",
    "distance_modulus_ep",
    "distance_measurement_method",
    "vlos_systemic",
    "vlos_systemic_em",
    "vlos_systemic_ep",
    "apparent_magnitude_v",
    "apparent_magnitude_v_em",
    "apparent_magnitude_v_ep",
    "ref_distance",
    "table",
    "M_V",
]


class TestLvdb:
    """Confirmed galaxies, their hosts and their values."""

    @pytest.fixture
    def path(self, tmp_path: Path) -> Path:
        found = [
            (
                "mw",
                266.4,
                -29.0,
                "Milky Way",
                "",
                "1",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "misc",
                "",
            ),
            (
                "m_031",
                10.68,
                41.27,
                "M 31",
                "",
                "1",
                "100",
                "0.6",
                "38",
                "24.45",
                "0.06",
                "",
                "",
                "-300",
                "4",
                "4",
                "3.4",
                "0.1",
                "0.1",
                "Savino2022ApJ...938..101S",
                "misc",
                "-21.5",
            ),
            (
                "andromeda_01",
                11.4,
                38.0,
                "Andromeda I",
                "m_031",
                "1",
                "3",
                "0.3",
                "30",
                "24.36",
                "0.05",
                "0.07",
                "trgb",
                "",
                "",
                "",
                "12.7",
                "",
                "",
                "Tully2009AJ....138..323T",
                "dwarf_m31",
                "-11.7",
            ),
            (
                "lmc",
                80.9,
                -69.8,
                "LMC",
                "mw",
                "1",
                "190",
                "",
                "",
                "18.48",
                "0.02",
                "0.02",
                "",
                "260",
                "1",
                "1",
                "0.9",
                "",
                "",
                "Pietrzynski2019Natur.567..200P",
                "dwarf_mw",
                "-18.1",
            ),
            (
                "dw_101",
                210.9,
                54.4,
                "M101-DF1",
                "m_101",
                "1",
                "0.2",
                "",
                "",
                "29.3",
                "",
                "",
                "host",
                "",
                "",
                "",
                "19",
                "",
                "",
                "",
                "dwarf_local_field_distant",
                "",
            ),
            (
                "m_101",
                210.80,
                54.35,
                "M 101",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "misc",
                "",
            ),
            (
                "cand",
                1.0,
                1.0,
                "Cand 1",
                "",
                "0",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "candidate",
                "",
            ),
        ]
        path = tmp_path / "comb_all.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(LVDB_COLUMNS)
            writer.writerows(found)
        return path

    def test_rows(self, path):
        reader = Lvdb(path)
        table = reader.batches(fake_idents())[0]
        assert table["catalogue_id"].to_pylist() == [
            "m_031",
            "andromeda_01",
            "lmc",
            "dw_101",
        ]
        row = table.to_pylist()[0]
        assert row["name"] == "M 31"
        assert links_of(table, "m_031") == {"pgc/leda/2557", "simbad/oid/1"}
        assert row["z"] == pytest.approx(-300 / C)
        assert row["z_frame"] == HELIOCENTRIC
        assert row["diameter"] == pytest.approx(200)
        assert row["diameter_definition"] == "half-light"
        assert row["axis_ratio"] == pytest.approx(0.4)
        # A row with no method takes the method of its reference.
        assert row["measured_distance_method"] == "rr-lyrae"
        assert row["measured_distance_reference"] == "Savino2022ApJ...938..101S"
        assert row["distance_modulus_error"] == pytest.approx(0.06)
        second = table.to_pylist()[1]
        assert second["name"] == "Andromeda I"
        assert second["measured_distance_method"] == "trgb"
        assert second["measured_distance_reference"] == "Tully2009AJ....138..323T"
        assert second["distance_modulus_error"] == pytest.approx(0.06)
        assert second["z_frame"] is None
        assert table.to_pylist()[2]["measured_distance_method"] == "eclipsing-binary"
        dwarf = table.to_pylist()[3]
        assert dwarf["measured_distance_method"] == "host"
        # A host distance has no typical error.
        assert dwarf["distance_modulus_error"] is None
        # A dwarf gives its table and absolute V; a galaxy of `misc` neither.
        assert [
            (r["dwarf_sample"], r["absolute_v_mag"]) for r in table.to_pylist()
        ] == [
            (None, None),
            ("dwarf_m31", pytest.approx(-11.7)),
            ("dwarf_mw", pytest.approx(-18.1)),
            ("dwarf_local_field_distant", None),
        ]

    def test_a_confirmed_candidate_is_a_dwarf(self, path):
        text = path.read_text().replace(
            "cand,1.0,1.0,Cand 1,,0,", "cand,1.0,1.0,Cand 1,,1,"
        )
        path.write_text(text)
        row = Lvdb(path).staged().to_pylist()[-1]
        assert (row["catalogue_id"], row["dwarf_sample"]) == ("cand", "candidate")

    def test_a_distance_with_no_error_takes_the_typical_one(self, path):
        text = path.read_text().replace(",24.36,0.05,0.07,trgb,", ",24.36,,,tf,")
        path.write_text(text)
        row = Lvdb(path).staged().to_pylist()[1]
        assert row["measured_distance_method"] == "tully-fisher"
        assert row["distance_modulus_error"] == pytest.approx(5 / math.log(10) * 0.25)

    def test_method_of(self):
        assert method_of("sbf", "Savino2022ApJ...938..101S") == "sbf"
        assert method_of("", "Savino2022ApJ...938..101S") == "rr-lyrae"
        assert method_of("", "Tully2009AJ....138..323T") == "measured"
        assert method_of("", "") == "measured"

    def test_hosts(self, path):
        reader = Lvdb(path)
        reader.batches(fake_idents())
        assert parents_of(reader.parents()) == {
            "andromeda_01": "lvdb/key/m_031",
            "lmc": "galaxy/key/milky-way",
            # M 101 is no confirmed row, so its SIMBAD object stands for it.
            "dw_101": "simbad/oid/7",
        }

    def test_names_hold_the_hosts(self, path):
        assert "M 101" in Lvdb(path).names().to_pylist()

    def test_an_unknown_method_fails(self, path):
        text = path.read_text().replace(",trgb,", ",guess,")
        path.write_text(text)
        with pytest.raises(ValueError, match="guess"):
            Lvdb(path).staged()


def lvg_table(path: Path, lines: list[str]) -> None:
    path.write_text("Title: test\n" + "-" * 80 + "\n" + "\n".join(lines) + "\n")


def lvg_main(
    name, ra, dec, a26, ttype, dwarf, extra, velocity, distance, method, ks=""
):
    head = put(
        100,
        {
            0: name,
            19: ra,
            27: dec[0],
            28: dec[1:],
            35: a26,
            42: "0.50",
            72: ks,
            92 - len(ttype): ttype,
            94: dwarf,
        },
    ).ljust(100)
    return head + f"{extra} {velocity:>4} {distance:>5} {method}"


class TestLvg:
    """Table 1 with the errors of tables 4 and 6 and the hosts of table 2."""

    @pytest.fixture
    def directory(self, tmp_path: Path) -> Path:
        lvg_table(
            tmp_path / "lvg_table1.dat",
            [
                lvg_main(
                    "MESSIER031",
                    "004244.3",
                    "+411609",
                    "190.00",
                    "3",
                    "",
                    " ",
                    "-300",
                    " 0.77",
                    "TRGB",
                    ks=" 0.80",
                ),
                # A dwarf class of two letters shifts the end of the row.
                lvg_main(
                    "KK 1",
                    "004500.0",
                    "+400000",
                    "  1.00",
                    "-2",
                    "Sph",
                    "XL",
                    "",
                    " 3.50",
                    "mem",
                    ks=" 6.70*",
                ),
                lvg_main(
                    "UGC 1",
                    "010000.0",
                    "+100000",
                    "  2.00",
                    "10",
                    "Ir",
                    "L",
                    " 400",
                    " 5.00",
                    "h",
                ),
                lvg_main(
                    "Milky Way",
                    "174540.0",
                    "-290028",
                    "",
                    "4",
                    "",
                    " ",
                    " -4",
                    " 0.01",
                    "geom",
                ),
                lvg_main(
                    "DDO 1",
                    "020000.0",
                    "-100000",
                    "  3.00",
                    "9",
                    "",
                    " ",
                    " 600",
                    " 8.00",
                    "TF",
                ),
            ],
        )
        lvg_table(
            tmp_path / "lvg_table2.dat",
            [
                put(
                    117,
                    {
                        0: "MESSIER031",
                        41: "77",
                        59: "22.4",
                        64: "10.73",
                        88: "-0.5",
                        93: "MESSIER033",
                    },
                ),
                put(
                    117,
                    {
                        0: "KK 1",
                        41: "40",
                        59: "27.1",
                        64: " 6.00",
                        88: " 1.2",
                        93: "MESSIER031",
                    },
                ),
                put(
                    117,
                    {0: "UGC 1", 59: "26.5", 64: " 7.00", 88: " 0.4", 93: "Milky Way"},
                ),
                put(117, {0: "DDO 1", 64: " 8.00", 88: "-1.0", 93: "NGC 9999"}),
            ],
        )
        lvg_table(
            tmp_path / "lvg_table4.dat",
            [
                put(40, {0: "UGC 1", 19: " 400", 24: "125"}),
                put(40, {0: "UGC 1", 19: " 410", 24: " 20"}),
            ],
        )
        lvg_table(
            tmp_path / "lvg_table6.dat",
            [
                put(
                    60,
                    {
                        0: "MESSIER031",
                        19: "24.43",
                        25: "0.05",
                        30: "TRGB",
                        35: "2006AJ....131.1361K",
                    },
                ),
                put(60, {0: "MESSIER031", 19: "24.47", 25: "0.02", 30: "Cep"}),
            ],
        )
        return tmp_path

    def test_rows(self, directory):
        table = Lvg(directory).batches(fake_idents())[0]
        assert table["catalogue_id"].to_pylist() == [
            "MESSIER031",
            "KK 1",
            "UGC 1",
            "DDO 1",
        ]
        m31, kk1, ugc1, ddo1 = table.to_pylist()
        assert m31["name"] == "M 31"
        assert (
            m31["distance_modulus"],
            m31["distance_modulus_error"],
        ) == pytest.approx((24.43, 0.05))
        assert m31["measured_distance_method"] == "trgb"
        assert m31["measured_distance_reference"] == "2006AJ....131.1361K"
        assert m31["morphological_type"] == "Sb"
        assert m31["inclination"] == 77
        assert m31["diameter_definition"] == "holmberg"
        # A mean surface brightness fainter than the Holmberg isophote.
        assert kk1["diameter_definition"] == "below-holmberg"
        assert ugc1["diameter_definition"] == "holmberg"
        # No surface brightness.
        assert ddo1["diameter_definition"] == "holmberg"
        assert m31["ks_mag"] == pytest.approx(0.80)
        assert ddo1["ks_mag"] is None
        assert kk1["ks_mag"] == pytest.approx(6.70)
        estimated = [m31["ks_estimated"], kk1["ks_estimated"], ddo1["ks_estimated"]]
        assert estimated == [False, True, None]
        # A velocity of no row of table 4 has no error.
        assert m31["z_error"] is None
        assert kk1["morphological_type"] == "Sph"
        assert kk1["measured_distance_method"] == "membership"
        assert kk1["distance_modulus_error"] is None
        assert kk1["z"] is None
        assert kk1["z_frame"] is None
        # A distance by the Hubble law is left out.
        assert ugc1["distance_modulus"] is None
        assert ugc1["z_error"] == pytest.approx(125 / C)
        assert ugc1["z_frame"] == HELIOCENTRIC
        assert ugc1["morphological_type"] == "Ir"
        assert ddo1["morphological_type"] == "Sm"
        assert ddo1["distance_modulus"] == pytest.approx(5 * math.log10(8.0) + 25)
        assert ddo1["distance_modulus_error"] == pytest.approx(5 / math.log(10) * 0.25)
        assert ddo1["measured_distance_reference"] is None

    def test_hosts(self, directory):
        reader = Lvg(directory)
        assert parents_of(reader.parents()) == {
            "KK 1": "lvg/name/MESSIER031",
            "UGC 1": "galaxy/key/milky-way",
        }

    def test_a_method_past_its_field(self, directory):
        lines = {
            "lvg_table1.dat": lvg_main(
                "ApplesI",
                "010000.0",
                "+200000",
                "  0.50",
                "10",
                "Ir",
                "L",
                " 400",
                " 8.32",
                "spectroscopic",
            ),
            "lvg_table6.dat": put(
                70,
                {
                    0: "ApplesI",
                    19: "29.60",
                    25: "0.50",
                    30: "spectroscopic",
                    44: "2005AJ....129..148P",
                },
            ),
        }
        for name, line in lines.items():
            path = directory / name
            path.write_text(path.read_text() + line + "\n")
        row = Lvg(directory).staged().to_pylist()[-1]
        assert row["distance_modulus_error"] == pytest.approx(0.5)
        assert row["measured_distance_reference"] == "2005AJ....129..148P"

    def test_an_unknown_method_fails(self, directory):
        path = directory / "lvg_table1.dat"
        path.write_text(path.read_text().replace(" TF", " XX"))
        with pytest.raises(ValueError, match="XX"):
            Lvg(directory).staged()


def cf4_galaxy(pgc, group, velocity, modulus, error, methods, place=(10.0, 41.0)):
    fields = {
        0: f"{pgc:>7}",
        8: f"{group:>7}",
        22: f"{velocity:>5}",
        28: f"{modulus:6.3f}",
        35: f"{error:5.3f}",
    }
    for name, (start, _), (error_start, _) in cosmicflows.METHOD_BYTES:
        if name in methods:
            m, e = methods[name]
            fields[start - 1] = f"{m:6.3f}"[:6]
            fields[error_start - 1] = f"{e:4.2f}"
    fields[137] = f"{place[0]:8.4f}"
    fields[146] = f"{place[1]:8.4f}"
    return put(190, fields)


def cf4_group(pgc, modulus, error, velocity) -> str:
    return put(
        157,
        {
            0: f"{pgc:>7}",
            8: f"{modulus:6.3f}",
            15: f"{error:5.3f}",
            39: f"{velocity:>5}",
            83: f"{11.0:8.4f}",
            92: f"{41.0:8.4f}",
        },
    )


class TestCosmicflows:
    """Galaxies and groups."""

    @pytest.fixture
    def directory(self, tmp_path: Path) -> Path:
        galaxies = [
            cf4_galaxy(
                2557,
                2557,
                -300,
                24.40,
                0.05,
                {"trgb": (24.41, 0.05), "cepheid": (24.38, 0.04)},
                (10.68, 41.27),
            ),
            cf4_galaxy(2555, 2557, -200, 24.50, 0.10, {}, (10.67, 40.87)),
            cf4_galaxy(50, 50, 400, 28.0, 0.1, {"tully-fisher": (28.0, 0.4)}),
            cf4_galaxy(9999, 9999, 3000, 31.0, 0.1, {}),
        ]
        groups = [
            cf4_group(2557, 24.45, 0.03, -600),
            cf4_group(50, 28.0, 0.1, 400),
            cf4_group(9999, 31.0, 0.1, 3000),
        ]
        for name, lines in (("table2.dat.gz", galaxies), ("table4.dat.gz", groups)):
            with gzip.open(tmp_path / name, "wt") as handle:
                handle.write("\n".join(lines) + "\n")
        return tmp_path

    def test_galaxies(self, directory):
        reader = Cosmicflows4(directory)
        table = reader.batches(fake_idents())[0]
        # Every row, also past the Local Volume.
        assert table["catalogue_id"].to_pylist() == ["2557", "2555", "50", "9999"]
        m31, m32, other, _ = table.to_pylist()
        assert m31["claims"] == [
            {"catalogue": "pgc", "release": "leda", "catalogue_id": "2557"}
        ]
        assert m31["measured_distance_method"] == "cepheid"
        assert m31["z_frame"] == CMB
        assert m31["name"] == "M 31"
        assert m32["measured_distance_method"] is None
        assert m32["name"] == "NGC 221"
        assert other["name"] == "PGC 50"
        assert other["measured_distance_method"] == "tully-fisher"
        # The groups give the parents.
        assert reader.parents() == []

    def test_the_method_of_the_best_rank_names_the_modulus(self):
        line = cf4_galaxy(
            1, 1, 3000, 33.0, 0.1, {"tully-fisher": (33.0, 0.1), "sn-ia": (33.1, 0.15)}
        )
        assert cosmicflows.parse_galaxy(line).method == "sn-ia"
        # 0.6 mag is past 25%: the SBF ranks with Tully-Fisher.
        line = cf4_galaxy(
            1, 1, 3000, 33.0, 0.3, {"tully-fisher": (33.0, 0.4), "sbf": (33.1, 0.6)}
        )
        assert cosmicflows.parse_galaxy(line).method == "tully-fisher"

    def test_a_row_far_from_hecate_and_simbad_mints_nothing(self, tmp_path):
        galaxies = [
            # Far from M 31, where HECATE and SIMBAD put PGC 2557.
            cf4_galaxy(2557, 2557, -300, 24.4, 0.05, {}, (100.0, -20.0)),
            # HECATE puts PGC 2555 far away, but SIMBAD puts it here.
            cf4_galaxy(2555, 2557, -200, 24.5, 0.1, {}, (10.67, 40.87)),
            # SIMBAD has no PGC 50, so HECATE alone moves nothing.
            cf4_galaxy(50, 50, 400, 28.0, 0.1, {}, (10.0, 41.0)),
        ]
        with gzip.open(tmp_path / "table2.dat.gz", "wt") as handle:
            handle.write("\n".join(galaxies) + "\n")
        hecate = Positions(
            "HECATE",
            np.array([2557, 2555, 50]),
            np.array([10.68, 50.0, 60.0]),
            np.array([41.27, 0.0, 0.0]),
        )
        reader = Cosmicflows4(tmp_path, places=Places((lambda: hecate,)))
        table = reader.batches(fake_idents())[0]
        assert table["catalogue_id"].to_pylist() == ["2555", "50"]

    def test_groups(self, directory):
        reader = cosmicflows.cosmicflows_4_groups(
            Membership((partial(cosmicflows.listing, directory),)), directory
        )
        (table,) = reader.batches(fake_idents())
        (row,) = table.to_pylist()
        assert row["catalogue_id"] == "2557"
        assert row["member_count"] == 2
        assert row["z"] == pytest.approx(-600 / C)
        assert row["z_frame"] == CMB
        assert row["class"] == rows.GROUP_CLASS
        assert (row["ra"], row["dec"]) == (11.0, 41.0)
        # The row stages at M 31, its dominant galaxy.
        assert (row["match_ra"], row["match_dec"]) == (10.68, 41.27)
        # A group of one galaxy does not mint.
        assert parents_of(reader.parents()) == {
            "2557": "pgc-group/1pgc/2557",
            "2555": "pgc-group/1pgc/2557",
        }


class TestNamesakes:
    """LVDB and LVG rows that name one galaxy at two places."""

    # SIMBAD knows Carina III, KK 17 and KK 18, at 114.63 -57.90, 30.04
    # +28.83 and 18″ north of KK 17.
    idents = Idents.of(
        spelling(pa.array(["NAME Car III", "Carina III", "KK 17", "KK 18"])),
        np.array([3, 3, 17, 18]),
        np.zeros(0, np.int64),
        np.zeros(0, np.int64),
        pa.table(
            {
                "oid": pa.array([3, 17, 18], pa.int64()),
                "main_id": ["NAME Car III", "KK 17", "KK 18"],
                "otype": ["G", "G", "G"],
                "ra": [114.63, 30.04, 30.04],
                "dec": [-57.90, 28.83, 28.835],
            }
        ),
        np.zeros(0, np.int64),
    )

    @staticmethod
    def staged(source, found: list[tuple]) -> pa.Table:
        """Rows of a name (or a tuple of names, the first its id), a place in
        deg, an extent in arcsec, a velocity in km/s or None, and a distance
        modulus with its error and method, if any."""
        names = [row[0] if isinstance(row[0], tuple) else (row[0],) for row in found]
        return rows.staged(
            source,
            {
                "catalogue_id": [given[0] for given in names],
                "mint": [True] * len(found),
                "match_ra": [row[1] for row in found],
                "match_dec": [row[2] for row in found],
                "match_error": [rows.MATCH_ERROR] * len(found),
                "match_size": [row[3] for row in found],
                "match_z": [
                    row[4] / C if len(row) > 4 and row[4] is not None else None
                    for row in found
                ],
                "distance_modulus": [row[5] if len(row) > 5 else None for row in found],
                "distance_modulus_error": [
                    row[6] if len(row) > 6 else None for row in found
                ],
                "measured_distance_method": [
                    row[7] if len(row) > 7 else None for row in found
                ],
            },
            [list(given) for given in names],
            [given[0] for given in names],
        )

    def finish(self, first: list[tuple], second: list[tuple]) -> tuple:
        first_rows = self.staged(lvdb.SOURCE, first)
        second_rows = self.staged(lvg.SOURCE, second)
        namesakes = Namesakes(
            ((lvdb.SOURCE, lambda: first_rows), (lvg.SOURCE, lambda: second_rows))
        )
        return (
            namesakes.finish(lvdb.SOURCE, first_rows, self.idents),
            namesakes.finish(lvg.SOURCE, second_rows, self.idents),
        )

    def test_a_row_far_from_where_the_other_catalogue_and_simbad_agree(self, caplog):
        first, second = self.finish(
            [("Carina III", 114.63, -57.90, 450.0), ("KK 17", 330.04, 28.83, 30.0)],
            # 1.8° north of SIMBAD's place.
            [("Carina III", 114.63, -56.10, 225.0), ("KK 17", 30.04, 28.83, 30.0)],
        )
        assert first["catalogue_id"].to_pylist() == ["Carina III"]
        assert second["catalogue_id"].to_pylist() == ["KK 17"]
        assert links_of(second, "KK 17") == {"simbad/oid/17"}
        # The row of its name mints nothing, so it claims none.
        assert claims_of(second, "KK 17") == set()
        assert caplog.text.count("lvg: 1 rows sit far from their SIMBAD object") == 1
        assert caplog.text.count("lvdb: 1 rows sit far from their SIMBAD object") == 1

    def test_a_far_row_that_no_other_row_contradicts_stays(self):
        first, second = self.finish(
            [("Carina III", 114.63, -56.10, 450.0)],
            [("Carina III", 114.63, -56.11, 225.0)],
        )
        assert first.num_rows == second.num_rows == 1
        assert links_of(first, "Carina III") == set()
        assert claims_of(second, "Carina III") == {"lvdb/key/Carina III"}

    def test_a_shared_name_claims_the_earlier_row(self, caplog):
        first, second = self.finish(
            [
                ("cena_dw1322-39", 200.6558, -39.9084, 41.0),
                ("dw 9", 10.0, 20.0, 20.0),
                ("Antlia 2", 143.89, -36.77, 12552.0),
                ("KK 17", 30.04, 28.83, 30.0),
            ],
            [
                # 63″, 1° and 334″ from the row of its name.
                ("CenA dw1322-39", 200.6333, -39.9056, 21.0),
                ("Dw9", 10.0, 21.0, 20.0),
                ("ANTLIA2", 143.81, -36.70, 4536.0),
                ("KK17", 30.04, 28.83, 30.0),
            ],
        )
        assert claims_of(first, "cena_dw1322-39") == set()
        assert claims_of(second, "CenA dw1322-39") == {"lvdb/key/cena_dw1322-39"}
        assert claims_of(second, "Dw9") == set()
        assert "Dw9 shares its name with dw 9 of lvdb, 3600″ away" in caplog.text
        assert claims_of(second, "ANTLIA2") == {"lvdb/key/Antlia 2"}
        assert claims_of(second, "KK17") == {"lvdb/key/KK 17"}
        assert links_of(second, "KK17") == {"simbad/oid/17"}

    def test_a_name_of_two_rows_claims_nothing(self):
        _, second = self.finish(
            [("dw 9", 10.0, 20.0, 20.0), ("DW9", 10.0, 21.0, 20.0)],
            [("Dw9", 10.0, 22.0, 20.0)],
        )
        assert claims_of(second, "Dw9") == set()

    def test_another_name_at_the_place_claims_the_earlier_row(self):
        _, second = self.finish(
            [
                ("Ursa Minor", 227.2420, 67.2221, 2196.0, -246.0),
                ("Sculptor", 15.0, -33.7, 1340.0, 110.0),
                ("dw 1", 50.0, 10.0, 20.0),
            ],
            [
                # 82″ inside the extent at its velocity, the same at another
                # velocity, and 20″ away.
                ("UMin", 227.2971, 67.2144, 906.0, -255.0),
                ("Scl-b", 15.02, -33.7, 900.0, 900.0),
                ("KK 300", 50.0, 10.0055, 20.0),
            ],
        )
        assert claims_of(second, "UMin") == {"lvdb/key/Ursa Minor"}
        assert claims_of(second, "Scl-b") == set()
        assert claims_of(second, "KK 300") == {"lvdb/key/dw 1"}

    def test_a_misplaced_row_at_the_same_distance_claims_the_earlier_row(self):
        _, second = self.finish(
            [
                ("columba_1", 82.85696, -28.04253, 264.0, 149.0, 21.31, 0.11),
                ("dw 1", 50.0, 10.0, 20.0, None, 24.0, 0.1),
            ],
            [
                # LVG's misspelt Columbia I, 5′ north, and a row 1′ from dw 1
                # at another distance.
                ("Columbia I", 82.85696, -27.95750, 117.0, None, 21.31, 0.11),
                ("dw 2", 50.0, 10.0167, 20.0, None, 25.0, 0.1),
            ],
        )
        assert claims_of(second, "Columbia I") == {"lvdb/key/columba_1"}
        assert claims_of(second, "dw 2") == set()

    def test_a_shared_distance_joins_no_rows(self):
        _, second = self.finish(
            [
                ("columba_1", 82.85696, -28.04253, 264.0, None, 21.31, 0.11),
                ("dw 3", 60.0, 20.0, 20.0, None, 24.0, 0.1, distance.HOST),
            ],
            [
                # Columbia I at the distance of its group, and dw 4 1′ from
                # dw 3, which has its host's.
                (
                    "Columbia I",
                    82.85696,
                    -27.95750,
                    117.0,
                    None,
                    21.31,
                    0.11,
                    distance.MEMBERSHIP,
                ),
                ("dw 4", 60.0, 20.0167, 20.0, None, 24.0, 0.1, distance.TRGB),
            ],
        )
        assert claims_of(second, "Columbia I") == set()
        assert claims_of(second, "dw 4") == set()

    def test_two_simbad_objects_or_two_namesakes_claim_nothing(self, caplog):
        _, second = self.finish(
            [
                ("KK 17", 30.04, 28.83, 30.0),
                ("dw 1", 50.0, 10.0, 20.0),
                ("dw 2", 50.0, 10.001, 20.0),
            ],
            [
                # Within the matcher's reach of KK 17, which SIMBAD tells
                # apart, and a row with the names of two rows.
                ("KK 18", 30.04, 28.835, 30.0),
                (("dw1", "dw2"), 50.0, 10.0005, 20.0),
            ],
        )
        assert links_of(second, "KK 18") == {"simbad/oid/18"}
        assert claims_of(second, "KK 18") == set()
        assert claims_of(second, "dw1") == set()
        assert caplog.text.count("claims nothing of lvdb") == 3

    def test_no_namesakes(self):
        staged = self.staged(lvg.SOURCE, [("KK17", 30.04, 28.83, 30.0)])
        table = Namesakes().finish(lvg.SOURCE, staged, self.idents)
        assert links_of(table, "KK17") == {"simbad/oid/17"}
        assert table["claims"].null_count == 1


class TestStaged:
    def test_an_unknown_frame_fails_at_once(self):
        with pytest.raises(ValueError, match="lvdb: z_frame"):
            rows.staged(
                lvdb.SOURCE,
                {"catalogue_id": ["a"], "z": [0.1], "z_frame": ["lsr"]},
                [["a"]],
                ["a"],
            )

    def test_main_id(self):
        assert rows.main_id("NAME Large  Magellanic Cloud") == "Large Magellanic Cloud"
        assert rows.main_id("M  31") == "M 31"

    @pytest.mark.parametrize(
        ("given", "shown"),
        [
            ("NGC 0296", "NGC 296"),
            ("PGC3115147", "PGC 3115147"),
            ("UGC02140A", "UGC 2140A"),
            ("Mrk 0421", "Mrk 421"),
            ("ESO 092-05", "ESO 92-5"),
            ("ESO 008 06", "ESO 8-6"),
            ("SDSSJ025957.65+001545.4", "SDSS J025957.65+001545.4"),
            ("beta Pic Moving Group", "Beta Pictoris Moving Group"),
            ("ν Sco", "Nu Scorpii"),
            ("ρ Oph/L1688", "Rho Ophiuchi/L1688"),
            ("tet01 Ori", "Theta1 Orionis"),
            ("beta Cephei Group", "Beta Cephei Group"),
            ("AQR A SUPERCL", "Aquarius A Supercluster"),
            ("PER-PEG A/B SUPERCL", "Perseus-Pegasus A/B Supercluster"),
            ("SUPERCL UMA", "Ursa Major Supercluster"),
            ("DRACO-URSA MAJORIS SUPERC", "Draco-Ursa Majoris Supercluster"),
            ("PISCIS-AUSTINUS SUPERCLUS", "Piscis-Austinus Supercluster"),
            # Not of a shape above: catalogue formats and Latin letters stay.
            ("Shapley Supercluster", "Shapley Supercluster"),
            ("MCG+00-08-066", "MCG+00-08-066"),
            ("FSR 0031", "FSR 0031"),
            ("ESO 006-001-GC", "ESO 006-001-GC"),
            ("DESI J219.3355-04.7456", "DESI J219.3355-04.7456"),
            ("lambda Orion South Group", "lambda Orion South Group"),
            ("Tau OB1", "Tau OB1"),
            ("e Lup", "e Lup"),
            ("SCl 205", "SCl 205"),
            ("İot Ori", "İot Ori"),
            (None, None),
        ],
    )
    def test_display_name(self, given, shown):
        assert rows.display_name(given) == shown

    def test_lvg_parses_a_shifted_row(self):
        line = lvg_main(
            "KK 1",
            "004500.0",
            "+400000",
            "  1.00",
            "-2",
            "Sph",
            "XL",
            "",
            " 3.50",
            "mem",
        )
        galaxy = lvg.parse_main(line)
        assert (galaxy.distance, galaxy.method, galaxy.dwarf_class) == (
            3.5,
            "mem",
            "Sph",
        )
        assert math.isnan(galaxy.velocity)
        assert galaxy.ra == pytest.approx(15 * (0 + 45 / 60))
