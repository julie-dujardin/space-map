"""Tests for the feature-type (``ft-``) group tier."""

import datetime
import inspect
from typing import Any

import pytest
from sqlalchemy.orm import Session

from space_map_data.constants.categories import CATEGORY_BY_SLUG, SURFACE_FEATURES_SLUG
from space_map_data.constants.nomenclature.families import FEATURE_FAMILY_CODES
from space_map_data.constants.nomenclature.feature_types import (
    FEATURE_TYPE_CODE_BY_SLUG,
    FEATURE_TYPE_SLUG_PREFIX,
    FEATURE_TYPE_SLUGS,
    FEATURE_TYPES,
    LAUNCH_PAD,
)
from space_map_data.export import notable
from space_map_data.export.groups.bundles import _build_global
from space_map_data.export.groups.feature_type import (
    FeatureTypeGroups,
    build_feature_type_groups,
)
from space_map_data.export.groups.registry import (
    GROUP_BY_SLUG,
    GroupCategory,
    GroupType,
)
from space_map_data.export.names import ObjectNames
from space_map_data.export.notable import (
    feature_member_key,
    notable_descriptions,
    notable_entries,
)
from space_map_data.export.wikidata import WikidataEntity
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import Object, ObjectType
from tests.conftest import EntityStub


def _names(session: Session, sitelinks: dict[str, int] | None = None) -> ObjectNames:
    """Names over an entity stub with a sitelink count per feature QID."""
    entities = {
        qid: WikidataEntity(
            labels={},
            descriptions={},
            aliases={},
            claims={},
            sitelinks={f"w{i}": "" for i in range(n)},
        )
        for qid, n in (sitelinks or {}).items()
    }
    return ObjectNames(EntityStub(entities), session)


def _body(session: Session, object_id: str, name: str, qid: str | None = None) -> None:
    session.add(
        Object(
            id=object_id,
            name=name,
            object_type=ObjectType.moon,
            wikidata_qid=qid,
        )
    )


def _feature(session: Session, feature_id: int | str, **kwargs) -> None:
    defaults = {
        "feature_id": str(feature_id),
        "source": FeatureSource.iau,
        "object_id": "naif-301",
        "name": f"Feature {feature_id}",
        "target": "moon",
        "center_lat": 0.0,
        "center_lon": 0.0,
        "diameter": 10.0,
        "feature_type_code": "AA",
        "approval_date": datetime.date(1970, 1, 1),
    }
    defaults.update(kwargs)
    session.add(Feature(**defaults))


class TestSlugs:
    """The ft- slug table backing the group registry."""

    def test_every_type_but_the_pads_has_a_unique_prefixed_slug(self):
        assert set(FEATURE_TYPES) - set(FEATURE_TYPE_SLUGS) == {LAUNCH_PAD}
        assert len(set(FEATURE_TYPE_SLUGS.values())) == len(FEATURE_TYPE_SLUGS)
        assert all(
            slug.startswith(FEATURE_TYPE_SLUG_PREFIX)
            for slug in FEATURE_TYPE_SLUGS.values()
        )

    def test_slugs_are_url_safe_and_readable(self):
        assert FEATURE_TYPE_SLUGS["AA"] == "ft-crater"
        assert FEATURE_TYPE_SLUGS["AL"] == "ft-albedo-feature"
        assert FEATURE_TYPE_CODE_BY_SLUG["ft-vallis"] == "VA"

    def test_meta_category_exists_for_the_ft_pages(self):
        """The browse node ft- pages breadcrumb up to."""
        spec = CATEGORY_BY_SLUG[SURFACE_FEATURES_SLUG]
        assert spec.wikidata_qid == "Q1463003"  # planetary nomenclature
        assert GROUP_BY_SLUG[SURFACE_FEATURES_SLUG].type is GroupType.CATEGORY

    def test_registry_carries_one_group_per_type(self):
        for code, slug in FEATURE_TYPE_SLUGS.items():
            group = GROUP_BY_SLUG[slug]
            assert group.type is GroupType.FEATURE_TYPE
            assert group.applies_to is GroupCategory.SURFACE_FEATURE
            assert group.wikidata_qid == FEATURE_TYPES[code].qid


class TestBuildFeatureTypeGroups:
    """Per-type roll-ups from the features table."""

    def test_counts_bodies_and_approval_range(self, session: Session):
        _body(session, "naif-301", "Moon", "Q405")
        _body(session, "naif-499", "Mars", "Q111")
        _feature(session, 1, approval_date=datetime.date(1935, 1, 1))
        _feature(session, 2, approval_date=datetime.date(1976, 5, 3))
        _feature(session, 3, object_id="naif-499", approval_date=None)
        session.flush()

        out = build_feature_type_groups(session, _names(session))
        stats = out.stats["ft-crater"]
        assert stats.feature_count == 3
        assert out.member_counts["ft-crater"] == 3
        assert stats.body_count == 2
        assert stats.bodies == [
            {
                "name": "Moon",
                "primary_type": "object",
                "primary_id": "naif-301",
                "n": 2,
            },
            {
                "name": "Mars",
                "primary_type": "object",
                "primary_id": "naif-499",
                "n": 1,
            },
        ]
        assert stats.first_approval == "1935-01-01"
        assert stats.last_approval == "1976-05-03"
        assert stats.approval_histogram == {1935: 1, 1976: 1}
        assert {k: v.name for k, v in stats.body_names.items()} == {
            "naif-301": "Moon",
            "naif-499": "Mars",
        }

    def test_unused_type_still_gets_an_empty_page(self, session: Session):
        _body(session, "naif-301", "Moon")
        _feature(session, 1)
        session.flush()

        out = build_feature_type_groups(session, _names(session))
        assert out.stats["ft-vallis"].feature_count == 0
        assert out.member_counts["ft-vallis"] == 0
        assert "ft-vallis" not in out.notable_members

    def test_unexportable_features_are_excluded(self, session: Session):
        """Members must match what the map + search index actually carry."""
        _body(session, "naif-301", "Moon")
        _feature(session, 1)
        _feature(session, 2, center_lat=None)  # no position → not exported
        _feature(session, 3, object_id=None)  # unmatched body → not exported
        session.flush()

        out = build_feature_type_groups(session, _names(session))
        assert out.stats["ft-crater"].feature_count == 1

    def test_largest_is_the_biggest_named_example(self, session: Session):
        _body(session, "naif-301", "Moon")
        _feature(session, 1, diameter=10.0)
        _feature(session, 2, diameter=93.0, name="Copernicus")
        _feature(session, 3, diameter=None)
        session.flush()

        out = build_feature_type_groups(session, _names(session))
        assert out.stats["ft-crater"].largest == {
            "name": "Copernicus",
            "primary_type": "naif",
            "primary_id": "301",
            "secondary_type": "feature",
            "secondary_id": "2",
            "diameter_km": 93.0,
        }

    def test_every_body_is_charted_most_features_first(self, session: Session):
        for i in range(15):
            _body(session, f"naif-{i}", f"Body {i}")
            for j in range(i + 1):
                _feature(session, i * 100 + j, object_id=f"naif-{i}")
        session.flush()

        stats = build_feature_type_groups(session, _names(session)).stats["ft-crater"]
        # The chart paginates, so the tail past the first page is kept too.
        assert len(stats.bodies) == 15
        assert stats.body_count == 15
        assert [b["n"] for b in stats.bodies] == sorted(
            (b["n"] for b in stats.bodies), reverse=True
        )

    def test_notable_ranks_by_prominence_then_size(self, session: Session):
        _body(session, "naif-301", "Moon")
        _feature(session, 1, name="Big anonymous", diameter=500.0)
        _feature(session, 2, name="Tycho", diameter=85.0, wikidata_qid="Q1")
        _feature(session, 3, name="Small anonymous", diameter=5.0)
        session.flush()

        out = build_feature_type_groups(session, _names(session, {"Q1": 42}))
        members = out.notable_members["ft-crater"]
        assert [m.names.name for m in members] == [
            "Tycho",
            "Big anonymous",
            "Small anonymous",
        ]
        assert members[0].feature_id == 2
        assert members[0].object_id == "naif-301"
        assert members[0].sitelinks_count == 42


class TestPlacesOnEarth:
    """Their label extent is no measurement."""

    @pytest.fixture
    def out(self, session: Session) -> FeatureTypeGroups:
        _body(session, "naif-399", "Earth")

        def place(feature_id: str, code: str, **kwargs) -> None:
            _feature(
                session,
                feature_id,
                object_id="naif-399",
                source=FeatureSource.gcat,
                name=feature_id.upper(),
                feature_type_code=code,
                diameter=None,
                label_extent_m=40_000,
                approval_date=None,
                **kwargs,
            )

        cape = {"group_slug": "site-cape"}
        place("dome", "L1")
        place("cape", "L1", **cape, launches=9)
        place("ksc", "L1", **cape, parent_feature_id="cape", wikidata_qid="Q1")
        place("lc1", "L2", **cape, parent_feature_id="ksc", launches=2)
        place("lc2", "L2", **cape, parent_feature_id="cape", launches=7)
        session.flush()
        return build_feature_type_groups(session, _names(session, {"Q1": 3}))

    def test_every_one_counts_and_none_has_a_size(self, out: FeatureTypeGroups):
        stats = out.stats["ft-launch-site"]
        assert stats.feature_count == out.member_counts["ft-launch-site"] == 3
        assert stats.largest is stats.median_diameter_km is None
        assert stats.approval_histogram == {}
        assert stats.source == FeatureSource.gcat

    def test_pads_are_on_no_list(self, out: FeatureTypeGroups):
        assert "ft-launch-pad" not in GROUP_BY_SLUG
        assert not any(slug.endswith("pad") for slug in out.stats)
        everything = out.stats[SURFACE_FEATURES_SLUG]
        assert (everything.feature_count, everything.type_count) == (3, 1)
        assert everything.families == [
            {"key": "built", "n": 3, "types": ["ft-launch-site"]}
        ]

    def test_ranked_by_launches_then_prominence(self, out: FeatureTypeGroups):
        sites = out.notable_members["ft-launch-site"]
        assert [m.feature_id for m in sites] == ["cape", "ksc", "dome"]

    def test_a_row_opens_the_group_and_says_what_holds_the_site(
        self, out: FeatureTypeGroups, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(notable, "collect_feature_images", lambda _fid: None)
        sites = out.notable_members["ft-launch-site"]
        assert notable_entries(sites)[1] == {
            "name": "KSC",
            "id": "naif-399",
            "feature_id": "ksc",
            "group": "site-cape",
        }
        assert notable_descriptions(sites, "fr", EntityStub()) == {
            "naif-399:ksc": "CAPE"
        }


class TestMetaCategoryStats:
    """The Surface Features browse node's own stat cards."""

    def test_totals_span_every_type(self, session: Session):
        _body(session, "naif-301", "Moon")
        _body(session, "naif-499", "Mars")
        _feature(session, 1)
        _feature(session, 2, object_id="naif-499")
        _feature(session, 3, object_id="naif-499", feature_type_code="VA")
        session.flush()

        stats = build_feature_type_groups(session, _names(session)).stats[
            SURFACE_FEATURES_SLUG
        ]
        assert stats.feature_count == 3
        assert stats.body_count == 2
        # Types with no features get a page but no chip, so they don't count.
        assert stats.type_count == 2

    def test_meta_node_is_absent_from_member_counts(self, session: Session):
        """The category tier sums that map — an entry here would double it."""
        _body(session, "naif-301", "Moon")
        _feature(session, 1)
        session.flush()

        out = build_feature_type_groups(session, _names(session))
        assert SURFACE_FEATURES_SLUG not in out.member_counts
        assert sum(out.member_counts.values()) == 1

    def test_families_cover_every_type_exactly_once(self, session: Session):
        """The curated grouping is a partition of the type codes."""
        _body(session, "naif-301", "Moon")
        for i, code in enumerate(FEATURE_TYPE_SLUGS):
            _feature(session, i, feature_type_code=code)
        session.flush()

        families = (
            build_feature_type_groups(session, _names(session))
            .stats[SURFACE_FEATURES_SLUG]
            .families
        )
        slugs = [slug for fam in families for slug in fam["types"]]
        assert sorted(slugs) == sorted(FEATURE_TYPE_SLUGS.values())
        assert len(slugs) == len(set(slugs))
        # Narrative order, not by size — impact leads even before any counting.
        assert [f["key"] for f in families] == list(FEATURE_FAMILY_CODES)

    def test_family_counts_and_type_order(self, session: Session):
        _body(session, "naif-301", "Moon")
        _feature(session, 1)  # AA — impact
        _feature(session, 2, feature_type_code="SF")  # impact
        _feature(session, 3, feature_type_code="SF")
        _feature(session, 4, feature_type_code="VA")  # erosional
        session.flush()

        families = {
            f["key"]: f
            for f in build_feature_type_groups(session, _names(session))
            .stats[SURFACE_FEATURES_SLUG]
            .families
        }
        assert families["impact"]["n"] == 3
        # Most-populated type first within the family.
        assert families["impact"]["types"][:2] == ["ft-satellite-feature", "ft-crater"]
        assert families["erosional"]["n"] == 1

    def test_unused_types_and_families_drop_out(self, session: Session):
        """A type with no chip can't be rendered, so it can't be listed."""
        _body(session, "naif-301", "Moon")
        _feature(session, 1)  # AA — impact, the only populated family
        session.flush()

        families = (
            build_feature_type_groups(session, _names(session))
            .stats[SURFACE_FEATURES_SLUG]
            .families
        )
        assert families == [{"key": "impact", "n": 1, "types": ["ft-crater"]}]

    def test_naming_origins_ranked_and_capped(self, session: Session):
        _body(session, "naif-301", "Moon")
        _feature(session, 1, ethnicity="Greek")
        _feature(session, 2, ethnicity="Greek")
        _feature(session, 3, ethnicity="Latin")
        _feature(session, 4, ethnicity=None)  # unattributed → not charted
        session.flush()

        origins = (
            build_feature_type_groups(session, _names(session))
            .stats[SURFACE_FEATURES_SLUG]
            .naming_origins
        )
        assert origins == [{"name": "Greek", "n": 2}, {"name": "Latin", "n": 1}]

    def test_per_type_stats_carry_no_type_count(self, session: Session):
        """Only the meta node emits ``feature_type_count`` in the bundle."""
        _body(session, "naif-301", "Moon")
        _feature(session, 1)
        session.flush()

        assert (
            build_feature_type_groups(session, _names(session))
            .stats["ft-crater"]
            .type_count
            == 0
        )


class TestNotableFeatureEntries:
    """Bundle entries for feature members route to the body's feature URL."""

    def test_entry_carries_host_body_and_feature_id(
        self, session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        # Thumbnails come from the real ingest cache; pin it empty here.
        monkeypatch.setattr(notable, "collect_feature_images", lambda _fid: None)
        _body(session, "naif-301", "Moon")
        _feature(session, 7, name="Tycho", diameter=85.29)
        session.flush()

        members = build_feature_type_groups(session, _names(session)).notable_members[
            "ft-crater"
        ]
        entries = notable_entries(members)
        assert entries == [
            {
                "name": "Tycho",
                "id": "naif-301",
                "feature_id": 7,
                "diameter_km": 85.29,
                "date": "1970-01-01",
            }
        ]

    def test_member_key_is_body_and_feature(self):
        assert feature_member_key("naif-301", 7) == "naif-301:7"


class TestDates:
    @pytest.mark.parametrize(
        ("slug", "dated"), [("org-nasa", True), ("ft-crater", False)]
    )
    def test_a_type_of_feature_was_not_founded(self, slug, dated):
        args: dict[str, Any] = {
            **dict.fromkeys(inspect.signature(_build_global).parameters),
            **dict.fromkeys(
                ("member_count", "sitelinks_count", "pha_count", "named_count"), 0
            ),
            "group": GROUP_BY_SLUG[slug],
            "extracted": {"inception": "1958-07-29", "dissolved": "2000"},
        }
        data = _build_global(**args)
        assert ("inception" in data, "dissolved" in data) == (dated, dated)
