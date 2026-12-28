"""Tests for the nomenclature export writer."""

import gzip
import struct
from unittest.mock import MagicMock

import orjson
import pytest
from sqlalchemy.orm import Session

from space_map_data.export.names import Names, ObjectNames, feature_names
from space_map_data.export.nomenclature.format import (
    FLAG_NO_LABEL,
    HEADER_SIZE,
    RECORD_SIZE,
)
from space_map_data.export.nomenclature.writer import (
    TELESCOPE_FACTS,
    FeatureDetailData,
    _attach_feature_names,
    _build_detail_localized,
    _build_labels,
    _build_positions,
    build_feature_details,
    build_nomenclature,
    feature_bucket_key,
    hash_bucket,
    write_feature_detail_bundles,
    write_nomenclature_labels,
    write_nomenclature_positions,
)
from space_map_data.export.objects.wikidata_claims import FocusResolver
from space_map_data.export.wikidata import WikidataEntity, WikidataEntityCache
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import Object, ObjectType
from tests.conftest import EntityStub, labelled


def _feat(**kwargs) -> Feature:
    defaults = {
        "feature_id": "1",
        "source": FeatureSource.iau,
        "object_id": "naif-301",
        "name": "Tycho",
        "target": "moon",
        "center_lat": -43.31,
        "center_lon": -11.36,
        "diameter": 85.29,
        "feature_type_code": "AA",
        "has_label": True,
    }
    defaults.update(kwargs)
    return Feature(**defaults)


class TestBuildPositions:
    def test_header_and_records(self):
        feats = [
            _feat(feature_id="10", center_lat=0.0, center_lon=0.0, diameter=1.0),
            _feat(feature_id="11", center_lat=45.0, center_lon=-90.0, diameter=2.5),
        ]
        buf = _build_positions(feats)
        assert len(buf) == HEADER_SIZE + 2 * RECORD_SIZE
        count = struct.unpack("<I", buf[8:12])[0]
        assert count == 2
        rec0 = buf[HEADER_SIZE : HEADER_SIZE + RECORD_SIZE]
        fid, lat, lon, diam, code, _flags, _r = struct.unpack("<IiII2sBB", rec0)
        assert fid == 10
        assert lat == 0
        assert lon == 0
        assert diam == 1000
        assert code == b"AA"

    def test_missing_diameter_is_zero(self):
        feats = [_feat(diameter=None)]
        buf = _build_positions(feats)
        diam = struct.unpack("<I", buf[HEADER_SIZE + 12 : HEADER_SIZE + 16])[0]
        assert diam == 0

    def test_a_slug_id_is_zero_and_a_label_extent_fills_the_size(self):
        feat = _feat(feature_id="cape", diameter=None, label_extent_m=40_000)
        fid, _, _, size = struct.unpack_from(
            "<IiII", _build_positions([feat]), HEADER_SIZE
        )
        assert (fid, size) == (0, 40_000)

    def test_a_feature_without_a_label_has_the_flag_and_keeps_its_size(self):
        for has_label, flags in ((True, 0), (False, FLAG_NO_LABEL)):
            feat = _feat(label_extent_m=2_000, has_label=has_label)
            buf = _build_positions([feat])
            size, _, found = struct.unpack_from("<I2sB", buf, HEADER_SIZE + 12)
            assert (size, found) == (2_000, flags)

    def test_iau_360_longitudes_round_trip(self):
        # IAU KML ships most bodies east-positive 0..360; uint32×1e7 fits.
        feats = [_feat(feature_id="42", center_lon=358.1489)]
        buf = _build_positions(feats)
        lon_e7 = struct.unpack("<I", buf[HEADER_SIZE + 8 : HEADER_SIZE + 12])[0]
        assert lon_e7 / 1e7 == pytest.approx(358.1489, abs=1e-4)

    def test_negative_longitudes_wrap_to_east_positive(self):
        feats = [_feat(feature_id="43", center_lon=-11.36)]
        buf = _build_positions(feats)
        lon_e7 = struct.unpack("<I", buf[HEADER_SIZE + 8 : HEADER_SIZE + 12])[0]
        assert lon_e7 / 1e7 == pytest.approx(348.64, abs=1e-4)


class _StubWikidata(WikidataEntityCache):
    """Fake :class:`WikidataEntityCache` backed by a `{qid: {lang: label}}` map, skipping the on-disk init."""

    def __init__(self, labels_by_qid: dict[str, dict[str, str]] | None = None) -> None:
        self._labels_by_qid = labels_by_qid or {}

    def get_feature_entity(self, qid: str | None):
        if not qid or qid not in self._labels_by_qid:
            return None
        return {"labels": self._labels_by_qid[qid]}


class TestBuildLabels:
    def test_falls_back_to_iau_name_when_no_wikidata(self):
        feats = [_feat(feature_id="1", name="Tycho", wikidata_qid=None)]
        buf = _build_labels(feats, "en", _StubWikidata())
        assert buf.decode("utf-8").split("\n") == ["Tycho"]

    def test_iau_name_in_latin_languages_own_script_label_elsewhere(self):
        feats = [
            _feat(feature_id="1", name="Abu Nuwas", wikidata_qid="Q1"),
            _feat(feature_id="2", name="Mare Tranquillitatis", wikidata_qid="Q2"),
            _feat(feature_id="3", name="Mons Hadley", wikidata_qid="Q3"),
        ]
        wd = _StubWikidata(
            {
                "Q1": {"en": "Abu Nuwas (crater)", "ru": "Абу Нувас"},
                # A vandalised English label must not reach the page.
                "Q2": {
                    "en": "Mare Tranquilliton",
                    "fr": "Mer de la Tranquillité",
                    "ru": "Море Спокойствия",
                },
                # Q3 has no labels for either language.
                "Q3": {},
            }
        )
        iau = ["Abu Nuwas", "Mare Tranquillitatis", "Mons Hadley"]
        assert _build_labels(feats, "en", wd).decode("utf-8").split("\n") == iau
        assert _build_labels(feats, "fr", wd).decode("utf-8").split("\n") == iau
        assert _build_labels(feats, "ru", wd).decode("utf-8").split("\n") == [
            "Абу Нувас",
            "Море Спокойствия",
            "Mons Hadley",
        ]

    def test_takes_the_iau_spelling(self):
        feats = [_feat(name="Asvaghosa", unicode_name="Aśvaghosa", wikidata_qid=None)]
        assert (
            _build_labels(feats, "en", _StubWikidata()).decode("utf-8") == "Aśvaghosa"
        )

    def test_empty_input_emits_empty_bytes(self):
        assert _build_labels([], "en", _StubWikidata()) == b""


class TestDetailAliases:
    """The localized aliases of a feature's details."""

    @staticmethod
    def _aliases(
        lang: str,
        name: str = "Mare Tranquillitatis",
        labels: dict[str, str] | None = None,
        aliases: dict[str, list[str]] | None = None,
    ) -> list[str] | None:
        if labels is None:
            labels = {
                "fr": "Mer de la Tranquillité",
                "de": "Mare Tranquillitatis (Mond)",
            }
        if aliases is None:
            aliases = {
                "fr": ["mer de la Tranquillité", "Mare Tranquillitatis", "Statio"],
                "de": ["Mare Tranquillitatis (Mond)"],
            }
        wd = WikidataEntity(
            labels=labels, descriptions={}, aliases=aliases, claims={}, sitelinks={}
        )
        entities = _StubWikidata({"Q2": labels})
        feature = _feat(name=name, wikidata_qid="Q2")
        localized = _build_detail_localized(
            feature,
            lang,
            feature_names(feature, entities),
            wd,
            {},
            entities,
            None,
            MagicMock(),
            set(),
            {},
        )
        return localized.get("aliases")

    def test_the_label_that_the_iau_name_replaces_comes_first(self):
        # Each once in any case, and never the name of the page.
        assert self._aliases("fr") == ["Mer de la Tranquillité", "Statio"]

    def test_a_name_with_a_disambiguator_is_the_iau_name(self):
        assert self._aliases("de") is None

    def test_an_alias_that_contains_the_name_is_dropped(self):
        aliases = {"it": ["Cratere Tycho", "cratere tycho B", "Tychonis", "Tyge"]}
        # "Tycho B" names another crater, and "Tychonis" is another word.
        assert self._aliases("it", "Tycho", {}, aliases) == ["Tychonis", "Tyge"]

    def test_an_alias_contains_the_name_in_its_language(self):
        labels = {"ja": "ティコ (クレーター)", "en": "Tycho crater"}
        aliases = {"ja": ["ティコ・クレーター", "Tycho", "チコ（クレーター）"]}
        assert self._aliases("ja", "Tycho", labels, aliases) == ["Tycho", "チコ"]
        # The English label that the IAU name replaces contains it too.
        assert self._aliases("en", "Tycho", labels, {}) is None


class TestBuildNomenclature:
    def test_groups_by_body_and_skips_invalid(self):
        rows = [
            _feat(feature_id="1", object_id="naif-301"),
            _feat(feature_id="2", object_id="naif-301"),
            _feat(feature_id="3", object_id="naif-499"),
            _feat(feature_id="4", object_id="naif-499", center_lat=None),
            _feat(feature_id="5", object_id="naif-499", feature_type_code=None),
        ]

        session = MagicMock()
        query_chain = MagicMock()
        session.query.return_value = query_chain
        query_chain.filter.return_value = query_chain
        query_chain.order_by.return_value = query_chain
        query_chain.all.return_value = rows
        query_chain.count.return_value = 0

        by_body = build_nomenclature(session)

        assert set(by_body.keys()) == {"naif-301", "naif-499"}
        assert [f.feature_id for f in by_body["naif-301"]] == ["1", "2"]
        assert [f.feature_id for f in by_body["naif-499"]] == ["3"]

    def test_iau_features_are_by_number_and_the_others_by_importance(
        self, session: Session
    ):
        """The later of two labels of one size covers the other on the map."""
        session.add(Object(id="naif-399", object_type=ObjectType.planet))
        for feature_id, facts in {
            "10": {},
            "9": {},
            "busy": {"source": "gcat", "launches": 9},
            "idle": {"source": "gcat", "launches": 0},
            "also-idle": {"source": "gcat", "launches": 0},
            "a-site": {"source": "telescopes"},
            "large": {"source": "telescopes", "kind": "radio", "aperture_m": 10.0},
            "small": {"source": "telescopes", "kind": "radio", "aperture_m": 4.0},
            "unknown": {"source": "telescopes", "kind": "radio"},
        }.items():
            session.add(_feat(feature_id=feature_id, object_id="naif-399", **facts))
        session.flush()
        order = [f.feature_id for f in build_nomenclature(session)["naif-399"]]
        assert order == [
            *("unknown", "small", "large", "a-site"),
            *("also-idle", "idle", "busy"),
            *("9", "10"),
        ]


class TestWriteFiles:
    def test_writes_positions_per_body(self, tmp_path):
        by_body = {
            "naif-301": [_feat(feature_id="1", name="Tycho")],
            "naif-499": [_feat(feature_id="2", name="Olympus Mons")],
        }
        write_nomenclature_positions(tmp_path, by_body)
        for body_id, feats in by_body.items():
            pos_path = tmp_path / "nomenclature" / "positions" / f"{body_id}.bin.gz"
            assert pos_path.exists()
            buf = gzip.decompress(pos_path.read_bytes())
            assert len(buf) == HEADER_SIZE + len(feats) * RECORD_SIZE

    def test_writes_one_labels_file_per_lang_and_body(self, tmp_path):
        by_body = {
            "naif-301": [_feat(feature_id="1", name="Tycho")],
            "naif-499": [_feat(feature_id="2", name="Olympus Mons")],
        }
        write_nomenclature_labels(tmp_path, by_body, _StubWikidata())
        labels_root = tmp_path / "nomenclature" / "labels"
        for lang in ("en", "fr", "ja", "zh", "ar", "ru"):
            for body_id, feats in by_body.items():
                p = labels_root / lang / f"{body_id}.txt.gz"
                assert p.exists(), f"missing {p}"
                lines = gzip.decompress(p.read_bytes()).decode("utf-8").split("\n")
                assert lines == [f.name for f in feats]

    def test_labels_order_matches_positions_order(self, tmp_path):
        # The whole design hinges on this invariant: lines[i] ↔ position record[i].
        feats = [
            _feat(feature_id="42", name="Tycho"),
            _feat(feature_id="7", name="Copernicus"),
            _feat(feature_id="300", name="Mare Tranquillitatis"),
        ]
        by_body = {"naif-301": feats}
        write_nomenclature_positions(tmp_path, by_body)
        write_nomenclature_labels(tmp_path, by_body, _StubWikidata())

        pos_buf = gzip.decompress(
            (tmp_path / "nomenclature" / "positions" / "naif-301.bin.gz").read_bytes()
        )
        positions_ids: list[int] = []
        for i in range(len(feats)):
            offset = HEADER_SIZE + i * RECORD_SIZE
            (fid,) = struct.unpack("<I", pos_buf[offset : offset + 4])
            positions_ids.append(fid)

        for lang in ("en", "ru"):
            label_path = tmp_path / "nomenclature" / "labels" / lang / "naif-301.txt.gz"
            lines = gzip.decompress(label_path.read_bytes()).decode("utf-8").split("\n")
            assert len(lines) == len(positions_ids)
            # Same iteration order across both writers → join by index is sound.
            for fid, line, f in zip(positions_ids, lines, feats):
                assert fid == f.public_id
                assert line == f.name

    def test_slugs_line_up_with_positions_and_labels(self, tmp_path):
        feats = [
            _feat(feature_id="cape", name="Cape", center_lat=1.0),
            _feat(feature_id="7", name="Seven", center_lat=2.0),
            _feat(feature_id="cape-lc1", name="LC1", center_lat=3.0),
        ]
        by_body = {"naif-399": feats, "naif-301": [_feat()]}
        write_nomenclature_positions(tmp_path, by_body)
        write_nomenclature_labels(tmp_path, by_body, _StubWikidata())
        root = tmp_path / "nomenclature"

        def lines(path: str) -> list[str]:
            return gzip.decompress((root / path).read_bytes()).decode().split("\n")

        buf = gzip.decompress((root / "positions/naif-399.bin.gz").read_bytes())
        lats = [
            struct.unpack_from("<i", buf, HEADER_SIZE + i * RECORD_SIZE + 4)[0] / 1e7
            for i in range(len(feats))
        ]
        rows = zip(lines("slugs/naif-399.txt.gz"), lines("labels/en/naif-399.txt.gz"))
        assert list(zip(rows, lats)) == [
            (("cape", "Cape"), 1.0),
            (("7", "Seven"), 2.0),
            (("cape-lc1", "LC1"), 3.0),
        ]
        assert [p.name for p in (root / "slugs").iterdir()] == ["naif-399.txt.gz"]

    def test_a_body_that_loses_its_slugs_loses_the_file(self, tmp_path):
        write_nomenclature_positions(tmp_path, {"naif-399": [_feat(feature_id="a")]})
        write_nomenclature_positions(tmp_path, {"naif-399": [_feat()]})
        assert not list((tmp_path / "nomenclature" / "slugs").iterdir())

    def test_no_output_when_empty(self, tmp_path):
        write_nomenclature_positions(tmp_path, {})
        write_nomenclature_labels(tmp_path, {}, _StubWikidata())
        assert not (tmp_path / "nomenclature").exists()


class TestBucketKey:
    """feature_bucket_key + hash_bucket"""

    def test_key_format(self):
        assert feature_bucket_key("naif-301", "42") == "naif-301:42"

    def test_hash_bucket_deterministic(self):
        # Frontend reproduces this from the URL, so it must be stable across runs.
        for n in (1, 8, 50, 200):
            assert hash_bucket("naif-301:1234", n) == hash_bucket("naif-301:1234", n)

    def test_hash_bucket_range(self):
        for n in (1, 8, 50, 200):
            for fid in (1, 50, 1000, 999999):
                bucket = hash_bucket(feature_bucket_key("naif-499", str(fid)), n)
                assert 0 <= bucket < n

    def test_features_distribute(self):
        # Dispersion should be near-uniform: not chi-squared exact, but many buckets used.
        n = 50
        used = {
            hash_bucket(feature_bucket_key(f"naif-{body}", str(fid)), n)
            for body in (199, 299, 301, 499, 599)
            for fid in range(200)
        }
        assert len(used) >= n - 5  # allow a few empty buckets


class TestWriteFeatureDetailBundles:
    def test_emits_bucket_files_keyed_correctly(self, tmp_path):
        details = FeatureDetailData()
        details.global_data["naif-301:1"] = {"wikidata_qid": "Q1000036"}
        details.global_data["naif-301:2"] = {"wikidata_qid": "Q9999"}
        details.localized_data["en"]["naif-301:1"] = {"description": "lunar crater"}

        ns = write_feature_detail_bundles(tmp_path, details)

        assert ns["global"] >= 1
        assert ns["en"] >= 1
        for lang in ("ar", "fr", "ja", "ru", "zh"):
            assert ns[lang] == 0

        # Data is sharded across bucket files; reassemble to compare.
        global_dir = tmp_path / "nomenclature" / "details" / "__global__"
        assert global_dir.exists()
        gathered: dict[str, dict] = {}
        for f in global_dir.glob("*.json.gz"):
            gathered.update(orjson.loads(gzip.decompress(f.read_bytes())))
        assert gathered == details.global_data

        en_dir = tmp_path / "nomenclature" / "details" / "en"
        assert en_dir.exists()
        en_gathered: dict[str, dict] = {}
        for f in en_dir.glob("*.json.gz"):
            en_gathered.update(orjson.loads(gzip.decompress(f.read_bytes())))
        assert en_gathered == details.localized_data["en"]

    def test_empty_details_writes_nothing(self, tmp_path):
        ns = write_feature_detail_bundles(tmp_path, FeatureDetailData())
        assert ns["global"] == 0
        for lang in ("ar", "en", "fr", "ja", "ru", "zh"):
            assert ns[lang] == 0
        assert not (tmp_path / "nomenclature" / "details").exists()


class TestFeatureNames:
    """The features that a feature's global lists name, in each language."""

    def test_the_lists_are_named_where_a_language_differs(self):
        out = FeatureDetailData()
        out.global_data["naif-499:1"] = {
            "parent_feature": {"name": "Olympus Mons", "secondary_id": "2"},
            "contains": [{"name": "Karzok", "secondary_id": "3"}],
        }
        lookup = {
            "naif-499": {
                "2": Names("Olympus Mons", {"ja": "オリンポス山"}),
                "3": Names("Karzok"),
            }
        }
        _attach_feature_names(out, lookup)
        assert out.localized_data["ja"]["naif-499:1"] == {
            "feature_names": {"2": "オリンポス山"}
        }
        assert "naif-499:1" not in out.localized_data["fr"]


class TestFeaturesWithSlugs:
    """The details of a site and a pad that a group page stands in for, and of
    a dome and its telescope, which have their own pages."""

    @pytest.fixture
    def details(self, session, monkeypatch) -> FeatureDetailData:
        writer = "space_map_data.export.nomenclature.writer"
        monkeypatch.setattr(f"{writer}.collect_feature_images", lambda _: None)
        monkeypatch.setattr(f"{writer}.load_wikipedia_summaries_for_qid", lambda _: {})
        session.add(Object(id="naif-399", name="Earth", object_type=ObjectType.planet))
        for feature_id, parent, group, qid in (
            ("cape", None, "site-cape", "Q1"),
            ("cape-lc1", "cape", "site-cape", None),
            ("dome", None, None, "Q2"),
            ("dome-one", "dome", None, None),
        ):
            session.add(
                _feat(
                    feature_id=feature_id,
                    object_id="naif-399",
                    source=FeatureSource.gcat,
                    name=feature_id,
                    full_name=f"{feature_id}, long",
                    diameter=None,
                    label_extent_m=2_000,
                    parent_feature_id=parent,
                    group_slug=group,
                    wikidata_qid=qid,
                )
            )
        session.commit()
        items = {
            qid: labelled({"en": name}) | {"descriptions": {"en": "A place"}}
            for qid, name in (("Q1", "The Cape"), ("Q2", "The Dome"))
        }
        entities = EntityStub(items)
        return build_feature_details(
            session, ObjectNames(entities, session), MagicMock()
        )

    def test_a_group_page_stands_in_for_a_feature_without_a_page(self, details):
        assert details.global_data["naif-399:cape"] == {
            "source": "gcat",
            "group": "site-cape",
        }
        assert details.global_data["naif-399:cape-lc1"] == {
            "source": "gcat",
            "group": "site-cape",
            "parent_feature": {
                "name": "The Cape",
                "primary_id": "399",
                "primary_type": "naif",
                "secondary_id": "cape",
                "secondary_type": "feature",
            },
        }

    def test_a_feature_without_a_page_has_only_aliases(self, details):
        localized = details.localized_data["en"]
        assert "naif-399:cape" not in localized
        assert localized["naif-399:cape-lc1"] == {"aliases": ["cape-lc1, long"]}

    def test_a_feature_with_a_page_has_its_item_and_its_children(self, details):
        dome = details.global_data["naif-399:dome"]
        assert "group" not in dome
        assert dome["wikidata_qid"] == "Q2"
        assert [r["secondary_id"] for r in dome["satellite_features"]] == ["dome-one"]
        assert details.localized_data["en"]["naif-399:dome"]["description"] == "A place"


class TestTelescopes:
    """The details of an observatory and of its telescopes."""

    @pytest.fixture
    def details(self, session, monkeypatch) -> FeatureDetailData:
        writer = "space_map_data.export.nomenclature.writer"
        monkeypatch.setattr(f"{writer}.collect_feature_images", lambda _: None)
        monkeypatch.setattr(f"{writer}.load_wikipedia_summaries_for_qid", lambda _: {})
        session.add(Object(id="naif-399", name="Earth", object_type=ObjectType.planet))
        facts = {
            "kind": "optical",
            "aperture_m": 4.0,
            "first_light": "1973-02-27",
            "ended": "2020",
            "under_construction": True,
            "mpc_code": "695",
            "position_source": "openstreetmap",
            "works": [{"title": "A book", "url": "https://example.org"}],
        }
        for feature_id, fields in {
            "peak": {"wikidata_qid": "Q6"},
            "a-small": {"aperture_m": 0.9, "kind": "solar"},
            "b-unknown": {"kind": "radio", "types": ["Q8", "A plain name"]},
            "c-large": facts
            | {
                "wikidata_qid": "Q5",
                "operator_qids": ["Q1", "Q23548", "Q189325", "Q6", "Q404"],
            },
        }.items():
            session.add(
                _feat(
                    feature_id=feature_id,
                    object_id="naif-399",
                    source=FeatureSource.telescopes,
                    name=feature_id,
                    diameter=None,
                    parent_feature_id=None if feature_id == "peak" else "peak",
                    **fields,
                )
            )
        session.commit()
        claims = {
            pid: [
                {
                    "rank": "normal",
                    "mainsnak": {
                        "snaktype": "value",
                        "datavalue": {
                            "type": "quantity",
                            "value": {"amount": amount, "unit": "http://x/entity/Q7"},
                        },
                    },
                }
            ]
            for pid, amount in (("P2044", "+2120"), ("P2046", "+11.4"))
        }
        entities = EntityStub(
            {
                "Q1": labelled({"en": "AURA"}),
                "Q5": labelled({"en": "Mayall"}) | {"claims": claims},
                "Q6": labelled({"en": "Peak"}),
                "Q8": labelled({"en": "model", "fr": "maquette"}),
                "Q23548": labelled({"en": "NASA"}),
                "Q189325": labelled({"en": "JPL"}),
            }
        )
        units = MagicMock(convert=lambda value, unit: {"value": value, "unit": unit})
        return build_feature_details(session, ObjectNames(entities, session), units)

    def test_a_telescope_has_its_facts(self, details):
        entry = details.global_data["naif-399:c-large"]
        assert {key: entry[key] for key in TELESCOPE_FACTS} == {
            "kind": "optical",
            "aperture_m": 4.0,
            "first_light": "1973-02-27",
            "ended": "2020",
            "under_construction": True,
            "mpc_code": "695",
            "position_source": "openstreetmap",
            "works": [{"title": "A book", "url": "https://example.org"}],
        }
        assert "aperture_m" not in details.global_data["naif-399:b-unknown"]

    def test_the_elevation_is_the_only_quantity_of_its_item(self, details):
        assert details.global_data["naif-399:c-large"]["wikidata"] == {
            "elevation": {"value": 2120, "unit": "Q7"}
        }

    def test_the_largest_telescope_of_a_site_is_first(self, details):
        held = details.global_data["naif-399:peak"]["satellite_features"]
        assert [r["secondary_id"] for r in held] == ["c-large", "a-small", "b-unknown"]

    def test_a_type_is_an_item_or_plain_text(self, details):
        types = {
            lang: details.localized_data[lang]["naif-399:b-unknown"]["instance_of"]
            for lang in ("en", "fr", "de")
        }
        plain = {"name": "A plain name"}
        assert types == {
            "en": [{"name": "model"}, plain],
            "fr": [{"name": "maquette"}, plain],
            "de": [plain],
        }

    def test_an_operator_with_a_page_links_to_it(self, details):
        """An agency, a manufacturer, or another place of the list."""
        operators = details.localized_data["en"]["naif-399:c-large"]["operators"]
        assert operators == [
            {"name": "AURA"},
            {"name": "NASA", "primary_type": "group", "primary_id": "org-nasa"},
            {"name": "JPL", "primary_type": "group", "primary_id": "org-jpl"},
            {
                "name": "peak",
                "primary_type": "naif",
                "primary_id": "399",
                "secondary_type": "feature",
                "secondary_id": "peak",
            },
        ]


class TestFocusResolver:
    """A focus target has the name of its page in the language of the ref."""

    def test_a_body_and_a_feature_are_named_in_the_language(self, session):
        session.add(
            Object(
                id="naif-499",
                name="MARS",
                object_type=ObjectType.planet,
                wikidata_qid="Q111",
            )
        )
        session.commit()
        names = ObjectNames(
            EntityStub({"Q111": labelled({"en": "Mars", "ja": "火星"})}), session
        )
        resolver = FocusResolver(
            {"Q111": "naif-499"},
            {"naif-499": {"Q2": ("2", Names("Olympus Mons", {"ja": "オリンポス山"}))}},
            names,
        )
        found = [
            resolver.resolve("Q111", "naif-301", "ja"),
            resolver.resolve("Q111", "naif-301", "fr"),
            resolver.resolve("Q2", "naif-499", "ja"),
        ]
        assert [target.name if target else None for target in found] == [
            "火星",
            "Mars",
            "オリンポス山",
        ]
