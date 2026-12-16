"""Tests for the name trees `mw/label` and `gx/label` of the extrasolar
export: the ranks, one row per named system, the rows of rank name that each
render node gives, the node quota and the files."""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.export.extrasolar import build, container, labels, render
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.extrasolar.tables import LVG
from tests.extrasolar.export_registry import cluster, galaxy, write_registry
from tests.extrasolar.test_export_systems import SYSTEMS, _stars

NONE = labels.NO_RANK
NAME = labels.RANK_NAME


def _ranks(rows: Sequence[tuple[str | None, str | None, bool | None]]) -> list[int]:
    table = pa.table(
        {
            "name": pa.array([r[0] for r in rows], pa.string()),
            "name_source": pa.array([r[1] for r in rows], pa.string()),
            "object": pa.array([r[2] for r in rows], pa.bool_()),
        }
    )
    return labels.ranks(table).tolist()


class TestRanks:
    def test_an_iau_name_ranks_above_an_object_entry(self):
        rows = [("Sirius", "iau-wgsn", True), ("Gliese 105", "wikidata", True)]
        assert _ranks(rows) == [labels.RANK_IAU, labels.RANK_OBJECT]

    def test_a_name_with_no_object_entry_or_iau_name_has_rank_name(self):
        rows = [
            ("V1376 Tauri", "simbad", False),
            ("Kepler-22", "nasa-exoplanet-archive", None),
            (None, None, True),
        ]
        assert _ranks(rows) == [NAME, NAME, NONE]

    @pytest.mark.parametrize(
        "name",
        [
            "HD 12345",
            "HIP 7",
            "Gaia DR3 123456",
            "2MASS J01410321+1804502",
            "2MASX J02575976+0013437",
            "PGC 2557",
            "LEDA 1170997",
            "SDSS J025832.27+004823.0",
            "WISEA J030035.31+001751.0",
            "TYC 198-493-1",
        ],
    )
    def test_a_catalogue_number_has_rank_name_at_most(self, name):
        rows = [(name, "iau-wgsn", True), (name, "wikidata", True), (name, None, None)]
        assert _ranks(rows) == [NAME] * 3

    @pytest.mark.parametrize(
        "name", ["NGC 224", "Kepler-22", "Gliese 581", "HR Ceti", "Messier 31"]
    )
    def test_an_object_keeps_a_designation_that_is_no_survey_number(self, name):
        assert _ranks([(name, "wikidata", True)]) == [labels.RANK_OBJECT]


def _drawn(rows: list[tuple]) -> dict[str, np.ndarray]:
    """`region_names` rows from (id, own rank, root, range), with the render
    node last where it is not 0."""
    rows = [(*r, 0) if len(r) == 4 else r for r in rows]
    ids, own, root, ranges, node = zip(*rows, strict=True)
    return {
        "id": np.array(ids, np.int64),
        "own": np.array(own, np.int8),
        "root": np.array(root, np.int64),
        "range": np.array(ranges, np.float32),
        "node": np.array(node, np.int32),
    }


def _select(
    rows, named: dict[int, int], roots=(), count: int = 8, names=None
) -> list[tuple]:
    """(member, ID, rank) of each row that `select` keeps, with True last
    where an IAU member gives its system's row. From the rank of each named
    ID, the roots that name their systems and the names by ID ("star <ID>"
    where `names` has none)."""
    keys = np.array(sorted(named), np.int64)
    values = np.array([named[k] for k in keys.tolist()], np.int8)
    names = names or {}
    texts = pa.array([names.get(k, f"star {k}") for k in keys.tolist()])
    system = np.isin(keys, np.array(roots, np.int64))
    drawn = _drawn(rows)
    index, label, rank, member = labels.select(
        drawn, keys, values, texts, system, count
    )
    rows = zip(drawn["id"][index].tolist(), label.tolist(), rank.tolist(), strict=True)
    return [(*row, True) if m else row for row, m in zip(rows, member, strict=True)]


ROOT = 100
NO = labels.NO_SYSTEM
IAU = labels.RANK_IAU
OBJECT = labels.RANK_OBJECT


class TestSelect:
    def test_a_ranked_root_names_its_system_on_its_brightest_member(self):
        rows = [(1, OBJECT, ROOT, 5.0), (2, NAME, ROOT, 9.0), (3, OBJECT, ROOT, 1.0)]
        named = {ROOT: OBJECT, 1: OBJECT, 3: OBJECT}
        assert _select(rows, named, [ROOT]) == [(2, ROOT, OBJECT)]

    def test_a_named_root_takes_the_rank_of_a_ranked_member(self):
        rows = [(1, OBJECT, ROOT, 5.0), (2, NAME, ROOT, 9.0)]
        named = {ROOT: NAME, 1: OBJECT}
        assert _select(rows, named, [ROOT]) == [(2, ROOT, OBJECT)]

    def test_a_named_root_with_no_ranked_member_has_rank_name(self):
        rows = [(1, NAME, ROOT, 5.0), (2, NONE, ROOT, 9.0)]
        assert _select(rows, {ROOT: NAME, 1: NAME}, [ROOT]) == [(2, ROOT, NAME)]

    def test_a_tie_in_range_goes_to_the_lowest_id(self):
        rows = [(7, NAME, ROOT, 9.0), (4, NAME, ROOT, 9.0)]
        assert _select(rows, {ROOT: IAU}, [ROOT]) == [(4, ROOT, IAU)]

    def test_alpha_centauri_keeps_its_name_over_three_iau_members(self):
        rows = [(1, IAU, ROOT, 9.0), (2, IAU, ROOT, 5.0), (3, IAU, ROOT, 1.0)]
        names = {
            ROOT: "Alpha Centauri",
            1: "Rigil Kentaurus",
            2: "Toliman",
            3: "Proxima Centauri",
        }
        named = {ROOT: OBJECT, 1: IAU, 2: IAU, 3: IAU}
        assert _select(rows, named, [ROOT], names=names) == [(1, ROOT, IAU)]

    def test_acrux_names_alpha_crucis_with_its_own_id(self):
        rows = [(1, IAU, ROOT, 9.0), (2, OBJECT, ROOT, 8.0)]
        names = {ROOT: "Alpha Crucis", 1: "Acrux", 2: "Alpha Crucis B"}
        named = {ROOT: OBJECT, 1: IAU, 2: OBJECT}
        assert _select(rows, named, [ROOT], names=names) == [(1, 1, IAU, True)]

    def test_a_fainter_iau_member_names_its_system_at_its_own_place(self):
        rows = [(1, NAME, ROOT, 9.0), (2, IAU, ROOT, 5.0)]
        names = {ROOT: "Atakoraka", 1: "Gaia DR4 1", 2: "Atakoraka"}
        named = {ROOT: NAME, 1: NAME, 2: IAU}
        assert _select(rows, named, [ROOT], names=names) == [(2, ROOT, IAU, True)]

    def test_a_root_with_its_brightest_members_name_keeps_its_id(self):
        rows = [(1, IAU, ROOT, 9.0), (2, OBJECT, ROOT, 2.0)]
        names = {ROOT: "Sirius", 1: "Sirius", 2: "Sirius B"}
        named = {ROOT: OBJECT, 1: IAU, 2: OBJECT}
        assert _select(rows, named, [ROOT], names=names) == [(1, ROOT, IAU, True)]

    def test_a_root_with_a_fainter_members_name_shows_the_brightest(self):
        rows = [(1, IAU, ROOT, 9.0), (2, IAU, ROOT, 3.0)]
        names = {ROOT: "Heka", 1: "Meissa", 2: "Heka"}
        named = {ROOT: NAME, 1: IAU, 2: IAU}
        assert _select(rows, named, [ROOT], names=names) == [(1, 1, IAU, True)]

    def test_members_of_a_root_that_names_no_system_keep_their_own_names(self):
        rows = [(1, IAU, ROOT, 5.0), (2, NONE, ROOT, 9.0), (3, OBJECT, ROOT, 1.0)]
        named = {ROOT: NAME, 1: IAU, 3: OBJECT}
        assert _select(rows, named) == [(1, 1, IAU), (3, 3, OBJECT)]

    def test_a_star_in_no_system_keeps_its_own_name(self):
        rows = [(1, OBJECT, NO, 5.0), (2, NONE, NO, 9.0)]
        assert _select(rows, {1: OBJECT}) == [(1, 1, OBJECT)]

    def test_a_render_node_keeps_its_brightest_rows_of_rank_name(self):
        rows = [
            (1, NAME, NO, 5.0, 0),
            (2, NAME, NO, 9.0, 0),
            (3, NAME, NO, 7.0, 0),
            (4, NAME, NO, 1.0, 1),
            (5, OBJECT, NO, 0.5, 0),
        ]
        named = {i: rank for i, rank, *_ in rows}
        assert _select(rows, named, count=2) == [
            (2, 2, NAME),
            (3, 3, NAME),
            (4, 4, NAME),
            (5, 5, OBJECT),
        ]

    def test_a_system_of_rank_name_counts_once_in_the_node_of_its_row(self):
        rows = [
            (1, NAME, ROOT, 9.0, 0),
            (2, NAME, ROOT, 8.0, 1),
            (3, NAME, NO, 7.0, 0),
            (4, NAME, NO, 6.0, 1),
        ]
        named = {ROOT: NAME, 1: NAME, 2: NAME, 3: NAME, 4: NAME}
        assert _select(rows, named, [ROOT], count=1) == [
            (1, ROOT, NAME),
            (4, 4, NAME),
        ]


class TestBrightest:
    def test_each_node_keeps_its_largest_ranges_then_lowest_ids(self):
        node = np.array([0, 0, 0, 1, 1], np.int32)
        ranges = np.array([1.0, 3.0, 3.0, 2.0, 5.0], np.float32)
        ids = np.array([10, 12, 11, 13, 14], np.int64)
        assert labels.brightest(node, ranges, ids, 1).tolist() == [
            False,
            False,
            True,
            False,
            True,
        ]

    def test_no_rows(self):
        empty = np.zeros(0, np.int64)
        assert labels.brightest(empty, empty, empty, 3).size == 0


def _write_drawn(scratch, region: int, rows: dict[str, Any]) -> None:
    path = labels.drawn_file(scratch, region)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **{name: rows[name] for name in labels.DRAWN})


def test_a_node_keeps_its_quota_of_the_largest_ranges(tmp_path):
    tree = replace(labels.MW_TREE, rows_per_node=2)
    scratch, names = tmp_path / "scratch", tmp_path / "names"
    names.mkdir()
    ids = np.arange(1, 6, dtype=np.int64)
    rows = {
        "id": ids,
        "own": np.full(5, labels.RANK_OBJECT, np.int8),
        "root": np.full(5, NO, np.int64),
        "x": np.array([1.0, 2.0, -3.0, 4.0, 5.0]),
        "y": np.array([1.0, -2.0, 3.0, 4.0, -5.0]),
        "z": np.array([1.0, 2.0, 3.0, -4.0, 5.0]),
        "range": np.array([10.0, 50.0, 30.0, 40.0, 20.0], np.float32),
        "size": np.array([0.0, 2.5, 0.0, 0.0, 0.0], np.float32),
        "class": np.full(5, render.CLASS_STAR, np.uint8),
        "node": np.zeros(5, np.int32),
    }
    _write_drawn(scratch, 3, rows)
    pq.write_table(
        pa.table(
            {
                "id": pa.array(ids),
                "rank": pa.array(np.full(5, labels.RANK_OBJECT, np.int8)),
                "name": pa.array([f"star {i}" for i in ids.tolist()]),
                "names_system": pa.array(np.zeros(5, bool)),
            }
        ),
        labels.names_file(names, 3),
    )
    regions, counts = labels.write_rows(tree, scratch, names, dict(render.CLASSES))
    assert counts["rank object"] == 5
    layout = build.Layout(tmp_path / "out")
    result = build._tree_nodes(layout, 1, tree, scratch, regions, Counter())
    root = result.nodes[0]
    assert (root.rows, root.max_range, root.min_range) == (2, 50.0, 40.0)
    assert {f.path for f in result.files} == {
        render.node_path(tree, node.name) for node in result.nodes
    }
    node = container.read(layout.pending / render.node_path(tree, "r"))
    assert node.kind == container.KIND_NODE
    assert len(node.info) == render.NODE_INFO.size
    assert [name for name, _ in tree.columns] == list(node.columns)
    table = node.table()
    assert table["id"].to_pylist() == [2, 4]
    assert table["name"].to_pylist() == ["star 2", "star 4"]
    assert table["rank"].to_pylist() == [labels.RANK_OBJECT] * 2
    assert table["size"].to_pylist() == [2.5, 0.0]
    # The rows are near the Sun, in one octant at each depth.
    assert [(n.rows, n.max_range) for n in result.nodes] == [
        (2, 50.0),
        (2, 30.0),
        (1, 10.0),
    ]
    assert max(NodeInfo.of(node).child_range) == 30.0


# M31's isophotal diameter, arcmin, from a source that draws it as a sprite.
M31_DIAMETER = 190.0
CLUSTER_R50 = 4.0


def _export(tmp_path, monkeypatch, stars: list[dict], systems: list) -> tuple:
    """An export with the Milky Way, M31 and a bright star cluster near the
    Sun."""
    built = write_registry(
        tmp_path / "reg",
        stars,
        systems=systems,
        galaxies=[
            galaxy(266.4, -29.0, 8277.0, key="milky-way", name="Milky Way"),
            galaxy(
                10.68,
                41.27,
                765_000.0,
                key="m31",
                name="Andromeda Galaxy",
                shape={"diameter": M31_DIAMETER, "shape_source": LVG},
            ),
        ],
        clusters=[cluster(56.75, 24.12, 136.0, v=1.6, r50=CLUSTER_R50)],
    )
    monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
    out = tmp_path / "out"
    report = export_extrasolar(built.root, out, workers=1)
    return built, ExportReader(out / "v1" / "x"), report


@pytest.fixture
def exported(tmp_path, monkeypatch):
    stars = _stars()
    stars[3] |= {"_qid": "Q2"}
    stars[6] |= {"_qid": "Q3", "_name": "HD 1"}
    return _export(tmp_path, monkeypatch, stars, SYSTEMS)


def _alpha_cen(tmp_path, monkeypatch, root_name: str, iau: Sequence[str] = ()) -> tuple:
    """α Cen with a root that has no object entry, A and C with one, and
    `iau` the IAU names of its first members."""
    stars = _stars()
    stars[0] |= {"_qid": "Q4", "_name": "Rigil Kentaurus"}
    stars[2] |= {"_qid": "Q5", "_name": "Proxima Centauri"}
    for at, name in enumerate(iau):
        stars[at] |= {"_name": name, "_name_source": "iau-wgsn"}
    systems = list(SYSTEMS)
    systems[1] = replace(systems[1], name=root_name, qid=None)
    return _export(tmp_path, monkeypatch, stars, systems)


def _rows(reader: ExportReader, tree) -> dict[int, dict]:
    """The rows of every node of a name tree by ID, with `place`, the
    position in the tree's unit."""
    out, todo = {}, ["r"]
    while todo:
        name = todo.pop()
        node = reader.node(name, tree)
        info = NodeInfo.of(node)
        origin = render.offsets_origin(tree, info.centre, info.half)
        for row in node.table().to_pylist():
            assert row["id"] not in out
            place = tuple(o + row[axis] for o, axis in zip(origin, "xyz"))
            out[row["id"]] = row | {"place": place}
        mask = info.child_mask
        todo += [name + str(k) for k in range(8) if mask >> k & 1]
    return out


class TestExport:
    def test_a_named_system_has_one_row_on_its_brightest_member(self, exported):
        built, reader, _ = exported
        rows = _rows(reader, labels.MW_TREE)
        alpha_cen = built.nodes[1]
        assert rows[alpha_cen]["name"] == "Alpha Centauri"
        assert rows[alpha_cen]["rank"] == labels.RANK_OBJECT
        # α Cen A, the brightest member, gives the row its place and range.
        hit = reader.find_render(built.ids[0], rows[alpha_cen]["place"])
        assert hit is not None
        star = reader.node(hit[0]).table().slice(hit[1], 1).to_pylist()[0]
        assert rows[alpha_cen]["range"] == star["range"]
        for member in (0, 1, 2):
            assert built.ids[member] not in rows

    def test_a_named_root_with_no_rank_names_its_ranked_members(
        self, tmp_path, monkeypatch
    ):
        built, reader, _ = _alpha_cen(tmp_path, monkeypatch, "Alpha Centauri")
        rows = _rows(reader, labels.MW_TREE)
        alpha_cen = built.nodes[1]
        assert rows[alpha_cen]["name"] == "Alpha Centauri"
        assert rows[alpha_cen]["rank"] == labels.RANK_OBJECT
        for member in (0, 1, 2):
            assert built.ids[member] not in rows

    def test_members_of_a_root_named_by_a_catalogue_number_keep_their_names(
        self, tmp_path, monkeypatch
    ):
        built, reader, _ = _alpha_cen(tmp_path, monkeypatch, "HD 128620")
        rows = _rows(reader, labels.MW_TREE)
        assert built.nodes[1] not in rows
        assert rows[built.ids[0]]["name"] == "Rigil Kentaurus"
        assert rows[built.ids[2]]["name"] == "Proxima Centauri"
        assert built.ids[1] not in rows

    def test_three_iau_members_keep_the_name_of_their_system(
        self, tmp_path, monkeypatch
    ):
        names = ("Rigil Kentaurus", "Toliman", "Proxima Centauri")
        built, reader, _ = _alpha_cen(tmp_path, monkeypatch, "Alpha Centauri", names)
        rows = _rows(reader, labels.MW_TREE)
        assert rows[built.nodes[1]]["name"] == "Alpha Centauri"
        assert rows[built.nodes[1]]["rank"] == labels.RANK_IAU
        for member in (0, 1, 2):
            assert built.ids[member] not in rows

    def test_one_iau_member_names_its_system_at_its_own_place(
        self, tmp_path, monkeypatch
    ):
        built, reader, report = _alpha_cen(
            tmp_path, monkeypatch, "Alpha Crucis", ["Acrux"]
        )
        rows = _rows(reader, labels.MW_TREE)
        acrux = rows[built.ids[0]]
        assert (acrux["name"], acrux["rank"]) == ("Acrux", labels.RANK_IAU)
        assert reader.find_render(built.ids[0], acrux["place"]) is not None
        assert built.nodes[1] not in rows
        assert built.ids[1] not in rows and built.ids[2] not in rows
        counts = report["label_trees"][labels.MW_TREE.name]["rows"]
        assert counts["systems named by an IAU member, with its ID"] == 1

    def test_a_star_of_an_unnamed_system_keeps_its_own_name(self, exported):
        built, reader, _ = exported
        rows = _rows(reader, labels.MW_TREE)
        assert rows[built.ids[3]]["name"] == "Capella"
        assert rows[built.ids[3]]["rank"] == labels.RANK_OBJECT

    def test_the_render_node_gives_its_brightest_rows_of_rank_name(self, exported):
        built, reader, _ = exported
        rows = _rows(reader, labels.MW_TREE)
        ranked = {i for i, row in rows.items() if row["rank"] != labels.RANK_NAME}
        assert ranked == {built.nodes[1], built.ids[3]}
        # The render tree has one node. α Cen's members and Capella show other rows.
        assert reader.metadata["trees"]["mw"]["nodes"] == 1
        render_rows = reader.node("r").table().to_pylist()
        shown = {built.ids[k] for k in (0, 1, 2, 3)}
        ids = reader.node_ids("r").tolist()
        others = sorted(
            (-row["range"], id_)
            for id_, row in zip(ids, render_rows, strict=True)
            if id_ not in shown
        )
        brightest = {id_ for _, id_ in others[: labels.NAME_ROWS[labels.MW_TREE.name]]}
        assert set(rows) - ranked == brightest

    def test_a_galaxy_with_an_entry_has_a_row(self, exported):
        _, reader, _ = exported
        rows = _rows(reader, labels.GX_TREE)
        assert {r["name"] for r in rows.values()} == {"Milky Way", "Andromeda Galaxy"}

    def test_a_place_has_its_radius_in_pc(self, exported):
        built, reader, _ = exported
        galaxies = _rows(reader, labels.GX_TREE)
        m31 = 765_000.0 * math.tan(math.radians(M31_DIAMETER / 120))
        assert galaxies[built.galaxies[1]]["size"] == pytest.approx(m31, rel=1e-6)
        # The Milky Way's row has no diameter.
        assert galaxies[built.galaxies[0]]["size"] == 0.0
        stars = _rows(reader, labels.MW_TREE)
        assert stars[built.clusters[0]]["size"] == CLUSTER_R50
        assert stars[built.ids[3]]["size"] == 0.0

    def test_the_metadata_lists_the_trees_with_no_ids(self, exported):
        _, reader, report = exported
        trees = reader.metadata["trees"]
        entry = trees[labels.MW_TREE.name]
        assert entry["node"] == "mw/label/node/{name}.bin.gz"
        assert entry["centre"] == trees["mw"]["centre"]
        assert entry["offsets"] == trees["mw"]["offsets"]
        assert entry["range_limit_mag"] == trees["mw"]["range_limit_mag"]
        assert entry["node_rows"] == labels.NODE_ROWS
        assert entry["ranks"] == {"iau": 2, "object": 1, "name": 0}
        assert [c["name"] for c in entry["columns"]] == [
            "x",
            "y",
            "z",
            "range",
            "size",
            "id",
            "name",
            "rank",
        ]
        assert "ids" not in entry and "id_columns" not in entry
        assert "ids" in trees["mw"] and "classes" in trees["mw"]
        gx = trees[labels.GX_TREE.name]
        assert (gx["units"], gx["offsets"]) == ("Mpc", trees["gx"]["offsets"])
        assert report["label_trees"][labels.MW_TREE.name]["rows"]["rank object"] == 2
