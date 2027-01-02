"""Tests for the rocket pages and the links between a craft and its rocket."""

import pytest

from space_map_data.export.groups.launch_site import (
    build_launch_site_stats,
    load_gcat_places,
)
from space_map_data.export.groups.launch_vehicle import (
    build_launch_vehicle_stats,
    build_payload_pages,
    build_rockets_page,
)
from space_map_data.export.groups.membership import build_earth_groups_data
from space_map_data.export.names import ObjectNames
from space_map_data.export.objects.wikidata_claims import launchlog_vehicle_ref
from space_map_data.export.objects.writer import _payload_launch
from space_map_data.models.object import (
    Launchlog,
    LaunchSite,
    LaunchVehicle,
    ObjectType,
    OrbitalSource,
)
from space_map_data.models.object.satcat import Satcat
from tests.conftest import EntityStub, labelled, make_object


def _craft(number: int, jcat: str, **overrides):
    return make_object(
        id=f"probe-{number}",
        name=f"Craft {number}",
        object_type=ObjectType.spacecraft,
        orbital_source=OrbitalSource.celestrak,
        launchlog_jcat=jcat,
        **overrides,
    )


class TestNotablePayloads:
    """The payloads of a rocket's page, by family."""

    @pytest.fixture
    def payloads(self, session):
        session.add_all(
            [
                Launchlog(jcat="S1", lv_type="Falcon 9 Block 5"),
                Launchlog(jcat="S2", lv_type="Falcon Heavy"),
                Launchlog(jcat="S3", lv_type="Falcon 1"),
                Launchlog(jcat="S4", lv_type="NOTS EV1"),
                _craft(1, "S1", sitelinks_count=5),
                _craft(2, "S2", sitelinks_count=40),
                _craft(3, "S3"),
                _craft(4, "S4"),
                make_object(
                    id="norad_satcat-5",
                    name="FALCON 9 R/B",
                    object_type=ObjectType.debris,
                    orbital_source=OrbitalSource.celestrak,
                    launchlog_jcat="S1",
                ),
            ]
        )
        session.flush()
        return build_payload_pages(session, ObjectNames(EntityStub(), session))

    def test_the_versions_of_a_family_rank_together(self, payloads):
        ranked = [m.object_id for m in payloads.notable["lv-falcon"]]
        assert ranked == ["probe-2", "probe-1"]
        assert payloads.counts["lv-falcon"] == 2

    def test_falcon_1_is_its_own_family(self, payloads):
        assert [m.object_id for m in payloads.notable["lv-falcon-1"]] == ["probe-3"]

    def test_an_unknown_rocket_has_no_page(self, payloads):
        assert set(payloads.counts) == {"lv-falcon", "lv-falcon-1"}


class TestConstellationRockets:
    """The rocket chips of a constellation's page."""

    def test_counts_the_spacecraft_of_the_fleet_by_rocket(self, session):
        session.add_all(
            [
                Launchlog(jcat="S1", lv_type="Falcon 9 Block 5"),
                Launchlog(jcat="S2", lv_type="Falcon Heavy"),
                Launchlog(jcat="S3", lv_type="Ariane 5ECA"),
            ]
        )
        for number, jcat, kind in (
            (1, "S1", ObjectType.spacecraft),
            (2, "S2", ObjectType.spacecraft),
            (3, "S3", ObjectType.spacecraft),
            (4, "S3", ObjectType.debris),
            (5, None, ObjectType.spacecraft),
        ):
            session.add(
                Satcat(
                    NORAD_CAT_ID=number,
                    OBJECT_NAME=f"Craft {number}",
                    constellation_slug="starlink",
                )
            )
            session.add(
                make_object(
                    id=f"norad_satcat-{number}",
                    name=f"Craft {number}",
                    object_type=kind,
                    orbital_source=OrbitalSource.celestrak,
                    parent_id="naif-399",
                    satcat_norad_cat_id=number,
                    launchlog_jcat=jcat,
                )
            )
        session.flush()
        build = build_earth_groups_data(session, ObjectNames(EntityStub(), session))
        assert build.constellation_rocket_counts == {
            "const-starlink": {"lv-falcon": 2, "lv-ariane": 1}
        }


class TestPayloadLaunch:
    def test_a_stage_is_no_payload(self):
        log = Launchlog(jcat="S1", lv_type="Falcon 9 Block 5")
        craft = _craft(1, "S1", launchlog=log)
        assert _payload_launch(craft) is log
        craft.object_type = ObjectType.debris
        assert _payload_launch(craft) is None


class TestLaunchlogVehicleRef:
    """The rocket tile of a craft that has no P375."""

    def test_the_label_of_the_version_on_the_page_of_the_family(self):
        entities = EntityStub({"Q28450215": labelled({"fr": "Falcon 9 bloc 5"})})
        ref = launchlog_vehicle_ref("Falcon 9 Block 5", "fr", entities)
        assert ref is not None
        assert (ref.name, ref.primary_id) == ("Falcon 9 bloc 5", "lv-falcon")

    def test_the_gcat_name_without_a_label(self):
        ref = launchlog_vehicle_ref("Falcon 9 Block 5", "fr", EntityStub())
        assert ref is not None
        assert (ref.name, ref.primary_id) == ("Falcon 9 Block 5", "lv-falcon")

    def test_an_unknown_rocket(self):
        assert launchlog_vehicle_ref("NOTS EV1", "fr", EntityStub()) is None
        assert launchlog_vehicle_ref(None, "fr", EntityStub()) is None


class TestRocketsPage:
    """The roll-up of the whole launch log on the Rockets category."""

    @pytest.fixture
    def page(self, session):
        def launch(tag, lv_type, date, code="OS", state="US", site="KSC"):
            return Launchlog(
                jcat=f"J{tag}",
                launch_tag=tag.split("+")[0],
                lv_type=lv_type,
                launch_date_iso=date,
                launch_code=code,
                lv_state=state,
                launch_site=site,
            )

        session.add_all(
            [
                LaunchSite(code="KSC", ucode="KSC", name="Kennedy"),
                LaunchVehicle(lv_name="Saturn V", leo_capacity_kg=118_000),
                LaunchVehicle(lv_name="Falcon 9 Block 5", leo_capacity_kg=22_800),
                LaunchVehicle(lv_name="Falcon Heavy", leo_capacity_kg=63_800),
                LaunchVehicle(lv_name="Ariane 1", leo_capacity_kg=0.0),
                launch("1967-1", "Saturn V", "1967-11-09"),
                launch("2025-1", "Falcon 9 Block 5", "2025-01-01"),
                launch("2025-1+", "Falcon 9 Block 5", "2025-01-01"),
                launch("2026-1", "Falcon 9 Block 5", "2026-01-01", code="OF"),
                launch("1979-1", "Ariane 1", "1979-12-24", state="F", site="CSG"),
                launch("1958-1", "NOTS EV1", "1958-07-25", code="OF"),
            ]
        )
        session.flush()
        return build_rockets_page(
            session,
            build_launch_vehicle_stats(session),
            build_launch_site_stats(load_gcat_places(session)),
        )

    def test_counts_each_launch_once_with_or_without_a_family(self, page):
        assert page.total.launch_count == 5
        assert (page.total.success_count, page.total.failure_count) == (3, 2)
        assert page.total.failure_histogram == {1958: 1, 2026: 1}

    def test_ranks_the_families_by_launches(self, page):
        assert page.families == {"lv-falcon": 2, "lv-ariane": 1, "lv-saturn": 1}
        assert next(iter(page.families)) == "lv-falcon"
        assert page.active_count == 1

    def test_ranks_countries_and_sites(self, page):
        assert page.countries == {"country-us": 4, "country-fr": 1}
        assert page.sites == {"site-cape-canaveral": 4}

    def test_a_family_shows_its_strongest_version_that_flew(self, page):
        assert page.capacities == [
            ("Saturn V", 118_000),
            ("Falcon 9 Block 5", 22_800),
        ]
