"""Tests for the nebula family (``nebula-``) group pages."""

import json

import pytest

from space_map_data.constants.categories import CATEGORY_BY_SLUG, NEBULAE_SLUG
from space_map_data.constants.nebulae.families import (
    FAMILIES,
    FAMILY_SLUG_PREFIX,
    NEBULA_FAMILY_PAGES,
)
from space_map_data.download.providers.wikidata.downloader import family_page_qids
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import nebula_family
from space_map_data.export.groups.registry import (
    GROUP_BY_SLUG,
    GROUPS,
    GroupCategory,
    GroupType,
)
from space_map_data.export.names import ObjectNames
from space_map_data.export.objects.stars import NEBULA_TYPE, StarObject
from tests.export.test_star_family_groups import _entities
from tests.extrasolar.export_registry import nebula, random_stars, write_registry


class TestRegistry:
    """One page per family, each with its Wikidata item."""

    def test_every_family_has_a_page(self):
        for family, qids in NEBULA_FAMILY_PAGES.items():
            group = GROUP_BY_SLUG[f"{FAMILY_SLUG_PREFIX}{family}"]
            assert group.type is GroupType.NEBULA_FAMILY
            assert group.applies_to is GroupCategory.NEBULA
            assert group.wikidata_qid == qids[0]

    def test_the_prefix_is_only_the_families(self):
        slugs = [g.slug for g in GROUPS if g.slug.startswith(FAMILY_SLUG_PREFIX)]
        assert len(slugs) == len(FAMILIES)

    def test_the_nebulae_page_is_a_category(self):
        assert CATEGORY_BY_SLUG[NEBULAE_SLUG].wikidata_qid == "Q42372"
        assert GROUP_BY_SLUG[NEBULAE_SLUG].type is GroupType.CATEGORY

    def test_the_downloader_seeds_every_family(self):
        assert {qids[0] for qids in NEBULA_FAMILY_PAGES.values()} <= family_page_qids()


class TestBreadcrumb:
    """A family climbs its parent families to the Nebulae page, which is a
    kind of astronomical object."""

    @pytest.mark.parametrize(
        ("family", "chain"),
        [
            ("h-ii-region", ["nebula-diffuse"]),
            ("reflection", ["nebula-diffuse"]),
            ("dark", ["nebula-diffuse"]),
            ("diffuse", []),
            ("molecular-cloud", []),
            ("bipolar", ["nebula-planetary"]),
            ("planetary", []),
            ("pulsar-wind", ["nebula-supernova-remnant"]),
            ("supernova-remnant", []),
            ("herbig-haro-object", []),
            ("protoplanetary", []),
        ],
    )
    def test_each_family_climbs_to_the_nebulae_page(self, family, chain):
        climbed = []
        slug = f"{FAMILY_SLUG_PREFIX}{family}"
        while slug.startswith(FAMILY_SLUG_PREFIX):
            (slug,) = nebula_family.PAGES.parent_slugs(slug)
            climbed.append(slug)
        assert climbed == [*chain, NEBULAE_SLUG]

    def test_a_nebula_is_on_its_pages_and_the_nebulae_page(self):
        listed = [{"slug": family} for family in FAMILIES]
        mask = 1 << FAMILIES.index("bipolar") | 1 << FAMILIES.index("planetary")
        assert set(nebula_family.nebula_pages(mask, listed)) == {
            "cat-nebulae",
            "nebula-planetary",
            "nebula-bipolar",
        }
        assert nebula_family.nebula_pages(0, listed) == ["cat-nebulae"]


# A nebula of each class; the planetary nebula is bipolar and the remnant a
# composite.
CLASSES = [
    ("planetary nebula", "B"),
    ("supernova remnant", "composite"),
    ("H II region", None),
    ("reflection nebula", None),
    ("dark nebula", None),
    ("molecular cloud", None),
    ("Herbig-Haro object", None),
    ("nebula", None),
    ("protoplanetary nebula", None),
    ("symbiotic nebula", None),
]


class TestBuild:
    """Counts and nebulae from the served extrasolar export."""

    @pytest.fixture
    def served(self, tmp_path):
        built = write_registry(
            tmp_path / "reg",
            random_stars(3, seed=2),
            nebulae=[
                nebula(10.0 + n, 5.0, 100.0, class_=cls) | {"morphology": morphology}
                for n, (cls, morphology) in enumerate(CLASSES)
            ],
        )
        out = tmp_path / "space-map-extrasolar"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        return built.nebulae, out

    def test_counts_and_children(self, served, session):
        _, out = served
        groups = nebula_family.build_nebula_family_groups(
            [], ObjectNames(_entities({}), session), out
        )
        counts = groups.member_counts
        assert counts[NEBULAE_SLUG] == len(CLASSES)
        assert counts["nebula-diffuse"] == 4
        assert counts["nebula-planetary"] == counts["nebula-bipolar"] == 1
        assert counts["nebula-supernova-remnant"] == counts["nebula-pulsar-wind"] == 1
        assert counts["nebula-protoplanetary"] == 1
        assert set(groups.extra_stats) == set(counts)
        for stats in groups.extra_stats.values():
            assert stats.to_dict() == {"distribution": "non-commercial"}
        assert groups.children["nebula-diffuse"] == [
            "nebula-dark",
            "nebula-h-ii-region",
            "nebula-reflection",
        ]
        assert groups.children["nebula-planetary"] == ["nebula-bipolar"]
        assert groups.children["nebula-supernova-remnant"] == ["nebula-pulsar-wind"]
        assert set(groups.children[NEBULAE_SLUG]) == {
            "nebula-diffuse",
            "nebula-molecular-cloud",
            "nebula-planetary",
            "nebula-supernova-remnant",
            "nebula-herbig-haro-object",
            "nebula-protoplanetary",
        }

    def test_nebulae_with_an_article_by_sitelinks(self, served, session):
        ids, out = served
        entries = [
            StarObject(ids[0], "Butterfly", "Q1", object_type=NEBULA_TYPE),
            StarObject(ids[2], "No article", "Q2", object_type=NEBULA_TYPE),
            StarObject(ids[4], "Coalsack", "Q3", object_type=NEBULA_TYPE),
            # A star with an article is listed by the star pages.
            StarObject(ids[1] + 1, "Not a nebula", "Q4"),
        ]
        entities = _entities(
            {"Q1": (40, ["en"]), "Q2": (90, []), "Q3": (60, ["fr"]), "Q4": (99, ["en"])}
        )
        groups = nebula_family.build_nebula_family_groups(
            entries, ObjectNames(entities, session), out
        )
        members = groups.notable_members
        assert [m.object_id for m in members[NEBULAE_SLUG]] == [
            f"x-{ids[4]}",
            f"x-{ids[0]}",
        ]
        assert [m.sitelinks_count for m in members[NEBULAE_SLUG]] == [60, 40]
        assert [m.object_id for m in members["nebula-bipolar"]] == [f"x-{ids[0]}"]
        assert [m.object_id for m in members["nebula-diffuse"]] == [f"x-{ids[4]}"]
        assert "nebula-h-ii-region" not in members

    def test_no_served_export(self, tmp_path, session):
        groups = nebula_family.build_nebula_family_groups(
            [], ObjectNames(_entities({}), session), tmp_path / "none"
        )
        assert groups.member_counts == {}
        assert nebula_family.served_nebula_families_stamp(tmp_path / "none") is None

    def test_an_export_without_nebula_families_says_to_rerun_it(self, served, session):
        _, out = served
        path = out / "v1" / "x" / "metadata.json"
        metadata = json.loads(path.read_text())
        del metadata["nebula_families"]
        path.write_text(json.dumps(metadata))
        with pytest.raises(
            FileNotFoundError, match="no nebula_families.*only extrasolar"
        ):
            nebula_family.build_nebula_family_groups(
                [], ObjectNames(_entities({}), session), out
            )
        with pytest.raises(
            FileNotFoundError, match="no nebula_families.*only extrasolar"
        ):
            nebula_family.served_nebula_families_stamp(out)

    def test_an_export_with_no_nebula_counts_none(self, served, session):
        _, out = served
        path = out / "v1" / "x" / "metadata.json"
        metadata = json.loads(path.read_text())
        del metadata["objects"]["nebula"]
        path.write_text(json.dumps(metadata))
        groups = nebula_family.build_nebula_family_groups(
            [], ObjectNames(_entities({}), session), out
        )
        assert groups.member_counts[NEBULAE_SLUG] == 0

    def test_stamp_follows_the_counts_and_the_tiles(self, served):
        _, out = served
        stamp = nebula_family.served_nebula_families_stamp(out)
        reader = ExportReader(out / "v1" / "x")
        assert stamp == {
            "families": reader.metadata["nebula_families"],
            "nebulae": len(CLASSES),
            "distribution": "non-commercial",
            "extended": reader.metadata["tables"]["extended"]["token"],
        }
