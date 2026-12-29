"""The photos and point clouds of the GUGiK for Poland: files of the sheets of a map,
whose places are in its index alone."""

import re
from dataclasses import dataclass

import httpx

from space_map_data.download.downloader import DownloadError

from .grid import Box
from .structures.fetch import fetched

_INDEX = "https://mapy.geoportal.gov.pl/wss/service/PZGIK"
# The name of the clouds as a data set, before their year. The heights are in
# PL-EVRF2007-NH, over the sea.
DATASET = "laser_pl"
# Services of the index, with the first part of the names of their layers.
PHOTOS = "ORTO", "SkorowidzOrtofomapy"
CLOUDS = "DanePomiaroweLidarEVRF2007", "SkorowidzDanychPomiarowychLIDAR"
_DEGREES = "urn:ogc:def:crs:EPSG::4326"
# Far more than a site has.
_MOST = 5000
# The projections by the names that the index has for them.
_CRS = {
    "PL-1992": "EPSG:2180",
    "PL-2000:S5": "EPSG:2176",
    "PL-2000:S6": "EPSG:2177",
    "PL-2000:S7": "EPSG:2178",
    "PL-2000:S8": "EPSG:2179",
}


@dataclass(frozen=True)
class Sheet:
    # That of its file, which has a number of its own.
    name: str
    # Its number in the map, the same in each year and product.
    number: str
    url: str
    crs: str
    # West, south, east and north in degrees.
    bounds: tuple[float, float, float, float]
    # RGB or CIR, and the ground size of the pixels. A cloud has neither.
    colours: str
    metres: float


def sheets(
    client: httpx.Client, product: tuple[str, str], year: int, ground: list[Box]
) -> list[Sheet]:
    """The sheets of ``year`` over the bounds of ``ground``."""
    service, layer = product
    west, south, east, north = zip(*(box.bounds for box in ground), strict=True)
    query = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": f"gugik:{layer}{year}",
        "SRSNAME": _DEGREES,
        "BBOX": f"{min(south)},{min(west)},{max(north)},{max(east)},{_DEGREES}",
        "COUNT": _MOST,
    }
    url = httpx.URL(f"{_INDEX}/{service}/WFS/Skorowidze", params=query)
    answer = fetched(client, str(url)).decode()
    found = re.findall(r"<wfs:member>(.*?)</wfs:member>", answer, re.DOTALL)
    return sorted(map(_sheet, found), key=lambda sheet: sheet.name)


def _sheet(member: str) -> Sheet:
    said = dict(re.findall(r"<gugik:(\w+)>([^<]+)</gugik", member))
    south, west = _corner("lower", member)
    north, east = _corner("upper", member)
    url = said["url_do_pobrania"]
    return Sheet(
        name=url.rpartition("/")[2].rpartition(".")[0],
        number=said["godlo"],
        url=url,
        crs=_CRS[said["uklad_xy"]],
        bounds=(west, south, east, north),
        colours=said.get("kolor", ""),
        metres=float(said.get("piksel", 0)),
    )


def _corner(which: str, member: str) -> tuple[float, float]:
    match = re.search(rf"<gml:{which}Corner>([^ <]+) ([^ <]+)<", member)
    if not match:
        raise DownloadError("a sheet of the GUGiK has no place")
    return float(match[1]), float(match[2])
