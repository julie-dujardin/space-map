"""Checks for the census of the extrasolar export: the objects of each kind,
the bytes of their files, and the objects that each source feeds."""

from collections import Counter

import pytest

from space_map_data.export.credit_kind import CATALOGUE, PAPER
from space_map_data.export.extrasolar import build, census, planets
from space_map_data.export.extrasolar.build import (
    CREDITS,
    FAMILIES_FILE,
    GALAXY_FAMILIES_FILE,
    export_extrasolar,
    nebula_credits,
)
from space_map_data.export.extrasolar.planets import read_planets
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.extrasolar.exoplanets.table import GROUPS as PLANET_GROUPS
from space_map_data.extrasolar.exoplanets.table import IAU_NAMES
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import (
    METADATA,
    TABLES,
    WIKIDATA_CATALOGUE_NUMBER,
)
from tests.extrasolar.export_registry import (
    Built,
    Node,
    cluster,
    galaxy,
    group,
    nebula,
    planet,
    star,
    write_registry,
)


def _registry(root, held: bool = False) -> Built:
    """A Gaia and Hipparcos star with a Gaia orbit, a Gaia star named from
    Wikidata, a SIMBAD star that is a point of two stars, the resolved pair
    of the first two, a planet of the first, a galaxy, a star cluster, a
    group of galaxies and a nebula. With `held`, the two stars of the point are held
    stars."""

    def names(_systems, meta):
        meta[1] |= {"name_source": "wikidata"}
        meta[2] |= {"name_source": "simbad"}

    orbit = {"nss_solution_type": "Orbital", "orbit_source": "gaia-dr4"}
    return write_registry(
        root,
        [
            star(10.0, 10.0, hipparcos=True),
            star(10.001, 10.0),
            star(200.0, -40.0, gaia=False, simbad=True),
        ],
        orbits={0: orbit | {"masses_source": "gaia-dr4"}},
        systems=[
            Node((("star", 0, "A"), ("star", 1, "B"))),
            Node(
                (("held" if held else "entry", None, "Aa"), ("entry", None, "Ab")),
                point=2,
            ),
        ],
        # A host in a system has the file of its root.
        planets=[planet(0, 1, system=("node", 0))],
        tamper=names,
        galaxies=[galaxy(266.4, -29.0)],
        clusters=[cluster(56.75, 24.1, 136.0)],
        groups=[group(11.0, 41.0, 760_000.0)],
        nebulae=[nebula(83.8, -5.4, 410.0, axes=(600.0, 400.0))],
    )


def _serial(task, jobs, _label):
    return [task(job) for job in jobs]


class TestSourceKey:
    def test_another_pass_is_its_catalogue(self):
        assert census.source_key("simbad-hip", "simbad_photometry") == "simbad"
        assert census.source_key("reyle-2021", "distance") == "reyle-2021"
        assert census.source_key("cosmicflows-4-groups", "group") == "cosmicflows-4"

    def test_a_group_of_its_own_catalogue(self):
        assert census.source_key("gaia-dr4", "apogee") == "apogee-dr17"
        assert census.source_key("hipparcos-2007", "pastel") == "pastel-2020"
        assert census.source_key("gaia-dr4", "masses") == "gaia-dr4-nss"

    def test_a_planet_orbit_is_its_pass(self):
        assert census.source_key("nasa-exoplanet-archive") == "nasa-exoplanet-archive"

    def test_wikidata_is_left_out(self):
        assert census.source_key("wikidata", "name") is None

    def test_the_galaxy_list_is_papers(self):
        assert census.source_key("galaxy-literature", "distance") == "literature"


class TestCensus:
    @pytest.fixture
    def objects(self, tmp_path) -> dict[str, dict]:
        built = _registry(tmp_path / "reg")
        with Registry(built.root).reader() as registry:
            return census.census(registry, _serial, read_planets(registry)).objects

    def test_each_id_counts_once_by_its_home_table(self, objects):
        # The point of two stars is a star system, not a star.
        counts = {kind: entry["count"] for kind, entry in objects.items()}
        assert counts == {
            "star": 2,
            "star_system": 2,
            "planet": 1,
            "galaxy": 1,
            "star_cluster": 1,
            "galaxy_group": 1,
            "nebula": 1,
        }

    def test_a_galaxy_is_fed_by_the_papers_of_its_list(self, objects):
        assert objects["galaxy"]["sources"] == {"literature": 1}
        assert "literature" not in objects["star"]["sources"]

    def test_star_sources(self, objects):
        assert objects["star"]["sources"] == {
            "gaia-dr4": 2,
            "gaia-dr4-nss": 1,
            "hipparcos-2007": 1,
        }

    def test_most_objects_first(self, objects):
        assert list(objects["star"]["sources"])[:2] == ["gaia-dr4", "gaia-dr4-nss"]

    def test_system_and_planet_sources(self, objects):
        assert objects["star_system"]["sources"] == {"star-systems": 2, "simbad": 1}
        assert objects["planet"]["sources"] == {"nasa-exoplanet-archive": 1}

    def test_a_held_star_is_a_star(self, tmp_path):
        built = _registry(tmp_path / "reg", held=True)
        with Registry(built.root).reader() as registry:
            counted = census.census(registry, _serial, read_planets(registry))
        counts = {kind: entry["count"] for kind, entry in counted.objects.items()}
        assert counts == {
            "star": 3,
            "star_system": 2,
            "planet": 1,
            "galaxy": 1,
            "star_cluster": 1,
            "galaxy_group": 1,
            "nebula": 1,
        }
        assert counted.rows["system", "star"] == 1
        assert counted.objects["star"]["sources"]["star-systems"] == 1


class TestServedCensus:
    def test_metadata_json_has_the_census_and_its_bytes(self, tmp_path):
        built = _registry(tmp_path / "reg")
        out = tmp_path / "space-map-extrasolar"
        report = export_extrasolar(built.root, out, workers=1)
        root = out / "v1" / "x"
        objects = ExportReader(root).metadata["objects"]
        assert {kind: entry["count"] for kind, entry in objects.items()} == {
            "star": 2,
            "star_system": 2,
            "planet": 1,
            "galaxy": 1,
            "star_cluster": 1,
            "galaxy_group": 1,
            "nebula": 1,
        }
        assert objects["star"]["sources"]["gaia-dr4"] == 2
        files = [
            path
            for path in root.rglob("*")
            if path.is_file()
            and path.name not in ("metadata.json", FAMILIES_FILE, GALAXY_FAMILIES_FILE)
            and "skycultures" not in path.parts
        ]
        total = sum(path.stat().st_size for path in files)
        sizes = [entry["size_bytes"] for entry in objects.values()]
        assert sum(sizes) == pytest.approx(total, abs=2)
        assert all(size > 0 for size in sizes)

        def tree(name):
            return sum(
                p.stat().st_size for p in (root / name).rglob("*") if p.is_file()
            )

        # The pair and the point: two System rows, two of eight live IDs, the index.
        assert objects["star_system"]["size_bytes"] == pytest.approx(
            tree("system") + tree("metadata") * 2 / 8 + tree("systems"), abs=1
        )
        # The galaxy: one Redshift row, one of eight live IDs, the galaxy tree.
        assert objects["galaxy"]["size_bytes"] == pytest.approx(
            tree("redshift") + tree("metadata") / 8 + tree("gx"), abs=1
        )

        # The cluster: one Population row, one of eight live IDs, its rows of
        # `mw` and of its name tree. The `mw` directory also holds the nebula
        # tree.
        def share(rows):
            return rows["rendered: star_cluster"] / (
                rows["rendered: star"] + rows["rendered: star_cluster"]
            )

        stars = (tree("mw/node") + tree("mw/id")) * share(report["render"])
        names = tree("mw/label") * share(report["label_trees"]["mw/label"]["rows"])
        assert objects["star_cluster"]["size_bytes"] == pytest.approx(
            tree("population") + tree("metadata") / 8 + stars + names, abs=2
        )
        # The nebula: one Extended row, one of eight live IDs, the nebula tree.
        assert objects["nebula"]["size_bytes"] == pytest.approx(
            tree("extended") + tree("metadata") / 8 + tree("mw/nebula"), abs=1
        )
        assert objects["galaxy_group"]["size_bytes"] == pytest.approx(
            tree("galaxy-group") + tree("metadata") / 8, abs=1
        )


_COUNTED = {
    "star": {"sources": {"gaia-dr4": 2, "hunt-reffert-2024": 1}},
    "galaxy": {"sources": {"lvdb": 1, "sdss-dr17": 1}},
    "star_cluster": {"sources": {"hunt-reffert-2024": 1, "lvdb": 1}},
}


class TestCreditKinds:
    """`objects` of a credit: the kinds of object that its catalogue feeds."""

    def test_the_kinds_that_count_a_source_in_census_order(self):
        assert census.kinds(_COUNTED, ["lvdb"]) == ["galaxy", "star_cluster"]
        assert census.kinds(_COUNTED, ["gaia-dr4", "hunt-reffert-2024"]) == [
            "star",
            "star_cluster",
        ]

    def test_a_source_that_feeds_nothing_has_no_kind(self):
        assert census.kinds(_COUNTED, ["tempel-2017"]) == []

    def test_every_credit_names_its_sources_or_its_kinds(self):
        for credit in (*CREDITS, *planets.CREDITS, *nebula_credits()):
            assert ("sources" in credit) != ("objects" in credit), credit["name"]

    def test_the_credits_cover_the_sources_that_a_table_can_name(self):
        """A source with no credit would be listed nowhere, and a credit of a
        source that no table names would serve nothing."""
        named = {
            census.source_key(source, group.name)
            for table in (METADATA, *TABLES)
            for group in table.groups
            for source in set(group.sources) - {d.place for d in group.demoted}
        } | {source for group in PLANET_GROUPS for source in group.sources}
        # Wikidata's credit serves every kind.
        named = (named | {IAU_NAMES}) - {None, WIKIDATA_CATALOGUE_NUMBER}
        credited = {
            source
            for credit in (*CREDITS, *planets.CREDITS, *nebula_credits())
            for source in credit.get("sources", ())
        }
        assert credited == named

    def test_metadata_json_lists_the_kinds_of_each_credit(self, tmp_path):
        built = _registry(tmp_path / "reg")
        out = tmp_path / "space-map-extrasolar"
        export_extrasolar(built.root, out, workers=1)
        credits = ExportReader(out / "v1" / "x").metadata["credits"]
        assert not any("sources" in credit for credit in credits)
        served = {credit["name"]: credit["objects"] for credit in credits}
        assert len(served) == len(credits)
        assert served["Gaia Data Release 4"] == ["star"]
        assert served["SIMBAD astronomical database"] == ["star_system"]
        assert served["Published papers"] == ["galaxy"]
        assert served["Wikidata"] == [
            "star",
            "star_system",
            "galaxy",
            "star_cluster",
            "galaxy_group",
        ]
        assert served["2M++ density and peculiar velocity fields"] == [
            "galaxy",
            "galaxy_group",
        ]
        # No row of the registry is from the DESI catalogue.
        assert served["DESI Data Release 1 redshift catalogue"] == []
        assert served[planets.CREDITS[0]["name"]] == ["planet"]
        # SNRcat only links a remnant to its pulsar: no group of Extended
        # names it.
        (snrcat,) = (c for c in credits if c.get("key") == "snrcat")
        assert snrcat["objects"] == ["nebula"]


class TestServedCreditKind:
    """`kind` of a credit in `metadata.json`: what the credit is."""

    def test_metadata_json_says_what_each_credit_is(self, tmp_path):
        built = _registry(tmp_path / "reg")
        out = tmp_path / "space-map-extrasolar"
        export_extrasolar(built.root, out, workers=1)
        credits = ExportReader(out / "v1" / "x").metadata["credits"]
        kinds = {credit["name"]: credit["kind"] for credit in credits}
        assert kinds["Gaia Data Release 4"] == CATALOGUE
        assert kinds["Published papers"] == PAPER
        assert kinds[planets.CREDITS[0]["name"]] == CATALOGUE

    def test_the_export_refuses_a_credit_that_does_not_say(self, tmp_path, monkeypatch):
        built = _registry(tmp_path / "reg")
        unsaid = {"name": "Unsaid", "organisation": "o", "source": "s", "objects": []}
        monkeypatch.setattr(build, "CREDITS", (*build.CREDITS, unsaid))
        with pytest.raises(ValueError, match="Unsaid"):
            export_extrasolar(built.root, tmp_path / "out", workers=1)


class TestSharedBytes:
    def test_the_x_ray_binary_tiles_go_to_the_kinds_by_their_rows(self):
        """A binary that is a point is a star; one of its own is a root."""
        counted = census.Census(
            {
                "star": {"count": 3, "sources": {}},
                "star_system": {"count": 1, "sources": {}},
            },
            Counter({("x-ray-binary", "star"): 3, ("x-ray-binary", "star_system"): 1}),
        )
        sized = census.with_bytes(counted, {"x-ray-binary": 400}, {}, 0, 0)
        assert sized["star"]["size_bytes"] == 300
        assert sized["star_system"]["size_bytes"] == 100
