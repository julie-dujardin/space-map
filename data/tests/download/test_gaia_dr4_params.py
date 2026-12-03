"""Tests for the Gaia DR4 parameter and NSS providers."""

import json
import shutil

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.download import common
from space_map_data.download.common import ProviderResult
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import gaia_bulk, gaia_dr4, gaia_source
from space_map_data.download.providers.stars.gaia_ap import (
    AP_CHEM_COLUMNS,
    AP_HOT_COLUMNS,
    AP_RVS_COLUMNS,
    AP_XP_COLUMNS,
    GaiaApHotDownloader,
    GaiaApRvsDownloader,
    GaiaApXpDownloader,
)
from space_map_data.download.providers.stars.gaia_dr4 import RegionTableDownloader
from space_map_data.download.providers.stars.gaia_nss import (
    GaiaNssResolvedPairDownloader,
    GaiaNssTwoBodyOrbitDownloader,
)
from space_map_data.download.providers.stars.gaia_source import (
    GaiaSourceDownloader,
    region_of_source,
)
from tests.download.test_gaia_dr4 import (
    _Bucket,
    _Dza,
    _flags_table,
    _members,
    _parquet,
    _run_inline,
    _source_table,
    _tar,
)

SOURCE = "Gaia/gdr4/gaia_source/GaiaSource_{}.parquet"
# A source in region 001: its level-12 pixel has digit 1 at level 2.
IN_001 = 1 << 55


def _table(ids: list[int], names: tuple[str, ...], **values: list) -> pa.Table:
    """A table of `names`, with 1.0 in each column that `values` does not give."""
    columns: dict[str, pa.Array] = {"source_id": pa.array(ids, pa.int64())}
    for name in names:
        if name != "source_id":
            columns[name] = pa.array(values.get(name, [1.0] * len(ids)))
    return pa.table(columns)


def _run(
    monkeypatch, tmp_path, bucket: _Bucket, sources: list[str], force: bool = False
) -> list[ProviderResult]:
    """Run the download command on `sources`, over the bucket."""
    client = httpx.Client
    monkeypatch.setattr(common, "DOWNLOAD_DIR", tmp_path / "downloads")
    monkeypatch.setattr(
        common, "load_config", lambda: {"download": {"user_agent": "test"}}
    )
    monkeypatch.setattr(
        common.httpx,
        "Client",
        lambda **_: client(
            transport=httpx.MockTransport(bucket), headers={"User-Agent": "test"}
        ),
    )
    return common.download(sources, limit=None, force=force)


@pytest.fixture(autouse=True)
def esa_source(monkeypatch):
    monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.ESA)


@pytest.fixture
def bucket(tmp_path, monkeypatch) -> _Bucket:
    """gaia_source keeps 10 and 14 (an NSS star without a parallax) in region
    000 and 21 in region 001."""
    bucket = _Bucket(
        {
            SOURCE.format("000"): _parquet(
                _source_table(
                    [(10, 2.0, 20.0), (11, 0.1, 1.0), (14, None, None)],
                    {14: "nss_two_body_orbit"},
                )
            ),
            SOURCE.format("001"): _parquet(_source_table([(21, 3.0, 30.0)])),
            "Gaia/gdr4/all_source_flags/AllSourceFlags_000.parquet": _parquet(
                _flags_table([10, 11, 14], [0, 0, 1])
            ),
            "Gaia/gdr4/all_source_flags/AllSourceFlags_001.parquet": _parquet(
                _flags_table([21], [0])
            ),
            "Gaia/gdr4/ap_xp/ApXp_000.parquet": _parquet(
                _table([10, 11, 12], ("solution_id", *AP_XP_COLUMNS, "teff_espucd"))
            ),
            "Gaia/gdr4/ap_xp/ApXp_001.parquet": _parquet(
                _table([21, 22], AP_XP_COLUMNS)
            ),
        }
    )
    _run_inline(monkeypatch, tmp_path, bucket.client(), regions=2)
    GaiaSourceDownloader(bucket.client()).download()
    bucket.requested.clear()
    return bucket


class TestKeptStars:
    """A DR4 table cut to the stars that gaia_source kept."""

    def test_keeps_the_rows_of_kept_stars_and_the_named_columns(self, bucket):
        downloader = GaiaApXpDownloader(bucket.client())
        downloader.download()

        first = pq.read_table(downloader.out_dir / "ap_xp_000.parquet")
        assert first.column_names == list(AP_XP_COLUMNS)
        assert first["source_id"].to_pylist() == [10]
        stats = gaia_bulk.read_chunk_record(downloader.out_dir / "ap_xp_000.parquet")[1]
        # 14 is kept by gaia_source but has no ap_xp row.
        assert (stats["stars"], stats["stars_without_row"]) == (2, 1)
        second = pq.read_table(downloader.out_dir / "ap_xp_001.parquet")
        assert second["source_id"].to_pylist() == [21]

        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["complete"], meta["stars"], meta["stars_without_row"]) == (
            True,
            3,
            1,
        )
        assert meta["selection"]["stars"] == gaia_source.TABLE_PATH
        assert downloader.is_complete(None)

    def test_region_waits_for_its_gaia_source_file(self, bucket, tmp_path):
        stars = tmp_path / gaia_source.TABLE_PATH / "gaia_source_001.parquet"
        written = stars.read_bytes()
        stars.unlink()
        downloader = GaiaApXpDownloader(bucket.client())
        with pytest.raises(DownloadError, match=r"1 regions wait .* file \(001\)"):
            downloader.download()
        assert not (downloader.out_dir / "ap_xp_001.parquet").exists()
        assert json.loads(downloader.metadata_file.read_text())["complete"] is False

        stars.write_bytes(written)
        bucket.requested.clear()
        downloader.download()
        assert bucket.requested == ["Gaia/gdr4/ap_xp/ApXp_001.parquet"]
        assert downloader.is_complete(None)

    def test_rewritten_gaia_source_region_is_reduced_again(self, bucket):
        downloader = GaiaApXpDownloader(bucket.client())
        downloader.download()
        bucket.objects[SOURCE.format("001")] = _parquet(
            _source_table([(21, 3.0, 30.0), (22, 4.0, 40.0)])
        )
        GaiaSourceDownloader(bucket.client()).download()

        bucket.requested.clear()
        downloader.download()
        assert bucket.requested == ["Gaia/gdr4/ap_xp/ApXp_001.parquet"]
        second = pq.read_table(downloader.out_dir / "ap_xp_001.parquet")
        assert second["source_id"].to_pylist() == [21, 22]

    def test_a_rewritten_gaia_source_region_changes_the_digest(self, bucket):
        downloader = GaiaApXpDownloader(bucket.client())
        downloader.download()
        metadata = json.loads(downloader.metadata_file.read_text())
        assert metadata["stars_digest"] == gaia_source.current_stars_digest()
        bucket.objects[SOURCE.format("001")] = _parquet(
            _source_table([(21, 3.0, 30.0), (22, 4.0, 40.0)])
        )
        GaiaSourceDownloader(bucket.client()).download()
        digest = gaia_source.current_stars_digest(gaia_source.stars_dir())
        assert metadata["stars_digest"] != digest
        assert not downloader.is_complete(None)

    def test_without_gaia_source_it_fails(self, tmp_path, monkeypatch):
        bucket = _Bucket(
            {"Gaia/gdr4/ap_xp/ApXp_000.parquet": _parquet(_table([1], AP_XP_COLUMNS))}
        )
        _run_inline(monkeypatch, tmp_path, bucket.client(), regions=1)
        with pytest.raises(DownloadError, match="run gaia_source first"):
            GaiaApXpDownloader(bucket.client()).download()

    def test_gaia_source_of_another_selection_fails_before_any_fetch(
        self, bucket, monkeypatch
    ):
        monkeypatch.setattr(gaia_source, "MIN_PARALLAX_OVER_ERROR", 25.0)
        with pytest.raises(DownloadError, match="2 gaia_source regions .* another"):
            GaiaApXpDownloader(bucket.client()).download()
        assert bucket.requested == []

    def test_new_star_selection_reduces_every_region_again(
        self, bucket, tmp_path, monkeypatch
    ):
        downloader = GaiaApXpDownloader(bucket.client())
        downloader.download()
        monkeypatch.setattr(gaia_source, "MIN_PARALLAX_OVER_ERROR", 25.0)
        bucket.requested.clear()
        results = _run(
            monkeypatch, tmp_path, bucket, ["gaia_source", "gaia_ap_xp"], force=True
        )
        assert all(result.ok for result in results)
        assert [k for k in bucket.requested if "ap_xp" in k] == [
            "Gaia/gdr4/ap_xp/ApXp_000.parquet",
            "Gaia/gdr4/ap_xp/ApXp_001.parquet",
        ]
        # 10 is below the new threshold, and 14 has no ap_xp row.
        first = pq.read_table(downloader.out_dir / "ap_xp_000.parquet")
        assert first.num_rows == 0

    def test_complete_table_runs_again_after_gaia_source_rewrote_a_region(
        self, bucket, tmp_path, monkeypatch
    ):
        (result,) = _run(monkeypatch, tmp_path, bucket, ["gaia_ap_xp"])
        assert (result.ok, result.skipped) == (True, False)
        (result,) = _run(monkeypatch, tmp_path, bucket, ["gaia_ap_xp"])
        assert result.skipped

        bucket.objects[SOURCE.format("001")] = _parquet(
            _source_table([(21, 3.0, 30.0), (22, 4.0, 40.0)])
        )
        _run(monkeypatch, tmp_path, bucket, ["gaia_source"], force=True)
        bucket.requested.clear()
        (result,) = _run(monkeypatch, tmp_path, bucket, ["gaia_ap_xp"])
        assert (result.ok, result.skipped) == (True, False)
        assert bucket.requested == ["Gaia/gdr4/ap_xp/ApXp_001.parquet"]

    def test_named_sources_run_in_provider_order(self, bucket, tmp_path, monkeypatch):
        shutil.rmtree(tmp_path / gaia_source.TABLE_PATH)
        results = _run(monkeypatch, tmp_path, bucket, ["gaia_ap_xp", "gaia_source"])
        assert [(r.name, r.ok) for r in results] == [
            ("gaia_source", True),
            ("gaia_ap_xp", True),
        ]

    def test_sparse_listing_is_final_once_it_stops_changing(
        self, bucket, tmp_path, monkeypatch
    ):
        """ESA may write no file for an empty region. Here region 002 has none."""
        monkeypatch.setattr(RegionTableDownloader, "regions", 3)
        bucket.objects["Gaia/gdr4/ap_hot/ApHot_000.parquet"] = _parquet(
            _table([10], AP_HOT_COLUMNS)
        )
        downloader = GaiaApHotDownloader(bucket.client())
        downloader.download()
        assert not downloader.is_complete(None)

        bucket.objects["Gaia/gdr4/ap_hot/ApHot_001.parquet"] = _parquet(
            _table([21], AP_HOT_COLUMNS)
        )
        downloader.download()
        assert not downloader.is_complete(None)

        stars_meta = tmp_path / gaia_source.TABLE_PATH / "metadata.json"
        written = stars_meta.read_text()
        stars_meta.write_text(json.dumps(json.loads(written) | {"complete": False}))
        downloader.download()
        assert not downloader.is_complete(None)

        stars_meta.write_text(written)
        downloader.download()
        assert downloader.is_complete(None)


class TestApRvs:
    """GSP-Spec and FLAME of the RVS spectra, with [Fe/M] of ap_chem."""

    def test_joins_the_abundances(self, bucket):
        bucket.objects |= {
            "Gaia/gdr4/ap_rvs/ApRvs_000.parquet": _parquet(
                _table([10, 11], AP_RVS_COLUMNS)
            ),
            "Gaia/gdr4/ap_rvs/ApRvs_001.parquet": _parquet(
                _table([21], AP_RVS_COLUMNS)
            ),
            "Gaia/gdr4/ap_chem/ApChem_000.parquet": _parquet(
                _table([10, 11], (*AP_CHEM_COLUMNS, "mgfe_gspspec"))
            ),
            "Gaia/gdr4/ap_chem/ApChem_001.parquet": _parquet(
                _table([21], AP_CHEM_COLUMNS, fem_gspspec=[-0.25])
            ),
        }
        downloader = GaiaApRvsDownloader(bucket.client())
        downloader.download()
        second = pq.read_table(downloader.out_dir / "ap_rvs_001.parquet")
        assert second.column_names == [*AP_RVS_COLUMNS, *AP_CHEM_COLUMNS[1:]]
        assert second["fem_gspspec"].to_pylist() == [-0.25]
        first = pq.read_table(downloader.out_dir / "ap_rvs_000.parquet")
        assert first["source_id"].to_pylist() == [10]


class TestDza:
    """A kept-stars table from the DZA mirror, whose manifest lists every region."""

    def test_one_run_completes_the_table(self, tmp_path, monkeypatch):
        monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.DZA)
        tables = {
            "GaiaSource": {
                "000": _source_table([(10, 2.0, 20.0), (11, 0.1, 1.0)]),
                "001": _source_table([(21, 3.0, 30.0)]),
            },
            "AllSourceFlags": {
                "000": _flags_table([10, 11], [0, 0]),
                "001": _flags_table([21], [0]),
            },
            "ApRvs": {
                "000": _table([10, 11], AP_RVS_COLUMNS),
                "001": _table([21], AP_RVS_COLUMNS),
            },
            "ApChem": {
                "000": _table([10, 11], AP_CHEM_COLUMNS, fem_gspspec=[0.5, 0.0]),
                "001": _table([21], AP_CHEM_COLUMNS, fem_gspspec=[-0.25]),
            },
        }
        dza = _Dza(
            {
                f"{table}-{region}.tar": _tar(_members(table, region, part))
                for table, parts in tables.items()
                for region, part in parts.items()
            },
            _Bucket({}),
        )
        _run_inline(monkeypatch, tmp_path, dza.client(), regions=2)
        GaiaSourceDownloader(dza.client()).download()
        downloader = GaiaApRvsDownloader(dza.client())
        downloader.download()
        first = pq.read_table(downloader.out_dir / "ap_rvs_000.parquet")
        assert first["source_id"].to_pylist() == [10]
        assert first["fem_gspspec"].to_pylist() == [0.5]
        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["complete"], meta["upstream_source"]) == (True, "dza")
        assert downloader.is_complete(None)


class TestNss:
    """The NSS tables, every column, cut to the kept stars."""

    def test_keeps_every_solution_of_a_kept_star(self, bucket):
        orbits = pa.table(
            {
                "solution_id": pa.array([1, 1, 1], pa.int64()),
                "source_id": pa.array([14, 14, 11], pa.int64()),
                "solution_type": ["Orbital", "SB1", "SB1"],
            }
        )
        bucket.objects |= {
            "Gaia/gdr4/nss_two_body_orbit/NssTwoBodyOrbit_000.parquet": _parquet(
                orbits
            ),
            "Gaia/gdr4/nss_two_body_orbit/NssTwoBodyOrbit_001.parquet": _parquet(
                orbits.slice(0, 0)
            ),
        }
        downloader = GaiaNssTwoBodyOrbitDownloader(bucket.client())
        downloader.download()
        first = pq.read_table(downloader.out_dir / "nss_two_body_orbit_000.parquet")
        assert first.column_names == orbits.column_names
        assert first["solution_type"].to_pylist() == ["Orbital", "SB1"]
        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["stars"], meta["stars_without_row"]) == (3, 2)

    def test_pair_stays_when_either_source_is_kept(self, bucket):
        pairs = pa.table(
            {
                "source_id": pa.array([11, 12, 10], pa.int64()),
                "source_id_secondary": pa.array([10, 13, None], pa.int64()),
                "separation": [1.0, 2.0, 3.0],
            }
        )
        bucket.objects |= {
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_000.parquet": _parquet(pairs),
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_001.parquet": _parquet(
                pairs.slice(0, 0)
            ),
        }
        downloader = GaiaNssResolvedPairDownloader(bucket.client())
        downloader.download()
        first = pq.read_table(downloader.out_dir / "nss_resolved_pair_000.parquet")
        assert first["source_id"].to_pylist() == [10, 11]
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "nss_resolved_pair_000.parquet"
        )[1]
        assert stats["stars_without_row"] == 1

    def test_pair_stays_when_its_secondary_is_kept_in_another_region(self, bucket):
        bucket.objects[SOURCE.format("001")] = _parquet(
            _source_table(
                [(21, 3.0, 30.0), (IN_001, 3.0, 30.0), (IN_001 + 1, 0.1, 1.0)]
            )
        )
        GaiaSourceDownloader(bucket.client()).download()
        pairs = pa.table(
            {
                "source_id": pa.array([11, 12], pa.int64()),
                "source_id_secondary": pa.array([IN_001, IN_001 + 1], pa.int64()),
            }
        )
        bucket.objects |= {
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_000.parquet": _parquet(pairs),
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_001.parquet": _parquet(
                pairs.slice(0, 0)
            ),
        }
        downloader = GaiaNssResolvedPairDownloader(bucket.client())
        downloader.download()
        out = downloader.out_dir / "nss_resolved_pair_000.parquet"
        assert pq.read_table(out)["source_id"].to_pylist() == [11]
        stats = gaia_bulk.read_chunk_record(out)[1]
        assert stats["stars_elsewhere"] == 1
        assert stats["stars_upstream"].keys() == {"000", "001"}

        # The region of the secondary is rewritten without it.
        bucket.objects[SOURCE.format("001")] = _parquet(
            _source_table([(21, 3.0, 30.0)])
        )
        GaiaSourceDownloader(bucket.client()).download()
        bucket.requested.clear()
        downloader.download()
        assert sorted(k for k in bucket.requested if "pair" in k) == [
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_000.parquet",
            "Gaia/gdr4/nss_resolved_pair/NssResolvedPair_001.parquet",
        ]
        assert pq.read_table(out).num_rows == 0


@pytest.mark.parametrize(
    ("source_id", "region"),
    [
        (IN_001, "001"),
        (((11 << 24) | (1 << 16)) << 35, "B0001"),
        (3 << 59, None),
    ],
)
def test_region_of_source(source_id, region):
    assert region_of_source(source_id, {"000", "001", "B01", "B0001"}) == region
