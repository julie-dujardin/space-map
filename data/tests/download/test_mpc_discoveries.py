"""Tests for the downloader of the MPC's discovery circumstances."""

import gzip
import json

import httpx
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.objects import mpc_discoveries
from space_map_data.download.providers.objects.mpc_discoveries import (
    MPCDiscoveriesDownloader,
)

LIST = gzip.compress(
    b"     (1) Ceres                           1801 01 01  Palermo"
    b"                  Piazzi, G.\n"
    b"     (2) Pallas                          1802 03 28  Bremen"
    b"                   Olbers, H. W.\n"
)


@pytest.fixture
def downloader(tmp_path, monkeypatch) -> MPCDiscoveriesDownloader:
    monkeypatch.setattr(mpc_discoveries, "DOWNLOAD_DIR", tmp_path)
    monkeypatch.setattr(mpc_discoveries, "MIN_ROWS", 2)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=LIST))
    return MPCDiscoveriesDownloader(httpx.Client(transport=transport))


class TestDownload:
    """What a run writes, and when it refuses."""

    def test_writes_the_list_as_served(self, downloader):
        downloader.download()
        assert downloader.list_file.read_bytes() == LIST
        assert json.loads(downloader.metadata_file.read_text())["record_count"] == 2

    def test_a_list_shorter_than_the_last_one_fails(self, downloader):
        downloader.metadata_file.write_text(json.dumps({"record_count": 3}))
        with pytest.raises(DownloadError, match="at least 3 are expected"):
            downloader.download()
        assert not downloader.list_file.exists()
