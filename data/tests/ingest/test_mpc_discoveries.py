"""Tests for the ingest of the MPC's discovery circumstances."""

import gzip
from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from space_map_data.ingest.providers.objects import mpc_discoveries
from space_map_data.ingest.providers.objects.mpc_discoveries import (
    LIST_FILE,
    Discovery,
    parse_row,
)
from space_map_data.models.object import MPCDiscovery, Object, ObjectType

CERES = (
    "     (1) Ceres                           1801 01 01  Palermo"
    "                  Piazzi, G."
)
PARK = (
    " (16900) Lozere              1998 DQ13   1998 02 27  "
    "Parc National des Cévenn s B. Gaillard, J.-M. Lopez"
)


class TestParseRow:
    """The columns of the list and its irregular rows."""

    def test_a_named_minor_planet(self):
        assert parse_row(CERES) == Discovery(1, "1801-01-01", "Palermo", "G. Piazzi")

    def test_the_naming_citation_is_no_part_of_the_record(self):
        row = (
            "  (5001) EMP                 1987 SB1    1987 09 19  Anderson Mesa"
            "      19342 Bowell, E."
        )
        found = parse_row(row)
        assert found == Discovery(5001, "1987-09-19", "Anderson Mesa", "E. Bowell")

    def test_a_date_under_the_rules_of_2010(self):
        row = (
            "(500000) Kaichi              2011 PM6    2011 08 04* Haleakala"
            "                Pan-STARRS 1"
        )
        found = parse_row(row)
        assert found == Discovery(500000, "2011-08-04", "Haleakala", "Pan-STARRS 1")

    def test_no_site(self):
        row = (
            "(686067)                     2010 OE10   2010 07 16*"
            "                          WISE"
        )
        assert parse_row(row) == Discovery(686067, "2010-07-16", None, "WISE")

    def test_a_site_wider_than_its_columns(self):
        found = parse_row(PARK)
        assert found is not None
        assert found.site == "Parc National des Cévennes"
        assert found.discoverers == "B. Gaillard, J.-M. Lopez"

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "van Houten, C. J., van Houten-Groeneveld, I., Gehrels, T.",
                "C. J. van Houten, I. van Houten-Groeneveld, T. Gehrels",
            ),
            ("Lin, H.-C., Ye, Q.-z.", "H.-C. Lin, Q.-z. Ye"),
            ("J. Tichá, M. Tichý", "J. Tichá, M. Tichý"),
            ("Jewitt, D. C., Luu,  J. X.", "D. C. Jewitt, J. X. Luu"),
            ("T. Vorobjov, Holmes, R.", "T. Vorobjov, Holmes, R."),
            ("Subaru Telescope,", "Subaru Telescope"),
            (r"K. S\'arneczky, A. Kn\"ofel", "K. Sárneczky, A. Knöfel"),
        ],
    )
    def test_initials_come_before_the_surname(self, text, expected):
        found = parse_row(CERES.replace("Piazzi, G.", text))
        assert found is not None
        assert found.discoverers == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Subaru Telescope,", "Subaru Telescope"),
            (r"Ouka{\"\i}meden", "Oukaïmeden"),
            (r"\v{C}rni Vrh", "Črni Vrh"),
        ],
    )
    def test_the_site_is_plain_text(self, text, expected):
        found = parse_row(CERES.replace("Palermo".ljust(18), text.ljust(18)))
        assert found is not None
        assert found.site == expected

    def test_another_layout_is_none(self):
        assert parse_row("Number (& Name)              Prov.       Discovery") is None


class TestIngest:
    """The join of the numbers with the SBDB bodies."""

    @pytest.fixture
    def session(self, monkeypatch, engine) -> Iterator[Session]:
        with Session(engine) as sess:
            monkeypatch.setattr(mpc_discoveries, "get_session", lambda: sess)
            yield sess

    def test_replaces_the_table(self, session, tmp_path):
        session.add_all(
            Object(
                id=object_id,
                name=object_id,
                object_type=ObjectType.asteroid,
                spkid=spkid,
            )
            for object_id, spkid in (("naif-2000001", 20000001), ("spkid-9", 20000009))
        )
        session.add(
            MPCDiscovery(
                object_id="spkid-9", date="1848-04-25", discoverers="A. Graham"
            )
        )
        session.commit()
        path = tmp_path / LIST_FILE
        path.parent.mkdir(parents=True)
        # 16900 has no body here.
        path.write_bytes(gzip.compress(f"{CERES}\n{PARK}\n".encode()))

        mpc_discoveries.ingest(tmp_path)

        rows = session.query(
            MPCDiscovery.object_id, MPCDiscovery.date, MPCDiscovery.site
        ).all()
        assert [tuple(row) for row in rows] == [
            ("naif-2000001", "1801-01-01", "Palermo")
        ]
