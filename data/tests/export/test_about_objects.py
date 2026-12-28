"""Checks for the objects table of `/about/data`: the kinds, the split of each
file's bytes, the text counts and the sources, with the served extrasolar
census."""

import gzip
import struct

import orjson
import pytest

from space_map_data.constants.providers import ID_TYPES
from space_map_data.export.about_objects import (
    catalogue_kind,
    entry_sources,
    has_own_text,
    kind_of,
    object_rows,
    position_file_bytes,
)
from space_map_data.export.objects.writer import write_object_bundles
from space_map_data.export.position.elements.writer import write_elements
from space_map_data.export.position.format import (
    ID_TYPE_ORDINAL,
    OBJECT_TYPE_ORDINAL,
    align8,
    pack_body_header,
    pack_chebyshev_header,
    pack_elements_header,
    pack_probes_header,
)
from space_map_data.extrasolar import ids
from space_map_data.models.object import ObjectType, OrbitalSource
from tests.conftest import make_object


def _gzip(path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(data))


def _satcat_elements(types: list[ObjectType]) -> bytes:
    """The header, id and type columns of an elements file of NORAD rows."""
    n = len(types)
    return (
        pack_elements_header(n, id_type_ordinal=ID_TYPE_ORDINAL[ID_TYPES.NORAD_SATCAT])
        + bytes(align8(4 * n))
        + bytes(OBJECT_TYPE_ORDINAL[t] for t in types)
    )


def _chebyshev(bodies: list[tuple[ObjectType, int]]) -> bytes:
    """A chebyshev file of NAIF bodies, given as (type, segment count), with
    two coefficients per axis."""
    buf = pack_chebyshev_header(0.0, 1.0, len(bodies))
    for object_type, segments in bodies:
        buf += pack_body_header(
            naif_id=1,
            parent_id=0,
            obj_id_value=1,
            radius_km=1.0,
            coeffs_per_axis=2,
            id_type_ordinal=ID_TYPE_ORDINAL[ID_TYPES.NAIF],
            has_localized=False,
            object_type_ordinal=OBJECT_TYPE_ORDINAL[object_type],
            segment_count=segments,
        )
        buf += (struct.pack("<dd", 0.0, 1.0) + bytes(3 * 2 * 4)) * segments
    return buf


class TestKindOf:
    @pytest.mark.parametrize(
        "object_type",
        ["asteroid", "asteroid_inner", "asteroid_main_belt", "asteroid_tno"],
    )
    def test_asteroid_zones_share_one_row(self, object_type):
        assert kind_of(object_type, False) == "asteroid"

    def test_spacecraft_split_by_id(self):
        assert kind_of("spacecraft", True) == "satellite"
        assert kind_of("spacecraft", False) == "probe"

    def test_other_types_keep_their_name(self):
        assert kind_of("moon", False) == "moon"
        assert kind_of("debris", True) == "debris"


# A star, a resolved star system, a planet of the star and a galaxy.
STAR_ID = ids.encode(0, 1, 5)
SYSTEM_ID = ids.encode(0, 3, 5)
PLANET_ID = f"x-{STAR_ID}-b-1"
GALAXY_ID = ids.encode(0, 4, 9)


class TestCatalogueKind:
    def test_a_node_is_a_star_system(self):
        """Also a point, whose home is Point source."""
        assert catalogue_kind(f"x-{STAR_ID}", "binary_star") == "star_system"
        assert catalogue_kind(f"x-{SYSTEM_ID}", "binary_star") == "star_system"
        assert catalogue_kind(PLANET_ID, "exoplanet") == "planet"

    def test_a_held_star_is_a_star(self):
        assert catalogue_kind(f"x-{SYSTEM_ID}", "star") == "star"

    def test_a_black_hole_counts_as_a_star(self):
        assert catalogue_kind(f"x-{SYSTEM_ID}", "black_hole") == "star"

    def test_a_galaxy(self):
        assert catalogue_kind(f"x-{GALAXY_ID}", "galaxy") == "galaxy"

    def test_a_cluster_and_a_group_go_by_their_home_table(self):
        """Their entries' types are no star's or galaxy's."""
        cluster, group = ids.encode(0, 5, 9), ids.encode(0, 6, 9)
        assert catalogue_kind(f"x-{cluster}", "star_cluster") == "star_cluster"
        assert catalogue_kind(f"x-{cluster}", "open_cluster") == "star_cluster"
        assert catalogue_kind(f"x-{group}", "galaxy_group") == "galaxy_group"

    def test_a_central_black_hole_goes_by_its_home_table(self):
        """Its entry has the type of a held black hole."""
        hole = ids.encode(0, 11, 9)
        assert catalogue_kind(f"x-{hole}", "black_hole") == "supermassive_black_hole"

    def test_solar_system(self):
        assert catalogue_kind("naif-10", "planet") is None


class TestHasOwnText:
    def test_description_or_article(self):
        assert has_own_text({"description": "asteroïde"})
        assert has_own_text({"wikipedia": {"url": "https://fr.wikipedia.org/"}})

    def test_names_and_linked_items_do_not_count(self):
        assert not has_own_text({"name": "Cérès", "instance_of": [{"name": "x"}]})


class TestEntrySources:
    def test_asteroid(self):
        works: set[str] = set()
        keys = entry_sources(
            {
                "ephemeris_source": "sbdb",
                "cross_refs": {"wikidata_qid": "Q1", "mpc_designation": "1"},
                "sbdb": {"color": {"r": 1}},
                "orientation": {"source": "lightcurve"},
                "radii": {"a": 1},
                "radii_source": "occultation",
                "radii_reference": {"title": "Paper", "url": "https://doi.org/x"},
                "interior": {"taxonomy_sources": ["mahlke"]},
                "radiation": {"sources": [{"title": "SIDC", "url": "https://sidc"}]},
            },
            works,
        )
        assert keys == {
            "orbit:sbdb",
            "sbdb",
            "wikidata",
            "mpc",
            "truecolortools",
            "damit",
            "taxonomy:mahlke",
        }
        assert works == {"https://doi.org/x", "https://sidc"}

    def test_satellite(self):
        keys = entry_sources(
            {"ephemeris_source": "spacetrack", "celestrak": {}, "images": [{}]}, set()
        )
        assert keys == {"orbit:spacetrack", "celestrak", "jonathan", "commons"}

    def test_the_papers_of_the_ages_are_cited_works(self):
        works: set[str] = set()
        entry_sources(
            {"ages": [{"references": [{"title": "A", "url": "https://doi.org/a"}]}]},
            works,
        )
        assert works == {"https://doi.org/a"}

    def test_pole_and_radii_from_the_kernels(self):
        keys = entry_sources(
            {
                "orientation": {"source": "pck"},
                "radii": {"a": 1},
                "radii_source": "pck",
            },
            set(),
        )
        assert keys == {"pck"}

    def test_catalogue_sizes_and_masses_are_their_own_sources(self):
        keys = entry_sources(
            {
                "radii": {"a": 1},
                "radii_source": "ssodnet",
                "mass_kg": 1.0,
                "mass_source": "astersat",
            },
            set(),
        )
        assert keys == {"ssodnet", "nsdb"}

    def test_a_jpl_satellite_mass(self):
        keys = entry_sources(
            {"mass_kg": 1.0, "mass_source": "jpl_satellite_physical"}, set()
        )
        assert keys == {"jpl-satellite-physical"}

    def test_a_size_from_a_paper_is_a_work(self):
        works: set[str] = set()
        keys = entry_sources(
            {
                "radii": {"a": 1},
                "radii_source": "literature",
                "radii_reference": {"title": "Grav", "url": "https://doi.org/g"},
            },
            works,
        )
        assert keys == set()
        assert works == {"https://doi.org/g"}

    def test_a_mass_from_a_paper_is_a_work(self):
        """Lutetia: Pätzold et al. 2011."""
        works: set[str] = set()
        keys = entry_sources(
            {
                "mass_kg": 1.7e18,
                "mass_source": "literature",
                "mass_reference": {"title": "Pätzold", "url": "https://doi.org/p"},
            },
            works,
        )
        assert keys == set()
        assert works == {"https://doi.org/p"}

    def test_an_estimated_mass_credits_no_one(self):
        """Halley: volume x an assumed density, made here."""
        works: set[str] = set()
        keys = entry_sources({"mass_kg": 2.2e14, "mass_source": "estimate"}, works)
        assert keys == set()
        assert works == set()


class TestPositionFileBytes:
    def test_elements_split_by_rows(self, tmp_path):
        path = tmp_path / "0.bin.gz"
        objects = [
            make_object(id="naif-599", naif_id=599, object_type=ObjectType.planet),
            *(
                make_object(
                    id=f"naif-50{n}", naif_id=500 + n, object_type=ObjectType.moon
                )
                for n in range(1, 4)
            ),
        ]
        write_elements(objects, path, OrbitalSource.spice, has_localized={})
        size = path.stat().st_size
        split = position_file_bytes(path)
        assert split["planet"] == pytest.approx(size / 4)
        assert split["moon"] == pytest.approx(3 * size / 4)

    def test_norad_rows(self, tmp_path):
        path = tmp_path / "0.bin.gz"
        types = [ObjectType.spacecraft, ObjectType.debris, ObjectType.debris]
        _gzip(path, _satcat_elements(types))
        split = position_file_bytes(path)
        assert set(split) == {"satellite", "debris"}
        assert split["debris"] == pytest.approx(2 * split["satellite"])

    def test_chebyshev_split_by_body_bytes(self, tmp_path):
        path = tmp_path / "0.bin.gz"
        _gzip(path, _chebyshev([(ObjectType.planet, 1), (ObjectType.moon, 3)]))
        size = path.stat().st_size
        split = position_file_bytes(path)
        segment = 16 + 3 * 2 * 4
        planet, moon = 32 + segment, 32 + 3 * segment
        assert split["planet"] == pytest.approx(size * planet / (planet + moon))
        assert split["moon"] == pytest.approx(size * moon / (planet + moon))

    def test_probes_file_is_all_probe(self, tmp_path):
        path = tmp_path / "0.bin.gz"
        _gzip(path, pack_probes_header(0.0, 1.0, 1, 1.0) + bytes(100))
        assert position_file_bytes(path) == {"probe": path.stat().st_size}


CENSUS: dict[str, dict] = {
    "star": {"count": 3, "size_bytes": 300, "sources": {"gaia-dr4": 3}},
    "star_system": {"count": 1, "size_bytes": 30, "sources": {"star-systems": 1}},
    "planet": {
        "count": 2,
        "size_bytes": 20,
        "sources": {"nasa-exoplanet-archive": 2},
    },
    "galaxy": {"count": 1, "size_bytes": 10, "sources": {"literature": 1}},
}


def _serve(extrasolar_dir) -> int:
    """A served `v1/x/` with the census. Its bytes."""
    served = extrasolar_dir / "v1" / "x"
    served.mkdir(parents=True)
    (served / "metadata.json").write_bytes(orjson.dumps({"objects": CENSUS}))
    return sum(entry["size_bytes"] for entry in CENSUS.values())


def _sources(row: dict) -> dict[str, int]:
    return {source["key"]: source["objects"] for source in row["sources"]}


def _export(out) -> None:
    """A small export tree with entries of the solar system and of the
    extrasolar catalogue."""
    saturn = {
        "id": "naif-699",
        "type": "planet",
        "ephemeris_source": "naif",
        "cross_refs": {"wikidata_qid": "Q193"},
        "has_rings": True,
        "ring_features": {
            "a-ring": {"name": "A Ring", "wikidata_qid": "Q1"},
            "b-ring": {"name": "B Ring"},
        },
        "ring_sources": [{"title": "PDS", "url": "https://pds-rings"}],
    }
    vega, pair, galaxy = f"x-{STAR_ID}", f"x-{SYSTEM_ID}", f"x-{GALAXY_ID}"
    global_data = {
        "naif-699": saturn,
        "spkid-1": {"id": "spkid-1", "type": "asteroid_main_belt"},
        "spkid-2": {"id": "spkid-2", "type": "asteroid_tno"},
        "norad_satcat-1": {"id": "norad_satcat-1", "type": "spacecraft"},
        "probe-1": {"id": "probe-1", "type": "spacecraft"},
        "naif-10": {"id": "naif-10", "type": "star"},
        vega: {
            "id": vega,
            "type": "star",
            "cross_refs": {"wikidata_qid": "Q9"},
            "images": [{}],
        },
        # Its class makes its entry a binary star, its home table a system.
        pair: {"id": pair, "type": "binary_star", "cross_refs": {"wikidata_qid": "Q7"}},
        PLANET_ID: {
            "id": PLANET_ID,
            "type": "exoplanet",
            "cross_refs": {"wikidata_qid": "Q8"},
        },
        galaxy: {
            "id": galaxy,
            "type": "galaxy",
            "cross_refs": {"wikidata_qid": "Q321"},
            "images": [{}],
        },
    }
    localized = {
        "en": {
            "spkid-1": {"name": "x", "description": "asteroid"},
            vega: {"wikipedia": {"url": "https://en.wikipedia.org/wiki/Vega"}},
            galaxy: {"wikipedia": {"extract": "The Milky Way is…"}},
        },
        "fr": {
            "spkid-2": {"name": "y", "instance_of": [{"name": "TNO"}]},
            "naif-699": {
                "wikipedia": {"url": "https://fr.wikipedia.org/wiki/Saturne"},
                "ring_features": {
                    "a-ring": {"name": "anneau A", "extract": "…"},
                    "b-ring": {"name": "anneau B"},
                },
            },
        },
    }
    write_object_bundles(out, global_data, localized)
    _gzip(
        out / "position" / "earth" / "0.bin.gz",
        _satcat_elements([ObjectType.spacecraft]),
    )
    nomenclature = out / "nomenclature"
    _gzip(
        nomenclature / "labels" / "en" / "naif-499.txt.gz",
        b"Olympus Mons\nLC39A\nVLT\nTiRA",
    )
    _gzip(nomenclature / "positions" / "naif-499.bin.gz", bytes(64))
    _gzip(
        nomenclature / "details" / "__global__" / "0.json.gz",
        orjson.dumps(
            {
                "naif-499:1": {
                    "source": "iau",
                    "wikidata_qid": "Q2",
                    "images": [
                        {"source_url": "https://commons.wikimedia.org/wiki/File:A.jpg"}
                    ],
                },
                "naif-499:pad": {
                    "source": "gcat",
                    "images": [{"source_url": "https://example.org/hand-placed"}],
                },
                "naif-499:vlt": {"source": "telescopes", "wikidata_qid": "Q3"},
                "naif-499:tira": {
                    "source": "telescopes",
                    "position_source": "openstreetmap",
                },
            }
        ),
    )
    _gzip(
        nomenclature / "details" / "de" / "0.json.gz",
        orjson.dumps({"naif-499:1": {"description": "Vulkan"}}),
    )


class TestObjectRows:
    """A small export tree and the census of the extrasolar export, read back
    row by row."""

    @pytest.fixture
    def rows(self, tmp_path) -> dict[str, dict]:
        out = tmp_path / "v1"
        _export(out)
        served = _serve(tmp_path / "space-map-extrasolar")
        self.total = served + sum(
            p.stat().st_size for p in out.rglob("*") if p.is_file()
        )
        return {
            row["id"]: row
            for row in object_rows(out, tmp_path / "space-map-extrasolar")
        }

    def test_rows_in_page_order(self, rows):
        assert list(rows) == [
            "galaxy",
            "star",
            "star_system",
            "planet",
            "asteroid",
            "ring_system",
            "surface_feature",
            "satellite",
            "probe",
        ]

    def test_counts(self, rows):
        assert rows["asteroid"]["count"] == 2
        # The Sun and the census; an entry is one of the census.
        assert rows["star"]["count"] == 4
        assert rows["star_system"]["count"] == 1
        assert rows["planet"]["count"] == 3
        assert rows["ring_system"]["count"] == 2
        assert rows["ring_system"]["systems"] == 1
        assert rows["surface_feature"]["count"] == 4

    def test_bytes_add_up_to_the_files(self, rows):
        assert sum(row["size_bytes"] for row in rows.values()) == pytest.approx(
            self.total, abs=len(rows)
        )
        assert rows["satellite"]["position_bytes"] > 0
        assert rows["ring_system"]["size_bytes"] > 0
        assert rows["star_system"]["size_bytes"] > 30

    def test_text_in_each_language(self, rows):
        asteroid = rows["asteroid"]["localized"]
        assert (asteroid["en"], asteroid["fr"], asteroid["any"]) == (1, 0, 1)
        assert rows["planet"]["localized"]["fr"] == 1
        assert rows["star"]["localized"]["en"] == 1
        assert rows["ring_system"]["localized"]["fr"] == 1
        assert rows["surface_feature"]["localized"]["de"] == 1

    def test_sources(self, rows):
        assert _sources(rows["star"]) == {
            "gaia-dr4": 3,
            "wikidata": 1,
            "commons": 1,
            "wikipedia": 1,
        }
        assert _sources(rows["star_system"]) == {"star-systems": 1, "wikidata": 1}
        # The census gives the papers, the entry the rest.
        assert rows["galaxy"]["count"] == 1
        assert rows["galaxy"]["localized"]["en"] == 1
        assert _sources(rows["galaxy"]) == {
            "literature": 1,
            "wikidata": 1,
            "commons": 1,
            "wikipedia": 1,
        }
        assert _sources(rows["planet"]) == {
            "nasa-exoplanet-archive": 2,
            "orbit:naif": 1,
            "wikidata": 2,
            "wikipedia": 1,
        }
        rings = _sources(rows["ring_system"])
        assert rings == {"wikidata": 1, "wikipedia": 1}
        assert rows["ring_system"]["works"] == 1
        features = _sources(rows["surface_feature"])
        assert features == {
            "iau-naming": 1,
            "jonathan": 1,
            "wikidata": 2,
            "openstreetmap": 1,
            "commons": 1,
        }


class TestNoCensus:
    def test_the_entries_stand_for_their_kinds(self, tmp_path, caplog):
        out = tmp_path / "v1"
        _export(out)
        rows = {
            row["id"]: row
            for row in object_rows(out, tmp_path / "space-map-extrasolar")
        }
        counts = {
            kind: rows[kind]["count"] for kind in ("star", "star_system", "planet")
        }
        assert counts == {"star": 2, "star_system": 1, "planet": 2}
        assert "nothing served" in caplog.text

    def test_an_export_without_a_census_refuses(self, tmp_path):
        served = tmp_path / "space-map-extrasolar" / "v1" / "x"
        served.mkdir(parents=True)
        (served / "metadata.json").write_bytes(orjson.dumps({"format": 1}))
        with pytest.raises(ValueError, match="no census"):
            object_rows(tmp_path / "v1", tmp_path / "space-map-extrasolar")


class TestCompactObjects:
    """The white dwarfs, neutron stars and black holes: rows of their
    own, also counted in the stars and the star systems."""

    @pytest.fixture
    def rows(self, tmp_path) -> dict[str, dict]:
        served = tmp_path / "space-map-extrasolar" / "v1" / "x"
        served.mkdir(parents=True)
        census = {
            "star": {
                "count": 9,
                "size_bytes": 500,
                "sources": {
                    "gaia-dr4": 9,
                    "gentile-fusillo-2021": 3,
                    "atnf-psrcat": 2,
                    "blackcat": 1,
                    "fortin-lmxb": 1,
                    "walton-2022-ulx": 1,
                },
            },
            "supermassive_black_hole": {
                "count": 5,
                "size_bytes": 10,
                "sources": {"milliquas-v8": 5},
            },
            "star_system": {
                "count": 2,
                "size_bytes": 20,
                "sources": {"star-systems": 2, "atnf-psrcat": 1, "watchdog": 1},
            },
        }
        families = [
            {"slug": "compact-object", "published": 7, "estimated": 1},
            {"slug": "white-dwarf", "published": 3, "estimated": 1},
            {"slug": "neutron-star", "published": 3, "estimated": 0},
            {"slug": "black-hole", "published": 1, "estimated": 0},
            {"slug": "x-ray-binary", "published": 1, "estimated": 0},
        ]
        metadata = {"objects": census, "compact_families": families}
        (served / "metadata.json").write_bytes(orjson.dumps(metadata))
        (served / "pulsar-timing" / "0").mkdir(parents=True)
        (served / "pulsar-timing" / "0" / "0.bin.gz").write_bytes(b"x" * 40)
        (served / "white-dwarf-fit").mkdir()
        (served / "white-dwarf-fit" / "split.bin.gz").write_bytes(b"x" * 60)
        return {
            row["id"]: row
            for row in object_rows(tmp_path / "v1", tmp_path / "space-map-extrasolar")
        }

    def test_after_the_star_systems(self, rows):
        assert list(rows) == [
            "supermassive_black_hole",
            "star",
            "star_system",
            "white_dwarf",
            "neutron_star",
            "black_hole",
        ]

    def test_the_family_counts_and_their_kinds(self, rows):
        assert {kind: rows[kind]["count"] for kind in list(rows)[3:]} == {
            "white_dwarf": 4,
            "neutron_star": 3,
            "black_hole": 1,
        }
        assert rows["white_dwarf"]["part_of"] == ["star"]
        assert rows["neutron_star"]["part_of"] == ["star", "star_system"]
        # The family holds no supermassive black holes yet.
        assert rows["black_hole"]["part_of"] == ["star"]
        assert "localized" not in rows["white_dwarf"]
        assert rows["star"]["count"] == 9

    def test_each_row_takes_its_own_catalogues(self, rows):
        assert _sources(rows["white_dwarf"]) == {"gentile-fusillo-2021": 3}
        assert _sources(rows["neutron_star"]) == {"atnf-psrcat": 3}
        # A black hole's catalogue feeds its binary's node.
        assert _sources(rows["black_hole"]) == {"blackcat": 1, "watchdog": 1}

    def test_the_supermassive_black_holes_once_the_family_holds_them(self, tmp_path):
        served = tmp_path / "space-map-extrasolar" / "v1" / "x"
        served.mkdir(parents=True)
        census = {
            "star": {"count": 1, "size_bytes": 1, "sources": {"blackcat": 1}},
            "supermassive_black_hole": {
                "count": 5,
                "size_bytes": 10,
                "sources": {"milliquas-v8": 5},
            },
        }
        families = [
            {"slug": "black-hole", "published": 6, "estimated": 0},
            {"slug": "supermassive-black-hole", "published": 5, "estimated": 0},
        ]
        metadata = {"objects": census, "compact_families": families}
        (served / "metadata.json").write_bytes(orjson.dumps(metadata))
        rows = {
            row["id"]: row
            for row in object_rows(tmp_path / "v1", tmp_path / "space-map-extrasolar")
        }
        assert rows["black_hole"]["part_of"] == ["star", "supermassive_black_hole"]
        assert _sources(rows["black_hole"]) == {"blackcat": 1, "milliquas-v8": 5}

    def test_the_bytes_of_its_table(self, rows):
        assert rows["white_dwarf"]["size_bytes"] == 60
        assert rows["neutron_star"]["size_bytes"] == 40
        assert rows["black_hole"]["size_bytes"] == 0

    def test_no_rows_without_the_compact_tree(self, tmp_path):
        _serve(tmp_path / "space-map-extrasolar")
        rows = object_rows(tmp_path / "v1", tmp_path / "space-map-extrasolar")
        assert not {row["id"] for row in rows} & {
            "white_dwarf",
            "neutron_star",
            "black_hole",
        }
