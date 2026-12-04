"""The Local Volume galaxy catalogues as ingest sources."""

import csv
import gzip
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import cosmicflows, lvdb, lvg, rows
from space_map_data.extrasolar.galaxies.sources.cosmicflows import (
    Cosmicflows4,
    Cosmicflows4Groups,
)
from space_map_data.extrasolar.galaxies.sources.lvdb import Lvdb, method_of
from space_map_data.extrasolar.galaxies.sources.lvg import Lvg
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
    )


def links_of(table: pa.Table, key: str) -> set[str]:
    at = table["catalogue_id"].to_pylist().index(key)
    found = table["links"][at].as_py() or []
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


def lvg_main(name, ra, dec, a26, ttype, dwarf, extra, velocity, distance, method):
    head = put(
        100,
        {
            0: name,
            19: ra,
            27: dec[0],
            28: dec[1:],
            35: a26,
            42: "0.50",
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
                        64: "10.73",
                        88: "-0.5",
                        93: "MESSIER033",
                    },
                ),
                put(
                    117,
                    {0: "KK 1", 41: "40", 64: " 6.00", 88: " 1.2", 93: "MESSIER031"},
                ),
                put(117, {0: "UGC 1", 64: " 7.00", 88: " 0.4", 93: "Milky Way"}),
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
    """Galaxies and groups within 11 Mpc."""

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
        assert table["catalogue_id"].to_pylist() == ["2557", "2555", "50"]
        m31, m32, other = table.to_pylist()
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
        # A group of one galaxy does not mint.
        assert parents_of(reader.parents()) == {
            "2557": "pgc-group/1pgc/2557",
            "2555": "pgc-group/1pgc/2557",
        }

    def test_groups(self, directory):
        (table,) = Cosmicflows4Groups(directory).batches(fake_idents())
        (row,) = table.to_pylist()
        assert row["catalogue_id"] == "2557"
        assert row["member_count"] == 2
        assert row["z"] == pytest.approx(-600 / C)
        assert row["z_frame"] == CMB
        assert row["class"] == rows.GROUP_CLASS
        assert (row["ra"], row["dec"]) == (11.0, 41.0)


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
