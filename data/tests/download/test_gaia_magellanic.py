"""Tests for the Gaia DR4 providers of the Magellanic Clouds."""

import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_dr4,
    gaia_magellanic,
)
from space_map_data.download.providers.stars.gaia_dr4 import (
    RegionJob,
    reduce_region,
    source_id_range,
)
from space_map_data.download.providers.stars.gaia_magellanic import (
    CROWDED_COLUMNS,
    MEMBER_COLUMNS,
    SCORES,
    CrowdedJob,
    GaiaLmcSmcCrowdedFieldDownloader,
    GaiaLmcSmcMembersDownloader,
    GaiaLmcSmcSourceDownloader,
    MembersJob,
    reduce_crowded,
    reduce_members,
)
from space_map_data.download.providers.stars.gaia_source import (
    FLAGS,
    GAIA_SOURCE_COLUMNS,
)
from tests.download.test_gaia_dr4 import (
    _Bucket,
    _Dza,
    _flags_table,
    _InlinePool,
    _members,
    _parquet,
    _source_table,
    _tar,
)

MEMBERS_KEY = "Gaia/gdr4/Performance_verification/LmcSmcMembers/"
# The first source_id of a region with members, and of one without.
FAR = source_id_range("A1132")[0]
EMPTY = source_id_range("B000")[0]
# The gaia_source rows of each region: (source_id, parallax, over error).
SOURCE: dict[str, list[tuple[int, float | None, float | None]]] = {
    "000": [(10, 0.1, 1.0), (11, 0.1, 1.0), (13, 0.1, 1.0)],
    "A1132": [(FAR + 1, 0.1, 1.0), (FAR + 2, 0.1, 1.0)],
    "B000": [(EMPTY + 1, 0.1, 1.0)],
}


def _member_table(scores: dict[int, tuple[float, float]]) -> pa.Table:
    columns: dict[str, pa.Array] = {}
    for name in MEMBER_COLUMNS:
        if name == "source_id":
            columns[name] = pa.array(list(scores), pa.int64())
        elif name in SCORES:
            index = SCORES.index(name)
            columns[name] = pa.array([s[index] for s in scores.values()], pa.float32())
        elif name == "libname_gspphot":
            columns[name] = pa.array(["MARCS"] * len(scores))
        else:
            columns[name] = pa.array([5000.0] * len(scores), pa.float32())
    columns["x_prime"] = pa.array([0.5] * len(scores), pa.float32())
    return pa.table(columns)


def _crowded_table(rows: list[tuple[int, str, bool, bool | None, float]]) -> pa.Table:
    """A crowded_field_source file from (source_id, region_name, is_spurious,
    matched, ra)."""
    columns: dict[str, pa.Array] = {"solution_id": pa.array([1] * len(rows))}
    for name in CROWDED_COLUMNS:
        if name == "source_id":
            columns[name] = pa.array([r[0] for r in rows], pa.int64())
        elif name == "region_name":
            columns[name] = pa.array([r[1] for r in rows])
        elif name == "is_spurious":
            columns[name] = pa.array([r[2] for r in rows])
        elif name == "matched":
            columns[name] = pa.array([r[3] for r in rows], pa.bool_())
        elif name == "ra":
            columns[name] = pa.array([r[4] for r in rows], pa.float64())
        else:
            columns[name] = pa.array([1.0] * len(rows), pa.float64())
    return pa.table(columns)


def _member_files() -> dict[str, bytes]:
    return {
        "LmcSmcMembers-0.parquet": _parquet(
            _member_table(
                {
                    10: (0.9, 0.0),
                    11: (0.005, 0.002),
                    13: (0.0, 0.5),
                    FAR + 1: (0.02, 0.0),
                }
            )
        ),
        "LmcSmcMembers-1.parquet": _parquet(_member_table({FAR + 2: (0.0, 0.0)})),
    }


def _published(files: dict[str, bytes]) -> dict[str, bytes]:
    """The bucket objects of a members table of `files`."""
    return {
        MEMBERS_KEY + "data/" + name: content for name, content in files.items()
    } | {
        MEMBERS_KEY + "_MD5SUM.txt": "".join(
            f"{hashlib.md5(content).hexdigest()}  ./data/{name}\n"
            for name, content in files.items()
        ).encode(),
        MEMBERS_KEY + "_data_file_sizes.txt": "".join(
            f"./data/{name}\t{len(content)}\n" for name, content in files.items()
        ).encode(),
    }


@pytest.fixture
def dza(tmp_path, monkeypatch) -> _Dza:
    bucket = _Bucket(_published(_member_files()))
    crowded = {
        "000": _crowded_table(
            [
                (10, "LMC", False, False, 1.0),
                (1000, "LMC", False, True, 1.0),
                (1001, "LMC", False, True, 1.001),
                (1002, "LMC", True, None, 1.0),
                (1003, "Baade", False, False, 1.0),
            ]
        ),
        "B000": _crowded_table([(EMPTY + 5, "SMC", False, False, 1.0)]),
    }
    pairs = pa.table(
        {
            "solution_id": pa.array([1, 1], pa.int64()),
            "source_id": pa.array([13, 99], pa.int64()),
            "sea_source_id": pa.array([None, None], pa.int64()),
            "cf_source_id": pa.array([1000, 1001], pa.int64()),
        }
    )
    tiles = {}
    for region, rows in SOURCE.items():
        ids = [r[0] for r in rows]
        tiles[f"VariRrlyrae-{region}.tar"] = _tar(
            _members("VariRrlyrae", region, pa.table({"source_id": ids}))
        )
        tiles[f"GaiaSource-{region}.tar"] = _tar(
            _members("GaiaSource", region, _source_table(rows))
        )
        tiles[f"AllSourceFlags-{region}.tar"] = _tar(
            _members("AllSourceFlags", region, _flags_table(ids, list(range(len(ids)))))
        )
        tiles[f"AllSourceMatch-{region}.tar"] = _tar(
            _members("AllSourceMatch", region, pairs)
        )
    for region, table in crowded.items():
        tiles[f"CrowdedFieldSource-{region}.tar"] = _tar(
            _members("CrowdedFieldSource", region, table)
        )
    dza = _Dza(tiles, bucket)
    client = dza.client()
    monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.DZA)
    monkeypatch.delenv(gaia_dr4.SOURCE_ENV, raising=False)
    monkeypatch.setattr(gaia_bulk, "OUT_DIR", tmp_path)
    monkeypatch.setattr(gaia_bulk, "RETRY_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(gaia_bulk, "ProcessPoolExecutor", _InlinePool)

    def run_region(job: RegionJob) -> dict[str, object]:
        return reduce_region(client, job)

    def run_members(job: MembersJob) -> dict[str, object]:
        return reduce_members(client, job)

    def run_crowded(job: CrowdedJob) -> dict[str, object]:
        return reduce_crowded(client, job)

    monkeypatch.setattr(gaia_dr4, "run_region", run_region)
    monkeypatch.setattr(gaia_magellanic, "run_members", run_members)
    monkeypatch.setattr(gaia_magellanic, "run_crowded", run_crowded)
    return dza


def _read(downloader, name: str) -> pa.Table:
    return pq.read_table(downloader.out_dir / name)


class TestMembers:
    """The members of lmc_smc_members, by score."""

    def test_keeps_the_rows_with_a_score_above_the_cut(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.download()
        first = _read(downloader, "LmcSmcMembers-0.parquet")
        assert first["source_id"].to_pylist() == [10, 13, FAR + 1]
        assert first.column_names == list(MEMBER_COLUMNS)
        assert _read(downloader, "LmcSmcMembers-1.parquet").num_rows == 0
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert (meta["rows_lmc"], meta["rows_smc"], meta["rows_both"]) == (2, 1, 0)
        assert meta["record_count"] == 3
        columns = json.loads((downloader.out_dir / "columns.json").read_text())
        assert [c["name"] for c in columns] == list(MEMBER_COLUMNS)

    def test_missing_listing(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.download()
        (downloader.out_dir / "_MD5SUM.txt").unlink()
        assert not downloader.is_complete(None)

    def test_nullable_score(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.list_chunks()
        name = next(iter(downloader.sums))
        job = downloader.job(name, downloader.sums[name], "test")
        table = pa.table(
            {
                "probability_lmc": [0.85, None, None],
                "probability_smc": [None, 0.4, None],
            }
        )
        selected, _ = job.select(table, job)
        assert len(selected) == 2

    def test_rr_regions(self, dza):
        GaiaLmcSmcMembersDownloader(dza.client()).download()
        rr = gaia_magellanic.GaiaLmcSmcRrlyraeDownloader(dza.client())
        rr.download()
        assert rr.is_complete(None)
        assert _read(rr, "vari_rrlyrae_000.parquet").to_pydict() == {
            "source_id": [10, 11, 13]
        }
        assert not (rr.out_dir / "vari_rrlyrae_B000.parquet").exists()

    def test_a_file_of_another_size_fails(self, dza):
        key = MEMBERS_KEY + "_data_file_sizes.txt"
        dza.bucket.objects[key] = dza.bucket.objects[key].replace(b"\t", b"\t1")
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        with pytest.raises(DownloadError, match="2 chunks failed"):
            downloader.download()
        assert not downloader.is_complete(None)

    def test_a_second_run_fetches_nothing(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.download()
        dza.bucket.requested.clear()
        downloader.download()
        assert not any(key.endswith(".parquet") for key in dza.bucket.requested)

    def test_a_file_republished_under_its_name_is_fetched_again(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.download()
        republished = _parquet(_member_table({12: (0.5, 0.0)}))
        dza.bucket.objects |= _published(
            _member_files() | {"LmcSmcMembers-0.parquet": republished}
        )
        downloader.download()
        first = _read(downloader, "LmcSmcMembers-0.parquet")
        assert first["source_id"].to_pylist() == [12]
        assert downloader.is_complete(None)

    def test_files_that_differ_from_the_listing_are_not_complete(self, dza):
        downloader = GaiaLmcSmcMembersDownloader(dza.client())
        downloader.download()
        listing = downloader.out_dir / gaia_bulk.MD5_FILE
        other = hashlib.md5(b"other").hexdigest()
        lines = listing.read_text().splitlines()
        listing.write_text("\n".join([other + lines[0][32:], *lines[1:]]) + "\n")
        assert not downloader.is_complete(None)


class TestSource:
    """The gaia_source rows of the members, in the regions that hold one."""

    def test_needs_the_members_first(self, dza):
        with pytest.raises(DownloadError, match="gaia_lmc_smc_members"):
            GaiaLmcSmcSourceDownloader(dza.client()).download()

    def test_writes_the_members_with_their_scores_and_flags(self, dza):
        GaiaLmcSmcMembersDownloader(dza.client()).download()
        downloader = GaiaLmcSmcSourceDownloader(dza.client())
        downloader.download()
        first = _read(downloader, "gaia_source_000.parquet")
        assert first["source_id"].to_pylist() == [10, 13]
        assert first["probability_smc"].to_pylist() == [0.0, 0.5]
        assert first["non_single_star"].to_pylist() == [0, 2]
        far = _read(downloader, "gaia_source_A1132.parquet")
        assert far["source_id"].to_pylist() == [FAR + 1]
        assert not (downloader.out_dir / "gaia_source_B000.parquet").exists()
        assert "GaiaSource-B000.tar" not in dza.requested
        names = [*GAIA_SOURCE_COLUMNS, *FLAGS[1:], *SCORES]
        assert first.column_names == names
        columns = json.loads((downloader.out_dir / "columns.json").read_text())
        assert [c["name"] for c in columns] == names
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert (meta["record_count"], meta["members"]) == (3, 3)
        assert meta["members_without_row"] == 0
        assert json.loads((downloader.out_dir / "_files.json").read_text()).keys() == {
            "gaia_source_000.parquet",
            "gaia_source_A1132.parquet",
        }

        dza.requested.clear()
        downloader.download()
        assert dza.requested == []

    def test_a_change_of_the_members_reduces_again(self, dza):
        members = GaiaLmcSmcMembersDownloader(dza.client())
        members.download()
        downloader = GaiaLmcSmcSourceDownloader(dza.client())
        downloader.download()
        joined = _parquet(_member_table({FAR + 2: (0.3, 0.0)}))
        dza.bucket.objects |= _published(
            _member_files() | {"LmcSmcMembers-1.parquet": joined}
        )
        members.download()
        assert not downloader.is_complete(None)
        downloader.download()
        far = _read(downloader, "gaia_source_A1132.parquet")
        assert far["source_id"].to_pylist() == [FAR + 1, FAR + 2]
        assert downloader.is_complete(None)

    def test_reads_only_the_listed_members_files(self, dza):
        members = GaiaLmcSmcMembersDownloader(dza.client())
        members.download()
        stale = _member_table({EMPTY + 1: (0.9, 0.0)})
        pq.write_table(stale, members.out_dir / "LmcSmcMembers-9.parquet")
        downloader = GaiaLmcSmcSourceDownloader(dza.client())
        downloader.download()
        assert "gaia_source_B000.parquet" not in downloader.files

    @pytest.mark.parametrize("manifest", [True, False])
    def test_esa_reads_only_the_member_regions(self, dza, monkeypatch, manifest):
        monkeypatch.setenv(gaia_dr4.SOURCE_ENV, gaia_dr4.ESA)
        monkeypatch.setattr(gaia_dr4.RegionTableDownloader, "regions", len(SOURCE))
        files = {}
        for region, rows in SOURCE.items():
            ids = [r[0] for r in rows]
            files[f"GaiaSource_{region}.parquet"] = _parquet(_source_table(rows))
            flags = _flags_table(ids, list(range(len(ids))))
            key = f"Gaia/gdr4/all_source_flags/AllSourceFlags_{region}.parquet"
            dza.bucket.objects[key] = _parquet(flags)
        for name, content in files.items():
            dza.bucket.objects[f"Gaia/gdr4/gaia_source/{name}"] = content
        if manifest:
            dza.bucket.objects["Gaia/gdr4/gaia_source/_MD5SUM.txt"] = "".join(
                f"{hashlib.md5(content).hexdigest()}  {name}\n"
                for name, content in files.items()
            ).encode()
        GaiaLmcSmcMembersDownloader(dza.client()).download()
        downloader = GaiaLmcSmcSourceDownloader(dza.client())
        downloader.download()
        assert sorted(downloader.files) == [
            "gaia_source_000.parquet",
            "gaia_source_A1132.parquet",
        ]
        assert "Gaia/gdr4/gaia_source/GaiaSource_B000.parquet" not in (
            dza.bucket.requested
        )
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert meta["files_listed"] == 2


class TestCrowdedField:
    """The Cloud rows of crowded_field_source, placed in gaia_source."""

    def test_names_the_gaia_source_row_of_each_source(self, dza):
        GaiaLmcSmcMembersDownloader(dza.client()).download()
        downloader = GaiaLmcSmcCrowdedFieldDownloader(dza.client())
        downloader.download()
        rows = _read(downloader, "crowded_field_source_000.parquet")
        assert rows["source_id"].to_pylist() == [10, 1000, 1001]
        assert rows["gaia_source_id"].to_pylist() == [10, 13, None]
        nearest = rows["nearest_gaia_source"].to_pylist()
        assert nearest[:2] == [0.0, 0.0]
        assert nearest[2] > 1000
        names = [*CROWDED_COLUMNS, "gaia_source_id", "nearest_gaia_source"]
        assert rows.column_names == names
        columns = json.loads((downloader.out_dir / "columns.json").read_text())
        assert [c["name"] for c in columns] == names
        assert not (downloader.out_dir / "crowded_field_source_B000.parquet").exists()
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert (meta["rows_lmc"], meta["rows_lmc_own_id"]) == (3, 1)
        assert meta["rows_lmc_not_in_gaia_source"] == 1
        assert (meta["rows_smc"], meta["rows_spurious"]) == (0, 1)

    def test_finds_the_gaia_source_row_across_a_region_border(self, dza):
        # Region 001 borders 000. Its one row pairs with 1001, at its position.
        near = source_id_range("001")[0] + 1
        stars = _source_table([(near, 0.1, 1.0)])
        stars = stars.set_column(
            stars.schema.get_field_index("ra"), "ra", pa.array([1.001])
        )
        pairs = pa.table(
            {
                "solution_id": pa.array([1], pa.int64()),
                "source_id": pa.array([near], pa.int64()),
                "sea_source_id": pa.array([None], pa.int64()),
                "cf_source_id": pa.array([1001], pa.int64()),
            }
        )
        dza.tiles["GaiaSource-001.tar"] = _tar(_members("GaiaSource", "001", stars))
        dza.tiles["AllSourceMatch-001.tar"] = _tar(
            _members("AllSourceMatch", "001", pairs)
        )
        GaiaLmcSmcMembersDownloader(dza.client()).download()
        downloader = GaiaLmcSmcCrowdedFieldDownloader(dza.client())
        downloader.download()
        assert downloader.around == {"crowded_field_source_000.parquet": ("000", "001")}
        rows = _read(downloader, "crowded_field_source_000.parquet")
        assert rows["gaia_source_id"].to_pylist() == [10, 13, near]
        assert rows["nearest_gaia_source"].to_pylist() == [0.0, 0.0, 0.0]
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["rows_lmc_not_in_gaia_source"] == 0

        dza.requested.clear()
        downloader.download()
        assert dza.requested == []


class TestPaced:
    """The rate limit of one connection."""

    def test_waits_to_stay_under_the_rate(self, monkeypatch):
        waits: list[float] = []
        monkeypatch.setattr(gaia_dr4.time, "monotonic", lambda: 0.0)
        monkeypatch.setattr(gaia_dr4.time, "sleep", waits.append)
        monkeypatch.setenv(gaia_dr4.RATE_ENV, "2")
        chunks = [b"x" * 1_000_000] * 2
        assert list(gaia_dr4.paced(chunks)) == chunks
        assert waits == [0.5, 1.0]

    def test_no_rate_never_waits(self, monkeypatch):
        monkeypatch.setattr(gaia_dr4.time, "sleep", pytest.fail)
        monkeypatch.delenv(gaia_dr4.RATE_ENV, raising=False)
        assert list(gaia_dr4.paced([b"ab", b"c"])) == [b"ab", b"c"]
