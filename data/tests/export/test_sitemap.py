"""Tests for sitemap URL construction.

A path here must byte-match the canonical link its page states, built by
``frontend/src/lib/state/page-href.ts`` from the name of ``page-name.ts`` — a
mismatch makes the indexed URL point at another one.
"""

import gzip
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock

import orjson
import pytest
from sqlalchemy.orm import Session

from space_map_data.constants.providers import BASE_LOCALE
from space_map_data.export import sitemap
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.groups.registry import GROUPS, GroupType
from space_map_data.export.names import Names, ObjectNames
from space_map_data.export.objects.stars import PlanetObject, StarObject
from space_map_data.export.objects.writer import hash_bucket
from space_map_data.export.sitemap import (
    SITELINKS_THRESHOLD,
    PlanetPages,
    _bundle_names,
    _feature_paths,
    _group_name,
    _group_paths,
    _named,
    _notable_paths,
    _object_names,
    _object_path,
    _planet_paths,
    available_planet_pages,
    bundle_entries,
)
from space_map_data.export.swap import ExportRefused
from space_map_data.extrasolar.registry import ALIAS
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import Object, ObjectType, OrbitalSource
from space_map_data.utils.paths import MESSAGES_DIR
from tests.conftest import EntityStub, labelled, make_object
from tests.extrasolar.export_registry import write_registry
from tests.extrasolar.test_export_planets import PLANETS, STARS


def _entities(sitelinks: dict[str, int]) -> MagicMock:
    """Cache stub returning a sitelink count per feature QID."""

    def get_feature_entity(qid: str | None):
        if qid is None or qid not in sitelinks:
            return None
        return {"labels": {}, "sitelinks": {f"w{i}": "" for i in range(sitelinks[qid])}}

    cache = MagicMock()
    cache.get_feature_entity.side_effect = get_feature_entity
    return cache


def _feature(session: Session, feature_id: int | str, **kwargs) -> None:
    defaults = {
        "feature_id": str(feature_id),
        "source": FeatureSource.iau,
        "object_id": "naif-301",
        "name": f"Feature {feature_id}",
        "target": "moon",
        "wikidata_qid": f"Q{feature_id}",
        "center_lat": 0.0,
        "center_lon": 0.0,
        "feature_type_code": "AA",
    }
    defaults.update(kwargs)
    session.add(Feature(**defaults))


def _asteroid(obj_id: str, **kwargs) -> Object:
    return make_object(
        id=obj_id,
        object_type=ObjectType.asteroid,
        orbital_source=OrbitalSource.sbdb,
        **kwargs,
    )


def _write_bundles(bundle_dir: Path, n_buckets: int, entries: dict[str, dict]) -> None:
    """Write *entries* as the export does: one file per bucket that has one."""
    buckets: dict[int, dict[str, dict]] = {}
    for key, entry in entries.items():
        buckets.setdefault(hash_bucket(key, n_buckets), {})[key] = entry
    bundle_dir.mkdir(parents=True, exist_ok=True)
    for bucket, bucket_entries in buckets.items():
        (bundle_dir / f"{bucket}.json.gz").write_bytes(
            gzip.compress(orjson.dumps(bucket_entries))
        )


class TestObjectPath:
    """Id scheme → URL type segment."""

    def test_maps_each_known_prefix(self):
        assert _object_path("naif-499") == "/b/499"
        assert _object_path("spkid-2000001") == "/s/2000001"
        assert _object_path("norad_satcat-25544") == "/e/25544"
        assert _object_path("x-22137869") == "/x/22137869"

    def test_rejects_an_unknown_scheme(self):
        assert _object_path("bogus-1") is None
        assert _object_path("naif-") is None


class TestNamed:
    """The name segment of a path."""

    def test_encodes_the_name_as_encode_uri_component_does(self):
        assert _named("/b/599", "Jupiter I") == "/b/599/Jupiter%20I"
        assert _named("/s/1", "(1) Ceres / A&B") == "/s/1/(1)%20Ceres%20%2F%20A%26B"

    def test_leaves_a_nameless_page_without_the_segment(self):
        assert _named("/b/599", None) == "/b/599"
        assert _named("/b/599", "") == "/b/599"


class TestBundleNames:
    """Names read back from hash-bucketed bundles."""

    def test_reads_the_name_of_each_key(self, tmp_path: Path):
        _write_bundles(tmp_path, 3, {f"naif-{i}": {"name": f"N{i}"} for i in range(9)})

        names = _bundle_names(tmp_path, 3, ["naif-2", "naif-7"])
        assert names == {"naif-2": "N2", "naif-7": "N7"}

    def test_tells_an_entry_with_no_name_from_no_entry(self, tmp_path: Path):
        _write_bundles(tmp_path, 1, {"a": {"description": "x"}, "b": {"name": ""}})

        names = _bundle_names(tmp_path, 1, ["a", "b", "absent"])
        assert names == {"a": None, "b": None}

    def test_ignores_a_bucket_file_of_an_earlier_layout(self, tmp_path: Path):
        """A run with fewer buckets leaves the high-numbered files in place."""
        _write_bundles(tmp_path, 1, {"naif-399": {"name": "Earth"}})
        (tmp_path / "7.json.gz").write_bytes(
            gzip.compress(orjson.dumps({"naif-399": {"name": "Stale"}}))
        )

        assert _bundle_names(tmp_path, 1, ["naif-399"]) == {"naif-399": "Earth"}

    def test_reads_nothing_from_a_tier_with_no_bucket(self, tmp_path: Path):
        assert _bundle_names(tmp_path / "absent", 0, ["naif-399"]) == {}

    def test_skips_a_bucket_that_has_no_file(self, tmp_path: Path):
        assert _bundle_names(tmp_path, 4, ["naif-399"]) == {}


class TestObjectNames:
    """The page name of an object, as ``objectPageName`` gives it."""

    BUCKETS: ClassVar[dict[str, int]] = {BASE_LOCALE: 1, "global": 2}

    def _export(self, out_dir: Path) -> None:
        objects = out_dir / "objects"
        _write_bundles(
            objects / BASE_LOCALE,
            1,
            {"spkid-1": {"name": "Ceres"}, "spkid-2": {"description": "asteroid"}},
        )
        _write_bundles(
            objects / "__global__",
            2,
            {
                "spkid-1": {"name": "1 Ceres"},
                "spkid-2": {"name": "2 Pallas"},
                "spkid-3": {},
            },
        )

    def _names(self, out_dir: Path, ids: list[str]) -> dict[str, str | None]:
        localized = bundle_entries(out_dir / "objects" / BASE_LOCALE, 1, ids)
        return _object_names(out_dir, self.BUCKETS, ids, localized)

    def test_prefers_the_localized_name(self, tmp_path: Path):
        self._export(tmp_path)

        assert self._names(tmp_path, ["spkid-1"]) == {"spkid-1": "Ceres"}

    def test_falls_back_to_the_catalogue_name(self, tmp_path: Path):
        self._export(tmp_path)

        assert self._names(tmp_path, ["spkid-2"]) == {"spkid-2": "2 Pallas"}

    def test_keeps_an_exported_object_that_has_no_name(self, tmp_path: Path):
        self._export(tmp_path)

        assert self._names(tmp_path, ["spkid-3"]) == {"spkid-3": None}

    def test_leaves_out_an_object_the_export_does_not_have(self, tmp_path: Path):
        self._export(tmp_path)

        assert self._names(tmp_path, ["spkid-4"]) == {}


class TestNotablePaths:
    """Which objects are listed, and under which name."""

    def test_names_each_notable_object_from_the_bundles(
        self, session: Session, tmp_path: Path
    ):
        session.add(make_object(id="naif-399", naif_id=399, name="EARTH"))
        session.add(_asteroid("spkid-20000001", sitelinks_count=SITELINKS_THRESHOLD))
        session.add(_asteroid("spkid-29999999"))
        session.flush()
        _write_bundles(
            tmp_path / "objects" / BASE_LOCALE, 1, {"naif-399": {"name": "Earth"}}
        )
        _write_bundles(
            tmp_path / "objects" / "__global__",
            1,
            {"spkid-20000001": {"name": "1 Ceres"}, "spkid-29999999": {"name": "X"}},
        )

        paths = _notable_paths(session, tmp_path, {BASE_LOCALE: 1, "global": 1}, [])
        assert paths == {
            "naif-399": "/b/399/Earth",
            "spkid-20000001": "/s/20000001/1%20Ceres",
        }

    def test_skips_a_notable_object_the_export_does_not_have(
        self, session: Session, tmp_path: Path
    ):
        """It has no page: a lost comet stays in the catalogue."""
        session.add(_asteroid("spkid-1000004", sitelinks_count=SITELINKS_THRESHOLD))
        session.add(_asteroid("spkid-1000005", sitelinks_count=SITELINKS_THRESHOLD))
        session.flush()
        _write_bundles(tmp_path / "objects" / "__global__", 1, {"spkid-1000005": {}})

        paths = _notable_paths(session, tmp_path, {BASE_LOCALE: 0, "global": 1}, [])
        assert paths == {"spkid-1000005": "/s/1000005"}

    def test_lists_each_star_with_a_description_or_planets(
        self, session: Session, tmp_path: Path
    ):
        """A star or a star system with an entry has no row in the catalogue."""
        _write_bundles(
            tmp_path / "objects" / "__global__",
            1,
            {f"x-{n}": {"name": f"S{n}"} for n in (5, 6, 7, 9)},
        )
        _write_bundles(
            tmp_path / "objects" / BASE_LOCALE,
            1,
            {
                "x-5": {"name": "Sirius", "wikipedia": {"extract": "Sirius is…"}},
                "x-9": {"name": "Castor", "wikipedia": {"extract": "Castor is…"}},
            },
        )

        paths = _notable_paths(
            session,
            tmp_path,
            {BASE_LOCALE: 1, "global": 1},
            ["x-5", "x-6", "x-7", "x-8", "x-9"],
            {"x-6", "x-8"},
        )
        assert paths == {
            "x-5": "/x/5/Sirius",
            "x-6": "/x/6/S6",
            "x-9": "/x/9/Castor",
        }

    def test_never_lists_a_barycenter(self, session: Session, tmp_path: Path):
        """Its page is named by an app label, which no bundle carries."""
        session.add(
            make_object(
                id="naif-5",
                naif_id=5,
                object_type=ObjectType.barycenter,
                sitelinks_count=SITELINKS_THRESHOLD,
            )
        )
        session.flush()

        paths = _notable_paths(session, tmp_path, {BASE_LOCALE: 0, "global": 0}, [])
        assert paths == {}


class TestFeaturePaths:
    """Feature URLs and the notability floor gating them."""

    def test_builds_the_route_shape_the_app_resolves(self, session: Session):
        _feature(session, 7, name="Tycho")
        session.flush()

        paths = _feature_paths(session, _entities({"Q7": SITELINKS_THRESHOLD}))
        assert [path for _, path in paths] == ["/b/301/f/7/Tycho"]

    def test_drops_features_under_the_sitelink_floor(self, session: Session):
        _feature(session, 1, name="Famous")
        _feature(session, 2, name="Obscure")
        session.flush()

        paths = _feature_paths(
            session,
            _entities({"Q1": SITELINKS_THRESHOLD, "Q2": SITELINKS_THRESHOLD - 1}),
        )
        assert [path for _, path in paths] == ["/b/301/f/1/Famous"]

    def test_drops_features_with_no_wikidata_entity(self, session: Session):
        _feature(session, 1, name="Ghost")
        session.flush()

        assert _feature_paths(session, _entities({})) == []

    def test_takes_the_name_of_the_label_file(self, session: Session):
        """The page reads its name there, the IAU spelling."""
        _feature(session, 3, name="Plante", unicode_name="Planté")
        session.flush()

        paths = _feature_paths(session, _entities({"Q3": SITELINKS_THRESHOLD}))
        assert [path for _, path in paths] == ["/b/301/f/3/Plant%C3%A9"]

    def test_a_feature_with_a_group_page_is_not_listed(self, session: Session):
        for feature_id, group in (("cape", "site-cape"), ("dome", None)):
            _feature(
                session,
                feature_id,
                object_id="naif-399",
                source=FeatureSource.gcat,
                wikidata_qid="Q1",
                name="Dome",
                group_slug=group,
            )
        session.flush()

        paths = _feature_paths(session, _entities({"Q1": SITELINKS_THRESHOLD}))
        assert [path for _, path in paths] == ["/b/399/f/dome/Dome"]

    def test_skips_features_with_no_host_body(self, session: Session):
        _feature(session, 4, object_id=None)
        session.flush()

        assert _feature_paths(session, _entities({"Q4": SITELINKS_THRESHOLD})) == []

    @pytest.mark.parametrize(
        "missing",
        [{"center_lat": None}, {"center_lon": None}, {"feature_type_code": None}],
    )
    def test_skips_a_feature_the_gazetteer_leaves_out(
        self, session: Session, missing: dict
    ):
        """Such a feature has no page: the app reads its name from the gazetteer."""
        _feature(session, 5, **missing)
        session.flush()

        assert _feature_paths(session, _entities({"Q5": SITELINKS_THRESHOLD})) == []


class TestGroupName:
    """The page name of a group, as ``groupPageName`` gives it."""

    LABELS: ClassVar[dict[str, str]] = {
        "category_name_dwarf_planets": "Dwarf Planets",
        "orbit_class_APO": "Apollo",
    }

    def test_takes_the_exported_name(self):
        assert _group_name("const-starlink", "Starlink", self.LABELS) == "Starlink"

    def test_takes_the_app_label_of_a_category_over_the_exported_name(self):
        name = _group_name("cat-dwarf-planets", "dwarf planet", self.LABELS)
        assert name == "Dwarf Planets"

    def test_takes_the_app_label_of_an_orbit_class_the_export_does_not_name(self):
        assert _group_name("class-APO", None, self.LABELS) == "Apollo"

    def test_keeps_the_exported_name_of_an_orbit_class(self):
        name = _group_name("class-APO", "Low Earth orbit", self.LABELS)
        assert name == "Low Earth orbit"

    def test_the_compact_object_root_takes_its_category_label(self):
        labels = {"category_name_compact_objects": "Compact Objects"}
        assert _group_name("star-compact-object", "compact object", labels) == (
            "Compact Objects"
        )
        assert _group_name("star-pulsar", "pulsar", labels) == "pulsar"

    def test_gives_no_name_when_there_is_none(self):
        assert _group_name("const-unknown", None, self.LABELS) is None
        assert _group_name("class-XYZ", None, self.LABELS) is None

    def test_the_app_labels_every_category_and_orbit_class(self):
        """The label keys are the app's own: a renamed one must fail here."""
        app_labels = orjson.loads((MESSAGES_DIR / f"{BASE_LOCALE}.json").read_bytes())
        app_named = [
            g.slug
            for g in GROUPS
            if g.type
            in (
                GroupType.CATEGORY,
                GroupType.ORBIT_CLASS,
                GroupType.EARTH_ORBIT_CLASS,
            )
        ]

        unnamed = [s for s in app_named if not _group_name(s, None, app_labels)]
        assert app_named and unnamed == []


class TestGroupPaths:
    """Group URLs from the group index and bundles."""

    def test_names_each_group_of_the_index(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        messages = tmp_path / "messages"
        messages.mkdir()
        (messages / f"{BASE_LOCALE}.json").write_bytes(
            orjson.dumps({"category_name_planets": "Planets"})
        )
        monkeypatch.setattr(sitemap, "MESSAGES_DIR", messages)
        groups = tmp_path / "groups"
        _write_bundles(
            groups / BASE_LOCALE,
            1,
            {"const-oneweb": {"name": "OneWeb"}, "cat-planets": {"name": "planet"}},
        )
        (groups / "__index__.json").write_bytes(
            orjson.dumps({"const-oneweb": {}, "cat-planets": {}, "const-bare": {}})
        )

        assert _group_paths(tmp_path, 1) == {
            "const-oneweb": "/g/const-oneweb/OneWeb",
            "cat-planets": "/g/cat-planets/Planets",
            "const-bare": "/g/const-bare",
        }

    def test_a_constellation_lists_its_figure_in_its_home_culture(
        self, tmp_path: Path, monkeypatch
    ):
        messages = tmp_path / "messages"
        messages.mkdir()
        (messages / "en.json").write_bytes(b"{}")
        monkeypatch.setattr(sitemap, "MESSAGES_DIR", messages)
        groups = tmp_path / "groups"
        _write_bundles(groups / BASE_LOCALE, 1, {"sky-orion": {"name": "Orion"}})
        home = {"culture": "modern_iau", "figure": "Ori", "name": "Orion"}
        _write_bundles(
            groups / "__global__", 1, {"sky-orion": {"home_figure": home}, "sky-x": {}}
        )
        (groups / "__index__.json").write_bytes(
            orjson.dumps({"sky-orion": {}, "sky-x": {}})
        )

        assert _group_paths(tmp_path, 1, 1) == {
            "sky-orion": "/g/culture-modern_iau/f/Ori/Orion",
        }

    def test_lists_no_group_without_the_index(self, tmp_path: Path):
        assert _group_paths(tmp_path, 1) == {}


class TestWriteSitemap:
    """The sitemap index and its files."""

    def test_splits_the_urls_over_files_of_the_index(
        self, session: Session, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setattr(sitemap, "_MAX_URLS_PER_FILE", 2)
        _write_bundles(
            tmp_path / "objects" / "__global__",
            1,
            {f"spkid-{n}": {"name": f"A{n}"} for n in range(1, 4)},
        )
        for n in range(1, 4):
            session.add(_asteroid(f"spkid-{n}", sitelinks_count=SITELINKS_THRESHOLD))
        session.flush()
        seo = tmp_path / "seo"
        seo.mkdir()
        (seo / "sitemap-9.xml").write_text("stale")

        sitemap.write_sitemap(
            session,
            tmp_path,
            ObjectNames(_entities({}), session),
            {BASE_LOCALE: 0, "global": 1},
            {BASE_LOCALE: 0, "global": 0},
            [],
            PlanetPages([], {}),
            [],
        )
        assert sorted(p.name for p in seo.iterdir()) == [
            "sitemap-1.xml",
            "sitemap-2.xml",
            "sitemap.xml",
        ]
        index = (seo / "sitemap.xml").read_text()
        assert "<sitemapindex" in index
        assert f"<loc>{sitemap.SITE_ORIGIN}/sitemap-2.xml</loc>" in index
        assert (seo / "sitemap-1.xml").read_text().count("<url>") == 2
        assert (seo / "sitemap-2.xml").read_text().count("<url>") == 1

    def test_lists_a_star_with_a_description(self, session: Session, tmp_path: Path):
        """A star is listed when its entry in the base locale has a Wikipedia
        extract."""
        _write_bundles(
            tmp_path / "objects" / "__global__",
            1,
            {f"x-{n}": {"name": f"S{n}"} for n in (1, 2, 3)},
        )
        _write_bundles(
            tmp_path / "objects" / BASE_LOCALE,
            1,
            {
                "x-1": {"name": "Sirius", "wikipedia": {"extract": "Sirius is…"}},
                "x-2": {"description": "star", "wikipedia": {"url": "https://en…"}},
            },
        )
        # An extract in another language only.
        _write_bundles(
            tmp_path / "objects" / "fr", 1, {"x-3": {"wikipedia": {"extract": "…"}}}
        )

        pages = sitemap.write_sitemap(
            session,
            tmp_path,
            ObjectNames(_entities({}), session),
            {BASE_LOCALE: 1, "fr": 1, "global": 1},
            {BASE_LOCALE: 0, "global": 0},
            [StarObject(n, f"S{n}", f"Q{n}") for n in (1, 2, 3)],
            PlanetPages([], {}),
            [],
        )
        assert pages.objects == {"x-1": "/x/1/Sirius"}

    def test_lists_a_galaxy_as_it_lists_a_star(self, session: Session, tmp_path: Path):
        _write_bundles(
            tmp_path / "objects" / "__global__",
            1,
            {f"x-{n}": {"name": name} for n, name in ((1, "Milky Way"), (2, "Other"))},
        )
        _write_bundles(
            tmp_path / "objects" / BASE_LOCALE,
            1,
            {"x-1": {"wikipedia": {"extract": "The Milky Way is…"}}},
        )
        galaxies = [
            StarObject(
                1, "Milky Way", "Q321", object_type="galaxy", galaxy="milky-way"
            ),
            StarObject(2, "Other", None, object_type="galaxy", galaxy="other"),
        ]
        pages = sitemap.write_sitemap(
            session,
            tmp_path,
            ObjectNames(_entities({}), session),
            {BASE_LOCALE: 1, "global": 1},
            {BASE_LOCALE: 0, "global": 0},
            galaxies,
            PlanetPages([], {}),
            [],
        )
        assert pages.objects == {"x-1": "/x/1/Milky%20Way"}

    def test_lists_each_planet_and_host_after_the_other_pages(
        self, session: Session, tmp_path: Path
    ):
        """A host with a description is listed once, under the name of its
        entry."""
        _write_bundles(
            tmp_path / "objects" / BASE_LOCALE,
            1,
            {"x-7": {"name": "Sirius", "wikipedia": {"extract": "Sirius is…"}}},
        )
        planets = PlanetPages(
            [(7, 1, "Sirius b"), (9, 1, "Nine b")], {7: "Sir", 9: "Nine"}
        )

        pages = sitemap.write_sitemap(
            session,
            tmp_path,
            ObjectNames(_entities({}), session),
            {BASE_LOCALE: 1, "global": 0},
            {BASE_LOCALE: 0, "global": 0},
            [StarObject(7, "Sir", "Q7")],
            planets,
            [],
        )
        assert pages.objects == {"x-7": "/x/7/Sirius"}
        assert _locs(tmp_path) == [
            f"{sitemap.SITE_ORIGIN}/x/7/Sirius",
            f"{sitemap.SITE_ORIGIN}/x/9/Nine",
            f"{sitemap.SITE_ORIGIN}/x/7/b/1/Sirius%20b",
            f"{sitemap.SITE_ORIGIN}/x/9/b/1/Nine%20b",
        ]

    def test_lists_a_host_without_a_description_with_its_record(
        self, session: Session, tmp_path: Path
    ):
        """Its path has the name of its entry."""
        _write_bundles(
            tmp_path / "objects" / "__global__", 1, {"x-7": {"name": "Sirius"}}
        )
        planets = PlanetPages([(7, 1, "Sirius b")], {7: "Sir"})

        pages = sitemap.write_sitemap(
            session,
            tmp_path,
            ObjectNames(_entities({}), session),
            {BASE_LOCALE: 0, "global": 1},
            {BASE_LOCALE: 0, "global": 0},
            [StarObject(7, "Sir", "Q7")],
            planets,
            [],
        )
        assert pages.objects == {"x-7": "/x/7/Sirius"}
        assert _locs(tmp_path) == [
            f"{sitemap.SITE_ORIGIN}/x/7/Sirius",
            f"{sitemap.SITE_ORIGIN}/x/7/b/1/Sirius%20b",
        ]


def _locs(out_dir: Path) -> list[str]:
    text = (out_dir / "seo" / "sitemap-1.xml").read_text()
    return [
        line.split("<loc>")[1].split("</loc>")[0]
        for line in text.splitlines()
        if "<loc>" in line
    ]


class TestPlanetPaths:
    """The pages of the planets and of their hosts."""

    def test_names_each_host_and_planet_as_the_app_does(self):
        planets = PlanetPages(
            [(5, 1, "HD 1 b"), (5, 2, "Lucky"), (6, 1, None)], {5: "HD 1", 6: None}
        )
        assert _planet_paths(planets, {}, {}) == [
            "/x/5/HD%201",
            "/x/6",
            "/x/5/b/1/HD%201%20b",
            "/x/5/b/2/Lucky",
            "/x/6/b/1",
        ]

    def test_leaves_out_a_host_with_an_entry(self):
        """The star's own path, with the name of its entry, lists it."""
        planets = PlanetPages([(5, 1, "Sirius b")], {5: "Sir"})
        paths = _planet_paths(planets, {"x-5": "/x/5/Sirius"}, {})
        assert paths == ["/x/5/b/1/Sirius%20b"]

    def test_names_a_planet_with_an_entry_as_its_page(
        self, session: Session, tmp_path: Path
    ):
        """The name of its entry, its host's and its letter, not the name of
        its system file."""
        planets = PlanetPages([(7, 1, "CD Cet b")], {7: "CD Ceti"})
        names = ObjectNames(EntityStub(), session)
        sitemap.write_sitemap(
            session,
            tmp_path,
            names,
            {BASE_LOCALE: 0, "global": 0},
            {BASE_LOCALE: 0, "global": 0},
            [],
            planets,
            planets.served([PlanetObject(7, 1, "CD Cet b", "Q1", letter="b")]),
        )
        assert _locs(tmp_path) == [
            f"{sitemap.SITE_ORIGIN}/x/7/CD%20Ceti",
            f"{sitemap.SITE_ORIGIN}/x/7/b/1/CD%20Ceti%20b",
        ]


def _export_planets(registry_root: Path, out: Path) -> None:
    export_extrasolar(
        registry_root, out, workers=1, cultures_dir=out.parent / "no-cultures"
    )


class TestAvailablePlanetPages:
    """The planets and their hosts' names, from the served extrasolar export."""

    def test_reads_each_planet_and_its_host_name(self, tmp_path: Path):
        """A host in another region than its system; a star with no planet is
        no host. A planet has the name of its page: its host's and its letter,
        or its IAU name."""
        built = write_registry(tmp_path / "reg", STARS, planets=PLANETS)
        _export_planets(built.root, tmp_path / "out")
        ids = built.ids

        pages = available_planet_pages(tmp_path / "out")
        hosts = {0: "Host A", 1: "Lit B", 2: "OGLE-1L", 3: "PSR 1", 4: "Host A B"}
        assert pages.planets == sorted(
            [
                (ids[0], 1, "Host A b"),
                (ids[0], 2, "Lucky"),
                (ids[1], 1, "Lit B b"),
                (ids[2], 1, "OGLE-1L b"),
                (ids[3], 1, "PSR 1 b"),
                (ids[4], 1, "Host A B b"),
            ]
        )
        assert pages.hosts == {ids[index]: name for index, name in hosts.items()}
        assert pages.iau_hosts == frozenset()
        assert pages.served_names[f"x-{ids[0]}"] == Names("Host A")
        assert pages.served_names[f"x-{ids[0]}-b-2"] == Names("Lucky")

    def test_an_export_without_page_names_is_refused(self, tmp_path: Path):
        """The lists and the search name a planet from its system file, so an
        export from before `names` must run again before any other export."""
        out = tmp_path / "out"
        built = write_registry(tmp_path / "reg", STARS, planets=PLANETS)
        _export_planets(built.root, out)
        path = next((out / "v1" / "x" / "planets").glob("[0-9]*.json.gz"))
        content = orjson.loads(gzip.decompress(path.read_bytes()))
        for record in content["planets"]:
            del record["names"]
        path.write_bytes(gzip.compress(orjson.dumps(content)))
        with pytest.raises(KeyError, match="--only extrasolar"):
            available_planet_pages(out)

    def test_the_served_planets_with_an_entry_and_their_host_names(self):
        pages = PlanetPages(
            [(7, 1, "Sirius b"), (7, 2, None)], {7: "Sirius"}, frozenset({7})
        )
        objects = [PlanetObject(7, 2, "c", "Q1"), PlanetObject(7, 3, "d", "Q2")]
        assert pages.served(objects) == [
            PlanetObject(7, 2, "c", "Q1", host_name="Sirius", host_iau_named=True)
        ]

    def test_names_that_differ_from_the_pages_now_are_stale(self, session: Session):
        """A Wikidata download after the extrasolar export gave the host a
        name in Japanese, which its planet does not have yet."""
        pages = PlanetPages(
            [(7, 1, "Sirius b")],
            {7: "Sirius"},
            served_names={
                "x-7": Names("Sirius", {"ja": "シリウス"}),
                "x-7-b-1": Names("Sirius b"),
            },
        )
        stars = [StarObject(7, "Sirius", "Q1")]
        planets = pages.served([PlanetObject(7, 1, "Sirius b", "Q2", letter="b")])
        sirius = labelled({"en": "Sirius", "ja": "シリウス"})
        names = ObjectNames(EntityStub({"Q1": sirius}), session, stars, planets)
        assert pages.stale_names(names, stars, planets) == [
            "x-7-b-1 (ja): Sirius b → シリウス b"
        ]

    def test_follows_the_served_export_not_the_registry(self, tmp_path: Path):
        """An export that refuses the registry leaves the served pages."""
        out = tmp_path / "out"
        built = write_registry(tmp_path / "reg", STARS, planets=PLANETS)
        _export_planets(built.root, out)
        served = available_planet_pages(out)
        changed = write_registry(tmp_path / "reg2", STARS, planets=PLANETS[:1])
        with pytest.raises(ExportRefused):
            _export_planets(changed.root, out)
        assert available_planet_pages(out) == served

    def test_an_alias_number_has_no_page(self, tmp_path: Path):
        out = tmp_path / "out"
        _export_planets(
            write_registry(tmp_path / "reg", STARS, planets=PLANETS).root, out
        )
        dropped = [p for p in PLANETS if (p["_host"], p["number"]) != (0, 2)]
        built = write_registry(
            tmp_path / "reg2",
            STARS,
            planets=dropped,
            planet_status=[(0, 2, ALIAS, (0, 1))],
        )
        _export_planets(built.root, out)
        numbers = [
            (host, number) for host, number, _ in available_planet_pages(out).planets
        ]
        assert (built.ids[0], 1) in numbers
        assert (built.ids[0], 2) not in numbers

    def test_an_export_without_planets_gives_none(self, tmp_path: Path):
        built = write_registry(tmp_path / "reg", STARS)
        _export_planets(built.root, tmp_path / "out")
        assert available_planet_pages(tmp_path / "out") == PlanetPages([], {})

    def test_no_export_gives_none(self, tmp_path: Path, caplog):
        assert available_planet_pages(tmp_path) == PlanetPages([], {})
        assert "No planet pages" in caplog.text
