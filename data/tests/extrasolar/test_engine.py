import json
import logging
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.extrasolar import __main__ as cli_module
from space_map_data.extrasolar import engine, ids, sky
from space_map_data.extrasolar.engine import ExtensionResult, IngestRun, Source
from space_map_data.extrasolar.match import PositionMatcher
from space_map_data.extrasolar.registry import Registry, RegistryError, in_order
from space_map_data.extrasolar.report import Tally
from space_map_data.extrasolar.store import region_file
from space_map_data.extrasolar.tables import ColumnGroup, TableDef
from tests.extrasolar.conftest import (
    CLAIMS,
    GAIA,
    HIP,
    META,
    NAMES,
    POINT,
    centre,
    claim,
    gaia_rows,
    hip_rows,
    id_of,
    name_rows,
    offset,
    straddle,
    table_rows,
)

CELL = 5_000_123
RA, DEC = centre(CELL)
REGION = int(sky.region_of(np.array([CELL]))[0])
HOOD = (REGION, *sky.neighbour_regions(REGION))
GAIA_SUBSET = Source("gaia", "gaia", "dr3", home=1, kind="star", subset=True)
GAIA_NEXT = Source(
    "gaia", "gaia", "dr4", home=1, kind="star", supersedes=(("gaia", "dr3"),)
)
NOTES = Source("notes", "notes", "1", home=1, permanent=False)


def near(arcsec: float, angle: float = 0.0) -> tuple[float, float]:
    return offset(RA, DEC, arcsec, angle)


def star(id_, arcsec=0.0, angle=0.0, **more) -> dict:
    ra, dec = near(arcsec, angle)
    return {"id": id_, "ra": ra, "dec": dec, **more}


def by_id(table: pa.Table) -> dict[int, dict]:
    return {row["id"]: row for row in table.to_pylist()}


class TestUnreachedClaims:
    """A run gives the rows whose claims linked nothing."""

    def unreached(self, root, backup, *passes):
        with IngestRun.start(root, backup, (POINT,), META) as run:
            for source, rows in passes:
                run.add(source, [rows])
            found = run.unreached_claims(passes[-1][0].name)
            run.commit()
        return found

    def test_a_claim_that_hits_is_not_listed(self, root, backup):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)])])
        assert self.unreached(root, backup, (GAIA, gaia), (HIP, hip)) == {}

    def test_a_row_without_a_claim_is_not_listed(self, root, backup):
        assert self.unreached(root, backup, (GAIA, gaia_rows([star(1)]))) == {}

    def test_a_claim_that_nothing_holds(self, root, backup):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 9)])])
        found = self.unreached(root, backup, (GAIA, gaia), (HIP, hip))
        assert found == {"5": ["gaia/dr3/9"]}

    def test_a_claim_that_misses_and_a_position_that_matches(self, root, backup):
        gaia = gaia_rows([star(1, mag=5.0)])
        hip = hip_rows([star(7, 0.2, mag=5.0, claims=[claim("gaia", "dr3", 99)])])
        found = self.unreached(root, backup, (GAIA_SUBSET, gaia), (HIP, hip))
        assert found == {"7": ["gaia/dr3/99"]}

    def test_a_conflict_over_an_object_of_the_pass(self, root, backup):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows(
            [
                star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)]),
                star(6, 200, mag=3.0, claims=[claim("gaia", "dr3", 1)]),
            ]
        )
        found = self.unreached(root, backup, (GAIA, gaia), (HIP, hip))
        assert found == {"6": ["gaia/dr3/1"]}

    def test_a_conflict_with_an_id_of_the_catalogue(self, root, backup, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        ingest(
            [
                (GAIA, gaia),
                (
                    HIP,
                    hip_rows([star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)])]),
                ),
            ]
        )
        hip = hip_rows([star(6, 200, mag=3.0, claims=[claim("gaia", "dr3", 1)])])
        found = self.unreached(root, backup, (GAIA, gaia), (HIP, hip))
        assert found == {"6": ["gaia/dr3/1"]}

    def test_the_next_ingest_keeps_the_object(self, root, backup, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)])])
        ingest([(GAIA, gaia), (HIP, hip)])
        assert self.unreached(root, backup, (GAIA, gaia), (HIP, hip)) == {}


NODES = Source("nodes", "node", "row", home=1, labels=True)
NODE_TABLE = TableDef(
    number=1,
    slug="node",
    groups=(ColumnGroup("label", (pa.field("label", pa.string()),), ("nodes",)),),
)


def node_rows(rows: list[dict]) -> pa.Table:
    """Rows of a source of labels: id, arcsec from the centre, claims (a text
    of node/wds, or a (catalogue, release, id)); optional mint."""
    places = [near(r["arcsec"]) for r in rows]
    return pa.table(
        {
            "catalogue_id": [r["id"] for r in rows],
            "mint": [r.get("mint", True) for r in rows],
            "match_ra": [ra for ra, _ in places],
            "match_dec": [dec for _, dec in places],
            "claims": pa.array(
                [
                    [
                        claim(*text)
                        if isinstance(text, tuple)
                        else claim("node", "wds", text)
                        for text in r["claims"]
                    ]
                    for r in rows
                ],
                CLAIMS,
            ),
            "label": [r["id"] for r in rows],
        }
    )


# One node that holds the ids of AB and of AB,C, as one point.
WHOLE = [{"id": "AB,C", "arcsec": 100, "claims": ["1 AB", "1 AB,C"]}]
SPLIT = [
    {"id": "AB", "arcsec": 100, "claims": ["1 AB"]},
    {"id": "AB,C", "arcsec": 200, "claims": ["1 AB,C"]},
]


class TestASplitNode:
    """A node whose ids split over two rows keeps an ID for each row, unless
    the rows share an id."""

    def ingest(
        self, root, backup, rows: list[dict], retired: int = 0
    ) -> tuple[int, int]:
        """Ingest `rows`, retiring at most `retired` IDs; returns the
        conflicts and the moved claims."""
        with IngestRun.start(root, backup, (NODE_TABLE,), META) as run:
            run.add(NODES, [node_rows(rows)])
            result = run.commit(retired)
        moved = result.entry["sources"][0].get("moved_claims", 0)
        assert f"moved claims: {moved}" in result.report
        return result.entry["counts"]["conflicts"], moved

    def holder(self, root, text: str, catalogue: str = "node", release="wds") -> int:
        return int(Registry(root).lookup(catalogue, release, [text])[0])

    def test_the_other_row_takes_its_claim_and_keeps_it(self, root, backup):
        self.ingest(root, backup, WHOLE)
        whole = self.holder(root, "1 AB")
        assert self.ingest(root, backup, SPLIT) == (0, 1)
        outer = self.holder(root, "1 AB,C")
        assert self.holder(root, "1 AB") == whole
        assert outer not in (0, whole)
        assert self.ingest(root, backup, SPLIT) == (0, 0)
        assert self.holder(root, "1 AB") == whole
        assert self.holder(root, "1 AB,C") == outer

    @pytest.mark.parametrize(
        "first, second",
        [(["1 AB", "1 AB,C"], ["1 AB,C"]), (["1 AB,C"], ["1 AB", "1 AB,C"])],
        ids=["the taker makes the claim", "the other row makes the taker's claim"],
    )
    def test_rows_that_share_a_claim_leave_it(self, root, backup, first, second):
        self.ingest(root, backup, WHOLE)
        whole = self.holder(root, "1 AB")
        split = [
            {"id": "AB", "arcsec": 100, "claims": first},
            {"id": "AB,C", "arcsec": 200, "claims": second},
        ]
        # The other row gets a new ID at every ingest.
        for _ in range(2):
            conflicts, moved = self.ingest(root, backup, split, retired=1)
            assert conflicts and not moved
            assert self.holder(root, "1 AB") == whole
            assert self.holder(root, "1 AB,C") == whole

    def test_a_row_that_never_mints_leaves_its_claim(self, root, backup):
        self.ingest(root, backup, WHOLE)
        whole = self.holder(root, "1 AB")
        split = [SPLIT[0], {**SPLIT[1], "mint": False}]
        assert self.ingest(root, backup, split) == (1, 0)
        assert self.holder(root, "1 AB,C") == whole

    def test_a_claim_of_another_catalogue_stays(self, root, backup):
        other = ("other", "cat", "9")
        self.ingest(root, backup, [{**WHOLE[0], "claims": ["1 AB", other]}])
        whole = self.holder(root, "1 AB")
        split = [SPLIT[0], {**SPLIT[1], "claims": [other]}]
        assert self.ingest(root, backup, split) == (1, 0)
        assert self.holder(root, "9", *other[:2]) == whole

    def test_a_claim_made_twice_moves_once(self, root, backup):
        self.ingest(root, backup, WHOLE)
        split = [SPLIT[0], {**SPLIT[1], "claims": ["1 AB,C", "1 AB,C"]}]
        assert self.ingest(root, backup, split) == (0, 1)

    def test_a_claim_moves_once(self, root, backup):
        self.ingest(root, backup, WHOLE)
        whole = self.holder(root, "1 AB")
        split = [*SPLIT, {"id": "AB,C2", "arcsec": 300, "claims": ["1 AB,C"]}]
        assert self.ingest(root, backup, split) == (1, 1)
        outer = self.holder(root, "1 AB,C")
        assert outer not in (0, whole)
        assert self.ingest(root, backup, split, retired=1) == (1, 0)
        assert (self.holder(root, "1 AB"), self.holder(root, "1 AB,C")) == (
            whole,
            outer,
        )


class TestFirstIngest:
    """Serials, determinism and reruns."""

    def test_brightest_first_ties_by_catalogue_id(self, root, ingest):
        rows = gaia_rows(
            [
                star(500, 1, 0, mag=12.0),
                star(10, 2, 90, mag=8.0),
                star(9, 3, 180, mag=8.0),
                star(77, 4, 270, mag=None),
                star(3, 5, 45, mag=10.0),
            ]
        )
        result = ingest([(GAIA, rows)])
        assert result.entry["counts"]["minted"] == 5
        serials = {
            gid: ids.decode(id_of(root, GAIA, gid)) for gid in (500, 10, 9, 77, 3)
        }
        assert {key: value[1:] for key, value in serials.items()} == {
            key: (1, CELL) for key in serials
        }
        # 9 sorts before 10 as a number; a missing magnitude goes last.
        assert [serials[g][0] for g in (9, 10, 3, 500, 77)] == [0, 1, 2, 3, 4]

    def test_same_ids_from_another_registry_and_batch_order(self, tmp_path, ingest):
        stars = [star(i, i * 0.7, i * 37, mag=float(i % 5)) for i in range(1, 40)]
        ingest([(GAIA, gaia_rows(stars))])
        first = table_rows(tmp_path / "registry-root", "point")

        other = tmp_path / "other"
        with IngestRun.start(other, tmp_path / "other-backup", (POINT,), META) as run:
            shuffled = stars[::-1]
            run.add(GAIA, [gaia_rows(shuffled[:10]), gaia_rows(shuffled[10:])])
            run.commit()
        second = table_rows(other, "point")
        assert first.sort_by("id").equals(second.sort_by("id"))

    def test_rerun_mints_nothing(self, root, registry, ingest):
        rows = gaia_rows([star(i, i, i * 50, mag=float(i)) for i in range(1, 6)])
        hip = hip_rows([star(1, 0.1, mag=1.1), star(99, 60, mag=3.0)])
        ingest([(GAIA, rows), (HIP, hip)])
        before = table_rows(root, "point").sort_by("id")
        result = ingest([(GAIA, rows), (HIP, hip)])
        counts = result.entry["counts"]
        assert (
            counts["minted"] == 0 and counts["merged"] == 0 and counts["retired"] == 0
        )
        assert result.entry["sources"][0]["by_id"] == 5
        assert result.entry["sources"][1]["by_id"] == 2
        registry = Registry(root)
        assert not registry.part_regions("ids") or all(
            not path.parent.parent.name.endswith("000002")
            for region in registry.part_regions("ids")
            for path in registry.part_files("ids", region)
        )
        assert table_rows(root, "point").sort_by("id").equals(before)

    def test_new_objects_take_the_next_serials(self, root, ingest):
        ingest([(GAIA, gaia_rows([star(1, 1, mag=5.0), star(2, 2, 90, mag=6.0)]))])
        rows = gaia_rows(
            [star(1, 1, mag=5.0), star(2, 2, 90, mag=6.0), star(3, 3, 180, mag=1.0)]
        )
        ingest([(GAIA, rows)])
        assert ids.serial_of(id_of(root, GAIA, 3)) == 2
        assert ids.serial_of(id_of(root, GAIA, 1)) == 0


class TestMatching:
    """Claims, positions, one-to-one matches and mint-only-if-matched."""

    def test_position_match_gives_one_id(self, root, ingest):
        result = ingest(
            [
                (GAIA, gaia_rows([star(1, mag=5.0, parallax=20.0)])),
                (HIP, hip_rows([star(7, 0.3, 40, mag=5.1, parallax=21.0)])),
            ]
        )
        assert result.entry["counts"]["minted"] == 1
        assert id_of(root, GAIA, 1) == id_of(root, HIP, 7) != 0
        row = by_id(table_rows(root, "point"))[id_of(root, GAIA, 1)]
        assert row["parallax"] == 20.0 and row["astrometry_source"] == "gaia"
        assert row["hp"] == pytest.approx(5.1)
        meta = by_id(table_rows(root, "metadata"))[id_of(root, GAIA, 1)]
        assert {c["catalogue"] for c in meta["cross_ids"]} == {"gaia", "hip"}
        assert meta["mask"] == 1 << 1 and meta["class_source"] == "gaia"

    def test_one_match_on_each_side(self, root, ingest):
        ingest(
            [
                (GAIA, gaia_rows([star(1, mag=5.0)])),
                (HIP, hip_rows([star(7, 0.2, mag=5.0), star(8, 0.6, 180, mag=5.0)])),
            ]
        )
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 1)
        assert id_of(root, HIP, 8) not in (0, id_of(root, GAIA, 1))

    def test_far_rows_do_not_match(self, root, ingest):
        ingest(
            [
                (GAIA, gaia_rows([star(1, mag=5.0)])),
                (HIP, hip_rows([star(7, 20, mag=5.0)])),
            ]
        )
        assert id_of(root, HIP, 7) != id_of(root, GAIA, 1)

    def test_match_across_a_region_edge(self, root, ingest):
        (ra_a, dec_a), (ra_b, dec_b) = straddle(100)
        ingest(
            [
                (GAIA, gaia_rows([{"id": 1, "ra": ra_a, "dec": dec_a, "mag": 4.0}])),
                (HIP, hip_rows([{"id": 2, "ra": ra_b, "dec": dec_b, "mag": 4.0}])),
            ]
        )
        id_ = id_of(root, GAIA, 1)
        assert id_of(root, HIP, 2) == id_
        assert sky.region_of(ids.cell_of(id_)) == 100
        registry = Registry(root)
        point = registry.read_table("point", 100)
        assert point is not None and point["hp"].to_pylist() == [4.0]

    def test_mint_only_if_matched(self, root, ingest):
        flagged = gaia_rows(
            [star(1, mag=6.0, mint=False), star(2, 30, mag=7.0, mint=False)]
        )
        result = ingest([(GAIA, flagged)])
        assert result.entry["counts"]["minted"] == 0
        assert result.entry["counts"]["unminted"] == 2
        assert id_of(root, GAIA, 1) == 0

        hip = hip_rows(
            [
                star(5, 0.2, mag=6.1),
                star(6, 300, mag=1.0, claims=[claim("gaia", "dr3", 2)]),
            ]
        )
        result = ingest([(GAIA, flagged), (HIP, hip)])
        assert result.entry["counts"]["minted"] == 2
        assert id_of(root, GAIA, 1) == id_of(root, HIP, 5) != 0
        assert id_of(root, GAIA, 2) == id_of(root, HIP, 6) != 0
        # The object of a flagged Gaia source takes its cell and Gaia's values.
        gaia_2 = gaia_rows([star(2, 30, mag=7.0)])
        assert (
            ids.cell_of(id_of(root, GAIA, 2))
            == sky.cells(gaia_2["match_ra"].to_numpy(), gaia_2["match_dec"].to_numpy())[
                0
            ]
        )
        row = by_id(table_rows(root, "point"))[id_of(root, GAIA, 2)]
        assert row["astrometry_source"] == "gaia" and row["g"] == 7.0

    def test_claims_of_a_later_catalogue(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0, claims=[claim("hip", "2007", 42)])])
        # Far apart, so only the claim links them.
        hip = hip_rows([star(42, 120, mag=3.0)])
        result = ingest([(GAIA, gaia), (HIP, hip)])
        assert result.entry["counts"]["minted"] == 1
        assert id_of(root, HIP, 42) == id_of(root, GAIA, 1)
        assert result.entry["sources"][1]["by_id"] == 1

    def test_a_missed_claim_blocks_a_position_match(self, root, ingest):
        gaia = gaia_rows([star(1, mag=5.0)])
        # Its own Gaia source is not in the input, so no object holds it.
        hip = hip_rows([star(7, 0.2, mag=5.0, claims=[claim("gaia", "dr3", 99)])])
        result = ingest([(GAIA, gaia), (HIP, hip)])
        assert result.entry["counts"]["minted"] == 2
        assert id_of(root, HIP, 7) not in (0, id_of(root, GAIA, 1))
        assert id_of(root, GAIA, 99) == id_of(root, HIP, 7)

    def test_an_id_that_two_rows_give_stays_with_the_first(self, root, ingest, caplog):
        gaia = gaia_rows([star(1, mag=3.0)])
        # Far apart, so each mints an object that claims the missing source.
        both = [claim("gaia", "dr3", 99)]
        hip = hip_rows(
            [star(5, 100, mag=3.0, claims=both), star(6, 200, mag=3.0, claims=both)]
        )
        with caplog.at_level(logging.WARNING):
            result = ingest([(GAIA, gaia), (HIP, hip)])
        assert result.entry["counts"]["conflicts"] == 1
        assert id_of(root, GAIA, 99) in (id_of(root, HIP, 5), id_of(root, HIP, 6))
        assert (
            "conflicts: hip: an id that the pass gives to two objects;"
            " the first keeps it: 1, e.g. gaia/dr3/99"
        ) in caplog.text
        assert "which the pass gave to" in result.report

    def test_a_missed_claim_of_a_subset_joins_the_match(self, root, ingest):
        gaia = gaia_rows([star(1, mag=5.0)])
        hip = hip_rows([star(7, 0.2, mag=5.0, claims=[claim("gaia", "dr3", 99)])])
        result = ingest([(GAIA_SUBSET, gaia), (HIP, hip)])
        counts = result.entry["counts"]
        assert (counts["minted"], counts["conflicts"]) == (1, 0)
        id_ = id_of(root, GAIA, 1)
        assert id_ != 0 and id_of(root, HIP, 7) == id_ == id_of(root, GAIA, 99)
        meta = by_id(table_rows(root, "metadata"))[id_]
        assert {(c["catalogue"], c["catalogue_id"]) for c in meta["cross_ids"]} == {
            ("gaia", "1"),
            ("gaia", "99"),
            ("hip", "7"),
        }

        result = ingest([(GAIA_SUBSET, gaia), (HIP, hip)])
        counts = result.entry["counts"]
        assert (counts["minted"], counts["conflicts"]) == (0, 0)
        assert result.entry["sources"][1]["by_id"] == 1

    def test_a_subset_keeps_the_block_of_other_catalogues(self, root, ingest):
        names = Source("names", "iau", "wgsn", home=1, matcher=PositionMatcher())
        ra, dec = near(0.1)
        lost = {"id": "lost", "ra": ra, "dec": dec}
        lost["claims"] = [claim("hip", "2007", 55)]
        ingest(
            [
                (GAIA_SUBSET, gaia_rows([star(1, mag=5.0)])),
                (HIP, hip_rows([star(7, 0.2, mag=5.0)])),
                (names, name_rows([lost])),
            ]
        )
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 1) != 0
        assert id_of(root, names, "lost") == 0

    def test_a_claim_only_catalogue_is_never_matched_by_position(self, root, ingest):
        names = Source(
            "names",
            "iau",
            "wgsn",
            home=1,
            matcher=PositionMatcher(),
            claim_only=(("gaia", "dr3"),),
        )
        rows = [
            {"id": id_, "ra": ra, "dec": dec, **more}
            for id_, (ra, dec), more in (
                ("free", near(0.1), {}),
                ("claimed", near(60.1), {"claims": [claim("gaia", "dr3", 2)]}),
                ("hip only", near(30.1), {}),
            )
        ]
        ingest(
            [
                (GAIA, gaia_rows([star(1, mag=5.0), star(2, 60, mag=5.0)])),
                (HIP, hip_rows([star(7, 30, mag=5.0)])),
                (names, name_rows(rows)),
            ]
        )
        hip = id_of(root, HIP, 7)
        assert hip not in (0, id_of(root, GAIA, 1), id_of(root, GAIA, 2))
        assert id_of(root, names, "free") == 0
        assert id_of(root, names, "claimed") == id_of(root, GAIA, 2) != 0
        assert id_of(root, names, "hip only") == hip

    def test_a_release_that_supersedes_a_claim_only_one_is_claim_only(
        self, root, ingest
    ):
        names = Source(
            "names",
            "iau",
            "wgsn",
            home=1,
            matcher=PositionMatcher(),
            claim_only=(("gaia", "dr3"),),
        )
        ingest(
            [
                (GAIA_NEXT, gaia_rows([star(1, mag=5.0)])),
                (
                    names,
                    name_rows(
                        [{"id": "free", "ra": near(0.1)[0], "dec": near(0.1)[1]}]
                    ),
                ),
            ]
        )
        assert id_of(root, GAIA_NEXT, 1) != 0
        assert id_of(root, names, "free") == 0

    def test_a_superseding_source_runs_first(self, root, backup):
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(HIP, [hip_rows([star(7)])])
            with pytest.raises(ValueError, match="runs before every other pass"):
                run.add(GAIA_NEXT, [gaia_rows([star(1)])])

    def test_a_row_never_matches_an_object_it_excludes(self, root, backup):
        """Row 7 sits on star 1 but excludes it, so it takes star 2."""
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia_rows([star(1, mag=5.0), star(2, 1.0, 90, mag=5.0)])])
            found = run.row_keys(GAIA.name)
            key_of = dict(
                zip(found["catalogue_id"].to_pylist(), found["key"].to_pylist())
            )
            rows = hip_rows([star(7, 0.1, mag=5.0)])
            exclude = pa.array([[key_of["1"]]], pa.list_(pa.int64()))
            counts = run.add(HIP, [rows.append_column("match_exclude", exclude)])
            run.commit()
        assert counts["excluded"] == 1
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 2) != 0

    def test_a_link_to_an_object_it_excludes_is_free(self, root, backup):
        """Row 7 took star 1 in the first ingest. It now excludes star 1, so
        it matches again by position."""
        gaia = gaia_rows([star(1, mag=5.0), star(2, 1.0, 90, mag=5.0)])
        rows = hip_rows([star(7, 0.1, mag=5.0)])

        def ingest(exclude: list[int] | None) -> dict[str, int]:
            with IngestRun.start(root, backup, (POINT,), META) as run:
                run.add(GAIA, [gaia])
                column = pa.array([exclude], pa.list_(pa.int64()))
                counts = run.add(HIP, [rows.append_column("match_exclude", column)])
                run.commit()
            return counts

        ingest(None)
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 1) != 0
        assert ingest([id_of(root, GAIA, 1)])["excluded_links"] == 1
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 2) != 0

    def test_small_caches_give_the_same_ids(self, tmp_path, monkeypatch, ingest):
        cells = [CELL + n * (1 << sky.REGION_SHIFT) for n in range(6)]
        gaia, hip = [], []
        for n, cell in enumerate(cells):
            ra, dec = centre(cell)
            gaia.append({"id": n, "ra": ra, "dec": dec, "mag": 5.0})
            ra, dec = offset(ra, dec, 0.2, 0)
            hip.append({"id": 100 + n, "ra": ra, "dec": dec, "mag": 5.0})
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip_rows(hip))])
        first = table_rows(tmp_path / "registry-root", "point").sort_by("id")

        monkeypatch.setattr(engine, "CACHE_ROWS", 1)
        other = tmp_path / "other"
        with IngestRun.start(other, tmp_path / "other-backup", (POINT,), META) as run:
            run.add(GAIA, [gaia_rows(gaia)])
            run.add(HIP, [hip_rows(hip)])
            result = run.commit()
        assert result.entry["sources"][1]["by_position"] == len(cells)
        assert table_rows(other, "point").sort_by("id").equals(first)

    def test_two_claims_on_one_object_conflict(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows(
            [
                star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)]),
                star(6, 200, mag=3.0, claims=[claim("gaia", "dr3", 1)]),
            ]
        )
        result = ingest([(GAIA, gaia), (HIP, hip)])
        assert result.entry["counts"]["conflicts"] == 1
        assert id_of(root, HIP, 5) == id_of(root, GAIA, 1)
        assert id_of(root, HIP, 6) not in (0, id_of(root, GAIA, 1))

    def test_a_rejected_claim_does_not_join(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(7, 360, mag=4.0)])
        ra, dec = near(100)
        names = name_rows(
            [
                {
                    "id": "a-name",
                    "ra": ra,
                    "dec": dec,
                    "claims": [claim("gaia", "dr3", 1)],
                },
                {
                    "id": "b-name",
                    "ra": ra,
                    "dec": dec,
                    "claims": [claim("gaia", "dr3", 1), claim("hip", "2007", 7)],
                },
            ]
        )
        result = ingest([(GAIA, gaia), (HIP, hip), (NAMES, names)])
        counts = result.entry["counts"]
        assert (counts["minted"], counts["merged"], counts["conflicts"]) == (2, 0, 1)
        gaia_id, hip_id = id_of(root, GAIA, 1), id_of(root, HIP, 7)
        assert 0 not in (gaia_id, hip_id) and gaia_id != hip_id
        assert id_of(root, NAMES, "a-name") == gaia_id
        assert id_of(root, NAMES, "b-name") == hip_id
        meta = by_id(table_rows(root, "metadata"))
        assert meta[gaia_id]["name"] == "a-name" and meta[hip_id]["name"] == "b-name"
        assert {c["catalogue"] for c in meta[gaia_id]["cross_ids"]} == {"gaia", "iau"}

    def test_a_claim_of_an_object_taken_in_the_pass_does_not_join(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(7, 360, mag=4.0)])
        ra, dec = near(100)
        b_name: dict = {"id": "b-name", "ra": ra, "dec": dec}
        b_name["claims"] = [claim("gaia", "dr3", 1)]
        ingest([(GAIA, gaia), (HIP, hip), (NAMES, name_rows([b_name]))])
        gaia_id, hip_id = id_of(root, GAIA, 1), id_of(root, HIP, 7)

        # b-name keeps its object by id. a-name takes hip 7 first in the pass.
        a_name: dict = {"id": "a-name", "ra": ra, "dec": dec}
        a_name["claims"] = [claim("hip", "2007", 7)]
        b_name["claims"] = [claim("gaia", "dr3", 1), claim("hip", "2007", 7)]
        names = name_rows([a_name, b_name])
        result = ingest([(GAIA, gaia), (HIP, hip), (NAMES, names)])
        counts = result.entry["counts"]
        assert (counts["merged"], counts["conflicts"]) == (0, 1)
        assert id_of(root, GAIA, 1) == gaia_id and id_of(root, HIP, 7) == hip_id
        assert id_of(root, NAMES, "a-name") == hip_id
        assert id_of(root, NAMES, "b-name") == gaia_id


class TestClaimedKeys:
    """The keys that rows of a pass take by a claim."""

    def test_rows_of_keys_in_several_regions(self):
        minted = [ids.encode(serial, 1, cell) for serial, cell in ((1, 5), (2, CELL))]
        pending = engine.pending_key(0, 7, np.array([0, 3])).tolist()
        keys = [minted[0], pending[0], minted[1], pending[1]]
        claimed = engine._Claimed()
        claimed.add(np.array(keys[:2]), np.array([10, 11]))
        claimed.add(np.array(keys[2:]), np.array([12, 13]))
        other = [ids.encode(3, 1, CELL), *engine.pending_key(0, 7, np.array([1]))]
        found = claimed.rows(np.array([*keys, *other]))
        assert len(claimed) == 4 and found.tolist() == [10, 11, 12, 13, -1, -1]
        claimed.clear()
        assert len(claimed) == 0 and claimed.rows(np.array(keys)).tolist() == [-1] * 4

    def test_a_conflict_names_the_row_of_another_region(self, root, backup):
        (ra_a, dec_a), (ra_b, dec_b) = straddle(100)
        gaia = gaia_rows([{"id": 1, "ra": ra_a, "dec": dec_a, "mag": 3.0}])
        both = [claim("gaia", "dr3", 1)]
        hip = hip_rows(
            [
                {"id": 5, "ra": ra_a, "dec": dec_a, "mag": 3.0, "claims": both},
                {"id": 6, "ra": ra_b, "dec": dec_b, "mag": 3.0, "claims": both},
            ]
        )
        region_b = int(sky.region_of(sky.cells(np.array([ra_b]), np.array([dec_b])))[0])
        first, second = (5, 6) if 100 < region_b else (6, 5)
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia])
            run.add(HIP, [hip])
            texts = run.conflicts.texts()
            assert [text.split(" → ")[0] for text in texts] == [
                f"hip/2007/{second} claims gaia/dr3/1"
            ]
            assert texts[0].endswith(f"which hip/2007/{first} took in this pass")
            run.commit()
        assert id_of(root, HIP, first) == id_of(root, GAIA, 1) != 0

    def test_a_pass_that_raises_logs_its_conflicts(
        self, root, backup, monkeypatch, caplog
    ):
        both = [claim("gaia", "dr3", 1)]
        hip = hip_rows(
            [star(5, 100, mag=3.0, claims=both), star(6, 100, mag=3.0, claims=both)]
        )

        def broken(self, state):
            raise RuntimeError("disk full")

        with (
            pytest.raises(RuntimeError),
            caplog.at_level(logging.WARNING),
            IngestRun.start(root, backup, (POINT,), META) as run,
        ):
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            monkeypatch.setattr(IngestRun, "_finish_pass", broken)
            run.add(HIP, [hip])
        assert "conflicts: hip: a claim reaches an object that another row took" in (
            caplog.text
        )

    def test_the_pass_frees_them(self, root, backup):
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            hip = hip_rows([star(5, 100, mag=3.0, claims=[claim("gaia", "dr3", 1)])])
            assert run.add(HIP, [hip])["by_claim"] == 1
            assert len(run.passes[1].claimed) == 0
            run.commit()


class TestAnIdFollowsItsStar:
    """ID R was minted for DR3 star 2. HIP 7 sits on it and claims DR3 star 1,
    its close companion, which the first ingest left out. At the switch to
    DR4, the row that claims star 2 keeps R, whatever the order of the rows;
    the row of star 1 gets an ID of its own."""

    def switch(self, root, backup, ingest, strong: dict, weak: dict) -> tuple:
        hip = hip_rows([{**strong, "id": 7, "claims": [claim("gaia", "dr3", 1)]}])
        ingest([(GAIA_SUBSET, gaia_rows([{**strong, "id": 2}])), (HIP, hip)])
        id_ = id_of(root, GAIA, 2)
        assert id_ != 0 and id_of(root, GAIA, 1) == id_ == id_of(root, HIP, 7)
        strong["claims"] = [claim("gaia", "dr3", 2)]
        weak["claims"] = [claim("gaia", "dr3", 1), claim("hip", "2007", 7)]
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA_NEXT, [gaia_rows([weak, strong])])
            counts = run.add(HIP, [hip])
            conflicts = run.conflicts.texts()
            run.commit()
        assert counts["by_id"] == 1
        return id_, conflicts

    def check(self, root, id_, conflicts, strong: int, weak: int) -> None:
        assert id_of(root, GAIA_NEXT, strong) == id_ == id_of(root, HIP, 7)
        assert id_of(root, GAIA_NEXT, weak) not in (0, id_)
        assert conflicts == [
            f"gaia/dr4/{weak} claims {text} → {id_}, which gaia/dr4/{strong}"
            " claims by the id that minted it"
            for text in ("gaia/dr3/1", "hip/2007/7")
        ]

    @pytest.mark.parametrize(("strong", "weak"), [(20, 10), (10, 20)])
    def test_in_one_region(self, root, backup, ingest, strong, weak):
        id_, conflicts = self.switch(
            root,
            backup,
            ingest,
            star(strong, mag=5.0),
            star(weak, 0.5, mag=6.0),
        )
        self.check(root, id_, conflicts, strong, weak)

    @pytest.mark.parametrize("swap", [False, True])
    def test_across_a_region_edge(self, root, backup, ingest, swap):
        places = straddle(100)
        (ra_s, dec_s), (ra_w, dec_w) = places[::-1] if swap else places
        id_, conflicts = self.switch(
            root,
            backup,
            ingest,
            {"id": 20, "ra": ra_s, "dec": dec_s, "mag": 5.0},
            {"id": 10, "ra": ra_w, "dec": dec_w, "mag": 6.0},
        )
        self.check(root, id_, conflicts, 20, 10)


class TestMerges:
    """A duplicate found later: the older ID survives, then the lower number."""

    def test_older_survives_and_rows_move(self, root, registry, ingest, caplog):
        # Two neighbouring cells; the Gaia star sits in the lower one.
        low, high = 4_000_000, 4_000_001
        g_ra, g_dec = centre(low)
        h_ra, h_dec = centre(high)
        hip = hip_rows(
            [{"id": 42, "ra": h_ra, "dec": h_dec, "mag": 2.0, "parallax": 30.0}]
        )
        ingest([(HIP, hip)])
        gaia: list[dict] = [
            {"id": 1, "ra": g_ra, "dec": g_dec, "mag": 2.1, "parallax": 31.0}
        ]
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        older, newer = id_of(root, HIP, 42), id_of(root, GAIA, 1)
        assert newer < older

        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        with caplog.at_level(logging.WARNING):
            result = ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        assert result.entry["counts"]["merged"] == 1
        assert id_of(root, GAIA, 1) == older
        current = Registry(root)
        merges = current.merges(3).to_pylist()
        assert merges[0]["survivor"] == older and merges[0]["loser"] == newer
        assert (
            str(older) in merges[0]["evidence"] and str(newer) in merges[0]["evidence"]
        )
        assert any(
            str(older) in r.message and str(newer) in r.message
            for r in caplog.records
            if r.levelno == logging.WARNING
        )
        assert f"{newer} → alias of {older}" in result.report
        assert current.unreviewed() == [3]

        point = by_id(table_rows(root, "point"))
        assert newer not in point
        assert point[older]["astrometry_source"] == "gaia"
        assert point[older]["parallax"] == 31.0 and point[older]["hp"] == 2.0
        meta = by_id(table_rows(root, "metadata"))
        assert meta[newer]["alias_target"] == older and meta[newer]["mask"] == 0
        assert meta[newer]["cross_ids"] is None
        assert {c["catalogue"] for c in meta[older]["cross_ids"]} == {"gaia", "hip"}

        # The next ingest keeps the alias and finds the Gaia id through it.
        result = ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        assert result.entry["counts"]["merged"] == 0
        assert by_id(table_rows(root, "metadata"))[newer]["alias_target"] == older

    def test_merge_across_a_region_edge(self, root, ingest):
        (ra_a, dec_a), (ra_b, dec_b) = straddle(200)
        hip_by_id_only = Source("hip", "hip", "2007", home=1)
        gaia: list[dict] = [{"id": 1, "ra": ra_a, "dec": dec_a, "mag": 3.0}]
        hip = hip_rows([{"id": 42, "ra": ra_b, "dec": dec_b, "mag": 3.1}])
        ingest([(GAIA, gaia_rows(gaia))])
        ingest([(GAIA, gaia_rows(gaia)), (hip_by_id_only, hip)])
        survivor, loser = id_of(root, GAIA, 1), id_of(root, HIP, 42)
        assert sky.region_of(ids.cell_of(survivor)) == 200
        assert sky.region_of(ids.cell_of(loser)) != 200

        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        result = ingest([(GAIA, gaia_rows(gaia)), (hip_by_id_only, hip)])
        assert result.entry["counts"]["merged"] == 1
        assert id_of(root, HIP, 42) == survivor
        registry = Registry(root)
        point = registry.read_table("point", 200)
        assert point is not None
        assert by_id(point)[survivor]["hp"] == pytest.approx(3.1)
        loser_region = sky.region_of(ids.cell_of(loser))
        assert registry.read_table("point", loser_region) is None
        meta = by_id(table_rows(root, "metadata"))
        assert meta[loser]["alias_target"] == survivor
        assert {c["catalogue"] for c in meta[survivor]["cross_ids"]} == {"gaia", "hip"}

        # Next time the cross-id still comes over from the alias's region.
        result = ingest([(GAIA, gaia_rows(gaia)), (hip_by_id_only, hip)])
        assert result.entry["counts"]["merged"] == 0
        meta = by_id(table_rows(root, "metadata"))
        assert {c["catalogue"] for c in meta[survivor]["cross_ids"]} == {"gaia", "hip"}

    def test_same_ingest_lower_number_survives(self, root, ingest):
        low, high = 4_100_000, 4_100_001
        g_ra, g_dec = centre(high)
        h_ra, h_dec = centre(low)
        gaia: list[dict] = [{"id": 1, "ra": g_ra, "dec": g_dec, "mag": 2.1}]
        hip = hip_rows([{"id": 42, "ra": h_ra, "dec": h_dec, "mag": 2.0}])
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        gaia_id, hip_id = id_of(root, GAIA, 1), id_of(root, HIP, 42)
        assert hip_id < gaia_id
        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        assert id_of(root, GAIA, 1) == hip_id

    def test_review(self, root, backup, ingest, monkeypatch):
        low, high = 4_200_000, 4_200_001
        gaia: list[dict] = [
            {"id": 1, "ra": centre(low)[0], "dec": centre(low)[1], "mag": 2.0}
        ]
        hip = hip_rows([{"id": 42, "ra": centre(high)[0], "dec": centre(high)[1]}])
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        assert Registry(root).unreviewed() == [2]
        monkeypatch.setattr(cli_module, "REGISTRY_BACKUP_DIR", backup)
        monkeypatch.setattr(
            sys, "argv", ["space-map-extrasolar", "--root", str(root), "review", "2"]
        )
        cli_module.cli()
        registry = Registry(root)
        assert registry.unreviewed() == []
        assert registry.ingests[1]["reviewed"]
        host = registry.manifest["host"]
        copied = json.loads((backup / host / "manifest.json").read_text())
        assert copied["ingests"][1]["reviewed"] == registry.ingests[1]["reviewed"]


class TestRegistryViews:
    """A run stores the registry part of the view of each region at its first
    read. A later read gives what the registry gives then, without the IDs
    that the run superseded or dropped since."""

    def views(self, run: IngestRun) -> list[tuple]:
        found = []
        for region in HOOD:
            xids, dead = run._registry_xids(region)
            candidates = run._registry_candidates(region)
            found.append((xids.to_pylist(), dead.tolist(), candidates.to_pylist()))
        return found

    def stored_and_built(self, run: IngestRun) -> list[tuple]:
        """The views read from the staging, which the registry gives again."""
        directory = run.staging / engine.VIEW_DIR
        self.views(run)
        assert len(list(directory.glob("*/*.parquet"))) == 2 * len(HOOD)
        stored = self.views(run)
        shutil.rmtree(directory)
        assert stored == self.views(run)
        return stored

    def test_a_stored_view_reads_as_the_registry_builds_it(self, root, backup, ingest):
        gaia = [star(1, mag=3.0), star(2, 30, mag=4.0)]
        hip = [star(7, 60, mag=5.0), star(8, 90, mag=6.0)]
        note = star("n", claims=[claim("gaia", "dr3", 1)])
        passes = [(GAIA, gaia_rows(gaia)), (HIP, hip_rows(hip))]
        ingest([*passes, (NOTES, name_rows([note]))])
        alias, retired = id_of(root, HIP, 7), id_of(root, HIP, 8)
        # Gaia 2 takes Hipparcos 7, and Hipparcos 8 has no row.
        gaia[1]["claims"] = [claim("hip", "2007", 7)]
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip_rows(hip[:1]))], max_retired=1)
        survivor = id_of(root, GAIA, 2)
        assert id_of(root, HIP, 7) == survivor != alias

        with IngestRun.start(root, backup, (POINT,), META) as run:
            views = self.stored_and_built(run)
        xids = [row for view in views for row in view[0]]
        assert {row["catalogue"] for row in xids} == {"gaia", "hip"}
        keys = {row["key"] for row in xids}
        assert survivor in keys and alias not in keys
        assert [id_ for view in views for id_ in view[1]] == [retired]
        candidates = {row["key"] for view in views for row in view[2]}
        assert candidates == {id_of(root, GAIA, 1), survivor}

    def test_a_later_pass_reads_the_stored_view_and_the_rows_of_the_run(
        self, root, backup, ingest, monkeypatch
    ):
        ingest([(GAIA, gaia_rows([star(1, mag=3.0)]))])
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia_rows([star(1, mag=3.0), star(2, 30, mag=4.0)])])
            assert not run._cache and not run._run_cache

            def unread(*args, **kwargs):
                raise AssertionError("read the xids of the registry")

            with monkeypatch.context() as patched:
                patched.setattr(run.registry, "read_xids", unread)
                both = [star(7, 0.3, mag=3.1), star(8, 30.3, mag=4.1)]
                counts = run.add(HIP, [hip_rows(both)])
            assert counts["by_position"] == 2
            run.commit()
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 1)
        assert id_of(root, HIP, 8) == id_of(root, GAIA, 2)

    def test_a_stored_view_leaves_out_a_superseded_id(self, root, backup, ingest):
        ingest([(GAIA, gaia_rows([star(1, mag=3.0), star(2, 30, mag=4.0)]))])
        kept, superseded = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        dr3 = [("gaia", "dr3")]
        with IngestRun.start(root, backup, (POINT,), META) as run:
            dr4 = star(1, mag=3.0, claims=[claim("gaia", "dr3", 1)])
            run.add(GAIA_NEXT, [gaia_rows([dr4])])
            assert run.links(REGION, dr3)["catalogue_id"].to_pylist() == ["1", "2"]
            # The superseded IDs settle at the first pass that supersedes nothing.
            run.add(HIP, [hip_rows([star(7, 200, mag=5.0)])])
            assert run.links(REGION, dr3)["catalogue_id"].to_pylist() == ["1"]
            views = self.stored_and_built(run)
        assert [id_ for view in views for id_ in view[1]] == [superseded]
        assert [row["key"] for view in views for row in view[2]] == [kept]

    def test_a_stored_view_leaves_out_a_dropped_id(self, root, backup, ingest):
        ingest([(GAIA, gaia_rows([star(1, mag=3.0), star(2, 30, mag=4.0)]))])
        kept, unreached = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        dr3 = [("gaia", "dr3")]
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            assert run.links(REGION, dr3)["catalogue_id"].to_pylist() == ["1", "2"]
            dropped, _ = run.drop_unreached(np.array([kept, unreached]))
            assert dropped.tolist() == [unreached]
            assert run.links(REGION, dr3)["catalogue_id"].to_pylist() == ["1"]
            views = self.stored_and_built(run)
            # No row of a later pass matches the dropped star.
            counts = run.add(HIP, [hip_rows([star(7, 30.3, mag=4.1)])])
            assert "by_position" not in counts and counts["new"] == 1
        assert [id_ for view in views for id_ in view[1]] == [unreached]
        assert [row["key"] for view in views for row in view[2]] == [kept]

    def test_a_region_leaves_the_keys_its_rows_do_not_reach(self, root, backup, ingest):
        ingest([(GAIA, gaia_rows([star(1, mag=3.0), star(2, 30, mag=4.0)]))])
        kept, unreached = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            keys = np.array([unreached, kept, kept])
            left = run.unreached_in(REGION, keys)
            assert left.tolist() == [unreached]
            assert run.unreached(left).tolist() == run.unreached(keys).tolist()
            # Another region's rows reach nothing of these.
            assert run.unreached_in(REGION + 1, keys).tolist() == sorted(
                [kept, unreached]
            )


class TestACorrectedPlace:
    """A kept ID takes its row's place again when a catalogue corrects it, so
    the next ingest matches it there and no longer at the old place."""

    @staticmethod
    def place(root, id_) -> dict:
        registry = Registry(root)
        region = int(sky.region_of(ids.cell_of(np.array([id_])))[0])
        [found] = [r for r in registry.positions(region).to_pylist() if r["id"] == id_]
        return found

    def test_the_record_follows_the_row(self, root, ingest):
        ingest([(GAIA, gaia_rows([star(1, mag=5.0)]))])
        id_ = id_of(root, GAIA, 1)
        moved = gaia_rows([star(1, 30, mag=5.0)])
        result = ingest([(GAIA, moved)])
        assert id_of(root, GAIA, 1) == id_
        assert result.entry["counts"]["repositioned"] == 1
        found = self.place(root, id_)
        assert (found["ra"], found["dec"]) == pytest.approx(near(30))
        assert (found["source"], found["ingest"]) == ("gaia", 2)
        hip = hip_rows([star(7, 30.2, mag=5.0), star(8, 0, mag=5.0)])
        result = ingest([(GAIA, moved), (HIP, hip)])
        assert result.entry["counts"]["repositioned"] == 0
        assert id_of(root, HIP, 7) == id_
        assert id_of(root, HIP, 8) not in (0, id_)

    def test_a_shift_within_the_tolerance_writes_nothing(self, root, ingest):
        ingest([(GAIA, gaia_rows([star(1, mag=5.0)]))])
        result = ingest([(GAIA, gaia_rows([star(1, 0.05, mag=5.0)]))])
        assert result.entry["counts"]["repositioned"] == 0
        assert self.place(root, id_of(root, GAIA, 1))["ingest"] == 1

    def test_the_first_source_gives_the_place(self, root, ingest):
        """A Gaia row that claims Hip 7 places the ID that Hip 7 minted, as it
        would a new object. The row has no magnitude, so the record keeps
        Hipparcos's."""
        hip = (HIP, hip_rows([star(7, mag=5.0)]))
        ingest([hip])
        id_ = id_of(root, HIP, 7)
        gaia = gaia_rows([star(1, 3, claims=[claim("hip", "2007", 7)])])
        result = ingest([(GAIA, gaia), hip])
        assert id_of(root, GAIA, 1) == id_
        assert result.entry["counts"]["repositioned"] == 1
        found = self.place(root, id_)
        assert (found["ra"], found["dec"]) == pytest.approx(near(3))
        assert (found["source"], found["mag"]) == ("gaia", 5.0)
        assert found["pos_error"] == pytest.approx(0.01)

    @pytest.mark.parametrize(("apart", "moves"), [(1.5, False), (30, True)])
    def test_a_less_certain_row_moves_the_record_beyond_its_error(
        self, root, ingest, apart, moves
    ):
        ingest([(GAIA, gaia_rows([star(1, mag=5.0)]))])
        rows = gaia_rows([star(1, apart, mag=5.0, error=2.0)])
        result = ingest([(GAIA, rows)])
        assert result.entry["counts"]["repositioned"] == int(moves)
        found = self.place(root, id_of(root, GAIA, 1))
        assert found["ingest"] == (2 if moves else 1)

    def test_a_place_in_a_neighbouring_region(self, root, ingest):
        """The ID stays in its region, whose hood holds the new place, and
        matches there."""
        (ra_a, dec_a), (ra_b, dec_b) = straddle(100)
        out = sky.position_angle(ra_a, dec_a, ra_b, dec_b)
        ra_c, dec_c = offset(ra_b, dec_b, 20, float(out))
        region = int(sky.region_of(sky.cells(np.array([ra_c]), np.array([dec_c])))[0])
        assert region in sky.neighbour_regions(100)
        ingest([(GAIA, gaia_rows([{"id": 1, "ra": ra_a, "dec": dec_a, "mag": 4.0}]))])
        id_ = id_of(root, GAIA, 1)
        moved = gaia_rows([{"id": 1, "ra": ra_c, "dec": dec_c, "mag": 4.0}])
        ingest([(GAIA, moved)])
        assert id_of(root, GAIA, 1) == id_
        assert sky.region_of(ids.cell_of(id_)) == 100
        found = self.place(root, id_)
        assert (found["ra"], found["dec"]) == pytest.approx((ra_c, dec_c))
        hip = hip_rows([{"id": 7, "ra": ra_c, "dec": dec_c, "mag": 4.0}])
        ingest([(GAIA, moved), (HIP, hip)])
        assert id_of(root, HIP, 7) == id_


class TestRetire:
    """An ID with no row left retires and never comes back."""

    def test_retire_and_no_reuse(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(9, 60, mag=4.0)])
        ingest([(GAIA, gaia), (HIP, hip)])
        hip_id = id_of(root, HIP, 9)
        # The brighter Gaia star took serial 0 of the cell.
        assert ids.decode(hip_id) == (1, 1, CELL)

        with pytest.raises(RegistryError, match="retire"):
            ingest([(GAIA, gaia)])
        assert Registry(root).last_ingest == 1

        result = ingest([(GAIA, gaia)], max_retired=1)
        assert result.entry["counts"]["retired"] == 1
        assert id_of(root, HIP, 9) == 0
        assert hip_id not in by_id(table_rows(root, "metadata"))

        ingest([(GAIA, gaia), (HIP, hip)])
        again = id_of(root, HIP, 9)
        assert again not in (0, hip_id)
        assert ids.cell_of(again) == ids.cell_of(hip_id)
        assert ids.serial_of(again) == ids.serial_of(hip_id) + 1

    def test_partial_input_retires_nothing(self, root, backup):
        gaia = gaia_rows([star(1, mag=3.0), star(2, 30, mag=4.0)])
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia])
            run.commit()
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia.slice(0, 1)], complete=False)
            result = run.commit()
        assert result.entry["counts"]["retired"] == 0
        assert not result.entry["complete"]
        assert id_of(root, GAIA, 2) != 0

    def test_an_alias_of_a_retired_id_gets_a_new_id(self, root, ingest):
        # The last row's view holds the alias's region, without the survivor's.
        (ra_s, dec_s), (ra_a, dec_a) = straddle(200)
        alias_region = int(
            sky.region_of(sky.cells(np.array([ra_a]), np.array([dec_a]))[0])
        )
        far = set(sky.neighbour_regions(200)) | {200}
        row_region = next(
            r for r in sky.neighbour_regions(alias_region) if r not in far
        )
        ra_r, dec_r = centre(sky.region_cells(row_region)[0])
        hip_by_id_only = Source("hip", "hip", "2007", home=1)
        gaia: list[dict] = [{"id": 1, "ra": ra_s, "dec": dec_s, "mag": 3.0}]
        hip = [{"id": 42, "ra": ra_a, "dec": dec_a, "mag": 3.1}]
        ingest([(GAIA, gaia_rows(gaia))])
        ingest([(GAIA, gaia_rows(gaia)), (hip_by_id_only, hip_rows(hip))])
        survivor, alias = id_of(root, GAIA, 1), id_of(root, HIP, 42)
        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        ingest([(GAIA, gaia_rows(gaia)), (hip_by_id_only, hip_rows(hip))])
        assert id_of(root, HIP, 42) == survivor
        assert ingest([], max_retired=1).entry["counts"]["retired"] == 1

        moved = [{"id": 42, "ra": ra_r, "dec": dec_r, "mag": 3.1}]
        result = ingest([(hip_by_id_only, hip_rows(moved))])
        assert result.entry["sources"][0].get("retired_hits") == 1
        assert id_of(root, HIP, 42) not in (0, survivor, alias)
        assert survivor not in by_id(table_rows(root, "point"))


class TestDeletedLinks:
    """Only a row of an id's own catalogue takes the id off an object: its
    link elsewhere deletes the older links of the id."""

    @staticmethod
    def cross_ids(root, id_) -> set[str]:
        rows = by_id(table_rows(root, "metadata"))
        return {x["catalogue_id"] for x in rows[id_]["cross_ids"] or []}

    @staticmethod
    def holders(root, catalogue: str, release: str, catalogue_id: object) -> list:
        """The live end of each link of the id that holds."""
        registry = Registry(root)
        found = []
        for region in registry.part_regions("xids"):
            xids = registry.read_xids(region)
            found += [
                row["id"]
                for row in xids.to_pylist()
                if (row["catalogue"], row["release"], row["catalogue_id"])
                == (catalogue, release, str(catalogue_id))
            ]
        return sorted(registry.live_end(np.array(found, np.int64)).tolist())

    @staticmethod
    def deleted(root) -> list[tuple[int, str]]:
        """(ingest of the link, catalogue id) of each deleted link."""
        files = sorted((root / "registry" / "segments").glob("*/deleted/*.parquet"))
        rows = [row for path in files for row in pq.read_table(path).to_pylist()]
        return [(row["ingest"], row["catalogue_id"]) for row in rows]

    def test_an_own_row_that_mints_elsewhere_leaves_its_old_object(self, root, ingest):
        """Hip 7, matched to star 1, is kept off it (as the DESI and SDSS
        spectra that a redshift limit released at ingest 16) and mints an
        object of its own: its link on star 1 is deleted, for good."""
        gaia = gaia_rows([star(1, mag=5.0)])
        ingest([(GAIA, gaia), (HIP, hip_rows([star(7, 0.1, mag=5.0)]))])
        first = id_of(root, HIP, 7)
        assert first == id_of(root, GAIA, 1) != 0
        exclude = pa.array([[first]], pa.list_(pa.int64()))
        hip = hip_rows([star(7, 0.1, mag=5.0)]).append_column("match_exclude", exclude)
        result = ingest([(GAIA, gaia), (HIP, hip)])
        new = id_of(root, HIP, 7)
        assert new not in (0, first)
        assert result.entry["deleted"] == {"hip/2007": 1}
        assert "deleted links: 1" in result.report
        assert self.holders(root, "hip", "2007", 7) == [new]
        assert self.cross_ids(root, first) == {"1"}
        assert self.cross_ids(root, new) == {"7"}
        result = ingest([(GAIA, gaia), (HIP, hip)])
        assert result.entry["deleted"] == {}
        assert id_of(root, HIP, 7) == new
        assert self.deleted(root) == [(1, "7")]

    def test_an_own_row_far_away_deletes_across_regions(self, root, ingest):
        """Hip 7 moves out of the hood of star 1, whose region files its old
        link: the link is deleted all the same."""
        gaia = gaia_rows([star(1, mag=5.0)])
        ingest([(GAIA, gaia), (HIP, hip_rows([star(7, 0.1, mag=5.0)]))])
        first = id_of(root, HIP, 7)
        far = centre(9_000_123)
        assert sky.region_of(np.array([9_000_123]))[0] not in HOOD
        moved = {"id": 7, "ra": far[0], "dec": far[1], "mag": 5.0}
        ingest([(GAIA, gaia), (HIP, hip_rows([moved]))])
        new = id_of(root, HIP, 7)
        assert new not in (0, first)
        assert self.holders(root, "hip", "2007", 7) == [new]
        assert self.cross_ids(root, first) == {"1"}

    def test_a_far_claim_of_another_catalogue_takes_nothing(self, root, ingest):
        """Gaia 1 holds on star A. A Hipparcos row far away claims it (as an
        exoplanet.eu host claimed TOI-2079's Gaia id at ingest 16), and its
        view misses A: the claim links nothing, at every ingest."""
        a, b = centre(5_000_123), centre(9_000_123)
        gaia = (GAIA, gaia_rows([{"id": 1, "ra": a[0], "dec": a[1], "mag": 5.0}]))
        ingest([gaia])
        star_a = id_of(root, GAIA, 1)
        host = {
            "id": 9,
            "ra": b[0],
            "dec": b[1],
            "mag": 5.0,
            "claims": [claim("gaia", "dr3", 1)],
        }
        for _ in range(2):
            result = ingest([gaia, (HIP, hip_rows([host]))])
            assert "an id that an object holds elsewhere: 1" in result.report
            assert result.entry["deleted"] == {}
            assert self.holders(root, "gaia", "dr3", 1) == [star_a]
            assert self.cross_ids(root, star_a) == {"1"}
            assert self.cross_ids(root, id_of(root, HIP, 9)) == {"9"}

    def test_a_far_claim_meets_the_own_link_of_the_same_ingest(self, root, ingest):
        """Hip 7 is new. Star 2, far away and of an earlier pass, claims it,
        and the Hipparcos row links it to star 1: the claim links nothing,
        though no older ingest holds the id."""
        a, b = centre(5_000_123), centre(9_000_123)
        gaia = gaia_rows(
            [
                {"id": 1, "ra": a[0], "dec": a[1], "mag": 5.0},
                {
                    "id": 2,
                    "ra": b[0],
                    "dec": b[1],
                    "mag": 5.0,
                    "claims": [claim("hip", "2007", 7)],
                },
            ]
        )
        hip = hip_rows([{"id": 7, "ra": a[0], "dec": a[1], "mag": 5.0}])
        for _ in range(2):
            result = ingest([(GAIA, gaia), (HIP, hip)])
            star_1, star_2 = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
            assert "an id that an object holds elsewhere: 1" in result.report
            assert self.holders(root, "hip", "2007", 7) == [star_1]
            assert self.cross_ids(root, star_1) == {"1", "7"}
            assert self.cross_ids(root, star_2) == {"2"}

    def test_a_link_left_by_a_retired_id_is_deleted_uncounted(self, root, ingest):
        """Star 1 retires as hip 7 moves far away: its link on star 1 is
        deleted, but no served object loses it, so the cap and the report
        leave it out."""
        ingest([(GAIA, gaia_rows([star(1, mag=5.0)])), (HIP, hip_rows([star(7, 0.1)]))])
        first = id_of(root, HIP, 7)
        far = centre(9_000_123)
        moved = {"id": 7, "ra": far[0], "dec": far[1], "mag": 5.0}
        result = ingest([(HIP, hip_rows([moved]))], max_retired=1, max_deleted=0)
        assert result.entry["counts"]["retired"] == 1
        assert result.entry["deleted"] == {}
        assert "deleted links: 0" in result.report
        assert self.holders(root, "hip", "2007", 7) == [id_of(root, HIP, 7)]
        assert id_of(root, HIP, 7) not in (0, first)
        assert self.deleted(root) == [(1, "7")]

    def test_a_claim_of_an_id_whose_holder_retires_takes_it(self, root, ingest):
        """Gaia DR4 supersedes DR3: star A, with no DR4 row, retires, and a
        DR4 row far away that claims A's DR3 id takes it, deleting nothing."""
        a, b = centre(5_000_123), centre(9_000_123)
        ingest([(GAIA, gaia_rows([{"id": 1, "ra": a[0], "dec": a[1], "mag": 5.0}]))])
        star_a = id_of(root, GAIA, 1)
        dr4 = {
            "id": 1,
            "ra": b[0],
            "dec": b[1],
            "mag": 5.0,
            "claims": [claim("gaia", "dr3", 1)],
        }
        result = ingest([(GAIA_NEXT, gaia_rows([dr4]))], max_retired=1)
        assert result.entry["counts"]["retired"] == 1
        new = id_of(root, GAIA_NEXT, 1)
        assert id_of(root, GAIA, 1) == new not in (0, star_a)
        assert self.deleted(root) == []
        assert "holds elsewhere" not in result.report

    def test_two_passes_of_a_release_keep_both_places(self, root, ingest):
        """Hip 7 is on star 1. One pass of the release finds it there; the
        other, far away, gives it a new object. Neither deletes the other's
        link, and the next ingests write and delete nothing."""
        near_pass = Source(
            "hip-near", "hip", "2007", home=1, matcher=PositionMatcher(), kind="star"
        )
        gaia = (GAIA, gaia_rows([star(1, mag=5.0)]))
        ingest([gaia, (HIP, hip_rows([star(7, 0.1, mag=5.0)]))])
        first = id_of(root, HIP, 7)
        far = centre(9_000_123)
        passes = [
            gaia,
            (near_pass, hip_rows([star(7, 0.1, mag=5.0)])),
            (HIP, hip_rows([{"id": 7, "ra": far[0], "dec": far[1], "mag": 5.0}])),
        ]
        ingest(passes)
        new = id_of(root, HIP, 7)
        assert new not in (0, first)
        for _ in range(3):
            assert self.holders(root, "hip", "2007", 7) == sorted([first, new])
            assert self.deleted(root) == []
            assert "7" in self.cross_ids(root, first)
            assert self.cross_ids(root, new) == {"7"}
            assert ingest(passes).entry["counts"]["deleted"] == 0

    def test_a_label_that_moves_leaves_its_old_object(self, root, backup):
        """A node's ids split over two rows: the label that moves to the new
        row's object leaves the old one."""
        for rows in (WHOLE, SPLIT):
            with IngestRun.start(root, backup, (NODE_TABLE,), META) as run:
                run.add(NODES, [node_rows(rows)])
                result = run.commit()
        whole = id_of(root, Source("x", "node", "wds", home=1), "1 AB")
        outer = id_of(root, Source("x", "node", "wds", home=1), "1 AB,C")
        assert outer not in (0, whole)
        assert result.entry["deleted"] == {"node/wds": 1}
        assert self.holders(root, "node", "wds", "1 AB,C") == [outer]
        assert self.cross_ids(root, whole) == {"1 AB"}
        assert self.cross_ids(root, outer) == {"1 AB,C"}

    def test_a_link_of_an_id_that_the_run_merges(self, root, ingest):
        """The run merges hip 42's object, of a neighbour region, into star 1
        and links hip 42 to a new object: the link of the merged ID is
        deleted, and star 1 does not inherit it."""
        (ra_s, dec_s), (ra_b, dec_b) = straddle(200)
        hip = Source("hip", "hip", "2007", home=1)
        gaia = [{"id": 1, "ra": ra_s, "dec": dec_s, "mag": 3.0}]
        name = {
            "id": "N",
            "ra": ra_b,
            "dec": dec_b,
            "claims": [claim("hip", "2007", 42)],
        }
        ingest([(GAIA, gaia_rows(gaia))])
        ingest(
            [
                (GAIA, gaia_rows(gaia)),
                (hip, hip_rows([{"id": 42, "ra": ra_b, "dec": dec_b, "mag": 3.1}])),
                (NAMES, name_rows([name])),
            ]
        )
        survivor, loser = id_of(root, GAIA, 1), id_of(root, hip, 42)
        assert sky.region_of(ids.cell_of(survivor)) != sky.region_of(ids.cell_of(loser))
        gaia[0]["claims"] = [claim("iau", "wgsn", "N")]
        rows = hip_rows([{"id": 42, "ra": ra_b, "dec": dec_b, "mag": 3.1}])
        exclude = pa.array([[survivor, loser]], pa.list_(pa.int64()))
        passes = [
            (GAIA, gaia_rows(gaia)),
            (hip, rows.append_column("match_exclude", exclude)),
        ]
        result = ingest(passes)
        assert result.entry["counts"]["merged"] == 1
        assert result.entry["deleted"] == {"hip/2007": 1}
        assert id_of(root, NAMES, "N") == survivor
        new = id_of(root, hip, 42)
        assert new not in (0, survivor, loser)
        assert self.cross_ids(root, survivor) == {"1", "N"}
        assert self.cross_ids(root, new) == {"42"}
        ingest(passes)
        assert id_of(root, hip, 42) == new
        assert self.cross_ids(root, survivor) == {"1", "N"}

    def test_a_source_that_is_not_permanent_neither_deletes_nor_loses(
        self, root, ingest
    ):
        """A note's claim moves its link from star 1 to star 2 and deletes
        nothing; a Hipparcos row far away that claims the note's id takes it
        too, as the note's links hold only until the next ingest."""
        gaia = (GAIA, gaia_rows([star(1, mag=5.0), star(2, 30, mag=6.0)]))
        one, two = ("gaia", "dr3", 1), ("gaia", "dr3", 2)
        note = {"id": "x", "ra": RA, "dec": DEC}
        ingest([gaia, (NOTES, name_rows([{**note, "claims": [claim(*one)]}]))])
        star_1, star_2 = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        assert id_of(root, NOTES, "x") == star_1
        notes = (NOTES, name_rows([{**note, "claims": [claim(*two)]}]))
        ingest([gaia, notes])
        assert id_of(root, NOTES, "x") == star_2
        assert self.cross_ids(root, star_1) == {"1"}
        far = centre(9_000_123)
        host = {"id": 9, "ra": far[0], "dec": far[1], "mag": 5.0}
        hip = hip_rows([{**host, "claims": [claim("notes", "1", "x")]}])
        result = ingest([gaia, (HIP, hip), notes])
        assert "holds elsewhere" not in result.report
        assert self.deleted(root) == []

    def test_more_deletes_than_the_cap_refuse_the_ingest(self, root, ingest):
        """An ingest that would delete more links than its cap commits
        nothing."""
        gaia = gaia_rows([star(1, mag=5.0)])
        ingest([(GAIA, gaia), (HIP, hip_rows([star(7, 0.1, mag=5.0)]))])
        first = id_of(root, HIP, 7)
        exclude = pa.array([[first]], pa.list_(pa.int64()))
        hip = hip_rows([star(7, 0.1, mag=5.0)]).append_column("match_exclude", exclude)
        with pytest.raises(RegistryError, match="delete 1 links, over the cap of 0"):
            ingest([(GAIA, gaia), (HIP, hip)], max_deleted=0)
        assert Registry(root).last_ingest == 1
        assert not (root / "registry" / "segments" / "000002").exists()
        assert id_of(root, HIP, 7) == first
        assert (
            ingest([(GAIA, gaia), (HIP, hip)], max_deleted=1).entry["counts"]["deleted"]
            == 1
        )

    def test_a_run_that_stops_before_its_deletes_leaves_no_trace(
        self, root, ingest, monkeypatch
    ):
        """Killed between its regions and its deletes, a run leaves no
        committed segment; the next one records the deletes."""
        gaia = gaia_rows([star(1, mag=5.0)])
        ingest([(GAIA, gaia), (HIP, hip_rows([star(7, 0.1, mag=5.0)]))])
        first = id_of(root, HIP, 7)
        manifest = (root / "registry" / "manifest.json").read_text()
        exclude = pa.array([[first]], pa.list_(pa.int64()))
        hip = hip_rows([star(7, 0.1, mag=5.0)]).append_column("match_exclude", exclude)

        monkeypatch.setattr(IngestRun, "abort", lambda self: self._release())
        monkeypatch.setattr(
            Registry,
            "record_deletes",
            lambda self, *a: (_ for _ in ()).throw(KeyboardInterrupt),
        )
        with pytest.raises(KeyboardInterrupt):
            ingest([(GAIA, gaia), (HIP, hip)])
        segment = root / "registry" / "segments" / "000002"
        assert list((segment / "xids").glob("*.parquet"))
        assert (root / "registry" / "manifest.json").read_text() == manifest
        assert id_of(root, HIP, 7) == first
        assert self.cross_ids(root, first) == {"1", "7"}

        monkeypatch.undo()
        ingest([(GAIA, gaia), (HIP, hip)])
        assert id_of(root, HIP, 7) not in (0, first)
        assert self.cross_ids(root, first) == {"1"}
        assert self.deleted(root) == [(1, "7")]


class TestAnIdMovesWithItsClaims:
    """An id that a claim linked follows the row's claims to another object,
    as OpenNGC's NGC 6960 moves from the Cygnus Loop to the Western Veil."""

    gaia = (GAIA, gaia_rows([star(1, mag=5.0), star(2, 100, 90, mag=5.0)]))

    @staticmethod
    def hip(
        *claimed: int, apart: bool = False, link: str | None = None, twin: bool = False
    ) -> tuple[Source, pa.Table]:
        """Hip 7 on star 1, or apart from both stars, claiming these Gaia ids,
        with a link to a name and hip 8 as its twin. Hip 8 mints apart."""
        row = star(7, 50 if apart or link else 0.1, 270, mag=5.0)
        row["claims"] = [claim("gaia", "dr3", n) for n in claimed] or None
        found = [row, star(8, 50, 180, mag=6.0)]
        links = [[claim("iau", "wgsn", link)] if link else None, None]
        twins = [["8"] if twin else None, None]
        table = hip_rows(found).append_column("links", pa.array(links, CLAIMS))
        return HIP, table.append_column("twins", pa.array(twins, pa.list_(pa.string())))

    def test_the_id_moves_and_leaves_its_old_object(self, root, ingest):
        ingest([self.gaia, self.hip(1)])
        star_1, star_2 = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        assert id_of(root, HIP, 7) == star_1
        result = ingest([self.gaia, self.hip(2)])
        assert result.entry["sources"][1]["moved_ids"] == 1
        assert result.entry["counts"]["merged"] == 0
        assert result.entry["deleted"] == {"hip/2007": 1}
        assert f"hip/2007/7 leaves {star_1} for {star_2}" in result.report
        assert id_of(root, HIP, 7) == star_2
        assert TestDeletedLinks.holders(root, "hip", "2007", 7) == [star_2]
        assert TestDeletedLinks.cross_ids(root, star_1) == {"1"}
        assert TestDeletedLinks.cross_ids(root, star_2) == {"2", "7"}
        result = ingest([self.gaia, self.hip(2)])
        assert "moved_ids" not in result.entry["sources"][1]
        assert id_of(root, HIP, 7) == star_2

    def test_a_claim_of_its_object_keeps_the_id(self, root, ingest):
        """The claim of star 2 asks to join it to star 1, which keeps the id."""
        ingest([self.gaia, self.hip(1)])
        result = ingest([self.gaia, self.hip(1, 2)])
        assert "moved_ids" not in result.entry["sources"][1]
        assert id_of(root, HIP, 7) == id_of(root, GAIA, 1)
        assert result.entry["deleted"] == {}

    def test_a_link_of_its_object_keeps_the_id(self, root, ingest):
        """A name of star 1 linked hip 7 there: the link holds it."""
        names = (NAMES, name_rows([{**star("n"), "claims": [claim("gaia", "dr3", 1)]}]))
        ingest([self.gaia, names, self.hip(link="n")])
        star_1 = id_of(root, GAIA, 1)
        assert id_of(root, HIP, 7) == star_1
        result = ingest([self.gaia, names, self.hip(2, link="n")])
        assert "moved_ids" not in result.entry["sources"][2]
        assert id_of(root, HIP, 7) == star_1
        assert result.entry["deleted"] == {}

    def test_a_twin_on_its_object_keeps_the_id(self, root, ingest):
        """Hip 8 is a twin of hip 7 on star 1: it holds hip 7 there."""
        ingest([self.gaia, self.hip(1)])
        star_1 = id_of(root, GAIA, 1)
        ingest([self.gaia, self.hip(1, twin=True)])
        assert id_of(root, HIP, 8) == star_1
        result = ingest([self.gaia, self.hip(2, twin=True)])
        assert "moved_ids" not in result.entry["sources"][1]
        assert id_of(root, HIP, 7) == id_of(root, HIP, 8) == star_1

    @pytest.mark.parametrize("apart", [True, False])
    def test_an_id_that_a_claim_did_not_link_stays(self, root, ingest, apart):
        """Hip 7 minted its object apart from both stars, or a position linked
        it to star 1: its claim of star 2 joins the two objects. Star 1 holds
        a Gaia id too, so that join is refused."""
        ingest([self.gaia, self.hip(apart=apart)])
        first = id_of(root, HIP, 7)
        assert (first == id_of(root, GAIA, 1)) != apart
        result = ingest([self.gaia, self.hip(2, apart=apart)])
        assert "moved_ids" not in result.entry["sources"][1]
        assert result.entry["deleted"] == {}
        assert result.entry["counts"]["merged"] == apart

    @pytest.mark.parametrize("joined_before", [False, True])
    def test_a_moved_id_leaves_its_old_objects_catalogues(
        self, root, ingest, joined_before
    ):
        """Tyc 7 claimed hip 5's object, then moves with its claim of Gaia 2,
        which hip 5 also claims: hip 5's join of the two objects is no clash
        of Tycho ids. With `joined_before`, a name joins hip 5's object to
        another before the move."""
        tycho = Source("tyc", "tyc", "2", home=1)
        other = Source("w", "w", "1", home=1)

        def row(id_: str, arcsec: float, mint: bool, *claims: dict) -> pa.Table:
            ra, dec = near(arcsec, 180)
            return pa.table(
                {
                    "catalogue_id": [id_],
                    "mint": [mint],
                    "match_ra": [ra],
                    "match_dec": [dec],
                    "claims": pa.array([list(claims) or None], CLAIMS),
                }
            )

        def tyc(claimed: dict) -> tuple[Source, pa.Table]:
            return tycho, row("7", 0, False, claimed)

        def hip(*claims: dict) -> tuple[Source, pa.Table]:
            return HIP, hip_rows([{**star(5, mag=5.0), "claims": list(claims) or None}])

        ingest([hip()])
        star_a = id_of(root, HIP, 5)
        ingest([tyc(claim("hip", "2007", 5)), hip()])
        assert id_of(root, tycho, 7) == star_a
        gaia = (GAIA, gaia_rows([star(2, 100, 90, mag=5.0)]))
        before = []
        if joined_before:
            names = name_rows(
                [{**star("n"), "claims": [claim("hip", "2007", 5), claim("w", "1", 1)]}]
            )
            before = [(other, row("1", 200, True)), (NAMES, names)]
        result = ingest(
            [
                gaia,
                *before,
                tyc(claim("gaia", "dr3", 2)),
                hip(claim("gaia", "dr3", 2)),
            ]
        )
        assert result.entry["sources"][1 + len(before)]["moved_ids"] == 1
        assert "both objects hold" not in result.report
        assert id_of(root, GAIA, 2) == id_of(root, tycho, 7) == star_a
        if joined_before:
            assert id_of(root, other, 1) == star_a


class TestFailures:
    """A failed ingest leaves the previous registry and tables in force."""

    def test_failed_table_build_keeps_old_tables(self, root, ingest, monkeypatch):
        gaia = gaia_rows([star(1, mag=3.0)])
        ingest([(GAIA, gaia)])
        before = table_rows(root, "point")

        def broken(*args):
            raise RuntimeError("table build failed")

        monkeypatch.setattr(engine, "merge_by_source_order", broken)
        with pytest.raises(RuntimeError):
            ingest([(GAIA, gaia_rows([star(1, mag=3.0), star(2, 9, mag=2.0)]))])
        registry = Registry(root)
        assert registry.last_ingest == 1
        assert table_rows(root, "point").equals(before)
        assert not (root / "tables" / "point" / "000002").exists()
        assert not (root / "registry" / "segments" / "000002").exists()

    def test_a_stopped_run_keeps_its_staging_until_the_next_run(
        self, root, backup, caplog
    ):
        staging = root / "registry" / "staging" / "000001"
        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(RuntimeError),
            IngestRun.start(root, backup, (POINT,), META) as run,
        ):
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            raise RuntimeError("stopped")
        assert list((staging / "p00").rglob("*.parquet"))
        assert f"its staging stays in {staging}" in caplog.text

        with IngestRun.start(root, backup, (POINT,), META) as run:
            assert not staging.exists()
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            run.commit()
        assert id_of(root, GAIA, 1) != 0 and not staging.exists()

    def test_a_run_stopped_before_its_first_pass_names_no_staging(
        self, root, backup, caplog
    ):
        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(RuntimeError),
            IngestRun.start(root, backup, (POINT,), META),
        ):
            raise RuntimeError("stopped")
        assert "stopped before its commit" in caplog.text
        assert "staging" not in caplog.text

    def test_crash_before_commit(self, root, backup, monkeypatch):
        gaia = gaia_rows([star(1, mag=3.0)])
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(GAIA, [gaia])
            run.commit()
        manifest = (root / "registry" / "manifest.json").read_text()

        # A killed process cleans nothing up.
        monkeypatch.setattr(IngestRun, "abort", lambda self: self._release())
        monkeypatch.setattr(
            Registry,
            "commit",
            lambda self, *a: (_ for _ in ()).throw(KeyboardInterrupt),
        )
        with (
            pytest.raises(KeyboardInterrupt),
            IngestRun.start(root, backup, (POINT,), META) as run,
        ):
            run.add(GAIA, [gaia_rows([star(1, mag=3.0), star(2, 9, mag=2.0)])])
            run.commit()
        assert (root / "registry" / "manifest.json").read_text() == manifest
        assert (root / "registry" / "segments" / "000002").exists()
        assert list((root / "registry" / "staging").glob(f"*/{engine.VIEW_DIR}/*"))
        assert id_of(root, GAIA, 2) == 0
        assert table_rows(root, "point").num_rows == 1

        monkeypatch.undo()
        with IngestRun.start(root, backup, (POINT,), META) as run:
            assert run.ingest == 2
            assert not (root / "registry" / "segments" / "000002").exists()
            assert not list((root / "registry" / "staging").glob("*"))
            run.add(GAIA, [gaia_rows([star(1, mag=3.0), star(2, 9, mag=2.0)])])
            run.commit()
        assert id_of(root, GAIA, 2) != 0

    def test_failed_backup_keeps_the_ingest(
        self, root, backup, ingest, monkeypatch, caplog
    ):
        def nas_down(self, backup_root):
            raise OSError("the NAS is down")

        with monkeypatch.context() as patched, caplog.at_level(logging.ERROR):
            patched.setattr(Registry, "backup", nas_down)
            result = ingest([(GAIA, gaia_rows([star(1, mag=3.0)]))])
        assert Registry(root).last_ingest == 1 and id_of(root, GAIA, 1) != 0
        assert result.backup_error is not None and "NAS" in result.backup_error
        command = f"space-map-extrasolar --root {root} --backup-root {backup} backup"
        assert f"`{command}`" in result.report
        assert any(
            r.levelno == logging.ERROR and command in r.message for r in caplog.records
        )

        # The lock is free, and the command that the report names copies it.
        monkeypatch.setattr(sys, "argv", command.split())
        cli_module.cli()
        host = Registry(root).manifest["host"]
        assert (backup / host / "segments" / "000001").is_dir()

    def test_the_report_lists_every_event_on_request(
        self, root, backup, monkeypatch, capsys
    ):
        inputs = Tally("inputs")
        inputs.add("a kind", "row 1")
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.events.append(inputs)
            run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])
            result = run.commit()
        registry = Registry(root)
        assert registry.report(result.ingest) == result.report
        full = registry.report(result.ingest, events=True)
        assert full.startswith(result.report)
        assert full.endswith("inputs: 1\n  a kind: 1\n    row 1\n")
        argv = ["space-map-extrasolar", "--root", str(root), "report"]
        argv.append(str(result.ingest))
        monkeypatch.setattr(sys, "argv", argv)
        cli_module.cli()
        assert capsys.readouterr().out == result.report
        monkeypatch.setattr(sys, "argv", [*argv, "--all"])
        cli_module.cli()
        assert capsys.readouterr().out == full

    def test_registry_parts(self, root, ingest):
        ingest(
            [
                (GAIA, gaia_rows([star(1, mag=3.0), star(2, 1, mag=4.0)])),
                (HIP, hip_rows([star(5, 0.2, mag=3.0)])),
            ]
        )
        registry = Registry(root)
        region = sky.region_of(CELL)
        id_records = registry.read_part("ids", region)
        assert set(id_records["status"].to_pylist()) == {"live"}
        xids = registry.read_part("xids", region).to_pylist()
        links = {(x["catalogue"], x["catalogue_id"]): x["link"] for x in xids}
        assert links == {
            ("gaia", "1"): "mint",
            ("gaia", "2"): "mint",
            ("hip", "5"): "position",
        }
        assert next(x for x in xids if x["link"] == "position")["score"] >= 0
        positions = registry.read_part("positions", region)
        assert positions.num_rows == 2 and set(positions["source"].to_pylist()) == {
            "gaia"
        }
        cells = ids.cell_of(np.array(id_records["id"].to_pylist()))
        assert (np.diff(cells) >= 0).all()


@dataclass
class GaiaIds:
    """An extension that keeps the IDs it gets and files them by host."""

    name: str = "gaia-ids"
    sources: tuple[str, ...] = (GAIA.name,)
    seen: list | None = None

    def build(self, registry, ids, ingest, complete) -> ExtensionResult:
        self.seen = ids[GAIA.name].to_pylist()
        rows = ids[GAIA.name].filter(pa.array(ids[GAIA.name]["id"].to_numpy() > 0))
        return ExtensionResult(
            parts={},
            tables={"gaia-ids": rows.rename_columns(["gaia", "host"])},
            key="host",
            counts={"rows": rows.num_rows},
            report="gaia ids\n",
        )


def without_dates(path: Path) -> bytes:
    """The bytes of a commit file, without the date of the ingest."""
    if path.name == "manifest.json":
        manifest = json.loads(path.read_text())
        for entry in manifest["ingests"]:
            entry.pop("date")
        manifest.pop("created", None)
        return json.dumps(manifest).encode()
    if path.name == "report.txt":
        return path.read_bytes().split(b"\n", 1)[1]
    return path.read_bytes()


class TestCommitThreads:
    """The commit builds regions on threads and keeps the serial result."""

    def run_twice(self, root, backup) -> tuple[list[str], list[list]]:
        """A first ingest, then one with merges and retired IDs, in 8 regions."""
        cells = [CELL + n * (1 << sky.REGION_SHIFT) for n in range(8)]
        gaia, hip, later_hip = [], [], []
        for n, cell in enumerate(cells):
            ra, dec = centre(cell)
            far = offset(ra, dec, 30, 0)
            gaia += [
                {"id": 10 * n + 1, "ra": ra, "dec": dec, "mag": 3.0},
                {"id": 10 * n + 2, "ra": far[0], "dec": far[1], "mag": 4.0},
            ]
            matched = offset(ra, dec, 0.3, 90)
            alone = offset(ra, dec, 60, 180)
            hip += [
                {"id": 100 + n, "ra": matched[0], "dec": matched[1], "mag": 3.1},
                {"id": 200 + n, "ra": alone[0], "dec": alone[1], "mag": 5.0},
            ]
            if n not in (2, 6):
                later_hip += hip[-2:]
            else:
                later_hip += hip[-2:-1]
        reports, seen = [], []
        later_gaia = [dict(row) for row in gaia]
        for n in (1, 5):
            later_gaia[2 * n + 1]["claims"] = [claim("hip", "2007", 200 + n)]
        for gaia_in, hip_in in ((gaia, hip), (later_gaia, later_hip)):
            extension = GaiaIds()
            with IngestRun.start(root, backup, (POINT,), META) as run:
                run.add(GAIA, [gaia_rows(gaia_in)])
                run.add(HIP, [hip_rows(hip_in)])
                run.extend(extension)
                result = run.commit(max_retired=2)
            reports.append(result.report.split("\n", 1)[1])
            seen.append(extension.seen)
        assert result.entry["counts"]["merged"] == 2
        assert result.entry["counts"]["retired"] == 2
        return reports, seen

    def test_threads_give_the_same_files_and_report(self, tmp_path, monkeypatch):
        monkeypatch.setattr(engine, "COMMIT_THREADS", 1)
        serial = self.run_twice(tmp_path / "serial", tmp_path / "serial-backup")
        # A region stages 3 or 4 rows, so 2 or 3 regions are in work at a time.
        monkeypatch.setattr(engine, "COMMIT_THREADS", 4)
        monkeypatch.setattr(engine, "COMMIT_ROWS", 11)
        threaded = self.run_twice(tmp_path / "threads", tmp_path / "threads-backup")
        assert threaded == serial
        files = {
            root: sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file())
            for root in (tmp_path / "serial", tmp_path / "threads")
        }
        assert files[tmp_path / "serial"] == files[tmp_path / "threads"]
        for path in files[tmp_path / "serial"]:
            assert without_dates(tmp_path / "serial" / path) == without_dates(
                tmp_path / "threads" / path
            ), path

    def test_results_keep_the_order_and_the_row_bound(self):
        weights = [4, 4, 4, 12, 1, 1, 1, 1, 1, 1]
        lock = threading.Lock()
        load, running, most, over, ended = [0], [0], [0], [], []
        second_ended = threading.Event()

        def work(item: int) -> int:
            with lock:
                load[0] += weights[item]
                running[0] += 1
                most[0] = max(most[0], running[0])
                # An item over the bound runs alone.
                over.append(load[0] > max(10, weights[item]))
            # The earlier items end last, and the first surely after the second.
            if item == 0:
                second_ended.wait(timeout=5)
            time.sleep(0.005 * (len(weights) - item))
            with lock:
                load[0] -= weights[item]
                running[0] -= 1
                ended.append(item)
            if item == 1:
                second_ended.set()
            return item

        items = list(range(len(weights)))
        assert list(in_order(work, items, weights, 4, 10)) == items
        assert ended.index(1) < ended.index(0)
        assert not any(over)
        assert 1 < most[0] <= 4


# Cells of one region, far apart, and one of a neighbour region.
FAR_CELLS = (*(CELL + 700 * n for n in range(6)), sky.region_cells(HOOD[1])[0])


class TestRegionSlices:
    """A commit that builds a region in slices of its cells gives what one of
    whole regions gives."""

    def place(self, cell: int, seed: int) -> tuple[float, float]:
        """A point of a cell or of one next to it."""
        ra, dec = centre(cell)
        return offset(ra, dec, 5.0 + seed * 1.7 % 170, seed * 47 % 360)

    def row(self, id_: int, seed: int | None = None, **more) -> dict:
        """A row in the cell of its seed, by default its id."""
        seed = id_ if seed is None else seed
        ra, dec = self.place(FAR_CELLS[seed % len(FAR_CELLS)], seed)
        return {"id": id_, "ra": ra, "dec": dec, "mag": float(seed % 5), **more}

    def passes(self) -> list[list[tuple[Source, pa.Table]]]:
        """Three ingests of rows that mint, match, join, merge, move to another
        cell or region and retire, the last with a release that supersedes."""
        gaia = [self.row(n, mint=n % 9 != 0) for n in range(1, 60)]
        near_gaia = []
        for n in range(1, 60, 3):
            ra, dec = offset(gaia[n - 1]["ra"], gaia[n - 1]["dec"], 0.2, 90)
            near_gaia.append({"id": 1000 + n, "ra": ra, "dec": dec, "mag": n % 5})
        hip = near_gaia + [self.row(2000 + n) for n in range(30)]
        names = [
            self.row(3000 + n, claims=[claim("gaia", "dr3", n)] if n % 4 else None)
            for n in range(1, 40)
        ]
        first = [(GAIA, gaia_rows(gaia)), (HIP, hip_rows(hip))]
        first.append((NAMES, name_rows(names)))

        gaia = [r for r in gaia if r["id"] % 10 != 7]
        gaia = [
            # The stored ID keeps its cell when the row moves.
            self.row(r["id"], r["id"] + 1) if r["id"] % 6 == 0 else r
            for r in gaia
        ]
        for n in range(2, 30, 6):
            # Two IDs merge.
            gaia[n] = {**gaia[n], "claims": [claim("hip", "2007", 2000 + n)]}
        gaia += [self.row(n) for n in range(60, 90)]
        # A stored ID takes the new object of another cell.
        hip = [
            {**r, "claims": [claim("gaia", "dr3", r["id"] - 1935)]}
            if r["id"] % 5 == 0 and r["id"] >= 2000
            else r
            for r in hip
        ]
        second = [(GAIA, gaia_rows(gaia)), (HIP, hip_rows(hip))]
        second.append((NAMES, name_rows(names)))

        next_gaia = [
            {
                **r,
                "id": 5000 + r["id"],
                "mint": r["id"] % 4 != 0,
                "claims": [claim("gaia", "dr3", r["id"])],
            }
            for r in gaia
        ]
        third = [(GAIA_NEXT, gaia_rows(next_gaia)), (HIP, hip_rows(near_gaia))]
        return [first, second, third]

    def ingest(self, root: Path, backup: Path, rows: int) -> tuple[list, list[int]]:
        """Run the ingests with slices of `rows` rows. Returns what each region
        gives the run, its own flags and the reports, then the slices of each
        region."""
        found, slices = [], []
        build = IngestRun._build_region

        def kept(run, region, *args):
            built = build(run, region, *args)
            own = region_file(run.staging / engine.OWN_DIR, region)
            found.append(
                (
                    region,
                    dict(built.counts),
                    built.retired.tolist(),
                    {name: ids.to_pylist() for name, ids in built.row_ids.items()},
                    pq.read_table(own).to_pylist() if own.exists() else None,
                )
            )
            slices.append(engine._RegionSlices(run, region).count)
            return built

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(engine, "code_version", lambda: ("test-commit", False))
            patch.setattr(engine, "SLICE_ROWS", rows)
            patch.setattr(engine, "COMMIT_THREADS", 1)
            patch.setattr(IngestRun, "_build_region", kept)
            for passes in self.passes():
                extension = GaiaIds()
                with IngestRun.start(root, backup, (POINT,), META) as run:
                    for source, table in passes:
                        run.add(source, [table.slice(0, 20), table.slice(20)])
                    run.extend(extension)
                    result = run.commit(max_retired=1000)
                found.append((result.report.split("\n", 1)[1], extension.seen))
        return found, slices

    @pytest.fixture(scope="class")
    def whole(self, tmp_path_factory) -> tuple[Path, list]:
        directory = tmp_path_factory.mktemp("whole")
        root = directory / "root"
        found, slices = self.ingest(root, directory / "backup", engine.SLICE_ROWS)
        assert set(slices) == {1}
        return root, found

    def test_the_rows_cover_the_cases(self, whole):
        root, found = whole
        counts = [f[1] for f in found if isinstance(f[1], dict)]
        for name in ("minted", "unminted", "absorbed", "unreferenced"):
            assert sum(region[name] for region in counts), name
        for name in ("merged", "retired"):
            assert sum(entry["counts"][name] for entry in Registry(root).ingests), name

    @pytest.mark.parametrize("rows", [1, 7, 50])
    def test_slices_give_the_same_content(self, whole, rows, tmp_path):
        root, expected = whole
        sliced = tmp_path / "sliced"
        found, slices = self.ingest(sliced, tmp_path / "backup", rows)
        assert max(slices) > 1
        assert found == expected
        files = sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file())
        assert files == sorted(
            p.relative_to(sliced) for p in sliced.rglob("*") if p.is_file()
        )
        for path in files:
            if path.suffix == ".parquet":
                one, other = pq.read_table(root / path), pq.read_table(sliced / path)
                assert other.equals(one, check_metadata=True), path
            else:
                assert without_dates(root / path) == without_dates(sliced / path), path

    @pytest.mark.parametrize("share", [0.0, 0.3, 1.0])
    def test_a_read_gives_the_wanted_rows_in_order(self, share, tmp_path, monkeypatch):
        monkeypatch.setattr(engine, "READ_COLUMNS", 2)
        rows = gaia_rows([self.row(n) for n in range(60)])
        paths = [tmp_path / "a.parquet", tmp_path / "b.parquet"]
        pq.write_table(rows.slice(0, 25), paths[0], row_group_size=10)
        pq.write_table(rows.slice(25), paths[1], row_group_size=10)
        wanted = np.random.default_rng(1).random(60) < share
        # One row group is wanted whole.
        wanted[10:20] = True
        found = engine._read_rows(paths, wanted)
        assert found.equals(rows.filter(pa.array(wanted)))

    def test_a_slice_holds_its_rows_or_one_cell(self, root, backup, monkeypatch):
        monkeypatch.setattr(engine, "SLICE_ROWS", 7)
        with IngestRun.start(root, backup, (POINT,), META) as run:
            for source, rows in self.passes()[0]:
                run.add(source, [rows])
            slices = engine._RegionSlices(run, REGION)
            for number in range(slices.count):
                rows = pa.concat_tables(
                    [r.select([engine.KEY]) for r in slices.rows(number).values()]
                    or [pa.table({engine.KEY: pa.array([], pa.int64())})]
                )
                cells = slices._cells(rows[engine.KEY].to_numpy())
                assert rows.num_rows <= 7 or np.unique(cells).size == 1


class TestNotPermanent:
    """A source that only adds to the objects that it claims, again each time."""

    def test_the_first_row_in_input_order_keeps_an_object(self, root, ingest):
        a, b = straddle(100)
        gaia = gaia_rows([{"id": 1, "ra": a[0], "dec": a[1], "mag": 3.0}])
        region = {
            p: sky.region_of(int(sky.cells(np.array([p[0]]), np.array([p[1]]))[0]))
            for p in (a, b)
        }
        # The first row in the input sits in the region that resolves last.
        late, early = sorted((a, b), key=lambda p: region[p], reverse=True)
        claims = [claim("gaia", "dr3", 1)]
        notes = name_rows(
            [
                {"id": "first", "ra": late[0], "dec": late[1], "claims": claims},
                {"id": "second", "ra": early[0], "dec": early[1], "claims": claims},
            ]
        )
        result = ingest([(GAIA, gaia), (NOTES, notes)])
        assert result.entry["counts"]["conflicts"] == 0
        assert result.entry["sources"][1]["outranked"] == 1
        assert id_of(root, NOTES, "first") == id_of(root, GAIA, 1) != 0
        assert id_of(root, NOTES, "second") == 0

    def test_a_row_that_reaches_two_objects_joins_nothing(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(7, 360, mag=4.0)])
        ra, dec = near(100)
        both = [claim("gaia", "dr3", 1), claim("hip", "2007", 7)]
        notes = name_rows([{"id": "n", "ra": ra, "dec": dec, "claims": both}])
        result = ingest([(GAIA, gaia), (HIP, hip), (NOTES, notes)])
        counts = result.entry["counts"]
        assert (counts["minted"], counts["merged"], counts["conflicts"]) == (2, 0, 1)
        assert id_of(root, NOTES, "n") == 0

    def test_old_links_do_not_hold(self, root, ingest):
        gaia = gaia_rows([star(1, mag=3.0)])
        hip = hip_rows([star(7, 360, mag=4.0)])
        ra, dec = near(100)
        note: dict = {"id": "n", "ra": ra, "dec": dec}
        note["claims"] = [claim("gaia", "dr3", 1)]
        ingest([(GAIA, gaia), (HIP, hip), (NOTES, name_rows([note]))])
        gaia_id, hip_id = id_of(root, GAIA, 1), id_of(root, HIP, 7)
        assert id_of(root, NOTES, "n") == gaia_id

        # The note now claims hip 7. Its old link joins nothing.
        note["claims"] = [claim("hip", "2007", 7)]
        result = ingest([(GAIA, gaia), (HIP, hip), (NOTES, name_rows([note]))])
        counts = result.entry["counts"]
        assert (counts["merged"], counts["conflicts"]) == (0, 0)
        assert id_of(root, NOTES, "n") == hip_id
        meta = by_id(table_rows(root, "metadata"))
        assert {c["catalogue"] for c in meta[gaia_id]["cross_ids"]} == {"gaia"}
        assert {c["catalogue"] for c in meta[hip_id]["cross_ids"]} == {"hip", "notes"}
        # The next ingest makes every link of the source again.
        region = int(sky.region_of(ids.cell_of(np.array([hip_id])))[0])
        held = Registry(root).read_xids(region)["catalogue"].to_pylist()
        rebuilt = Registry(root).read_xids(region, rebuild=True)["catalogue"]
        assert held.count("notes") == 1 and "notes" not in rebuilt.to_pylist()

    @pytest.mark.parametrize("first_claims", ["hip", "gaia"])
    def test_objects_that_the_ingest_joins_keep_one_row(
        self, root, ingest, caplog, first_claims
    ):
        g_ra, g_dec = centre(4_000_000)
        h_ra, h_dec = centre(4_000_001)
        hip = hip_rows([{"id": 42, "ra": h_ra, "dec": h_dec, "mag": 2.0}])
        gaia: list[dict] = [{"id": 1, "ra": g_ra, "dec": g_dec, "mag": 2.1}]
        ingest([(HIP, hip)])
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        # Gaia 1 now claims hip 42, so this ingest joins the two objects.
        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        by_hip = {"ra": h_ra, "dec": h_dec, "claims": [claim("hip", "2007", 42)]}
        by_gaia = {"ra": g_ra, "dec": g_dec, "claims": [claim("gaia", "dr3", 1)]}
        first, second = (
            (by_hip, by_gaia) if first_claims == "hip" else (by_gaia, by_hip)
        )
        notes = name_rows([{"id": "first", **first}, {"id": "second", **second}])
        with caplog.at_level(logging.WARNING):
            result = ingest([(GAIA, gaia_rows(gaia)), (HIP, hip), (NOTES, notes)])
        counts = result.entry["counts"]
        assert (counts["merged"], counts["conflicts"]) == (1, 0)
        # The notes pass sees the join too, but the ingest records it once.
        assert counts["joined"] == 1
        assert caplog.text.count("joins: ") == 1
        assert result.entry["sources"][2]["outranked"] == 1
        survivor = id_of(root, HIP, 42)
        assert id_of(root, GAIA, 1) == survivor
        assert id_of(root, NOTES, "first") == survivor
        assert id_of(root, NOTES, "second") == 0
        cross_ids = by_id(table_rows(root, "metadata"))[survivor]["cross_ids"]
        assert [c["catalogue_id"] for c in cross_ids if c["catalogue"] == "notes"] == [
            "first"
        ]
        assert "which this ingest joins to it" in caplog.text

    def test_a_merge_names_the_work_of_its_claim(self, root, backup, ingest):
        work = "Xuan et al. 2024, https://doi.org/x"
        g_ra, g_dec = centre(4_000_000)
        h_ra, h_dec = centre(4_000_001)
        hip = hip_rows([{"id": 42, "ra": h_ra, "dec": h_dec, "mag": 2.0}])
        gaia: list[dict] = [{"id": 1, "ra": g_ra, "dec": g_dec, "mag": 2.1}]
        ingest([(HIP, hip)])
        ingest([(GAIA, gaia_rows(gaia)), (HIP, hip)])
        gaia[0]["claims"] = [claim("hip", "2007", 42)]
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.citations["hip/2007/42"] = work
            run.add(GAIA, [gaia_rows(gaia)])
            run.add(HIP, [hip])
            result = run.commit()
        registry = Registry(root)
        [merge] = registry.merges(registry.last_ingest).to_pylist()
        assert merge["evidence"].endswith(f"({work})")
        assert work in result.report

    def test_a_permanent_source_comes_first(self, root, backup):
        ra, dec = near(0)
        with IngestRun.start(root, backup, (POINT,), META) as run:
            run.add(NOTES, [name_rows([{"id": "n", "ra": ra, "dec": dec}])])
            with pytest.raises(ValueError, match="after"):
                run.add(GAIA, [gaia_rows([star(1, mag=3.0)])])

    def test_a_matcher_or_a_minting_row_is_refused(self, root, backup):
        matched = Source("m", "m", "1", home=1, matcher=HIP.matcher, permanent=False)
        ra, dec = near(0)
        minting = name_rows([{"id": "n", "ra": ra, "dec": dec}])
        minting = minting.set_column(1, "mint", pa.array([True]))
        with IngestRun.start(root, backup, (POINT,), META) as run:
            with pytest.raises(ValueError, match="matcher"):
                run.add(matched, [minting])
            with pytest.raises(ValueError, match="mints"):
                run.add(NOTES, [minting])
