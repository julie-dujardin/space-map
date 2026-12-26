import pytest

from space_map_data.panoramas.missions import (
    MISSION_PAGE,
    MISSION_PROBE,
    body_id,
    page_id,
    probe_id,
)
from space_map_data.probes.probe_id import REGISTRY_PATH, load_registry

needs_registry = pytest.mark.skipif(
    not REGISTRY_PATH.exists(),
    reason="probe registry not downloaded",
)


class TestPageId:
    """The mission slug on a traverse resolved to the page it belongs to."""

    def test_a_mapped_mission_names_its_probe(self):
        assert page_id("curiosity") == "probe-100265984"
        assert page_id("perseverance") == "probe-113246208"

    def test_both_mars_exploration_rovers_are_their_own_craft(self):
        assert page_id("spirit") == "probe-87605248"
        assert page_id("opportunity") == "probe-87719936"

    def test_every_mapped_mission_resolves_through_the_probe_inventory(self):
        """A slug mapped to a craft the inventory does not carry links nothing,
        which would silently drop a probe page rather than fail."""
        assert all(page_id(mission) for mission in MISSION_PROBE)

    def test_a_traverse_known_by_its_mission_links_the_mission(self):
        assert page_id("apollo11") == "mission-apollo-11"
        assert page_id("viking1") == "mission-viking-1"
        assert probe_id("viking1") == "probe-47378432"
        assert page_id("huygens") == "probe-89915392"

    @needs_registry
    def test_every_mission_page_is_one_the_registry_makes(self):
        made = {
            f"mission-{e['mission_slug']}"
            for e in load_registry()
            if e.get("mission_slug")
        }
        assert set(MISSION_PAGE.values()) <= made

    @needs_registry
    def test_every_mapped_probe_is_the_craft_that_drove_the_traverse(self):
        """NAIF ids are recycled, so the slugs are keyed on probe ids instead.
        Nothing at run time reads the inventory back, which leaves this as the
        one place a mistyped id is caught."""
        named = {int(entry["probe_id"]): entry["name"] for entry in load_registry()}
        assert {slug: named.get(probe) for slug, probe in MISSION_PROBE.items()} == {
            "curiosity": "Curiosity (MSL)",
            "perseverance": "Perseverance",
            "spirit": "Spirit (MER-A)",
            "opportunity": "Opportunity (MER-B)",
            "insight": "InSight",
            "phoenix": "Phoenix",
            "pathfinder": "Mars Pathfinder",
            "viking1": "Viking 1 Lander",
            "viking2": "Viking 2 Lander",
            "zhurong": "Zhurong",
            "yutu": "Yutu",
            "yutu-2": "Yutu-2",
            "surveyor1": "Surveyor 1",
            "surveyor3": "Surveyor 3",
            "surveyor5": "Surveyor 5",
            "surveyor6": "Surveyor 6",
            "surveyor7": "Surveyor 7",
            "venera13": "Venera 13 Lander",
            "venera14": "Venera 14 Lander",
            "huygens": "Huygens",
            "philae": "Philae",
        }

    @needs_registry
    def test_a_recycled_naif_id_no_longer_decides_anything(self):
        """Curiosity and Mariner 10 both answer to NAIF -76, and the inventory
        holds both; keying on that id made the link depend on their order."""
        recycled = [e for e in load_registry() if e.get("naif_id") == -76]

        assert len(recycled) > 1
        assert page_id("curiosity") == "probe-100265984"

    def test_an_unmapped_mission_links_nothing(self):
        assert page_id("lunokhod1") is None
        assert page_id(None) is None


class TestBodyId:
    """The world a traverse is on, without which the export drops it."""

    def test_every_mission_with_a_page_names_its_world(self):
        """A traverse the export cannot place a body for never reaches the map."""
        assert all(body_id(mission) for mission in MISSION_PROBE | MISSION_PAGE)
        assert body_id("perseverance") == "naif-499"
        assert body_id("yutu-2") == "naif-301"

    def test_an_unmapped_mission_names_no_world(self):
        assert body_id("lunokhod1") is None
