"""The Wikidata items of the catalogue galaxies."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.items import item_rows, linked_oids
from space_map_data.extrasolar.galaxies.sources.rows import is_designation
from space_map_data.extrasolar.tables import CROSS_ID
from tests.extrasolar.test_galaxy_sources import fake_idents


def item(qid: str, simbad: str, articles: int = 1, label: str | None = None):
    return SimbadItem(qid, simbad, label, None, articles)


class TestItemRows:
    """An item claims the SIMBAD object of its identifiers."""

    def test_rows(self):
        items = [
            item("Q2469", "M 31", 12, "Andromeda Galaxy"),
            # Fewer articles: the object stays with Q2469.
            item("Q99", "PGC 2557", 1, "Other"),
            # Two objects: no claim.
            item("Q5", "LMC"),
            item("Q5", "M 101"),
            # A placed object, but the galaxy list places the item.
            item("Q321", "PGC 2555"),
            # An object that no catalogue row links.
            item("Q7", "M 101"),
            item("Q8", "* alf Cen"),
        ]
        found = item_rows(items, fake_idents(), np.array([1, 5, 7, 9]), {"Q321"})
        assert found.to_pylist() == [
            {
                "catalogue_id": "Q2469",
                "match_ra": 10.68,
                "match_dec": 41.27,
                "claims": [
                    {"catalogue": "simbad", "release": "oid", "catalogue_id": "1"}
                ],
                "name": "Andromeda Galaxy",
                "mint": False,
            },
            {
                "catalogue_id": "Q7",
                "match_ra": 210.80,
                "match_dec": 54.35,
                "claims": [
                    {"catalogue": "simbad", "release": "oid", "catalogue_id": "7"}
                ],
                "name": None,
                "mint": False,
            },
        ]

    def test_a_label_that_repeats_a_designation_names_nothing(self):
        items = [
            item("Q5", "LMC", 1, "lmc"),
            item("Q7", "M 101", 1, "Pinwheel"),
            # SIMBAD's main identifier of object 1 is "M  31".
            item("Q1", "PGC 2557", 1, "M 31"),
        ]
        found = item_rows(items, fake_idents(), np.array([1, 5, 7]))
        assert dict(
            zip(found["catalogue_id"].to_pylist(), found["name"].to_pylist())
        ) == {
            "Q1": None,
            "Q5": None,
            "Q7": "Pinwheel",
        }

    @pytest.mark.parametrize(
        ("identifier", "expected"),
        [
            ("SCl 205", True),
            ("NAME SUPERCL UMA", True),
            ("NAME Shapley Supercluster", False),
        ],
    )
    def test_designations(self, identifier, expected):
        assert is_designation(identifier) is expected

    def test_an_identifier_of_two_objects_claims_nothing(self):
        # SIMBAD gives "M 31" to objects 1 and 5.
        shared = Idents.of(
            spelling(pa.array(["M 31", "M 31", "LMC"])),
            np.array([1, 5, 5]),
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            fake_idents().basic,
            np.zeros(0, np.int64),
        )
        items = [item("Q1", "M 31"), item("Q1", "LMC")]
        assert item_rows(items, shared, np.array([1, 5])).num_rows == 0

    def test_no_items(self):
        assert item_rows([], fake_idents(), np.array([1])).num_rows == 0

    def test_linked_oids(self):
        links = pa.array(
            [
                [
                    {"catalogue": "simbad", "release": "oid", "catalogue_id": "7"},
                    {"catalogue": "pgc", "release": "leda", "catalogue_id": "3"},
                ],
                None,
                [{"catalogue": "simbad", "release": "oid", "catalogue_id": "2"}],
            ],
            pa.list_(CROSS_ID),
        )
        tables = [pa.table({"links": links}), pa.table({"other": [1]})]
        assert linked_oids(tables).tolist() == [2, 7]
