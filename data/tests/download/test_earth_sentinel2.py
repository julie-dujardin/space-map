"""Tests for the Sentinel-2 quarterly mosaic downloader."""

import io
import json

import httpx
import numpy as np
import pytest
import tifffile

from space_map_data.download.providers.images import earth_sentinel2
from space_map_data.download.providers.images.earth_sentinel2 import (
    EarthSentinel2Downloader,
    EarthSentinel2ObservationsDownloader,
    RangeFile,
    read_overview,
    write_tile,
)

GEOKEYS = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32722)


class FakeS3:
    """The S3 call the reader makes, over in-memory objects."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.ranges: list[str] = []

    def get_object(self, Bucket, Key, Range):
        self.ranges.append(Range)
        lo, hi = map(int, Range.removeprefix("bytes=").split("-"))
        data = self.objects[Key]
        end = min(hi, len(data) - 1)
        return {
            "Body": io.BytesIO(data[lo : end + 1]),
            "ContentRange": f"bytes {lo}-{end}/{len(data)}",
        }


def _cog(full: np.ndarray, overviews: list[np.ndarray]) -> bytes:
    """A tiled GeoTIFF with reduced-resolution pages after the full one."""
    buf = io.BytesIO()
    geo = [
        (33550, 12, 3, (10.0, 10.0, 0.0), True),
        (33922, 12, 6, (0.0, 0.0, 0.0, 799980.0, 9900040.0, 0.0), True),
        (34735, 3, len(GEOKEYS), GEOKEYS, True),
    ]
    with tifffile.TiffWriter(buf) as tif:
        tif.write(full, tile=(16, 16), compression="zlib", extratags=geo)
        for level in overviews:
            tif.write(level, tile=(16, 16), compression="zlib", subfiletype=1)
    return buf.getvalue()


class TestReadOverview:
    """Only the overview is read, with the source's georeferencing."""

    def test_overview_pixels_and_scale(self):
        full = np.arange(64 * 64, dtype=np.int16).reshape(64, 64)
        half, quarter = full[::2, ::2].copy(), full[::4, ::4].copy()
        s3 = FakeS3({"b.tif": _cog(full, [half, quarter])})
        pixels, tags = read_overview(RangeFile(s3, "b.tif"), 2)
        np.testing.assert_array_equal(pixels, quarter)
        assert tags[33550] == (40.0, 40.0, 0.0)
        assert tags[33922] == (0.0, 0.0, 0.0, 799980.0, 9900040.0, 0.0)
        assert tuple(tags[34735]) == GEOKEYS

    def test_written_tile_keeps_the_georeferencing(self, tmp_path):
        bands = [np.full((32, 32), v, np.int16) for v in (1, 2, -32768)]
        tags = {
            33550: (40.0, 40.0, 0.0),
            33922: (0.0, 0.0, 0.0, 799980.0, 9900040.0, 0.0),
            34735: GEOKEYS,
        }
        write_tile(tmp_path / "t.tif", bands, tags)
        with tifffile.TiffFile(tmp_path / "t.tif") as tif:
            np.testing.assert_array_equal(tif.asarray(), np.stack(bands))
            geo = tif.pages.first.geotiff_tags
            assert geo is not None
            assert list(geo["ModelPixelScale"]) == [40.0, 40.0, 0.0]
            assert geo["ProjectedCSTypeGeoKey"] == 32722
        assert not (tmp_path / ".t.tif").exists()

    def test_one_band_is_written_plain(self, tmp_path):
        counts = np.arange(32 * 32, dtype=np.uint16).reshape(32, 32)
        write_tile(tmp_path / "o.tif", [counts], {34735: GEOKEYS})
        with tifffile.TiffFile(tmp_path / "o.tif") as tif:
            np.testing.assert_array_equal(tif.asarray(), counts)


class TestTiles:
    """The STAC search is paged until no next link is left."""

    @staticmethod
    def _item(name: str) -> dict:
        prefix = f"s3://eodata/Global-Mosaics/x/Sentinel-2_mosaic_2026_Q3_{name}"
        return {
            "id": f"Sentinel-2_mosaic_2026_Q3_{name}",
            "assets": {b: {"href": f"{prefix}/{b}.tif"} for b in ("B02", "B03", "B04")},
        }

    def test_pages_are_followed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_sentinel2, "SOURCES_TEXTURES_DIR", tmp_path)
        bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            bodies.append(body)
            if "token" not in body:
                nxt = {"rel": "next", "body": {**body, "token": "next:1"}}
                return httpx.Response(
                    200, json={"features": [self._item("22MHD_0_0")], "links": [nxt]}
                )
            return httpx.Response(
                200, json={"features": [self._item("22MGD_0_0")], "links": []}
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        tiles = EarthSentinel2Downloader(client).tiles("2026-08-15")
        assert [t.name for t in tiles] == ["22MHD_0_0", "22MGD_0_0"]
        assert tiles[0].keys[0].endswith("22MHD_0_0/B04.tif")
        assert tiles[0].keys[2].endswith("22MHD_0_0/B02.tif")
        assert not tiles[0].keys[0].startswith("s3://")
        assert bodies[0]["datetime"] == "2026-08-15T00:00:00Z"
        assert len(bodies) == 2

    def test_missing_credentials_name_the_variables(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_sentinel2, "SOURCES_TEXTURES_DIR", tmp_path)
        monkeypatch.delenv("CDSE_S3_ACCESS_KEY", raising=False)
        downloader = EarthSentinel2Downloader(httpx.Client())
        with pytest.raises(earth_sentinel2.DownloadError, match="CDSE_S3_ACCESS_KEY"):
            downloader._s3()


class TestObservations:
    """The observation counts come from the same items, read politely."""

    def test_tiles_name_the_observations_band(self, tmp_path, monkeypatch):
        monkeypatch.setattr(earth_sentinel2, "SOURCES_TEXTURES_DIR", tmp_path)
        prefix = "s3://eodata/x/Sentinel-2_mosaic_2026_Q3_22MHD_0_0"
        item = {
            "id": "Sentinel-2_mosaic_2026_Q3_22MHD_0_0",
            "assets": {
                b: {"href": f"{prefix}/{b}.tif"}
                for b in ("B02", "B03", "B04", "observations")
            },
        }

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"features": [item], "links": []})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        downloader = EarthSentinel2ObservationsDownloader(client)
        (tile,) = downloader.tiles("2026-08-15")
        assert tile.keys == ("x/Sentinel-2_mosaic_2026_Q3_22MHD_0_0/observations.tif",)
        assert downloader.out_dir == tmp_path / "surfaces" / "sentinel2-observations"

    def test_the_throttle_holds_the_average_rate(self, monkeypatch):
        clock = [0.0]
        monkeypatch.setattr(earth_sentinel2.time, "monotonic", lambda: clock[0])
        slept = []
        monkeypatch.setattr(earth_sentinel2.time, "sleep", slept.append)
        throttle = earth_sentinel2.Throttle(1000)
        throttle(500)
        throttle(1500)
        assert slept == [0.5, 2.0]
