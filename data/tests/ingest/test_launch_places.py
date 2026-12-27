"""Tests for the launch ranges, places and pads as features of Earth."""

import re
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.constants.earth_sats.launch_sites import LAUNCH_SITES
from space_map_data.export.groups.launch_site import GcatPlaces
from space_map_data.ingest.providers import launch_places
from space_map_data.ingest.providers.launch_places import (
    MIN_RANGE_EXTENT_M,
    PAD_EXTENT_M,
    build_launch_features,
    span,
)
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import LaunchPad, LaunchSite


def _places(
    pads: list[LaunchPad], launches: dict[tuple[str, str], int] | None = None
) -> GcatPlaces:
    places = GcatPlaces()
    for code in {pad.site for pad in pads}:
        places.ucode_by_code[code] = code
        places.canonical[code] = LaunchSite(
            code=code, name=f"{code} Base, Shore, Country", latitude=0.0, longitude=0.0
        )
    for pad in pads:
        places.pads[pad.site].append(pad)
    for key, n in (launches or {}).items():
        places.pad_launches[key] = {str(i) for i in range(n)}
    return places


def _pad(
    site: str, code: str, lat: float, lon: float, error: float | None = 0.0001
) -> LaunchPad:
    return LaunchPad(site=site, code=code, latitude=lat, longitude=lon, error_deg=error)


def _pads(rows: list[dict]) -> dict[str, dict]:
    return {row["name"]: row for row in rows if row["feature_type_code"] == "L2"}


class TestSpan:
    def test_the_circle_is_centred_between_the_farthest_points(self):
        (lat, lon), diameter = span([(0, 10), (0, 12), (0, 10.5)])
        assert (lat, lon) == pytest.approx((0, 11))
        assert diameter == pytest.approx(2 * 111_195)

    def test_holds_together_across_the_antimeridian(self):
        (_, lon), diameter = span([(0, 179.5), (0, -179.5)])
        assert abs(lon) == pytest.approx(180)
        assert diameter == pytest.approx(111_195)


class TestLevels:
    def test_a_range_its_places_and_their_pads(self):
        rows = build_launch_features(
            _places(
                [_pad("CC", "LC40", 28.56, -80.58), _pad("KSC", "LC39A", 28.61, -80.6)]
            )
        )
        found = [
            (row["feature_id"], row["name"], row["parent_feature_id"]) for row in rows
        ]
        assert found[1:] == [
            ("cape-canaveral-cc", "CC Base, Shore", "cape-canaveral"),
            ("cape-canaveral-ksc", "KSC Base, Shore", "cape-canaveral"),
            ("cape-canaveral-lc40", "LC40", "cape-canaveral-cc"),
            ("cape-canaveral-lc39a", "LC39A", "cape-canaveral-ksc"),
        ]
        assert rows[0]["label_extent_m"] == MIN_RANGE_EXTENT_M
        assert rows[-1]["label_extent_m"] == PAD_EXTENT_M
        assert all("diameter" not in row for row in rows)
        assert {row["group_slug"] for row in rows} == {"site-cape-canaveral"}

    def test_a_place_that_is_the_range_is_no_feature_of_its_own(self):
        rows = build_launch_features(_places([_pad("GIK-5", "LC1", 45.92, 63.34)]))
        assert [row["feature_id"] for row in rows] == ["baikonur", "baikonur-lc1"]


class TestPads:
    def test_of_the_pads_on_one_point_the_most_launched_has_the_label(self):
        rows = build_launch_features(
            _places(
                [
                    _pad("GIK-5", "LC81", 46.07, 62.98),
                    _pad("GIK-5", "LC81/23", 46.07, 62.98),
                ],
                {("GIK-5", "LC81/23"): 3},
            )
        )
        labels = {name: pad["has_label"] for name, pad in _pads(rows).items()}
        assert labels == {"LC81": False, "LC81/23": True}
        assert all(p["label_extent_m"] == PAD_EXTENT_M for p in _pads(rows).values())
        assert [p["launches"] for p in _pads(rows).values()] == [0, 3]

    def test_a_coarse_position_has_a_label_only_for_a_pad_that_launched(self):
        rows = build_launch_features(
            _places(
                [
                    _pad("GIK-5", "used", 46.0, 63.0, error=0.1),
                    _pad("GIK-5", "unused", 46.1, 63.1, error=0.1),
                    _pad("GIK-5", "unstated", 46.2, 63.2, error=None),
                ],
                {("GIK-5", "used"): 1},
            )
        )
        labelled = [n for n, pad in _pads(rows).items() if pad["has_label"]]
        assert labelled == ["used", "unstated"]

    def test_a_pad_that_never_launched_does_not_move_the_range(self):
        rows = build_launch_features(
            _places(
                [_pad("GIK-5", "used", 46.0, 63.0), _pad("GIK-5", "far", 40.0, 63.0)],
                {("GIK-5", "used"): 1},
            )
        )
        assert rows[0]["center_lat"] == 46.0


class TestIds:
    """An id is in URLs, so it must stay the same from run to run."""

    def test_a_code_becomes_a_slug(self):
        rows = build_launch_features(_places([_pad("GIK-5", "LC81/23 (N)", 46.0, 63)]))
        assert rows[-1]["feature_id"] == "baikonur-lc81-23-n"

    def test_ids_depend_on_neither_row_order_nor_launches(self):
        pads = [_pad("GIK-5", "LC1", 46.0, 63.0), _pad("GIK-5", "LC2", 46.0, 63.0)]
        one = build_launch_features(_places(pads, {("GIK-5", "LC1"): 2}))
        other = build_launch_features(_places(pads[::-1], {("GIK-5", "LC2"): 2}))
        assert {(row["feature_id"], row["name"]) for row in one} == {
            (row["feature_id"], row["name"]) for row in other
        }

    def test_two_pads_with_one_slug_stop_the_ingest(self):
        pads = [_pad("GIK-5", "LC1/2", 46.0, 63.0), _pad("GIK-5", "LC1-2", 46.1, 63.0)]
        with pytest.raises(RuntimeError, match=r"baikonur-lc1-2 \(LC1/2, LC1-2\)"):
            build_launch_features(_places(pads))

    def test_the_two_owners_of_plesetsk_have_their_own_ids(self):
        pads = [_pad("GIK-1", "LC158", 62.9, 40.8), _pad("GNIIP", "LC158", 62.8, 40.7)]
        ids = [row["feature_id"] for row in build_launch_features(_places(pads))]
        assert ids[-2:] == ["plesetsk-lc158", "plesetsk-gniip-lc158"]

    def test_the_range_slugs_are_valid_ids(self):
        for spec in LAUNCH_SITES:
            assert re.fullmatch(r"[a-z0-9-]+", spec.slug), spec.slug
            assert not spec.slug.isdigit()


class TestIngest:
    @pytest.fixture
    def session(self, monkeypatch, engine) -> Iterator[Session]:
        """Fresh in-memory SQLite installed as the global session."""
        with Session(engine) as sess:
            monkeypatch.setattr("space_map_data.utils.db._session", sess)
            yield sess

    def test_replaces_only_its_own_rows(self, session: Session, monkeypatch):
        for feature_id, source in (("1", "iau"), ("old-site", "gcat")):
            session.add(
                Feature(
                    feature_id=feature_id,
                    source=FeatureSource(source),
                    name=feature_id,
                    target="x",
                )
            )
        session.commit()
        places = _places([_pad("GIK-5", "LC1", 45.92, 63.34)])
        monkeypatch.setattr(launch_places, "load_gcat_places", lambda _: places)
        launch_places.ingest()
        launch_places.ingest()
        assert sorted(session.scalars(select(Feature.feature_id))) == [
            "1",
            "baikonur",
            "baikonur-lc1",
        ]


class TestCuration:
    def test_labelled_places_are_gcat_sites_of_the_range(self):
        for spec in LAUNCH_SITES:
            assert set(spec.labelled_places) <= set(spec.gcat_sites), spec.slug

    def test_no_gcat_place_is_on_the_map_twice(self):
        codes = [c for s in LAUNCH_SITES if s.on_map for c in s.gcat_sites]
        assert len(set(codes)) == len(codes)
