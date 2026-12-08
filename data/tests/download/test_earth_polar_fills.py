"""Tests for the LIMA, MOA and sea-ice downloaders of the Earth colour map."""

import io
import json

import httpx
import numpy as np
import pytest
import tifffile
from PIL import Image

from space_map_data.download.providers.images import (
    arcgis_polar,
    earth_sea_ice,
)
from space_map_data.download.providers.images.arcgis_polar import (
    pole_distance,
    window_origins,
    write_window,
)
from space_map_data.download.providers.images.earth_lima import EarthLimaDownloader
from space_map_data.download.providers.images.earth_moa import EarthMoaDownloader
from space_map_data.download.providers.images.earth_sea_ice import (
    EarthSeaIceDownloader,
    days,
    file_url,
)


@pytest.fixture(autouse=True)
def _fast(tmp_path, monkeypatch):
    for module in (arcgis_polar, earth_sea_ice):
        monkeypatch.setattr(module, "SOURCES_TEXTURES_DIR", tmp_path)
        monkeypatch.setattr(module, "RETRY_PAUSE_SECONDS", 0.0)
    # Real spans (40 m and 125 m at 4096 px) on 32 px tiles keep the grid small.
    monkeypatch.setattr(arcgis_polar, "TILE_PIXELS", 32)
    monkeypatch.setattr(EarthLimaDownloader, "resolution", 40.0 * 128)
    monkeypatch.setattr(EarthMoaDownloader, "resolution", 125.0 * 128)


def _png(rgba: tuple[int, ...], size: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (size, size), rgba).save(buf, "PNG")
    return buf.getvalue()


class TestGeometry:
    """Windows follow the projection, so the counts match the plan."""

    def test_pole_distances_of_the_parallels(self):
        assert pole_distance(90) == 0.0
        assert pole_distance(80) == pytest.approx(1_089_000, rel=0.005)
        assert pole_distance(82.5) < pole_distance(80) < pole_distance(79.5)

    def test_lima_ring_window_count(self):
        n = len(window_origins(79.5, 83.0, 40.0 * 4096))
        assert 100 <= n <= 160

    def test_moa_disc_window_count(self):
        n = len(window_origins(82.0, 90.0, 125.0 * 4096))
        assert 4 <= n <= 16

    def test_windows_are_kept_exactly_where_they_cross_the_ring(self):
        span = 100_000
        r_in, r_out = pole_distance(83.0), pole_distance(79.5)
        kept = set(window_origins(79.5, 83.0, span))
        n = int(r_out // span) + 2
        for i in range(-n, n):
            for j in range(-n, n):
                x0, y0 = i * span, j * span
                # Nearest and farthest point of the window from the pole.
                nx = min(max(0, x0), x0 + span)
                ny = min(max(0, y0), y0 + span)
                fx, fy = max(abs(x0), abs(x0 + span)), max(abs(y0), abs(y0 + span))
                crosses = np.hypot(nx, ny) < r_out and np.hypot(fx, fy) > r_in
                assert ((x0, y0 + span) in kept) == crosses, (x0, y0)


class TestWriteWindow:
    """A window file keeps its pixels and its EPSG:3031 georeferencing."""

    def test_rgba_window(self, tmp_path):
        pixels = np.random.default_rng(0).integers(0, 255, (64, 64, 4), np.uint8)
        write_window(tmp_path / "w.tif", pixels, -1000.0, 2000.0, 40.0)
        with tifffile.TiffFile(tmp_path / "w.tif") as tif:
            np.testing.assert_array_equal(tif.asarray(), pixels)
            geo = tif.pages.first.geotiff_tags
            assert geo is not None
            assert list(geo["ModelPixelScale"]) == [40.0, 40.0, 0.0]
            assert list(geo["ModelTiepoint"]) == [0, 0, 0, -1000.0, 2000.0, 0]
            assert geo["ProjectedCSTypeGeoKey"] == 3031
        assert not (tmp_path / ".w.tif").exists()

    def test_grey_window_with_alpha(self, tmp_path):
        pixels = np.full((64, 64, 2), 7, np.uint8)
        write_window(tmp_path / "g.tif", pixels, 0.0, 0.0, 125.0)
        with tifffile.TiffFile(tmp_path / "g.tif") as tif:
            assert tif.asarray().shape == (64, 64, 2)


class TestPolarExport:
    """The export request, its checks and its output files."""

    def test_lima_request_and_file_names(self, tmp_path):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.params)
            return httpx.Response(
                200,
                content=_png((200, 210, 255, 255)),
                headers={"content-type": "image/png"},
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=2)
        params = seen[0]
        assert params["layers"] == "show:80,81,82,83,84,85"
        assert params["bboxSR"] == params["imageSR"] == "3031"
        assert params["format"] == "png32" and "transparent" not in params
        x0, y0, x1, y1 = map(float, params["bbox"].split(","))
        assert (x1 - x0, y1 - y0) == (40.0 * 128 * 32,) * 2
        files = sorted(
            p.name for p in (tmp_path / "surfaces" / "lima-ring").glob("*.tif")
        )
        assert len(files) == 2 and files[0].startswith("x")
        meta = json.loads(
            (tmp_path / "surfaces" / "lima-ring" / "metadata.json").read_text()
        )
        assert meta["complete"] is False and meta["record_count"] == 2
        assert "LIMA" in meta["credit"]

    def test_moa_keeps_grey_and_alpha(self, tmp_path):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_png((150, 150, 150, 255)),
                headers={"content-type": "image/png"},
            )

        downloader = EarthMoaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        (path,) = (tmp_path / "surfaces" / "moa-pole").glob("*.tif")
        with tifffile.TiffFile(path) as tif:
            assert tif.asarray().shape == (32, 32, 2)
            assert int(tif.asarray()[0, 0, 0]) == 150

    def test_bright_white_stays_opaque_under_a_transparent_colour_key(self, tmp_path):
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), (255, 255, 255)).save(
            buf, "PNG", transparency=(255, 255, 255)
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, content=buf.getvalue(), headers={"content-type": "image/png"}
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        (path,) = (tmp_path / "surfaces" / "lima-ring").glob("*.tif")
        assert int(tifffile.imread(path)[..., 3].min()) == 255

    def test_a_window_with_nothing_in_the_band_is_not_written(self, tmp_path):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, content=_png((0, 0, 0, 0)), headers={"content-type": "image/png"}
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        root = tmp_path / "surfaces" / "lima-ring"
        assert not list(root.glob("*.tif"))
        meta = json.loads((root / "metadata.json").read_text())
        assert meta["complete"] is False and len(meta["empty_windows"]) == 1

    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(
                200,
                json={"error": {"code": 504}},
                headers={"content-type": "application/json"},
            ),
            httpx.Response(
                200, content=b"<html>busy</html>", headers={"content-type": "text/html"}
            ),
            httpx.Response(429, headers={"retry-after": "0"}),
            httpx.Response(408),
        ],
    )
    def test_busy_answers_are_retried(self, answer):
        answers = [answer, None]

        def handler(request: httpx.Request) -> httpx.Response:
            if (first := answers.pop(0)) is not None:
                return first
            return httpx.Response(
                200, content=_png((1, 2, 3, 255)), headers={"content-type": "image/png"}
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        assert answers == []

    def test_existing_windows_are_not_fetched_again(self, tmp_path):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(
                200, content=_png((1, 2, 3, 255)), headers={"content-type": "image/png"}
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=2)
        downloader.download(limit=2)
        assert len(calls) == 2

    def test_an_error_page_with_status_200_fails(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"error": {"code": 400}},
                headers={"content-type": "application/json"},
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        with pytest.raises(arcgis_polar.DownloadError, match="expected a PNG"):
            downloader.download(limit=1)

    def test_server_errors_are_retried(self):
        answers = [503, 502, 200]

        def handler(request: httpx.Request) -> httpx.Response:
            code = answers.pop(0)
            if code != 200:
                return httpx.Response(code)
            return httpx.Response(
                200, content=_png((1, 2, 3, 255)), headers={"content-type": "image/png"}
            )

        downloader = EarthLimaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        assert answers == []

    def test_a_wrong_image_size_fails(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_png((1, 2, 3, 255), size=16),
                headers={"content-type": "image/png"},
            )

        downloader = EarthMoaDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        with pytest.raises(arcgis_polar.DownloadError, match="pixels"):
            downloader.download(limit=1)


class TestSeaIce:
    """One GeoTIFF in three days, per hemisphere."""

    def test_days_span_the_four_quarters(self):
        d = days()
        assert len(d) == 122
        assert str(d[0]) == "2025-10-01"
        assert (d[1] - d[0]).days == 3 and str(d[-1]) <= "2026-09-30"

    def test_urls(self):
        assert file_url("n3125", "Arctic3125", days()[0]) == (
            "https://data.seaice.uni-bremen.de/amsr2/asi_daygrid_swath/n3125/2025/oct/"
            "Arctic3125/asi-AMSR2-n3125-20251001-v5.4.tif"
        )
        assert "/s3125/2026/feb/Antarctic3125/" in file_url(
            "s3125", "Antarctic3125", days()[45]
        )

    def test_files_are_saved_and_gaps_recorded(self, tmp_path):
        def handler(request: httpx.Request) -> httpx.Response:
            if "20251004" in request.url.path and "/n3125/" in request.url.path:
                return httpx.Response(404)
            return httpx.Response(200, content=b"II*\x00rest")

        downloader = EarthSeaIceDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=2)
        root = tmp_path / "surfaces" / "sea-ice"
        assert len(list((root / "south").glob("*.tif"))) == 2
        assert [p.name for p in (root / "north").glob("*.tif")] == [
            "asi-AMSR2-n3125-20251001-v5.4.tif"
        ]
        meta = json.loads((root / "metadata.json").read_text())
        assert meta["missing"] == ["north/2025-10-04"] and meta["complete"] is False
        assert meta["record_count"] == 1

    def test_busy_answers_are_retried(self, tmp_path):
        answers = [
            httpx.Response(429, headers={"retry-after": "0"}),
            httpx.Response(200, content=b"<html>busy</html>"),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            if answers:
                return answers.pop(0)
            return httpx.Response(200, content=b"II*\x00rest")

        downloader = EarthSeaIceDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        downloader.download(limit=1)
        assert answers == []

    def test_a_hemisphere_with_most_days_missing_fails(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404 if "/s3125/" in request.url.path else 200, content=b"II*\x00rest"
            )

        downloader = EarthSeaIceDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        with pytest.raises(earth_sea_ice.DownloadError, match="south has 0"):
            downloader.download(limit=3)

    def test_an_unknown_body_fails(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"garbage")

        downloader = EarthSeaIceDownloader(
            httpx.Client(transport=httpx.MockTransport(handler))
        )
        with pytest.raises(earth_sea_ice.DownloadError, match="not a TIFF"):
            downloader.download(limit=1)
