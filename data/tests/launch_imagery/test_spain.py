import io
import json
from dataclasses import replace

import httpx
import laspy
import numpy as np
import pytest
import rasterio
from PIL import Image
from pyproj import CRS
from rasterio.transform import from_origin

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery import aerial, sites
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import PNOA_NEWEST, ImagerySite
from space_map_data.launch_imagery.squares import CLOUDS, ICGC, REDIAM
from space_map_data.launch_imagery.structures import lidar, outlines
from space_map_data.launch_imagery.structures.config import Flight, Structures
from space_map_data.launch_imagery.structures.credits import (
    photo_attribution,
    structure_credits,
)
from space_map_data.launch_imagery.structures.files import StructureFiles

CALAR_ALTO = Box.over(14, -2.5469, 37.2208, -2.5467, 37.2209)
MONTSEC = Box.over(14, 0.7296, 42.0516, 0.7297, 42.0517)
CANARIES = "PNOA-2023-CANAR"
FLIGHT = Flight(2022, day="2022-07")


class TestHeightModels:
    @pytest.mark.parametrize(
        ("dataset", "ground", "models", "off"),
        [
            # Its two models are not on the same pixels.
            (REDIAM, CALAR_ALTO, ("Mos_MDS_1m_COG", "Mos_MDT_1m_COG"), 0.01),
            (
                ICGC,
                MONTSEC,
                (
                    "model-superficies-lidar-catalunya-1m-2021-2023",
                    "model-elevacions-terreny-lidar-catalunya-1m-2021-2023",
                ),
                0,
            ),
        ],
    )
    def test_they_become_a_cloud(
        self, dataset, ground, models, off, tmp_path, monkeypatch
    ):
        product = CLOUDS[dataset]
        east, north = min(product.squares(ground))
        # The model starts a kilometre to the west and to the north.
        for model, height, past in zip(models, (2190, 2150), (0, off), strict=True):
            heights = np.full((2000, 2000), height, np.float32)
            heights[1000, 1000] += 5
            heights[1000, 1001] = -9999
            west, top = (east - 1) * 1000 + past, (north + 2) * 1000 + past
            with rasterio.open(
                tmp_path / f"{model}.tif",
                "w",
                driver="GTiff",
                width=2000,
                height=2000,
                count=1,
                dtype="float32",
                nodata=-9999,
                crs=product.crs,
                transform=from_origin(west, top, 1, 1),
            ) as file:
                file.write(heights, 1)
        opened = rasterio.open
        monkeypatch.setattr(
            rasterio, "open", lambda url: opened(tmp_path / url.rpartition("/")[2])
        )
        with httpx.Client() as client:
            listed = lidar.listing(client, dataset, [ground], np.array([], object))
            (node,) = (
                name for name in listed["nodes"] if name.startswith(f"{east}_{north}")
            )
            assert node in lidar.nodes_over(listed, ground)
            content = lidar.fetch(client, dataset, listed, node)
        with laspy.open(io.BytesIO(content)) as file:
            assert file.header.parse_crs() == CRS(product.crs)
            cloud = file.read()
        heights, kinds = np.asarray(cloud.z), np.asarray(cloud.classification)
        assert np.bincount(kinds).tolist() == [0, 999_999, 999_999]
        assert np.unique(heights[kinds == 2]).tolist() == [2150, 2155]
        (top,) = np.flatnonzero(heights == 2195)
        assert np.asarray(cloud.x)[top] == east * 1000 + 0.5
        assert np.asarray(cloud.y)[top] == north * 1000 + 999.5


class TestSavedLidar:
    def test_a_name_has_the_corner_to_the_north_west(self):
        roque = Box.over(16, -17.8851, 28.7572, -17.885, 28.7573)
        names = [f"PNOA_2023_CANAR_218-{y}_H28_NPC02.laz" for y in (3184, 3185, 3186)]
        assert CLOUDS[CANARIES].over(names, roque) == [names[1]]

    @pytest.mark.parametrize(
        ("region", "file", "lon", "lat"),
        [
            ("2024-MAD", "PNOA_2024_MAD_393-4476_H30_NPC02.LAZ", -4.25206, 40.42596),
            (
                "2025-CLM-ESTE",
                "PNOA_2025_CLM-ESTE_492-4486_H30_NPC01.LAZ",
                -3.09,
                40.52,
            ),
            ("2024-BAL", "PNOA_2024_BAL_495-4389_H31_NPC03.laz", 2.95052, 39.64253),
        ],
    )
    def test_each_region_has_its_names(self, region, file, lon, lat):
        ground = Box.over(16, lon, lat, lon + 1e-5, lat + 1e-5)
        assert CLOUDS[f"PNOA-{region}"].over([file], ground) == [file]

    def test_it_cannot_be_listed(self):
        with httpx.Client() as client, pytest.raises(DownloadError, match="person"):
            lidar.listing(client, CANARIES, [MONTSEC], np.array([], object))


class TestNewestPhotos:
    PHOTO = sites._pnoa(2025, 0.15, ("Q2",), PNOA_NEWEST)
    TILE = Box.of_tiles(14, 16151, 4803, 16151, 4803)

    @staticmethod
    def _answer(request: httpx.Request) -> httpx.Response:
        """A photo of June 2025, by the index of the mosaic."""
        asked = request.url.params
        if asked["REQUEST"] == "GetFeatureInfo":
            assert asked["LAYERS"] == asked["QUERY_LAYERS"] == "OI.MosaicElement"
            assert asked["BBOX"] == ",".join(map(str, TestNewestPhotos.TILE.bounds))
            return httpx.Response(200, text="    FECHA = '2025-06'\n")
        assert asked["LAYERS"] == "OI.OrthoimageCoverage"
        file = io.BytesIO()
        size = int(asked["WIDTH"]), int(asked["HEIGHT"])
        Image.new("RGBA", size, (90, 80, 70, 255)).save(file, "png")
        return httpx.Response(200, content=file.getvalue())

    def test_shows_a_tile_of_the_year(self):
        with httpx.Client(transport=httpx.MockTransport(self._answer)) as client:
            (colour,) = aerial.reader(self.PHOTO, client, self.TILE)(self.TILE)
        assert colour.shape == (4, *self.TILE.at(16).shape)
        assert (colour == np.array([90, 80, 70, 1])[:, None, None]).all()

    def test_a_tile_of_another_year_is_refused(self):
        photo = replace(self.PHOTO, year=2022)
        with httpx.Client(transport=httpx.MockTransport(self._answer)) as client:
            read = aerial.reader(photo, client, self.TILE)
            with pytest.raises(DownloadError, match="no PNOA-MA of 2022"):
                read(self.TILE)


class TestCredits:
    @pytest.mark.parametrize(
        ("dataset", "node", "line", "lidar_of"),
        [
            (
                REDIAM,
                "540_4119_2025-07-10",
                (
                    "REDIAM, Junta de Andalucía, MDE del PNOA-LiDAR de Andalucía 2020-21, "
                    "2025-07-10. Edited by Space Map."
                ),
                "Junta de Andalucía (CC BY 4.0, 2025-07-10), edited",
            ),
            (
                ICGC,
                "312_4657",
                (
                    "derived from the surface and elevation models of Catalonia 1 m "
                    "(lidar 2021-2023) of the Institut Cartogràfic i Geològic de "
                    "Catalunya (ICGC), used under a CC BY 4.0 license."
                ),
                "ICGC (CC BY 4.0), edited",
            ),
            (
                CANARIES,
                "PNOA_2023_CANAR_218-3185_H28_NPC02.laz",
                "Obra derivada de LiDAR-PNOA-cob3 2022-2025 CC-BY 4.0 scne.es.",
                "IGN (CC BY 4.0), edited",
            ),
        ],
    )
    def test_they_name_the_owner_of_the_heights(
        self, dataset, node, line, lidar_of, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(outlines, "read", lambda _: [])
        structures = Structures(
            lidar=dataset, area=None, mapped=CALAR_ALTO, flights=(FLIGHT,)
        )
        files = StructureFiles(structures, tmp_path)
        files._list(dataset).parent.mkdir()
        files._list(dataset).write_text(json.dumps({"nodes": [node]}))
        photo = sites._pnoa(2022, 0.22, ("Q3",))
        site = ImagerySite("c", "C", ((-2.5468, 37.2209),), photo)
        lines = [work["attribution"] for work in structure_credits(files, site)]
        assert f"Heights and trees: {line}" in lines
        assert f"with lidar of {lidar_of}." in photo_attribution(files, site)
