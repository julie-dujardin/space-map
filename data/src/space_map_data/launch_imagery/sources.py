"""The downloads of a site, on the grid of the pyramid.

On disk, under ``sources/textures/launch-sites/<site>/``::

    sentinel2-<tiles>/<quarter>-<bands>.npy
        int16 reflectance * 10 000 on those tiles of level 11, with the name
        of the cap before them where they are on one
    <collection>-<year>/
        the files of a photo that a person saves
    <scene>/BAND<number>.tif, item.json
        the ground of the site in the bands of a scene of `wpm`, and what INPE says
    <collection>/counts.tif
        the ground of the site as `counts` keeps it
    <collection>-<year>-<level>/colour/<column>_<row>.tif
        one tile of level 14 of the photo at its finest level: red, green,
        blue, and 0 where the photo has no data
    <collection>-<year>-<level>/infrared/<column>_<row>.tif
        the same block in green and near infrared, at level 15 at the finest,
        for a photo that has it

A site with structures has the photo of other years too, only at its buildings,
and the files of ``structures.files``. The newest of them is on all blocks for a
photo without near infrared.

Sentinel-2 comes from the quarterly mosaics that the pyramid is made from, at
their full 10 m. The photos come from the hosts that ``aerial`` reads.
"""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

import cv2
import httpx
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.session import AWSSession

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.images.earth_sentinel2 import (
    COLLECTION,
    NODATA,
    QUARTERS,
    S3_ENDPOINT,
    STAC_SEARCH,
)
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from . import aerial, counts, wpm
from .grid import Box
from .ground import find_sea, has_high_sun, is_water
from .sites import (
    BLOCK_LEVEL,
    EARTHVIEW,
    MACS,
    WPM,
    ImagerySite,
    Photo,
    PhotoBlocks,
    Plan,
)
from .squares import check_grid
from .structures.files import StructureFiles

log = logging.getLogger(__name__)

COLOUR, INFRARED = ("B04", "B03", "B02"), ("B08",)


def write_block(path: Path, bands: np.ndarray, box: Box) -> None:
    """One file of a block, its bands first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    count, height, width = bands.shape
    with rasterio.open(
        partial,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=count,
        dtype="uint8",
        crs=box.crs,
        transform=box.transform,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="deflate",
        predictor=2,
        photometric="MINISBLACK",
    ) as file:
        file.write(bands)
    partial.rename(path)


@dataclass(frozen=True)
class Sources:
    site: ImagerySite
    # A folder of blocks that are read in place of those of the photo.
    upright: Path | None = None

    @cached_property
    def plan(self) -> Plan:
        return Plan(self.site)

    @property
    def wide(self) -> Box:
        return self.plan.wide

    @cached_property
    def sea(self) -> np.ndarray:
        # Shadows of a low sun can pass for water, and the mud off a coast for
        # land in some quarters.
        often = np.zeros(self.wide.shape, np.uint8)
        for quarter in QUARTERS:
            if has_high_sun(quarter, self.wide):
                often += is_water(
                    self.sentinel(quarter), self.sentinel(quarter, INFRARED)
                )
        return find_sea(often >= 2, self.wide)

    @cached_property
    def blocks(self) -> PhotoBlocks:
        """The blocks of the photo. The sea that bounds them is read from
        Sentinel-2."""
        may, _ = self.plan.footprint(self.sea)
        return self.plan.blocks(may)

    @property
    def complete(self) -> bool:
        if self._missing_sentinel():
            return False
        if self.site.photo and self._missing_blocks(self.blocks.all):
            return False
        if not self.site.structures:
            return True
        if not self.structures.complete(self.surveyed):
            return False
        return not any(
            photo._missing_blocks(self._blocks_of(photo))
            for photo in self._other_photos
        )

    def download(self, client: httpx.Client, *, force: bool) -> None:
        """Fetch what is missing, or everything."""
        self.check_grid()
        self._download_sentinel(
            client,
            # Those of a host come with it.
            self._mosaics if force and not self.site.host else self._missing_sentinel(),
        )
        if self.site.photo:
            self._download_photo(client, self.blocks.all, force=force)
        if self.site.structures:
            self.structures.download(client, self.surveyed, force=force)
            for photo in self._other_photos:
                photo._download_photo(client, self._blocks_of(photo), force=force)

    def check_grid(self) -> None:
        photo, structures = self.site.photo, self.site.structures
        clouds = (structures.lidar, structures.older_lidar) if structures else ()
        check_grid([photo.collection if photo else None, *clouds])

    @property
    def _mosaics(self) -> list[tuple[str, tuple[str, ...]]]:
        return [
            (quarter, bands) for quarter in QUARTERS for bands in (COLOUR, INFRARED)
        ]

    @property
    def _folder(self) -> Path:
        return SOURCES_TEXTURES_DIR / "launch-sites" / self.site.slug

    @property
    def photo(self) -> Photo:
        assert self.site.photo is not None
        return self.site.photo

    @cached_property
    def structures(self) -> StructureFiles:
        assert self.site.structures is not None
        return StructureFiles(self.site.structures, self._folder)

    @cached_property
    def surveyed(self) -> list[tuple[int, int]]:
        """The blocks with lidar."""
        area = self.structures.structures.area
        if area is None:
            return self.blocks.all
        # The boxes can share some.
        return list(
            dict.fromkeys(
                (x, y)
                for x0, y0, x1, y1 in (box.tiles() for box in area)
                for y in range(y0, y1 + 1)
                for x in range(x0, x1 + 1)
            )
        )

    @property
    def built(self) -> list[tuple[int, int]]:
        """Those of ``surveyed`` with buildings, or near some."""
        return self.structures.built(self.surveyed)

    @property
    def _other_photos(self) -> list[Sources]:
        """The photos of the other years."""
        flights = self.structures.structures.flights
        return [self.flight(f.year) for f in flights if f.year != self.photo.year]

    def _blocks_of(self, photo: Sources) -> list[tuple[int, int]]:
        """Those that the ``photo`` of another year has."""
        return self.blocks.all if photo == self.shore else self.built

    def flight(self, year: int) -> Sources:
        """The photo as it was taken in a year. That of another year is only on
        ``built``, but the one that `read_infrared` takes is on all blocks."""
        photo = self.photo
        if year != photo.year:
            photo = replace(self.site.others or photo, year=year)
        return Sources(replace(self.site, photo=photo))

    @property
    def shore(self) -> Sources:
        """The photo that says where the edge of the water is: the newest with
        near infrared, if there is one."""
        others = self.site.others
        if self.photo.has_infrared or not (others and others.has_infrared):
            return self
        return self.flight(others.year)

    def _block_path(self, kind: str, column: int, row: int) -> Path:
        photo = self.photo
        mark = wpm.MARK if photo.collection.startswith(WPM) else ""
        name = f"{photo.collection}-{photo.year}-{photo.level}{mark}"
        return self._folder / name / kind / f"{column}_{row}.tif"

    @property
    def photo_levels(self) -> dict[str, int]:
        """The level of each kind of file of a block, the last written last."""
        levels = {"colour": self.photo.level}
        if self.photo.has_infrared:
            levels["infrared"] = self.photo.edge_level
        return levels

    def sentinel(self, quarter: str, bands: tuple[str, ...] = COLOUR) -> np.ndarray:
        names = list(QUARTERS)
        at = names.index(quarter)
        while names[at][-2:] in self.site.cloudy:
            at -= 1
        return np.load(self._sentinel_path(names[at], bands), mmap_mode="r")

    def _sentinel_path(self, quarter: str, bands: tuple[str, ...]) -> Path:
        folder = self._folder.with_name(self.site.host or self.site.slug)
        chart = f"{self.wide.chart}-" if self.wide.chart else ""
        tiles = chart + "-".join(map(str, self.wide.tiles()))
        name = f"{quarter}-{'-'.join(bands)}.npy"
        return folder / f"sentinel2-{tiles}" / name

    def signature(self) -> list:
        """What tells the files of the site from any other download of them."""
        files = [self._sentinel_path(*mosaic) for mosaic in self._mosaics]
        if self.site.photo:
            files += self._photo_files()
        if self.site.structures:
            for photo in self._other_photos:
                files += photo._photo_files()
            files += self.structures.all()
        return [
            [
                str(path.relative_to(self._folder, walk_up=True)),
                stat.st_size,
                stat.st_mtime_ns,
            ]
            for path in files
            if path.exists()
            for stat in (path.stat(),)
        ]

    def _missing_sentinel(self) -> list[tuple[str, tuple[str, ...]]]:
        return [
            mosaic
            for mosaic in self._mosaics
            if not self._sentinel_path(*mosaic).exists()
        ]

    def _photo_files(self) -> list[Path]:
        return [
            path
            for kind in self.photo_levels
            for path in sorted(self._block_path(kind, 0, 0).parent.glob("*.tif"))
        ]

    def _missing_blocks(self, blocks: list[tuple[int, int]]) -> list[tuple[int, int]]:
        last = list(self.photo_levels)[-1]
        return [
            block for block in blocks if not self._block_path(last, *block).exists()
        ]

    def _shown_path(self, kind: str, column: int, row: int) -> Path:
        path = self._block_path(kind, column, row)
        own = self.upright / kind / path.name if self.upright else path
        return own if own.exists() else path

    def block(self, column: int, row: int) -> np.ndarray:
        """One block of the photo, its bands last."""
        with rasterio.open(self._shown_path("colour", column, row)) as file:
            return file.read().transpose(1, 2, 0)

    def read_photo(self, box: Box) -> tuple[np.ndarray, np.ndarray]:
        """The colours of the photo on ``box``, and where it has data."""
        bands = self._read("colour", box, (1, 2, 3, 4), self.photo.level)
        return bands[..., :3], bands[..., 3] > 0

    def read_infrared(self, box: Box) -> tuple[np.ndarray, np.ndarray]:
        """The near infrared on ``box``, and where it has data. A photo without
        takes that of another year, or else red over blue: it too is less over
        water than beside it."""
        if self.shore != self:
            return self.shore.read_infrared(box)
        if not self.photo.has_infrared:
            colours, seen = self.read_photo(box)
            red, _, blue = np.moveaxis(colours.astype(np.float32), -1, 0)
            return red - blue, seen
        infrared = self._read("infrared", box, (2,), self.photo.edge_level)
        items = self._read("colour", box, (4,), self.photo.level)
        return infrared[..., 0].astype(np.float32), items[..., 0] > 0

    def read_moved_infrared(
        self, box: Box, east: int, south: int
    ) -> tuple[np.ndarray, np.ndarray]:
        """``read_infrared`` of the photo moved by its own pixels."""
        scale, pad = 1 << (self.photo.level - box.level), 8
        values, seen = self.read_infrared(box.grown(pad))
        shift = east / scale, south / scale
        values = moved(values, *shift, cv2.INTER_LINEAR)
        has = moved(seen.astype(np.uint8), *shift, cv2.INTER_NEAREST)
        inner = slice(pad, -pad)
        return values[inner, inner], has[inner, inner] > 0

    def _read(
        self, kind: str, box: Box, bands: tuple[int, ...], level: int
    ) -> np.ndarray:
        """``bands`` of the files of ``level`` on ``box``, which can be
        coarser."""
        height, width = box.shape
        out = np.zeros((height, width, len(bands)), np.uint8)
        side = box.of_tiles(BLOCK_LEVEL, 0, 0, 0, 0).at(box.level).x1
        step = 1 << (level - box.level)
        for row in range(box.y0 // side, (box.y1 - 1) // side + 1):
            for column in range(box.x0 // side, (box.x1 - 1) // side + 1):
                path = self._shown_path(kind, column, row)
                if not path.exists():
                    continue
                block = box.of_tiles(BLOCK_LEVEL, column, row, column, row).at(
                    box.level
                )
                part = block.overlap(box)
                window = tuple(
                    (span.start * step, span.stop * step) for span in part.within(block)
                )
                with rasterio.open(path) as file:
                    values = file.read(
                        bands, window=window, out_shape=(len(bands), *part.shape)
                    )
                out[part.within(box)] = values.transpose(1, 2, 0)
        return out

    def _download_sentinel(
        self, client: httpx.Client, todo: list[tuple[str, tuple[str, ...]]]
    ) -> None:
        box = self.wide
        if not todo:
            return
        key, secret = (
            os.environ.get(name)
            for name in ("CDSE_S3_ACCESS_KEY", "CDSE_S3_SECRET_KEY")
        )
        if not key or not secret:
            raise DownloadError("CDSE_S3_ACCESS_KEY/CDSE_S3_SECRET_KEY not set")
        session = AWSSession(
            aws_access_key_id=key,
            aws_secret_access_key=secret,
            region_name="default",
            endpoint_url=S3_ENDPOINT.removeprefix("https://"),
        )
        agent = client.headers["User-Agent"]
        for quarter, bands in todo:
            path = self._sentinel_path(quarter, bands)
            response = client.post(
                STAC_SEARCH,
                json={
                    "collections": [COLLECTION],
                    "datetime": f"{QUARTERS[quarter]}T00:00:00Z",
                    "bbox": box.edges,
                    "limit": 100,
                },
                timeout=120,
            )
            response.raise_for_status()
            items = response.json()["features"]
            out = np.full((*box.shape, len(bands)), NODATA, np.int16)
            with rasterio.Env(
                session,
                AWS_VIRTUAL_HOSTING=False,
                GDAL_HTTP_USERAGENT=agent,
                **aerial.GDAL,
            ):
                for item in items:
                    for index, band in enumerate(bands):
                        link = item["assets"][band]["href"]
                        with (
                            rasterio.open(link) as source,
                            aerial.warped(source, box, Resampling.cubic, False) as view,
                        ):
                            # Its `dataset_mask` would fetch all of it again.
                            values = view.read(1)
                        missing = out[..., index] == NODATA
                        out[missing, index] = values[missing]
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".partial.npy")
            np.save(partial, out)
            partial.rename(path)
            log.info(
                "%s %s %s: %d items, %.1f%% without data",
                self.site.slug,
                quarter,
                "+".join(bands),
                len(items),
                100 * float((out[..., 0] == NODATA).mean()),
            )

    def _download_photo(
        self, client: httpx.Client, blocks: list[tuple[int, int]], *, force: bool
    ) -> None:
        todo = blocks if force else self._missing_blocks(blocks)
        log.info(
            "%s %d: %d of %d blocks to fetch",
            self.site.slug,
            self.photo.year,
            len(todo),
            len(blocks),
        )
        if not todo:
            return
        # Of all blocks: the missing ones alone can lack a sheet of the year.
        columns, rows = zip(*blocks, strict=True)
        ground = self.wide.of_tiles(
            BLOCK_LEVEL, min(columns), min(rows), max(columns), max(rows)
        )
        photo = self.photo
        if photo.saved:
            read = aerial.saved(
                photo, self._folder / f"{photo.collection}-{photo.year}"
            )
        elif photo.collection.startswith(WPM):
            folder = self._folder / photo.collection
            seasons = [self.sentinel(quarter) for quarter in QUARTERS]
            read = wpm.reader(
                photo, client, folder, blocks, seasons, self.wide, force=force
            )
        elif photo.collection.startswith((EARTHVIEW, MACS)):
            folder = self._folder / photo.collection
            seasons = [self.sentinel(quarter) for quarter in QUARTERS]
            read = counts.reader(
                photo, client, folder, ground, seasons, self.wide, force=force
            )
        else:
            read = aerial.reader(photo, client, ground)

        def fetch(block: tuple[int, int]) -> bool:
            tile = ground.of_tiles(BLOCK_LEVEL, *block, *block)
            kinds, found = self.photo_levels.items(), read(tile)
            for (kind, level), bands in zip(kinds, found, strict=True):
                write_block(self._block_path(kind, *block), bands, tile.at(level))
            return bool(found[0][3].any())

        with ThreadPoolExecutor(aerial.WORKERS) as pool:
            shown = list(pool.map(fetch, todo))
        if len(todo) == len(blocks) and not any(shown):
            # A web map answers for a year that it lacks too.
            for block in todo:
                for kind in self.photo_levels:
                    self._block_path(kind, *block).unlink()
            raise DownloadError(
                f"{photo.collection} of {photo.year} has nothing at {self.site.slug}"
            )


def moved(image: np.ndarray, east: float, south: float, how: int) -> np.ndarray:
    """``image`` moved by pixels."""
    matrix = np.array([[1, 0, east], [0, 1, south]], np.float32)
    return cv2.warpAffine(image, matrix, image.shape[1::-1], flags=how)
