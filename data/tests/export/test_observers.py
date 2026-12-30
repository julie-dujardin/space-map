"""The spacecraft behind the served data, and their links in the credits."""

from collections import Counter

import orjson
import pytest

from space_map_data.constants.manifests import Observer
from space_map_data.constants.manifests.catalogues import MANIFESTS_DIR, load_catalogues
from space_map_data.download.common import PROVIDERS_CLASSES
from space_map_data.export import observers as module
from space_map_data.export.credits import write_credits
from space_map_data.export.groups.registry import GROUP_BY_SLUG
from space_map_data.export.names import ObjectNames
from space_map_data.export.observers import CATALOGUE, DATA, MAP, Observers, Work
from space_map_data.models.object import ObjectType, OrbitalSource
from tests.conftest import EntityStub, make_object
from tests.export.conftest import layers_of

PAGE = "https://example.test/map"


def _craft(object_id: str, name: str, cospar_id: str | None = None):
    return make_object(
        id=object_id,
        name=name,
        object_type=ObjectType.spacecraft,
        orbital_source=OrbitalSource.celestrak,
        cospar_id=cospar_id,
    )


@pytest.fixture
def observers(session):
    """Build `Observers` for some works, with two crafts in the database."""
    session.add_all(
        [make_object(), _craft("probe-1", "Zeta"), _craft("probe-2", "alpha")]
    )
    session.flush()

    def build(*works: Work, discoveries: dict | None = None) -> Observers:
        names = ObjectNames(EntityStub(), session)
        return Observers(names, works, discoveries or {})

    return build


def _map(*observed: Observer, layer: str = "cylindrical", title: str = "Map") -> Work:
    return Work(title, PAGE, MAP, observed, "naif-399", layer)


class TestSources:
    """Every source that names its spacecraft can be shown on a page."""

    def test_providers_have_a_title_and_a_page(self):
        observed = [cls for cls in PROVIDERS_CLASSES if cls.observers]
        assert observed
        for cls in observed:
            assert cls.title, cls.name
            assert cls.page_url.startswith("http"), cls.name

    def test_every_constellation_has_a_page(self):
        sources = [cls.observers for cls in PROVIDERS_CLASSES]
        for path in MANIFESTS_DIR.glob("*.yaml"):
            sources.extend(c.observers for c in load_catalogues(path.stem))
        groups = {o.group for source in sources for o in source if o.group is not None}
        assert groups
        assert groups <= GROUP_BY_SLUG.keys()


class TestOfSource:
    """A credit finds its spacecraft by its body, its layer and its page."""

    def test_links(self, observers):
        found = observers(
            _map(
                Observer(id="probe-1", instrument="ISS"),
                Observer(group="const-goes", partial=True),
            )
        ).of_source(PAGE, "naif-399", "cylindrical")
        assert found[0] == {
            "name": "Zeta",
            "primary_type": "object",
            "primary_id": "probe-1",
            "instrument": "ISS",
        }
        assert (found[1]["primary_type"], found[1]["primary_id"]) == (
            "group",
            "const-goes",
        )
        assert found[1]["partial"] is True

    def test_another_layer_or_body_of_the_same_page(self, observers):
        built = observers(_map(Observer(id="probe-1")))
        assert built.of_source(PAGE, "naif-399", "cylindrical_specular") == []
        assert built.of_source(PAGE, "naif-499", "cylindrical") == []

    def test_a_layer_built_by_code_takes_those_of_its_provider(self, observers):
        built = observers(Work("Clouds", PAGE, DATA, (Observer(id="probe-1"),)))
        (found,) = built.of_source(PAGE, "naif-399", "cylindrical_clouds")
        assert found["primary_id"] == "probe-1"

    def test_an_unknown_craft_stops_the_export(self, observers):
        with pytest.raises(KeyError, match="probe-404"):
            observers(_map(Observer(id="probe-404")))

    def test_an_unknown_constellation_stops_the_export(self, observers):
        with pytest.raises(KeyError, match="const-none"):
            observers(_map(Observer(group="const-none")))


class TestSpacecraft:
    """One entry per craft, with its works and its discoveries."""

    def test_sorted_by_name_with_the_works_of_each(self, observers):
        crafts = observers(
            _map(Observer(id="probe-1"), Observer(id="probe-2", partial=True))
        ).spacecraft()
        assert [c["name"] for c in crafts] == ["alpha", "Zeta"]
        assert crafts[0]["works"] == [
            {
                "title": "Map",
                "url": PAGE,
                "kind": "map",
                "body_id": "naif-399",
                "partial": True,
            }
        ]

    def test_a_page_is_one_work_but_for_its_maps(self, observers):
        craft = (Observer(id="probe-1"),)
        (entry,) = observers(
            _map(*craft),
            _map(*craft, layer="cylindrical_displacement", title="Heights"),
            Work("Release", "https://example.test/dr", DATA, craft),
            Work("A part of it", "https://example.test/dr", CATALOGUE, craft),
            Work("The data of the map", PAGE, DATA, craft),
        ).spacecraft()
        assert [w["title"] for w in entry["works"]] == ["Map", "Heights", "Release"]

    def test_an_instrument_layer_is_a_work_of_its_own(self, observers):
        craft = (Observer(id="probe-1"),)
        gravity = {"kind": "fields", "name": "gravity"}
        (entry,) = observers(
            _map(*craft),
            Work("Map", PAGE, MAP, craft, "naif-399", "cylindrical", gravity),
        ).spacecraft()
        assert [w.get("layer") for w in entry["works"]] == [None, gravity]

    def test_the_star_map_has_no_body(self, observers):
        work = Work(
            "Star map", PAGE, MAP, (Observer(id="probe-1"),), "stars", "cubemap_skybox"
        )
        (entry,) = observers(work).spacecraft()
        assert "body_id" not in entry["works"][0]

    def test_a_craft_with_discoveries_alone(self, observers):
        (entry,) = observers(
            discoveries={"comet": Counter({"probe-1": 3})}
        ).spacecraft()
        assert entry["works"] == []
        assert entry["discoveries"] == [
            {
                "kind": "comet",
                "count": 3,
                "group": {"primary_type": "group", "primary_id": "cat-comets"},
            }
        ]


class TestComets:
    """A comet named after a spacecraft counts as its discovery."""

    def _count(self, session, *comets: str) -> Counter[str]:
        session.add_all(
            [
                _craft("probe-1", "SOHO (Solar Observatory)", "1995-065A"),
                _craft("probe-2", "SWIFT", "2004-047A"),
                _craft("probe-3", "Lost", "UNKNOWN"),
                *(
                    make_object(
                        id=f"spkid-{i}",
                        name=name,
                        object_type=ObjectType.comet,
                        orbital_source=OrbitalSource.celestrak,
                    )
                    for i, name in enumerate(comets)
                ),
            ]
        )
        session.flush()
        return module._comets(session)

    def test_the_name_in_parentheses(self, session):
        found = self._count(
            session, "C/1996 A1 (SOHO)", "C/2003 B2 (SOHO)", "C/2003 B3 (SOHO-Ann)"
        )
        assert found == {"probe-1": 2}

    def test_a_person_with_the_name_of_a_later_craft(self, session):
        assert self._count(session, "C/1892 E1 (Swift)") == {}

    def test_two_crafts_with_the_name_stop_the_export(self, session):
        session.add(_craft("probe-4", "SOHO", "1994-001A"))
        with pytest.raises(ValueError, match="probe-4"):
            self._count(session, "C/1996 A1 (SOHO)")


class TestCredits:
    """`credits.json` carries the links and their names."""

    def test_an_imagery_entry(self, observers, session, tmp_path):
        meta = {"source": PAGE, "organisation": "NASA", "type": "cylindrical"}
        built = observers(_map(Observer(id="probe-1")))
        write_credits(
            session,
            ObjectNames(EntityStub(), session),
            tmp_path,
            layers_of(
                {"naif-399": meta | {"id": "naif-399"}},
                alternates={"naif-399": [meta | {"id": "b", "source": "other"}]},
            ),
            {},
            {},
            None,
            {},
            built,
        )
        payload = orjson.loads((tmp_path / "credits.json").read_bytes())
        (bucket,) = payload["systems"]
        assert bucket["textures"][0]["observers"] == built.of_source(
            PAGE, "naif-399", "cylindrical"
        )
        assert "observers" not in bucket["alternates"][0]
        assert [c["primary_id"] for c in payload["spacecraft"]] == ["probe-1"]

    def test_a_pyramid_from_another_source(self, observers, session, tmp_path):
        other = "https://example.test/sharper"
        craft = (Observer(id="probe-2"),)
        built = observers(
            _map(Observer(id="probe-1")),
            Work("Sharper", other, MAP, craft, "naif-399", "cylindrical"),
        )
        meta = {
            "id": "naif-399",
            "source": PAGE,
            "organisation": "NASA",
            "type": "cylindrical",
            "tiles": {
                "id": "t",
                "tile_size": 512,
                "max_level": 3,
                "version": "1",
                "source": other,
                "organisation": "ESA",
            },
        }
        write_credits(
            session,
            ObjectNames(EntityStub(), session),
            tmp_path,
            layers_of({"naif-399": meta}),
            {},
            {},
            None,
            {},
            built,
        )
        payload = orjson.loads((tmp_path / "credits.json").read_bytes())
        (texture,) = payload["systems"][0]["textures"]
        assert [o["primary_id"] for o in texture["tiles"]["observers"]] == ["probe-2"]
