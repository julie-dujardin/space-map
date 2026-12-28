"""Tests for the observatories and telescopes as features of Earth."""

from collections.abc import Iterator
from typing import Any, ClassVar

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.constants.nomenclature.observatories import (
    GroundPlace,
    Light,
    TelescopeKind,
    discovery_place,
    ground_place_refs,
    ground_places,
)
from space_map_data.ingest.providers.earth_places import place_row, replace_places
from space_map_data.ingest.providers.telescopes import build_telescope_features
from space_map_data.models.feature import Feature, FeatureSource

pytestmark = pytest.mark.usefixtures("overlay")


@pytest.fixture
def session(monkeypatch, engine) -> Iterator[Session]:
    """Fresh in-memory SQLite installed as the global session."""
    with Session(engine) as sess:
        monkeypatch.setattr("space_map_data.utils.db._session", sess)
        yield sess


def _row(source: FeatureSource, feature_id: str) -> dict:
    return place_row(source, feature_id, feature_id.upper(), 1.0, 2.0)


class TestGroundPlace:
    """What the manifest may say of a place."""

    SITE: ClassVar[dict[str, Any]] = {
        "slug": "s",
        "name": "S",
        "lat": 1.0,
        "lon": 2.0,
        "type": "observatory",
        "country": "FR",
    }
    TELESCOPE: ClassVar[dict[str, Any]] = SITE | {
        "type": "telescope",
        "kind": TelescopeKind.optical,
    }

    def test_a_telescope_may_have_every_fact(self):
        place = GroundPlace(
            **self.TELESCOPE,
            qid="Q1",
            aperture_m=4,
            first_light="1973-02",
            ended="1973",
            mpc_code="E10",
            sources={"position": "set by hand"},
        )
        assert place.aperture_m == 4

    @pytest.mark.parametrize(
        "bad",
        [
            SITE | {"kind": TelescopeKind.radio},
            SITE | {"aperture_m": 4},
            SITE | {"type": "office"},
            SITE | {"lat": 91},
            SITE | {"qid": "1"},
            SITE | {"operators": ["NASA"]},
            SITE | {"mpc_code": "12"},
            SITE | {"sources": {"height": "a guess"}},
            TELESCOPE | {"kind": None},
            TELESCOPE | {"aperture_m": 0},
            TELESCOPE | {"first_light": "1973-13"},
            TELESCOPE | {"first_light": "1990", "ended": "1980"},
            TELESCOPE | {"first_light": "1990-05", "ended": "1990-04-01"},
            TELESCOPE | {"first_light": "1990", "under_construction": True},
            SITE | {"under_construction": True},
            SITE | {"parent": "other", "country": None},
            SITE | {"country": None},
            SITE | {"country": "France"},
            SITE | {"opened": 1980, "closed": 1970},
            SITE | {"light": (Light.radio,)},
            TELESCOPE | {"parent": "other"},
            TELESCOPE | {"opened": 1980},
            SITE | {"mpc_sites_since": 1898},
            SITE | {"label_extent_m": 0},
            SITE | {"label_extent_m": 1.5},
            SITE | {"types": [2001]},
            SITE | {"works": [{"title": "No link"}]},
            SITE | {"works": [{"title": "", "url": "https://example.org"}]},
        ],
    )
    def test_a_bad_entry_fails(self, bad):
        with pytest.raises(ValueError, match="bad entry"):
            GroundPlace(**bad)


def test_a_telescope_without_light_has_that_of_its_kind():
    places = {place.slug: place for place in ground_places()}
    assert places["dss-43"].light == (Light.radio,)
    assert places["alma"].light == (Light.millimetre,)


class TestDiscoveryPlace:
    """The page of a site that the Minor Planet Center names."""

    @pytest.mark.parametrize(
        ("site", "date", "slug"),
        [
            ("Kitt Peak", "1981-02-01", "kitt-peak"),
            ("Mauna Kea", "2001-02-01", "maunakea"),
            ("Kitt Peak-Bok", "2020-02-01", "bok-telescope"),
            # The satellite, not the Wise Observatory.
            ("WISE", "2010-07-16", None),
            ("Wise", "2007-07-16", "wise"),
            # From the private observatory of Max Wolf until 1897.
            ("Heidelberg", "1891-12-22", None),
            ("Heidelberg", "1898-09-11", "heidelberg-konigstuhl"),
        ],
    )
    def test_a_site_has_the_place_of_its_time(self, site, date, slug):
        assert discovery_place(site, date) == slug


class TestRows:
    def test_the_manifest_becomes_features(self):
        rows = {row["feature_id"]: row for row in build_telescope_features()}
        assert rows.keys() == {place.slug for place in ground_places()}
        site, held = rows["kitt-peak"], rows["mayall-telescope"]
        assert (site["feature_type_code"], site["parent_feature_id"]) == ("O1", None)
        assert held["feature_type_code"] == "O3"
        assert held["parent_feature_id"] == "kitt-peak"
        assert held["aperture_m"] == 4
        extents = [row["label_extent_m"] for row in (site, rows["fast"], held)]
        assert extents == [20_000, 20_000, 1_000]

    def test_a_position_that_is_not_the_items_has_its_credit(self):
        source = {p.slug: p.sources.get("position") for p in ground_places()}
        credits = {
            (source[row["feature_id"]] or "item").split(" code")[0]: row[
                "position_source"
            ]
            for row in build_telescope_features()
        }
        assert credits["OpenStreetMap"] == "openstreetmap"
        assert credits["MPC observatory"] == "mpc-observatories"
        assert credits["set by hand"] is credits["item"] is None


class TestOverlay:
    """More places, from the download dir."""

    PLACE = """
- slug: hidden-dish
  name: Hidden Dish
  lat: 1
  lon: 2
  country: FR
  kind: radio
  label: false
  label_extent_m: 300
  types: [Q5, A plain name]
  works: [{title: A book, url: "https://example.org"}]
"""

    def test_its_places_join_those_of_the_manifest(self, overlay):
        overlay.write_text(self.PLACE)
        rows = {row["feature_id"]: row for row in build_telescope_features()}
        row = rows["hidden-dish"]
        assert "kitt-peak" in rows
        assert (row["has_label"], row["label_extent_m"]) == (False, 300)
        assert row["types"] == ["Q5", "A plain name"]
        assert row["works"] == [{"title": "A book", "url": "https://example.org"}]
        assert rows["kitt-peak"]["has_label"] is True

    def test_a_type_is_downloaded_only_where_it_is_an_item(self, overlay):
        overlay.write_text(self.PLACE)
        assert "Q5" in ground_place_refs()
        assert "A plain name" not in ground_place_refs()

    def test_it_may_have_only_comments(self, overlay):
        overlay.write_text("# Nothing yet\n")
        assert "kitt-peak" in {place.slug for place in ground_places()}

    def test_a_slug_of_the_manifest_is_taken(self, overlay):
        overlay.write_text(self.PLACE.replace("hidden-dish", "kitt-peak"))
        with pytest.raises(ValueError, match="kitt-peak"):
            ground_places()


class TestReplacePlaces:
    """An id is in URLs, so it is a slug and names one place of Earth."""

    def test_only_the_rows_of_the_sources_are_replaced(self, session: Session):
        session.add(Feature(**_row(FeatureSource.iau, "1")))
        session.commit()
        old = {FeatureSource.gcat: ["pad", "moves"], FeatureSource.telescopes: ["old"]}
        new = {FeatureSource.gcat: ["pad"], FeatureSource.telescopes: ["moves"]}
        for ids in (old, new):
            replace_places({s: [_row(s, i) for i in held] for s, held in ids.items()})
        assert set(session.scalars(select(Feature.feature_id))) == {"1", "pad", "moves"}

    @pytest.mark.parametrize(
        ("ids", "message"),
        [
            (["dome", "dome"], r"shared \['dome \(DOME, DOME\)'\]"),
            (["pad"], r"shared \['pad \(PAD, PAD\)'\]"),
            (["12"], r"malformed \['12'\]"),
            (["a_b"], r"malformed \['a_b'\]"),
        ],
    )
    def test_a_bad_id_stops_the_ingest(self, session: Session, ids, message):
        pads = {FeatureSource.gcat: [_row(FeatureSource.gcat, "pad")]}
        replace_places(pads)
        bad = [_row(FeatureSource.telescopes, i) for i in ids]
        with pytest.raises(RuntimeError, match=message):
            replace_places(pads | {FeatureSource.telescopes: bad})
        assert list(session.scalars(select(Feature.feature_id))) == ["pad"]
