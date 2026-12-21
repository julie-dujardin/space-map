"""The rules that match GCAT launch places to Wikidata items."""

import importlib.util
import sys
from pathlib import Path

import pytest

from space_map_data.models.object import LaunchPad, LaunchSite

SCRIPT = Path(__file__).parents[2] / "scripts" / "match_gcat_launch_sites.py"
spec = importlib.util.spec_from_file_location("match_gcat_launch_sites", SCRIPT)
assert spec is not None and spec.loader is not None
gcat = importlib.util.module_from_spec(spec)
# A dataclass looks its module up by name.
sys.modules[spec.name] = gcat
spec.loader.exec_module(gcat)


def facility(*names: str, latitude: float = 0.0, longitude: float = 0.0):
    return gcat.Facility(frozenset(names), frozenset(), latitude, longitude)


def pad(code: str, name: str = "") -> LaunchPad:
    return LaunchPad(site="CC", code=code, name=name, latitude=0.0, longitude=0.0)


def site(code: str, name: str, ucode: str | None = None) -> LaunchSite:
    return LaunchSite(
        code=code, ucode=ucode or code, name=name, latitude=0.0, longitude=0.0
    )


class TestPads:
    """A pad matches the item with its designator."""

    @pytest.mark.parametrize(
        ("code", "name", "expected"),
        [
            ("SLC4E", "", {"4e"}),
            ("LC39A", "", {"39a"}),
            ("LC109/95", "", {"109"}),
            ("394A1", "Silo 394-A1, Vandenberg 93437", {"394", "a1"}),
            ("RW13", "Skid Strip, Cape Canaveral", set()),
        ],
    )
    def test_designators(self, code, name, expected):
        assert gcat.pad_designators(pad(code, name)) == expected

    def test_a_complex_does_not_take_the_item_of_one_of_its_pads(self):
        items = {"Q1": facility("CCAFS SLC-17A")}
        found = gcat.match_pads([pad("SLC17A"), pad("LC17")], {"CC": "CCX"}, items)
        assert found == {("CCX", "SLC17A"): "Q1"}

    def test_the_nearest_item_wins_and_a_far_one_is_out(self):
        items = {
            "Q1": facility("LC-1", latitude=0.02),
            "Q2": facility("LC-1", latitude=0.01),
            "Q3": facility("LC-2", latitude=1.0),
        }
        found = gcat.match_pads([pad("LC1"), pad("LC2")], {}, items)
        assert found == {("CC", "LC1"): "Q2"}

    def test_a_pad_with_no_designator_or_position_has_no_match(self):
        nowhere = LaunchPad(site="CC", code="LC1", name="")
        items = {"Q1": facility("LC-1"), "Q2": facility("Skid Strip")}
        assert gcat.match_pads([nowhere, pad("RW13", "Skid Strip")], {}, items) == {}


class TestSites:
    """A site matches on a name of any of its phases, else on its point."""

    def test_an_old_name_matches(self):
        phases = [
            site("CC", "Cape Canaveral Space Force Station"),
            site("CCAFS", "Cape Canaveral Air Force Station", ucode="CC"),
        ]
        items = {"Q1": facility("Cape Canaveral Air Force Station", latitude=0.2)}
        assert gcat.match_sites(phases, items, set()) == {"CC": "Q1"}

    def test_a_short_name_inside_another_is_no_match(self):
        items = {"Q1": facility("Ryori village, Japan", latitude=0.1)}
        assert gcat.match_sites([site("RYO", "Ryo")], items, set()) == {}

    def test_the_stronger_claim_keeps_the_item(self):
        rivals = [
            site("A", "NASA John F. Kennedy Space Center"),
            site("B", "Kennedy Space Center"),
        ]
        items = {"Q1": facility("Kennedy Space Center")}
        assert gcat.match_sites(rivals, items, set()) == {"B": "Q1"}

    def test_names_with_no_latin_letter_do_not_match(self):
        items = {"Q1": facility("Байконур", latitude=0.1)}
        assert gcat.match_sites([site("X", "Плесецк")], items, set()) == {}

    def test_the_nearest_site_takes_an_item_with_no_name(self):
        far, near = site("A", "One"), site("B", "Two")
        far.latitude = -0.005
        items = {"Q1": facility("Range", latitude=0.005)}
        assert gcat.match_sites([far, near], items, set()) == {"B": "Q1"}

    def test_the_point_matches_one_item_alone(self):
        place = site("X", "Polygon")
        near = facility("Range", latitude=0.01)
        assert gcat.match_sites([place], {"Q1": near}, set()) == {"X": "Q1"}
        assert gcat.match_sites([place], {"Q1": near}, {"Q1"}) == {}
        second = facility("Other", latitude=0.05)
        assert gcat.match_sites([place], {"Q1": near, "Q2": second}, set()) == {}
