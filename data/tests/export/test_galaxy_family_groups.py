"""Tests for the galaxy family (``galaxy-``) group pages and the Galaxies
category page."""

import json

import pytest

from space_map_data.constants.categories import CATEGORY_BY_SLUG, GALAXIES_SLUG
from space_map_data.constants.galaxies.families import (
    FAMILY_SLUG_PREFIX,
    GALAXY_FAMILY_PAGES,
    ROW_KINDS,
)
from space_map_data.constants.planets import families as planet_families
from space_map_data.constants.stars import families as star_families
from space_map_data.download.providers.wikidata.downloader import family_page_qids
from space_map_data.export.extrasolar import build
from space_map_data.export.extrasolar.build import (
    GALAXY_FAMILIES_FILE,
    export_extrasolar,
)
from space_map_data.export.groups import bundles, galaxy_family
from space_map_data.export.groups.registry import (
    GROUP_BY_SLUG,
    GROUPS,
    GroupCategory,
    GroupType,
)
from space_map_data.export.names import ObjectNames
from space_map_data.export.notable import notable_entries
from space_map_data.export.objects.stars import GALAXY_TYPE, StarObject
from space_map_data.extrasolar.tables import GALAXY_ZOO_DESI
from tests.export.test_star_family_groups import _entities
from tests.extrasolar.export_registry import galaxy, random_stars, write_registry

GALAXIES = [
    # 0: the Milky Way, a barred spiral by its type.
    galaxy(266.4, -29.0, 8277.0, key="milky-way", name="Milky Way", w1=-8.0),
    # 1: an unbarred spiral.
    galaxy(10.7, 41.3, 760_000.0, name="M 31", morphology="SAb", v=3.4),
    # 2: an elliptical, interacting by a vote alone.
    galaxy(150.0, 2.0, 20e6, name="Far", morphology="E", w1=12.0)
    | {"interacting": True, "interaction_source": GALAXY_ZOO_DESI},
    # 3: an irregular with no entry.
    galaxy(200.0, -20.0, 3e6, name="Irregular", morphology="Ir", w1=11.0),
]


def _galaxy_slugs() -> list[str]:
    return [f"{FAMILY_SLUG_PREFIX}{family}" for family in GALAXY_FAMILY_PAGES]


class TestRegistry:
    """One page per family with a Wikidata item, below the Galaxies page."""

    def test_every_family_with_an_item_has_a_page(self):
        for family, qids in GALAXY_FAMILY_PAGES.items():
            group = GROUP_BY_SLUG[f"{FAMILY_SLUG_PREFIX}{family}"]
            assert group.type is GroupType.GALAXY_FAMILY
            assert group.applies_to is GroupCategory.GALAXY
            assert group.wikidata_qid == qids[0]

    def test_a_row_kind_has_no_page(self):
        for family in ROW_KINDS:
            assert f"{FAMILY_SLUG_PREFIX}{family}" not in GROUP_BY_SLUG

    def test_the_prefix_is_only_the_families(self):
        slugs = [g.slug for g in GROUPS if g.slug.startswith(FAMILY_SLUG_PREFIX)]
        assert sorted(slugs) == sorted(_galaxy_slugs())

    def test_the_galaxies_category(self):
        spec = CATEGORY_BY_SLUG[GALAXIES_SLUG]
        assert (spec.name, spec.wikidata_qid) == ("Galaxies", "Q318")
        assert GROUP_BY_SLUG[GALAXIES_SLUG].type is GroupType.CATEGORY

    def test_a_name_shared_with_a_star_family_has_its_own_slug(self):
        """`dwarf` is a star family and a galaxy family."""
        assert "dwarf" in star_families.STAR_FAMILY_PAGES
        assert GROUP_BY_SLUG["galaxy-dwarf"].type is GroupType.GALAXY_FAMILY
        assert GROUP_BY_SLUG["star-dwarf"].type is GroupType.STAR_FAMILY

    def test_the_family_slugs_are_unique_across_the_trees(self):
        slugs = [
            *(f"star-{f}" for f in star_families.STAR_FAMILY_PAGES),
            *(f"planet-{f}" for f in planet_families.PLANET_FAMILY_PAGES),
            *_galaxy_slugs(),
        ]
        assert len(slugs) == len(set(slugs))

    def test_no_other_group_has_the_item_of_a_galaxy_family(self):
        """The `group_name_` messages are made once per item."""
        galaxy_qids = {qids[0] for qids in GALAXY_FAMILY_PAGES.values()}
        others = {
            g.wikidata_qid for g in GROUPS if g.type is not GroupType.GALAXY_FAMILY
        }
        assert galaxy_qids.isdisjoint(others)
        assert len(galaxy_qids) == len(GALAXY_FAMILY_PAGES)

    def test_the_wikidata_download_seeds_every_family_item(self):
        assert {q for qids in GALAXY_FAMILY_PAGES.values() for q in qids} <= (
            family_page_qids()
        )


class TestParents:
    """The breadcrumb climbs the parent families, then the Galaxies page."""

    def test_parents(self):
        assert galaxy_family.PAGES.parent_slugs("galaxy-barred-spiral") == [
            "galaxy-spiral"
        ]
        assert galaxy_family.PAGES.parent_slugs("galaxy-bl-lac") == ["galaxy-blazar"]
        assert galaxy_family.PAGES.parent_slugs("galaxy-seyfert") == ["galaxy-active"]
        assert galaxy_family.PAGES.parent_slugs("galaxy-spiral") == ["cat-galaxies"]

    def test_the_bundle_has_the_parents(self):
        assert bundles._FAMILY_PAGES[GroupType.GALAXY_FAMILY] is galaxy_family.PAGES


class TestGalaxyPages:
    """The pages that a galaxy of some families is on."""

    def test_every_family_above(self):
        assert set(galaxy_family.galaxy_pages(["bl-lac", "blazar", "active"])) == {
            "cat-galaxies",
            "galaxy-bl-lac",
            "galaxy-blazar",
            "galaxy-active",
        }

    def test_a_row_kind_has_no_page(self):
        pages = galaxy_family.galaxy_pages(
            ["ultra-faint-dwarf", "dwarf-spheroidal", "dwarf"]
        )
        assert set(pages) == {
            "cat-galaxies",
            "galaxy-dwarf-spheroidal",
            "galaxy-dwarf",
        }

    def test_a_galaxy_with_no_family_is_on_the_galaxies_page(self):
        assert galaxy_family.galaxy_pages(()) == ["cat-galaxies"]


class TestBuild:
    """Counts and galaxies from the served extrasolar export."""

    @pytest.fixture
    def served(self, tmp_path, monkeypatch):
        built = write_registry(
            tmp_path / "reg", random_stars(10, seed=4), galaxies=GALAXIES
        )
        # The test registry has no catalogue ids to find the Milky Way by.
        monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        return built, out

    @staticmethod
    def _entries(built) -> list[StarObject]:
        ids = built.galaxies
        return [
            StarObject(ids[0], "Milky Way", "Q1", object_type=GALAXY_TYPE),
            StarObject(ids[1], "M 31", "Q2", object_type=GALAXY_TYPE),
            StarObject(ids[2], "Far", "Q3", object_type=GALAXY_TYPE),
            # A star with an article is on no galaxy page.
            StarObject(built.ids[0], "A star", "Q4"),
        ]

    @staticmethod
    def _names(session) -> ObjectNames:
        sitelinks = {
            "Q1": (50, ["en"]),
            "Q2": (60, ["fr"]),
            "Q3": (99, []),
            "Q4": (70, ["en"]),
        }
        return ObjectNames(_entities(sitelinks), session)

    def test_counts_and_children(self, served, session):
        _, out = served
        groups = galaxy_family.build_galaxy_family_groups(
            [], ObjectNames(_entities({}), session), out
        )
        assert set(groups.member_counts) == {GALAXIES_SLUG, *_galaxy_slugs()}
        assert groups.member_counts[GALAXIES_SLUG] == 4
        assert groups.member_counts["galaxy-spiral"] == 2
        assert groups.member_counts["galaxy-barred-spiral"] == 1
        stats = groups.extra_stats["galaxy-interacting"]
        assert (stats.published_galaxy_count, stats.estimated_galaxy_count) == (0, 1)
        stats = groups.extra_stats["galaxy-elliptical"]
        assert (stats.published_galaxy_count, stats.estimated_galaxy_count) == (1, 0)
        assert groups.children["galaxy-spiral"] == ["galaxy-barred-spiral"]
        assert groups.children[GALAXIES_SLUG] == [
            "galaxy-spiral",
            "galaxy-elliptical",
            "galaxy-interacting",
            "galaxy-irregular",
        ]

    def test_an_export_without_galaxy_families_says_to_rerun_it(self, served, session):
        _, out = served
        path = out / "v1" / "x" / "metadata.json"
        metadata = json.loads(path.read_text())
        del metadata["galaxy_families"]
        path.write_text(json.dumps(metadata))
        with pytest.raises(FileNotFoundError, match="only extrasolar"):
            galaxy_family.build_galaxy_family_groups(
                [], ObjectNames(_entities({}), session), out
            )
        with pytest.raises(FileNotFoundError, match="only extrasolar"):
            galaxy_family.served_galaxy_families_stamp(out)

    def test_the_pages_take_the_tier_of_their_tiles(self, served, session):
        _, out = served
        groups = galaxy_family.build_galaxy_family_groups(
            [], ObjectNames(_entities({}), session), out
        )
        assert set(groups.extra_stats) == set(groups.member_counts)
        assert set(groups.notable_members) <= set(groups.extra_stats)
        for stats in groups.extra_stats.values():
            assert stats.to_dict()["distribution"] == "non-commercial"

    def test_galaxies_with_an_article_by_sitelinks(self, served, session):
        built, out = served
        ids = built.galaxies
        groups = galaxy_family.build_galaxy_family_groups(
            self._entries(built), self._names(session), out
        )
        spiral = groups.notable_members["galaxy-spiral"]
        assert [(m.object_id, m.sitelinks_count) for m in spiral] == [
            (f"x-{ids[1]}", 60),
            (f"x-{ids[0]}", 50),
        ]
        assert all(m.extrasolar for m in spiral)
        assert groups.notable_members[GALAXIES_SLUG] == spiral
        assert groups.notable_members["galaxy-barred-spiral"] == spiral[1:]
        assert [e["name"] for e in notable_entries(spiral)] == ["M 31", "Milky Way"]

    def test_the_brightest_galaxies_fill_the_list(self, served, session):
        built, out = served
        ids = built.galaxies
        groups = galaxy_family.build_galaxy_family_groups(
            self._entries(built), self._names(session), out
        )
        # An entry with no article comes from the list, with its item.
        (far,) = groups.notable_members["galaxy-elliptical"]
        assert (far.object_id, far.wikidata_qid) == (f"x-{ids[2]}", "Q3")
        assert far.sitelinks_count is None
        # A galaxy with no entry has the name of its Metadata row.
        (irregular,) = groups.notable_members["galaxy-irregular"]
        assert (irregular.object_id, irregular.wikidata_qid) == (f"x-{ids[3]}", None)
        assert notable_entries([irregular])[0]["name"] == "Irregular"
        # Only a published family lists its galaxies.
        assert "galaxy-interacting" not in groups.notable_members

    def test_fill_stops_at_the_list_size(self, served, session, monkeypatch):
        built, out = served
        monkeypatch.setattr(galaxy_family, "LISTED_GALAXIES", 1)
        groups = galaxy_family.build_galaxy_family_groups(
            self._entries(built), self._names(session), out
        )
        expected = [f"x-{built.galaxies[1]}"]
        for slug in ("galaxy-spiral", GALAXIES_SLUG):
            assert [m.object_id for m in groups.notable_members[slug]] == expected

    def test_no_served_export(self, tmp_path, session):
        groups = galaxy_family.build_galaxy_family_groups(
            [], ObjectNames(_entities({}), session), tmp_path / "none"
        )
        assert groups.member_counts == {}
        assert groups.extra_stats == {}
        assert groups.notable_members == {}
        assert groups.children == {}
        assert galaxy_family.served_galaxy_families_stamp(tmp_path / "none") is None

    def test_an_export_without_family_lists_is_refused(self, served, session):
        _, out = served
        (out / "v1" / "x" / GALAXY_FAMILIES_FILE).unlink()
        with pytest.raises(FileNotFoundError, match="--only extrasolar"):
            galaxy_family.build_galaxy_family_groups(
                [], ObjectNames(_entities({}), session), out
            )
        with pytest.raises(FileNotFoundError, match="--only extrasolar"):
            galaxy_family.served_galaxy_families_stamp(out)

    def test_stamp_follows_the_counts_and_the_lists(self, served):
        _, out = served
        stamp = galaxy_family.served_galaxy_families_stamp(out)
        assert stamp is not None
        metadata = json.loads((out / "v1" / "x" / "metadata.json").read_text())
        assert stamp["families"] == metadata["galaxy_families"]
        assert stamp["galaxies"] == 4
        assert stamp["metadata"] == metadata["tables"]["metadata"]["token"]
        path = out / "v1" / "x" / GALAXY_FAMILIES_FILE
        lists = json.loads(path.read_text())
        lists["brightest"]["spiral"].reverse()
        path.write_text(json.dumps(lists))
        changed = galaxy_family.served_galaxy_families_stamp(out)
        assert changed is not None
        assert changed["lists"] != stamp["lists"]
        assert changed["families"] == stamp["families"]
