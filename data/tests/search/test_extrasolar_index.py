"""Tests for the search documents of planets, their host stars and galaxies."""

import gzip
import json

import pytest

from space_map_data.constants.categories import (
    PLANETARY_SYSTEMS_SLUG,
    PLANETS_SLUG,
    STAR_SYSTEMS_SLUG,
    STARS_SLUG,
)
from space_map_data.export.extrasolar import build, planets
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups.star_lineup import drawable_star_radii
from space_map_data.extrasolar.systems import drawn
from space_map_data.search.indices import extrasolar, objects
from space_map_data.search.indices.catalog import CATALOG_INDEX
from space_map_data.search.indices.extrasolar import (
    _add_class_facts,
    _add_place_facts,
    _mark_drawable,
    build_extrasolar_documents,
    designations,
    host_document,
    planet_document,
)
from tests.extrasolar.export_registry import (
    Node,
    cluster,
    galaxy,
    group,
    nebula,
    planet,
    write_registry,
)
from tests.extrasolar.test_export_planets import PLANETS, STARS
from tests.extrasolar.test_export_systems import (
    ALPHA_CEN,
    KEPLER,
    KEPLER_16,
    KEPLER_PAIR,
    KEPLER_STAR,
    PAIR,
    SYSTEMS,
    _stars,
)


@pytest.fixture
def exported(tmp_path):
    built = write_registry(tmp_path / "reg", STARS, planets=PLANETS)
    export_extrasolar(
        built.root, tmp_path / "out", workers=1, cultures_dir=tmp_path / "none"
    )
    return built, tmp_path / "out"


class TestExtrasolarDocuments:
    """`build_extrasolar_documents` reads the planet files of the export."""

    def test_every_host_and_planet(self, exported):
        built, out = exported
        docs = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        hosts = [f"x-{id_}" for id_ in built.ids[:5]]
        planet_keys = [f"x-{built.ids[p['_host']]}-b-{p['number']}" for p in PLANETS]
        assert sorted(docs) == sorted(hosts + planet_keys)
        assert f"x-{built.ids[5]}" not in docs

    def test_a_host_document(self, exported):
        built, out = exported
        docs = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        host = docs[f"x-{built.ids[0]}"]
        assert host["kind"] == "object"
        assert host["name"] == "Host A"
        assert host["object"]["id"] == f"x-{built.ids[0]}"
        assert host["object"]["type"] == "star"
        assert host["object"]["extrasolar"] is True
        assert host["planet_count"] == 2
        assert host["object"]["designations"] == [
            "HD 1",
            f"Gaia DR3 {built.ids[0] * 7}",
        ]

    def test_only_a_star_with_a_size_and_a_colour_is_drawable(self, exported):
        _, out = exported
        docs = list(build_extrasolar_documents(out))
        reader = ExportReader(out / "v1" / "x")
        hosts = [doc for doc in docs if doc["kind"] == "object"]
        ids = [int(doc["id"].removeprefix("x-")) for doc in hosts]
        radii = drawable_star_radii(reader, ids)
        assert radii
        assert {
            int(doc["id"].removeprefix("x-")): doc["diameter_km"] / 2
            for doc in hosts
            if doc["object"].get("drawable")
        } == radii

    def test_no_extrasolar_export_only_leaves_the_stars_undrawable(self, tmp_path):
        host = {"id": "x-1", "kind": "object", "object": {"id": "x-1"}}
        stars = [host]
        _mark_drawable(stars, tmp_path)
        assert stars == [{"id": "x-1", "kind": "object", "object": {"id": "x-1"}}]

    def test_a_planet_document(self, exported):
        built, out = exported
        docs = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        lucky = docs[f"x-{built.ids[0]}-b-2"]
        assert lucky["kind"] == "planet"
        assert lucky["name"] == "Lucky"
        assert lucky["planet"] == {
            "host_id": f"x-{built.ids[0]}",
            "number": 2,
            "system_id": f"x-{built.ids[0]}",
            "host_name": "Host A",
            "designation": "Planet 0 2",
            "class": "planet",
            "status": "confirmed",
            "aliases": ["Planet 0 2"],
            "discovery_year": 2000,
            "discovery_method": "Imaging",
        }
        companion = docs[f"x-{built.ids[4]}-b-1"]["planet"]
        assert companion["host_id"] == f"x-{built.ids[4]}"
        assert companion["system_id"] == f"x-{built.ids[0]}"
        assert companion["host_name"] == "Host A B"

    def test_a_file_of_another_export_stops_the_build(self, exported):
        built, out = exported
        path = out / "v1" / "x" / planets.system_path(built.ids[0])
        content = json.loads(gzip.decompress(path.read_bytes()))
        content["token"] = "f" * 16
        path.write_bytes(gzip.compress(json.dumps(content).encode()))
        with pytest.raises(ValueError, match="token"):
            list(build_extrasolar_documents(out))

    def test_no_export(self, tmp_path):
        assert list(build_extrasolar_documents(tmp_path)) == []

    def test_the_catalog_takes_them(self, exported, tmp_path):
        _, out = exported
        docs = list(CATALOG_INDEX.build_documents(tmp_path / "no-export", out))
        assert {doc["kind"] for doc in docs} == {"object", "planet"}
        keys = [doc["id"] for doc in docs]
        assert len(keys) == len(set(keys))

    def test_keys_are_meili_keys(self, exported):
        _, out = exported
        for doc in build_extrasolar_documents(out):
            assert all(c.isalnum() or c in "-_" for c in doc["id"]), doc["id"]


class TestGroupsAndSizes:
    """Search files a star and a planet by the pages they are on."""

    @pytest.fixture
    def docs(self, tmp_path):
        tagged = [
            planet(0, 1, period=3.0, radius=1.2, mass_kind="minimum"),
            planet(0, 2, period=3.0, radius=1.2, **{"class": "brown dwarf"}),
            planet(0, 3, mass=None, radius=0.25, estimated=["radius"]),
            planet(1, 1, period=3.0, radius=1.2, **{"class": "brown dwarf"}),
        ]
        built = write_registry(tmp_path / "reg", STARS, planets=tagged)
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        host = built.ids[0]
        found = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        return {
            "companion_host": found[f"x-{built.ids[1]}"],
        } | {
            name: found[f"x-{host}{suffix}"]
            for name, suffix in (
                ("host", ""),
                ("hot", "-b-1"),
                ("dwarf", "-b-2"),
                ("estimated", "-b-3"),
            )
        }

    def test_a_star_has_its_size(self, docs):
        assert STARS_SLUG in docs["host"]["classes"]
        # HOST: 1.1 R☉.
        assert docs["host"]["diameter_km"] == pytest.approx(2 * 765_000)

    def test_a_host_of_a_planet_is_a_planetary_system(self, docs):
        assert PLANETARY_SYSTEMS_SLUG in docs["host"]["classes"]
        # Its brown dwarf does not count.
        assert docs["host"]["planet_count"] == 2

    def test_a_host_of_a_companion_alone_is_not(self, docs):
        assert PLANETARY_SYSTEMS_SLUG not in docs["companion_host"]["classes"]
        assert "planet_count" not in docs["companion_host"]

    def test_a_planet_has_every_family_above_its_own(self, docs):
        classes = docs["hot"]["classes"]
        assert PLANETS_SLUG in classes
        assert {"planet-hot-jupiter", "planet-gas-giant"} <= set(classes)
        assert "planet-giant-planet" in classes

    def test_an_estimated_family_counts(self, docs):
        assert "planet-mini-neptune" in docs["estimated"]["classes"]

    def test_only_a_measured_radius_is_a_size(self, docs):
        assert docs["hot"]["diameter_km"] > 0
        assert "diameter_km" not in docs["estimated"]

    def test_a_companion_is_filed_with_the_brown_dwarfs(self, docs):
        classes = docs["dwarf"]["classes"]
        assert {STARS_SLUG, "star-brown-dwarf", "star-dwarf"} == set(classes)
        assert PLANETS_SLUG not in classes


class TestHostWithAnEntry:
    """A host with an entry keeps main's star document, with or without a
    description."""

    def _write(self, tmp_path, star: str, english: dict) -> None:
        bundles = {
            "__global__": {
                star: {
                    "id": star,
                    "type": "star",
                    "name": "Alpha",
                    "sitelinks_count": 40,
                    "cross_refs": {"wikidata_qid": "Q1"},
                },
            },
            "en": {star: english},
            "ru": {star: {"name": "Альфа"}},
        }
        for tier, entries in bundles.items():
            directory = tmp_path / "export" / "v1" / "objects" / tier
            directory.mkdir(parents=True)
            (directory / "0.json.gz").write_bytes(
                gzip.compress(json.dumps(entries).encode())
            )

    def test_without_a_description(self, exported, tmp_path, monkeypatch):
        monkeypatch.setattr(objects, "LANGUAGES", ("en", "ru"))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        built, out = exported
        star = f"x-{built.ids[0]}"
        self._write(tmp_path, star, {"aliases": ["HD 1"], "description": "a star"})

        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        alpha = [doc for doc in docs if doc["id"] == star]
        assert len(alpha) == 1
        assert alpha[0]["name"] == "Alpha"
        assert alpha[0]["name_ru"] == "Альфа"
        assert alpha[0]["sitelinks_count"] == 40
        assert alpha[0]["planet_count"] == 2

    def test_the_planet_facts_go_on_the_star_document(
        self, exported, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(objects, "LANGUAGES", ("en", "ru"))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        built, out = exported
        star = f"x-{built.ids[0]}"
        english = {
            "aliases": ["HD 1"],
            "description": "a star",
            "wikipedia": {"extract": "Alpha is a star."},
        }
        self._write(tmp_path, star, english)

        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        keys = [doc["id"] for doc in docs]
        assert len(keys) == len(set(keys))
        by_key = dict(zip(keys, docs))
        alpha = by_key[star]
        assert alpha["name"] == "Alpha"
        assert alpha["name_ru"] == "Альфа"
        assert alpha["description_en"] == "a star"
        assert alpha["sitelinks_count"] == 40
        assert alpha["object"] == {
            "id": star,
            "type": "star",
            "extrasolar": True,
            "drawable": True,
            "designations": ["HD 1", f"Gaia DR3 {built.ids[0] * 7}"],
            "aliases_en": ["HD 1"],
        }
        # A host with no entry keeps its own document.
        lit = by_key[f"x-{built.ids[1]}"]
        assert lit["name"] == "Lit B"
        assert lit["object"]["extrasolar"] is True
        assert lit["planet_count"] == 1
        assert "sitelinks_count" not in lit


class TestPlanetWithAnEntry:
    """A planet with an entry keeps its planet document, with the entry's
    names on it."""

    def test_the_entry_goes_on_the_planet_document(
        self, exported, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(objects, "LANGUAGES", ("en", "ru"))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        built, out = exported
        lucky = f"x-{built.ids[0]}-b-2"
        # The extrasolar export does not serve this one.
        gone = f"x-{built.ids[0]}-b-9"
        bundles = {
            "__global__": {
                key: {"id": key, "type": "exoplanet", "name": "Lucky"}
                | ({"sitelinks_count": 30} if key == lucky else {})
                for key in (lucky, gone)
            },
            "en": {
                key: {
                    "aliases": ["Planet Lucky"],
                    "description": "a planet",
                    "wikipedia": {"extract": "Lucky is a planet."},
                }
                for key in (lucky, gone)
            },
            "ru": {lucky: {"name": "Счастливая"}},
        }
        for tier, entries in bundles.items():
            directory = tmp_path / "export" / "v1" / "objects" / tier
            directory.mkdir(parents=True)
            (directory / "0.json.gz").write_bytes(
                gzip.compress(json.dumps(entries).encode())
            )

        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        keys = [doc["id"] for doc in docs]
        assert len(keys) == len(set(keys))
        assert gone not in keys
        doc = dict(zip(keys, docs))[lucky]
        assert doc["kind"] == "planet"
        # The names come from the system file, which has them for every planet.
        assert doc["name"] == "Lucky"
        assert "name_ru" not in doc
        assert doc["description_en"] == "a planet"
        assert doc["sitelinks_count"] == 30
        assert doc["planet"]["aliases_en"] == ["Planet Lucky"]
        assert doc["planet"]["designation"] == "Planet 0 2"


class TestSystems:
    """The systems index of the export: Kepler-16, a point that hosts a
    planet and holds A and B, and the pair of SYSTEMS with an orbit."""

    @pytest.fixture
    def kepler(self, tmp_path):
        planets = [planet(KEPLER_STAR, 1, binary_type="P-type")]
        orbit = drawn.scene(KEPLER_PAIR | {"ra": 120.0, "dec": -30.0}, 10.0)
        pair = Node(SYSTEMS[PAIR].members, orbit=orbit, name="The Pair")
        systems = [*SYSTEMS[:PAIR], pair, KEPLER_16]
        built = write_registry(
            tmp_path / "reg", _stars(), systems=systems, planets=planets
        )
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        return built, out

    def _entries(self, tmp_path, entries: dict[str, dict]) -> None:
        """Main's object entries: `entries` maps a key to its English entry."""
        bundles = {
            "__global__": {
                key: {"id": key, "type": "binary_star", "name": "Entry"}
                for key in entries
            },
            "en": entries,
        }
        for tier, rows in bundles.items():
            directory = tmp_path / "export" / "v1" / "objects" / tier
            directory.mkdir(parents=True)
            (directory / "0.json.gz").write_bytes(
                gzip.compress(json.dumps(rows).encode())
            )

    def test_the_index_makes_no_document(self, kepler):
        """With no entries, only the host has a document, with the system's
        facts on it."""
        built, out = kepler
        docs = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        point = f"x-{built.nodes[KEPLER]}"
        assert docs[point]["name"] == "Kepler-16"
        assert docs[point]["object"] == {
            "id": point,
            "type": "binary_star",
            "extrasolar": True,
            "designations": [f"Gaia DR3 {built.ids[KEPLER_STAR] * 7}"],
        }
        # A node has no family and no size: its stars do.
        assert docs[point]["classes"] == [
            "binary_star",
            STAR_SYSTEMS_SLUG,
            PLANETARY_SYSTEMS_SLUG,
        ]
        assert docs[point]["star_count"] == 2
        assert docs[point]["planet_count"] == 1
        assert "diameter_km" not in docs[point]
        assert f"x-{built.held[KEPLER, 'A']}" not in docs
        assert f"x-{built.held[KEPLER, 'B']}" not in docs
        assert f"x-{built.nodes[PAIR]}" not in docs
        assert f"x-{built.nodes[ALPHA_CEN]}" not in docs

    def test_an_entry_with_no_extract_is_left_out(self, kepler, tmp_path, monkeypatch):
        monkeypatch.setattr(objects, "LANGUAGES", ("en",))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        built, out = kepler
        key = f"x-{built.nodes[PAIR]}"
        self._entries(tmp_path, {key: {"aliases": ["The Pair"]}})
        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        assert key not in {doc["id"] for doc in docs}

    def test_an_entry_with_an_extract_takes_the_facts(
        self, kepler, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(objects, "LANGUAGES", ("en",))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        built, out = kepler
        pair = f"x-{built.nodes[PAIR]}"
        held = f"x-{built.held[KEPLER, 'A']}"
        extract = {"wikipedia": {"extract": "A pair of stars."}}
        self._entries(tmp_path, {pair: extract, held: extract})
        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        keys = [doc["id"] for doc in docs]
        assert len(keys) == len(set(keys))
        by_key = dict(zip(keys, docs))
        assert by_key[pair]["star_count"] == 2
        assert by_key[pair]["object"]["extrasolar"] is True
        assert by_key[pair]["object"]["type"] == "binary_star"
        point = f"x-{built.nodes[KEPLER]}"
        assert by_key[held]["object"]["system_id"] == point
        assert by_key[held]["object"]["system_name"] == "Kepler-16"
        assert f"x-{built.held[KEPLER, 'B']}" not in by_key

    def test_an_export_with_no_systems_index(self, exported):
        _, out = exported
        path = out / "v1" / "x" / "metadata.json"
        metadata = json.loads(path.read_text())
        del metadata["systems"]
        path.write_text(json.dumps(metadata))
        docs = list(build_extrasolar_documents(out))
        assert {doc["kind"] for doc in docs} == {"object", "planet"}


class TestGalaxy:
    """A galaxy is indexed as a star is: when its entry has an extract."""

    @pytest.fixture
    def milky_way(self, tmp_path):
        built = write_registry(
            tmp_path / "reg",
            STARS,
            planets=PLANETS,
            galaxies=[galaxy(266.4, -29.0, name="Milky Way", qid="Q321")],
        )
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        return f"x-{built.galaxies[0]}", out

    def _entry(self, tmp_path, key: str, english: dict) -> None:
        bundles = {
            "__global__": {
                key: {"id": key, "type": "galaxy", "name": "Milky Way"},
            },
            "en": {key: english},
        }
        for tier, rows in bundles.items():
            directory = tmp_path / "export" / "v1" / "objects" / tier
            directory.mkdir(parents=True)
            (directory / "0.json.gz").write_bytes(
                gzip.compress(json.dumps(rows).encode())
            )

    def test_the_export_makes_no_document(self, milky_way):
        key, out = milky_way
        assert key not in {doc["id"] for doc in build_extrasolar_documents(out)}

    def test_an_entry_with_no_extract_is_left_out(
        self, milky_way, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(objects, "LANGUAGES", ("en",))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        key, out = milky_way
        self._entry(tmp_path, key, {"description": "a galaxy"})
        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        assert key not in {doc["id"] for doc in docs}

    def test_an_entry_with_an_extract_is_a_document_on_its_family_pages(
        self, milky_way, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(objects, "LANGUAGES", ("en",))
        monkeypatch.setattr(objects, "read_manual_aliases", dict)
        key, out = milky_way
        extract = {"wikipedia": {"extract": "The Milky Way is the galaxy…"}}
        self._entry(tmp_path, key, extract)
        docs = list(CATALOG_INDEX.build_documents(tmp_path / "export", out))
        (doc,) = (doc for doc in docs if doc["id"] == key)
        assert (doc["kind"], doc["name"]) == ("object", "Milky Way")
        assert doc["object"] == {"id": key, "type": "galaxy"}
        # Its type SBbc makes it a barred spiral. No star page, no size.
        assert doc["classes"][0] == "galaxy"
        assert set(doc["classes"][1:]) == {
            "cat-galaxies",
            "galaxy-spiral",
            "galaxy-barred-spiral",
        }
        assert "diameter_km" not in doc

    def test_a_star_cluster_and_a_group_are_on_no_star_page(self, tmp_path):
        docs = [
            {"id": "x-1", "object": {"type": "star_cluster"}},
            {"id": "x-2", "object": {"type": "galaxy_group"}},
        ]
        _add_class_facts(docs, {}, tmp_path)
        assert [doc["classes"] for doc in docs] == [["star_cluster"], ["galaxy_group"]]

    def test_a_galaxy_with_no_served_row_is_on_the_galaxies_page(self, tmp_path):
        docs = [{"id": "x-1", "object": {"type": "galaxy"}}]
        _add_class_facts(docs, {}, tmp_path)
        assert docs[0]["classes"] == ["galaxy", "cat-galaxies"]

    def test_a_nebula_is_on_the_pages_of_its_families(self, tmp_path):
        bipolar = nebula(10.0, 5.0, 100.0, class_="planetary nebula")
        built = write_registry(
            tmp_path / "reg", STARS, nebulae=[bipolar | {"morphology": "B"}]
        )
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        docs = [{"id": f"x-{built.nebulae[0]}", "object": {"type": "nebula"}}]
        _add_class_facts(docs, {}, out)
        assert set(docs[0]["classes"]) == {
            "nebula",
            "cat-nebulae",
            "nebula-planetary",
            "nebula-bipolar",
        }


class TestPlace:
    """Where an object is: its constellation, its distance and, for a cluster
    or a group, its class."""

    @pytest.fixture
    def placed(self, tmp_path, monkeypatch):
        built = write_registry(
            tmp_path / "reg",
            STARS,
            planets=PLANETS,
            galaxies=[galaxy(266.4, -29.0, name="Milky Way", qid="Q321")],
            clusters=[
                cluster(56.7, 24.1, 135.0, class_="open cluster"),
                cluster(201.7, -47.5, 5400.0),
            ],
            groups=[group(187.7, 12.4, 16.5e6)],
        )
        monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        return built, out

    @staticmethod
    def _docs(ids: list[int], type_: str) -> list[dict]:
        return [{"id": f"x-{id_}", "object": {"type": type_}} for id_ in ids]

    def test_a_star_and_its_planets(self, placed):
        built, out = placed
        found = {doc["id"]: doc for doc in build_extrasolar_documents(out)}
        host = found[f"x-{built.ids[0]}"]
        # STARS[0]: (100°, +20°) at a parallax of 50 mas.
        assert host["constellation"] == "Gem"
        assert host["distance_ly"] == pytest.approx(65.2, rel=0.01)
        planet = found[f"x-{built.ids[0]}-b-1"]
        assert planet["constellation"] == "Gem"
        assert planet["distance_ly"] == host["distance_ly"]

    def test_a_cluster_and_a_group_have_their_adopted_distance(self, placed):
        built, out = placed
        docs = self._docs(built.clusters, "star_cluster")
        docs += self._docs(built.groups, "galaxy_group")
        _add_place_facts(docs, {}, out)
        assert [doc["constellation"] for doc in docs] == ["Tau", "Cen", "Vir"]
        assert docs[0]["distance_ly"] == pytest.approx(440.3, rel=0.001)
        assert docs[2]["distance_ly"] == pytest.approx(53.8e6, rel=0.001)

    def test_the_galaxy_of_the_sun_is_in_no_constellation(self, placed):
        built, out = placed
        docs = self._docs(built.galaxies, "galaxy")
        _add_place_facts(docs, {}, out)
        assert "constellation" not in docs[0]
        assert "distance_ly" in docs[0]

    def test_a_cluster_and_a_group_have_the_class_of_their_row(self, placed):
        built, out = placed
        docs = self._docs(built.clusters, "star_cluster")
        docs += self._docs(built.groups, "galaxy_group")
        _add_class_facts(docs, {}, out)
        assert [doc["classes"] for doc in docs] == [
            ["star_cluster", "class-open-cluster"],
            # A cluster of no known kind.
            ["star_cluster"],
            ["galaxy_group", "class-galaxy-group"],
        ]

    def test_no_export_leaves_the_documents_as_they_are(self, tmp_path):
        docs = self._docs([1], "star")
        _add_place_facts(docs, {}, tmp_path)
        assert docs == self._docs([1], "star")


class FakeReader:
    """An export of a neutron star (1) and an X-ray binary system (2) with
    compact families only."""

    def __init__(self, root):
        self.metadata = {
            "families": [{"slug": "classification"}],
            "compact_families": [{"slug": "compact-object"}, {"slug": "x-ray-binary"}],
            "galaxy_families": [],
            "nebula_families": [],
        }

    @staticmethod
    def rows(slug, ids, columns):
        if slug == "system":
            return {2: {"stars": 2}}
        empty = dict.fromkeys(columns, 0)
        return {id_: empty | {"compact_families": 0b10} for id_ in ids}


def test_a_compact_object_and_its_system_are_on_their_family_pages(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(extrasolar, "ExportReader", FakeReader)
    root = tmp_path / "v1" / "x"
    root.mkdir(parents=True)
    (root / "metadata.json").write_text("{}")
    docs: list[dict] = [
        {"id": "x-1", "object": {"type": "neutron_star"}},
        {"id": "x-2", "object": {"type": "binary_star"}},
    ]
    _add_class_facts(docs, {}, tmp_path)
    compact = ["star-x-ray-binary", "star-compact-object"]
    assert docs[0]["classes"][0] == "neutron_star"
    assert set(docs[0]["classes"][1:]) == set(compact)
    assert docs[1]["classes"][:2] == ["binary_star", STAR_SYSTEMS_SLUG]
    assert set(docs[1]["classes"][2:]) == set(compact)


def test_an_export_without_nebula_families_says_to_rerun_it(tmp_path, monkeypatch):
    class OldReader(FakeReader):
        def __init__(self, root):
            super().__init__(root)
            del self.metadata["nebula_families"]

    monkeypatch.setattr(extrasolar, "ExportReader", OldReader)
    root = tmp_path / "v1" / "x"
    root.mkdir(parents=True)
    (root / "metadata.json").write_text("{}")
    docs: list[dict] = [
        {"id": "x-1", "object": {"type": "neutron_star"}},
        {"id": "x-2", "object": {"type": "binary_star"}},
        {"id": "x-3", "object": {"type": "nebula"}},
    ]
    with pytest.raises(FileNotFoundError, match="no nebula_families.*only extrasolar"):
        _add_class_facts(docs, {}, tmp_path)


class TestDesignations:
    def test_names_and_numbers(self):
        host = {
            "catalogue_name": "sig Per",
            "cross_ids": [
                {"catalogue": "gaia", "release": "dr4", "catalogue_id": "43"},
                {"catalogue": "gaia", "release": "dr3", "catalogue_id": "42"},
                {"catalogue": "hip", "release": "2007", "catalogue_id": "7"},
                {"catalogue": "hd", "release": "1949", "catalogue_id": "9"},
                {"catalogue": "iau", "release": "wgsn", "catalogue_id": "Name"},
                {
                    "catalogue": "nasa-exoplanet-archive",
                    "release": "pscomppars",
                    "catalogue_id": "2.58355",
                },
                {
                    "catalogue": "exoplanet-eu",
                    "release": "catalog",
                    "catalogue_id": "sig Per",
                },
            ],
        }
        assert designations(host) == [
            "sig Per",
            "Gaia DR4 43",
            "Gaia DR3 42",
            "HIP 7",
            "HD 9",
            "Name",
        ]


class TestNames:
    """The names of the pages, from the `names` of the system file."""

    @staticmethod
    def _host() -> dict:
        return {
            "id": 7,
            "class": "star",
            "planets": [1],
            "name": "alf Cen",
            "names": {"ja": "ケンタウルス座α星"},
            "catalogue_name": None,
            "cross_ids": [],
        }

    def test_a_host_has_the_names_of_its_page(self):
        doc = host_document(self._host())
        assert doc["name"] == "alf Cen"
        assert doc["name_ja"] == "ケンタウルス座α星"

    def test_a_planet_has_the_names_of_its_page_and_of_its_host(self):
        planet = {
            "host": 7,
            "number": 1,
            "name": "alf Cen b",
            "names": {"ja": "ケンタウルス座α星 b"},
            "designation": "alf Cen b",
            "class": "planet",
            "status": "confirmed",
            "aliases": [],
            "values": {},
            "families": [],
            "families_estimated": [],
        }
        doc = planet_document(planet, 7, self._host())
        assert doc["name"] == "alf Cen b"
        assert doc["name_ja"] == "ケンタウルス座α星 b"
        assert "name_fr" not in doc
        assert doc["planet"]["host_name"] == "alf Cen"
        assert doc["planet"]["host_name_ja"] == "ケンタウルス座α星"
