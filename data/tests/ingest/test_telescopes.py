"""Tests for the observatories and telescopes as features of Earth."""

from collections.abc import Iterator
from typing import Any, ClassVar

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.constants.nomenclature.observatories import (
    GroundPlace,
    TelescopeKind,
    ground_places,
)
from space_map_data.ingest.providers.earth_places import place_row, replace_places
from space_map_data.ingest.providers.telescopes import build_telescope_features
from space_map_data.models.feature import Feature, FeatureSource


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
            SITE | {"parent": "other"},
        ],
    )
    def test_a_bad_entry_fails(self, bad):
        with pytest.raises(ValueError, match="bad entry"):
            GroundPlace(**bad)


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
