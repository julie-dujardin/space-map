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

from space_map_data.constants.galaxies.families import HUBBLE_TYPES
from space_map_data.export.extrasolar import build
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import (
    buta,
    centres,
    galaxy_zoo,
    herrera_endoqui,
    nair_abraham,
    openngc,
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
    BUTA_2015,
    CROSS_ID,
    HECATE,
    KIND_SOURCES,
    NAIR_ABRAHAM_2010,
    REDSHIFT,
    SGA_2020,
)
from space_map_data.skycultures import licences
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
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


def test_the_kind_catalogues_come_last_and_have_tiers():
    found = galaxy_ingest.catalogues()
    names = [c.source.name for c in found]
    after = names[names.index(SGA_2020) + 1 :]
    assert after == [
        "buta-2015",
        "herrera-endoqui-2015",
        "nair-abraham-2010",
        "openngc-galaxies",
        "galaxy-zoo-desi",
    ]
    assert not any(c.source.permanent for c in found[names.index(SGA_2020) + 1 :])
    for name in KIND_SOURCES:
        tier = build.GALAXY_CATALOGUE_TIERS[build.GALAXY_SOURCE_CATALOGUES[name]]
        assert tier in (licences.OPEN, licences.NON_COMMERCIAL)


class TestIngest:
    """A catalogue of kinds adds its flags to the galaxies that HECATE places:
    Buta by name, Nair & Abraham at the nearest centre."""

    def test_flags(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(12412, 49.92081, -19.41111, 1577.0, ned="NGC1300"),
                hecate_line(40153, 185.72875, 15.82181, 1571.0, ned="NGC4321")[:792]
                + " 2",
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
        placed = Centres(Places((hecate_places,)))
        catalogues = (
            Hecate(hecate_dir),
            buta.catalogue(placed, tmp_path / "cvrhs.tsv"),
            nair_abraham.catalogue(placed, tmp_path / "na.tsv"),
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
        m100 = redshift[id_of(root, catalogues[0].source, 40153)]
        assert (m100["bar"], m100["bar_source"]) == (False, NAIR_ABRAHAM_2010)
        assert (m100["ring"], m100["ring_source"]) == (True, NAIR_ABRAHAM_2010)
        assert (m100["activity_class"], m100["activity_source"]) == ("liner", HECATE)
