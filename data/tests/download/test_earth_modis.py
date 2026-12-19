"""Tests for the MODIS downloader of Earth's land beyond Sentinel-2."""

import io
import json
from datetime import date

import httpx
import numpy as np
import tifffile

from space_map_data.download.providers.images import earth_modis
from space_map_data.download.providers.images.earth_modis import (
    EarthModisDownloader,
)


def _cog(value: int) -> bytes:
    buffer = io.BytesIO()
    tifffile.imwrite(
        buffer,
        np.full((2400, 2400), value, dtype=np.int16),
        compression="zlib",
    )
    return buffer.getvalue()


def test_each_quarter_keeps_its_good_day_of_median_brightness(tmp_path, monkeypatch):
    monkeypatch.setattr(earth_modis, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(
        earth_modis, "QUARTERS", {"2026-Q3": (date(2026, 7, 1), date(2026, 8, 2))}
    )
    monkeypatch.setattr(earth_modis, "TILES", (17,))
    # Four 500 m cells on Peary Land, about 83°N 30°W.
    monkeypatch.setattr(
        earth_modis, "GRID", (200_000.0, -760_000.0, 201_000.0, -761_000.0)
    )
    # Four days eight days apart; the last has only failed inversions.
    reflectance = {182: 1000, 190: 3000, 198: 2000, 206: 9000}
    quality = {182: 0, 190: 1, 198: 0, 206: 4}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(earth_modis.SAS_TOKEN):
            return httpx.Response(200, json={"token": "sig=x"})
        if url == earth_modis.STAC_SEARCH:
            features = [
                {
                    "id": f"MCD43A4.A2026{day:03d}.h17v00.061.2026210085506",
                    "assets": {
                        name: {"href": f"https://blob/{day}/{name}.tif"}
                        for band in (1, 3, 4)
                        for name in (
                            f"Nadir_Reflectance_Band{band}",
                            f"BRDF_Albedo_Band_Mandatory_Quality_Band{band}",
                        )
                    },
                }
                for day in reflectance
            ]
            return httpx.Response(200, json={"features": features})
        day = int(request.url.path.split("/")[1])
        if "Quality" in url:
            return httpx.Response(200, content=_cog(quality[day]))
        return httpx.Response(200, content=_cog(reflectance[day]))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    EarthModisDownloader(client).download()

    folder = tmp_path / "surfaces" / "modis-arctic"
    pixels = tifffile.imread(folder / "2026-Q3.tif")
    assert pixels.shape == (3, 2, 2)
    assert (pixels == 2000).all()
    metadata = json.loads((folder / "metadata.json").read_text())
    assert metadata["complete"] and metadata["record_count"] == 1


def test_a_cell_keeps_one_day_whole_and_no_day_leaves_no_data():
    nodata = earth_modis.NODATA
    # Two cells over three days, as red, green and blue.
    days = [
        np.array([[[100, nodata]], [[900, nodata]], [[100, nodata]]], dtype=np.int16),
        np.array([[[500, nodata]], [[500, nodata]], [[500, nodata]]], dtype=np.int16),
        np.array([[[900, nodata]], [[100, nodata]], [[900, nodata]]], dtype=np.int16),
    ]

    np.testing.assert_array_equal(
        earth_modis.composite(days), [[[500, nodata]], [[500, nodata]], [[500, nodata]]]
    )


def test_a_quarter_in_polar_night_is_all_nodata(tmp_path, monkeypatch):
    monkeypatch.setattr(earth_modis, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(
        earth_modis, "QUARTERS", {"2025-Q4": (date(2025, 10, 1), date(2026, 1, 1))}
    )
    monkeypatch.setattr(
        earth_modis, "GRID", (200_000.0, -760_000.0, 201_000.0, -761_000.0)
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith(earth_modis.SAS_TOKEN):
            return httpx.Response(200, json={"token": "sig=x"})
        return httpx.Response(200, json={"features": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    EarthModisDownloader(client).download()

    folder = tmp_path / "surfaces" / "modis-arctic"
    pixels = tifffile.imread(folder / "2025-Q4.tif")
    assert pixels.shape == (3, 2, 2)
    assert (pixels == earth_modis.NODATA).all()
    assert json.loads((folder / "metadata.json").read_text())["complete"]
