"""Tests for the surface-feature search documents."""

import gzip
import json
from pathlib import Path

import pytest

from space_map_data.export.nomenclature.writer import (
    FeatureDetailData,
    write_feature_detail_bundles,
    write_nomenclature_labels,
    write_nomenclature_positions,
)
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.search.indices.features import build_feature_documents
from tests.conftest import EntityStub, labelled

TRANQUILLITATIS = Feature(
    feature_id="1",
    source=FeatureSource.iau,
    object_id="naif-301",
    name="Mare Tranquillitatis",
    target="moon",
    center_lat=8.35,
    center_lon=30.83,
    diameter=873.0,
    feature_type_code="ME",
    has_label=True,
    wikidata_qid="Q1",
)


def _export(root: Path, aliases: dict[str, list[str]]) -> None:
    out = root / "v1"
    by_body = {"naif-301": [TRANQUILLITATIS]}
    entities = EntityStub({"Q1": labelled({"fr": "Mer de la Tranquillité"})})
    write_nomenclature_positions(out, by_body)
    write_nomenclature_labels(out, by_body, entities)
    for lang, names in aliases.items():
        directory = out / "nomenclature" / "details" / lang
        directory.mkdir(parents=True)
        entry = {"naif-301:1": {"aliases": names}}
        (directory / "0.json.gz").write_bytes(gzip.compress(json.dumps(entry).encode()))


class TestFeatureDocuments:
    """One document per feature, with its names in every language."""

    def test_a_label_that_the_iau_name_replaces_stays_findable(self, tmp_path):
        _export(tmp_path, {"fr": ["Mer de la Tranquillité"]})
        (doc,) = build_feature_documents(tmp_path, {})
        assert doc["name_fr"] == "Mare Tranquillitatis"
        assert doc["feature"]["aliases_fr"] == ["Mer de la Tranquillité"]
        assert "aliases_de" not in doc["feature"]

    def test_an_iau_diameter_is_a_measurement(self, tmp_path):
        _export(tmp_path, {})
        details = FeatureDetailData()
        details.global_data["naif-301:1"] = {"source": "iau"}
        write_feature_detail_bundles(tmp_path / "v1", details)
        (doc,) = build_feature_documents(tmp_path, {})
        assert doc["diameter_km"] == 873.0


class TestFeaturesWithSlugs:
    """A site and its pad say which group page they open. A dome has its own."""

    @pytest.fixture
    def of_groups(self) -> dict[str, dict]:
        return {}

    @pytest.fixture
    def docs(self, tmp_path, of_groups) -> dict[str, dict]:
        def place(feature_id: str, name: str, code: str) -> Feature:
            return Feature(
                feature_id=feature_id,
                source=FeatureSource.gcat,
                object_id="naif-399",
                name=name,
                target="earth",
                center_lat=28.5,
                center_lon=-80.5,
                label_extent_m=2_000,
                has_label=True,
                feature_type_code=code,
            )

        by_body = {
            "naif-399": [
                place("cape", "Cape", "L1"),
                place("cape-ksc", "Kennedy", "L1"),
                place("cape-lc1", "LC1", "L2"),
                place("dome", "Dome", "L1"),
                place("dome-one", "One", "O3"),
            ]
        }
        out = tmp_path / "v1"
        write_nomenclature_positions(out, by_body)
        write_nomenclature_labels(out, by_body, EntityStub())
        cape = {"source": "gcat", "group": "site-cape"}
        details = FeatureDetailData()
        details.global_data = {
            "naif-399:cape": cape,
            "naif-399:cape-ksc": cape | {"parent_feature": {"secondary_id": "cape"}},
            "naif-399:cape-lc1": cape
            | {"parent_feature": {"secondary_id": "cape-ksc"}, "launches": 7},
            "naif-399:dome": {"source": "gcat"},
            "naif-399:dome-one": {
                "source": "telescopes",
                "parent_feature": {"secondary_id": "dome"},
            },
        }
        write_feature_detail_bundles(out, details)
        return {doc["id"]: doc for doc in build_feature_documents(tmp_path, of_groups)}

    def test_the_id_is_the_slug_and_a_group_page_stands_in(self, docs):
        found = {
            key: (doc["feature"]["feature_id"], doc["feature"].get("group"))
            for key, doc in docs.items()
        }
        assert found == {
            "b-399-f-cape-ksc": ("cape-ksc", "site-cape"),
            "b-399-f-cape-lc1": ("cape-lc1", "site-cape"),
            "b-399-f-dome": ("dome", None),
            "b-399-f-dome-one": ("dome-one", None),
        }

    def test_a_site_shares_the_document_of_its_group(self, docs, of_groups):
        assert "b-399-f-cape" not in docs
        (cape,) = of_groups.values()
        assert list(of_groups) == ["site-cape"]
        assert (cape["feature_id"], cape["type"]) == ("cape", "L1")
        assert (cape["name"], cape["name_fr"]) == ("Cape", "Cape")

    def test_launches_rank_a_pad(self, docs):
        assert docs["b-399-f-cape-lc1"]["feature"]["launches"] == 7
        assert "launches" not in docs["b-399-f-dome"]["feature"]

    def test_a_label_extent_is_no_diameter(self, docs):
        assert not any("diameter_km" in doc for doc in docs.values())

    def test_a_place_is_described_by_what_holds_it(self, docs):
        assert docs["b-399-f-cape-lc1"]["description_en"] == "Kennedy, Cape"
        assert docs["b-399-f-dome-one"]["description_en"] == "Dome"
