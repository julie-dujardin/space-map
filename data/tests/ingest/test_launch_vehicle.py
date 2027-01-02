from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.ingest.providers.objects.launch_vehicle import (
    LaunchVehicleIngestor,
)
from space_map_data.ingest.providers.objects.launchlog import LaunchlogIngestor
from space_map_data.models.object import Object, ObjectType, OrbitalSource

# GCAT's lv.tsv as published since November 2026, with its GenericName column.
_LV_TSV = (
    "#LV_Name\tLV_Family\tLV_Manufacturer\tLV_Variant\tLV_Alias\tLV_Min_Stage\t"
    "LV_Max_Stage\tLength\tLFlag\tDiameter\tDFlag\tLaunch_Mass\tMFlag\t"
    "LEO_Capacity\tGTO_Capacity\tTO_Thrust\tClass\tApogee\tRange\tGenericName\n"
    "# Updated 2026 Nov  9 0051:47\n"
    "Falcon 9\tFalcon9             \tSPX\t-\t-\t  1\t2\t 54.9 \t \t 3.65 \t \t"
    "   333.4 \t \t    9300 \t    3400 \t    4940 \tO\t   200 \t-\tFalcon 9\n"
    "Falcon 9\tFalcon9             \tSPX\tFT5\t-\t  1\t2\t 68.4 \t \t 3.65 \t \t"
    "   480.0 \t \t   13150 \t    4850 \t    5886 \tO\t   200 \t-\tFalcon 9\n"
    "Falcon 9\tFalcon9             \tSPX\tFT4/5\t-\t  1\t2\t 68.4 \t \t 3.65 \t \t"
    "   480.0 \t \t   13150 \t    4850 \t    5886 \tO\t   200 \t-\tFalcon 9\n"
    "Falcon 9\tFalcon9             \tSPX\tFT4\t-\t  1\t2\t 71.0 \t \t 3.65 \t \t"
    "   480.0 \t \t   22800 \t    8300 \t    5886 \tO\t   200 \t-\tFalcon 9\n"
)


class TestParseRows:
    """lv.tsv rows parse into one launch vehicle per name, or per named version."""

    def test_a_current_row_parses(self, tmp_path):
        path = tmp_path / "lv.tsv"
        path.write_text(_LV_TSV)
        ingestor = LaunchVehicleIngestor.__new__(LaunchVehicleIngestor)
        ingestor.path = path
        ingestor.malformed = 0
        ingestor.unparsed_numbers = 0

        rows = ingestor._parse_rows()

        assert ingestor.malformed == 0
        assert [(r["lv_name"], r["family"], r["length_m"]) for r in rows] == [
            ("Falcon 9 v1.0", "Falcon9", 54.9),
            ("Falcon 9 Block 5", "Falcon9", 68.4),
            ("Falcon 9 Block 4", "Falcon9", 71.0),
        ]
        # Block 5 is GCAT's 13,150 kg, which is not its expendable figure.
        assert [r["leo_capacity_kg"] for r in rows] == [9_300, 22_800, 22_800]


class TestLaunchlogVersion:
    """launchlog.tsv names the vehicle only; launch.tsv says which version."""

    def test_lv_type_takes_the_version(self, tmp_path):
        (tmp_path / "launch.tsv").write_text(
            "#Launch_Tag\tLaunch_JD\tLaunch_Date\tLV_Type\tVariant\tNotes\n"
            "# Updated 2027 Jan  1 1036:01\n"
            '2010-001  \t1\t2010\tFalcon 9\t-\tan "odd note\n'
            "2018-001  \t2\t2018\tFalcon 9\tFT4/5\t-\n"
            "2015-001  \t3\t2015\tAtlas V 401\tC\t-\n"
        )
        path = tmp_path / "launchlog.tsv"
        path.write_text(
            "".join(
                "\t".join(
                    [tag, "2015 Jan  1", tag, "P", "x", "x", f"S{i}", "US", "US", lv]
                    + ["-"] * 10
                )
                + "\n"
                for i, (tag, lv) in enumerate(
                    [
                        ("2010-001", "Falcon 9"),
                        ("2018-001", "Falcon 9"),
                        ("2015-001", "Atlas V 401"),
                        ("2026-999", "Falcon 9"),
                    ]
                )
            )
        )
        ingestor = LaunchlogIngestor.__new__(LaunchlogIngestor)
        ingestor.path = path
        ingestor.launches_path = tmp_path / "launch.tsv"
        ingestor.unparsed_dates = ingestor.multi_piece = 0
        ingestor.primary_by_piece = {}
        ingestor.jcats = set()
        ingestor.unknown_launches = set()

        rows = ingestor._parse_rows()

        assert [r["lv_type"] for r in rows] == [
            "Falcon 9 v1.0",
            "Falcon 9 Block 4",
            "Atlas V 401",
            "Falcon 9",
        ]
        assert ingestor.unknown_launches == {"2026-999"}


def test_objects_link_by_cospar_then_by_catalogue_number(engine, monkeypatch, tmp_path):
    """GCAT writes the pieces of before 1963 in Greek letters."""
    session = Session(engine)
    monkeypatch.setattr("space_map_data.utils.db._session", session)
    for oid, norad, cospar in (
        ("norad_satcat-2", 2, "1957-001B"),
        ("norad_satcat-9", 9, "1997-061A"),
        ("norad_satcat-7", 7, "1997-061Z"),
    ):
        session.add(
            Object(
                id=oid,
                norad_cat_id=norad,
                cospar_id=cospar,
                object_type=ObjectType.spacecraft,
                orbital_source=OrbitalSource.celestrak,
            )
        )
    session.commit()
    ingestor = LaunchlogIngestor(tmp_path)
    rows = [("S00002", "1957 ALP 2"), ("S00009", "1997-061B"), ("S00010", "1997-061A")]
    ingestor._insert([{"jcat": jcat, "piece": piece} for jcat, piece in rows])
    ingestor.jcats = {jcat for jcat, _ in rows}
    ingestor.primary_by_piece = {piece: jcat for jcat, piece in rows}

    ingestor._link_objects()

    links = session.execute(select(Object.id, Object.launchlog_jcat)).all()
    assert {oid: jcat for oid, jcat in links} == {
        "norad_satcat-2": "S00002",
        "norad_satcat-9": "S00010",
        "norad_satcat-7": None,
    }
