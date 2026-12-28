"""Tests for space_map_data.ingest.providers.image_selection.

The DB-update step is mechanical; these tests exercise the pure-function
core (``_select_for_qid``) over a staged tmp-path layout.
"""

import json
from collections.abc import Sequence

import orjson
import pytest

from space_map_data.constants.providers import LANGUAGES
from space_map_data.export.objects.stars import PlanetObject, StarObject
from space_map_data.extrasolar.registry import NoRegistry, RegistryBusy
from space_map_data.ingest.providers import image_selection
from space_map_data.utils import commons_images as ci


@pytest.fixture
def layout(tmp_path, monkeypatch):
    """Re-root the various Commons / Wikidata / Wikipedia paths under tmp_path."""
    download_dir = tmp_path / "downloads"
    sources_metadata_dir = download_dir / "sources" / "metadata"
    commons_dir = download_dir / "sources" / "images" / "commons"
    images_dir = commons_dir / "images"
    wikidata_dir = sources_metadata_dir / "wikidata" / "objects"
    wiki_dir = sources_metadata_dir / "wikipedia"
    images_dir.mkdir(parents=True)
    wikidata_dir.mkdir(parents=True)
    wiki_dir.mkdir(parents=True)
    monkeypatch.setattr(image_selection, "SOURCES_METADATA_DIR", sources_metadata_dir)
    monkeypatch.setattr(
        image_selection,
        "OBJECT_IMAGES_PATH",
        commons_dir / "object_images.json",
    )
    monkeypatch.setattr(
        image_selection, "STAR_IMAGES_PATH", commons_dir / "star_images.json"
    )
    monkeypatch.setattr(ci, "IMAGES_DIR", images_dir)
    return {
        "download": download_dir,
        "images": images_dir,
        "wikidata": wikidata_dir,
        "wiki": wiki_dir,
    }


def _stage_wikidata(
    layout,
    qid: str,
    *,
    p18: Sequence[str] = (),
    p154: Sequence[str] = (),
    p373: Sequence[str] = (),
):
    """Write a stub Wikidata entity JSON with P18 / P154 / P373 claims."""
    claims: dict = {}
    if p18:
        claims["P18"] = [
            {"rank": "normal", "mainsnak": {"datavalue": {"value": f}}} for f in p18
        ]
    if p154:
        claims["P154"] = [
            {"rank": "normal", "mainsnak": {"datavalue": {"value": f}}} for f in p154
        ]
    if p373:
        claims["P373"] = [
            {"rank": "normal", "mainsnak": {"datavalue": {"value": c}}} for c in p373
        ]
    (layout["wikidata"] / f"{qid}.json").write_bytes(
        orjson.dumps({"id": qid, "claims": claims, "sitelinks": {}})
    )


def _stage_pageimage(layout, lang: str, qid: str, filename: str):
    """Write a stub Wikipedia summary that points at a Commons file."""
    lang_dir = layout["wiki"] / lang
    lang_dir.mkdir(exist_ok=True)
    (lang_dir / f"{qid}.json").write_bytes(
        orjson.dumps(
            {
                "original": {
                    "source": (
                        f"https://upload.wikimedia.org/wikipedia/commons/x/y/{filename}"
                    )
                }
            }
        )
    )


def _stage_metadata(
    layout,
    filename: str,
    *,
    license_servable: bool = True,
    derived_from: Sequence[str] = (),
    other_versions: Sequence[str] = (),
    assessments: str | None = None,
    globalusage: int = 0,
    width: int = 2000,
    height: int = 2000,
    categories: Sequence[str] = (),
    depicts: Sequence[str] = (),
):
    """Write a metadata.json under ``commons/images/<filename>/``."""
    d = layout["images"] / filename
    d.mkdir(parents=True, exist_ok=True)
    em: dict = {
        "LicenseShortName": {"value": "CC BY-SA 4.0"},
    }
    if assessments is not None:
        em["Assessments"] = {"value": assessments}
    if categories:
        em["Categories"] = {"value": "|".join(categories)}
    payload = {
        "filename": filename,
        "imageinfo": {"extmetadata": em, "width": width, "height": height},
        "license_servable": license_servable,
        "derived_from": list(derived_from),
        "other_versions": list(other_versions),
        "globalusage": [{"wiki": f"w{i}.example"} for i in range(globalusage)],
        "sdc": {
            "statements": {
                "P180": [
                    {
                        "mainsnak": {
                            "snaktype": "value",
                            "datavalue": {"value": {"id": qid}},
                        }
                    }
                    for qid in depicts
                ]
            }
        },
    }
    (d / "metadata.json").write_bytes(orjson.dumps(payload))


class TestSelectForQid:
    def test_no_data_returns_empty(self, layout):
        assert (
            image_selection._select_for_qid(
                "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
            )
            == []
        )

    def test_single_p18_pass_through(self, layout):
        _stage_wikidata(layout, "Q1234", p18=["A.jpg"])
        _stage_metadata(layout, "A.jpg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "A.jpg", "kind": "photo"}]

    def test_canonicalizes_space_to_underscore(self, layout):
        _stage_wikidata(layout, "Q1234", p18=["My File.jpg"])
        _stage_metadata(layout, "My_File.jpg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "My_File.jpg", "kind": "photo"}]

    def test_p154_logo_kind(self, layout):
        _stage_wikidata(layout, "Q1234", p154=["Logo.svg"])
        _stage_metadata(layout, "Logo.svg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "Logo.svg", "kind": "logo"}]

    def test_dedupes_p18_and_pageimage(self, layout):
        _stage_wikidata(layout, "Q1234", p18=["Hero.jpg"])
        _stage_pageimage(layout, LANGUAGES[0], "Q1234", "Hero.jpg")
        _stage_metadata(layout, "Hero.jpg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "Hero.jpg", "kind": "photo"}]

    def test_excluded_prefix_skipped(self, layout):
        # Russian-wiki orbit-diagram noise filenames are dropped at discovery.
        _stage_pageimage(layout, "ru", "Q1234", "Орбита_астероида_1234.png")
        _stage_metadata(layout, "Орбита_астероида_1234.png")
        assert (
            image_selection._select_for_qid(
                "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
            )
            == []
        )

    def test_picks_featured_tree_member_over_direct_pageimage(self, layout):
        # The centered crop is featured and should win despite the raw
        # pageimage being the direct candidate.
        _stage_wikidata(layout, "Q308", p18=["Mercury_raw.jpg"])
        _stage_metadata(
            layout, "Mercury_raw.jpg", other_versions=["Mercury_centered.jpg"]
        )
        _stage_metadata(
            layout, "Mercury_centered.jpg", assessments="featured", globalusage=2000
        )
        result = image_selection._select_for_qid(
            "Q308", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "Mercury_centered.jpg", "kind": "photo"}]

    def test_pageimage_count_breaks_assessment_tie(self, layout):
        # Two un-assessed direct candidates share a tree; the one with more
        # language-wiki pageimages wins.
        _stage_wikidata(layout, "Q1234", p18=["primary.jpg"])
        for lang in LANGUAGES[:3]:
            _stage_pageimage(layout, lang, "Q1234", "primary.jpg")
        _stage_pageimage(layout, LANGUAGES[3], "Q1234", "secondary.jpg")
        _stage_metadata(layout, "primary.jpg", derived_from=["common-parent.jpg"])
        _stage_metadata(layout, "secondary.jpg", derived_from=["common-parent.jpg"])
        _stage_metadata(layout, "common-parent.jpg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        # One tree → one selection; primary.jpg has 4 (P18 + 3 pageimages),
        # secondary 1, common-parent 0. Primary wins.
        assert result == [{"file": "primary.jpg", "kind": "photo"}]

    def test_unrelated_photos_yield_two_entries(self, layout):
        # Two truly unrelated photos: no shared tree, both ship.
        _stage_wikidata(layout, "Q1234", p18=["photo-1.jpg"])
        _stage_pageimage(layout, "en", "Q1234", "photo-2.jpg")
        _stage_metadata(layout, "photo-1.jpg")
        _stage_metadata(layout, "photo-2.jpg")
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [
            {"file": "photo-1.jpg", "kind": "photo"},
            {"file": "photo-2.jpg", "kind": "photo"},
        ]

    def test_falls_back_to_servable_direct_when_tree_winner_not_servable(self, layout):
        # Featured crop is non-free; must fall back to the servable direct candidate.
        _stage_wikidata(layout, "Q1234", p18=["raw.jpg"])
        _stage_metadata(layout, "raw.jpg", other_versions=["fancy_but_nonfree.jpg"])
        _stage_metadata(
            layout,
            "fancy_but_nonfree.jpg",
            assessments="featured",
            license_servable=False,
        )
        result = image_selection._select_for_qid(
            "Q1234", {}, layout["wikidata"], aux_pid="P154", aux_kind="logo"
        )
        assert result == [{"file": "raw.jpg", "kind": "photo"}]


class TestReadObjectImages:
    def test_missing_file_returns_empty(self, layout):
        assert image_selection.read_object_images() == {}

    def test_round_trip_via_write_cache(self, layout):
        selections = {
            "naif-199": [{"file": "Mercury.jpg", "kind": "photo"}],
            "naif-299": [{"file": "Venus.jpg", "kind": "photo"}],
        }
        image_selection._write_cache(
            image_selection.OBJECT_IMAGES_PATH, "objects", selections
        )
        assert image_selection.read_object_images() == selections

    def test_keys_are_full_object_ids(self, layout):
        # Sanity-check the schema: keys carry the namespace prefix
        # (naif-, spkid-, norad-, ...), not bare numeric values.
        image_selection._write_cache(
            image_selection.OBJECT_IMAGES_PATH,
            "objects",
            {"naif-399": [{"file": "Earth.jpg", "kind": "photo"}]},
        )
        payload = json.loads(image_selection.OBJECT_IMAGES_PATH.read_text())
        assert "naif-399" in payload["objects"]
        assert "399" not in payload["objects"]
        assert payload["schema_version"] == image_selection.SCHEMA_VERSION


class TestStarImages:
    """The selections of the extrasolar stars, by QID."""

    def test_keyed_by_qid(self, layout):
        _stage_wikidata(layout, "Q3409", p18=["Sirius.jpg"])
        _stage_metadata(layout, "Sirius.jpg")
        selections = image_selection._select_star_images(
            ["Q3409", "Q14266"], [], {}, layout["wikidata"]
        )
        assert selections == {"Q3409": [{"file": "Sirius.jpg", "kind": "photo"}]}

    def test_a_picture_of_more_than_two_stars_is_dropped(self, layout):
        for qid in ("Q1", "Q2", "Q3"):
            _stage_wikidata(layout, qid, p18=["Orion.jpg"])
        _stage_wikidata(layout, "Q4", p18=["Orion.jpg", "Rigel.jpg"])
        _stage_metadata(layout, "Orion.jpg")
        _stage_metadata(layout, "Rigel.jpg")
        selections = image_selection._select_star_images(
            ["Q1", "Q2", "Q3", "Q4"], [], {}, layout["wikidata"]
        )
        assert selections == {"Q4": [{"file": "Rigel.jpg", "kind": "photo"}]}

    def test_a_picture_of_a_planet_of_another_host_is_dropped(self, layout):
        _stage_wikidata(layout, "Q10", p18=["Own.jpg", "Depicted.jpg", "Filed.jpg"])
        _stage_wikidata(layout, "Q20", p373=["Planet twenty"])
        _stage_metadata(layout, "Own.jpg")
        _stage_metadata(layout, "Depicted.jpg", depicts=["Q20"])
        _stage_metadata(layout, "Filed.jpg", categories=["Planet twenty"])
        planets = [PlanetObject(1, 1, "b", "Q10"), PlanetObject(2, 1, "b", "Q20")]
        selections = image_selection._select_star_images(
            ["Q10", "Q20"], planets, {}, layout["wikidata"]
        )
        assert selections == {"Q10": [{"file": "Own.jpg", "kind": "photo"}]}

    def test_a_picture_of_the_same_host_stays(self, layout):
        _stage_wikidata(layout, "Q10", p18=["Sibling.jpg", "Both.jpg"])
        _stage_metadata(layout, "Sibling.jpg", depicts=["Q11"])
        _stage_metadata(layout, "Both.jpg", depicts=["Q10", "Q20"])
        planets = [
            PlanetObject(1, 1, "b", "Q10"),
            PlanetObject(1, 2, "c", "Q11"),
            PlanetObject(2, 1, "b", "Q20"),
        ]
        selections = image_selection._select_star_images(
            ["Q10", "Q11", "Q20"], planets, {}, layout["wikidata"]
        )
        assert [entry["file"] for entry in selections["Q10"]] == [
            "Sibling.jpg",
            "Both.jpg",
        ]

    def test_a_star_keeps_a_picture_of_a_planet(self, layout):
        _stage_wikidata(layout, "Q5", p18=["Planet.jpg"])
        _stage_metadata(layout, "Planet.jpg", depicts=["Q20"])
        selections = image_selection._select_star_images(
            ["Q5", "Q20"], [PlanetObject(2, 1, "b", "Q20")], {}, layout["wikidata"]
        )
        assert selections == {"Q5": [{"file": "Planet.jpg", "kind": "photo"}]}

    def test_the_qids_come_from_the_registry(self, monkeypatch):
        # An item that a star and a planet both hold is selected once.
        monkeypatch.setattr(
            image_selection,
            "read_extrasolar_objects",
            lambda: (
                [StarObject(5, "Hamal", "Q2"), StarObject(7, "Vega", "Q9")],
                [PlanetObject(5, 1, "b", "Q4"), PlanetObject(7, 1, "b", "Q9")],
            ),
        )
        assert image_selection._extrasolar_objects() == (
            ["Q2", "Q9", "Q4"],
            [PlanetObject(5, 1, "b", "Q4"), PlanetObject(7, 1, "b", "Q9")],
        )

    def test_no_registry_keeps_the_selection(self, monkeypatch, caplog):
        def no_registry():
            raise NoRegistry("no registry in /x")

        monkeypatch.setattr(image_selection, "read_extrasolar_objects", no_registry)
        assert image_selection._extrasolar_objects() is None
        assert "star_images.json is kept" in caplog.text

    def test_a_busy_registry_fails(self, monkeypatch):
        def busy():
            raise RegistryBusy("locked")

        monkeypatch.setattr(image_selection, "read_extrasolar_objects", busy)
        with pytest.raises(RegistryBusy):
            image_selection._extrasolar_objects()

    def test_round_trip_via_write_cache(self, layout):
        selections = {"Q3409": [{"file": "Sirius.jpg", "kind": "photo"}]}
        image_selection._write_cache(
            image_selection.STAR_IMAGES_PATH, "stars", selections
        )
        assert image_selection.read_star_images() == selections


class TestMergeManualExtras:
    @pytest.fixture
    def extras(self, layout, monkeypatch):
        path = layout["download"] / "manual-extra.json"
        monkeypatch.setattr(ci, "MANUAL_EXTRA_PATH", path)

        def write(payload: dict) -> None:
            path.write_bytes(orjson.dumps(payload))

        return write

    def test_entry_with_no_gallery_joins_the_object_pictures(self, layout, extras):
        _stage_metadata(layout, "Saturn_portrait.jpg")
        extras({"naif-699": [{"file": "Saturn portrait.jpg"}]})
        selections: dict[str, list[dict]] = {}
        image_selection._merge_manual_extras(selections)
        assert selections == {
            "naif-699": [{"file": "Saturn_portrait.jpg", "kind": "photo"}]
        }
        rings: dict[str, list[dict]] = {}
        image_selection._merge_manual_extras(rings, gallery="rings")
        assert rings == {}

    def test_rings_entry_joins_the_ring_pictures_only(self, layout, extras):
        _stage_metadata(layout, "Saturn_Equinox.jpg")
        extras(
            {
                "naif-699": [
                    {"file": "Saturn_Equinox.jpg", "kind": "photo", "gallery": "rings"}
                ]
            }
        )
        rings = {"naif-699": [{"file": "Rings.jpg", "kind": "photo"}]}
        image_selection._merge_manual_extras(rings, gallery="rings")
        assert rings == {
            "naif-699": [
                {"file": "Rings.jpg", "kind": "photo"},
                {"file": "Saturn_Equinox.jpg", "kind": "photo"},
            ]
        }
        selections: dict[str, list[dict]] = {}
        image_selection._merge_manual_extras(selections)
        assert selections == {}

    def test_a_features_entry_joins_the_pictures_of_the_feature(self, layout, extras):
        _stage_metadata(layout, "Dish.jpg")
        extras({"a-dish": [{"file": "Dish.jpg", "gallery": "features"}]})
        selections: dict[str, list[dict]] = {}
        image_selection._merge_manual_extras(selections)
        assert selections == {}
        image_selection._merge_manual_extras(selections, gallery="features")
        assert selections == {"a-dish": [{"file": "Dish.jpg", "kind": "photo"}]}

    def test_unknown_gallery_is_skipped(self, layout, extras):
        _stage_metadata(layout, "Saturn_Equinox.jpg")
        extras({"naif-699": [{"file": "Saturn_Equinox.jpg", "gallery": "moons"}]})
        assert ci.read_manual_extras() == {}

    def test_entry_not_servable_is_skipped(self, layout, extras):
        _stage_metadata(layout, "Saturn_Equinox.jpg", license_servable=False)
        extras({"naif-699": [{"file": "Saturn_Equinox.jpg", "gallery": "rings"}]})
        rings: dict[str, list[dict]] = {}
        image_selection._merge_manual_extras(rings, gallery="rings")
        assert rings == {}


class TestLanguageCharts:
    @staticmethod
    def _kept(*files: str) -> list[str]:
        images = [{"file": file, "kind": "photo"} for file in files]
        return [i["file"] for i in image_selection.without_language_charts(images)]

    def test_a_marked_chart_goes_when_the_base_chart_is_there(self):
        assert self._kept(
            "OrionCC.jpg",
            "Orion_constellation_map-fr.png",
            "Orion_constellation_map_ru_lite.png",
            "Orion_constellation_map.svg",
            "Orion_constellation_PP3_map_PL.svg",
        ) == ["OrionCC.jpg", "Orion_constellation_map.svg"]

    def test_the_base_chart_may_differ_in_case_and_accents(self):
        assert self._kept(
            "Bootes_constellation_map-fr.png", "Boötes_constellation_map.svg"
        ) == ["Boötes_constellation_map.svg"]

    def test_a_marked_chart_stays_without_a_base_chart(self):
        files = ("Mensa_constellation_map-fr.png", "Mensa_IAU.svg")
        assert self._kept(*files) == list(files)

    def test_a_chart_in_another_colour_is_no_language(self):
        files = ("Ara_constellation_map.svg", "Ara_constellation_map-blue.png")
        assert self._kept(*files) == list(files)
