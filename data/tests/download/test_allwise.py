"""The AllWISE provider: batched upload matches at a fake IRSA TAP service."""

import email
import email.policy
import json
import re

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.catalogues import allwise as provider
from space_map_data.download.providers.exoplanets import tap
from space_map_data.extrasolar.galaxies.sources import allwise

_ROW = re.compile(rb"<TR><TD>(\d+)</TD><TD>([^<]+)</TD><TD>([^<]+)</TD></TR>")


def form(request: httpx.Request) -> dict[str, bytes]:
    """The fields of a multipart form."""
    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = email.message_from_bytes(head + request.content, policy=email.policy.HTTP)
    found = {}
    for part in message.iter_parts():
        payload = part.get_payload(decode=True)
        name = part.get_param("name", header="content-disposition")
        found[str(name)] = payload if isinstance(payload, bytes) else b""
    return found


class Irsa:
    """A fake TAP service: one AllWISE source 1″ north of each position."""

    def __init__(self) -> None:
        self.batches: list[list[int]] = []
        # Uploads that fail before the service answers again.
        self.failing: set[int] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        fields = form(request)
        assert b"TAP_UPLOAD.sent" in fields["QUERY"]
        assert fields["UPLOAD"] == b"sent,param:sent"
        rows = [
            (int(n), float(ra), float(dec))
            for n, ra, dec in _ROW.findall(fields["sent"])
        ]
        first = rows[0][0]
        if first in self.failing:
            return httpx.Response(503, text="busy")
        self.batches.append([n for n, _, _ in rows])
        header = "n," + ",".join(provider.COLUMNS)
        lines = [
            f"{n},J{n:06d},{ra},{dec + 1 / 3600},15.0,0.05,20.0,1.1,0,0000"
            for n, ra, dec in rows
        ]
        return httpx.Response(200, text="\n".join([header, *lines]) + "\n")


@pytest.fixture
def service(monkeypatch) -> Irsa:
    monkeypatch.setattr(tap, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(provider, "BATCH", 4)
    return Irsa()


@pytest.fixture
def out_dir(tmp_path):
    positions = pa.table(
        {
            "catalogue": ["sdss"] * 6 + ["desi"] * 4,
            "release": ["specobjid"] * 6 + ["targetid"] * 4,
            "catalogue_id": [str(100 + i) for i in range(10)],
            "ra": np.linspace(10.0, 11.0, 10),
            "dec": np.full(10, 5.0),
        },
        schema=allwise.UPLOAD_SCHEMA,
    )
    pq.write_table(positions, tmp_path / allwise.POSITIONS_FILE)
    return tmp_path


def downloader(service: Irsa, out_dir) -> provider.AllwiseDownloader:
    client = httpx.Client(transport=httpx.MockTransport(service))
    return provider.AllwiseDownloader(client, out_dir)


class TestBatches:
    """The positions go up BATCH at a time, and each answer is one file."""

    def test_each_batch_is_one_upload_and_one_file(self, service, out_dir):
        downloader(service, out_dir).download()
        assert service.batches == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]
        files = sorted(p.name for p in (out_dir / allwise.MATCHES_DIR).iterdir())
        assert files == [
            "00000000-00000003.parquet",
            "00000004-00000007.parquet",
            "00000008-00000009.parquet",
        ]
        table = pq.read_table(out_dir / allwise.MATCHES_DIR / files[2])
        assert table["n"].to_pylist() == [8, 9]
        assert table["designation"].to_pylist() == ["J000008", "J000009"]
        assert table["cc_flags"].to_pylist() == ["0000", "0000"]
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["complete"] is True
        assert meta["record_count"] == 10
        assert meta["sources"] == 10

    def test_an_interrupted_download_goes_on_with_the_missing_batch(
        self, service, out_dir
    ):
        service.failing = {4}
        with pytest.raises(DownloadError):
            downloader(service, out_dir).download()
        assert service.batches == [[0, 1, 2, 3]]
        assert not (out_dir / "metadata.json").exists()
        service.failing = set()
        downloader(service, out_dir).download()
        # The first batch is on disk, so only the other two go up again.
        assert service.batches == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]
        assert json.loads((out_dir / "metadata.json").read_text())["sources"] == 10

    def test_a_complete_download_is_complete(self, service, out_dir):
        found = downloader(service, out_dir)
        found.download()
        assert found.is_complete(None)
