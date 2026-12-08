"""Commons source images stream to disk and appear only when complete."""

import httpx
import pytest

from space_map_data.download.providers.images import commons
from space_map_data.download.providers.images.commons import CommonsDownloader


def downloader(handler, tmp_path, monkeypatch) -> CommonsDownloader:
    monkeypatch.setattr(commons, "COMMONS_DIR", tmp_path / "commons")
    monkeypatch.setattr(commons.time, "sleep", lambda _s: None)
    return CommonsDownloader(httpx.Client(transport=httpx.MockTransport(handler)))


class TestDownloadOne:
    def test_a_429_is_retried_and_the_body_streams_to_the_file(
        self, tmp_path, monkeypatch
    ):
        replies = iter(
            [
                httpx.Response(429, headers={"retry-after": "1"}),
                httpx.Response(200, content=b"x" * (3 << 20)),
            ]
        )
        loader = downloader(lambda _r: next(replies), tmp_path, monkeypatch)
        out = tmp_path / "source.jpg"
        assert loader._download_one("https://commons.example/a.jpg", out)
        assert out.read_bytes() == b"x" * (3 << 20)
        assert not (tmp_path / "source.jpg.part").exists()

    @pytest.mark.parametrize("status", [404, 500])
    def test_a_failed_download_leaves_no_file(self, tmp_path, monkeypatch, status):
        loader = downloader(lambda _r: httpx.Response(status), tmp_path, monkeypatch)
        out = tmp_path / "source.jpg"
        assert not loader._download_one("https://commons.example/a.jpg", out)
        assert list(tmp_path.glob("source.jpg*")) == []
