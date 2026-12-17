"""Tests for the sky-culture table of the extrasolar export."""

import gzip
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from space_map_data.constants.stars import constellations
from space_map_data.constants.stars import cultures as cultures_table
from space_map_data.export.extrasolar import planets, render, skycultures
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.export.swap import ExportRefused
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.extrasolar import ids
from space_map_data.extrasolar.ids import cell_of
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.tables import EXTENDED_TABLE, POINT_SOURCE
from space_map_data.skycultures import translations
from space_map_data.skycultures.licences import NON_COMMERCIAL, UNDECIDED, combined
from space_map_data.skycultures.translations import Catalogues
from tests.extrasolar.export_registry import (
    cluster,
    galaxy,
    group,
    nebula,
    star,
    write_registry,
)
from tests.extrasolar.test_export import _expected_position

STARS = [
    star(100.0, 20.0, 50.0, name="Gaia star"),
    star(101.0, 21.0, 40.0, gaia=False, name="Hipparcos star"),
    star(102.0, 22.0, 2.0, snr=3, name="No distance"),
    star(103.0, 23.0, 30.0),
]
DEEP_SKY = {"ref": "DSO:M44", "reason": "deep-sky", "designation": "M44"}


def _licence(distribution: str, flags: list[str]) -> dict:
    parts = (
        []
        if distribution == UNDECIDED
        else [{"applies_to": "all", "licence": "CC BY-SA 4.0"}]
    )
    return {"text": "", "parts": parts, "distribution": distribution, "flags": flags}


def _record(dataset: str, key: str, culture: dict, distribution: str = "open") -> dict:
    return {
        "dataset": dataset,
        "key": key,
        "name": key.title(),
        "region": "Europe",
        "subregion": None,
        "source": {"commit": "c1", "path": f"skycultures/{key}"},
        "packaged": True,
        "licence": _licence(
            distribution, [] if distribution == "open" else ["no-licence"]
        ),
        "authors": "By *Some One*, [some@one.test](mailto:some@one.test).",
        "culture": culture,
    }


def write_cultures(
    directory: Path,
    ids: list[int],
    ingest: int = 1,
    deep_sky: Sequence[int] = (),
) -> Path:
    """Matched cultures in the layout of `space-map-ingest --targets skycultures`.
    `deep_sky` are IDs that a last chain of the figure joins to the first star."""
    a, b, c, d = ids
    figure = {
        "id": "CON test A",
        "lines": [[a, b, c], [b, DEEP_SKY, [19.4, -23.8]]]
        + ([[a, *deep_sky]] if deep_sky else []),
        "common_name": {
            "native": "Α",
            "english": "A",
            "pronounce": "a",
            "context": "x",
        },
    }
    asterism = {"id": "AST test B", "lines": [[a, d]], "is_ray_helper": True}
    names = [
        {"object": d, "names": [{"english": "Dee", "references": [1]}]},
        {
            "object": {"ref": "NAME Venus", "reason": "solar-system"},
            "names": [{"english": "V"}],
        },
    ]
    stellarium = _record(
        "stellarium",
        "test",
        {"constellations": [figure], "asterisms": [asterism], "common_names": names},
    )
    bucur = _record(
        "bucur",
        "other",
        {
            "constellations": [
                {
                    "id": "CON other 1",
                    "names": [{"english": "O"}],
                    "lines": [],
                    "IAU": "Ori",
                }
            ]
        },
        UNDECIDED,
    )
    common = _record(
        "stellarium",
        "common_star_names",
        {"common_names": [{"object": a, "names": [{"english": "Ay"}]}]},
    )
    for record in (stellarium, bucur, common):
        path = directory / record["dataset"] / f"{record['key']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record))
    index = {
        "registry_ingest": ingest,
        "commits": {"stellarium": "c1", "bucur": "c2"},
        "cultures": [
            {"file": "stellarium/test.json"},
            {"file": "bucur/other.json"},
        ],
    }
    (directory / "cultures.json").write_text(json.dumps(index))
    return directory


iau_labels = skycultures.iau_labels


@pytest.fixture(autouse=True)
def _no_wikidata(monkeypatch):
    """An export would read the real Wikidata items."""
    monkeypatch.setattr(skycultures, "iau_labels", lambda _: {})
    monkeypatch.setattr(skycultures, "page_labels", lambda _: {})
    monkeypatch.setattr(translations, "load", lambda *_: Catalogues())


@pytest.fixture
def exported(tmp_path, monkeypatch):
    monkeypatch.setattr(skycultures, "AUTHORS", {"test": ("Some One", "Gone Away")})
    built = write_registry(tmp_path / "reg", STARS)
    cultures = write_cultures(tmp_path / "cultures", built.ids)
    out = tmp_path / "out"
    report = export_extrasolar(built.root, out, workers=1, cultures_dir=cultures)
    return ExportReader(out / "v1" / "x"), built.ids, report


class TestCultureFile:
    """Figures index the members; a member has its ID and its tree position."""

    def test_members_figures_and_names(self, exported):
        reader, (a, b, c, d), _ = exported
        content = reader.culture("skycultures/test.json.gz")
        members = content["members"]
        assert [m.get("id") for m in members] == [a, b, c, None, None, d, None]
        assert members[3] == DEEP_SKY
        assert (members[4]["ra_hours"], members[4]["dec"]) == (19.4, -23.8)
        assert members[4]["stand_in"] == skycultures.CULTURE_STARS
        assert members[6] == {"ref": "NAME Venus", "reason": "solar-system"}
        figure, asterism = content["figures"]
        assert figure == {
            "id": "CON test A",
            "kind": "constellation",
            "names": [{"native": "Α", "english": "A", "pronounce": "a"}],
            "lines": [[0, 1, 2], [1, 3, 4]],
        }
        assert asterism["kind"] == "asterism" and asterism["ray_helper"]
        assert asterism["lines"] == [[0, 5]]
        assert content["names"] == [
            {"member": 5, "names": [{"english": "Dee"}]},
            {"member": 6, "names": [{"english": "V"}]},
        ]

    def test_positions_are_the_render_positions(self, exported):
        reader, ids, _ = exported
        members = reader.culture("skycultures/test.json.gz")["members"]
        by_id = {m["id"]: m for m in members if "id" in m}
        for row, id_ in zip(STARS, ids):
            if row["_name"] == "No distance":
                assert "position" not in by_id[id_]
                continue
            position = np.array(by_id[id_]["position"])
            np.testing.assert_allclose(position, _expected_position(row), rtol=1e-12)
            # The rendered star: its node's centre plus the float32 offset.
            name, at = reader.find_render(id_, tuple(position))
            node = reader.node(name)
            info = NodeInfo.of(node)
            drawn = [
                info.centre[k] + float(node.numpy(axis)[at])
                for k, axis in enumerate("xyz")
            ]
            np.testing.assert_allclose(drawn, position, atol=info.half * 2.0**-23)

    def test_positions_equal_the_tree_build_float64(self, tmp_path, exported):
        reader, ids, _ = exported
        members = reader.culture("skycultures/test.json.gz")["members"]
        found = {
            m["id"]: m["position"] for m in members if "id" in m and "position" in m
        }
        assert set(found) == {ids[0], ids[1], ids[3]}
        registry = Registry(tmp_path / "reg")
        with registry.reader():
            hidden = planets.hidden_stars(planets.read_planets(registry))
            for region in sorted({int(region_of(cell_of(i))) for i in found}):
                table = render.region_table(registry, region, hidden)
                rows, _ = render.render_rows(table)
                for at, id_ in enumerate(rows["id"].tolist()):
                    if id_ in found:
                        xyz = [float(rows[axis][at]) for axis in "xyz"]
                        assert found[id_] == xyz


class TestDeepSkyMembers:
    """A deep-sky object of the registry is a member with its ID."""

    def test_mw_draws_a_cluster_and_the_others_stand_in(self, tmp_path):
        built = write_registry(
            tmp_path / "reg",
            STARS,
            clusters=[cluster(130.0, 19.7, 187.0, v=3.7)],
            galaxies=[galaxy(10.7, 41.3, 7.7e5)],
            groups=[group(200.0, 30.0, 1.0e8)],
            nebulae=[nebula(83.8, -5.4, None)],
        )
        deep = [*built.clusters, *built.galaxies, *built.groups, *built.nebulae]
        cultures = write_cultures(tmp_path / "cultures", built.ids, deep_sky=deep)
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=cultures)
        members = ExportReader(out / "v1" / "x").culture("skycultures/test.json.gz")
        by_id = {m["id"]: m for m in members["members"] if "id" in m}
        cluster_, galaxy_, group_, nebula_ = (by_id[i] for i in deep)
        np.testing.assert_allclose(
            cluster_["position"], skycultures._cartesian(130.0, 19.7, 187.0)
        )
        assert "stand_in" not in cluster_
        for member, (ra, dec, pc) in (
            (galaxy_, (10.7, 41.3, 7.7e5)),
            (group_, (200.0, 30.0, 1.0e8)),
        ):
            np.testing.assert_allclose(
                member["position"], skycultures._cartesian(ra, dec, pc)
            )
            assert member["stand_in"] == skycultures.ADOPTED
        assert nebula_["stand_in"] == skycultures.CULTURE_STARS


PLACE = {"ra": 90.0, "dec": 0.0, "distance": 500.0, "source": "hecate"}


class TestStandIns:
    """Members with a direction and no ID."""

    def test_a_catalogue_distance_is_kept(self):
        member = {"ref": "M31", "reason": "deep-sky", "place": PLACE}
        skycultures.place_stand_ins([member])
        assert member["position"] == pytest.approx([0, 500, 0], abs=1e-9)
        assert member["stand_in"] == "hecate"
        assert "place" not in member

    def test_a_place_reads_by_name(self):
        place = {"source": "hecate", "distance": 500.0, "dec": 0.0, "ra": 90.0}
        member = {"ref": "M31", "reason": "deep-sky", "place": place}
        skycultures.place_stand_ins([member])
        assert member["position"] == pytest.approx([0, 500, 0], abs=1e-9)
        assert member["stand_in"] == "hecate"

    def test_other_points_take_the_median_of_the_stars(self):
        star_table = POINT_SOURCE.number
        assert star_table is not None
        stars = [
            {"id": ids.encode(n, star_table, 0), "position": [d, 0.0, 0.0]}
            for n, d in enumerate((1, 3, 9))
        ]
        # A drawn nebula is no star of the median.
        drawn = {"id": ids.encode(0, EXTENDED_TABLE, 0), "position": [400.0, 0, 0]}
        sky = {"ra_hours": 6.0, "dec": 0.0}
        nebula = {
            "ref": "B33",
            "reason": "deep-sky",
            "place": {**PLACE, "distance": None, "source": None},
        }
        # A nebula that `mw` does not draw keeps its ID.
        undrawn = {
            "id": ids.encode(1, EXTENDED_TABLE, 0),
            "place": {**PLACE, "distance": None, "source": None},
        }
        skycultures.place_stand_ins([*stars, drawn, sky, nebula, undrawn])
        for point in (sky, nebula, undrawn):
            assert point["position"] == pytest.approx([0, 3, 0], abs=1e-9)
            assert point["stand_in"] == skycultures.CULTURE_STARS
        assert drawn["position"] == [400.0, 0, 0] and "stand_in" not in drawn

    def test_with_no_star_a_point_stays_unplaced(self):
        sky = {"ra_hours": 6.0, "dec": 0.0}
        skycultures.place_stand_ins([sky])
        assert sky == {"ra_hours": 6.0, "dec": 0.0}

    def test_a_star_with_no_position_and_a_planet_stay_as_they_are(self):
        members = [{"id": 1}, {"ref": "NAME Mars", "reason": "solar-system"}]
        skycultures.place_stand_ins(members)
        assert members == [
            {"id": 1},
            {"ref": "NAME Mars", "reason": "solar-system"},
        ]

    def test_a_stand_in_is_no_star_of_its_figure(self):
        members = [
            {"id": 7, "position": [1.0, 0.0, 0.0]},
            {"ra_hours": 6.0, "dec": 0.0, "position": [0.0, 1.0, 0.0], "stand_in": "x"},
        ]
        assert list(skycultures.figure_star_ids(members, {"lines": [[0, 1]]})) == [7]


class TestMetadata:
    """The table is listed with its token, and each culture with its terms."""

    def test_credits_mark_the_deep_sky_catalogues(self, exported):
        credits = exported[0].metadata["skycultures"]["credits"]
        assert {c["name"] for c in credits if c.get("deep_sky")} == {
            c["name"] for c in skycultures.DEEP_SKY_CREDITS
        }
        assert not all(c.get("deep_sky") for c in credits)

    def test_the_catalogue_credits_carry_no_mark(self, exported):
        assert not any(c.get("deep_sky") for c in exported[0].metadata["credits"])

    def test_a_catalogue_of_both_lists_has_one_source(self, exported):
        """/credits lists each source once, under the heading of its kinds."""
        metadata = exported[0].metadata
        sources = {c["name"]: c["source"] for c in metadata["credits"]}
        shared = [c for c in metadata["skycultures"]["credits"] if c["name"] in sources]
        assert {c["name"] for c in shared} >= {
            "SIMBAD astronomical database",
            skycultures.HECATE["name"],
        }
        assert all(c["source"] == sources[c["name"]] for c in shared)

    def test_index_entry(self, exported):
        reader, _, report = exported
        entry = reader.metadata["skycultures"]
        assert entry["token"] == report["tokens"]["skycultures"]
        assert entry["file"] == "skycultures/{key}.json.gz"
        assert entry["international_names"] == "skycultures/common_star_names.json.gz"
        assert entry["units"] == "pc" and "J2017.5" in entry["frame"]
        test, other = entry["cultures"]
        assert test["file"] == "skycultures/test.json.gz"
        assert test["licence"]["distribution"] == "open"
        assert test["distribution"] == NON_COMMERCIAL
        assert test["credit"]["source"] == (
            "https://github.com/Stellarium/stellarium/tree/c1/skycultures/test"
        )
        assert (test["members"], test["positioned"], test["unresolved"]) == (7, 4, 2)
        assert test["stand_ins"] == 1
        assert other["distribution"] == UNDECIDED
        assert other["flags"] == ["no-licence"]
        assert entry["star_figures"] == "skycultures/stars/{shard}.json.gz"
        assert report["skycultures"]["files"] == 3 + skycultures.STAR_SHARDS

    def test_every_file_has_the_token(self, exported):
        reader, _, _ = exported
        entry = reader.metadata["skycultures"]
        paths = [c["file"] for c in entry["cultures"]] + [entry["international_names"]]
        for path in paths:
            assert reader.culture(path)["token"] == entry["token"]

    def test_rerun_keeps_token_and_bytes(self, tmp_path, exported):
        reader, _, _ = exported
        before = (reader.root / "skycultures/test.json.gz").read_bytes()
        cultures = tmp_path / "cultures"
        export_extrasolar(
            tmp_path / "reg", tmp_path / "out", workers=1, cultures_dir=cultures
        )
        again = ExportReader(tmp_path / "out" / "v1" / "x")
        assert (
            again.metadata["skycultures"]["token"]
            == reader.metadata["skycultures"]["token"]
        )
        assert (again.root / "skycultures/test.json.gz").read_bytes() == before
        assert gzip.decompress(before).endswith(b"\n")


class TestCredit:
    """A culture's credit names its authors as plain text."""

    def test_names_only_and_only_those_in_the_section(self, exported, caplog):
        reader, _, _ = exported
        test, other = reader.metadata["skycultures"]["cultures"]
        assert test["credit"]["authors"] == ["Some One"]
        assert "attribution" not in test["credit"]
        assert "authors" not in other["credit"]
        setup = caplog.get_records("setup")
        assert any("'Gone Away' is not in" in r.getMessage() for r in setup)

    def test_a_name_missing_from_the_section_is_logged(self, caplog):
        record = {"dataset": "stellarium", "key": "test", "authors": "Ra&#250;l Pé"}
        with caplog.at_level("WARNING"):
            names = skycultures.authors(record)
        assert names == []
        assert "no author names" in caplog.text

    def test_entities_spacing_and_case_do_not_matter(self, monkeypatch):
        monkeypatch.setattr(skycultures, "AUTHORS", {"x": ("Raúl Pérez", "Yang Bo")})
        record = {
            "dataset": "stellarium",
            "key": "x",
            "authors": "**Ra&#250;l Pérez**: [mail](mailto:a@b.c), Dr. YANG  Bo",
        }
        assert skycultures.authors(record) == ["Raúl Pérez", "Yang Bo"]


def _figures(*names_and_lines) -> dict:
    return {
        "constellations": [
            {"id": f"CON {i}", "names": [{"english": name}], "lines": lines}
            for i, (name, lines) in enumerate(names_and_lines)
        ]
    }


STELLARIUM_FIGURES = _figures(("Net", [[1, 2, 3, 4]]), ("Bird", [[5, 6, 7]]))


class TestSelect:
    """One directory: Stellarium wins a key, and Bucur's copies are left out."""

    def test_stellarium_wins_a_key_in_any_case(self):
        records = [
            _record("stellarium", "anutan", STELLARIUM_FIGURES),
            _record("bucur", "Anutan", _figures(("Other", [[8, 9]]))),
            _record("bucur", "common_star_names", _figures(("Other", [[8, 9]]))),
        ]
        kept, left_out = skycultures.select(records)
        assert [(r["dataset"], r["key"]) for r in kept] == [("stellarium", "anutan")]
        assert left_out == [
            "bucur/Anutan: Stellarium has the key Anutan",
            "bucur/common_star_names: Stellarium has the key common_star_names",
        ]

    def test_a_copy_under_another_key_is_left_out(self):
        copy = _figures(("Net", [[1, 2, 3, 4]]), ("bird", [[5, 6], [6, 7]]))
        records = [
            _record("stellarium", "anutan", STELLARIUM_FIGURES),
            _record("bucur", "anuta", copy),
        ]
        kept, left_out = skycultures.select(records)
        assert [r["key"] for r in kept] == ["anutan"]
        assert left_out == [
            (
                "bucur/anuta: a copy of stellarium/anutan, sharing 1.00 of the"
                " segments and 1.00 of the figure names"
            )
        ]

    def test_a_culture_that_adds_figures_is_kept(self):
        more = _figures(
            ("Net", [[1, 2, 3, 4]]),
            ("Bird", [[5, 6, 7]]),
            ("Canoe", [[10, 11, 12, 13, 14, 15]]),
            ("Shark", [[16, 17, 18, 19]]),
        )
        records = [
            _record("stellarium", "anutan", STELLARIUM_FIGURES),
            _record("bucur", "anuta", more),
        ]
        shared_segments, shared_names = skycultures.same_culture(records[1], records[0])
        assert shared_segments < skycultures.SAME_SEGMENTS <= shared_names
        assert [r["key"] for r in skycultures.select(records)[0]] == ["anutan", "anuta"]

    def test_the_same_lines_under_other_names_are_kept(self):
        renamed = _figures(("Fish", [[1, 2, 3, 4]]), ("Spear", [[5, 6, 7]]))
        records = [
            _record("stellarium", "anutan", STELLARIUM_FIGURES),
            _record("bucur", "other", renamed),
        ]
        assert skycultures.same_culture(records[1], records[0]) == (1.0, 0.0)
        assert len(skycultures.select(records)[0]) == 2

    def test_the_export_leaves_them_out_and_reports_them(self, tmp_path):
        built = write_registry(tmp_path / "reg", STARS)
        cultures = write_cultures(tmp_path / "cultures", built.ids)
        twin = json.loads((cultures / "stellarium" / "test.json").read_text())
        twin |= {"dataset": "bucur", "key": "Test"}
        (cultures / "bucur" / "Test.json").write_text(json.dumps(twin))
        index = json.loads((cultures / "cultures.json").read_text())
        index["cultures"].append({"file": "bucur/Test.json"})
        (cultures / "cultures.json").write_text(json.dumps(index))
        out = tmp_path / "out"
        report = export_extrasolar(built.root, out, workers=1, cultures_dir=cultures)
        entry = ExportReader(out / "v1" / "x").metadata["skycultures"]
        assert [c["key"] for c in entry["cultures"]] == ["test", "other"]
        assert report["skycultures_left_out"] == [
            "bucur/Test: Stellarium has the key Test"
        ]
        assert sorted(p.name for p in (out / "v1/x/skycultures").glob("*.gz")) == [
            "common_star_names.json.gz",
            "other.json.gz",
            "test.json.gz",
        ]


class TestChecks:
    """Cultures of another registry ingest are refused; none is no table."""

    def test_another_ingest_is_refused(self, tmp_path):
        built = write_registry(tmp_path / "reg", STARS)
        cultures = write_cultures(tmp_path / "cultures", built.ids, ingest=2)
        with pytest.raises(ExportRefused, match="--targets skycultures"):
            export_extrasolar(
                built.root, tmp_path / "out", workers=1, cultures_dir=cultures
            )

    def test_no_matched_cultures_gives_no_table(self, tmp_path):
        built = write_registry(tmp_path / "reg", STARS)
        report = export_extrasolar(built.root, tmp_path / "out", workers=1)
        meta = ExportReader(tmp_path / "out" / "v1" / "x").metadata
        assert "skycultures" not in meta
        assert report["skycultures"]["files"] == 0


class TestCombined:
    """The tier of a file is the strictest of the culture and Gaia."""

    def test_ladder(self):
        assert combined("open", NON_COMMERCIAL) == NON_COMMERCIAL
        assert combined("site-only", NON_COMMERCIAL) == "site-only"
        assert combined(UNDECIDED, NON_COMMERCIAL) == UNDECIDED


IAU_LABELS = {"bootes": {"en": "Boötes", "fr": "Bouvier"}}


class TestIauConstellations:
    """The modern cultures name their figures as the IAU constellations."""

    def _laid_out(self, key: str) -> dict:
        culture = {
            "constellations": [
                {
                    "id": f"CON {key} Boo",
                    "lines": [[1, 2]],
                    "common_name": {"native": "Boötes"},
                },
                {
                    "id": f"CON {key} Xxx",
                    "lines": [[3, 4]],
                    "common_name": {"native": "Unknown"},
                },
            ],
            "asterisms": [{"id": f"AST {key} Yyy", "lines": [[1, 3]]}],
        }
        record = _record("stellarium", key, culture)
        content, _ = skycultures.layout(record, skycultures.Naming(IAU_LABELS))
        return content

    def test_a_modern_constellation_has_its_abbreviation_and_labels(self):
        boo, *_ = self._laid_out("modern_iau")["figures"]
        assert boo["iau"] == "Boo"
        assert boo["labels"] == {"en": "Boötes", "fr": "Bouvier"}
        assert boo["page"] == "sky-bootes"

    def test_a_constellation_with_no_label_keeps_its_abbreviation(self):
        _, unknown, _ = self._laid_out("modern_iau")["figures"]
        assert unknown["iau"] == "Xxx"
        assert "labels" not in unknown

    def test_an_asterism_is_no_iau_constellation(self):
        *_, asterism = self._laid_out("modern")["figures"]
        assert "iau" not in asterism

    def test_another_culture_gets_neither(self):
        boo, *_ = self._laid_out("romanian")["figures"]
        assert "iau" not in boo
        assert "labels" not in boo
        assert "page" not in boo

    def test_modern_chinese_is_the_88_with_labels(self):
        boo, *_ = self._laid_out("modern_chinese")["figures"]
        assert boo["iau"] == "Boo"
        assert boo["labels"]["fr"] == "Bouvier"

    def test_journey_to_the_west_has_figures_of_its_own(self):
        boo, *_ = self._laid_out("modern_journey_to_the_west")["figures"]
        assert "iau" not in boo
        assert "labels" not in boo

    @pytest.mark.parametrize(
        ("name", "slug"),
        [("Boötes", "bootes"), ("Canes Venatici", "canes-venatici"), ("Ara", "ara")],
    )
    def test_each_form_of_latin_name_is_a_table_key(self, name, slug):
        assert skycultures.iau_slug(name) == slug
        assert slug in skycultures.MODERN_IAU_CONSTELLATIONS

    def test_iau_labels_reads_each_site_language(self):
        class Items(WikidataEntityCache):
            def __init__(self) -> None:
                pass

            def get_referenced(self, qid):
                if qid != skycultures.MODERN_IAU_CONSTELLATIONS["orion"][0]:
                    return None
                return {"labels": {"en": "Orion", "it": "Orione"}}

        labels = iau_labels(Items())
        assert list(labels) == ["orion"]
        assert labels["orion"]["it"] == "Orione"
        assert labels["orion"]["de"] == "Orion"

    def test_each_iau_constellation_has_a_polish_name(self):
        names = skycultures.POLISH_CONSTELLATION_NAMES
        assert set(names) == set(skycultures.MODERN_IAU_CONSTELLATIONS)


class Named(WikidataEntityCache):
    def __init__(self, labels: dict[str, str]) -> None:
        self.labels = labels

    def get_referenced(self, qid):
        return {"labels": self.labels}


class TestPickerTable:
    """The table of the culture picker, which is kept by hand."""

    def test_each_culture_is_in_a_region_or_left_out(self):
        regions = cultures_table.SKY_CULTURE_REGIONS
        picked = [key for group in regions.values() for key in group]
        assert len(regions) == 18
        assert len(picked) == len(set(picked)) == 96
        assert not set(picked) & cultures_table.UNPICKED_SKY_CULTURES

    def test_each_name_is_a_page_of_the_tables(self):
        assert cultures_table.sky_culture_name_qids()

    def test_a_culture_left_out_has_no_group(self):
        assert skycultures.culture_group("modern_st") is None
        assert skycultures.culture_group("modern_chinese") == "modern"

    def test_a_culture_outside_the_table_is_logged(self, caplog):
        assert skycultures.culture_group("new_key") is None
        assert "new_key" in caplog.text


class TestCultureLabels:
    """The name of a culture in the reader's language."""

    def test_a_title_note_goes_and_the_case_comes_up(self):
        labels = skycultures.culture_labels(
            "gond", "Gond", Named({"fr": "gonds (peuple)", "en": "Gondi people"})
        )
        assert labels == {"fr": "Gonds"}

    def test_an_edition_stays_as_published(self):
        labels = skycultures.culture_labels(
            "greek_almagest", "Greek (Almagest)", Named({"fr": "Grecs"})
        )
        assert labels == {"fr": "Grecs (Almagest)"}

    def test_a_fix_wins_over_wikidata(self):
        labels = skycultures.culture_labels(
            "sami", "Sami", Named({"es": "imperio lapón"})
        )
        assert labels["es"] == "Samis"

    def test_no_match_keeps_the_english_name(self):
        assert skycultures.culture_labels("dien", "Dien", Named({"fr": "x"})) == {}

    def test_a_label_equal_to_the_name_is_left_out(self):
        assert skycultures.culture_labels("gond", "Gond", Named({"de": "Gond"})) == {}

    def test_the_table_fills_a_gap(self):
        labels = skycultures.culture_labels("modern_iau", "Modern (IAU)", Named({}))
        assert labels["pt"] == "Moderna (UAI)"

    def test_stellarium_wins_over_wikidata(self):
        labels = skycultures.culture_labels(
            "gond", "Gond", Named({"fr": "Gonds", "de": "Gondi"}), {"gond": {"fr": "x"}}
        )
        assert labels == {"fr": "x", "de": "Gondi"}

    def test_an_edition_reads_the_culture_it_belongs_to(self):
        labels = skycultures.culture_labels(
            "chinese_xianglin",
            "Chinese Xianglin Star Chart",
            Named({"fr": "Chinois", "de": "Chinesen"}),
            {"chinese": {"fr": "Chinoise"}},
        )
        assert labels["fr"] == "Chinoise (Xianglin)"
        assert labels["de"] == "Chinesen (Xianglin)"

    def test_the_novel_follows_the_word_for_modern(self):
        labels = skycultures.culture_labels(
            "modern_journey_to_the_west",
            "Modern (Journey to the West)",
            Named({"ja": "西遊記", "de": "Die Reise"}),
        )
        assert labels == {"ja": "現代 (西遊記)"}


class TestTranslatedCultures:
    """Stellarium's names of its cultures."""

    def _names(self, key: str, name: str, value: str) -> dict:
        record = _record("stellarium", key, {})
        record["name"] = name
        catalogue = Catalogues({"fr": {(None, name): value}})
        return skycultures.translated_cultures([record], catalogue)[key]

    def test_a_value_is_cleaned(self):
        assert self._names("x", "X", " grecque. ") == {"fr": "Grecque"}

    def test_a_fix_wins(self):
        assert self._names("norse", "Norse", "Scandinave")["fr"] == "Norrois"

    def test_a_value_left_out_is_gone(self):
        names = skycultures.translated_cultures(
            [{**_record("stellarium", "boorong", {}), "name": "Boorong"}],
            Catalogues({"it": {(None, "Boorong"): "Aborigeni"}}),
        )
        assert names["boorong"] == {}

    def test_bucur_has_none(self):
        assert (
            skycultures.translated_cultures([_record("bucur", "x", {})], Catalogues())
            == {}
        )


class TestFigureNames:
    """Stellarium's names of figures, and the pages of the figures."""

    naming = skycultures.Naming(
        {"orion": {"en": "Orion", "fr": "Orion FR"}},
        {"horn": {"en": "Horn", "zh": "角宿", "fr": "Corne WD", "de": "Horn DE"}},
        Catalogues(
            {
                "fr": {(None, "Net"): "Filet", (None, "Horn"): "Corne"},
                "zh": {(None, "Other"): "毕宿"},
                "de": {("ctx", "Net"): "Netz"},
            }
        ),
    )

    def _figure(self, key, name, dataset="stellarium", flags=(), **figure) -> dict:
        record = _record(dataset, key, {"constellations": [{"lines": [], **figure}]})
        record["licence"]["flags"] = list(flags)
        return skycultures.layout({**record}, self.naming)[0]["figures"][0] | {
            "name": name
        }

    def _named(self, key, name, **rest) -> dict:
        record_rest = {k: rest.pop(k) for k in ("dataset", "flags") if k in rest}
        return self._figure(
            key, name, common_name=name, id=rest.pop("id", "CON x 1"), **record_rest
        )

    def test_a_figure_reads_the_entry_of_its_context(self):
        figure = self._named("anutan", {"english": "Net", "context": "ctx"})
        assert figure["labels"] == {"de": "Netz"}

    def test_a_context_does_not_fall_back_on_the_plain_entry(self):
        figure = self._named("anutan", {"english": "Horn", "context": "ctx"})
        assert "labels" not in figure

    def test_a_value_equal_to_a_native_name_is_left_out(self):
        figure = self._named("anutan", {"english": "Other", "native": "毕宿"})
        assert "labels" not in figure

    @pytest.mark.parametrize("flag", ["no-derivatives", "no-licence", "tk-labels"])
    def test_a_culture_with_terms_stays_untranslated(self, flag):
        figure = self._named("anutan", {"english": "Net"}, flags=[flag])
        assert "labels" not in figure

    def test_bucur_has_no_translations(self):
        figure = self._named("gond", {"english": "Net"}, dataset="bucur")
        assert "labels" not in figure

    def test_a_page_fills_a_gap_and_keeps_its_native_name(self):
        figure = self._named(
            "chinese", {"english": "Horn", "native": "角宿"}, id="CON chinese 009"
        )
        assert figure["page"] == "sky-horn"
        assert figure["labels"] == {"zh": "角宿", "fr": "Corne", "de": "Horn DE"}

    def test_a_page_stays_on_a_culture_with_no_translations(self):
        figure = self._named(
            "chinese",
            {"english": "Horn"},
            id="CON chinese 009",
            flags=["no-derivatives"],
        )
        assert figure["labels"]["fr"] == "Corne WD"

    def test_a_misnumbered_figure_goes_by_its_name(self):
        figure = self._named("japanese", {"english": "Tail"}, id="CON japanese 05A")
        assert figure["page"] == "sky-tail"

    @pytest.mark.parametrize("english", ["Orion", "Orion (eq)"])
    def test_a_chart_of_french_figures_links_by_latin_name(self, english):
        figure = self._named(
            "dien", {"english": english, "native": "x"}, dataset="bucur"
        )
        assert figure["page"] == "sky-orion"
        assert figure["labels"]["fr"] == "Orion FR"

    def test_another_name_in_such_a_chart_has_no_page(self):
        figure = self._named("nicobars", {"english": "Orion"}, dataset="bucur")
        assert "page" not in figure


class TestSkyFigurePages:
    """Each QID with figures, and the tables they read."""

    def test_each_mansion_is_in_nine_cultures(self):
        pages = constellations.sky_figure_pages()
        for key in (
            *constellations.CHINESE_NUMBERED,
            *constellations.CHINESE_CHART_EDITIONS,
        ):
            assert len(set(pages[key].values())) == 28

    def test_each_nakshatra_is_in_both_indian_cultures(self):
        pages = constellations.sky_figure_pages()
        assert len(set(pages["indian"].values())) == 27
        assert len(set(pages["indian_nakshatras"].values())) == 27

    def test_each_page_has_a_culture_and_a_qid(self):
        pages = constellations.sky_constellation_pages()
        assert len(pages) == 88 + 28 + 27 + 5
        assert set(constellations.SKY_PAGE_CULTURES) <= set(pages)

    def test_a_symbol_with_no_figure_has_no_page(self):
        assert "azure-dragon" not in constellations.sky_constellation_pages()

    def test_slugs_do_not_meet(self):
        tables = constellations.CONSTELLATION_PAGES.values()
        assert sum(map(len, tables)) == len({s for t in tables for s in t})


def test_a_star_shard_lists_each_figure_of_a_star_by_culture():
    star_id = 2 * skycultures.STAR_SHARDS + 5
    contents = [
        {
            "key": "modern_iau",
            "members": [
                {"id": star_id},
                {"id": 1},
                {"ref": "M 42", "reason": "deep-sky"},
            ],
            "figures": [
                {
                    "names": [{"native": "Orion", "IPA": "x"}],
                    "labels": {"fr": "Orion"},
                    "page": "sky-orion",
                    "slug": "Ori",
                    "lines": [[0, 1], [1, 2]],
                },
                {"names": [], "lines": [[0, 1]], "ray_helper": True},
            ],
        },
        {
            "key": "aztec",
            "members": [{"id": star_id}],
            "figures": [{"names": [{"english": "Fire"}], "lines": [], "group": [0]}],
        },
    ]
    shards = skycultures.star_shards(contents)
    assert len(shards) == skycultures.STAR_SHARDS
    assert shards[5]["stars"][str(star_id)] == {
        "modern_iau": [
            {
                "names": [{"native": "Orion"}],
                "labels": {"fr": "Orion"},
                "slug": "Ori",
            }
        ],
        "aztec": [{"names": [{"english": "Fire"}]}],
    }
    assert list(shards[1]["stars"]) == ["1"]


class TestFigureSlugs:
    """The URL segment of a figure."""

    def test_is_the_last_word_of_the_id(self):
        assert skycultures.figure_slug("CON modern_iau And", "constellation") == "And"
        assert skycultures.figure_slug("CON Ava Guarani 001", "constellation") == "001"

    def test_an_asterism_keeps_apart_from_its_constellation(self):
        assert skycultures.figure_slug("AST indian Puṣ", "asterism") == "ast-Pus"

    def test_keeps_only_what_a_url_needs_no_escape_for(self):
        assert skycultures.figure_slug("CON indian R̥kṣa", "constellation") == "Rksa"

    def test_a_repeated_id_takes_a_number_in_the_order_of_the_source(self):
        figures = [
            {"id": "CON japanese 05A", "kind": "constellation"},
            {"id": "CON japanese 05A", "kind": "constellation"},
        ]
        skycultures.set_figure_slugs("japanese", figures)
        assert [figure["slug"] for figure in figures] == ["05A", "05A-2"]

    def test_a_ray_helper_has_no_page(self):
        figure = {"id": "CON maya 1", "kind": "constellation", "ray_helper": True}
        skycultures.set_figure_slugs("maya", [figure])
        assert "slug" not in figure

    def test_a_culture_out_of_the_picker_keeps_the_pages_it_is_home_to(self):
        home = {
            "id": "CON modern QuM",
            "kind": "constellation",
            "page": "sky-quadrans-muralis",
        }
        iau = {"id": "CON modern Ori", "kind": "constellation", "page": "sky-orion"}
        own = {"id": "CON modern Xxx", "kind": "constellation"}
        skycultures.set_figure_slugs("modern", [home, iau, own])
        assert home["slug"] == "QuM"
        assert "slug" not in iau
        assert "slug" not in own


class TestFigureText:
    """The dataset's text on a figure."""

    def _figure(self, licence: dict) -> dict:
        record = {"dataset": "bucur", "key": "anuta", "licence": licence}
        figure = {"id": "CON Anuta 001", "description": "A bamboo pole."}
        return skycultures._figure(
            record,
            figure,
            "constellation",
            skycultures.Members(),
            skycultures.Naming({}),
            {},
        )

    def test_travels_as_it_is(self):
        figure = self._figure({"distribution": "open", "flags": []})
        assert figure["description"] == "A bamboo pole."

    def test_a_no_derivatives_text_stays(self):
        figure = self._figure({"distribution": "open", "flags": ["no-derivatives"]})
        assert figure["description"] == "A bamboo pole."

    def test_no_licence_or_labels_give_no_text(self):
        for flag in ("no-licence", "tk-labels"):
            figure = self._figure({"distribution": "open", "flags": [flag]})
            assert "description" not in figure
