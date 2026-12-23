"""Tests for the nebula catalogues and their passes."""

import gzip
import io
import tarfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.export.extrasolar import build
from space_map_data.extrasolar.clusters.bica import Bica2008
from space_map_data.extrasolar.clusters.rows import LMC, SMC
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.ids import cell_of, serial_of, table_of
from space_map_data.extrasolar.nebulae import bica
from space_map_data.extrasolar.nebulae import ingest as nebula_ingest
from space_map_data.extrasolar.nebulae.barnard import Barnard
from space_map_data.extrasolar.nebulae.cederblad import Cederblad
from space_map_data.extrasolar.nebulae.dobashi import Dobashi, cloud_names
from space_map_data.extrasolar.nebulae.green import Green
from space_map_data.extrasolar.nebulae.hash import PARKER_2016, Hash
from space_map_data.extrasolar.nebulae.lynds import LyndsBright, LyndsDark
from space_map_data.extrasolar.nebulae.magakian import Magakian, illuminating_stars
from space_map_data.extrasolar.nebulae.match import (
    DARK,
    HII,
    LEFT,
    MOLECULAR,
    NAME,
    NEBULA,
    PLANETARY,
    POSITION,
    PROTOPLANETARY,
    REFLECTION,
    REMNANT,
    SYMBIOTIC,
    NebulaMatcher,
    Sky,
)
from space_map_data.extrasolar.nebulae.openngc import OpenNgc
from space_map_data.extrasolar.nebulae.rcw import Rcw
from space_map_data.extrasolar.nebulae.reipurth import Reipurth
from space_map_data.extrasolar.nebulae.sharpless import Sharpless
from space_map_data.extrasolar.nebulae.van_den_bergh import (
    VanDenBergh,
    VanDenBerghHerbst,
)
from space_map_data.extrasolar.nebulae.wang import Wang
from space_map_data.extrasolar.nebulae.wise import Wise
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    EXTENDED_TABLE,
    NEBULA_SOURCES,
    NEBULA_VALUE_SOURCES,
)
from space_map_data.skycultures import licences
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_lg_clusters import bica_2008_line, bica_2020_line


def column(table: pa.Table, name: str) -> list:
    return table[name].to_pylist()


def fixed(fields: dict[int, str]) -> str:
    """A fixed-width line with each text at its 1-based start byte."""
    line = ""
    for start, text in sorted(fields.items()):
        line = line.ljust(start - 1) + text
    return line


def ced_line(id_: str, name: str, ra: str, dec: str, lon: str, lat: str) -> str:
    """A Cederblad row with its 1900 position and its Ohlsson coordinates."""
    return fixed({1: id_[:3], 4: id_[3:], 6: name, 17: ra, 25: dec, 33: lon, 39: lat})


def write(path: Path, lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if path.suffix == ".gz":
        path.write_bytes(gzip.compress(text.encode("latin-1")))
    else:
        path.write_text(text, encoding="latin-1")
    return path


WISE_COLUMNS = (
    "WISE_Name",
    "Catalog",
    "RA (J2000)",
    "Dec (J2000)",
    "Radius",
    "Group",
    "All_Names",
    "Distance",
    "e_Distance",
    "DMethod",
    "DAuthor",
)


def hash_line(id_: str, status: str, domain: str, **given: str) -> str:
    fields = {
        1: id_,
        7: given.get("png", "000.0+02.0"),
        19: given.get("ra", "266.0"),
        29: given.get("dec", "-29.0"),
        100: given.get("name", f"PN {id_}"),
        216: status,
        221: domain,
        228: given.get("morphology", ""),
        236: given.get("morphology_ref", ""),
        381: given.get("major", "99999.9"),
        394: given.get("minor", "99999.9"),
        407: given.get("axes_ref", ""),
        427: given.get("axes_table", ""),
        454: given.get("angle", "999"),
        467: given.get("angle_ref", ""),
        962: given.get("flux", "999.9999"),
        971: given.get("flag", ""),
        977: "99.999999",
        994: given.get("flux_ref", ""),
    }
    if "simbad" in given:
        fields[181] = given["simbad"]
    return fixed(fields)


def green_line(id_: str, names: str, size: str = "  230", minor: str = "  160") -> str:
    return fixed(
        {
            1: id_,
            14: "20 51 00",
            24: "+30 40",
            31: size,
            37: minor,
            44: "S",
            47: ">",
            48: "   210",
            56: "0.40",
            63: names,
        }
    )


class TestReaders:
    """Each reader keeps the rows it reads and gives their sizes, classes and
    names."""

    def test_hash_reads_the_planetary_nebulae(self, tmp_path):
        frew_2016, frew_2013 = "2016MNRAS.455.1459F", "2013MNRAS.431....2F"
        path = write(
            tmp_path / "pnmain.dat",
            [
                hash_line(
                    "1",
                    "T",
                    "Galaxy",
                    major="60.0",
                    minor="40.0",
                    axes_ref=frew_2016,
                    angle="30",
                    angle_ref="2008PASP..120..380W",
                    morphology="E",
                    morphology_ref="2006MNRAS.373...79P",
                    simbad="PN K 6-4",
                ),
                hash_line("2", "L", "LMC"),
                hash_line(
                    "3", "P", "Galaxy", flux="-11.5", flag="conf", flux_ref=frew_2013
                ),
                hash_line("4", "N", "Galaxy"),
                hash_line("5", "T", "Other"),
            ],
        )
        staged = Hash(path=path).staged()
        rows = staged.rows
        assert column(rows, "catalogue_id") == ["1", "2", "3"]
        assert column(rows, "status") == ["confirmed", "candidate", "candidate"]
        assert column(rows, "catalogue_status") == ["true", "likely", "possible"]
        assert column(rows, "major_axis")[:2] == [60.0, None]
        assert column(rows, "axes_reference")[0] == frew_2016
        assert column(rows, "position_angle")[0] == 30
        assert column(rows, "morphology")[0] == "E"
        assert column(rows, "log_halpha_flux")[2] == pytest.approx(-11.5)
        assert column(rows, "halpha_reference")[2] == frew_2013
        assert column(rows, "halpha_confused") == [None, None, True]
        assert column(rows, "class") == [PLANETARY] * 3
        assert column(rows, "names")[0] == ["PN 1", "PN G000.0+02.0", "PN K 6-4"]
        assert staged.sky.radius[0] == pytest.approx(30 / 3600)
        assert staged.hosts == [None, LMC, None]

    def test_hash_reads_protoplanetary_and_symbiotic_nebulae(self, tmp_path):
        path = write(
            tmp_path / "pnmain.dat",
            [
                hash_line(id_, status, "Galaxy")
                for id_, status in (
                    ("1", "   a"),
                    ("2", "   b"),
                    ("3", " Sy*"),
                    ("4", " Sy?"),
                    ("5", "agb"),
                )
            ],
        )
        rows = Hash(path=path).staged().rows
        assert column(rows, "catalogue_id") == ["1", "2", "3", "4"]
        assert column(rows, "class") == [PROTOPLANETARY] * 2 + [SYMBIOTIC] * 2
        assert column(rows, "status") == ["confirmed", "candidate"] * 2
        assert column(rows, "catalogue_status") == [
            "post-AGB or pre-PN",
            "possible pre-PN",
            "symbiotic star",
            "possible symbiotic star",
        ]

    def test_a_possible_pre_pn_takes_the_class_of_its_reflection_nebula(self, tmp_path):
        """A reflection nebula joins each pre-PN. The confirmed one stays a
        protoplanetary nebula, as the Boomerang does; the possible one is the
        reflection nebula, as HASH 14918 at HD 142527 is."""
        path = write(
            tmp_path / "pnmain.dat",
            [
                hash_line("1", "   a", "Galaxy", ra="191.0"),
                hash_line("2", "   b", "Galaxy", ra="239.0"),
                hash_line("3", "   b", "Galaxy", ra="250.0"),
            ],
        )
        hash_ = Hash(path=path)
        hash_.match(no_idents())
        found = hash_.matcher.match(
            ("magakian", "2003"),
            ["587", "641"],
            pa.array([["[M2003] 587"], ["[M2003] 641"]], pa.list_(pa.string())),
            np.zeros(2, np.int64),
            [None, None],
            Sky.of(
                np.array([191.0, 239.0]),
                np.full(2, -29.0),
                np.full(2, np.nan),
                1 / 3600,
                REFLECTION,
            ),
        )
        assert found.how.tolist() == [POSITION, POSITION]
        (batch,) = hash_.batches(no_idents())
        assert column(batch, "class") == [PROTOPLANETARY, REFLECTION, PROTOPLANETARY]

    def test_hash_leaves_out_values_with_no_cited_work(self, tmp_path):
        path = write(
            tmp_path / "pnmain.dat",
            [
                hash_line(
                    "1",
                    "T",
                    "Galaxy",
                    major="60.0",
                    axes_ref="FrenchAmateurs",
                    angle="30",
                    angle_ref="2008PASP..120..380W",
                    morphology="B",
                    morphology_ref="ziggy",
                ),
                hash_line(
                    "2",
                    "T",
                    "Galaxy",
                    flux="-11.5",
                    flag="noNII",
                    flux_ref="2013MNRAS.431....2F",
                ),
                hash_line("3", "T", "Galaxy", major="20.0", axes_table="DSHPNe"),
                hash_line("4", "T", "Galaxy", flux="-12.0"),
            ],
        )
        staged = Hash(path=path).staged()
        rows = staged.rows
        assert column(rows, "major_axis") == [None] * 4
        # A position angle needs the axes.
        assert column(rows, "position_angle") == [None] * 4
        assert column(rows, "morphology") == [None] * 4
        # H-alpha and [N II] together, and a flux with no reference.
        assert column(rows, "log_halpha_flux") == [None] * 4
        assert np.isnan(staged.sky.radius[0])

    def test_hash_credits_its_own_sizes_and_morphologies(self, tmp_path):
        path = write(
            tmp_path / "pnmain.dat",
            [
                hash_line(
                    "1",
                    "T",
                    "Galaxy",
                    major="60.0",
                    minor="40.0",
                    angle="30",
                    morphology="B",
                ),
            ],
        )
        rows = Hash(path=path).staged().rows
        assert column(rows, "major_axis") == [60.0]
        assert column(rows, "axes_reference") == [PARKER_2016]
        assert column(rows, "morphology") == ["B"]
        assert column(rows, "morphology_reference") == [PARKER_2016]
        # Parker 2016 claims no position angles of its own.
        assert column(rows, "position_angle") == [None]

    def test_green_names_and_sizes(self, tmp_path):
        path = write(
            tmp_path / "snrs.dat",
            [
                green_line("G074.0-08.5", "Cygnus Loop"),
                green_line("G263.9-03.3", "Vela (XYZ), (Pup A)", minor=""),
            ],
        )
        rows = Green(path=path).staged().rows
        assert column(rows, "names") == [
            ["Cygnus Loop", "SNR G074.0-08.5"],
            ["Vela", "SNR G263.9-03.3"],
        ]
        assert column(rows, "minor_axis") == [160 * 60, 230 * 60]
        assert column(rows, "morphology") == ["shell", "shell"]
        assert column(rows, "flux_1ghz_lower_limit") == [True, True]
        assert column(rows, "class") == [REMNANT, REMNANT]
        assert column(rows, "ra")[0] == pytest.approx(312.75)

    def test_wise_keeps_known_and_group_regions(self, tmp_path):
        path = write(
            tmp_path / "WISE_HII_V3.0.csv",
            [
                ",".join(WISE_COLUMNS),
                "G1,K,10,1,360,,S17;RCW138;W1,2.9,0.4,Parallax,Wu et al. (2019)",
                "G2,G,10.1,1,60,G1,W1;M16,,,,",
                "G3,C,30,1,60,,,,,,",
                "G4,K,40,1,60,,,1.5,0.2,Rot/Kinematic,WISE Catalog",
            ],
        )
        rows = Wise(path=path).staged().rows
        assert column(rows, "catalogue_id") == ["G1", "G2", "G4"]
        # W1 is on two regions, so it names neither.
        assert column(rows, "names")[:2] == [
            ["Sh 2-17", "RCW 138", "WISE G1", "[ABB2014] WISE G1"],
            ["M 16", "WISE G2", "[ABB2014] WISE G2"],
        ]
        assert column(rows, "distance") == [2900.0, None, 1500.0]
        assert column(rows, "distance_method") == ["parallax", None, "kinematic"]
        assert column(rows, "distance_reference") == ["Wu et al. (2019)", None, None]

    def test_wang_reads_area_and_dust_distance(self, tmp_path):
        path = tmp_path / "table2.csv"
        path.write_text(
            "recno,Seq,GLON,GLAT,Dist,Rad,Area,Mass,Sigma,rho,Flag,_RA_icrs,_DE_icrs\n"
            "1,793,0.1,1.0,0.25,3.0,3.14159,100,1,1,0,266.0,-28.4\n"
        )
        staged = Wang(path=path).staged()
        assert column(staged.rows, "distance") == [250.0]
        assert column(staged.rows, "distance_method") == ["dust"]
        assert column(staged.rows, "local_bubble_wall") == [False]
        assert column(staged.rows, "class") == [MOLECULAR]
        assert staged.sky.radius[0] == pytest.approx(1.0)

    def test_the_classic_lists(self, tmp_path):
        sharpless = write(
            tmp_path / "sh2.dat.gz",
            [fixed({1: "   1", 35: "1555492", 42: "-255843", 49: "  15", 53: "323"})],
        )
        rows = Sharpless(path=sharpless).staged().rows
        assert column(rows, "names") == [["Sh 2-1"]]
        assert column(rows, "morphology") == ["irregular"]
        assert column(rows, "brightness_class") == ["3"]
        # B1950 15h55m49.2s −25°58′43″ is J2000 15h58m51s −26°07′.
        assert column(rows, "ra")[0] == pytest.approx(239.71, abs=0.01)
        assert column(rows, "dec")[0] == pytest.approx(-26.12, abs=0.01)

        rcw = write(
            tmp_path / "rcw.dat.gz",
            [
                fixed(
                    {
                        1: "1",
                        20: "07",
                        23: "02.1",
                        28: "-11 26",
                        36: " 10",
                        40: "  8",
                        45: "b",
                        48: "NGC 2327; G2,3",
                    }
                )
            ],
        )
        assert column(Rcw(path=rcw).staged().rows, "names") == [["RCW 1", "NGC 2327"]]

        lbn = write(
            tmp_path / "lbn.dat",
            [
                fixed(
                    {
                        2: "191",
                        7: " 74.00",
                        14: " -8.50",
                        36: " 210",
                        41: "160",
                        45: "  7.000",
                        55: "0",
                        61: "NGC 6960",
                    }
                ),
                fixed(
                    {
                        2: "1",
                        7: "  0.00",
                        14: "  1.00",
                        36: "  10",
                        41: " 10",
                        45: "  0.020",
                        55: "3",
                        61: "S 17",
                    }
                ),
            ],
        )
        rows = LyndsBright(path=lbn).staged().rows
        assert column(rows, "names") == [["LBN 191", "NGC 6960"], ["LBN 1", "Sh 2-17"]]
        # LBN 913 (IC 423): Galactic of +00 42; a listed row that agrees stays.
        lbn = write(
            tmp_path / "lbn.dat",
            [
                fixed(
                    {2: " 913", 7: "203.12", 14: "-16.87", 21: "05 31", 28: "-00 42"}
                ),
                fixed(
                    {2: " 914", 7: "203.43", 14: "-16.75", 21: "05 32", 28: "+00 30"}
                ),
            ],
        )
        sky = LyndsBright(path=lbn).staged().sky
        # SIMBAD's IC 423; the B1950 RA is to 1 min.
        assert sky.ra[0] == pytest.approx(83.34, abs=0.06)
        assert sky.dec[0] == pytest.approx(-0.63, abs=0.05)
        assert sky.dec[1] == pytest.approx(0.53, abs=0.02)
        assert column(rows, "brightness_class") == [None, "3"]
        assert column(rows, "class") == [NEBULA, NEBULA]

        ldn = write(
            tmp_path / "ldn",
            [
                fixed(
                    {
                        1: "1495",
                        23: "168.50",
                        30: "-15.50",
                        37: "  0.500",
                        45: "5",
                        51: "1001",
                        61: " 209 211",
                    }
                ),
                fixed({23: " 10.00", 30: "  5.00", 37: "  0.010", 45: "3", 51: "1790"}),
            ],
        )
        rows = LyndsDark(path=ldn).staged().rows
        assert column(rows, "catalogue_id") == ["1495", "seq 1790"]
        # The Barnard objects in a cloud are no names of it.
        assert column(rows, "names") == [["LDN 1495"], []]
        assert column(rows, "opacity_class") == [5, 3]

        ced = write(
            tmp_path / "ced.dat",
            [
                fixed(
                    {
                        1: "  1",
                        6: "+64 13",
                        17: "00 01.0",
                        25: "+64 13",
                        96: "  2.0",
                        102: "  1.0",
                    }
                ),
                ced_line("182a", "NGC 6960", "21 41.5", "+30 22", " 41.3", " -8.6"),
                ced_line("182b", "NGC 6992", "21 52.2", "+31 19", " 43.4", " -9.6"),
                ced_line("  6b", "IC 1795b", " 2 19.3", "-61 37", "101.6", " +1.7"),
                # 182c as CDS would correct it: its own coordinates keep it.
                ced_line("182c", "NGC 6995", "20 53.0", "+30 50", " 43.1", "-10.1"),
                fixed(
                    {1: "  4", 4: "a", 6: "IC 59", 17: "00 51.0", 25: "+60 21", 31: ":"}
                ),
            ],
        )
        staged = Cederblad(path=ced).staged()
        assert column(staged.rows, "names") == [
            ["Ced 1"],
            ["Ced 182a", "NGC 6960"],
            ["Ced 182b", "NGC 6992"],
            ["Ced 6b", "Ced 6", "IC 1795b"],
            ["Ced 182c", "NGC 6995"],
            ["Ced 4a", "Ced 4", "IC 59"],
        ]
        assert staged.sky.error[5] > staged.sky.error[0]
        # The CDS file's RA hour of 182b and declination sign of 6b are wrong.
        # NGC 6992 is at J2000 20h56m +31°43′, IC 1795 at 02h26m +62°, NGC 6995
        # at 20h57m +31°14′.
        ra, dec = column(staged.rows, "ra")[2:5], column(staged.rows, "dec")[2:5]
        assert ra == pytest.approx([314.1, 36.7, 314.3], abs=0.3)
        assert dec == pytest.approx([31.7, 62.0, 31.2], abs=0.3)

        barnard = write(
            tmp_path / "barnard.dat",
            [
                fixed({2: "33", 23: "05 40 59", 33: "-02 28", 40: "  4"}),
                fixed({2: "67a", 23: "17 21", 33: "-26 52", 40: " 30"}),
            ],
        )
        staged = Barnard(path=barnard).staged()
        assert column(staged.rows, "names") == [["Barnard 33"], ["Barnard 67a"]]
        assert column(staged.rows, "class") == [DARK, DARK]
        assert staged.sky.error[1] > staged.sky.error[0]

    def test_reflection_and_herbig_haro(self, tmp_path):
        vdb = write(
            tmp_path / "vdb.dat",
            [
                fixed(
                    {
                        2: "  1",
                        25: "117.0",
                        30: " -1.9",
                        58: "Br",
                        71: "  2.0",
                        77: "  3.0",
                    }
                )
            ],
        )
        staged = VanDenBergh(path=vdb).staged()
        assert column(staged.rows, "radius") == [180.0]
        assert column(staged.rows, "brightness_class") == ["Br"]
        reipurth = write(
            tmp_path / "hh.dat.gz",
            [fixed({4: "  1", 8: "HH 1", 28: "05 33 53.6", 39: "-06 47 13"})],
        )
        staged = Reipurth(path=reipurth).staged()
        assert column(staged.rows, "names") == [["HH 1"]]
        # HH 1 is at J2000 05h36m20s −06°45′.
        assert column(staged.rows, "ra")[0] == pytest.approx(84.08, abs=0.02)
        assert np.isnan(staged.sky.radius[0])

    def test_southern_reflection_nebulae(self, tmp_path):
        lines = [
            fixed(
                {
                    1: " 3",
                    3: "a",
                    12: "NGC 2580",
                    22: "08",
                    25: "02.9",
                    31: "-",
                    32: "39",
                    35: "11",
                    39: "I-II",
                    45: "F",
                    60: "1.3",
                    66: "0.8",
                }
            ),
            fixed(
                {1: "62", 3: "a,b,c", 22: "14", 25: "39.7", 31: "-", 32: "58", 35: "32"}
            ),
            fixed(
                {
                    1: "51",
                    12: "IC 2966",
                    22: "11",
                    25: "30.3",
                    31: "-",
                    32: "63",
                    35: "11",
                }
            ),
            fixed(
                {
                    1: "17",
                    3: "a",
                    12: "NGC 2626",
                    22: "08",
                    25: "34.0",
                    31: "-",
                    32: "40",
                    35: "30",
                }
            ),
        ]
        notes = [
            fixed({1: "51", 10: "Emission nebula."}),
            fixed({1: " 3", 3: "a", 10: "Only one color plate available."}),
        ]
        # NGC 2580 is a cluster; NGC 2626 is put 2° from the row.
        openngc = write_openngc(
            tmp_path / "openngc.tar.gz",
            [
                ["NGC2580", "OCl", "08:04:44.0", "-39:20:00.0", "3.00"],
                ["IC2966", "RfN", "11:32:38.0", "-63:28:00.0", "3.00"],
                ["NGC2626", "RfN", "08:35:30.0", "-38:38:00.0", "5.00"],
            ],
        )
        staged = VanDenBerghHerbst(
            path=write(tmp_path / "catalog.dat.gz", lines),
            notes=write(tmp_path / "notes.dat.gz", notes),
            openngc=openngc,
        ).staged()
        assert column(staged.rows, "catalogue_id") == [
            "3a",
            "62a",
            "62b",
            "62c",
            "51",
            "17a",
        ]
        assert column(staged.rows, "names") == [
            ["vdBH 3a"],
            ["vdBH 62a"],
            ["vdBH 62b"],
            ["vdBH 62c"],
            ["vdBH 51", "IC 2966"],
            ["vdBH 17a"],
        ]
        assert staged.sky.ra[1] == staged.sky.ra[3]
        assert column(staged.rows, "class") == [REFLECTION] * 4 + [NEBULA, REFLECTION]
        assert column(staged.rows, "major_axis")[0] == pytest.approx(78.0)
        assert column(staged.rows, "brightness_class")[0] == "F"
        # B1950 08h02.9m −39°11′ is J2000 08h04.7m −39°19.6′.
        assert column(staged.rows, "ra")[0] == pytest.approx(121.17, abs=0.01)
        assert column(staged.rows, "dec")[0] == pytest.approx(-39.33, abs=0.01)

    def test_magakian_names_claims_and_stars(self, tmp_path):
        labels = [
            "Seq", "RAJ2000", "DEJ2000", "DG", "DG2", "[RK68]", "u_[RK68]", "VdB",
            "VdBH", "[B77]", "NGC/IC", "GN", "Bran", "Ced", "[SS62]", "Other",
            "DM", "HD", "Class", "Comments",
        ]  # fmt: skip

        def line(**given: str) -> str:
            return "\t".join(given.get(label, "") for label in labels)

        path = write(
            tmp_path / "table1.tsv",
            [
                "#Table\tJ_A_A_399_141_table1:",
                "\t".join(labels),
                "\t".join(" " for _ in labels),
                "\t".join("-" for _ in labels),
                line(Seq="1", RAJ2000="07 56 51", DEJ2000="-59 07 37",
                     **{"NGC/IC": "IC2220"}, GN="07.55.9", HD="65750", Class="C,CN?"),
                line(Seq="2", RAJ2000="21 01 37", DEJ2000="+68 09 46", VdB=" 139",
                     **{"NGC/IC": "N7023"}, Ced="187", DG="167", HD="200775", Class="C"),
                line(Seq="3", RAJ2000="08 04 37", DEJ2000="-31 30 36", VdBH="15d,e",
                     Ced="4a,b", **{"[B77]": "127"}, Other="RNO147-8,Re7,8,Sh82,GM1-10",
                     DM="-31o5500", HD="470,594", Class="C+E"),
                line(Seq="4", RAJ2000="05 30 00", DEJ2000="-00 30 00", VdBH="3a",
                     **{"[B77]": "127", "NGC/IC": "IC359a"}, HD="97553?", Class="CN"),
                line(Seq="5", RAJ2000="00 10 46", DEJ2000="+58 46 11", VdB="1a-d",
                     DM="57o9,18,19,22", HD="470,594,236327,627", Class="C"),
                line(Seq="6", RAJ2000="05 45 22", DEJ2000="+09 04 12",
                     **{"NGC/IC": "IC446=IC2167"}, Other="FU Ori", Class="C"),
                line(Seq="7", RAJ2000="01 00 00", DEJ2000="+10 00 00", Class="C?gal?"),
                line(Seq="8", RAJ2000="02 00 00", DEJ2000="+10 00 00", Class="CN?",
                     Comments="galaxy?"),
                line(Seq="9", RAJ2000="03 00 00", DEJ2000="+10 00 00", Class="C",
                     Comments="PN? Galaxy?"),
                # Parts of vdB 7: the one without vdB's star is not vdB 7.
                line(Seq="10", RAJ2000="02 48 42", DEJ2000="+69 35 30", VdB="7a",
                     DM="*", HD="*", Class="C"),
                line(Seq="11", RAJ2000="02 48 56", DEJ2000="+69 38 06", VdB="7b",
                     DM="69o179", Class="C"),
                line(Seq="12", RAJ2000="04 31 39", DEJ2000="+18 13 58",
                     Other="HL,XZ Tau", Class="CN"),
            ],
        )  # fmt: skip
        vdb = write(
            tmp_path / "vdb.dat",
            [
                fixed({2: "  1", 6: "BD+57   22", 17: "   627"}),
                fixed({2: "  7", 6: "BD+69  179", 17: " 17138"}),
                fixed({2: "139", 6: "BD+67 1283", 17: "200775"}),
            ],
        )
        magakian = Magakian(path=path, vdb=vdb)
        staged = magakian.staged()
        assert column(staged.rows, "names") == [
            ["IC 2220", "[M2003] 1", "GN 07.55.9"],
            ["NGC 7023", "[M2003] 2", "vdB 139", "Ced 187", "DG 167"],
            ["[M2003] 3", "GM 1-10"],
            ["IC 359a", "[M2003] 4", "vdBH 3a"],
            ["[M2003] 5", "vdB 1"],
            ["IC 446", "[M2003] 6", "IC 2167"],
            ["[M2003] 10"],
            ["[M2003] 11", "vdB 7"],
            ["[M2003] 12"],
        ]
        assert staged.claims == [
            None,
            ("vdb", "1966", "139"),
            None,
            ("vdbh", "1975", "3a"),
            ("vdb", "1966", "1"),
            None,
            None,
            ("vdb", "1966", "7"),
            None,
        ]
        assert (
            column(staged.rows, "class")
            == [REFLECTION] * 2 + [NEBULA] + [REFLECTION] * 6
        )
        assert staged.sky.ra[0] == pytest.approx(119.2125)
        assert staged.sky.dec[3] == pytest.approx(-0.5)
        assert np.isnan(staged.sky.radius).all()

        # Every name of a row links it: GN the first, its own number the second.
        magakian.match(
            placed_idents({"GN 07.55.9": (5, 119.2125, -59.1269),
                           "[M2003] 2": (6, 315.4042, 68.1628)})
        )  # fmt: skip
        assert magakian._linked is not None
        assert magakian._linked.oid[:2].tolist() == [5, 6]

        stars = illuminating_stars(
            path,
            placed_idents(
                {
                    "CD-31 5500": (77, 121.1542, -31.51),
                    "V* FU Ori": (88, 86.3417, 9.07),
                    "V* HL Tau": (99, 67.9104, 18.2328),
                }
            ),
        )
        assert [
            (c["catalogue_id"], p["catalogue"], p["catalogue_id"])
            for c, p in zip(stars["child"].to_pylist(), stars["parent"].to_pylist())
        ] == [
            ("1", "hd", "65750"),
            ("2", "hd", "200775"),
            ("3", "hd", "470"),
            ("5", "hd", "470"),
            ("3", "simbad", "77"),
            ("6", "simbad", "88"),
            ("12", "simbad", "99"),
            ("3", "hd", "594"),
            ("5", "hd", "594"),
            ("5", "hd", "236327"),
            ("5", "hd", "627"),
        ]

    def test_dobashi_reads_the_clouds_not_their_clumps(self, tmp_path):
        directory = tmp_path / "dobashi"
        cloud = {
            1: "H2",
            7: "  2",
            16: "  0.50",
            23: "  1.00",
            30: " 1.00",
            36: " 1.00",
            42: "    0.20",
            51: " 1.5",
        }
        write(directory / "hclumps.dat", [fixed(cloud), fixed({**cloud, 11: "P1"})])
        write(directory / "lclumps.dat", [fixed({**cloud, 1: "L1", 42: "    2.00"})])
        write(directory / "hassoc.dat", [fixed({1: "H2", 13: " 1", 16: "Coalsack"})])
        write(directory / "lassoc.dat", [])
        staged = Dobashi(
            directory=directory, dutra_bica=dutra_bica(tmp_path, {})
        ).staged()
        assert column(staged.rows, "catalogue_id") == ["H2", "L1"]
        assert column(staged.rows, "names") == [["Coalsack", "TGU H2"], ["TGU L1"]]
        assert column(staged.rows, "peak_extinction") == [1.5, 1.5]
        assert staged.sky.error[1] > staged.sky.error[0]

    def test_dobashi_names_a_cloud_by_the_one_known_cloud_it_is(self, tmp_path):
        directory = tmp_path / "dobashi"

        def cloud(id_: str, clump: str = "", lon: str = " 10.00") -> str:
            return fixed(
                {1: id_, 11: clump, 16: lon, 23: "  1.00", 30: " 1.00", 36: " 1.00"}
            )

        write(
            directory / "hclumps.dat",
            [
                *(cloud(f"H{n}") for n in range(1, 8)),
                cloud("H1", "P1"),
                cloud("H1", "P2", lon=" 10.50"),
            ],
        )
        write(directory / "lclumps.dat", [cloud("L1")])

        def entry(id_: str, names: str, clump: str = "") -> str:
            return fixed({1: id_, 6: clump, 13: " 1", 16: names})

        write(
            directory / "hassoc.dat",
            [
                # The clump at H1's own position holds its name, as its line
                # does too; LDN clouds, labels and other clumps name nothing.
                entry("H1", "Chamaeleon II"),
                entry("H1", "Chamaeleon II, HMSTG303.3-14.3C", clump="P1"),
                entry("H1", "Northern Coalsack, LDN906"),
                entry("H1", "CO Cloud A"),
                entry("H1", "Lupus I", clump="P2"),
                # The shorter of two names that start alike; DN before CO.
                entry("H2", "Taurus DN Complex, Taurus CO Complex"),
                entry("H2", "Taurus DN Complex Nucleus"),
                entry("H3", "rho Ophiuchus DN Complex"),
                entry("H3", "Ophiuchus CO Complex"),
                # A complex much larger than the cloud, one with no size and a
                # much smaller cloud.
                entry("H4", "Upper Scorpius-Ophiuchus DN Complex"),
                entry("H5", "Musca DN Complex"),
                entry("H6", "Butterfly"),
                entry("H7", "Lupus III"),
            ],
        )
        write(
            directory / "lassoc.dat",
            [entry("L1", "Cygnus Rift"), entry("L1", "Coalsack")],
        )
        sizes = dutra_bica(
            tmp_path,
            {
                "Taurus DN Complex,Taurus CO Complex": (60, 60),
                "Taurus DN Complex Nucleus,IREC260": (30, 30),
                "rho Ophiuchus DN Complex,IREC500": (60, 60),
                "Ophiuchus CO Complex": (120, 120),
                "Upper Scorpius-Ophiuchus DN Complex": (650, 450),
                "Butterfly": (12, 4),
                "Lupus III": (260, 190),
            },
        )
        # L1 holds two named clouds, so it takes neither name.
        assert cloud_names(directory, sizes) == {
            "H1": "Chamaeleon II",
            "H2": "Taurus DN Complex",
            "H3": "rho Ophiuchus DN Complex",
            "H7": "Lupus III",
        }

    def test_bica_reads_the_nebulae_of_the_clouds(self, tmp_path):
        old = [tmp_path / "bica-2008" / f"table{n}.dat" for n in (3, 4, 5)]
        new = tmp_path / "bica-2020" / "table2.dat"
        write(old[0], [bica_2008_line("N1", "05 13 39", "-65 27 54", "C", "1.00")])
        write(
            old[1],
            [
                bica_2008_line("LH100", "05 38 38", "-69 05 39", "DAN", "16.0"),
                # 2020 types it as a nebula, and lacks its second name.
                bica_2008_line("DEMS1,DEMS1se", "00 31 40", "-73 47 42", "AN", "1.00"),
            ],
        )
        write(
            old[2],
            [
                bica_2008_line(
                    "30 Doradus,NGC2070,LMC-N157A,",
                    "05 38 38",
                    "-69 05 39",
                    "DNA",
                    "16.0",
                    "in LMC-N157 DC LH100 & ESO57EN6",
                ),
                bica_2008_line(
                    "NGC2032,LMC-N59Anw",
                    "05 35 20",
                    "-67 34 06",
                    "NC",
                    "2.80",
                    minor="1.40",
                    angle=" 30",
                ),
                # A cluster of table 3 holds the first name too.
                bica_2008_line("N1,DEML1", "05 00 00", "-68 00 00", "EN", "0.50"),
                bica_2008_line("SNR0538-69.1", "05 37 51", "-69 10 22", "SNR", "1.13"),
                # A remnant's first name changes no key.
                bica_2008_line("NGC2032", "05 35 30", "-67 34 00", "SNR", "1.00"),
                # 2020 types it as an association.
                bica_2008_line("DEMS2", "00 37 15", "-72 59 41", "DNA", "1.80"),
                # 2020 writes it DEM5.
                bica_2008_line("DEMS5", "00 45 00", "-73 00 00", "NA", "0.50"),
                # 2020 lists it as a remnant only.
                bica_2008_line("DEMS9", "00 40 00", "-73 00 00", "EN", "0.50"),
            ],
        )
        write(
            new,
            [
                bica_2020_line("SMC-N3,DEMS1,BIS217", "00 31 40.5", "-73 47 42", "NC"),
                bica_2020_line("DEMS2", "00 37 15.0", "-72 59 41", "AN"),
                bica_2020_line("DEM5,BIS1", "00 45 00.0", "-73 00 00", "NA"),
                bica_2020_line("DEMS9", "00 40 00.0", "-73 00 00", "SNR"),
            ],
        )
        matcher = NebulaMatcher()
        staged = replace(
            bica.bica_2008(matcher), paths=tuple(old), updated_by=new
        ).staged()
        assert column(staged.rows, "catalogue_id") == [
            "30 Doradus",
            "NGC2032",
            "N1 (table5.dat:3)",
            "DEMS9",
        ]
        assert column(staged.rows, "names") == [
            ["30 Doradus", "NGC 2070", "LHA 120-N 157A", "ESO57EN6"],
            ["NGC 2032", "LHA 120-N 59Anw"],
            ["N 1", "DEM L 1"],
            ["DEM S 9"],
        ]
        assert column(staged.rows, "class") == [NEBULA] * 4
        assert column(staged.rows, "major_axis") == [960.0, 168.0, 30.0, 30.0]
        assert column(staged.rows, "minor_axis") == [960.0, 84.0, 30.0, 30.0]
        assert column(staged.rows, "position_angle") == [None, 30.0, None, None]
        assert staged.sky.radius[0] == pytest.approx(8 / 60)
        assert staged.hosts == [LMC, LMC, LMC, SMC]
        clusters = Bica2008(directory=tmp_path / "bica-2008", updated_by=new)
        assert column(clusters.stage().rows, "catalogue_id") == ["N1", "LH100"]
        staged = replace(
            bica.bica_2020(matcher), paths=(new,), supersedes=tuple(old)
        ).staged()
        assert column(staged.rows, "catalogue_id") == ["SMC-N3", "DEM5"]
        assert column(staged.rows, "names") == [
            ["LHA 115-N 3", "DEM S 1", "BIS 217", "DEM S 1se"],
            ["DEM S 5", "BIS 1"],
        ]
        assert column(staged.rows, "position_angle") == [None, None]
        assert staged.hosts == [SMC, SMC]

    def test_openngc_reads_the_nebulae_of_the_milky_way_and_the_clouds(self, tmp_path):
        given = {"MinAx": "30.00", "M": "008", "NGC": "6533"}
        lagoon = {**given, "Identifiers": "LBN 25,MWSC 2789", "Common names": "Lagoon"}
        path = write_openngc(
            tmp_path / "openngc.tar.gz",
            [
                ["NGC6523", "Neb", "18:03:41.27", "-24:22:48.6", "45.00", lagoon],
                ["NGC6533", "Dup", "18:03:41.27", "-24:22:48.6", ""],
                ["NGC2264", "Cl+N", "06:40:58.2", "+09:53:42", "20.00"]
                + [{"Common names": "Christmas Tree Cluster,Cone"}],
                ["IC0405", "Neb", "05:16:29.48", "+34:21:22.2", "50.00"],
                # M 33, and an H II region in it.
                ["NGC0598", "G", "01:33:50.89", "+30:39:36.6", "70.00"],
                ["NGC0604", "HII", "01:34:32.9", "+30:47:01", "1.00"],
                ["NGC0292", "G", "00:52:44.78", "-72:49:43.0", "300.00"]
                + [{"Common names": "Small Magellanic Cloud"}],
                ["NGC0249", "HII", "00:47:55.0", "-73:04:41", "3.00"],
                ["ESO056-115", "G", "05:23:34.5", "-69:45:22", "646.00"]
                + [{"Common names": "Large Magellanic Cloud"}],
                ["NGC2070", "HII", "05:38:42.36", "-69:06:03.2", "16.00"],
            ],
        )
        staged = OpenNgc(path=path).staged()
        assert column(staged.rows, "catalogue_id") == [
            "NGC 6523",
            "NGC 2264",
            "IC 405",
            "NGC 249",
            "NGC 2070",
        ]
        assert column(staged.rows, "names") == [
            ["NGC 6523", "M 8", "NGC 6533", "LBN 25", "Lagoon"],
            ["NGC 2264", "Cone"],
            ["IC 405"],
            ["NGC 249"],
            ["NGC 2070"],
        ]
        assert column(staged.rows, "class") == [NEBULA, NEBULA, NEBULA, HII, HII]
        assert column(staged.rows, "mint") == [True, False, True, True, True]
        assert column(staged.rows, "major_axis")[0] == pytest.approx(2700.0)
        assert column(staged.rows, "minor_axis")[0] == pytest.approx(1800.0)
        # The axes of a Cl+N row are its cluster's.
        assert column(staged.rows, "major_axis")[1] is None
        assert staged.hosts == [None, None, None, SMC, LMC]

    def test_openngc_holds_a_nebula_before_its_cluster(self, tmp_path):
        path = write_openngc(
            tmp_path / "openngc.tar.gz",
            [
                ["NGC2237", "Neb", "06:30:54.61", "+05:02:57.0", "80.00"],
                ["NGC2239", "Cl+N", "06:31:55.56", "+04:56:34.6", "9.30"]
                + [{"NGC": "2244"}],
                ["NGC2251", "Cl+N", "06:34:38.0", "+08:22:00", "10.00"],
            ],
        )
        matcher = NebulaMatcher()
        rosette = Sky.of(
            np.array([97.98]), np.array([4.96]), np.array([0.87]), 0.0, HII
        )
        matcher.match(
            ("wise-hii", "v3.0"),
            ["G206.316-02.103"],
            pa.array([["Rosette", "NGC 2244"]], pa.list_(pa.string())),
            np.zeros(1, np.int64),
            [None],
            rosette,
        )
        openngc = OpenNgc(matcher=matcher, path=path)
        openngc.match(no_idents())
        found = openngc.matched
        assert found is not None
        assert found.how.tolist() == [POSITION, LEFT, LEFT]
        assert found.claims[0] == ("wise-hii", "v3.0", "G206.316-02.103")
        assert len(matcher) == 1

    def test_openngc_a_nebula_outranks_the_cluster_in_it(self, tmp_path):
        path = write_openngc(
            tmp_path / "openngc.tar.gz",
            [
                ["NGC2174", "Neb", "06:09:23.62", "+20:39:34.5", "40.00"]
                + [{"Common names": "Monkey Head Nebula"}],
                ["NGC2175", "Cl+N", "06:09:39.55", "+20:29:15.3", "5.40"]
                + [{"Identifiers": "LBN 854"}],
                # At the Monkey Head, off its centre.
                ["IC0001", "Neb", "06:10:00.0", "+20:40:00", "30.00"],
            ],
        )
        matcher = NebulaMatcher()
        matcher.match(
            ("wise-hii", "v3.0"),
            ["G190.095+00.516"],
            pa.array([["LBN 854", "NGC 2175"]], pa.list_(pa.string())),
            np.zeros(1, np.int64),
            [None],
            Sky.of(np.array([92.35]), np.array([20.6]), np.array([0.4]), 0.0, HII),
        )
        openngc = OpenNgc(matcher=matcher, path=path)
        openngc.match(no_idents())
        found = openngc.matched
        assert found is not None
        assert found.how.tolist() == [POSITION, LEFT, LEFT]
        (batch,) = openngc.batches(no_idents())
        assert column(batch, "mint") == [True, False, False]

    def test_openngc_a_part_never_takes_its_wholes_nebula(self, tmp_path):
        part_of = (
            "This is part of the Galactic diffuse nebula NGC 7129.  Includes a star."
        )
        path = write_openngc(
            tmp_path / "openngc.tar.gz",
            [
                ["NGC7129", "Cl+N", "21:42:59.03", "+66:06:46.7", "2.10"]
                + [{"Identifiers": "LBN 497"}],
                ["IC5134", "Neb", "21:42:58.68", "+66:06:10.2", "7.59"]
                + [{"NED notes": part_of}],
                ["NGC3324", "Cl+N", "10:37:16.21", "-58:37:10.4", "4.80"]
                + [{"NED notes": "IC 2599 is a part of this emission nebula."}],
                ["IC2599", "HII", "10:37:27.09", "-58:44:00.2", "20.00"],
                ["NGC2078", "EmN", "05:39:39.0", "-69:44:36", "1.00"]
                + [{"NED notes": "Part of the NGC 2079 complex in the LMC."}],
                ["NGC2079", "HII", "05:39:38.0", "-69:46:24", "1.00"],
            ],
        )
        matcher = NebulaMatcher()
        matcher.match(
            ("vdb", "1966"),
            ["146"],
            pa.array([["LBN 497"]], pa.list_(pa.string())),
            np.zeros(1, np.int64),
            [None],
            Sky.of(
                np.array([325.74]), np.array([66.11]), np.array([0.07]), 0.0, NEBULA
            ),
        )
        openngc = OpenNgc(matcher=matcher, path=path)
        assert openngc.staged().wholes == [
            None,
            "NGC 7129",
            None,
            "NGC 3324",
            None,
            None,
        ]
        openngc.match(no_idents())
        found = openngc.matched
        assert found is not None
        assert found.how.tolist()[:2] == [NAME, LEFT]
        assert found.claims[0] == ("vdb", "1966", "146")


def dutra_bica(tmp_path: Path, sizes: dict[str, tuple[int, int]]) -> Path:
    """Dutra & Bica's table as VizieR's ASU TSV, arcmin axes by names."""
    return write(
        tmp_path / "cdn.tsv",
        [
            "MajAxis\tMinAxis\tNames",
            "arcmin\tarcmin\t ",
            "------\t------\t-----",
            *(f"{a:6.1f}\t{b:6.1f}\t{names}" for names, (a, b) in sizes.items()),
        ],
    )


OPENNGC_COLUMNS = [
    "Name",
    "Type",
    "RA",
    "Dec",
    "MajAx",
    "MinAx",
    "PosAng",
    "M",
    "NGC",
    "IC",
    "Identifiers",
    "Common names",
    "NED notes",
    "OpenNGC notes",
]


def write_openngc(path: Path, objects: list[list]) -> Path:
    """An OpenNGC archive whose `NGC.csv` holds the objects: Name, Type, RA,
    Dec, MajAx, and a dict of the other columns."""

    def line(given: list) -> str:
        other = given[5] if len(given) > 5 else {}
        values = dict(zip(OPENNGC_COLUMNS, given[:5])) | other
        return ";".join(values.get(name, "") for name in OPENNGC_COLUMNS)

    text = ";".join(OPENNGC_COLUMNS) + "\n"
    text += "".join(f"{line(given)}\n" for given in objects)
    data = text.encode()
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("OpenNGC/database_files/NGC.csv")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return path


def placed_idents(objects: dict[str, tuple[int, float, float]]) -> Idents:
    """SIMBAD objects by name: oid, ra and dec (deg)."""
    oids = np.array([oid for oid, _, _ in objects.values()], np.int64)
    order = np.argsort(oids)
    given = list(objects.values())
    basic = pa.table(
        {
            "oid": pa.array(oids[order], pa.int64()),
            "main_id": pa.array([list(objects)[i] for i in order], pa.string()),
            "otype": pa.array(["ISM"] * len(oids), pa.string()),
            "ra": pa.array([given[i][1] for i in order], pa.float64()),
            "dec": pa.array([given[i][2] for i in order], pa.float64()),
        }
    )
    empty = np.zeros(0, np.int64)
    names = spelling(pa.array(list(objects), pa.string()))
    return Idents.of(names, oids, empty, empty, basic, empty)


def no_idents() -> Idents:
    names = pa.array([], pa.string())
    basic = pa.table(
        {
            "oid": pa.array([], pa.int64()),
            "main_id": pa.array([], pa.string()),
            "otype": pa.array([], pa.string()),
            "ra": pa.array([], pa.float64()),
            "dec": pa.array([], pa.float64()),
        }
    )
    empty = np.zeros(0, np.int64)
    return Idents.of(spelling(names), empty, empty, empty, basic, empty)


class TestPasses:
    """The nebula passes, matched, minted in the Extended table under the
    Milky Way, with the parts under their whole."""

    @pytest.fixture
    def catalogues(self, tmp_path):
        green = write(
            tmp_path / "snrs.dat",
            [
                green_line("G074.0-08.5", "Cygnus Loop"),
                # A smaller remnant in the same cell takes the later serial.
                green_line("G074.1-08.5", "Small", size="   10", minor="   10"),
            ],
        )
        ced = write(
            tmp_path / "ced.dat",
            [
                ced_line("182a", "NGC 6960", "21 41.5", "+30 22", " 41.3", " -8.6"),
                ced_line("182b", "NGC 6992", "21 52.2", "+31 19", " 43.4", " -9.6"),
            ],
        )
        lbn = write(
            tmp_path / "lbn.dat",
            [
                fixed(
                    {
                        2: "191",
                        7: " 74.00",
                        14: " -8.50",
                        36: " 210",
                        41: "160",
                        45: "  7.000",
                        55: "0",
                        61: "NGC 6960",
                    }
                )
            ],
        )
        matcher = NebulaMatcher(nebula_ingest.PARTS)
        return (
            Green(matcher=matcher, path=green),
            LyndsBright(matcher=matcher, path=lbn),
            Cederblad(matcher=matcher, path=ced),
        )

    @pytest.fixture
    def ingested(self, catalogues, root, backup):
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: no_idents(), galaxies={}
                ),
            )
            run.commit()
        return root

    def test_one_id_per_nebula_under_the_milky_way(self, catalogues, ingested):
        root = ingested
        green, lbn, ced = catalogues
        loop = id_of(root, green.source, "G074.0-08.5")
        small = id_of(root, green.source, "G074.1-08.5")
        assert table_of(np.array([loop]))[0] == EXTENDED_TABLE
        # LBN 191 is the whole loop by its size, under the name of a part.
        assert id_of(root, lbn.source, "191") == loop
        veil = id_of(root, ced.source, "182a")
        assert veil not in (loop, 0)
        # The larger of two new nebulae of a cell takes the first serial.
        assert cell_of(loop) == cell_of(small)
        assert serial_of(loop) < serial_of(small)
        meta = table_rows(root, "metadata")
        parents = dict(zip(column(meta, "id"), column(meta, "parent")))
        classes = dict(zip(column(meta, "id"), column(meta, "class")))
        names = dict(zip(column(meta, "id"), column(meta, "name")))
        milky_way = id_of(root, galaxies_list.GALAXY_LIST, MILKY_WAY)
        assert parents[loop] == milky_way
        assert parents[veil] == loop
        assert parents[id_of(root, ced.source, "182b")] == loop
        assert classes[loop] == REMNANT
        assert classes[veil] == NEBULA
        assert names[loop] == "Cygnus Loop"
        extended = table_rows(root, "extended")
        assert loop in column(extended, "id")
        assert Registry(root).lookup("lbn", "1965", ["191"])[0] == loop


def test_the_passes_follow_the_source_order_and_have_manifest_entries():
    found = nebula_ingest.catalogues()
    assert [c.source.name for c in found] == [
        *NEBULA_SOURCES,
        *NEBULA_VALUE_SOURCES,
    ]
    assert {c.source.home for c in found} == {EXTENDED_TABLE}
    assert len({id(c.matcher) for c in found}) == 1
    for catalogue in found:
        key = build.GALAXY_SOURCE_CATALOGUES[catalogue.source.name]
        assert build.GALAXY_CATALOGUE_TIERS[key] in (
            licences.OPEN,
            licences.NON_COMMERCIAL,
        )
