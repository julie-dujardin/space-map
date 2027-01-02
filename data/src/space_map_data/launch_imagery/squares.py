"""Photos and point clouds in files of a square, most of a kilometre: those of
swisstopo, of the states of Germany, of the Netherlands, of Estonia, of Latvia, of
Finland, of Sweden, of Denmark, of Czechia, of Canada, of the Australian Capital
Territory and of Hobart, and squares of the height models of Canada, Austria, France,
Denmark, Czechia, Andalusia, Catalonia and some states of Germany. Each of those states
has a host of its own: one more is an entry in ``PHOTOS`` and one in ``CLOUDS``."""

import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import partial

import httpx
from pyproj.transformer import TransformerGroup
from rasterio.warp import transform_bounds

from space_map_data.download.downloader import DownloadError

from .grid import Box
from .sites import (
    BAVARIA,
    BRANDENBURG,
    CUZK,
    EA,
    GEODANMARK,
    HAMBURG,
    HESSE,
    HOBART,
    LANTMATERIET,
    LGIA,
    LOWER_SAXONY,
    MAARUUM,
    NLS,
    NRW,
    SWISSIMAGE,
    THURINGIA,
)
from .structures import act, bdtopo
from .structures.fetch import fetched, members

_SWISSTOPO = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo"
_GEOBASIS_NRW = "https://www.opengeodata.nrw.de/produkte/geobasis"
_GEOBASIS_BB = "https://data.geobasis-bb.de/geobasis/daten"
_LDBV = "https://geoservices.bayern.de/services/poly2metalink/metalink"
_LGLN = "https://{}.stac.lgln.niedersachsen.de/search"
# The archives of Hamburg: the photos have one for each year and district.
_HAMBURG = "https://daten-hamburg.de/opendata/fernerkundung_luftbilder/dop_belaubt"
_HAMBURG_PHOTOS = (f"{_HAMBURG}/DOP2024_belaubt_Hamburg_Bergedorf.zip",)
_HMDK = "https://archiv.transparenz.hamburg.de/hmbtgarchive/HMDK"
_HAMBURG_SURFACE = (f"{_HMDK}/dom1_hh_2022-11-21_183540_snap_1.zip",)
_HAMBURG_GROUND = (f"{_HMDK}/dgm1_hh_2022-04-30_258334_snap_1.zip",)
# The archives of Hesse have a town each: these are those around Darmstadt.
_GDS = "https://gds.hessen.de/downloadcenter/{day}"
_TOWNS = (
    "Kreisfreie Stadt Darmstadt/Darmstadt",
    "Landkreis Darmstadt-Dieburg/Griesheim",
    "Landkreis Darmstadt-Dieburg/Weiterstadt",
)
_AHN = "https://basisdata.nl/hwh-ahn"
# The height models of Austria, as they were on a day.
_BEV = "https://data.bev.gv.at/download/ALS/{}/20250915/ALS_{}_CRS3035RES50000m"
# The height models of Andalusia, created on a day.
_REDIAM = (
    "https://portalrediam.cica.es/repositorio/01_CARACTERIZACION_TERRITORIO/"
    "07_BASES_REF_ELEV/01_ELEVACIONES/01_PROYECTOS_REGIONALES/"
    "2020_AND_PNOA_LIDAR_V226_el/InfGeografica/InfRaster/{}/ETRS89_h30_Horto/COG/"
    "Mos_1m/Mos_{}_1m_COG.tif"
)
_REDIAM_DAY = "2025-07-10"
_ICGC = (
    "https://datacloud.icgc.cat/datacloud/model-{}/tif_unzip/"
    "model-{}-lidar-catalunya-1m-2021-2023.tif"
)
_NRCAN = "https://canelevation-{}.s3.ca-central-1.amazonaws.com"
_HRDEM = f"{_NRCAN.format('dem')}/hrdem-lidar"
_ONTARIO_FOREST = (
    "https://services1.arcgis.com/TJH5KDher0W13Kgo/arcgis/rest/services/"
    "FRI_Data_Access/FeatureServer/0/query"
)
# It finds nothing without a language and a page.
_MAARUUM = "https://geoportaal.maaruum.ee/index.php?lang_id=2&page_id=662"
_LGIA = "https://s3.storage.pub.lvdc.gov.lv/lgia-opendata"
# The mirror of Finland's universities: the NLS itself wants a key.
_FUNET = "https://www.nic.funet.fi/index/geodata/mml"
_EA = "https://environment.data.gov.uk/tiles/collections/survey/search"
_LANTMATERIET = "https://api.lantmateriet.se/stac-{}/v1/search"
_DATAFORDELER = "https://api.datafordeler.dk/FileDownloads"
# The lidar of Geoscience Australia around Hobart, and the photo of its flights.
_HOBART = "rr1/Elevation/http/Tasmania_LIDAR_2013/GreaterHobartLiDAR_2013/z55"
_CUZK = "https://openzu.cuzk.gov.cz/opendata"
# What the ČÚZK says of its products, a layer for each.
_CUZK_INDEX = "https://ags.cuzk.gov.cz/arcgis/rest/services/Metadata/MapServer"


# West, south, east, north.
Bounds = tuple[float, float, float, float]
# The links of the files between some degrees, and maybe of others.
Links = Callable[[httpx.Client, Bounds], Iterator[str]]


@dataclass(frozen=True)
class File:
    name: str
    url: str
    # 0 where the name does not say it.
    year: int
    # Its corner to the south-west, east and north, in sides of a square.
    square: tuple[int, int]


@dataclass(frozen=True)
class Product:
    crs: str
    # The name of a file: its `east` and `north`, and its `year` if it has one.
    name: str
    links: Links
    # Metres along a file, and how far apart the numbers of two in a row are.
    side: int = 1000
    step: int = 1
    # Metres east that the squares are counted from.
    start: int = 0
    # The names of the models of the surface and of the ground, where the links are
    # those of height models. They leave the name open, or have two files with a |
    # between them, and have the square after a #.
    models: tuple[str, ...] = ()
    # Whether the files do not say their projection, or not well.
    bare: bool = False
    # Whether the near infrared of a photo is in a file of its own, before the red and
    # the green: its link has CIR for RGB.
    apart: bool = False
    # Whether a photo is black where it has no data, past the border of its state.
    black: bool = False
    # Whether the part of a photo on a tile is read before it is warped. GDAL keeps
    # nothing of a file without compression, and would fetch each part many times. It
    # does not get a login either.
    cut: bool = False
    # Whether it says that white is no data, which its white dishes are not.
    white: bool = False
    # Whether the numbers of a name are of its corner to the north-west.
    top: bool = False
    # Classes of the points: the ground, and what is noise or what a survey took back.
    ground: tuple[int, ...] = (2,)
    noise: tuple[int, ...] = (7, 18, 23)

    def files(self, client: httpx.Client, *ground: Box) -> list[File]:
        """Those on ``ground``, of every year."""
        squares = set().union(*map(self.squares, ground))
        west, south, east, north = zip(*(box.edges for box in ground), strict=True)
        bounds = min(west), min(south), max(east), max(north)
        found = {}
        for url in self.links(client, bounds):
            if match := re.search(self.name, url):
                square = self._square(match)
                year = int(match.groupdict().get("year", 0))
                # Sweden's clouds have two digits.
                year += 2000 * (0 < year < 100)
                if square in squares:
                    found[match[0]] = File(match[0], url, year, square)
        return [found[name] for name in sorted(found)]

    def over(self, names: list[str], box: Box) -> list[str]:
        """Those of the files with some ``names`` that can show ``box``."""
        squares = self.squares(box)
        places = ((name, re.fullmatch(self.name, name)) for name in names)
        return [
            name for name, match in places if match and self._square(match) in squares
        ]

    def corner(self, link: str) -> tuple[int, int]:
        """That to the south-west of a file, in metres east and north."""
        if not (match := re.search(self.name, link)):
            raise ValueError(f"{link} has no square")
        east, north = self._square(match)
        return self.start + east * self.side, north * self.side

    def _square(self, match: re.Match[str]) -> tuple[int, int]:
        north = int(match["north"]) // self.step - self.top
        return int(match["east"]) // self.step, north

    def squares(self, box: Box) -> set[tuple[int, int]]:
        return _squares(self.crs, self.side, box.bounds, box.crs, self.start)


def _squares(
    crs: str, side: int, bounds: Bounds, theirs: str = "EPSG:4326", start: int = 0
) -> set[tuple[int, int]]:
    """Those of a ``side`` in metres of ``crs`` that some ``bounds`` in a projection of
    ``theirs`` touch, counted from ``start`` metres east."""
    west, south, east, north = transform_bounds(theirs, crs, *bounds)
    west, south, east, north = (
        int(edge // side) for edge in (west - start, south, east - start, north)
    )
    return {(x, y) for x in range(west, east + 1) for y in range(south, north + 1)}


def _stac(
    search: str, ending: str, client: httpx.Client, bounds: Bounds
) -> Iterator[str]:
    """The files with an ``ending`` that a STAC service finds."""
    query = {"bbox": ",".join(map(str, bounds)), "limit": 100}
    url = str(httpx.URL(search, params=query))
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


def _page(folder: str, client: httpx.Client, _bounds: Bounds) -> Iterator[str]:
    """The files of a folder of the LGB, which lists the whole of Brandenburg."""
    page = fetched(client, f"{_GEOBASIS_BB}/{folder}/").decode()
    for name in re.findall(r'href="([\w-]+\.zip)"', page):
        yield f"{_GEOBASIS_BB}/{folder}/{name}"


def _metalink(product: str, client: httpx.Client, bounds: Bounds) -> Iterator[str]:
    """The files of a product of the LDBV, whose host takes a polygon."""
    west, south, east, north = transform_bounds("EPSG:4326", _UTM_32, *bounds)
    corners = (west, south), (east, south), (east, north), (west, north), (west, south)
    ring = ",".join(f"{x:.0f} {y:.0f}" for x, y in corners)
    answer = client.post(
        f"{_LDBV}/{product}", content=f"SRID=25832;POLYGON(({ring}))", timeout=120
    )
    answer.raise_for_status()
    yield from re.findall(r"<url>([^<]+)</url>", answer.text)


def _archived(
    archives: tuple[str, ...], client: httpx.Client, _bounds: Bounds
) -> Iterator[str]:
    """All that is in some archives."""
    for archive in archives:
        yield from members(client, archive)


def _hessian(folder: str, kind: str) -> Links:
    """The files of a folder of Hesse, whose archives end with their ``kind``."""
    return partial(
        _archived, tuple(f"{_GDS}/{folder}/{town}{kind}.zip" for town in _TOWNS)
    )


def _paired(
    surface: Links, ground: Links, client: httpx.Client, bounds: Bounds
) -> Iterator[str]:
    """The two height models of each square that has both."""
    above, below = (
        {match[0]: link for link in links(client, bounds) if (match := _PLACE(link))}
        for links in (surface, ground)
    )
    for square in above.keys() & below.keys():
        links = (place[square].partition("#")[0] for place in (above, below))
        yield f"{'|'.join(links)}#{square}"


def _bucket(project: str, client: httpx.Client, _bounds: Bounds) -> Iterator[str]:
    """The point clouds of a project in the CanElevation series, all of them."""
    bucket = _NRCAN.format("lidar-point-clouds")
    query = {"list-type": "2", "prefix": f"pointclouds_nuagespoints/{project}/"}
    more = True
    while more:
        page = fetched(client, str(httpx.URL(f"{bucket}/", params=query))).decode()
        for key in re.findall(r"<Key>([^<]+\.laz)</Key>", page):
            yield f"{bucket}/{key}"
        if more := re.search(r"<NextContinuationToken>([^<]+)", page):
            query["continuation-token"] = more[1]


def _forest(client: httpx.Client, bounds: Bounds) -> Iterator[str]:
    """The point clouds of the forest inventory of Ontario."""
    query = {
        "f": "json",
        "where": "1=1",
        "geometry": ",".join(map(str, bounds)),
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "outFields": "Download_LAZ",
        "returnGeometry": "false",
    }
    page = fetched(client, str(httpx.URL(_ONTARIO_FOREST, params=query)))
    for tile in json.loads(page)["features"]:
        yield tile["attributes"]["Download_LAZ"]


def _lidar_hd(client: httpx.Client, bounds: Bounds) -> Iterator[str]:
    """The pictures of the height models from the LiDAR HD of the IGN, which refuses
    the points. The square and the day of its edition are after a #."""
    layer = "IGNF_LIDAR-HD_METADONNEE:metadata"
    newest = {}
    for square in bdtopo.features(client, layer, "date_edition", bounds):
        said = square["properties"]
        if said["url_mns"] and said["url_mnt"]:
            newest[said["coordonnees_nw"]] = said
    for corner, said in newest.items():
        east, north = map(int, corner.split("-"))
        link = said["url_mns"].replace("_MNS_", "_{}_")
        yield f"{link}#{east}_{north - 1}_{said['date_edition'][:10]}"


def _estonia(
    kind: str, name: str, side: int, client: httpx.Client, bounds: Bounds
) -> Iterator[str]:
    """The files of a ``kind`` of Estonia, whose ``name`` has a day after the number of
    the sheet. The square and the day are after a #."""
    for x, y in sorted(_squares(_EST97, side, bounds)):
        east, north = x * side // 1000, y * side // 1000
        sheet = f"{north - 6000}{east}"
        if side == _SHEET:
            # Squares of 100 km, 10 km and 5 km, the last counted from the south-west.
            sheet = (
                f"{north // 100 - 59}{east // 100 - 2}{north // 10 % 10}"
                f"{east // 10 % 10}{y % 2 * 2 + x % 2 + 1}"
            )
        url = f"{_MAARUUM}&plugin_act=otsing&andmetyyp={kind}&kaardiruut={sheet}"
        page = fetched(client, url).decode()
        # An error comes with a 200 too, and would be a hole.
        if not re.search(rf"f={sheet}_|(File|Map sheet) not found", page):
            raise DownloadError(f"{url} did not list its files: {page[:200]}")
        for file, day in re.findall(rf"f=({sheet}_{name})", page):
            yield f"{url}&dl=1&f={file}#{x}_{y}_{day}"


def _latvia(
    listing: str, side: int, client: httpx.Client, _bounds: Bounds
) -> Iterator[str]:
    """The files in a ``listing`` of Latvia, which has the whole country, with the
    square of each after a #."""
    for link in fetched(client, f"{_LGIA}/{listing}").decode().split():
        if match := re.search(r"/(\d{4}-\d\d[-_]\d+)\.(tif|las)$", link):
            east, north = _corner(match[1])
            yield f"{link}#{east // side}_{north // side}"


def _corner(sheet: str) -> tuple[int, int]:
    """That to the south-west of a ``sheet`` of Latvia, in metres east and north: its
    numbers are the row and the column in the one before, or its quarter, all from
    the south-west."""
    row, column, half, quarter, *rows = map(int, re.sub(r"\D", "", sheet))
    steps = [
        (row - 1, column + 2, 100_000),
        (*divmod(half - 1, 2), 50_000),
        (*divmod(quarter - 1, 2), 25_000),
        (rows[0] - 1, rows[1] - 1, 5000),
        (rows[2] - 1, rows[3] - 1, 1000)
        if len(rows) == 4
        else (*divmod(rows[2] - 1, 2), 2500),
    ]
    return (
        sum(east * side for _, east, side in steps),
        sum(north * side for north, _, side in steps),
    )


def _finland(
    index: str, name: str, side: int, client: httpx.Client, _bounds: Bounds
) -> Iterator[str]:
    """The files in an ``index`` of Finland with some ``name``, which has their year and
    their sheet. The year and the square are after a #."""
    folder = index.rpartition("/")[0]
    listing = fetched(client, f"{_FUNET}/{index}").decode("latin-1")
    for match in re.finditer(rf"{folder}/{name}", listing):
        east, north = _sheet(match["sheet"])
        place = f"{match['year']}_{east // side}_{north // side}"
        ending = match[0].rpartition(".")[2]
        yield f"{_FUNET}/{match[0]}#{place}.{ending}"


def _sheet(name: str) -> tuple[int, int]:
    """The corner to the south-west of a sheet of Finland, or of a quarter of one, in
    metres east of ``_NLS_START`` and north."""
    row, column, *quarters = name[:5]
    east = (int(column) - 5) * 192_000 + 500_000 - _NLS_START
    north = "KLMNPQRSTUVWX".index(row) * 96_000 + 6_570_000
    width, height = 192_000, 96_000
    for quarter in quarters:
        width, height = width // 2, height // 2
        right, up = divmod(int(quarter) - 1, 2)
        east, north = east + right * width, north + up * height
    right, up = divmod("ABCDEFGH".index(name[5]), 2)
    east, north = east + right * 6000, north + up * 6000
    right, up = divmod(int(name[6:] or 1) - 1, 2)
    return east + right * 3000, north + up * 3000


def _england(product: str, client: httpx.Client, bounds: Bounds) -> Iterator[str]:
    """The archives of a ``product`` of the Environment Agency. The year and the square
    are after a #."""
    west, south, east, north = bounds
    ring = (west, south), (east, south), (east, north), (west, north), (west, south)
    response = client.post(
        _EA,
        content=json.dumps({"type": "Polygon", "coordinates": [ring]}),
        headers={"Content-Type": "application/geo+json"},
    )
    response.raise_for_status()
    for found in response.json()["results"]:
        if found["product"]["id"] == product:
            east_km, north_km = _tile(found["tile"]["id"])
            place = f"{found['year']['id']}_{east_km // 5}_{north_km // 5}"
            yield f"{found['uri']}#{place}.zip"


def _tile(name: str) -> tuple[int, int]:
    """The corner to the south-west of a tile of the British grid, such as SU3535, in
    kilometres."""
    wide, narrow = ("ABCDEFGHJKLMNOPQRSTUVWXYZ".index(letter) for letter in name[:2])
    east = (wide % 5 - 2) * 5 + narrow % 5
    north = 19 - wide // 5 * 5 - narrow // 5
    return east * 100 + int(name[2:4]), north * 100 + int(name[4:6])


def _czechia(
    link: str, layer: int, field: str, client: httpx.Client, bounds: Bounds
) -> Iterator[str]:
    """The ``link`` of each square of the ČÚZK, with a place for its name and one for the
    year, which only the ``field`` of a ``layer`` of the index says."""
    query = {
        "f": "json",
        "geometry": ",".join(map(str, bounds)),
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "outFields": field,
        "returnDistinctValues": "true",
        "returnGeometry": "false",
    }
    url = httpx.URL(f"{_CUZK_INDEX}/{layer}/query", params=query)
    found = json.loads(fetched(client, str(url)))["features"]
    years = {row["attributes"][field] for row in found}
    if len(years) != 1:
        raise DownloadError(f"{link} of the ČÚZK has the years {years} there")
    for x, y in sorted(_squares(_UTM_33, 2000, bounds)):
        yield f"{_CUZK}/{link.format(f'{2 * x}_{2 * y}', *years)}"


def _danish(dataset: str, client: httpx.Client, bounds: Bounds) -> Iterator[str]:
    """The files of a ``dataset`` of Datafordeleren, with their names after a #: two
    data sets can have the same."""
    corners = ("minx", "miny", "maxx", "maxy")
    edges = map(int, transform_bounds("EPSG:4326", _UTM_32, *bounds))
    query = {"datasetname": dataset, **dict(zip(corners, edges, strict=True))}
    page = pages = 1
    while page <= pages:
        asked = httpx.QueryParams({**query, "pageNumber": page})
        url = f"{_DATAFORDELER}/GetAvailableRasterFileDownloads?{asked}"
        found = json.loads(fetched(client, url))
        for file in found["availableFileDownloads"]:
            # It lists all that it has where it does not know a parameter.
            if file["dataSetName"] != dataset:
                raise DownloadError(f"{url} listed {file['dataSetName']}")
            yield f"{_DATAFORDELER}/GetRasterFile?Id={file['id']}#{file['fileName']}"
        page, pages = page + 1, found["paginationMetadata"]["totalPages"]


def _nci(folder: str, client: httpx.Client, _bounds: Bounds) -> Iterator[str]:
    """The files of a folder of the NCI, all of them."""
    page = fetched(client, f"{act.THREDDS}/catalog/{folder}/catalog.xml").decode()
    for name in re.findall(r'name="([\w-]+\.(?:las|tif))"', page):
        yield f"{act.THREDDS}/fileServer/{folder}/{name}"


def check_grid(names: Iterable[str | None]) -> None:
    """Refuse the photos and clouds ``names`` whose projection needs a grid that PROJ
    lacks here: it then takes another way, some metres off, and says nothing."""
    products = (PHOTOS.get(name or "") or CLOUDS.get(name or "") for name in names)
    if not any(product and product.crs == _BRITISH for product in products):
        return
    if not TransformerGroup("EPSG:4326", _BRITISH).best_available:
        raise DownloadError(
            f"PROJ lacks the grid of {_BRITISH}: run `uv run pyproj sync "
            "--file uk_os_OSTN15_NTv2_OSGBtoETRS`"
        )


def _by_hand(_client: httpx.Client, _bounds: Bounds) -> Iterator[str]:
    """None: a captcha guards the files, or GDAL cannot read them."""
    raise DownloadError("a site has to say which files a person saved")


def _unlisted(
    crs: str,
    link: Callable[[int, int], str],
    _client: httpx.Client,
    bounds: Bounds,
) -> Iterator[str]:
    """The ``link`` of each square of a host that does not list its files."""
    for square in sorted(_squares(crs, 1000, bounds)):
        yield link(*square)


_ATLAS, _CSRS_17, _LAEA = "EPSG:3979", "EPSG:2958", "EPSG:3035"
_LV95, _RD = "EPSG:2056", "EPSG:28992"
_UTM_30, _UTM_31 = "EPSG:25830", "EPSG:25831"
_UTM_32, _UTM_33 = "EPSG:25832", "EPSG:25833"
_LAMBERT_93, _REUNION = "EPSG:2154", "EPSG:2975"
_CANARIES = "EPSG:4083"
_EST97, _SHEET = "EPSG:3301", 5000
_LKS92 = "EPSG:3059"
_MGA_55 = "EPSG:28355"
_SWEREF = "EPSG:3006"
_TM35, _NLS_START = "EPSG:3067", 2000
_BRITISH = "EPSG:27700"
_SQUARE = r"(?P<east>\d+)[-_](?P<north>\d+)"
_PLACE = re.compile(rf"((?<=_32_)(?=.*\.tif$)|(?<=_1km_)){_SQUARE}").search
_HOBART_SQUARE = r"_(?P<east>\d{3})(?P<north>\d{4})_55_0001_0001"
_AHN_SQUARE = r"C_(?P<east>\d+)000_(?P<north>\d+)000"
PHOTOS = {
    SWISSIMAGE: Product(
        _LV95,
        rf"swissimage-dop10_(?P<year>\d+)_{_SQUARE}",
        partial(_stac, f"{_SWISSTOPO}.swissimage-dop10/items", r"_0\.1_2056\.tif$"),
    ),
    NRW: Product(
        _UTM_32,
        rf"dop10rgbi_32_{_SQUARE}_1_nw_(?P<year>\d+)",
        partial(_index, "lusat/akt/dop/dop_jp2_f10"),
    ),
    BAVARIA: Product(_UTM_32, rf"32{_SQUARE}", partial(_metalink, "dop20rgb")),
    BRANDENBURG: Product(_UTM_33, rf"dop_33{_SQUARE}", partial(_page, "dop/rgbi_tif")),
    HAMBURG: Product(
        _UTM_32,
        rf"dop20rgbi_32_{_SQUARE}_1_hh_(?P<year>\d+)",
        partial(_archived, _HAMBURG_PHOTOS),
        black=True,
    ),
    HESSE: Product(
        _UTM_32,
        rf"DOP20_32_{_SQUARE}_1_he\.jpg",
        _hessian("Luftbildinformationen/Digitale Orthophotos DOP20", "-DOP20"),
        bare=True,
    ),
    LOWER_SAXONY: Product(
        _UTM_32,
        rf"dop20rgbi_32_{_SQUARE}_2_ni_(?P<year>\d+)",
        partial(_stac, _LGLN.format("dop"), r"/dop20rgbi_[^/]+\.tif$"),
        side=2000,
        step=2,
        cut=True,
    ),
    THURINGIA: Product(
        _UTM_32, rf"dop20rgbi_32_{_SQUARE}_1_th_(?P<year>\d+)\.tif", _by_hand
    ),
    **{
        name: Product(
            _BRITISH,
            rf"{name}_(?P<year>\d{{4}})_{_SQUARE}\.tif",
            _by_hand,
            side=side,
            step=step,
        )
        for name, side, step in zip(EA, (1000, 2000), (1, 2), strict=True)
    },
    MAARUUM: Product(
        _EST97,
        rf"{_SQUARE}_(?P<year>\d{{4}})[\d_-]*$",
        partial(
            _estonia,
            "ortofoto_eesti_rgb",
            r"OF_RGB_GeoTIFF_(\d{4}[\d_-]*)\.zip",
            _SHEET,
        ),
        side=_SHEET,
        apart=True,
    ),
    LGIA: Product(
        _LKS92,
        rf"{_SQUARE}$",
        partial(
            _latvia, "ortofoto_rgb_v6/LGIA_OpenData_Ortofoto_rgb_v6_saites.txt", 2500
        ),
        side=2500,
        apart=True,
        bare=True,
    ),
    CUZK: Product(
        _UTM_33,
        rf"(?P<year>\d+)_{_SQUARE}\.jp2$",
        partial(_czechia, "OI/{0}.zip#{1}_{0}.jp2", 12, "ROK_AKTUALIZACE"),
        side=2000,
        step=2,
        bare=True,
    ),
    NLS: Product(
        _TM35,
        rf"(?P<year>\d{{4}})_{_SQUARE}\.jp2$",
        partial(
            _finland,
            "orto/normal_color_3067/ortho_all.dbf",
            # The older ones are grey, or of 1 m.
            r"\w+_v_\w+/(?P<year>\d{4})/\w+/02m/\w+/(?P<sheet>\w+)\.jp2",
            6000,
        ),
        side=6000,
        start=_NLS_START,
    ),
    GEODANMARK: Product(
        _UTM_32,
        r"(?P<year>\d{4})_1km_(?P<north>\d+)_(?P<east>\d+)\.tif",
        partial(_danish, "GeoDKO12,5cm"),
    ),
    HOBART: Product(
        _MGA_55,
        rf"GreaterHobartLiDAR2013-RGB-0_2{_HOBART_SQUARE}",
        partial(_nci, f"{_HOBART}/Imagery/Tiles_GeoTiff"),
        cut=True,
        white=True,
    ),
    **{
        name: Product(
            _SWEREF,
            # In hundreds of metres. The finer photos of some towns have a folder of
            # their own.
            rf"/(?P<year>\d{{4}})[_/][^/]+/o(?P<north>\d+)_(?P<east>\d+)_{step}_m",
            partial(
                _stac, _LANTMATERIET.format("bild"), rf"/orto/.*_{step}_m[qr]\d\d\.tif$"
            ),
            side=100 * step,
            step=step,
            # Those of 0.4 m do not say it.
            black=True,
            cut=True,
        )
        for name, step in zip(LANTMATERIET, (25, 50), strict=True)
    },
}
BEV_ALS = "bev_als"
# The projects of the height models of Canada, with the names of their files.
HRDEM = {
    "hrdem_GrandMtl": "QC-DIF_GrandMtl_MTM7_2018",
    "hrdem_VancouverIsland": "BC-Vancouver_Island_Sunshine_Coast_2018",
}
GREATER_HOBART = "GreaterHobartLiDAR2013"
REDIAM, ICGC = "rediam_2020", "icgc_2021_2023"
# The LiDAR HD of the mainland of France, and of La Réunion.
LIDAR_HD, LIDAR_HD_REUNION = "LHD_FXX", "LHD_REU"
_EDITION = r"(?P<east>\d+)_(?P<north>\d+)_\d{4}-\d\d-\d\d$"
# The heights are over the sea, as those of the USGS: LN02, DHHN2016, NAP, EH2000,
# LAS-2000,5, AHD, Bpv, RH 2000, N2000, DVR90, DHHN92 in Thuringia, EVRF2000 in Austria,
# CGVD2013 in Canada, IGN69 in France, REUN89 on La Réunion and EGM2008 in Spain.
CLOUDS = {
    "swisssurface3d": Product(
        _LV95,
        rf"swisssurface3d_(?P<year>\d+)_{_SQUARE}",
        partial(_stac, f"{_SWISSTOPO}.swisssurface3d/items", r"\.(las\.zip|laz)$"),
    ),
    "3dm_nw": Product(
        _UTM_32,
        rf"3dm_32_{_SQUARE}_1_nw",
        partial(_index, "hm/3dm_l_las/3dm_l_las"),
    ),
    "laser_by": Product(_UTM_32, _SQUARE, partial(_metalink, "laser"), bare=True),
    "als_bb": Product(_UTM_33, rf"als_33{_SQUARE}", partial(_page, "als/laz")),
    "dom1_hh": Product(
        _UTM_32,
        rf"dom1_32_{_SQUARE}_1_hh",
        partial(
            _paired,
            partial(_archived, _HAMBURG_SURFACE),
            partial(_archived, _HAMBURG_GROUND),
        ),
        models=("dom1", "dgm1"),
    ),
    "dom1_he": Product(
        _UTM_32,
        rf"dom1_32_{_SQUARE}_1_he",
        partial(
            _paired,
            _hessian("3D-Daten/Digitales Oberflächenmodell (DOM1)", " - DOM1"),
            _hessian("3D-Daten/Digitales Geländemodell (DGM1)", " - DGM1"),
        ),
        models=("dom1", "dgm1"),
    ),
    "dom1_ni": Product(
        _UTM_32,
        rf"dom1_32_{_SQUARE}_1_ni",
        partial(
            _paired,
            partial(_stac, _LGLN.format("dom"), r"\.tif$"),
            partial(_stac, _LGLN.format("dgm"), r"\.tif$"),
        ),
        models=("dom1", "dgm1"),
    ),
    # Not of the whole country before 2027.
    "AHN6": Product(
        _RD,
        rf"AHN6_(?P<year>\d+)_{_AHN_SQUARE}",
        partial(
            _unlisted,
            _RD,
            lambda x, y: f"{_AHN}/AHN6/01_LAZ/AHN6_2025_C_{x:03}000_{y:03}000.COPC.LAZ",
        ),
    ),
    "AHN5": Product(
        _RD,
        rf"AHN5_{_AHN_SQUARE}",
        partial(
            _unlisted,
            _RD,
            lambda x, y: f"{_AHN}/AHN5_KM/01_LAZ/AHN5_C_{x:03}000_{y:03}000.COPC.LAZ",
        ),
    ),
    # The flights of Estonia at the usual height, before the leaves.
    "maaruum_tava": Product(
        _EST97,
        rf"{_SQUARE}_(?P<year>\d{{4}})$",
        partial(_estonia, "lidar_laz_tava", r"(\d{4})_tava\.laz", 1000),
        bare=True,
    ),
    "lgia_las": Product(
        _LKS92,
        rf"{_SQUARE}$",
        partial(_latvia, "las/LGIA_OpenData_las_saites.txt", 1000),
        bare=True,
    ),
    # Half a point for each square metre, and more where its strips overlap.
    "nls_laser": Product(
        _TM35,
        rf"(?P<year>\d{{4}})_{_SQUARE}",
        partial(
            _finland,
            "laserkeilaus/2008_latest/2008_latest.dbf",
            r"(?P<year>\d{4})/\w+/\d/(?P<sheet>\w+)\.laz",
            3000,
        ),
        side=3000,
        start=_NLS_START,
        bare=True,
    ),
    "ea_lidar": Product(
        _BRITISH,
        rf"(?P<year>\d{{4}})_{_SQUARE}",
        partial(_england, "national_lidar_programme_point_cloud"),
        side=5000,
    ),
    "laserdata_skog": Product(
        _SWEREF,
        r"(?P<year>\d\d)\w\d+-(?P<north>\d+)_(?P<east>\d+)_25",
        partial(_stac, _LANTMATERIET.format("hojd"), r"/sls/.*\.copc\.laz$"),
        side=2500,
        step=25,
    ),
    # The service of the points answers with a 503.
    "dhm_dk": Product(
        _UTM_32,
        r"(?P<north>\d+)_(?P<east>\d+)$",
        partial(_paired, partial(_danish, "Overflade"), partial(_danish, "Terraen")),
        models=("DHM/Overflade", "DHM/Terræn"),
    ),
    act.DATASET: Product(
        act.CRS_1994,
        r"ACT2015_[48]ppm-C3-AHD_(?P<east>\d{3})(?P<north>\d{4})_55_0002_0002",
        partial(_nci, act.FOLDER),
        side=2000,
        step=2,
    ),
    GREATER_HOBART: Product(
        _MGA_55,
        rf"GreaterHobartLiDAR2013-C2-MSL{_HOBART_SQUARE}",
        partial(_nci, f"{_HOBART}/LAS/Classified_Tiles/Orthometric"),
        # Without compression.
        bare=True,
    ),
    "GTA_2023": Product(
        _CSRS_17,
        r"ON_TRCA2023_\d+_NAD83CSRS_UTMZ17_1km_E(?P<east>\d{3})0_N(?P<north>\d{4})0",
        partial(_bucket, "TRCA/GTA_2023"),
    ),
    "ON_Sudbury_UTM17_2023": Product(
        _CSRS_17,
        r"1km17(?P<east>\d{3})0(?P<north>\d{4})02023LSUDBURY",
        partial(_bucket, "ON/ON_Sudbury_UTM17_2023"),
    ),
    "Inuvik_UTM8_2021": Product(
        "EPSG:3155",
        r"(?P<east>\d{3})000_(?P<north>\d{4})000_merge",
        partial(_bucket, "NWT/Inuvik_UTM8_2021"),
    ),
    "fri_spl": Product(
        _CSRS_17,
        r"1kmZ17(?P<east>\d{3})0(?P<north>\d{4})0(?P<year>\d{4})L",
        _forest,
    ),
    **{
        name: Product(
            _ATLAS,
            r"(?P<east>-?\d+)_(?P<north>-?\d+)$",
            partial(
                _unlisted,
                _ATLAS,
                lambda x, y, file=file: f"{_HRDEM}/{file}-1m-{{}}.tif#{x}_{y}",
            ),
            models=("dsm", "dtm"),
        )
        for name, file in HRDEM.items()
    },
    BEV_ALS: Product(
        _LAEA,
        rf"{_SQUARE}$",
        partial(
            _unlisted,
            _LAEA,
            # A file has 50 km.
            lambda x, y: f"{_BEV}N{y // 50 * 50}000E{x // 50 * 50}000.tif#{x}_{y}",
        ),
        models=("DSM", "DTM"),
    ),
    # It has slopes in place of large white domes, whose points the lidar lost.
    REDIAM: Product(
        _UTM_30,
        _EDITION,
        partial(_unlisted, _UTM_30, lambda x, y: f"{_REDIAM}#{x}_{y}_{_REDIAM_DAY}"),
        models=("MDS", "MDT"),
    ),
    ICGC: Product(
        _UTM_31,
        rf"{_SQUARE}$",
        partial(_unlisted, _UTM_31, lambda x, y: f"{_ICGC}#{x}_{y}"),
        models=("superficies", "elevacions-terreny"),
    ),
    # The points that a survey made up (16, 17 and 19) are for models of the ground: as
    # tops they would be holes in the roofs over them. Those of 18 are on water, and 30
    # is noise.
    "TH-2010-2013": Product(
        _UTM_32,
        rf"las_{_SQUARE}_1_th_2010-2013\.laz",
        _by_hand,
        ground=(2, 18, 20),
        noise=(16, 17, 19, 30),
    ),
    # Made from the pictures of the photo: the lidar of Czechia has one point for some
    # four square metres, too few for its buildings.
    "dmpok_cz": Product(
        _UTM_33,
        rf"(?P<year>\d+)_{_SQUARE}$",
        partial(_czechia, "{{}}/epsg-3045/{0}.zip#{1}_{0}", 19, "rok"),
        side=2000,
        step=2,
        models=("DMPOK-TIFF", "DMR5G"),
    ),
    **{
        name: Product(crs, _EDITION, _lidar_hd, models=("MNS", "MNT"))
        for name, crs in ((LIDAR_HD, _LAMBERT_93), (LIDAR_HD_REUNION, _REUNION))
    },
    # The regions of the third coverage of Spain, which a person saves.
    **{
        name: Product(
            crs,
            rf"{name.replace('-', '_', 2)}_{_SQUARE}_H\d+_NPC\d+\.(laz|LAZ)",
            _by_hand,
            top=True,
        )
        for name, crs in (
            ("PNOA-2023-CANAR", _CANARIES),
            ("PNOA-2023-ARA", _UTM_30),
            ("PNOA-2024-MAD", _UTM_30),
            ("PNOA-2025-CLM-ESTE", _UTM_30),
            ("PNOA-2025-CYL", _UTM_30),
            ("PNOA-2024-BAL", _UTM_31),
        )
    },
}


def cloud(dataset: str) -> Product | None:
    """That of ``CLOUDS`` with the name of ``dataset``, which can end in a year."""
    return CLOUDS.get(dataset) or CLOUDS.get(dataset.partition("-")[0])
