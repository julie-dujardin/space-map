"""Tests for the link between a spacecraft and the rocket that launched it."""

import pytest

from space_map_data.export.groups.launch_vehicle import build_payload_pages
from space_map_data.export.groups.membership import build_earth_groups_data
from space_map_data.export.names import ObjectNames
from space_map_data.export.objects.wikidata_claims import launchlog_vehicle_ref
from space_map_data.export.objects.writer import _payload_launch
from space_map_data.models.object import Launchlog, ObjectType, OrbitalSource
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
