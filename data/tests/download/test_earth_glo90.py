"""Tests for the Copernicus GLO-90 downloader."""

import io
import json

import httpx
import numpy as np
import pytest
import tifffile

from space_map_data.download.providers.images import earth_glo90
from space_map_data.download.providers.images.earth_glo90 import (
    EarthGlo90Downloader,
    Pace,
)

NAMES = [
    "Copernicus_DSM_COG_30_N47_00_E008_00_DEM",
    "Copernicus_DSM_COG_30_S01_00_W080_00_DEM",
]


@pytest.fixture(autouse=True)
def _fast(tmp_path, monkeypatch):
    monkeypatch.setattr(earth_glo90, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(earth_glo90, "RETRY_PAUSE_SECONDS", 0.0)
    monkeypatch.setattr(earth_glo90, "BYTES_PER_SECOND", 1e12)
    water = tmp_path / "water.shp"
    water.touch()
    monkeypatch.setattr(earth_glo90, "WATER_POLYGONS", water)


def _tiff(rows: int = 1200) -> bytes:
    buf = io.BytesIO()
    tifffile.imwrite(buf, np.zeros((rows, 4), np.float32))
    return buf.getvalue()


def _client(tiles: dict[str, bytes], seen: list[str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/tileList.txt":
            return httpx.Response(200, text="\n".join(NAMES) + "\n")
        name = request.url.path.rsplit("/", 1)[-1].removesuffix(".tif")
        return httpx.Response(200, content=tiles[name])

    return httpx.Client(transport=httpx.MockTransport(handler))


def _renders(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(
        earth_glo90, "render_land_heights", lambda **kwargs: calls.append(kwargs)
    )
    return calls


class TestDownload:
    """Tiles are fetched once, checked, and merged when all are in."""

    def test_fetches_the_dem_layer_and_merges(self, tmp_path, monkeypatch):
        calls = _renders(monkeypatch)
        seen: list[str] = []
        downloader = EarthGlo90Downloader(
            _client({name: _tiff() for name in NAMES}, seen)
        )
        downloader.download()
        assert f"/{NAMES[0]}/{NAMES[0]}.tif" in seen
        out = tmp_path / "displacement" / "earth" / "glo90"
        assert sorted(p.stem for p in out.glob("*.tif")) == sorted(NAMES)
        (call,) = calls
        assert set(call["tiles"]) == {(47, 8), (-1, -80)}
        assert call["full_path"].name == earth_glo90.FULL_FILE
        meta = json.loads((out / "metadata.json").read_text())
        assert meta["complete"] is True and "WorldDEM-90" in meta["credit"]

    def test_finished_tiles_are_kept(self, tmp_path, monkeypatch):
        _renders(monkeypatch)
        out = tmp_path / "displacement" / "earth" / "glo90"
        out.mkdir(parents=True)
        (out / f"{NAMES[0]}.tif").write_bytes(_tiff())
        seen: list[str] = []
        EarthGlo90Downloader(_client({NAMES[1]: _tiff()}, seen)).download()
        assert not any(NAMES[0] in path for path in seen)

    def test_a_bad_tile_leaves_the_download_incomplete(self, tmp_path, monkeypatch):
        calls = _renders(monkeypatch)
        tiles = {NAMES[0]: _tiff(), NAMES[1]: _tiff(rows=600)}
        downloader = EarthGlo90Downloader(_client(tiles, []))
        downloader.download()
        out = tmp_path / "displacement" / "earth" / "glo90"
        assert not (out / f"{NAMES[1]}.tif").exists()
        assert not list(out.glob(".*.part"))
        assert calls == []
        assert not downloader.is_complete(None)

    def test_complete_needs_the_merged_files(self, tmp_path, monkeypatch):
        _renders(monkeypatch)
        downloader = EarthGlo90Downloader(
            _client({name: _tiff() for name in NAMES}, [])
        )
        downloader.download()
        assert not downloader.is_complete(None)
        for path in downloader.merged:
            path.touch()
        assert downloader.is_complete(None)


class TestPace:
    """Bytes are spaced to the rate across calls, with no credit for idling."""

    def test_waits_for_the_bytes_before(self, monkeypatch):
        waits: list[float] = []
        monkeypatch.setattr(earth_glo90.time, "sleep", waits.append)
        clock = iter([0.0, 0.0, 0.0, 10.0])
        monkeypatch.setattr(earth_glo90.time, "monotonic", lambda: next(clock))
        pace = Pace(100.0)
        pace.take(50)
        pace.take(50)
        pace.take(50)
        assert waits == pytest.approx([0.5, 1.0, 0.5])
