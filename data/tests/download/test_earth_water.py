"""Tests for the quarterly water mask downloader."""

import io
import json
import zipfile

import httpx
import pytest

from space_map_data.download.providers.images import earth_water
from space_map_data.download.providers.images.earth_water import (
    EarthWaterDownloader,
    quarter_months,
    water_bodies_key,
)


class _Body(io.BytesIO):
    def iter_chunks(self, size: int):
        while chunk := self.read(size):
            yield chunk


class FakeS3:
    """``get_object`` over in-memory objects, which can come up short."""

    def __init__(self, short: int = 0) -> None:
        self.short = short
        self.keys: list[str] = []
        self.agents: list[str] = []

    def get_object(self, Bucket, Key):
        self.keys.append(Key)
        data = Key.encode()
        return {"ContentLength": len(data), "Body": _Body(data[self.short :])}


@pytest.fixture
def downloader(tmp_path, monkeypatch):
    monkeypatch.setattr(earth_water, "SOURCES_TEXTURES_DIR", tmp_path)
    with httpx.Client(headers={"User-Agent": "test-agent"}) as client:
        yield EarthWaterDownloader(client)


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()

    def connect(user_agent):
        fake.agents.append(user_agent)
        return fake

    monkeypatch.setattr(earth_water, "cdse_s3", connect)
    return fake


def test_quarter_months():
    assert quarter_months("2025-Q4") == ["2025-10", "2025-11", "2025-12"]
    assert quarter_months("2026-Q1") == ["2026-01", "2026-02", "2026-03"]


def test_water_bodies_key():
    assert water_bodies_key("2026-02") == (
        "CLMS/bio-geophysical/water_bodies/wb_global_100m_monthly_v1/2026/02/01/"
        "c_gls_WB100_202602010000_GLOBE_S2_V1.0.1_cog/"
        "c_gls_WB100-WB_202602010000_GLOBE_S2_V1.0.1.tiff"
    )


class TestFetchWaterBodies:
    """Every month of the four quarters, once, through one client."""

    def test_months_by_quarter(self, downloader, s3):
        files = downloader._fetch_water_bodies()

        assert files.keys() == earth_water.QUARTERS.keys()
        assert [path.parent.name for path in files["2025-Q4"]] == quarter_months(
            "2025-Q4"
        )
        assert len(s3.keys) == 12
        assert s3.agents == ["test-agent"]
        path = files["2026-Q3"][2]
        assert path.read_bytes() == water_bodies_key("2026-09").encode()
        assert not list(path.parent.glob(".*"))

    def test_files_on_disk_are_kept(self, downloader, s3):
        downloader._fetch_water_bodies()
        s3.keys.clear()
        s3.agents.clear()

        downloader._fetch_water_bodies()

        assert s3.keys == [] and s3.agents == []

    def test_a_short_file_is_dropped(self, downloader, s3):
        s3.short = 1
        with pytest.raises(earth_water.DownloadError, match="bytes"):
            downloader._fetch_water_bodies()
        assert not list(downloader.water_bodies_dir.rglob("*.tiff"))
        assert not list(downloader.water_bodies_dir.rglob(".*"))


def test_download_records_each_quarter_mask(downloader, s3, monkeypatch):
    rendered = {}

    def render(*, ocean, shorelines, elevation, months, masks, tier_path):
        rendered.update(months=months, masks=masks)
        for path in (*masks.values(), tier_path):
            path.write_bytes(path.name.encode())

    monkeypatch.setattr(downloader, "_fetch_shapefile", lambda *args, **kwargs: None)
    monkeypatch.setattr(earth_water, "render_water_masks", render)
    assert not downloader.is_complete(None)
    with pytest.raises(earth_water.DownloadError, match="ETOPO"):
        downloader.download()

    downloader.elevation.mkdir(parents=True)
    for name in earth_water.tile_names():
        (downloader.elevation / name).touch()
    downloader.download()

    masks = json.loads(downloader.metadata_file.read_text())["masks"]
    assert masks.keys() == earth_water.QUARTERS.keys()
    assert masks["2026-Q1"]["file"] == "water-mask-2026-Q1.tif"
    assert len(masks["2026-Q1"]["sha256"]) == 64
    assert rendered["masks"]["2026-Q1"].name == "water-mask-2026-Q1.tif"
    assert downloader.is_complete(None)

    (downloader.out_dir / "water-mask-2025-Q4.tif").unlink()
    assert not downloader.is_complete(None)


def test_shapefile_layer_is_extracted_alone(tmp_path, monkeypatch):
    """Only the files of the layer leave the archive; a frozen one is kept."""
    monkeypatch.setattr(earth_water, "MIN_ARCHIVE_BYTES", 0)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        for name in ("GSHHS_f_L1.shp", "GSHHS_f_L1.dbf", "GSHHS_f_L2.shp"):
            zf.writestr(f"GSHHS_shp/f/{name}", name)
        zf.writestr("LICENSE.TXT", "LGPL")
    requests = []

    def serve(request):
        requests.append(request)
        return httpx.Response(200, content=archive.getvalue())

    monkeypatch.setattr(earth_water, "SOURCES_TEXTURES_DIR", tmp_path)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        downloader = EarthWaterDownloader(client)
        for _ in range(2):
            downloader._fetch_shapefile(
                earth_water.GSHHG_URL, downloader.gshhg, expires=False
            )

    assert len(requests) == 1
    assert sorted(
        path.name for path in downloader.vectors_dir.rglob("*") if path.is_file()
    ) == ["GSHHS_f_L1.dbf", "GSHHS_f_L1.shp"]
