"""Checks for the DAMIT download: which export it takes, that a broken table
export stops it before the archive, and that an archive missing most models
never replaces a good extract."""

import io
import tarfile
from pathlib import Path

import httpx
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.three_d import damit

MODELS_CSV = "id,asteroid_id,lambda\r\n1,10,5\r\n2,10,6\r\n3,11,7\r\n"


def _listing(*names: str) -> str:
    links = "".join(
        f'<li><a href="/projects/damit/exports/complete/{name}">{name} (1.31 GB)</a></li>'
        for name in names
    )
    return f"<ul>{links}</ul>"


def _archive(path: Path, *names: str) -> Path:
    root = "damit-20261001T000303Z"
    with tarfile.open(path, "w:gz") as tar:
        for name in names:
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    return path


def _tables() -> dict[str, str]:
    tables = dict.fromkeys(damit.TABLES, "id\r\n")
    tables["asteroid_models"] = MODELS_CSV
    tables["asteroids"] = "id,number\r\n10,1\r\n11,2\r\n"
    return tables


def _downloader(handler) -> damit.DAMITDownloader:
    downloader = damit.DAMITDownloader.__new__(damit.DAMITDownloader)
    downloader.client = httpx.Client(transport=httpx.MockTransport(handler))
    downloader.out_dir = Path("/nonexistent")
    return downloader


class TestNewestArchive:
    """The first export the page lists."""

    def test_takes_the_first_listed(self):
        page = _listing(
            "damit-20261221T010303Z.tar.gz",
            "damit-20261220T010304Z.tar.gz",
        )
        assert damit.newest_archive(page) == "damit-20261221T010303Z.tar.gz"

    def test_page_without_exports_is_an_error(self):
        with pytest.raises(DownloadError):
            damit.newest_archive("<ul></ul>")


class TestFetchTables:
    """Every table, as text ingest reads, or an error."""

    def test_strips_the_byte_order_mark(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=b'\xef\xbb\xbf"id","number"\r\n',
                headers={"content-type": "text/plain; charset=UTF-8"},
            )

        tables = _downloader(handler)._fetch_tables()
        assert set(tables) == set(damit.TABLES)
        assert tables["asteroids"].startswith('"id"')

    def test_a_failing_table_is_an_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/asteroid_models"):
                return httpx.Response(500, text="<html>error</html>")
            return httpx.Response(200, text="id\r\n")

        with pytest.raises(DownloadError, match="asteroid_models"):
            _downloader(handler)._fetch_tables()

    def test_an_html_page_is_an_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, text="<html></html>", headers={"content-type": "text/html"}
            )

        with pytest.raises(DownloadError):
            _downloader(handler)._fetch_tables()


class TestDownload:
    """A broken table export costs the tables, not the archive."""

    def test_no_archive_request_when_a_table_fails(self, tmp_path, monkeypatch):
        monkeypatch.setattr(damit, "EXTRACT_DIR", tmp_path / "damit")
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(request.url.path)
            if request.url.path.endswith("/exports"):
                return httpx.Response(
                    200, text=_listing("damit-20261221T010303Z.tar.gz")
                )
            return httpx.Response(500)

        downloader = _downloader(handler)
        downloader.out_dir = tmp_path
        with pytest.raises(DownloadError):
            downloader.download()
        assert not any("/complete/" in path for path in requested)

    def test_a_rejected_export_is_not_fetched_again(self, tmp_path, monkeypatch):
        monkeypatch.setattr(damit, "EXTRACT_DIR", tmp_path / "damit")
        rejected = tmp_path / "rejected-export"
        rejected.write_text("damit-20261221T010303Z.tar.gz" + chr(10))
        monkeypatch.setattr(damit, "REJECTED_FILE", rejected)
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(request.url.path)
            return httpx.Response(200, text=_listing("damit-20261221T010303Z.tar.gz"))

        downloader = _downloader(handler)
        downloader.out_dir = tmp_path
        with pytest.raises(DownloadError, match="rejected before"):
            downloader.download()
        assert requested == ["/projects/damit/exports"]

    def test_an_export_missing_most_models_is_recorded(self, tmp_path, monkeypatch):
        monkeypatch.setattr(damit, "EXTRACT_DIR", tmp_path / "damit")
        rejected = tmp_path / "rejected-export"
        monkeypatch.setattr(damit, "REJECTED_FILE", rejected)
        name = "damit-20261221T010303Z.tar.gz"
        monkeypatch.setattr(
            damit,
            "download_resumable",
            lambda client, url, dest: (
                _archive(dest, "files/asteroid_10/model_1/shape.txt") is not None
            ),
        )
        downloader = _downloader(None)
        downloader.out_dir = tmp_path
        monkeypatch.setattr(downloader, "_newest_archive_name", lambda: name)
        monkeypatch.setattr(downloader, "_fetch_tables", _tables)
        with pytest.raises(DownloadError, match="rejected"):
            downloader.download()
        assert rejected.read_text().strip() == name
        assert not (tmp_path / name).exists()


class TestExtract:
    """The extract in place goes only for an archive with most models' files."""

    @pytest.fixture
    def extract_dir(self, tmp_path, monkeypatch) -> Path:
        path = tmp_path / "damit"
        path.mkdir()
        (path / "old.txt").write_text("old")
        monkeypatch.setattr(damit, "EXTRACT_DIR", path)
        return path

    def test_whole_archive_replaces_the_extract(self, extract_dir, tmp_path):
        archive = _archive(
            tmp_path / "whole.tar.gz",
            "files/asteroid_10/model_1/shape.txt",
            "files/asteroid_10/model_2/shape.txt",
            "files/asteroid_11/model_3/shape.txt",
        )
        _downloader(None)._extract(archive, _tables())
        assert damit.has_tables(extract_dir)
        assert not (extract_dir / "old.txt").exists()
        assert not extract_dir.with_name("damit.new").exists()

    def test_fetched_tables_replace_the_archives_own(self, extract_dir, tmp_path):
        archive = _archive(
            tmp_path / "whole.tar.gz",
            "tables/asteroid_models.csv",
            "files/asteroid_10/model_1/shape.txt",
            "files/asteroid_10/model_2/shape.txt",
            "files/asteroid_11/model_3/shape.txt",
        )
        _downloader(None)._extract(archive, _tables())
        models = extract_dir / "tables" / "asteroid_models.csv"
        assert models.read_text(newline="") == MODELS_CSV

    def test_archive_missing_most_models_leaves_the_extract(
        self, extract_dir, tmp_path
    ):
        archive = _archive(
            tmp_path / "cut.tar.gz", "files/asteroid_10/model_1/shape.txt"
        )
        with pytest.raises(DownloadError, match="33%"):
            _downloader(None)._extract(archive, _tables())
        assert (extract_dir / "old.txt").read_text() == "old"
        assert not extract_dir.with_name("damit.new").exists()
