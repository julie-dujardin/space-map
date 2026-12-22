"""The Wikidata items of the catalogue galaxies."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.galaxies.idents import (
    NEBULA_FAMILIES,
    Idents,
    spelling,
)
from space_map_data.extrasolar.galaxies.items import (
    LinkedObjects,
    item_qids,
    item_rows,
    linked_objects,
)
from space_map_data.extrasolar.galaxies.sources.rows import is_designation
from space_map_data.extrasolar.tables import CROSS_ID
from tests.extrasolar.test_galaxy_sources import fake_idents


def item(qid: str, simbad: str, articles: int = 1, label: str | None = None):
    return SimbadItem(qid, simbad, label, None, articles)


def linked(*oids: int) -> LinkedObjects:
    """Objects that rows at (0, 0) link."""
    return LinkedObjects(np.array(oids), np.zeros(len(oids)), np.zeros(len(oids)))


class TestItemQids:
    """The items that the Wikidata download fetches."""

    def test_items_that_reach_one_object(self):
        items = [
            item("Q2469", "M 31"),
            # No catalogue row has to link the object.
            item("Q7", "M 101"),
            # Two objects.
            item("Q5", "LMC"),
            item("Q5", "M 101"),
            # No object of the families.
            item("Q8", "* alf Cen"),
        ]
        assert item_qids(items, lambda families, wanted: fake_idents()) == {
            "Q2469",
            "Q7",
        }

    def test_the_nebulae_are_among_the_families(self):
        asked = []

        def idents(families, wanted):
            asked.append(families)
            return fake_idents()

        item_qids([item("Q13903", "M 42")], idents)
        assert NEBULA_FAMILIES in asked

    def test_empty_before_the_first_download(self, tmp_path, monkeypatch):
        monkeypatch.setattr(wikidata_simbad, "OUT_DIR", tmp_path)
        assert item_qids() == set()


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
        found = item_rows(items, fake_idents(), linked(1, 5, 7, 9), {"Q321"})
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
        found = item_rows(items, fake_idents(), linked(1, 5, 7))
        assert dict(
            zip(found["catalogue_id"].to_pylist(), found["name"].to_pylist())
        ) == {
            "Q1": None,
            "Q5": None,
            "Q7": "Pinwheel",
        }

    def test_a_padded_label_repeats_the_designation(self):
        found = item_rows(
            [item("Q1", "PGC 2557", 1, "PGC 002557")], fake_idents(), linked(1)
        )
        assert found["name"].to_pylist() == [None]

    def test_a_label_that_spells_out_a_supercluster_form_names_it(self):
        main_ids = ["NAME CAELUM SUPERCL", "NAME LEP SUPERCL"]
        basic = pa.table(
            {
                "oid": pa.array([1, 2], pa.int64()),
                "main_id": main_ids,
                "otype": ["SCG"] * 2,
                "ra": [0.0] * 2,
                "dec": [0.0] * 2,
            }
        )
        idents = Idents.of(
            spelling(pa.array(main_ids)),
            np.array([1, 2], np.int64),
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            basic,
            np.zeros(0, np.int64),
        )
        items = [
            item("Q1", "NAME CAELUM SUPERCL", 1, "Caelum Supercluster"),
            item("Q2", "NAME LEP SUPERCL", 1, "Lepus"),
        ]
        found = item_rows(items, idents, linked(1, 2))
        assert dict(
            zip(found["catalogue_id"].to_pylist(), found["name"].to_pylist())
        ) == {"Q1": "Caelum Supercluster", "Q2": None}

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
        assert item_rows(items, shared, linked(1, 5)).num_rows == 0

    def test_no_items(self):
        assert item_rows([], fake_idents(), linked(1)).num_rows == 0

    def test_linked_objects(self):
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
        rows = pa.table(
            {"links": links, "match_ra": [1.0, 2.0, 3.0], "match_dec": [4.0, 5.0, 6.0]}
        )
        found = linked_objects([rows, pa.table({"other": [1]})])
        assert found.oids.tolist() == [2, 7]
        assert found.ra.tolist() == [3.0, 1.0]
        assert found.dec.tolist() == [6.0, 4.0]

    def test_an_object_with_no_position_stages_at_its_row(self):
        # SIMBAD gives the Local Group no position; its group row is at M 31.
        idents = Idents.of(
            spelling(pa.array(["NAME Local Group"])),
            np.array([3754378]),
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            pa.table(
                {
                    "oid": pa.array([3754378], pa.int64()),
                    "main_id": ["NAME Local Group"],
                    "otype": ["GrG"],
                    "ra": pa.array([None], pa.float64()),
                    "dec": pa.array([None], pa.float64()),
                }
            ),
            np.zeros(0, np.int64),
        )
        objects = LinkedObjects(np.array([3754378]), np.array([10.7]), np.array([41.3]))
        (found,) = item_rows(
            [item("Q3944", "NAME Local Group", 9, "Local Group")], idents, objects
        ).to_pylist()
        assert (found["match_ra"], found["match_dec"]) == (10.7, 41.3)
        assert found["name"] == "Local Group"
