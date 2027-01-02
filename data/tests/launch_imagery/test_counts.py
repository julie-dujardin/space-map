"""Tests of the photos with the counts of a sensor."""

from pathlib import Path

import httpx
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import counts
from space_map_data.launch_imagery.cap import NorthCap
from space_map_data.launch_imagery.grid import Box, to_srgb
from space_map_data.launch_imagery.sites import _MACS_2020, WORK_LEVEL, _earthview

PASS = _earthview("20221001_220030_SN29_10N", ("Q4",))
VICTORIA = Box.of_tiles(14, 5150, 3775, 5150, 3775)
BRANDAL = NorthCap.around([(11.855, 78.943)], 1, 14)
# In the order of the bands: dark, and bright.
DARK, BRIGHT = np.array([300, 400, 500, 200]), np.array([4300, 4400, 4500, 4200])


def _tiff(values: np.ndarray, crs: str, west: float, north: float, metres: float):
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=values.shape[2],
            height=values.shape[1],
            count=4,
            dtype="uint16",
            crs=crs,
            transform=from_origin(west, north, metres, metres),
            compress="lzw",
        ) as file:
            file.write(values.astype(np.uint16))
        return memory.read()


def _halves(height: int, width: int) -> np.ndarray:
    """Dark above, and bright below."""
    out = np.empty((4, height, width))
    out[:, : height // 2] = DARK[:, None, None]
    out[:, height // 2 :] = BRIGHT[:, None, None]
    return out


def test_a_pass_is_put_together_from_its_squares(tmp_path, monkeypatch):
    seen = []

    def off(given, _seasons, _wide, box):
        seen.append(given(box))
        return -30, 0

    monkeypatch.setattr(counts, "off", off)
    asked = []
    west = transform_bounds(VICTORIA.crs, "EPSG:32610", *VICTORIA.bounds)[0]

    def host(request: httpx.Request) -> httpx.Response:
        folder, name = request.url.path.rsplit("/", 1)
        corner = folder.split("region=")[1].partition("/")[0]
        assert folder.endswith(f"zone=10N/region={corner}/date=2022-10-01")
        assert name == f"20221001_220030_SN29_10N_{corner}_TOA.tif"
        x, y = map(int, corner.split("_"))
        # That of the dome.
        assert (x - 468876) % 384 == (y - 5374477) % 384 == 0
        asked.append((x, y))
        if x < west + 300:
            return httpx.Response(404)
        content = _tiff(_halves(384, 384), "EPSG:32610", x, y, 1)
        return httpx.Response(200, content=content)

    client = httpx.Client(transport=httpx.MockTransport(host))
    read = counts.reader(PASS, client, tmp_path, VICTORIA, [], VICTORIA, force=False)
    colour, infrared = read(VICTORIA)
    assert colour.shape == (4, *VICTORIA.at(16).shape)
    assert infrared.shape == (2, *VICTORIA.at(15).shape)
    # It is there where the pass has data, and the pass goes west.
    ends = [int((on[-1] > 0).argmax()) for on in (seen[0], colour[3])]
    metres = ends[0] * VICTORIA.at(WORK_LEVEL).metres - ends[1] * VICTORIA.at(16).metres
    assert metres * VICTORIA.shrink == pytest.approx(30, abs=3)
    # The pass ends in the west.
    assert not colour[3, :, :50].any()
    there = colour[3] > 0
    assert there[:, -500:].all()
    assert not colour[:3, ~there].any()
    dark, bright = (np.quantile(band[there], (0.05, 0.95)) for band in colour[:2])
    white = BRIGHT[:3].max()
    for (low, high), at in zip((dark, bright), (0, 1), strict=True):
        black = 0.9 * DARK[at]
        light = (np.array([DARK[at], BRIGHT[at]]) - black) / (white - black)
        assert [low, high] == pytest.approx(to_srgb(light), abs=2)
    # What is kept is enough for another time.
    count = len(asked)
    counts.reader(PASS, client, tmp_path, VICTORIA, [], VICTORIA, force=False)
    assert len(asked) == count


def test_a_pass_that_is_elsewhere_is_an_error(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(404)))
    with pytest.raises(DownloadError):
        counts.reader(PASS, client, tmp_path, VICTORIA, [], VICTORIA, force=False)
    assert not (tmp_path / "counts.tif").exists()


def test_only_the_rows_of_the_site_are_read(tmp_path, monkeypatch):
    """A file in strips of a row, at 9 m in place of 0.1, with noise that does not
    pack."""
    crs = "EPSG:32633"
    west, south, east, north = transform_bounds(BRANDAL.crs, crs, *BRANDAL.bounds)
    height, width = int((north - south) / 9) + 900, int((east - west) / 9) + 100
    values = np.random.default_rng(1).integers(300, 4000, (4, height, width))
    # No data in the east, over the last third of the site.
    values[:, :, -50 - (width - 100) // 3 :] = 0
    content = _tiff(values, crs, west - 450, north + 4050, 9)
    sent = []

    def host(request: httpx.Request) -> httpx.Response:
        first, last = request.headers["Range"].removeprefix("bytes=").split("-")
        part = content[int(first) : int(last) + 1]
        sent.append(len(part))
        size = {"Content-Range": f"bytes {first}-{last}/{len(content)}"}
        return httpx.Response(206, content=part, headers=size)

    monkeypatch.setattr(counts, "_PART", 1 << 12)
    client = httpx.Client(transport=httpx.MockTransport(host))
    read = counts.reader(
        _MACS_2020, client, tmp_path, BRANDAL, [], BRANDAL, force=False
    )
    assert sum(sent) < 0.75 * len(content)
    with counts.rasterio.open(Path(tmp_path, "counts.tif")) as kept:
        assert kept.res == pytest.approx((27, 27))
        merged = kept.read(1)
    assert merged[merged > 0].std() < values[values > 0].std() / 2
    colour, _ = read(BRANDAL)
    assert 0.4 < (colour[3] > 0).mean() < 0.9
