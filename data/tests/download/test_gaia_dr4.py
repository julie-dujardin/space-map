"""Tests for the providers that read the Gaia DR4 bulk repository."""

import contextlib
import hashlib
import io
import json
import logging
import re
import tarfile
from concurrent.futures import Future
from pathlib import Path
from typing import Self
from urllib.parse import parse_qs
from xml.sax.saxutils import escape

import httpx
import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.parquet as pq
import pytest

from space_map_data.download.common import ALL_SOURCES, EXPLICIT_ONLY, SOURCES
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_dr3,
    gaia_dr4,
    gaia_source,
)
from space_map_data.download.providers.stars.gaia_dr3_neighbourhood import (
    GaiaDr3NeighbourhoodDownloader,
)
from space_map_data.download.providers.stars.gaia_dr3_source import (
    GaiaDr3SourceDownloader,
)
from space_map_data.download.providers.stars.gaia_dr4 import (
    LIST_URL,
    RegionJob,
    RegionTableDownloader,
    by_region,
    fetch_columns,
    fetch_file,
    fetch_release_notes,
    list_files,
    list_objects,
    reduce_region,
    region_of,
)
from space_map_data.download.providers.stars.gaia_source import (
    BASES,
    FLAGS,
    GAIA_SOURCE_COLUMNS,
    NSS_ORIGINS_WITHOUT_PARALLAX,
    GaiaSourceDownloader,
)

CDN = "https://cdn.gea.esac.esa.int/Gaia/"


def _votable(table: pa.Table) -> bytes:
    fields = "".join(
        f'<FIELD name="{name}" datatype="double" unit="mas">'
        f"<DESCRIPTION>{escape(name)} described</DESCRIPTION></FIELD>"
        for name in table.column_names
    )
    return (
        '<?xml version="1.0"?><VOTABLE version="1.5" '
        'xmlns="http://www.ivoa.net/xml/VOTable/v1.3"><RESOURCE><TABLE>'
        f"{fields}</TABLE></RESOURCE></VOTABLE>"
    ).encode()


def _parquet(table: pa.Table, described: bool = True) -> bytes:
    if described:
        table = table.replace_schema_metadata(
            {b"IVOA.VOTable-Parquet.content": _votable(table)}
        )
    sink = io.BytesIO()
    pq.write_table(table, sink)
    return sink.getvalue()


class _Bucket:
    """The bucket listing and the CDN, over a dict of keys and contents."""

    PAGE = 2

    def __init__(self, objects: dict[str, bytes], etags: bool = True) -> None:
        self.objects = objects
        self.etags = etags
        self.requested: list[str] = []
        self.ranges: list[str] = []

    def _entry(self, name: str) -> str:
        if name not in self.objects:
            return f"<CommonPrefixes><Prefix>{name}</Prefix></CommonPrefixes>"
        content = self.objects[name]
        etag = hashlib.md5(content).hexdigest() if self.etags else "f00-2"
        return (
            f"<Contents><Key>{name}</Key><Size>{len(content)}</Size>"
            f"<ETag>&quot;{etag}&quot;</ETag></Contents>"
        )

    def _listing(self, request: httpx.Request) -> httpx.Response:
        """S3 version 1: a folder rolls up into one CommonPrefixes entry, and
        NextMarker comes only with a delimiter."""
        prefix = request.url.params["prefix"]
        marker = request.url.params.get("marker", "")
        delimiter = request.url.params.get("delimiter")
        names = set()
        for key in self.objects:
            if not key.startswith(prefix):
                continue
            rest = key.removeprefix(prefix)
            if delimiter and delimiter in rest:
                key = prefix + rest[: rest.index(delimiter) + 1]
            names.add(key)
        entries = sorted(name for name in names if name > marker)
        page = entries[: self.PAGE]
        truncated = len(entries) > self.PAGE
        next_marker = (
            f"<NextMarker>{page[-1]}</NextMarker>" if truncated and delimiter else ""
        )
        return httpx.Response(
            200,
            content=(
                '<?xml version="1.0"?><ListBucketResult '
                'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(truncated).lower()}</IsTruncated>{next_marker}"
                f"{''.join(self._entry(name) for name in page)}</ListBucketResult>"
            ).encode(),
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(LIST_URL):
            return self._listing(request)
        key = "Gaia/" + url.removeprefix(CDN)
        if key not in self.objects:
            return httpx.Response(404)
        content = self.objects[key]
        if "range" in request.headers:
            self.ranges.append(key)
            tail = int(request.headers["range"].removeprefix("bytes=-"))
            part = content[-tail:]
            start = len(content) - len(part)
            return httpx.Response(
                206,
                content=part,
                headers={
                    "content-range": f"bytes {start}-{len(content) - 1}/{len(content)}"
                },
            )
        self.requested.append(key)
        return httpx.Response(200, content=content)

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self), headers={"User-Agent": "test"}
        )


class _InlinePool:
    """Runs each submitted call at once, in this process."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def submit(self, fn, *args) -> Future:
        future: Future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as error:
            future.set_exception(error)
        return future


class _Pairs:
    """The dr3_neighbourhood file of every region, written when first asked
    for: `probable` maps a DR4 source to its probable DR3 match."""

    def __init__(self, directory: Path, probable: dict[int, int]) -> None:
        self.directory = directory
        self.probable = probable

    def get(self, region: str) -> Path:
        path = self.directory / f"Dr3Neighbourhood_{region}.parquet"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            pairs = {
                "source_id": pa.array(list(self.probable), pa.int64()),
                "dr3_source_id": pa.array(list(self.probable.values()), pa.int64()),
                "probable_match": pa.array([True] * len(self.probable), pa.bool_()),
            }
            pq.write_table(pa.table(pairs), path)
        return path


# A DR3 id in the second of the DR3 chunks that `_write_dr3_source` writes.
DR3_FAR = 300 << gaia_dr3.PIXEL_SHIFT


def _write_dr3_source(client: httpx.Client, positionable: list[int]) -> None:
    """A complete gaia_dr3_source download of two chunks, holding `positionable`."""
    downloader = GaiaDr3SourceDownloader(client)
    chunks = {"000000-000199": range(200), "000200-786431": range(200, 786432)}
    for name, pixels in chunks.items():
        ids = [i for i in positionable if i >> gaia_dr3.PIXEL_SHIFT in pixels]
        pq.write_table(
            pa.table({"source_id": pa.array(ids, pa.int64())}),
            downloader.out_dir / f"{gaia_dr3.CHUNK_PREFIX}{name}.parquet",
        )
    downloader.metadata_file.write_text(
        json.dumps({"complete": True, "selection": downloader.selection()})
    )


def _run_inline(
    monkeypatch,
    tmp_path,
    client: httpx.Client,
    regions: int,
    probable: dict[int, int] | None = None,
    dr3_positionable: list[int] | None = None,
) -> None:
    def run_inline(job: RegionJob) -> dict[str, object]:
        return reduce_region(client, job)

    pairs = _Pairs(tmp_path / "pairs", probable or {})
    monkeypatch.setattr(gaia_source, "neighbourhood_files", lambda: pairs)
    monkeypatch.setattr(gaia_bulk, "OUT_DIR", tmp_path)
    _write_dr3_source(client, dr3_positionable or [])
    monkeypatch.setattr(RegionTableDownloader, "regions", regions)
    monkeypatch.setattr(gaia_bulk, "ProcessPoolExecutor", _InlinePool)
    monkeypatch.setattr(gaia_dr4, "run_region", run_inline)


@pytest.fixture(autouse=True)
def esa_source(monkeypatch):
    monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.ESA)
    monkeypatch.delenv(gaia_dr4.SOURCE_ENV, raising=False)


class TestBucket:
    """Listing the bucket and naming regions."""

    def test_listing_follows_every_page(self):
        bucket = _Bucket({f"Gaia/gdr4/t/F_{i}.parquet": b"x" * i for i in range(5)})
        files = list_files(bucket.client(), "Gaia/gdr4/t/")
        assert [f.key for f in files] == [
            f"Gaia/gdr4/t/F_{i}.parquet" for i in range(5)
        ]
        assert [f.size for f in files] == [0, 1, 2, 3, 4]
        assert files[1].md5 == hashlib.md5(b"x").hexdigest()

    def test_multipart_etag_is_no_md5(self):
        bucket = _Bucket({"Gaia/gdr4/t/F_0.parquet": b"x"}, etags=False)
        (only,) = list_files(bucket.client(), "Gaia/gdr4/t/")
        assert only.md5 == ""

    def test_delimiter_keeps_the_top_level(self):
        bucket = _Bucket(
            {"Gaia/gdr4/_citation.txt": b"c", "Gaia/gdr4/t/F.parquet": b""}
        )
        keys = [f.key for f in list_files(bucket.client(), "Gaia/gdr4/", "/")]
        assert keys == ["Gaia/gdr4/_citation.txt"]

    @pytest.mark.parametrize(
        ("name", "region"),
        [
            ("GaiaSource_0123.parquet", "0123"),
            ("B30.parquet", "B30"),
            ("sub/AllSourceFlags-A23.parquet", "A23"),
            # A Hive-style folder wins over the part number of the name.
            ("region=B302/part-0.parquet", "B302"),
            ("healpix_region=0123/part-012.parquet", "0123"),
        ],
    )
    def test_region_comes_from_the_folder_or_the_name(self, name, region):
        assert region_of(name) == region

    @pytest.mark.parametrize(
        "name", ["GaiaSource_0124.parquet", "part-0.parquet", "F_A2.parquet"]
    )
    def test_name_without_a_region_fails(self, name):
        with pytest.raises(ValueError, match="names no region"):
            region_of(name)

    def test_two_region_folders_fail(self):
        with pytest.raises(ValueError, match="more than one region"):
            region_of("region=B30/region=B31/part-0.parquet")

    def test_repeated_region_fails(self):
        with pytest.raises(DownloadError, match="both region B30"):
            by_region("t", ["region=B30/part-0.parquet", "region=B30/part-1.parquet"])

    def test_listing_uses_next_marker_and_folders(self):
        bucket = _Bucket(
            {f"Gaia/gdr4/t{i}/F_000.parquet": b"" for i in range(3)}
            | {"Gaia/gdr4/a.txt": b"", "Gaia/gdr4/z.txt": b""}
        )
        files, folders = list_objects(bucket.client(), "Gaia/gdr4/", "/")
        assert [f.key for f in files] == ["Gaia/gdr4/a.txt", "Gaia/gdr4/z.txt"]
        assert folders == [f"Gaia/gdr4/t{i}/" for i in range(3)]

    def test_folder_page_without_next_marker_continues_after_its_last_folder(self):
        bucket = _Bucket({f"Gaia/gdr4/t{i}/F_000.parquet": b"" for i in range(5)})

        def no_next_marker(request: httpx.Request) -> httpx.Response:
            response = bucket(request)
            body = re.sub(rb"<NextMarker>[^<]*</NextMarker>", b"", response.content)
            return httpx.Response(response.status_code, content=body)

        client = httpx.Client(transport=httpx.MockTransport(no_next_marker))
        folders = list_objects(client, "Gaia/gdr4/", "/")[1]
        assert folders == [f"Gaia/gdr4/t{i}/" for i in range(5)]

    def test_truncated_page_that_names_nothing_fails(self):
        def empty_truncated(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=b"<ListBucketResult><IsTruncated>true</IsTruncated>"
                b"</ListBucketResult>",
            )

        client = httpx.Client(transport=httpx.MockTransport(empty_truncated))
        with pytest.raises(DownloadError, match="names no later key"):
            list_files(client, "Gaia/gdr4/t/")


class TestFiles:
    """Fetching one file, and reading its columns from the footer."""

    def test_columns_come_from_the_footer_only(self):
        table = pa.table({"source_id": pa.array([1], pa.int64()), "parallax": [2.0]})
        bucket = _Bucket({"Gaia/gdr4/t/F_0.parquet": _parquet(table)})
        columns = fetch_columns(bucket.client(), CDN + "gdr4/t/F_0.parquet")
        assert [(c.name, c.datatype, c.unit) for c in columns] == [
            ("source_id", "int64", "mas"),
            ("parallax", "float64", "mas"),
        ]
        assert columns[1].description == "parallax described"
        assert bucket.requested == []

    def test_file_without_a_votable_has_no_descriptions(self):
        table = pa.table({"flag": pa.array([True])})
        bucket = _Bucket({"Gaia/gdr4/t/F_0.parquet": _parquet(table, described=False)})
        (column,) = fetch_columns(bucket.client(), CDN + "gdr4/t/F_0.parquet")
        assert (column.datatype, column.unit, column.description) == ("bool", None, "")

    def test_short_transfer_is_tried_again_then_fails(self, monkeypatch):
        monkeypatch.setattr(gaia_bulk, "RETRY_WAIT_SECONDS", 0.0)
        bucket = _Bucket({"Gaia/gdr4/t/F_0.parquet": b"abc"})
        url = CDN + "gdr4/t/F_0.parquet"
        assert fetch_file(bucket.client(), url, "", 3) == b"abc"
        with pytest.raises(DownloadError, match="no valid download"):
            fetch_file(bucket.client(), url, "", 4)
        assert len(bucket.requested) == 1 + gaia_bulk.ATTEMPTS

    def test_md5_mismatch_fails(self, monkeypatch):
        monkeypatch.setattr(gaia_bulk, "RETRY_WAIT_SECONDS", 0.0)
        bucket = _Bucket({"Gaia/gdr4/t/F_0.parquet": b"abc"})
        with pytest.raises(DownloadError, match="no valid download"):
            fetch_file(bucket.client(), CDN + "gdr4/t/F_0.parquet", "0" * 32, 3)


def _source_table(
    rows: list[tuple[int, float | None, float | None]],
    origins: dict[int, str] | None = None,
) -> pa.Table:
    """A gaia_source file: every kept column, from (source_id, parallax, over error)."""
    origins = origins or {}
    columns: dict[str, pa.Array] = {}
    for name in ("solution_id", *GAIA_SOURCE_COLUMNS):
        if name == "astrometry_origin":
            columns[name] = pa.array(
                [origins.get(r[0], "all_source_astrometry") for r in rows]
            )
        elif name == "source_id":
            columns[name] = pa.array([r[0] for r in rows], pa.int64())
        elif name == "parallax":
            columns[name] = pa.array([r[1] for r in rows], pa.float64())
        elif name == "parallax_over_error":
            columns[name] = pa.array([r[2] for r in rows], pa.float32())
        else:
            columns[name] = pa.array([1.0] * len(rows), pa.float64())
    return pa.table(columns)


def _flags_table(ids: list[int], nss: list[int]) -> pa.Table:
    columns = {"source_id": pa.array(ids, pa.int64())}
    for name in FLAGS[1:]:
        columns[name] = pa.array(nss, pa.int16())
    columns["has_mcmc_gspphot"] = pa.array([False] * len(ids))
    return pa.table(columns)


class TestGaiaSource:
    """The positionable stars of gaia_source, with the flags joined."""

    @pytest.fixture
    def bucket(self, tmp_path, monkeypatch) -> _Bucket:
        bucket = _Bucket(
            {
                "Gaia/gdr4/_citation.txt": b"cite DR4\n",
                "Gaia/gdr4/gaia_source/GaiaSource_000.parquet": _parquet(
                    _source_table(
                        [
                            (13, 1.0, 9.0),
                            (10, 2.0, 20.0),
                            (11, 0.1, 1.0),
                            (14, None, None),
                        ],
                        {14: "nss_two_body_orbit"},
                    )
                ),
                "Gaia/gdr4/gaia_source/GaiaSource_001.parquet": _parquet(
                    _source_table([(20, None, None), (21, 3.0, 30.0)])
                ),
                "Gaia/gdr4/all_source_flags/AllSourceFlags_000.parquet": _parquet(
                    _flags_table([10, 11, 12], [1, 2, 3])
                ),
                "Gaia/gdr4/all_source_flags/AllSourceFlags_001.parquet": _parquet(
                    _flags_table([21], [4])
                ),
            }
        )
        _run_inline(monkeypatch, tmp_path, bucket.client(), regions=2)
        return bucket

    def test_writes_the_positionable_stars_with_their_flags(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()

        first = pq.read_table(downloader.out_dir / "gaia_source_000.parquet")
        assert first.column_names == [*GAIA_SOURCE_COLUMNS, *FLAGS[1:]]
        # 14 is an NSS star that the DR4 bug left without a parallax.
        assert first["source_id"].to_pylist() == [10, 13, 14]
        # 13 and 14 have no row in all_source_flags.
        assert first["non_single_star"].to_pylist() == [1, None, None]
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        assert stats["rows_without_all_source_flags"] == 2
        assert (stats["rows_in"], stats["rows_kept"]) == (4, 3)

        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert meta["record_count"] == 4
        assert meta["rows_without_parallax"] == 1
        assert meta["rows_nss_without_parallax"] == 1
        assert meta["rows_below_threshold"] == 1
        assert meta["selection"]["joins"] == {"all_source_flags": list(FLAGS)}
        assert downloader.is_complete(None)

    def _kept(
        self, bucket, tmp_path, monkeypatch, probable, positionable
    ) -> tuple[list[int], dict]:
        _run_inline(
            monkeypatch,
            tmp_path,
            bucket.client(),
            regions=2,
            probable=probable,
            dr3_positionable=positionable,
        )
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        kept = pq.read_table(
            tmp_path / gaia_source.TABLE_PATH / "gaia_source_000.parquet"
        )
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["rows_below_threshold"] == 1
        return sorted(kept["source_id"].to_pylist()), meta

    def test_a_match_of_a_positionable_dr3_star_below_the_cut_is_kept(
        self, bucket, tmp_path, monkeypatch
    ):
        # The DR3 id is in another DR3 chunk than the DR4 id.
        kept, meta = self._kept(
            bucket, tmp_path, monkeypatch, {11: DR3_FAR + 11}, [12, DR3_FAR + 11]
        )
        assert kept == [10, 11, 13, 14]
        assert meta["rows_dr3_matched_unpositioned"] == 1

    def test_a_match_of_a_dr3_star_that_is_not_positionable_is_dropped(
        self, bucket, tmp_path, monkeypatch
    ):
        kept, meta = self._kept(bucket, tmp_path, monkeypatch, {11: 11}, [12])
        assert kept == [10, 13, 14]
        assert meta["rows_dr3_matched_unpositioned"] == 0

    def test_a_positionable_star_stays_whatever_its_dr3_match(
        self, bucket, tmp_path, monkeypatch
    ):
        kept, _ = self._kept(bucket, tmp_path, monkeypatch, {10: 10}, [])
        assert kept == [10, 13, 14]

    def test_needs_gaia_dr3_source_complete(self, bucket):
        GaiaDr3SourceDownloader(bucket.client()).metadata_file.unlink()
        downloader = GaiaSourceDownloader(bucket.client())
        with pytest.raises(DownloadError, match="gaia_dr3_source"):
            downloader.download()
        assert not list(downloader.out_dir.glob("*.parquet"))

    def test_a_region_waits_for_its_neighbourhood_file(self, bucket, monkeypatch):
        monkeypatch.setattr(gaia_source, "neighbourhood_files", dict)
        downloader = GaiaSourceDownloader(bucket.client())
        with contextlib.suppress(DownloadError):
            downloader.download()
        assert not downloader.is_complete(None)
        assert not list((gaia_bulk.OUT_DIR / gaia_source.TABLE_PATH).glob("*.parquet"))

    def test_columns_file_covers_the_joined_columns(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        columns = json.loads((downloader.out_dir / "columns.json").read_text())
        assert [c["name"] for c in columns] == [*GAIA_SOURCE_COLUMNS, *FLAGS[1:]]
        assert columns[-1]["description"] == "has_epoch_rv described"

    def test_release_notes_are_kept(self, bucket, tmp_path):
        GaiaSourceDownloader(bucket.client()).download()
        assert (tmp_path / "gdr4/_citation.txt").read_bytes() == b"cite DR4\n"

    def test_second_run_fetches_no_written_region(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        bucket.requested.clear()
        downloader.download()
        assert [k for k in bucket.requested if k.endswith(".parquet")] == []

    def test_listed_md5_list_is_used_and_kept(self, bucket, monkeypatch):
        monkeypatch.setattr(gaia_bulk, "RETRY_WAIT_SECONDS", 0.0)
        name = "GaiaSource_000.parquet"
        bucket.objects["Gaia/gdr4/gaia_source/_MD5SUM.txt"] = (
            f"{'0' * 32}  {name}\n".encode()
        )
        downloader = GaiaSourceDownloader(bucket.client())
        with pytest.raises(DownloadError, match="1 chunks failed"):
            downloader.download()
        assert (downloader.out_dir / "_MD5SUM.txt").exists()
        assert not (downloader.out_dir / "gaia_source_000.parquet").exists()

    def test_non_region_parquet_is_not_listed(self, bucket):
        # The bucket holds a table-wide thumbnail beside the region files.
        bucket.objects["Gaia/gdr4/gaia_source/_thumbnail.parquet"] = b"x"
        downloader = GaiaSourceDownloader(bucket.client())
        regions, names, _ = downloader._esa_table("gaia_source")
        assert "_thumbnail.parquet" not in names
        assert regions

    def test_partial_listing_is_not_complete(self, bucket, monkeypatch):
        monkeypatch.setattr(RegionTableDownloader, "regions", 3)
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is False
        assert (meta["files_listed"], meta["files_expected"]) == (2, 3)
        assert meta["md5_manifest"] is False
        assert not downloader.is_complete(None)

    def test_manifest_naming_every_listed_file_completes(self, bucket, monkeypatch):
        monkeypatch.setattr(RegionTableDownloader, "regions", 3)
        prefix = "Gaia/gdr4/gaia_source/"
        names = ["GaiaSource_000.parquet", "GaiaSource_001.parquet"]
        bucket.objects[prefix + "_MD5SUM.txt"] = "".join(
            f"{hashlib.md5(bucket.objects[prefix + n]).hexdigest()}  {n}\n"
            for n in names
        ).encode()
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["complete"], meta["md5_manifest"]) == (True, True)

        # A manifest file that is not listed yet keeps the table incomplete.
        bucket.objects[prefix + "_MD5SUM.txt"] += (
            f"{'0' * 32}  GaiaSource_002.parquet\n".encode()
        )
        downloader.download()
        assert json.loads(downloader.metadata_file.read_text())["complete"] is False

    def test_region_missing_from_a_join_waits_for_a_later_run(self, bucket):
        flags = "Gaia/gdr4/all_source_flags/AllSourceFlags_001.parquet"
        content = bucket.objects.pop(flags)
        downloader = GaiaSourceDownloader(bucket.client())
        with pytest.raises(DownloadError, match="1 regions wait .* all_source_flags"):
            downloader.download()
        assert (downloader.out_dir / "gaia_source_000.parquet").exists()
        assert not (downloader.out_dir / "gaia_source_001.parquet").exists()
        assert json.loads(downloader.metadata_file.read_text())["complete"] is False

        bucket.objects[flags] = content
        bucket.requested.clear()
        downloader.download()
        assert [k for k in bucket.requested if k.endswith(".parquet")] == [
            "Gaia/gdr4/gaia_source/GaiaSource_001.parquet",
            flags,
        ]
        assert downloader.is_complete(None)

    def test_the_files_of_one_region_are_read_as_one(self, bucket):
        prefix = "Gaia/gdr4/all_source_flags/"
        bucket.objects[prefix + "data/region=000/sector_002/F_000_002.parquet"] = (
            _parquet(_flags_table([13], [7]))
        )
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        first = pq.read_table(downloader.out_dir / "gaia_source_000.parquet")
        assert first["non_single_star"].to_pylist() == [1, 7, None]
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        assert stats["rows_without_all_source_flags"] == 1
        assert stats["joins"]["all_source_flags"]["size"] == sum(
            len(content)
            for key, content in bucket.objects.items()
            if key.startswith(prefix) and "001" not in key
        )

    def test_republished_files_are_reduced_again(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        flags = "Gaia/gdr4/all_source_flags/AllSourceFlags_000.parquet"
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        assert stats["joins"]["all_source_flags"] == {
            "md5": hashlib.md5(bucket.objects[flags]).hexdigest(),
            "size": len(bucket.objects[flags]),
        }

        source = "Gaia/gdr4/gaia_source/GaiaSource_001.parquet"
        bucket.objects[source] = _parquet(_source_table([(21, 3.0, 30.0)]))
        bucket.objects[flags] = _parquet(_flags_table([10, 11], [5, 6]))
        bucket.requested.clear()
        downloader.download()
        assert sorted(k for k in bucket.requested if k.endswith(".parquet")) == [
            flags,
            "Gaia/gdr4/all_source_flags/AllSourceFlags_001.parquet",
            "Gaia/gdr4/gaia_source/GaiaSource_000.parquet",
            source,
        ]
        first = pq.read_table(downloader.out_dir / "gaia_source_000.parquet")
        assert first["non_single_star"].to_pylist() == [5, None, None]

    def test_other_nss_origins_are_not_current(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        assert stats["nss_origins_without_parallax"] == list(
            NSS_ORIGINS_WITHOUT_PARALLAX
        )
        assert downloader.is_current(stats)
        assert not downloader.is_current(
            stats | {"nss_origins_without_parallax": ["nss_acceleration_astro"]}
        )

    def test_files_that_kept_every_probable_match_are_not_current(self, bucket):
        downloader = GaiaSourceDownloader(bucket.client())
        downloader.download()
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        del stats["dr3_matches"]
        assert not downloader.is_current(stats | {"dr3_probable_matches": True})

    def test_every_base_keeps_source_id_once(self):
        for base in BASES.values():
            names = [*base.columns]
            for columns in base.joins.values():
                assert columns[0] == "source_id"
                names += columns[1:]
            assert names.count("source_id") == 1
            assert len(set(names)) == len(names)


def _tar(members: dict[str, bytes]) -> bytes:
    sink = io.BytesIO()
    with tarfile.open(fileobj=sink, mode="w") as tar:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return sink.getvalue()


def _members(table: str, region: str, *parts: pa.Table) -> dict[str, bytes]:
    """The members of a DZA tile: one Parquet file per sector of the region."""
    return {
        f"home/u/GAIA_DR4/Group/{table}/data/region={region}/sector_00{i}/"
        f"{table}_{region}_00{i}_001.parquet": _parquet(part)
        for i, part in enumerate(parts, 1)
    }


class _Dza:
    """The DZA manifest and tiles, and the bucket for the release notes.
    `sizes` overrides a tile's manifest size. The archive's TAP service
    answers every row query with `tap`, a CSV body."""

    def __init__(self, tiles: dict[str, bytes], bucket: _Bucket) -> None:
        self.tiles = tiles
        self.bucket = bucket
        self.sizes: dict[str, float] = {}
        self.requested: list[str] = []
        self.ranges: list[str] = []
        self.cut: set[str] = set()
        self.tap = ""
        self.queries: list[str] = []

    def manifest(self) -> dict:
        tables: dict[str, dict] = {}
        for name, content in self.tiles.items():
            table, region = name.removesuffix(".tar").split("-")
            gib = self.sizes.get(name, max(round(len(content) / (1 << 30), 3), 0.001))
            tables.setdefault(table, {"full": 0.0, "tile": {}})["tile"][region] = gib
        return tables

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith((LIST_URL, CDN)):
            return self.bucket(request)
        if url == gaia_dr4.DZA_MANIFEST_URL:
            return httpx.Response(200, json=self.manifest(), headers={"etag": '"m1"'})
        if url == gaia_dr4.TAP_URL:
            query = parse_qs(request.content.decode())["QUERY"][0]
            self.queries.append(query)
            if query.startswith("SELECT COUNT(*)"):
                return httpx.Response(200, text=f"n\n{self.tap.count(chr(10)) - 1}\n")
            return httpx.Response(200, text=self.tap)
        name = url.rsplit("/", 1)[-1]
        if not url.startswith(gaia_dr4.DZA_TILES_URL) or name not in self.tiles:
            return httpx.Response(404)
        content = self.tiles[name]
        if "range" in request.headers:
            self.ranges.append(name)
            first, last = request.headers["range"].removeprefix("bytes=").split("-")
            return httpx.Response(206, content=content[int(first) : int(last) + 1])
        self.requested.append(name)
        if name in self.cut:
            return httpx.Response(200, content=content[: len(content) // 2])
        return httpx.Response(200, content=content)

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self), headers={"User-Agent": "test"}
        )


class TestDza:
    """gaia_source from the DZA mirror: a TAR of Parquet files per region."""

    @pytest.fixture
    def dza(self, tmp_path, monkeypatch) -> _Dza:
        monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.DZA)
        monkeypatch.setattr(gaia_bulk, "RETRY_WAIT_SECONDS", 0.0)
        source = {
            "000": (
                _source_table([(13, 1.0, 9.0), (10, 2.0, 20.0)]),
                _source_table([(11, 0.1, 1.0), (15, 4.0, 40.0)]),
            ),
            "A1132": (_source_table([(21, 3.0, 30.0)]),),
        }
        flags = {"000": [10, 15], "A1132": [21]}
        dza = _Dza(
            {
                f"GaiaSource-{region}.tar": _tar(_members("GaiaSource", region, *parts))
                for region, parts in source.items()
            }
            | {
                f"AllSourceFlags-{region}.tar": _tar(
                    _members("AllSourceFlags", region, _flags_table(ids, ids))
                )
                for region, ids in flags.items()
            },
            _Bucket({"Gaia/gdr4/_citation.txt": b"cite DR4\n"}),
        )
        _run_inline(monkeypatch, tmp_path, dza.client(), regions=2)
        return dza

    def test_the_parts_of_a_region_are_written_as_one_file(self, dza):
        downloader = GaiaSourceDownloader(dza.client())
        downloader.download()
        first = pq.read_table(downloader.out_dir / "gaia_source_000.parquet")
        assert first["source_id"].to_pylist() == [10, 13, 15]
        assert first["non_single_star"].to_pylist() == [10, None, 15]
        assert sorted(p.name for p in downloader.out_dir.glob("*.parquet")) == [
            "gaia_source_000.parquet",
            "gaia_source_A1132.parquet",
        ]
        stats = gaia_bulk.read_chunk_record(
            downloader.out_dir / "gaia_source_000.parquet"
        )[1]
        assert stats["upstream_source"] == "dza"
        assert stats["source"] == [
            f"{gaia_dr4.DZA_TILES_URL}/GaiaSource/GaiaSource-000.tar"
        ]
        assert (stats["rows_in"], stats["rows_kept"]) == (4, 3)

        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["complete"] is True
        assert meta["source_url"] == f"{gaia_dr4.DZA_TILES_URL}/GaiaSource/"
        assert meta["upstream_source"] == "dza"
        assert meta["dza_manifest"]["url"] == gaia_dr4.DZA_MANIFEST_URL
        assert meta["dza_manifest"]["etag"] == '"m1"'
        assert (meta["files_listed"], meta["files_expected"]) == (2, 2)
        assert downloader.is_complete(None)

    def test_columns_come_from_range_reads(self, dza):
        GaiaSourceDownloader(dza.client()).download()
        out = gaia_bulk.OUT_DIR / gaia_source.TABLE_PATH
        columns = json.loads((out / "columns.json").read_text())
        assert [c["name"] for c in columns] == [*GAIA_SOURCE_COLUMNS, *FLAGS[1:]]
        assert columns[0]["description"] == "source_id described"
        assert set(dza.ranges) == {"GaiaSource-000.tar", "AllSourceFlags-000.tar"}

    def test_a_changed_tile_size_reduces_the_region_again(self, dza, monkeypatch):
        # Room for the sizes below, which a few-kB test tile is far from.
        monkeypatch.setattr(gaia_dr4, "DZA_SIZE_SLACK", 1 << 30)
        downloader = GaiaSourceDownloader(dza.client())
        downloader.download()
        dza.requested.clear()
        downloader.download()
        assert dza.requested == []

        dza.sizes["AllSourceFlags-A1132.tar"] = 0.002
        downloader.download()
        assert sorted(dza.requested) == [
            "AllSourceFlags-A1132.tar",
            "GaiaSource-A1132.tar",
        ]

    def test_a_tile_far_from_its_manifest_size_fails(self, dza):
        dza.sizes["GaiaSource-A1132.tar"] = 0.5
        downloader = GaiaSourceDownloader(dza.client())
        with pytest.raises(DownloadError, match="1 chunks failed"):
            downloader.download()
        assert dza.requested.count("GaiaSource-A1132.tar") == gaia_bulk.ATTEMPTS
        assert not (downloader.out_dir / "gaia_source_A1132.parquet").exists()
        assert json.loads(downloader.metadata_file.read_text())["complete"] is False

    def test_a_cut_transfer_is_tried_again(self, dza):
        dza.cut.add("GaiaSource-A1132.tar")
        downloader = GaiaSourceDownloader(dza.client())
        with pytest.raises(DownloadError, match="1 chunks failed"):
            downloader.download()
        dza.cut.clear()
        downloader.download()
        assert downloader.is_complete(None)

    def test_a_member_of_another_region_fails(self, dza):
        dza.tiles["GaiaSource-A1132.tar"] = _tar(
            _members("GaiaSource", "A1133", _source_table([(21, 3.0, 30.0)]))
        )
        downloader = GaiaSourceDownloader(dza.client())
        with pytest.raises(DownloadError, match="1 chunks failed"):
            downloader.download()
        assert not (downloader.out_dir / "gaia_source_A1132.parquet").exists()

    def test_a_table_the_manifest_lacks_fails(self, dza):
        del dza.tiles["AllSourceFlags-000.tar"], dza.tiles["AllSourceFlags-A1132.tar"]
        with pytest.raises(DownloadError, match="no table AllSourceFlags"):
            GaiaSourceDownloader(dza.client()).download()

    @pytest.mark.parametrize(
        ("table", "name"),
        [
            ("gaia_source", "GaiaSource"),
            ("dr3_neighbourhood", "Dr3Neighbourhood"),
            ("ap_xp", "ApXp"),
            ("nss_two_body_orbit", "NssTwoBodyOrbit"),
        ],
    )
    def test_manifest_names(self, table, name):
        assert gaia_dr4.dza_table(table) == name

    @pytest.mark.parametrize("region", ["420", "7021133", "A11130"])
    def test_manifest_regions(self, region):
        manifest = gaia_dr4.DzaManifest({"T": {"tile": {region: 0.664}}}, {})
        (upstream,) = gaia_dr4.dza_regions(manifest, "t").values()
        (file,) = upstream.files
        assert file.url.endswith(f"/T/T-{region}.tar")
        assert file.fits(712_785_920)
        assert not file.fits(712_785_920 + 2 * gaia_dr4.DZA_SIZE_SLACK)

    def test_the_environment_picks_the_source(self, monkeypatch):
        monkeypatch.setattr(gaia_dr4, "SOURCE", gaia_dr4.ESA)
        monkeypatch.setenv(gaia_dr4.SOURCE_ENV, "dza")
        assert gaia_dr4.upstream_source() == gaia_dr4.DZA
        monkeypatch.setenv(gaia_dr4.SOURCE_ENV, "aip")
        with pytest.raises(DownloadError, match="not 'esa' or 'dza'"):
            gaia_dr4.upstream_source()

    def test_columns_skip_a_leading_folder(self, dza):
        name = "GaiaSource-000.tar"
        sink = io.BytesIO()
        with tarfile.open(fileobj=sink, mode="w") as tar:
            folder = tarfile.TarInfo("home/u/GAIA_DR4/Group/GaiaSource/data")
            folder.type = tarfile.DIRTYPE
            tar.addfile(folder)
            for member, content in _members(
                "GaiaSource", "000", _source_table([(10, 2.0, 20.0)])
            ).items():
                info = tarfile.TarInfo(member)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        dza.tiles[name] = sink.getvalue()
        schema = gaia_dr4.fetch_tar_schema(
            dza.client(), f"{gaia_dr4.DZA_TILES_URL}/GaiaSource/{name}"
        )
        assert "source_id" in schema.names

    def test_a_bad_manifest_region_fails(self):
        manifest = gaia_dr4.DzaManifest({"T": {"tile": {"C00": 0.1}}}, {})
        with pytest.raises(DownloadError, match="has a region 'C00'"):
            gaia_dr4.dza_regions(manifest, "t")

    def test_an_empty_tile_is_read_from_tap(self, dza):
        dza.tiles["GaiaSource-A1132.tar"] = b""
        sink = io.BytesIO()
        pcsv.write_csv(_source_table([(21, 3.0, 30.0), (22, 0.1, 1.0)]), sink)
        dza.tap = sink.getvalue().decode()
        downloader = GaiaSourceDownloader(dza.client())
        downloader.download()
        assert dza.requested.count("GaiaSource-A1132.tar") == 1
        first, end = gaia_dr4.source_id_range("A1132")
        assert all(
            f"FROM gaiadr4.gaia_source WHERE source_id >= {first} AND "
            f"source_id < {end}" in query
            for query in dza.queries
        )
        written = pq.read_table(downloader.out_dir / "gaia_source_A1132.parquet")
        assert written["source_id"].to_pylist() == [21]
        assert written["non_single_star"].to_pylist() == [21]
        other = pq.read_schema(downloader.out_dir / "gaia_source_000.parquet")
        assert written.schema.remove_metadata() == other.remove_metadata()
        assert downloader.is_complete(None)

        dza.queries.clear()
        downloader.download()
        assert dza.queries == []

    def test_tap_rows_take_the_types_of_a_tile(self, dza):
        correlations = pa.list_(pa.field("element", pa.float32(), nullable=False))
        schema = pa.schema(
            [
                pa.field("solution_id", pa.int64(), nullable=False),
                ("source_id", pa.int64()),
                ("m1", pa.float32()),
                ("m1_ref", pa.string()),
                ("correlations", correlations),
            ]
        )
        dza.tiles["NssMasses-000.tar"] = _tar(
            _members("NssMasses", "000", schema.empty_table())
        )
        dza.tap = (
            "solution_id,source_id,m1,m1_ref,correlations\n"
            '7,10,0.5,IsocLum,"(0.25, -0.5, 1.0E-4)"\n'
            "7,11,,,\n"
        )
        reference = gaia_dr4.UpstreamFile(
            f"{gaia_dr4.DZA_TILES_URL}/NssMasses/NssMasses-000.tar", 0
        )
        rows = gaia_dr4.read_tap(dza.client(), "nss_masses", reference, "9330", None)
        assert rows.schema == schema
        assert rows.to_pylist()[1] == {
            "solution_id": 7,
            "source_id": 11,
            "m1": None,
            "m1_ref": None,
            "correlations": None,
        }
        assert rows["correlations"].to_pylist()[0] == pytest.approx([0.25, -0.5, 1e-4])

    def test_a_cut_tap_answer_fails(self, dza):
        dza.tiles["GaiaSource-A1132.tar"] = b""
        sink = io.BytesIO()
        pcsv.write_csv(_source_table([(21, 3.0, 30.0)]), sink)
        dza.tap = sink.getvalue().decode() + "\n"
        downloader = GaiaSourceDownloader(dza.client())
        with pytest.raises(DownloadError, match="1 chunks failed"):
            downloader.download()
        assert not (downloader.out_dir / "gaia_source_A1132.parquet").exists()

    @pytest.mark.parametrize(
        ("region", "pixel", "level"),
        [("000", 0, 2), ("9330", 636, 3), ("A1132", 2654, 4), ("B333333", 49151, 6)],
    )
    def test_source_id_range(self, region, pixel, level):
        shift = 35 + 2 * (12 - level)
        assert gaia_dr4.source_id_range(region) == (
            pixel << shift,
            (pixel + 1) << shift,
        )


class TestDr3Neighbourhood:
    """The DR3 neighbours, kept whole."""

    def test_keeps_every_pair(self, tmp_path, monkeypatch):
        pairs = pa.table(
            {
                "source_id": pa.array([5, 5, 6], pa.int64()),
                "dr3_source_id": pa.array([5, 7, 6], pa.int64()),
                "angular_distance": pa.array([1.0, 900.0, 3.0], pa.float32()),
                "magnitude_difference": pa.array([0.0, 2.0, 0.1], pa.float32()),
                "proper_motion_propagation": [True, True, False],
                "probable_match": [True, False, True],
            }
        )
        bucket = _Bucket(
            {
                "Gaia/gdr4/dr3_neighbourhood/Dr3Neighbourhood_000.parquet": _parquet(
                    pairs
                )
            }
        )
        _run_inline(monkeypatch, tmp_path, bucket.client(), regions=1)
        downloader = GaiaDr3NeighbourhoodDownloader(bucket.client())
        downloader.download()

        kept = pq.read_table(downloader.out_dir / "dr3_neighbourhood_000.parquet")
        assert kept.to_pydict() == pairs.to_pydict()
        files = json.loads((downloader.out_dir / "_files.json").read_text())
        assert list(files) == ["dr3_neighbourhood_000.parquet"]
        assert downloader.is_complete(None)


class TestExclude:
    """A table kept whole but for the columns `exclude` names."""

    class _Excluding(RegionTableDownloader):
        name = "excluding"
        table_path = "gdr4/t"
        exclude = ("solution_id",)
        select = staticmethod(gaia_bulk.keep_all)

    def test_excluded_column_is_not_written(self, tmp_path, monkeypatch):
        table = pa.table(
            {
                "solution_id": pa.array([7, 7], pa.int64()),
                "source_id": pa.array([1, 2], pa.int64()),
                "x": [0.5, 1.5],
            }
        )
        bucket = _Bucket({"Gaia/gdr4/t/T_000.parquet": _parquet(table)})
        _run_inline(monkeypatch, tmp_path, bucket.client(), regions=1)
        downloader = self._Excluding(bucket.client())
        downloader.download()
        written = pq.read_table(downloader.out_dir / "t_000.parquet")
        assert written.column_names == ["source_id", "x"]
        columns = json.loads((downloader.out_dir / "columns.json").read_text())
        assert [c["name"] for c in columns] == ["source_id", "x"]

        bucket.requested.clear()
        downloader.download()
        assert bucket.requested == []


class TestReleaseNotes:
    """The citation and licence notes of the release."""

    def test_notes_in_a_folder_are_found(self, tmp_path, caplog):
        bucket = _Bucket(
            {
                "Gaia/gdr4/gaia_source/GaiaSource_000.parquet": b"",
                "Gaia/gdr4/_documentation/_citation.txt": b"cite",
                "Gaia/gdr4/_documentation/_licence.txt": b"licence",
            }
        )
        with caplog.at_level(logging.WARNING):
            fetch_release_notes(bucket.client(), tmp_path)
        assert (tmp_path / "_documentation/_licence.txt").read_bytes() == b"licence"
        assert caplog.records == []

    def test_missing_notes_are_logged(self, tmp_path, caplog):
        bucket = _Bucket({"Gaia/gdr4/_citation.txt": b"cite"})
        with caplog.at_level(logging.WARNING):
            fetch_release_notes(bucket.client(), tmp_path)
        assert (tmp_path / "_citation.txt").read_bytes() == b"cite"
        assert "no licence note" in caplog.text


def test_a_bare_angle_bracket_in_a_description_is_text():
    votable = (
        b'<VOTABLE><RESOURCE><TABLE><FIELD name="f" unit="mag">'
        b"<DESCRIPTION>\n  Fcms / <Fg> flux &amp; factor\n</DESCRIPTION>"
        b"</FIELD></TABLE></RESOURCE></VOTABLE>"
    )
    schema = pa.schema([("f", pa.float64())]).with_metadata(
        {b"IVOA.VOTable-Parquet.content": votable}
    )
    (column,) = gaia_dr4.parse_columns(schema)
    assert (column.unit, column.description) == ("mag", "Fcms / <Fg> flux & factor")


def test_bulk_providers_run_only_when_named():
    assert {
        "earth_cloud_heights",
        "earth_cloud_model",
        "earth_cloud_model_gfs",
        "earth_cloud_model_icon_archive",
        "earth_sentinel2",
        "earth_sentinel2_observations",
        "earth_etopo",
        "earth_glo90",
        "earth_lima",
        "earth_moa",
        "earth_modis",
        "earth_sea_ice",
        "launch_imagery",
        "gaia_source",
        "gaia_dr3_neighbourhood",
        "gaia_ap_xp",
        "gaia_ap_rvs",
        "gaia_ap_hot",
        "gaia_ap_emission",
        "gaia_nss_two_body_orbit",
        "gaia_nss_acceleration_astro",
        "gaia_nss_masses",
        "gaia_nss_resolved_pair",
        "gaia_nss_multiplicity",
        "gaia_lmc_smc_members",
        "gaia_lmc_smc_source",
        "gaia_lmc_smc_rrlyrae",
        "gaia_lmc_smc_crowded_field",
    } == EXPLICIT_ONLY
    assert EXPLICIT_ONLY <= SOURCES.keys()
    assert not EXPLICIT_ONLY & set(ALL_SOURCES)
