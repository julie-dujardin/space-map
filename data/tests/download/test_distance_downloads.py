"""Tests for the Bailer-Jones and UltracoolSheet downloads."""

import hashlib
import json

import httpx
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import ultracoolsheet
from space_map_data.download.providers.stars.ultracoolsheet import (
    UltracoolSheetDownloader,
)

CSV = b"name,exoplanet\nLuhman 16,N\n"


class TestUltracoolSheet:
    """The main table of one Zenodo release, checked by its MD5."""

    def make(self, tmp_path, monkeypatch, checksum: str) -> UltracoolSheetDownloader:
        monkeypatch.setattr(ultracoolsheet, "OUT_DIR", tmp_path / "out")
        record = {
            "files": [
                {
                    "key": ultracoolsheet.SOURCE_FILE,
                    "checksum": f"md5:{checksum}",
                    "links": {"self": "https://zenodo.test/main"},
                }
            ]
        }

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith(str(ultracoolsheet.RECORD)):
                return httpx.Response(200, json=record)
            return httpx.Response(200, content=CSV)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        return UltracoolSheetDownloader(client)

    def test_writes_the_table(self, tmp_path, monkeypatch):
        downloader = self.make(tmp_path, monkeypatch, hashlib.md5(CSV).hexdigest())
        downloader.download()
        out = ultracoolsheet.OUT_DIR / ultracoolsheet.MAIN_FILE
        assert out.read_bytes() == CSV
        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["record_count"], meta["record"]) == (1, ultracoolsheet.RECORD)
        assert downloader.is_complete(None)

    def test_a_wrong_checksum_writes_nothing(self, tmp_path, monkeypatch):
        downloader = self.make(tmp_path, monkeypatch, "0" * 32)
        with pytest.raises(DownloadError, match="MD5"):
            downloader.download()
        assert not (ultracoolsheet.OUT_DIR / ultracoolsheet.MAIN_FILE).exists()
