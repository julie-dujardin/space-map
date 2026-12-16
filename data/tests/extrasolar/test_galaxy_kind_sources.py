"""The catalogues of galaxy kinds, and the galaxies that their rows claim."""

import csv
import io
import logging
import math
import tarfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from astropy.io import fits

from space_map_data.constants.galaxies.cosmology import H0
from space_map_data.constants.galaxies.families import HUBBLE_TYPES
from space_map_data.export.extrasolar import build
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.cosmology import redshift_of_comoving
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import (
    bass,
    buta,
    bzcat,
    centres,
    desivast,
    fermi_4lac,
    galaxy_zoo,
    herrera_endoqui,
    lvg,
    nair_abraham,
    openngc,
    pustilnik,
    three_crr,
)
from space_map_data.extrasolar.galaxies.sources.centres import (
    Centres,
    Listed,
    Placed,
)
from space_map_data.extrasolar.galaxies.sources.hecate import SOURCE as HECATE_SOURCE
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    BASS_DR2,
    BLACK_HOLE_MASS_SOURCES,
    BUTA_2015,
    CROSS_ID,
    DESIVAST,
    FERMI_4LAC,
    GALAXY_ZOO_DESI,
    HECATE,
    KIND_SOURCES,
    NAIR_ABRAHAM_2010,
    REDSHIFT,
    ROMA_BZCAT,
    SGA_2020,
    THREE_CRR,
)
from space_map_data.skycultures import licences
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
from tests.extrasolar.test_galaxy_ned_lvs import merged
from tests.extrasolar.test_galaxy_salo import vizier

# SIMBAD objects: oid, main id, ra, dec, names, PGC numbers.
OBJECTS = [
    (21, "NGC  1300", 49.92081, -19.41111, ["NGC 1300"], [12412]),
    (22, "M 100", 185.72875, 15.82181, ["M 100", "NGC 4321"], [40153]),
    (23, "UGC 12893", 0.11866, 17.22030, ["UGC 12893"], []),
    # SIMBAD's NGC 5744, which HECATE puts far away.
    (24, "NGC  5744", 220.98272, -18.48390, ["NGC 5744"], [52761]),
]


def idents() -> Idents:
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


def hecate_places() -> Positions:
    """HECATE's places of NGC 1300 and of PGC 52761, 2,300″ from SIMBAD's."""
    return Positions(
        "HECATE",
        np.array([12412, 52761]),
        np.array([49.92081, 221.661063]),
        np.array([-19.41111, -18.513269]),
    )


def survey(ids: list[str], ra: list[float], dec: list[float], z: list[float]):
    """A catalogue of galaxy rows that claim DESI TARGETIDs."""
    found, found_z = np.array(ids), np.array(z)
    return lambda: Placed(
        ("desi", "targetid"),
        np.array(ra),
        np.array(dec),
        lambda at: (found[at], found_z[at]),
    )


def cross_ids(given: list[list[str]]) -> pa.Array:
    """Lists of cross ids, each written `catalogue/release/id`."""
    return pa.array(
        [[dict(zip(CROSS_ID.names, x.split("/"))) for x in row] for row in given],
        pa.list_(CROSS_ID),
    )


def galaxy_rows(
    ids: list[str],
    ra: list[float],
    dec: list[float],
    claimed: list[list[str]],
    linked: list[list[str]],
) -> pa.Table:
    """Pass rows of a galaxy catalogue, at z 0.005."""
    return pa.table(
        {
            "catalogue_id": ids,
            "match_ra": ra,
            "match_dec": dec,
            "match_z": [0.005] * len(ids),
            "claims": cross_ids(claimed),
            "links": cross_ids(linked),
        }
    )


def claims(table: pa.Table) -> dict[str, set[str]]:
    return {
        row["catalogue_id"]: {
            "/".join((c["catalogue"], c["release"], c["catalogue_id"]))
            for c in row["claims"]
        }
        for row in table.to_pylist()
    }


def listed(n: int, **given) -> Listed:
    return Listed(
        [f"row {at}" for at in range(n)],
        np.full(n, 10.0),
        np.full(n, 0.0),
        {"bar": np.array([True] * n, object)},
    )._replace(**given)


class TestCentres:
    """A row claims its galaxy by its PGC number, else its names, else the
    nearest centre within the radius at an agreeing redshift."""

    @pytest.fixture
    def found(self) -> Centres:
        """HECATE rows of NGC 1300 and M 100, which link SIMBAD's M 100, and
        DESI rows; 1005 is 6″ from 1001."""
        given = Centres(
            Places((hecate_places,)),
            (
                survey(
                    ["1001", "1002", "1003", "1004", "1005"],
                    [10.0, 20.0, 30.0, float("nan"), 10.0 + 6 / 3600],
                    [0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.05, 0.02, float("nan"), 0.0, 0.06],
                ),
            ),
        )
        rows = galaxy_rows(
            ["12412", "40153"],
            [49.92081, 185.72875],
            [-19.41111, 15.82181],
            [["pgc/leda/12412"], ["pgc/leda/40153"]],
            [[], ["simbad/oid/22"]],
        )
        given.place([(HECATE_SOURCE, [rows])])
        return given

    def test_a_pgc_number_with_a_place(self, found):
        rows = listed(
            3,
            ra=np.array([49.9, 185.7, 10.0]),
            dec=np.array([-19.4, 15.8, 0.0]),
            # No pass row holds 99, so its row matches by position.
            pgc=np.array([12412, 40153, 99]),
        )
        table = found.rows(centres.source(BUTA_2015), idents(), rows, 10.0)
        assert claims(table) == {
            "row 0": {"pgc/leda/12412"},
            "row 1": {"pgc/leda/40153"},
            "row 2": {"desi/targetid/1001"},
        }
        assert table["mint"].to_pylist() == [False] * 3
        assert table["bar"].to_pylist() == [True] * 3

    def test_names_link_through_simbad(self, found):
        rows = listed(
            2,
            ra=np.array([185.72875, 20.0]),
            dec=np.array([15.82181, 0.0]),
            names=[["NGC 4321"], ["no such galaxy"]],
        )
        table = found.rows(centres.source(BUTA_2015), idents(), rows, 10.0)
        assert claims(table) == {
            "row 0": {"pgc/leda/40153", "simbad/oid/22"},
            "row 1": {"desi/targetid/1002"},
        }

    def test_a_claim_that_no_pass_row_holds_tries_the_position(self, found):
        """SIMBAD and HECATE's places know PGC 52761 and UGC 12893, but no
        pass row claims or links them."""
        rows = listed(
            2,
            ra=np.array([20.0, 30.0]),
            dec=np.array([0.0, 0.0]),
            pgc=np.array([52761, 0]),
            names=[[], ["UGC 12893"]],
        )
        table = found.rows(centres.source(BUTA_2015), idents(), rows, 10.0)
        assert claims(table) == {
            "row 0": {"desi/targetid/1002"},
            "row 1": {"desi/targetid/1003"},
        }

    def test_a_name_whose_number_a_catalogue_puts_far_adds_nothing(self, found, caplog):
        rows = listed(
            1,
            ra=np.array([220.98272]),
            dec=np.array([-18.48390]),
            names=[["NGC 5744"]],
        )
        with caplog.at_level(logging.WARNING):
            table = found.rows(centres.source(BUTA_2015), idents(), rows, 10.0)
        assert table.num_rows == 0
        assert "farther than 300″" in caplog.text

    def test_a_position_within_the_radius_and_the_redshift(self, found):
        rows = listed(
            5,
            # 3″ off row 1001; 20″ off 1002; 2″ off 1003, which has no z.
            ra=np.array([10.0, 10.0, 20.0, 30.0, 10.0]),
            dec=np.array([3 / 3600, 3 / 3600, 20 / 3600, 2 / 3600, 0.0]),
            z=np.array([0.051, 0.06, 0.02, 0.5, math.nan]),
        )
        table = found.rows(
            centres.source(NAIR_ABRAHAM_2010), idents(), rows, 10.0, dz=0.003
        )
        # Row 1's z disagrees with its nearest centre, 1001, and agrees with
        # the next, 1005. Row 4 claims what row 0 claims.
        assert claims(table) == {
            "row 0": {"desi/targetid/1001"},
            "row 1": {"desi/targetid/1005"},
            "row 3": {"desi/targetid/1003"},
        }

    def test_the_pass_rows_are_centres(self, found):
        rows = listed(1, ra=np.array([49.92081]), dec=np.array([-19.41111 + 2 / 3600]))
        table = found.rows(centres.source(BUTA_2015), idents(), rows, 10.0)
        source = (HECATE_SOURCE.catalogue, HECATE_SOURCE.release)
        assert claims(table) == {"row 0": {"/".join((*source, "12412"))}}

    @pytest.mark.parametrize(
        ("spectrum_z", "row_z", "galaxy_limit", "skipped"),
        [
            (0.3, math.nan, None, True),
            (0.004, math.nan, None, False),
            # A row at the spectrum's redshift is of the galaxy behind.
            (0.3, 0.3, None, False),
            # The galaxy's best-ranked distance allows the spectrum.
            (0.3, math.nan, 0.5, False),
            # The row at z 0.005 is above its galaxy's limit: it is of
            # another galaxy that shares its ids.
            (0.3, math.nan, 0.001, False),
        ],
    )
    def test_a_spectrum_above_a_galaxy_limit_is_skipped(
        self, spectrum_z, row_z, galaxy_limit, skipped
    ):
        """A dwarf of LVG whose row allows z 0.013 at most, and a DESI
        spectrum 1″ east of it. The row sits on the spectrum."""
        east = 10.0 + 1 / 3600
        given = Centres(surveys=(survey(["1001"], [east], [0.0], [spectrum_z]),))
        dwarf = galaxy_rows(["7"], [10.0], [0.0], [[]], [[]]).append_column(
            "match_z_limit", pa.array([0.013], pa.float32())
        )
        given.place(
            [(lvg.SOURCE, [dwarf])],
            None
            if galaxy_limit is None
            else lambda t: np.full(t.num_rows, galaxy_limit),
        )
        rows = listed(1, ra=np.array([east]), dec=np.array([0.0]), z=np.array([row_z]))
        table = given.rows(centres.source(GALAXY_ZOO_DESI), idents(), rows, 2.0)
        lvg_id = f"{lvg.SOURCE.catalogue}/{lvg.SOURCE.release}/7"
        assert claims(table) == {"row 0": {lvg_id if skipped else "desi/targetid/1001"}}

    def test_close_frees_the_index(self, found):
        found.rows(centres.source(BUTA_2015), idents(), listed(1), 10.0)
        found.close()
        assert found._tree is None
        assert found._placed == []

    def test_no_catalogue_of_centres(self):
        table = Centres().rows(centres.source(BUTA_2015), idents(), listed(1), 10.0)
        assert table.num_rows == 0


class TestButa:
    """⟨F⟩ gives the bar, a variety with an r or an R the ring."""

    def test_rows(self, tmp_path):
        path = tmp_path / "cvrhs.tsv"
        vizier(
            path,
            ["Name", "f_Name", "<T>", "<F>", "<Type>", "_RA", "_DE"],
            [
                [
                    "NGC 1300  ",
                    " ",
                    " 4.0",
                    " 1.00",
                    "(R')SB(r)bc",
                    "049.92081",
                    "-19.41111",
                ],
                [
                    "NGC 4321  ",
                    " ",
                    " 4.0",
                    " 0.25",
                    r"S\underline{A}B(s)bc",
                    "185.72875",
                    "+15.82181",
                ],
                [
                    "UGC 12893 ",
                    " ",
                    "11.0",
                    "     ",
                    "dSA(l)0^o^ / Sph",
                    "000.11866",
                    "+17.22030",
                ],
                [
                    "NGC 4736  ",
                    " ",
                    " 2.0",
                    " 0.50",
                    "(R)SAB(rl)ab",
                    "192.72109",
                    "+41.12046",
                ],
                [
                    "NGC 1023  ",
                    " ",
                    "-2.0",
                    " 0.00",
                    "(L)SA(l)0^o^",
                    "040.10002",
                    "+39.06326",
                ],
            ],
        )
        found = buta.read(path)
        assert found.ids == [
            "NGC 1300",
            "NGC 4321",
            "UGC 12893",
            "NGC 4736",
            "NGC 1023",
        ]
        assert found.names is not None
        assert found.names[1] == ["NGC 4321"]
        assert found.values["bar"].tolist() == [True, False, None, True, False]
        assert found.values["ring"].tolist() == [True, False, False, True, False]
        assert found.ra[0] == pytest.approx(49.92081)

    def test_ringed(self):
        assert buta.ringed("SA(rs)bc")
        assert buta.ringed(r"SAB(r\underline{s})b\underline{c}:")
        assert buta.ringed("(R_1_)SB(underline{ r}'l,bl,nr,nb)0/a")
        assert buta.ringed("SB(rs,x_1_r)cd")
        assert buta.ringed("(RxR')SAB(s)ab: pec")
        assert buta.ringed("SA(s,nr)b")
        assert not buta.ringed("SB(s)m sp")
        assert not buta.ringed("SA(l,bl,nb)0^+^")
        assert buta.ringed("") is None

    def test_notes_are_no_ring(self):
        """NGC 520 and the other notes of Table 2 name no ring variety."""
        for cvrhs in (
            "Pec (merger)",
            "S pec (merger?)",
            "Pec (adv. merger)",
            "Pec (merger, tails)",
            "S0^+^ (PR?)",
            "SA(s)b sp / SA0^o^ (PRG?)",
            "S pec / RG?",
            "Im pec (partial RG?)",
            "SA(s)b (AGN)",
        ):
            assert buta.ringed(cvrhs) is False, cvrhs


class TestHerreraEndoqui:
    """A bar feature gives the bar; a feature with an r or an R other than a
    bar gives the ring. An uncertain feature (quality 3) alone gives null."""

    def test_rows(self, tmp_path):
        path = tmp_path / "table2.tsv"
        rows = [
            ("NGC1300", "bar", "1", "049.92081", "-19.41111"),
            ("NGC1300", "rs", "2", "049.92081", "-19.41111"),
            ("NGC4321", "bar", "1", "185.72875", "+15.82181"),
            ("NGC4736", "R'L", "1", "192.72109", "+41.12046"),
            ("NGC1023", "l", "1", "040.10002", "+39.06326"),
            ("NGC1023", "nb", "1", "040.10002", "+39.06326"),
            ("ESO012-014", "bar", "3", "000.68417", "-80.34639"),
            ("ESO012-014", "r", "3", "000.68417", "-80.34639"),
            ("NGC4736", "bar", "3", "192.72109", "+41.12046"),
            ("NGC4321", "r", "3", "185.72875", "+15.82181"),
            ("NGC4321", "rs", "1", "185.72875", "+15.82181"),
        ]
        vizier(
            path,
            ["Name", "Class", "Type", "sma", "Qual", "Simbad", "_RA", "_DE"],
            [
                [n, "SB(rs)bc", t, "14.0", q, "Simbad", ra, de]
                for n, t, q, ra, de in rows
            ],
        )
        found = herrera_endoqui.read(path)
        assert found.ids == ["NGC1300", "NGC4321", "NGC4736", "NGC1023", "ESO012-014"]
        assert found.values["bar"].tolist() == [True, True, None, False, None]
        # A bar alone is no ring, though its name holds an r.
        assert found.values["ring"].tolist() == [True, True, True, False, None]
        assert found.names == [
            ["NGC1300"],
            ["NGC4321"],
            ["NGC4736"],
            ["NGC1023"],
            ["ESO012-014"],
        ]


class TestNairAbraham:
    """The bit masks give the bar, the ring and the tidal features."""

    def test_rows(self, tmp_path):
        path = tmp_path / "table2.tsv"
        given = [
            # Bar, Ring, Int.
            ("J155341.74-003422.84", "0.078", "2", "4", "16"),
            ("J155146.83-000618.62", "0.055", "128", "0", "4"),
            ("J154453.22+002415.48", "0.034", "64", "8", "0"),
            ("J154711.32+002424.81", "0.033", "0", "0", "258"),
            # Ansae, a peanut, and a strong bar with ansae.
            ("J101010.10+101010.10", "0.040", "16", "0", "0"),
            ("J101010.20+101010.20", "0.040", "32", "0", "0"),
            ("J101010.30+101010.30", "0.040", "18", "0", "0"),
        ]
        vizier(
            path,
            ["SDSS", "zs", "Bar", "Ring", "Int", "_RA", "_DE"],
            [[n, z, b, r, i, "238.42392", "-0.57301"] for n, z, b, r, i in given],
        )
        found = nair_abraham.read(path)
        assert found.ids[0] == "SDSS J155341.74-003422.84"
        assert found.z is not None
        assert found.z.tolist() == pytest.approx(
            [0.078, 0.055, 0.034, 0.033, 0.04, 0.04, 0.04]
        )
        assert found.values["bar"].tolist() == [
            True,
            None,
            False,
            False,
            None,
            None,
            True,
        ]
        assert found.values["ring"].tolist() == [True, False, True, False] + [False] * 3
        assert (
            found.values["interacting"].tolist()
            == [True, None, False, True] + [False] * 3
        )
        assert found.names is None


def write_openngc(path: Path) -> Path:
    columns = ["Name", "Type", "RA", "Dec", "Hubble", "M", "Identifiers"]
    files = {
        "NGC.csv": [
            ["NGC1300", "G", "03:19:41.08", "-19:24:40.9", "SBbc", "", "PGC 012412"],
            ["NGC4321", "G", "12:22:54.90", "+15:49:20.6", "SABb", "100", "UGC 07450"],
            ["NGC0224", "G", "00:42:44.35", "+41:16:08.6", "Sb", "031", "PGC 002557"],
            ["NGC0628", "G", "01:36:41.75", "+15:47:01.2", "SAc", "074", "PGC 005974"],
            ["NGC0002", "**", "00:08:27.05", "+27:43:03.6", "", "", ""],
        ],
        "addendum.csv": [
            ["IC2574", "G", "10:28:23.48", "+68:24:43.7", "IB", "", ""],
            ["IC1613", "G", "01:04:47.79", "+02:07:04.0", "IAB", "", ""],
        ],
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, rows in files.items():
            text = io.StringIO()
            writer = csv.writer(text, delimiter=";")
            writer.writerow(columns)
            writer.writerows(rows)
            data = text.getvalue().encode()
            info = tarfile.TarInfo(f"OpenNGC-20260501/database_files/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


class TestOpenngc:
    """The family of a galaxy row's Hubble type gives its bar. A type with no
    family gives null."""

    def test_rows(self, tmp_path):
        found = openngc.read(write_openngc(tmp_path / "OpenNGC.tar.gz"))
        assert found.ids == [
            "NGC1300",
            "NGC4321",
            "NGC0224",
            "NGC0628",
            "IC2574",
            "IC1613",
        ]
        assert found.values["bar"].tolist() == [True, True, None, False, True, True]
        assert found.pgc is not None
        assert found.names is not None
        assert found.pgc.tolist() == [12412, 0, 2557, 5974, 0, 0]
        assert found.names[1] == ["NGC4321", "M 100"]
        assert found.ra[0] == pytest.approx(15 * (3 + 19 / 60 + 41.08 / 3600))
        assert found.dec[0] == pytest.approx(-(19 + 24 / 60 + 40.9 / 3600))


class TestHubbleTypes:
    """A revised Hubble type gives its shape family with any family letters,
    varieties and text after the stage."""

    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            ("E", "elliptical"),
            ("E2", "elliptical"),
            ("E+0-1 pec", "elliptical"),
            ("S0/a", "lenticular"),
            ("SB0/a", "lenticular"),
            ("SAB(s)0/a", "lenticular"),
            ("S0-", "lenticular"),
            ("Sbc", "spiral"),
            ("SA(s)b:", "spiral"),
            ("SAB(rs)bc", "spiral"),
            ("SB(s)m pec", "spiral"),
            ("Im-", "irregular"),
            ("Irr", "irregular"),
            ("IB(s)m", "irregular"),
            ("S0em", None),
            ("Sph", None),
            ("dE", None),
            ("BCD", None),
        ],
    )
    def test_types(self, kind, expected):
        found = [family for family, type_ in HUBBLE_TYPES.items() if type_.search(kind)]
        assert found == ([expected] if expected else [])


class TestGalaxyZoo:
    """Only a bar or a merger vote over 0.5 stages, as true."""

    def test_rows(self, tmp_path, caplog):
        path = tmp_path / "gz.parquet"
        pq.write_table(
            pa.table(
                {
                    "dr8_id": ["1_1", "1_2", "1_3", "1_4"],
                    "ra": [10.0, 11.0, 12.0, 13.0],
                    "dec": [1.0, 1.0, 1.0, 1.0],
                    "bar_strong_fraction": [0.4, None, 0.1, 0.2],
                    "bar_weak_fraction": [0.2, None, 0.1, 0.2],
                    "merging_merger_fraction": [0.1, 0.8, 0.2, None],
                }
            ),
            path,
        )
        with caplog.at_level(logging.INFO):
            found = galaxy_zoo.read(path)
        assert found.ids == ["1_1", "1_2"]
        assert found.values["bar"].tolist() == [True, None]
        assert found.values["interacting"].tolist() == [None, True]
        assert "of 4 galaxies, 1 have a bar and 1 a merger" in caplog.text


class TestHecateActivity:
    """HECATE's CLASS_SP gives a Seyfert and a LINER their class."""

    def test_classes(self, tmp_path):
        lines = [
            hecate_line(100 + at, 10.0 + at, 5.0, 3000.0)[:792] + code
            for at, code in enumerate((" 1", " 2", " 3", "-1"))
        ]
        write_gz(tmp_path / "hecate.dat.gz", lines)
        staged = Hecate(tmp_path).staged()
        assert staged["activity_class"].to_pylist() == ["seyfert", "liner", None, None]


class TestOwnIds:
    """A row whose id is a survey row's claims that id where the survey
    holds it; else it matches by position."""

    def test_claims(self, caplog):
        found = Centres(
            surveys=(
                survey(
                    ["1001", "1002", "1003"],
                    [10.0, 20.0, 30.0],
                    [0.0, 0.0, 0.0],
                    [0.05, 0.02, 0.02],
                ),
            ),
        )
        rows = listed(
            4,
            # 1″ off survey row 1002; 1″ off 1003 at another z; far from all.
            ra=np.array([10.0, 20.0 + 1 / 3600, 30.0 + 1 / 3600, 40.0]),
            dec=np.array([0.0, 0.0, 0.0, 0.0]),
            z=np.array([0.05, 0.0201, 0.05, 0.02]),
            claim=("desi", "targetid"),
        )._replace(
            ids=["1001", "2002", "2003", "2004"],
            values={"in_void": np.ones(4, bool)},
        )
        with caplog.at_level(logging.INFO):
            table = found.rows(centres.source(DESIVAST), idents(), rows, 1.5, dz=0.001)
        assert claims(table) == {
            "1001": {"desi/targetid/1001"},
            "2002": {"desi/targetid/1002"},
        }
        assert "their own id 1" in caplog.text
        assert "position 1" in caplog.text


PUSTILNIK_LINES = {
    "table2.dat": [
        (
            "PGC000083                    J000106.5+322241  542   8  815  667 17.14"
            "  0.22 -12.89 -14.72  4.09 25"
        ),
        (
            "AGC102728                    J000021.4+310119  566   5  836  685 19.40"
            "  0.20 -10.66         4.17 25"
        ),
    ],
    "table3.dat": [
        (
            "NGC0055                      J001453.6-391148  129   1  111  153  8.39"
            "  0.06 -18.28 -20.14  1.69 10"
        ),
        (
            "SDSS                         J070623.4+302051  952  15  916 1269 19.15"
            "  0.32 -12.31         8.53 12 pair with J070627.5+301920"
        ),
    ],
}


class TestPustilnik:
    """Each galaxy of tables 2 and 3 is in a void."""

    def test_rows(self, tmp_path):
        for name, lines in PUSTILNIK_LINES.items():
            (tmp_path / name).write_text("\n".join(lines) + "\n")
        found = pustilnik.read(tmp_path)
        assert found.ids == [
            "PGC000083",
            "AGC102728",
            "NGC0055",
            "SDSS J070623.4+302051",
        ]
        assert found.values["in_void"].tolist() == [True] * 4
        assert found.pgc is not None
        assert found.pgc.tolist() == [83, 0, 0, 0]
        assert found.names == [["PGC000083"], ["AGC102728"], ["NGC0055"], []]
        assert found.z is not None
        assert found.z[2] == pytest.approx(129 / 299792.458)
        assert found.ra[2] == pytest.approx(15 * (14 / 60 + 53.6 / 3600))
        assert found.dec[2] == pytest.approx(-(39 + 11 / 60 + 48 / 3600))


def write_desivast(directory: Path) -> Path:
    """One cap: a hole of radius 10 at x = 100 and five galaxies of the sample.
    The last two are outside the void search (OUT 1), one in the hole."""
    holes = fits.BinTableHDU.from_columns(
        [
            fits.Column(name=c, format="D", array=np.array([v]))
            for c, v in (("X", 100.0), ("Y", 0.0), ("Z", 0.0), ("RADIUS", 10.0))
        ],
        name="HOLES",
    )
    fits.HDUList([fits.PrimaryHDU(), holes]).writeto(
        directory / desivast.HOLES.format("NGC")
    )
    x = [105.0, 0.0, 0.0, 300.0, 95.0]
    y = [0.0, 100.0, 0.0, 0.0, 0.0]
    z = [0.0, 0.0, 100.0, 0.0, 0.0]
    galaxies = fits.BinTableHDU.from_columns(
        [
            fits.Column(
                name="TARGET", format="K", array=np.array([11, 12, 13, 14, 15])
            ),
            fits.Column(name="X", format="D", array=np.array(x)),
            fits.Column(name="Y", format="D", array=np.array(y)),
            fits.Column(name="Z", format="D", array=np.array(z)),
            fits.Column(name="OUT", format="K", array=np.array([0, 0, 0, 1, 1])),
        ],
        name="GALZONE",
    )
    fits.HDUList([fits.PrimaryHDU(), galaxies]).writeto(
        directory / desivast.GALAXIES.format("NGC")
    )
    return directory


class TestDesivast:
    """A VoidFinder hole holds a void galaxy; the rest of the sample inside
    the void search is not in a void. A galaxy outside it gives nothing."""

    def test_rows(self, tmp_path, monkeypatch):
        monkeypatch.setattr(desivast, "CAPS", ("NGC",))
        found = desivast.read(write_desivast(tmp_path))
        assert found.ids == ["11", "12", "13"]
        assert found.values["in_void"].tolist() == [True, False, False]
        assert found.claim == ("desi", "targetid")
        assert found.ra.tolist() == pytest.approx([0.0, 90.0, 0.0])
        assert found.dec.tolist() == pytest.approx([0.0, 0.0, 90.0])
        # 100 Mpc/h comoving.
        assert found.z is not None
        assert found.z[1] == pytest.approx(redshift_of_comoving(100 * 100 / H0))
        assert found.z[1] == pytest.approx(0.0336, abs=1e-4)

    def test_in_holes(self):
        inside = desivast.in_holes(
            np.array([[0.0, 0, 0], [3.0, 0, 0], [9.0, 0, 0]]),
            np.array([[0.0, 0, 0], [10.0, 0, 0]]),
            np.array([1.0, 2.0]),
        )
        assert inside.tolist() == [True, False, True]


BASS_LINES = [
    (
        "   4  2MASXJ00032742+2739173              0.8642482  27.6547253   Sy2       "
        " 0.03978371 OIII         175.6  7.89 Vdisp    44.52 -1.55"
    ),
    (
        " 547  2MASXJ11315154-1231587            172.964776  -12.532959    Sy1/Lense "
        " 0.65427467 OIII Broad  3922.4  8.79 Hb       47.18  0.21"
    ),
    (
        " 115  2MASXJ02141794+5144520             33.5747538  51.747763    BZG       "
        " 0.04976134 Gal Temp     221.2                44.71"
    ),
    (
        "1077B MCG+04-48-002               d     307.146087   25.733383    Sy1.9     "
        " 0.01327178 OIII          57.4  7.98 Vdisp    44.25 -1.91"
    ),
]


def bass_line(number: int, name: str, ra: float, dec: float, kind: str, z: float):
    """A line of table 9, its fields at the bytes of the ReadMe."""
    return f"{number:>4}  {name:<27} {'':5} {ra:11.7f} {dec:13.9f} {kind:<9} {z:11.8f}"


class TestBass:
    """A Seyfert type gives the activity class, a beamed type the radio
    class of a blazar."""

    def test_rows(self, tmp_path):
        path = tmp_path / "table9.dat"
        # A beamed AGN with broad lines and no redshift.
        quasar = BASS_LINES[2].replace("115 ", "99  ").replace("BZG", "BZQ")
        quasar = quasar[:76] + " " * 11 + quasar[87:]
        path.write_text("\n".join([*BASS_LINES, quasar]) + "\n")
        found = bass.read(path)
        assert found.ids == ["4", "547", "115", "1077B", "99"]
        assert found.values["activity_class"].tolist() == [
            "seyfert-2",
            "seyfert-1",
            None,
            "seyfert-1.9",
            None,
        ]
        assert found.values["radio_class"].tolist() == [
            None,
            None,
            "bl-lac",
            None,
            "fsrq",
        ]
        assert found.names is not None
        assert found.names[3] == ["MCG+04-48-002"]
        assert found.z is not None
        assert found.z[0] == pytest.approx(0.03978371)
        assert math.isnan(found.z[4])
        assert found.ra[3] == pytest.approx(307.146087)

    def test_an_unknown_type_fails(self, tmp_path):
        path = tmp_path / "table9.dat"
        path.write_text(BASS_LINES[0].replace("Sy2 ", "LIN ") + "\n")
        with pytest.raises(ValueError, match="LIN"):
            bass.read(path)


def three_crr_line(name, z, fr, ra, dec, kind) -> str:
    """A line of the ASCII table, with the other fields as in the file."""
    return (
        f"{name:<10}0000+000 {z:<9}18.3         0.57      {fr:<9}92              "
        f"[155]              [606]            {ra} {dec} [44]             {kind:<5}"
        "2700  917   0.340  72.4                908e21             13.28       "
        "12.15       11.52       --          01 07 24.955 +32 24 45.15 J0107+324    "
    )


class TestThreeCrr:
    """A radio galaxy gives its FR class; a quasar or a compact source gives
    no row. The B1950 positions move to ICRS."""

    def test_rows(self, tmp_path):
        path = tmp_path / "database.txt"
        lines = [
            "3CRR name IAU name Redshift ...",
            "-" * 40,
            three_crr_line("3C31", "0.0167", "1", "01 04 39.100", "+32 08 43.30", "0"),
            three_crr_line("3C48", "0.367", "0", "01 34 49.823", "+32 54 20.39", "3"),
            three_crr_line("3C9", "2.012", "2", "00 17 49.944", "+15 24 16.21", "3"),
            three_crr_line(
                "4C74.16", "0.81", "2", "10 09 49.660", "+74 52 29.80", "-1"
            ),
        ]
        path.write_text("\n".join(lines) + "\n")
        found = three_crr.read(path)
        assert found.ids == ["3C31", "4C74.16"]
        assert found.values["radio_class"].tolist() == ["fr-i", "fr-ii"]
        assert found.names == [["3C31"], ["4C74.16"]]
        assert found.z is not None
        assert found.z.tolist() == pytest.approx([0.0167, 0.81])
        # SIMBAD's NGC 383, the host of 3C 31: 01 07 24.959 +32 24 45.21.
        assert found.ra[0] == pytest.approx(15 * (1 + 7 / 60 + 24.959 / 3600), abs=1e-3)
        assert found.dec[0] == pytest.approx(32 + 24 / 60 + 45.21 / 3600, abs=1e-3)

    def test_a_line_of_another_format_fails(self, tmp_path):
        path = tmp_path / "database.txt"
        path.write_text("header\n----\n3C31 0104+321 0.0167\n")
        with pytest.raises(ValueError, match="no 3CRR row"):
            three_crr.read(path)


def write_4lac(path: Path, given: list[tuple[str, str, str, float, float, float]]):
    """A 4LAC table: name, class, ASSOC1, counterpart position and z."""
    names, classes, assoc, ra, dec, z = map(list, zip(*given))
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.BinTableHDU.from_columns(
                [
                    fits.Column(name="Source_Name", format="18A", array=names),
                    fits.Column(name="CLASS", format="5A", array=classes),
                    fits.Column(name="ASSOC1", format="30A", array=assoc),
                    fits.Column(name="RA_Counterpart", format="D", array=ra),
                    fits.Column(name="DEC_Counterpart", format="D", array=dec),
                    fits.Column(name="Redshift", format="E", array=z),
                ]
            ),
        ]
    ).writeto(path)


class TestFermi4lac:
    """rdg, bll, fsrq and bcu give the radio class; other classes stage
    nothing."""

    def test_rows(self, tmp_path):
        write_4lac(
            tmp_path / fermi_4lac.FILES[0],
            [
                ("4FGL J0001.2-0747", "bll", "PMN J0001-0746", 0.33, -7.77, 0.0),
                ("4FGL J0319.8+4130", "RDG", "NGC 1275", 49.95, 41.51, 0.0176),
                ("4FGL J1104.4+3812", "BLL", "Mkn 421", 166.11, 38.21, 0.03),
                ("4FGL J0010.6+2043", "nlsy1", "TXS 0007+205", 2.65, 20.73, 0.6),
            ],
        )
        write_4lac(
            tmp_path / fermi_4lac.FILES[1],
            [
                ("4FGL J0000.3+6345", "bcu", "", 0.1, 63.7, 0.0),
                ("4FGL J0001.0+6314", "FSRQ", "TXS 2358+629", 0.2, 63.2, 1.1),
            ],
        )
        found = fermi_4lac.read(tmp_path)
        assert found.ids == [
            "4FGL J0001.2-0747",
            "4FGL J0319.8+4130",
            "4FGL J1104.4+3812",
            "4FGL J0000.3+6345",
            "4FGL J0001.0+6314",
        ]
        assert found.values["radio_class"].tolist() == [
            "bl-lac",
            "radio-galaxy",
            "bl-lac",
            "blazar",
            "fsrq",
        ]
        assert found.names == [
            ["PMN J0001-0746"],
            ["NGC 1275"],
            ["Mkn 421"],
            [],
            ["TXS 2358+629"],
        ]
        assert found.z is not None
        assert math.isnan(found.z[0])
        assert found.z[1] == pytest.approx(0.0176)
        assert found.ra[1] == pytest.approx(49.95)


BZCAT_LINES = [
    (
        "   4 5BZB J0001-0746 00 01 18.0  -07 46 26.68  89.08 -67.29 0.     17.9 BL Lac"
        "                      208.      0   0.35 5e-10    0.553"
    ),
    (
        "   5 5BZB J0001-0011 00 01 21.48 -00 11 39.91  96.81 -60.5  0.462? 19.6 BL Lac"
        "                      111.      0   0.   0        0.706"
    ),
    (
        "  68 5BZU J0023+4456 00 23 35.44 +44 56 35.8  117.76 -17.65 2.023? 21.7 Blazar"
        " Uncertain type       140.      0   0.   7e-10    0.761"
    ),
    (
        "   1 5BZQ J0000-3221 00 00 20.39 -32 21 01.0    4.64 -77.76 1.275  18.2 QSO R"
        "Loud flat radio sp.    521.      0   0.05 0        0.707"
    ),
    (
        "  99 5BZG J0001+0000 00 01 00.00 +00 00 00.0    0.00   0.00 0.050  15.0 BL La"
        "c-galaxy dominated     10.      0   0.   0        0.5"
    ),
]


class TestBzcat:
    """The prefix of a name gives the radio class of a blazar."""

    def test_rows(self, tmp_path):
        path = tmp_path / "bzcat5.dat"
        # A second blazar of the name 5BZB J0001-0746.
        twin = BZCAT_LINES[0].replace("   4 ", "   6 ").replace("18.0 ", "28.0 ")
        path.write_text("\n".join([*BZCAT_LINES, twin]) + "\n")
        found = bzcat.read(path)
        assert found.ids == [
            "5BZB J0001-0746 (4)",
            "5BZB J0001-0011",
            "5BZU J0023+4456",
            "5BZQ J0000-3221",
            "5BZG J0001+0000",
            "5BZB J0001-0746 (6)",
        ]
        assert found.values["radio_class"].tolist() == [
            "bl-lac",
            "bl-lac",
            "blazar",
            "fsrq",
            "bl-lac",
            "bl-lac",
        ]
        assert found.names is None
        assert found.z is not None
        assert math.isnan(found.z[0])
        assert found.z[1:5].tolist() == pytest.approx([0.462, 2.023, 1.275, 0.05])
        assert found.ra[3] == pytest.approx(15 * (20.39 / 3600))
        assert found.dec[3] == pytest.approx(-(32 + 21 / 60 + 1.0 / 3600))


class TestRadioClass:
    """A catalogue gives one class of a radio-loud nucleus. A radio galaxy
    blocks the blazar class of a later catalogue; a blazar of uncertain type
    ranks after a definite one."""

    def radio(self, given: list[tuple[str, str]]) -> tuple[str, str]:
        sources, values = zip(*given)
        row = merged(list(sources), {"radio_class": pa.array(values, pa.string())})
        return row["radio_class"], row["radio_source"]

    def test_a_radio_galaxy_blocks_a_blazar(self):
        # Centaurus A: 4LAC rdg, BZCAT 5BZU.
        given = [(FERMI_4LAC, "radio-galaxy"), (ROMA_BZCAT, "blazar")]
        assert self.radio(given) == ("radio-galaxy", FERMI_4LAC)
        # A 4LAC radio galaxy that BZCAT calls a 5BZG, and BASS a BZB.
        given = [
            (BASS_DR2, "bl-lac"),
            (ROMA_BZCAT, "bl-lac"),
            (FERMI_4LAC, "radio-galaxy"),
        ]
        assert self.radio(given) == ("radio-galaxy", FERMI_4LAC)

    def test_3crr_gives_the_fr_class(self):
        # NGC 1275: 3C 84, FR I.
        given = [
            (ROMA_BZCAT, "blazar"),
            (FERMI_4LAC, "radio-galaxy"),
            (THREE_CRR, "fr-i"),
        ]
        assert self.radio(given) == ("fr-i", THREE_CRR)

    def test_a_definite_blazar_beats_an_uncertain_one(self):
        given = [(FERMI_4LAC, "blazar"), (ROMA_BZCAT, "bl-lac")]
        assert self.radio(given) == ("bl-lac", ROMA_BZCAT)
        given = [(FERMI_4LAC, "blazar"), (BASS_DR2, "fsrq")]
        assert self.radio(given) == ("fsrq", BASS_DR2)
        given = [(ROMA_BZCAT, "blazar"), (FERMI_4LAC, "blazar")]
        assert self.radio(given) == ("blazar", FERMI_4LAC)


def test_the_kind_and_mass_catalogues_come_last_and_have_tiers():
    found = galaxy_ingest.catalogues()
    names = [c.source.name for c in found]
    after = names[names.index(SGA_2020) + 1 :]
    assert after == [*KIND_SOURCES, *BLACK_HOLE_MASS_SOURCES]
    assert not any(c.source.permanent for c in found[names.index(SGA_2020) + 1 :])
    for name in KIND_SOURCES:
        tier = build.GALAXY_CATALOGUE_TIERS[build.GALAXY_SOURCE_CATALOGUES[name]]
        assert tier in (licences.OPEN, licences.NON_COMMERCIAL)


class TestIngest:
    """A catalogue of kinds adds its flags to the galaxies that HECATE places:
    Buta and BASS by name, Nair & Abraham at the nearest centre. BASS's class
    of the nucleus wins over HECATE's."""

    def test_flags(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(12412, 49.92081, -19.41111, 1577.0, ned="NGC1300")[:792]
                + " 2",
                hecate_line(40153, 185.72875, 15.82181, 1571.0, ned="NGC4321")[:792]
                + " 1",
            ],
        )
        vizier(
            tmp_path / "cvrhs.tsv",
            ["Name", "<F>", "<Type>", "_RA", "_DE"],
            [["NGC 1300", " 1.00", "SB(s)bc", "049.92081", "-19.41111"]],
        )
        vizier(
            tmp_path / "na.tsv",
            ["SDSS", "zs", "Bar", "Ring", "Int", "_RA", "_DE"],
            [
                [
                    "J122254.90+154920.6",
                    "0.00524",
                    "0",
                    "4",
                    "0",
                    "185.72875",
                    "15.82181",
                ]
            ],
        )
        (tmp_path / "table9.dat").write_text(
            bass_line(1, "NGC4321", 185.72875, 15.82181, "Sy2", 0.00524) + "\n"
        )
        placed = Centres(Places((hecate_places,)))
        catalogues = (
            Hecate(hecate_dir),
            buta.catalogue(placed, tmp_path / "cvrhs.tsv"),
            nair_abraham.catalogue(placed, tmp_path / "na.tsv"),
            bass.catalogue(placed, tmp_path / "table9.dat"),
        )
        prepared = galaxy_ingest.prepare(
            catalogues, [], lambda families, names: idents(), galaxies={}
        )
        # The index goes once the catalogues of values have staged.
        assert placed._tree is None
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(run, True, prepared)
            tree.flow = lambda: NO_FLOW
            run.commit()
        redshift = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}
        ngc1300 = redshift[id_of(root, catalogues[0].source, 12412)]
        assert (ngc1300["bar"], ngc1300["bar_source"]) == (True, BUTA_2015)
        assert (ngc1300["ring"], ngc1300["ring_source"]) == (False, BUTA_2015)
        assert ngc1300["interacting"] is None
        assert (ngc1300["activity_class"], ngc1300["activity_source"]) == (
            "liner",
            HECATE,
        )
        m100 = redshift[id_of(root, catalogues[0].source, 40153)]
        assert (m100["bar"], m100["bar_source"]) == (False, NAIR_ABRAHAM_2010)
        assert (m100["ring"], m100["ring_source"]) == (True, NAIR_ABRAHAM_2010)
        assert (m100["activity_class"], m100["activity_source"]) == (
            "seyfert-2",
            BASS_DR2,
        )
