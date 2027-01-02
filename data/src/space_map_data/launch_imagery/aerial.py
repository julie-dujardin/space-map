"""The aerial photos, from the hosts that have them to the pyramid's grid.

- NAIP is in the Planetary Computer, which signs its links with a token.
- LINZ has a file for each sheet of New Zealand in a public bucket.
- The GSI has the tiles of a web map, and no near infrared.
- The NGS photographs the coasts of the United States before the storms, without
  near infrared: a public bucket has a file for each 45 seconds of arc.
- NOAA has NAIP for Hawaii. The Planetary Computer lacks Maui, and has an older
  mosaic of Maunakea, half of it under snow.
- The IGN of Spain has a WMS with a layer for each year, without near infrared, and
  one with the newest photos.
- The IGN of France has one too, with a second layer for the near infrared, and so
  have PDOK for the Netherlands, Wallonia, and Flanders, whose photo has Brussels.
- swisstopo has files of a square kilometre, with near infrared from 2026 on.
- Geobasis NRW, the LDBV of Bavaria and the LGB of Brandenburg have them for their
  states of Germany. That of Bavaria has no near infrared.
- The LGV of Hamburg has them in archives of a district, with near infrared, and the
  HVBG of Hesse in archives of a town, without it.
- The LGLN of Lower Saxony has files of 2 km, with near infrared.
- Thuringia has files of a square kilometre, with near infrared, that a person saves.
- The BEV of Austria has a file for a whole flight, with its near infrared in
  another, which is not read.
- Ontario has an image service with the photos of many projects, with near infrared.
- The Northwest Territories have one that sends its files, without.
- Quebec has a WMS with those that Géomont made of the Estrie, without.
- The Australian Capital Territory has tiles on the grid of its zone, without near
  infrared. New South Wales and Tasmania have those of a web map, without it too.
- Geoscience Australia has files of a square kilometre around Hobart, without it.
- Portugal has a WMS for each year, with the near infrared in a layer of its own.
- Tuscany has files of 3 km in zip archives, with near infrared.
- Estonia has files of 5 km in zip archives, and others with the near infrared.
- Latvia has files of 2.5 km, and others with the near infrared.
- Finland has files of 6 km on a mirror of its universities, and the near infrared
  apart, which is not read.
- Poland has a file for each sheet of a map, and others with the near infrared.
- England has files of 1 and 2 km in ECW, that a person saves as TIFF.
- Czechia has files of 2 km in zip archives, without near infrared.
- Sweden has files of 2.5 km, or of 5 km where few people live, with near infrared,
  behind a login.
- AGEA has tiles for each year of Italy, without near infrared, and Basilicata a WMS
  with its finer photo.
- The IGN of Argentina has a WMS with a layer for each town, without near infrared.
- Croatia has a WMS for each flight of the country, of two years, without it.
- Denmark has files of a square kilometre, with near infrared, that need a key.
"""

import io
import json
import math
import re
import shutil
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from functools import cache, cached_property, lru_cache, partial
from pathlib import Path
from typing import IO

import cv2
import httpx
import numpy as np
import rasterio
import shapely
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.io import MemoryFile

# Compiled, so ty cannot see it.
from rasterio.shutil import copy  # ty: ignore[unresolved-import]
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import from_bounds

from space_map_data.download.downloader import DownloadError, transient_wait
from space_map_data.utils.paths import CACHE_DIR

from . import sheets
from .grid import Box, shrunk
from .sites import (
    ACT,
    AGEA,
    BASILICATA,
    BD_ORTHO,
    BEV,
    DGT,
    DGU,
    ESTRIE,
    GNWT,
    GSI,
    GUGIK,
    IGN_ARGENTINA,
    IGN_CORDOBA,
    LINZ,
    NAIP_HAWAII,
    NGS,
    NSW,
    OMZ,
    ONTARIO,
    ORTHO_HR,
    PNOA,
    PNOA_NEWEST,
    PRINTEMPS,
    TASMANIA,
    TUSCANY,
    Photo,
)
from .squares import PHOTOS
from .structures.fetch import fetched, needs_login, remote, unzipped

# The photo hosts get two connections at most.
WORKERS = 2
GDAL = {
    # In MB. The default is a twentieth of the memory.
    "GDAL_CACHEMAX": 512,
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    # A read asks for all its parts at once otherwise, and Copernicus then
    # refuses them.
    "GDAL_HTTP_MAX_TOTAL_CONNECTIONS": 2,
    "GDAL_HTTP_MULTIPLEX": "NO",
    "GDAL_HTTP_VERSION": "1.1",
    "GDAL_HTTP_MAX_RETRY": 5,
    "GDAL_HTTP_RETRY_DELAY": 5,
}

_PLANETARY = "https://planetarycomputer.microsoft.com/api"
# Seconds a token is used for: it is good for longer.
_TOKEN_AGE = 1200

_LINZ = "https://nz-imagery.s3.ap-southeast-2.amazonaws.com"
# The sheets of New Zealand: width and height in metres of one at 1:50 000,
# which the finer ones divide, and the corner that they are counted from, west
# and north. Their rows have two letters, and I and O are not used.
_NZ_GRID = "EPSG:2193"
_NZ_SCALE, _NZ_WIDTH, _NZ_HEIGHT = 50_000, 24_000, 36_000
_NZ_WEST, _NZ_NORTH = 988_000, 6_810_000
_NZ_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"

_NGS = "https://noaa-eri-pds.s3.amazonaws.com"
# Files along a degree.
_NGS_SIDE = 80

_NOAA = "https://coastalimagery.blob.core.windows.net/digitalcoast"

_BEV = "https://data.bev.gv.at/download/DOP"

_GSI = "https://cyberjapandata.gsi.go.jp/xyz"
_GSI_ZOOM = 18
# Seconds between two tiles, and before a tile is asked for again.
_GSI_PACE, _GSI_RETRY = 0.6, 10
# Pixels along a tile of the web map.
_WEB_SIDE = 256
# The ACT's last level but one, 0.15 m: the photo is kept at 0.24 m from west to east.
_ACT = f"https://tiles.arcgis.com/tiles/E5n4f1VY84i0xSjy/arcgis/rest/services/{ACT}"
_ACT_LEVEL, _ACT_METRES, _ACT_SIDE = 12, 611.4962262813797 / 2**12, 512
_ACT_WEST, _ACT_NORTH = 657_000, 6_113_000
# It shows the newest photo and does not say its year: that of a site is read by hand.
_NSW = "https://maps.six.nsw.gov.au/arcgis/rest/services/public/NSW_Imagery"
_TASMANIA = "https://services.thelist.tas.gov.au/arcgis/rest/services/Basemaps"
# Seconds between two tiles of theirs.
_STATES_PACE = 0.1
_AGEA = (
    "https://geoportale.agea.gov.it/image/rest/services/AgEA/Ortofoto_AgEA_{0}/"
    "ImageServer/WMTS/tile/1.0.0/AgEA_Ortofoto_AgEA_{0}/default/GoogleMapsCompatible"
)
_AGEA_ZOOM, _AGEA_PACE = 18, 0.1
# Pixels of tiles that are kept for the next block.
_KEPT_PIXELS = 1 << 25
_ATTEMPTS = 5
_MERCATOR = "EPSG:3857"
# Half the width of the web map, in its metres.
_MERCATOR_EDGE = math.pi * 6_378_137

# Seconds before a picture of a WMS is asked for again.
_WMS_RETRY = 5
# The level that says whether a year has some ground: its blocks have 64 pixels. That of
# Basilicata is empty at coarser ones.
_WMS_LEVEL = 10
# Pixels along a window: that of Spain fails at a whole block.
_WMS_SIDE = 1024
# How a PNG and a JPEG start.
_PICTURES = b"\x89PNG", b"\xff\xd8"

_PNOA_NEWEST = "https://www.ign.es/wms-inspire/pnoa-ma"
_PDOK = "https://service.pdok.nl/hwh/luchtfoto"
_SPW = "https://geoservices.wallonie.be/arcgis/services/IMAGERIE/ORTHO_{}_PRINTEMPS"
_FLANDERS = "https://geo.api.vlaanderen.be/OMZ/wms"
_PORTUGAL = "https://geo.dgterritorio.gov.pt/wms/ortos{}"
_BASILICATA = (
    "https://rsdi.regione.basilicata.it/rbgeoserver2016/maps_orto2013/"
    "OI.OrthoimageCoverage/wms"
)
_ARGENTINA = "https://imagenes.ign.gob.ar/geoserver/ows"
_CROATIA = "https://geoportal.dgu.hr/services/inspire/orthophoto_2019_{}/wms"
# The WMS and the layer of the colours of a year, and those of its near infrared.
_WMS = {
    PNOA: (("https://www.ign.es/wms/pnoa-historico", "PNOA{}"),),
    PNOA_NEWEST: ((_PNOA_NEWEST, "OI.OrthoimageCoverage"),),
    ESTRIE: (
        (
            "https://servicesmatriciels.mern.gouv.qc.ca/erdas-iws/ogc/wms/Imagerie",
            "Orthomosaique_{0}_{0}_Partenariat_Estrie_20cm_RVB",
        ),
    ),
    ORTHO_HR: (
        (f"{_PDOK}rgb/wms/v1_0", "{}_orthoHR"),
        (f"{_PDOK}cir/wms/v1_0", "{}_orthoHRIR"),
    ),
    PRINTEMPS: (
        (f"{_SPW}/MapServer/WMSServer", "0"),
        (f"{_SPW}_IR/MapServer/WMSServer", "0"),
    ),
    OMZ: ((_FLANDERS, "OMZRGB{1}VL"), (_FLANDERS, "OMZNIR{1}VL")),
    DGT: ((_PORTUGAL, "Ortos{}-RGB"), (_PORTUGAL, "Ortos{}-IRG")),
    BASILICATA: ((_BASILICATA, "OI.OrthoimageCoverage"),),
    DGU: ((_CROATIA, "OI.OrthoimageCoverage"),),
    IGN_ARGENTINA: ((_ARGENTINA, "ortomosaicos_fotogrametria:malargue_{}"),),
    IGN_CORDOBA: ((_ARGENTINA, "ortomosaicos_fotogrametria:gran_cordoba_{}"),),
}
# Those that are read as JPEG, as that of the Netherlands has no PNG. They are white
# where they have no photo.
_OPAQUE = ORTHO_HR, PRINTEMPS, OMZ
# Those whose PNG is black, and opaque, where they have no photo.
_BLACK = (BASILICATA,)
# Those whose host now and then leaves out a part of a picture.
_PATCHY = (IGN_CORDOBA,)
_TUSCANY = "https://www502.regione.toscana.it/wmsraster/com.rt.wms.RTmap/wms"
_GEOPF = "https://data.geopf.fr"
_ORTHO = "ORTHOIMAGERY.ORTHOPHOTOS"
# Pixels of one colour that are no roof and no shadow, but ground without a photo, and
# the least value of white: a JPEG blurs its edge.
_FLAT, _LEAST_WHITE = 25, 250

_ONTARIO = (
    "https://ws.geoservices.lrc.gov.on.ca/arcgis5/rest/services/AerialImagery/"
    "GEO_Imagery_Data_Service_{}/ImageServer"
)
# Seconds that it can take for a block.
_ONTARIO_WAIT = 180
_TIFF = b"II*\0"
_GNWT = (
    "https://www.image.geomatics.gov.nt.ca/arcgis/rest/services/Mosaics/"
    "NWTCG_AirPhoto_External_Referenced/ImageServer"
)

# Bytes of a file that are read at once where GDAL does not ask the host itself.
_PART = 1 << 20
# Files that are kept for the next blocks: two rows of a site.
_KEPT = 20

# A link to a file, or the file.
Source = str | io.BytesIO | Path
# The files of a photo on a tile, or pairs of one in colour and one with the near
# infrared, the red and the green.
Files = Callable[[Box], Iterator[Source | tuple[Source, Source]]]
# The red, green and blue of a block with the number of the file that each pixel
# is from, 0 for none; then its green and near infrared if the photo has them.
Block = list[np.ndarray]


def warped(
    source: rasterio.DatasetReader, box: Box, resampling: Resampling, alpha: bool
) -> WarpedVRT:
    height, width = box.shape
    return WarpedVRT(
        source,
        crs=box.crs,
        transform=box.transform,
        width=width,
        height=height,
        resampling=resampling,
        add_alpha=alpha,
    )


def reader(photo: Photo, client: httpx.Client, ground: Box) -> Callable[[Box], Block]:
    """What fetches a block of ``photo``, which is a tile on ``ground``."""
    if photo.collection in (GSI, ACT, NSW, TASMANIA, AGEA):
        return _Tiles(photo, client)
    if photo.collection == PNOA_NEWEST:
        return _newest(photo, client, ground)
    if photo.collection in _WMS:
        return _windows(photo, client, ground)
    if photo.collection == BD_ORTHO:
        return _orthos(photo, client, ground)
    if photo.collection in ONTARIO:
        return _exports(photo, client, ground)
    known = {
        NGS: _squares,
        TUSCANY: _elements,
        GUGIK: _pairs,
        GNWT: _rasters,
        NAIP_HAWAII: _quarters,
        **dict.fromkeys(LINZ, _sheets),
        **dict.fromkeys(PHOTOS, _kilometres),
        **dict.fromkeys(BEV, _flight),
    }
    files = known.get(photo.collection, _items)
    return partial(
        _from_files, photo, client.headers["User-Agent"], files(photo, client, ground)
    )


def saved(photo: Photo, folder: Path) -> Callable[[Box], Block]:
    """What reads a block of ``photo`` from the files that a person saved in
    ``folder``."""
    paths = {name: folder / name for name in photo.saved}
    if missing := [str(path) for path in paths.values() if not path.exists()]:
        raise DownloadError(f"only a person can save {', '.join(missing)}")
    product = PHOTOS[photo.collection]
    if odd := [name for name in photo.saved if not re.fullmatch(product.name, name)]:
        raise ValueError(f"no square in the names {', '.join(odd)}")

    def files(tile: Box) -> Iterator[Path]:
        return (paths[name] for name in product.over([*paths], tile))

    return partial(_from_files, photo, "", files)


def _from_files(photo: Photo, agent: str, files: Files, tile: Box) -> Block:
    """Files of red, green, blue and near infrared if the photo has it, which can be
    in others: where they overlap the first one with data shows."""
    box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
    colour = np.zeros((4, *box.shape), np.uint8)
    infrared = np.zeros((2, *coarse.shape), np.uint8)
    step = box.shape[0] // coarse.shape[0]
    for number, found in enumerate(files(tile), 1):
        apart = isinstance(found, tuple)
        shown, unseen = found if isinstance(found, tuple) else (found, None)
        four = photo.has_infrared and not apart
        with (
            rasterio.Env(
                GDAL_HTTP_USERAGENT=agent,
                CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
                # Each of the workers has its own.
                **{**GDAL, "GDAL_HTTP_MAX_TOTAL_CONNECTIONS": 1},
            ),
            _opened(_named(shown), four) as source,
            _opened(_named(unseen), False) if unseen else nullcontext(source) as other,
        ):
            # A file has alpha as its last band, or no more than its colours.
            alpha = source.count == (4 if four else 3)
            with warped(source, box, Resampling.cubic, alpha) as view:
                values = view.read([1, 2, 3, view.count])
            take = (values[3] >= 128) & (colour[3] == 0)
            if not take.any():
                continue
            colour[:3, take] = values[:3, take]
            colour[3, take] = number
            if not photo.has_infrared:
                continue
            with warped(other, coarse, Resampling.average, False) as view:
                values = view.read([3, 1] if apart else [2, 4])
            take = colour[3, ::step, ::step] == number
            infrared[:, take] = values[:, take]
        if colour[3].all():
            break
    return [colour, infrared] if photo.has_infrared else [colour]


def _named(file: Source) -> str | io.BytesIO:
    """What GDAL calls it."""
    if isinstance(file, str):
        return f"/vsicurl/{file}"
    # Without the mask of those of Estonia, which has shade as no data.
    return f"GTIFF_DIR:1:{file}" if isinstance(file, Path) else file


@contextmanager
def _opened(
    path: str | io.BytesIO, has_infrared: bool
) -> Generator[rasterio.DatasetReader]:
    """A photo. NAIP has years whose near infrared says that it is alpha."""
    with rasterio.open(path) as source:
        if (
            not has_infrared
            or source.count != 4
            or source.colorinterp[3] != ColorInterp.alpha
        ):
            yield source
            return
        with MemoryFile(ext="vrt") as said:
            copy(source, said.name, driver="VRT")
            with rasterio.open(said.name, "r+") as view:
                view.colorinterp = (*source.colorinterp[:3], ColorInterp.undefined)
            with rasterio.open(said.name) as view:
                yield view


def _items(
    photo: Photo, client: httpx.Client, ground: Box
) -> Callable[[Box], Iterator[str]]:
    """The signed links of NAIP's files on a tile."""
    response = client.post(
        f"{_PLANETARY}/stac/v1/search",
        json={
            "collections": [photo.collection],
            "datetime": f"{photo.year}-01-01/{photo.year}-12-31",
            "bbox": ground.edges,
            "limit": 250,
        },
        timeout=120,
    )
    response.raise_for_status()
    found = response.json()
    items = sorted(found["features"], key=lambda item: item["id"])
    if not items:
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")
    if any(link["rel"] == "next" for link in found["links"]):
        raise DownloadError(f"{photo.collection} on {ground}: more than one page")
    token = _Token(client, photo.collection)

    def files(tile: Box) -> Iterator[str]:
        for item in items:
            if _over(item["bbox"], tile):
                yield f"{item['assets']['image']['href']}?{token.value()}"

    return files


class _Token:
    """The signature of the links of a collection, renewed as it ages."""

    def __init__(self, client: httpx.Client, collection: str) -> None:
        self._client = client
        self._url = f"{_PLANETARY}/sas/v1/token/{collection}"
        self._lock = threading.Lock()
        self._token, self._at = "", -float("inf")

    def value(self) -> str:
        with self._lock:
            if time.monotonic() - self._at > _TOKEN_AGE:
                response = self._client.get(self._url, timeout=60)
                response.raise_for_status()
                self._token, self._at = response.json()["token"], time.monotonic()
            return self._token


def _sheets(
    photo: Photo, client: httpx.Client, ground: Box
) -> Callable[[Box], Iterator[str]]:
    """The links of LINZ's files on a tile."""
    response = client.get(f"{_LINZ}/catalog.json", timeout=120)
    response.raise_for_status()
    # Some surveys have two years in their name, and all have a folder of a region.
    survey = f"{photo.collection}_{photo.year}"
    name = rf"[\w-]+/{survey}(-\d+)?_{photo.metres}m/rgbnir/2193"
    if not (found := re.search(name, response.text)):
        raise DownloadError(f"{_LINZ} has no {survey} of {photo.metres} m")
    folder = f"{_LINZ}/{found[0]}"
    response = client.get(f"{folder}/collection.json", timeout=120)
    response.raise_for_status()
    there = {
        link["href"].removeprefix("./").removesuffix(".json")
        for link in response.json()["links"]
        if link["rel"] == "item"
    }
    scales = sorted({int(name.split("_")[1]) for name in there})

    def files(tile: Box) -> Iterator[str]:
        for scale in scales:
            for sheet in nz_sheets(tile, scale):
                if sheet in there:
                    yield f"{folder}/{sheet}.tiff"

    if not any(files(ground)):
        raise DownloadError(f"no sheet of {folder} on {ground}")

    return files


def nz_sheets(box: Box, scale: int) -> list[str]:
    """The names of the sheets of New Zealand of a scale that ``box`` touches."""
    side = _NZ_SCALE // scale
    width, height = _NZ_WIDTH // side, _NZ_HEIGHT // side
    west, south, east, north = transform_bounds(box.crs, _NZ_GRID, *box.bounds)
    columns = range(
        int((west - _NZ_WEST) // width), int((east - _NZ_WEST) // width) + 1
    )
    rows = range(
        int((_NZ_NORTH - north) // height),
        int((_NZ_NORTH - south) // height) + 1,
    )
    names = []
    for row in rows:
        first, second = divmod(row // side, len(_NZ_LETTERS))
        letters = _NZ_LETTERS[first] + _NZ_LETTERS[second]
        names += [
            f"{letters}{column // side:02d}_{scale}_"
            f"{row % side + 1:02d}{column % side + 1:02d}"
            for column in columns
        ]
    return names


def _kilometres(photo: Photo, client: httpx.Client, ground: Box) -> Files:
    """The files of a square on a tile, as the mosaic was in the year of the photo: the
    newest file of each square by then. Names without a year are of a single mosaic."""
    product = PHOTOS[photo.collection]
    there = [
        file
        for file in product.files(client, ground)
        if file.year <= photo.year
        and (not photo.has_infrared or replace(photo, year=file.year).has_infrared)
    ]
    if photo.year not in {file.year or photo.year for file in there}:
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")
    newest = {
        file.square: file.url for file in sorted(there, key=lambda file: file.year)
    }

    @lru_cache(_KEPT)
    def whole(link: str) -> bytes:
        with unzipped(fetched(client, link), ".jp2") as file:
            return file.read()

    one = threading.Lock()
    kept = _Kept(client, product.crs if product.bare else None, black=product.black)

    def files(tile: Box) -> Iterator[Source | tuple[Source, Source]]:
        for square in sorted(product.squares(tile) & newest.keys()):
            link = newest[square]
            if product.cut:
                yield _cut(client, link, photo, tile)
                continue
            found: list[Source] = [link]
            if product.apart and photo.has_infrared:
                found.append(link.replace("rgb", "cir").replace("RGB", "CIR"))
            # GDAL would read these files over and over at the host. One at a time:
            # a file takes much memory.
            with one:
                if link.endswith((".jp2", ".jpg")):
                    found = [_decoded(whole(link), photo, tile, link)]
                elif product.apart or ".zip" in link or needs_login(link):
                    found = [kept.file(str(part)) for part in found]
            yield (found[0], found[1]) if len(found) == 2 else found[0]

    return files


def _elements(photo: Photo, client: httpx.Client, ground: Box) -> Files:
    """The files of Tuscany on a tile, which is smaller than they are: those at its
    corners. Only a map with the sheets of a winter knows their links."""
    kept, one = _Kept(client, "EPSG:7791"), threading.Lock()
    layer = f"rt_cartoteca.ofc5k_{photo.year}_{photo.year + 1}"

    @cache
    def link(lon: float, lat: float) -> str | None:
        asked = {
            "map": "wmscartoteca",
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": layer,
            "QUERY_LAYERS": layer,
            "STYLES": "",
            "SRS": "EPSG:4326",
            "BBOX": f"{lon - 1e-4},{lat - 1e-4},{lon + 1e-4},{lat + 1e-4}",
            "WIDTH": 100,
            "HEIGHT": 100,
            "X": 50,
            "Y": 50,
            "INFO_FORMAT": "text/html",
        }
        page = fetched(client, str(httpx.URL(_TUSCANY, params=asked))).decode()
        # It comes with a 200, and would be a hole in the photo.
        if "ServiceException" in page:
            raise DownloadError(f"{layer} is not there at {lon}, {lat}")
        found = re.search(r'href="(https:[^"]+\.zip)"', page)
        return found and found[1]

    west, south, east, north = ground.edges
    if not link((west + east) / 2, (south + north) / 2):
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")

    def files(tile: Box) -> Iterator[Path]:
        west, south, east, north = tile.edges
        with one:
            links = {link(lon, lat) for lon in (west, east) for lat in (south, north)}
            found = [kept.file(file) for file in sorted(filter(None, links))]
        yield from found

    return files


def _pairs(photo: Photo, client: httpx.Client, ground: Box) -> Files:
    """The sheets of Poland on a tile, each in colour and with the near infrared."""
    known = [
        sheet
        for sheet in sheets.sheets(client, sheets.PHOTOS, photo.year, [ground])
        # A year can have finer photos of some sheets, without near infrared.
        if sheet.metres == photo.metres
    ]
    unseen = {sheet.number: sheet.url for sheet in known if sheet.colours == "CIR"}
    shown = [sheet for sheet in known if sheet.colours == "RGB"]
    if not shown or not unseen:
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")
    # A block reads much of a file in small parts, which takes minutes at the host.
    kept, one = _Kept(client), threading.Lock()

    def files(tile: Box) -> Iterator[tuple[Path, Path]]:
        for sheet in shown:
            if not _over(sheet.bounds, tile):
                continue
            if sheet.number not in unseen:
                raise DownloadError(f"{sheet.name} has no near infrared")
            with one:
                pair = kept.file(sheet.url), kept.file(unseen[sheet.number])
            yield pair

    return files


class _Kept:
    """Files on disk, some from a zip archive: one can be 1 GB. Those that do not say
    their place have it in a world file beside them, and are in ``crs``. Those that are
    ``black`` where they have no data get alpha."""

    def __init__(
        self, client: httpx.Client, crs: str | None = None, *, black: bool = False
    ) -> None:
        self._client, self._crs, self._black = client, crs, black
        self._there: dict[str, Path] = {}

    @cached_property
    def _folder(self) -> tempfile.TemporaryDirectory:
        # Gone with the last reader. The usual folder for these can be in memory.
        CACHE_DIR.mkdir(exist_ok=True)
        return tempfile.TemporaryDirectory(prefix="photos-", dir=CACHE_DIR)

    def file(self, link: str) -> Path:
        if link not in self._there:
            path = Path(self._folder.name, f"{len(self._there)}.tif")
            with self._opened(link) as beside, path.open("wb") as out:
                with beside(".tif") as file:
                    shutil.copyfileobj(file, out)
                if self._crs:
                    with beside(".tfw") as file:
                        # It has the middle of the first pixel.
                        step, _, _, _, west, north = map(float, file.read().split())
                    place = from_origin(west - step / 2, north + step / 2, step, step)
            if self._crs:
                with rasterio.open(path, "r+") as photo:
                    photo.crs, photo.transform = self._crs, place
            if self._black:
                _bordered(path)
            self._there[link] = path
        return self._there[link]

    @contextmanager
    def _opened(self, link: str) -> Generator[Callable[[str], IO[bytes]]]:
        """What opens the file at ``link`` with some ending."""
        if ".zip" not in link or "!" in link:
            link = link.partition("#")[0]
            yield lambda ending: io.BytesIO(
                # Some hosts have no names in their links.
                fetched(self._client, re.sub(r"\.tif$", ending, link))
            )
            return
        with zipfile.ZipFile(io.BytesIO(fetched(self._client, link))) as files:
            names = {Path(name).suffix: name for name in files.namelist()}
            yield lambda ending: files.open(names[ending])


def _bordered(path: Path) -> None:
    """Gives a TIFF alpha that is 0 where it is black."""
    with rasterio.open(path) as source:
        bands, kinds = source.read(), source.colorinterp
        crs, transform = source.crs, source.transform
    seen = ~_empty((bands == 0).all(0))
    bands = np.concatenate([bands, 255 * seen[None].astype(np.uint8)])
    kinds = *kinds, ColorInterp.alpha
    path.write_bytes(_tiff(bands, kinds, crs=crs, transform=transform))


def _tiff(bands: np.ndarray, kinds: tuple[ColorInterp, ...], **where) -> bytes:
    """A file of some bands, with what says ``where`` they are."""
    count, height, width = bands.shape
    with MemoryFile(ext="tif") as tiff:
        with tiff.open(
            driver="GTiff",
            width=width,
            height=height,
            count=count,
            dtype="uint8",
            tiled=True,
            **where,
        ) as file:
            file.colorinterp = kinds
            file.write(bands)
        return tiff.read()


def _cut(client: httpx.Client, link: str, photo: Photo, tile: Box) -> io.BytesIO:
    """What a TIFF at a host has on a tile."""

    def read(_path: str, **_how: str) -> IO[bytes]:
        return remote(client, link, _PART)

    # The login stays with httpx, which does not send it on after a redirect.
    how = {"opener": read} if needs_login(link) else {}
    with (
        rasterio.Env(
            GDAL_HTTP_USERAGENT=client.headers["User-Agent"],
            **{**GDAL, "GDAL_HTTP_MAX_TOTAL_CONNECTIONS": 1},
        ),
        rasterio.open(
            link if how else f"/vsicurl/{link}", **how, **_half(photo, tile)
        ) as source,
    ):
        west, south, east, north = transform_bounds(tile.crs, source.crs, *tile.bounds)
        # What the resampling reads beside the tile.
        pad = 8 * source.res[0]
        window = from_bounds(
            west - pad, south - pad, east + pad, north + pad, source.transform
        )
        window = window.round_offsets().round_lengths()
        window = window.crop(source.height, source.width)
        product, nodata = PHOTOS[photo.collection], source.nodata
        if product.white or product.black:
            nodata = 0 if product.black else None
        content = _tiff(
            source.read(window=window),
            source.colorinterp,
            crs=source.crs,
            transform=source.window_transform(window),
            nodata=nodata,
        )
    return io.BytesIO(content)


def _empty(flat: np.ndarray) -> np.ndarray:
    """The wide parts of what is ``flat``, all of one colour."""
    square = np.ones((_FLAT, _FLAT))
    shrunken = cv2.erode(flat.astype(np.uint8), square)
    # Once more than it shrank, for what is left of the blur.
    return cv2.dilate(shrunken, square, iterations=2) > 0


def _flight(photo: Photo, _client: httpx.Client, _ground: Box) -> Files:
    """The one file of a flight of the BEV, for any tile."""
    link = f"{_BEV}/{BEV[photo.collection]}_Mosaik_RGB.tif"
    return lambda _tile: iter([link])


def _half(photo: Photo, tile: Box) -> dict[str, int]:
    """What opens a photo at half its size, if that is still finer than the tile."""
    enough = 2 * photo.metres <= tile.at(photo.level).metres
    return {"overview_level": 0} if enough else {}


def _decoded(content: bytes, photo: Photo, tile: Box, link: str) -> io.BytesIO:
    """A JPEG or JPEG 2000 as TIFF: a warp would decode each part of it many times. Half
    its size is five times faster. One that does not say its place has that of the
    square in its ``link``."""
    product = PHOTOS[photo.collection]
    with rasterio.Env(**GDAL), MemoryFile(ext="tif") as tiff:
        with rasterio.open(io.BytesIO(content), **_half(photo, tile)) as source:
            copy(source, tiff.name, driver="GTiff", TILED="YES")
            metres = product.side / source.width
        if product.bare:
            west, south = product.corner(link)
            place = from_origin(west, south + product.side, metres, metres)
            with rasterio.open(tiff.name, "r+") as file:
                file.crs, file.transform = product.crs, place
        return io.BytesIO(tiff.read())


def _squares(
    photo: Photo, client: httpx.Client, ground: Box
) -> Callable[[Box], Iterator[str]]:
    """The links of the NGS's files on a tile."""
    name = f"{photo.collection}_OB_N"
    folder = f"{photo.year}_Pre_Event/{name}_RGB/{name}_C"
    squares = ngs_squares(ground)
    there: set[str] = set()
    # The first part of a name is its column, which has under a thousand files.
    for column in sorted({square.partition("w")[0] for square in squares}):
        query = {"list-type": 2, "prefix": f"{folder}{column}w"}
        response = client.get(f"{_NGS}/", params=query, timeout=120)
        response.raise_for_status()
        there.update(re.findall(r"_C(\w+)\.tif</Key>", response.text))
    if not there.intersection(squares):
        raise DownloadError(f"no file of {folder} on {ground}")

    def files(tile: Box) -> Iterator[str]:
        for square in ngs_squares(tile):
            if square in there:
                yield f"{_NGS}/{folder}{square}.tif"

    return files


def ngs_squares(box: Box) -> list[str]:
    """The names of the NGS's files that ``box`` touches, each that of its
    corner to the north-west, in degrees, minutes and seconds."""
    west, south, east, north = box.edges

    def named(squares: int, digits: int) -> str:
        minutes, seconds = divmod(squares * 3600 // _NGS_SIDE, 60)
        return "{:0{}d}{:02d}{:02d}".format(
            minutes // 60, digits, minutes % 60, seconds
        )

    return [
        f"{named(column, 3)}w{named(row, 2)}n"
        for row in range(
            math.ceil(north * _NGS_SIDE), math.floor(south * _NGS_SIDE), -1
        )
        for column in range(
            math.ceil(-west * _NGS_SIDE), math.floor(-east * _NGS_SIDE), -1
        )
    ]


def _quarters(
    photo: Photo, client: httpx.Client, ground: Box
) -> Callable[[Box], Iterator[str]]:
    """The links of NOAA's files on a tile, each a quarter of a sheet."""
    name = photo.collection
    index = f"{_NOAA}/{name}/stac/noaa_item_collection_m{name.rpartition('_')[2]}.json"
    response = client.get(index, timeout=120)
    response.raise_for_status()
    # The day is last in a name. Where a quarter is there twice, the older file is
    # black where the newer one was flown again.
    items = sorted(
        response.json()["features"], key=lambda item: item["id"], reverse=True
    )

    def files(tile: Box) -> Iterator[str]:
        for item in items:
            if _over(item["bbox"], tile):
                yield item["assets"]["data"]["href"]

    if not any(files(ground)):
        raise DownloadError(f"no file of {name} on {ground}")

    return files


def _over(bounds: Sequence[float], tile: Box) -> bool:
    """Whether some bounds in degrees touch ``tile``."""
    west, south, east, north = tile.edges
    left, bottom, right, top = bounds
    return left <= east and right >= west and bottom <= north and top >= south


@dataclass(frozen=True)
class _Grid:
    """The tiles of a map on the web."""

    # With the column as ``x`` and the row as ``y``.
    url: str
    crs: str
    # The corner that they are counted from, and the size of a pixel.
    west: float
    north: float
    metres: float
    # Pixels along a tile.
    side: int
    # Seconds between two tiles.
    pace: float = 0


def _grid(photo: Photo) -> _Grid:
    if photo.collection == ACT:
        return _Grid(
            f"{_ACT}/MapServer/tile/{_ACT_LEVEL}/{{y}}/{{x}}",
            "EPSG:7855",
            _ACT_WEST,
            _ACT_NORTH,
            _ACT_METRES,
            _ACT_SIDE,
        )
    url = f"{_GSI}/{GSI}{photo.year}/{{z}}/{{x}}/{{y}}.png"
    zoom, pace = _GSI_ZOOM, _GSI_PACE
    if photo.collection in (NSW, TASMANIA):
        # The service has the second year of a summer.
        summer = f"{_TASMANIA}/AerialPhoto{photo.year + 1}"
        service = _NSW if photo.collection == NSW else summer
        url = f"{service}/MapServer/tile/{{z}}/{{y}}/{{x}}"
        # The last that is no finer than the photo at the equator.
        zoom = int(math.log2(2 * _MERCATOR_EDGE / _WEB_SIDE / photo.metres))
        pace = _STATES_PACE
    elif photo.collection == AGEA:
        url = f"{_AGEA.format(photo.year)}/{{z}}/{{y}}/{{x}}"
        zoom, pace = _AGEA_ZOOM, _AGEA_PACE
    return _Grid(
        url.replace("{z}", str(zoom)),
        _MERCATOR,
        -_MERCATOR_EDGE,
        _MERCATOR_EDGE,
        2 * _MERCATOR_EDGE / (_WEB_SIDE << zoom),
        _WEB_SIDE,
        pace,
    )


class _Tiles:
    """The photo of a map on the web. It has no tile where it has no photo: that of
    the GSI far off the shore."""

    def __init__(self, photo: Photo, client: httpx.Client) -> None:
        self._photo, self._client, self._grid = photo, client, _grid(photo)
        self._lock, self._next = threading.Lock(), 0.0
        # Blocks side by side share tiles.
        self._tile = lru_cache(_KEPT_PIXELS // self._grid.side**2)(self._fetched)

    def __call__(self, tile: Box) -> Block:
        box, grid = tile.at(self._photo.level), self._grid
        metres = grid.metres
        west, south, east, north = transform_bounds(box.crs, grid.crs, *box.bounds)
        span, pad = metres * grid.side, 4 * metres
        x0, x1 = (int((edge - grid.west) // span) for edge in (west - pad, east + pad))
        y0, y1 = (
            int((grid.north - edge) // span) for edge in (north + pad, south - pad)
        )
        tiles = np.concatenate(
            [
                np.concatenate([self._tile(x, y) for x in range(x0, x1 + 1)], 1)
                for y in range(y0, y1 + 1)
            ]
        )
        colour = np.zeros((4, *box.shape), np.uint8)
        reproject(
            tiles.transpose(2, 0, 1),
            colour,
            src_crs=grid.crs,
            src_transform=from_origin(
                grid.west + x0 * span, grid.north - y0 * span, metres, metres
            ),
            dst_crs=box.crs,
            dst_transform=box.transform,
            resampling=Resampling.cubic,
        )
        colour[3] = colour[3] >= 128
        return [colour * colour[3]]

    def _fetched(self, x: int, y: int) -> np.ndarray:
        grid = self._grid
        url = grid.url.format(x=x, y=y)
        reason = ""
        for _ in range(_ATTEMPTS):
            with self._lock:
                wait = self._next - time.monotonic()
                self._next = max(self._next, time.monotonic()) + grid.pace
            time.sleep(max(wait, 0))
            try:
                response = self._client.get(url, timeout=60)
            except httpx.TransportError as error:
                reason, pause = type(error).__name__, float(_GSI_RETRY)
            else:
                if response.status_code == httpx.codes.NOT_FOUND:
                    return np.zeros((grid.side, grid.side, 4), np.uint8)
                pause = transient_wait(response, _GSI_RETRY)
                if pause is None:
                    response.raise_for_status()
                    with Image.open(io.BytesIO(response.content)) as image:
                        return np.asarray(image.convert("RGBA"))
                reason = f"HTTP {response.status_code}"
            time.sleep(pause)
        raise DownloadError(f"{url} did not answer: {reason}")


def _pictures(client: httpx.Client, url: str, asked: dict, box: Box) -> np.ndarray:
    """What a WMS shows on ``box``: red, green, blue and alpha."""
    out = np.zeros((4, *box.shape), np.uint8)
    for y in range(box.y0, box.y1, _WMS_SIDE):
        for x in range(box.x0, box.x1, _WMS_SIDE):
            part = replace(box, x0=x, y0=y, x1=x + _WMS_SIDE, y1=y + _WMS_SIDE)
            part = part.overlap(box)
            out[:, *part.within(box)] = _picture(client, url, asked, part)
    return out


def _picture(client: httpx.Client, url: str, asked: dict, box: Box) -> np.ndarray:
    height, width = box.shape
    asked = {
        "SERVICE": "WMS",
        "REQUEST": "GetMap",
        "STYLES": "",
        "BBOX": ",".join(map(str, box.bounds)),
        "WIDTH": width,
        "HEIGHT": height,
        "FORMAT": "image/png",
        "TRANSPARENT": "TRUE",
    } | asked
    reason = ""
    for attempt in range(_ATTEMPTS):
        # The cache of Spain keeps an error for a year, under the address that had it.
        query = asked | ({"TRY": attempt} if attempt else {})
        try:
            response = client.get(url, params=query, timeout=60)
        except httpx.TransportError as error:
            reason, pause = type(error).__name__, float(_WMS_RETRY)
        else:
            pause = transient_wait(response, _WMS_RETRY)
            if pause is None:
                response.raise_for_status()
                # Some errors have the status of a picture.
                if not response.content.startswith(_PICTURES):
                    raise DownloadError(f"{response.url}: {response.text[:200]}")
                with Image.open(io.BytesIO(response.content)) as image:
                    return np.asarray(image.convert("RGBA")).transpose(2, 0, 1)
            reason = f"HTTP {response.status_code}"
        time.sleep(pause)
    raise DownloadError(f"{url} did not send {box}: {reason}")


def _windows(photo: Photo, client: httpx.Client, ground: Box) -> Callable[[Box], Block]:
    """A WMS of `_WMS`, which has only some ground in each year."""
    opaque = photo.collection in _OPAQUE

    def shown(url: str, layer: str, box: Box) -> np.ndarray:
        asked = {
            "VERSION": "1.1.1",
            "LAYERS": layer.format(photo.year, photo.year % 100),
            "SRS": ground.crs,
            "FORMAT": "image/jpeg" if opaque else "image/png",
        }
        bands = _pictures(client, url.format(photo.year), asked, box)
        if photo.collection in _PATCHY:
            for _ in range(_ATTEMPTS):
                if (there := bands[3] > 0).all():
                    break
                again = _pictures(client, url.format(photo.year), asked, box)
                bands = np.where(there, bands, again)
        if photo.collection in _BLACK:
            bands[3, _empty((bands[:3] == 0).all(0))] = 0
        return bands

    layers = [partial(shown, *layer) for layer in _WMS[photo.collection]]
    return _layered(photo, ground, *layers, opaque=opaque)


def _newest(photo: Photo, client: httpx.Client, ground: Box) -> Callable[[Box], Block]:
    """The newest photos of Spain. A region has a new one every few years, so each tile
    is checked for the year."""
    read, layer = _windows(photo, client, ground), "OI.MosaicElement"

    def checked(tile: Box) -> Block:
        asked = {
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": layer,
            "QUERY_LAYERS": layer,
            "STYLES": "",
            "SRS": tile.crs,
            "BBOX": ",".join(map(str, tile.bounds)),
            "WIDTH": 101,
            "HEIGHT": 101,
            "X": 50,
            "Y": 50,
            "FORMAT": "image/png",
            "INFO_FORMAT": "text/plain",
        }
        said = fetched(client, str(httpx.URL(_PNOA_NEWEST, params=asked))).decode()
        if f"FECHA = '{photo.year}-" not in said:
            raise DownloadError(f"no {photo.collection} of {photo.year} on {tile}")
        return read(tile)

    return checked


def _orthos(photo: Photo, client: httpx.Client, ground: Box) -> Callable[[Box], Block]:
    """The BD ORTHO of a year, which has only some of the departments of France."""

    def shown(layer: str, box: Box) -> np.ndarray:
        # Longitudes first, which EPSG:4326 has second in this version.
        asked = {"VERSION": "1.3.0", "LAYERS": f"{_ORTHO}{layer}", "CRS": "CRS:84"}
        return _pictures(client, f"{_GEOPF}/wms-r", asked, box)

    layers = str(photo.year), f".IRC.{photo.year}"
    if _ortho_years(client, ground) == {photo.year}:
        # The newest photo of a place can be in the layers of today alone.
        layers = "", ".IRC"
    return _layered(
        photo, ground, *(partial(shown, layer) for layer in layers), opaque=True
    )


def _layered(
    photo: Photo, ground: Box, *layers: Callable[[Box], np.ndarray], opaque: bool
) -> Callable[[Box], Block]:
    """A photo of a layer with its colours, and maybe one with its near infrared as red
    and its red as green. Where there is no photo they have no alpha, or both are
    white if they are ``opaque``."""
    *colour, alpha = layers[0](ground.at(_WMS_LEVEL))
    if np.equal(colour, 255).all() if opaque else not alpha.any():
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")

    def read(tile: Box) -> Block:
        box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
        *colour, alpha = layers[0](box)
        infrared = [layer(coarse) for layer in layers[1:]]
        seen = (alpha >= 128).astype(np.uint8)
        step = box.shape[0] // coarse.shape[0]
        if opaque:
            # Snow is as white, but not in the near infrared.
            white = (infrared[0][0] >= _LEAST_WHITE).repeat(step, 0).repeat(step, 1)
            white &= np.greater_equal(colour, _LEAST_WHITE).all(0)
            seen = (~_empty(white)).astype(np.uint8)
        return [
            np.stack([*(band * seen for band in colour), seen]),
            *(bands[[2, 0]] * seen[::step, ::step] for bands in infrared),
        ]

    return read


def _ortho_years(client: httpx.Client, ground: Box) -> set[int]:
    """The years of the newest BD ORTHO on ``ground``."""
    west, south, east, north = ground.edges
    corners = (south, west), (south, east), (north, east), (north, west), (south, west)
    ring = ",".join(f"{lat} {lon}" for lat, lon in corners)
    query = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": f"{_ORTHO}.GRAPHE-MOSAIQUAGE:graphe_bdortho",
        "PROPERTYNAME": "pva",
        "CQL_FILTER": f"INTERSECTS(geom,POLYGON(({ring})))",
        "OUTPUTFORMAT": "application/json",
    }
    url = str(httpx.URL(f"{_GEOPF}/wfs/ows", params=query))
    found = json.loads(fetched(client, url, wait=120))
    return {part["properties"]["pva"] for part in found["features"]}


def _rasters(photo: Photo, client: httpx.Client, ground: Box) -> Files:
    """The files of the Northwest Territories on a tile."""
    there = _footprints(
        client, _GNWT, f"ProductName = 'AP' AND Year = {photo.year}", ground
    )
    if not there:
        raise DownloadError(f"no {photo.collection} of {photo.year} on {ground}")
    # A block reads much of a file in small parts.
    kept, one = _Kept(client), threading.Lock()

    @cache
    def link(raster: int) -> str:
        url = f"{_GNWT}/download?f=json&rasterIds={raster}"
        listed = json.loads(fetched(client, url)).get("rasterFiles", [])
        names = [file["id"] for file in listed if file["id"].endswith(".tif")]
        if len(names) != 1:
            raise DownloadError(f"{url} has the files {names}")
        query = {"id": names[0], "rasterId": raster}
        return str(httpx.URL(f"{_GNWT}/file", params=query))

    def files(tile: Box) -> Iterator[Path]:
        for raster, bounds in there.items():
            if _over(bounds, tile):
                with one:
                    path = kept.file(link(raster))
                yield path

    return files


def _footprints(
    client: httpx.Client, service: str, where: str, ground: Box, wait: float = 60
) -> dict[int, tuple[float, float, float, float]]:
    """The bounds in degrees of each photo of an image service that touches
    ``ground``."""
    query = {
        "f": "json",
        # The others are overviews.
        "where": f"{where} AND Category = 1",
        "geometry": ",".join(map(str, ground.edges)),
        "geometryType": "esriGeometryEnvelope",
        # It ignores the geometry without this.
        "spatialRel": "esriSpatialRelIntersects",
        "inSR": 4326,
        "outSR": 4326,
        "outFields": "OBJECTID",
    }
    url = httpx.URL(f"{service}/query", params=query)
    listed = json.loads(fetched(client, str(url), wait=wait))
    if "error" in listed or listed.get("exceededTransferLimit"):
        raise DownloadError(f"{service} did not list {ground}")
    return {
        file["attributes"]["OBJECTID"]: shapely.multipoints(
            np.concatenate(file["geometry"]["rings"])
        ).bounds
        for file in listed["features"]
    }


def _exports(photo: Photo, client: httpx.Client, ground: Box) -> Callable[[Box], Block]:
    """The photos of a project of Ontario."""
    service = _ONTARIO.format(ONTARIO[photo.collection])
    project = f"Project = '{photo.collection}'"
    files = _footprints(client, service, project, ground, _ONTARIO_WAIT)
    if not files:
        raise DownloadError(f"no {photo.collection} on {ground}")

    def read(tile: Box) -> Block:
        box, coarse = tile.at(photo.level), tile.at(photo.edge_level)
        height, width = box.shape
        # The service is slow to find them itself.
        near = [file for file, bounds in files.items() if _over(bounds, tile)]
        if not near:
            shapes = (4, *box.shape), (2, *coarse.shape)
            return [np.zeros(shape, np.uint8) for shape in shapes]
        rule = {"mosaicMethod": "esriMosaicLockRaster", "lockRasterIds": near}
        query = {
            "f": "image",
            "bbox": ",".join(map(str, box.bounds)),
            "bboxSR": 4326,
            "imageSR": 4326,
            "size": f"{width},{height}",
            "format": "tiff",
            "interpolation": "RSP_CubicConvolution",
            "mosaicRule": json.dumps(rule),
        }
        url = httpx.URL(f"{service}/exportImage", params=query)
        content = fetched(client, str(url), wait=_ONTARIO_WAIT)
        if not content.startswith(_TIFF):
            raise DownloadError(f"{service} did not send {box}: {content[:200]}")
        with rasterio.open(io.BytesIO(content)) as file:
            bands = _joined(file.read())
        # It has no alpha, and 0 in all bands where it has no photo.
        colour = np.concatenate([bands[:3], bands.any(0, keepdims=True)])
        infrared = [shrunk(bands[band], coarse.shape) for band in (1, 3)]
        return [colour, np.rint(infrared).astype(np.uint8)]

    return read


def _joined(bands: np.ndarray) -> np.ndarray:
    """``bands`` without the gaps of a pixel that the service leaves between files."""
    near = np.ones((3, 3), np.uint8)
    seen = np.asarray(bands.any(0), np.uint8)
    gaps = cv2.morphologyEx(seen, cv2.MORPH_CLOSE, near) > seen
    count = cv2.filter2D(seen, cv2.CV_32F, near)[gaps]
    for band in bands:
        band[gaps] = np.rint(cv2.filter2D(band, cv2.CV_32F, near)[gaps] / count)
    return bands
