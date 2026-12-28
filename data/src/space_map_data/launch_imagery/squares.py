"""Photos and point clouds in files of a square kilometre: those of swisstopo and of
the states of Germany. Each state has a host of its own: one more is an entry in
``PHOTOS`` and one in ``CLOUDS``."""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial

import httpx
from rasterio.warp import transform_bounds

from .grid import Box
from .sites import NRW, SWISSIMAGE
from .structures.fetch import fetched

_SWISSTOPO = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo"
_GEOBASIS_NRW = "https://www.opengeodata.nrw.de/produkte/geobasis"


# West, south, east, north.
Bounds = tuple[float, float, float, float]


@dataclass(frozen=True)
class File:
    name: str
    url: str
    # 0 where the name does not say it.
    year: int
    # Kilometres east and north of its corner to the south-west.
    square: tuple[int, int]


@dataclass(frozen=True)
class Product:
    crs: str
    # The name of a file: its `east` and `north`, and its `year` if it has one.
    name: str
    # The links of the files between some degrees, and maybe of others.
    links: Callable[[httpx.Client, Bounds], Iterator[str]]

    def files(self, client: httpx.Client, *ground: Box) -> list[File]:
        """Those on ``ground``, of every year."""
        squares = set().union(*map(self.squares, ground))
        west, south, east, north = zip(*(box.bounds for box in ground), strict=True)
        bounds = min(west), min(south), max(east), max(north)
        found = {}
        for url in self.links(client, bounds):
            if match := re.search(self.name, url):
                square = int(match["east"]), int(match["north"])
                year = int(match.groupdict().get("year", 0))
                if square in squares:
                    found[match[0]] = File(match[0], url, year, square)
        return [found[name] for name in sorted(found)]

    def over(self, names: list[str], box: Box) -> list[str]:
        """Those of the files with some ``names`` that can show ``box``."""
        squares = self.squares(box)
        places = ((name, re.fullmatch(self.name, name)) for name in names)
        return [
            name
            for name, match in places
            if match and (int(match["east"]), int(match["north"])) in squares
        ]

    def squares(self, box: Box) -> set[tuple[int, int]]:
        bounds = transform_bounds(box.crs, self.crs, *box.bounds)
        west, south, east, north = (int(edge // 1000) for edge in bounds)
        return {(x, y) for x in range(west, east + 1) for y in range(south, north + 1)}


def _stac(
    collection: str, ending: str, client: httpx.Client, bounds: Bounds
) -> Iterator[str]:
    """The files of swisstopo with an ``ending``."""
    query = {"bbox": ",".join(map(str, bounds)), "limit": 100}
    url = str(httpx.URL(f"{_SWISSTOPO}.{collection}/items", params=query))
    while url:
        page = json.loads(fetched(client, url))
        for item in page["features"]:
            for asset in item["assets"].values():
                if re.search(ending, asset["href"]):
                    yield asset["href"]
        url = next((k["href"] for k in page["links"] if k["rel"] == "next"), "")


def _index(folder: str, client: httpx.Client, _bounds: Bounds) -> Iterator[str]:
    """The files of a folder of Geobasis NRW, which lists the whole state."""
    listing = json.loads(fetched(client, f"{_GEOBASIS_NRW}/{folder}/index.json"))
    for part in listing["datasets"]:
        for file in part["files"]:
            yield f"{_GEOBASIS_NRW}/{folder}/{file['name']}"


_LV95, _UTM_32 = "EPSG:2056", "EPSG:25832"
_SQUARE = r"(?P<east>\d+)[-_](?P<north>\d+)"
PHOTOS = {
    SWISSIMAGE: Product(
        _LV95,
        rf"swissimage-dop10_(?P<year>\d+)_{_SQUARE}",
        partial(_stac, "swissimage-dop10", r"_0\.1_2056\.tif$"),
    ),
    NRW: Product(
        _UTM_32,
        rf"dop10rgbi_32_{_SQUARE}_1_nw_(?P<year>\d+)",
        partial(_index, "lusat/akt/dop/dop_jp2_f10"),
    ),
}
# The heights are over the sea, as those of the USGS: LN02 and DHHN2016.
CLOUDS = {
    "swisssurface3d": Product(
        _LV95,
        rf"swisssurface3d_(?P<year>\d+)_{_SQUARE}",
        partial(_stac, "swisssurface3d", r"\.(las\.zip|laz)$"),
    ),
    "3dm_nw": Product(
        _UTM_32,
        rf"3dm_32_{_SQUARE}_1_nw",
        partial(_index, "hm/3dm_l_las/3dm_l_las"),
    ),
}
