"""Tests for the launch-site labels of the map."""

import pytest

from space_map_data.constants.earth_sats.launch_sites import LAUNCH_SITES
from space_map_data.export.groups.launch_labels import (
    MIN_RANGE_DIAMETER_M,
    PAD_DIAMETER_M,
    _span,
    build_launch_labels,
)
from space_map_data.export.groups.launch_site import GcatPlaces
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.models.object import LaunchPad, LaunchSite


class _NoEntities(WikidataEntityCache):
    def __init__(self) -> None:
        pass

    def get_referenced(self, qid: str | None) -> None:
        return None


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


def _labels(places: GcatPlaces, slug: str) -> list[dict]:
    found = build_launch_labels(places, _NoEntities())
    return [label for label in found if label["slug"] == slug]


class TestSpan:
    def test_the_circle_is_centred_between_the_farthest_points(self):
        (lat, lon), diameter = _span([(0, 10), (0, 12), (0, 10.5)])
        assert (lat, lon) == pytest.approx((0, 11))
        assert diameter == pytest.approx(2 * 111_195)

    def test_holds_together_across_the_antimeridian(self):
        (_, lon), diameter = _span([(0, 179.5), (0, -179.5)])
        assert abs(lon) == pytest.approx(180)
        assert diameter == pytest.approx(111_195)


class TestLevels:
    def test_a_range_its_places_and_their_pads(self):
        places = _places(
            [_pad("CC", "LC40", 28.56, -80.58), _pad("KSC", "LC39A", 28.61, -80.60)]
        )
        labels = _labels(places, "site-cape-canaveral")
        assert [label["name"] for label in labels[1:]] == [
            "CC Base, Shore",
            "KSC Base, Shore",
            "LC40",
            "LC39A",
        ]
        assert labels[0]["diameter_m"] == MIN_RANGE_DIAMETER_M
        assert labels[-1]["diameter_m"] == PAD_DIAMETER_M

    def test_a_place_that_is_the_range_gets_no_label_of_its_own(self):
        labels = _labels(_places([_pad("GIK-5", "LC1", 45.92, 63.34)]), "site-baikonur")
        assert len(labels) == 2


class TestPads:
    def test_pads_on_one_point_are_one_label_named_by_the_most_launched(self):
        places = _places(
            [
                _pad("GIK-5", "LC81", 46.07, 62.98),
                _pad("GIK-5", "LC81/23", 46.07, 62.98),
            ],
            {("GIK-5", "LC81/23"): 3},
        )
        assert [x["name"] for x in _labels(places, "site-baikonur")[1:]] == ["LC81/23"]

    def test_a_coarse_position_is_kept_only_for_a_pad_that_launched(self):
        places = _places(
            [
                _pad("GIK-5", "used", 46.0, 63.0, error=0.1),
                _pad("GIK-5", "unused", 46.1, 63.1, error=0.1),
                _pad("GIK-5", "unstated", 46.2, 63.2, error=None),
            ],
            {("GIK-5", "used"): 1},
        )
        names = [x["name"] for x in _labels(places, "site-baikonur")[1:]]
        assert names == ["used", "unstated"]

    def test_a_pad_that_never_launched_does_not_move_the_range(self):
        places = _places(
            [_pad("GIK-5", "used", 46.0, 63.0), _pad("GIK-5", "far", 40.0, 63.0)],
            {("GIK-5", "used"): 1},
        )
        assert _labels(places, "site-baikonur")[0]["lat"] == 46.0


class TestCuration:
    def test_labelled_places_are_gcat_sites_of_the_range(self):
        for spec in LAUNCH_SITES:
            assert set(spec.labelled_places) <= set(spec.gcat_sites), spec.slug

    def test_no_gcat_place_is_on_the_map_twice(self):
        codes = [c for s in LAUNCH_SITES if s.on_map for c in s.gcat_sites]
        assert len(set(codes)) == len(codes)
