"""The launch sites and the observatories with imagery of their own, and the ground
each one shows."""

import csv
import logging
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property

import cv2
import numpy as np
from scipy import ndimage

from space_map_data.constants.earth_sats.launch_sites import (
    LAUNCH_SITES,
    LaunchSiteSpec,
)
from space_map_data.utils.paths import SOURCES_POSITION_DIR

from .cap import NorthCap, SouthCap
from .grid import CAP_LAT, DEGREE_M, TILE, Box, shrunk
from .structures.config import (
    ALCANTARA,
    ALGONQUIN,
    ALLEGHENY,
    ALLEN_TELESCOPE_ARRAY,
    ANDERSON_MESA,
    APACHE_POINT,
    ARECIBO,
    ASIAGO,
    AUSSAGUEL,
    AWARUA,
    BERGEDORF,
    BIG_BEAR,
    BISEI,
    BOROWIEC,
    BOSQUE_ALEGRE,
    BRORFELDE,
    CALAR_ALTO,
    CALERN,
    CAMPO_IMPERATORE,
    CANBERRA_DSCC,
    CANOPUS_HILL,
    CAPE_CANAVERAL,
    CEBREROS,
    CEDUNA,
    CERRO_PACHON,
    CERRO_TOLOLO,
    CHAJNANTOR,
    CORDOBA_GROUND_STATION,
    CORDOBA_OBSERVATORY,
    CTAO_SOUTH,
    DAO_VICTORIA,
    DAVID_DUNLAP,
    DWINGELOO,
    EFFELSBERG,
    EISCAT_KIRUNA,
    EL_LEONCITO,
    EL_SAUCE,
    ENTOTO,
    ESOC,
    ESRANGE,
    ESTEC,
    EXTREMELY_LARGE_TELESCOPE,
    FIGL,
    FUCINO,
    GARCHING,
    GEO600,
    GODDARD_GEOPHYSICAL_OBSERVATORY,
    GOLDSTONE,
    GORNERGRAT,
    GREEN_BANK,
    GREENHILL,
    GUNMA_OBSERVATORY,
    HALEAKALA,
    HARVARD_COLLEGE_OBSERVATORY,
    HAUTE_PROVENCE,
    HAYSTACK,
    HIDA,
    HIGASHI_HIROSHIMA,
    HONEYSUCKLE_CREEK,
    IAR,
    INUVIK_STATION,
    IRBENE,
    ISHIGAKIJIMA,
    ISLAND_LAGOON,
    ITAPETINGA,
    JAVALAMBRE,
    JHU_APL,
    JUNGFRAUJOCH,
    KASHIMA_SPACE_TECHNOLOGY_CENTER,
    KATHERINE,
    KATSUURA,
    KIRUNA_STATION,
    KISO,
    KITT_PEAK,
    KLET,
    KOKEE_PARK,
    KOUROU,
    LA_SAGRA,
    LA_SILLA,
    LEARMONTH,
    LES_MAKES,
    LICK,
    LIGO_HANFORD,
    LIGO_LIVINGSTON,
    LINCOLN_LABORATORY_TEST_SITE,
    LISBON_OBSERVATORY,
    LLAMA,
    LOFAR,
    LOIANO,
    LOWELL,
    LOWELL_DISCOVERY_TELESCOPE,
    MADRID_DEEP_SPACE,
    MAGDALENA_RIDGE,
    MAHIA,
    MALLORCA_OBSERVATORY,
    MASSEYS,
    MATERA_OBSERVATORY,
    MAUNA_LOA,
    MAUNAKEA,
    MAURITIUS,
    MCDONALD,
    MEDICINA_OBSERVATORY,
    METSAHOVI,
    MEUDON_OBSERVATORY,
    MITAKA,
    MIZUSAWA,
    MOLONGLO,
    MONT_MEGANTIC,
    MONTSEC,
    MOPRA,
    MOREHEAD_21M,
    MOUNT_GRAHAM,
    MOUNT_JOHN,
    MOUNT_LEMMON,
    MOUNT_PLEASANT,
    MOUNT_STROMLO,
    MOUNT_WILSON,
    NANCAY,
    NAYORO_OBSERVATORY,
    NICE_OBSERVATORY,
    NISHI_HARIMA,
    NOBEYAMA,
    NOEMA,
    NORIKURA,
    NOTO_OBSERVATORY,
    NY_ALESUND,
    OAK_RIDGE,
    OKAYAMA,
    OKINAWA_STATION,
    ONDREJOV,
    ONSALA,
    OWENS_VALLEY,
    PALOMAR,
    PARANAL,
    PARI,
    PARIS_OBSERVATORY,
    PARKES,
    PAUL_WILD,
    PIC_DU_MIDI,
    PICO_DOS_DIAS,
    PIERRE_AUGER,
    PINO_TORINESE,
    REDU,
    ROQUE_DE_LOS_MUCHACHOS,
    SAGAMIHARA,
    SAN_MARCO,
    SANTIAGO_PELDEHUE,
    SARDINIA_RADIO_TELESCOPE,
    SAUVERNY,
    SERRA_LA_NAVE,
    SIDING_SPRING,
    SIERRA_NEVADA,
    SNOLAB,
    SODANKYLA,
    SONEAR,
    STARBASE,
    STOCKERT,
    TABLE_MOUNTAIN,
    TAKAHAGI,
    TANEGASHIMA,
    TARTU_OBSERVATORY,
    TAUTENBURG,
    TEIDE,
    TELEGRAFENBERG,
    TELESCOPE_ARRAY,
    TIRA,
    TORUN,
    TUORLA,
    UCCLE,
    UCHINOURA,
    URANIBORG,
    USNO_FLAGSTAFF,
    USNO_WASHINGTON,
    USUDA,
    VERA_IRIKI,
    VERA_ISHIGAKIJIMA,
    VERA_OGASAWARA,
    VIENNA_OBSERVATORY,
    VILLAFRANCA,
    VIRGO,
    VISNJAN,
    VLA,
    VLBA_BREWSTER,
    VLBA_FORT_DAVIS,
    VLBA_HANCOCK,
    VLBA_LOS_ALAMOS,
    VLBA_NORTH_LIBERTY,
    VLBA_PIE_TOWN,
    VLBA_ST_CROIX,
    WALLOPS,
    WARKWORTH,
    WEILHEIM_RAISTING,
    WENDELSTEIN,
    WESTERBORK,
    WETTZELL,
    WHIPPLE,
    WHITE_SANDS_GROUND_TERMINAL,
    YEBES,
    YERKES,
    ZIMMERWALD,
    Structures,
)

log = logging.getLogger(__name__)

# Levels of the two patches of a site, and the last levels of the map that
# show them.
WIDE_LEVELS = (10, 11)
PHOTO_LEVEL = 12
MAP_LEVELS = 3
# The first level of a photo on the ground of another site. It must not share a
# tile with the photo there.
HOSTED_LEVEL = 13
# The level the photo is matched and cut at.
WORK_LEVEL = 13
# The photo is cut to tiles in blocks of one tile of this level.
BLOCK_LEVEL = 14

# Ground that Sentinel-2 shows past each pad.
_WIDE_KM = 25.0
# The photo goes this far from a pad, always shows this much around it, and
# stops this far off the shore.
_NEAR_KM, _MUST_KM, _SEA_KM = 3.0, 1.5, 1.0
# Tiles of the first level of the 10 m patch. Every step holds a season of a
# site in memory: Wallops has 42, and needs 12 GB.
_MAX_TILES = 64
# Pads that GCAT places worse than this are left out.
_PAD_ERROR_DEG = 0.01

# Collections of photos: `aerial` says what each is. LINZ has one for each region.
LINZ = "hawkes-bay", "mackenzie", "auckland", "invercargill"
GSI, ACT = "nendophoto", "ACT_Aerial_Imagery_202512"
NSW, TASMANIA = "nsw-imagery", "thelist-aerialphoto"
HOBART = "GreaterHobartLiDAR2013-RGB"
NAIP_HAWAII = "HI_NAIP_2021_9668"
# The part of the survey of the coasts that has the south of Texas.
NGS = "GC2601a"
# The layers of a year, and the newest photos: those of a year can be there alone.
PNOA, PNOA_NEWEST = "PNOA", "PNOA-MA"
BD_ORTHO = "bd-ortho"
# With the first year of its near infrared.
SWISSIMAGE, _SWISS_INFRARED = "swissimage-dop10", 2026
NRW, BAVARIA, BRANDENBURG = "dop10-nw", "dop20-by", "dop20-bb"
HAMBURG, HESSE, LOWER_SAXONY = "dop20-hh", "dop20-he", "dop20-ni"
THURINGIA = "TH-DOP20"
# The flights of Austria: the day that the BEV published each, and its number.
BEV = {"bev-2023250": "20240625/2023250", "bev-2024460": "20250415/2024460"}
# The Netherlands' finer one, Wallonia's of a spring, and Flanders' of a summer.
ORTHO_HR, PRINTEMPS, OMZ = "orthoHR", "ortho-printemps", "OMZ"
ESTRIE = "geomont-estrie"
# With the last year of its near infrared.
MAARUUM, _ESTONIAN_INFRARED = "maaruum-ortofoto", 2024
# The sixth cycle, the last that is open.
LGIA = "lgia-ortofoto-6"
GUGIK = "ortofoto-pl"
CUZK = "ortofoto-cz"
GEODANMARK = "geodanmark-ortofoto"
NLS = "nls-ortokuva"
# The Environment Agency's, with near infrared and without. Its files are in a format
# that needs a program of its own: a person saves them as TIFF, in the British grid.
EA = {"ea-rgbn": 0.2, "ea-rgb": 0.4}
GNWT = "gnwt-airphoto"
# With the ground size of its pixels: the wide one is for where few people live.
LANTMATERIET = {"ortofoto-se-16": 0.16, "ortofoto-se-40": 0.4}
DGT, TUSCANY = "dgt-ortofotos", "toscana-ofc"
# The start of the names of the scenes of a satellite: its day, path and row follow,
# and its level where that is not L4.
WPM = "cbers-4a-wpm"
AGEA, BASILICATA = "ortofoto-agea", "ortofoto-basilicata"
IGN_ARGENTINA = "ortomosaico-ign-ar"
DGU = "dof5-hr"
# What `counts` reads: the pass of a satellite and its zone follow the first.
EARTHVIEW, MACS = "earthview", "macs-bayelva"
IGN_CORDOBA = "ortomosaico-ign-ar-gran-cordoba"
# The projects of Ontario, with the years of the service that has each.
ONTARIO = {
    "ALGONQUIN2015": "2013to2017",
    "COOP2021": "2018to2022",
    "SCOOP2023": "2023to2027",
}
# The finest level that the edge of the water is read at.
_EDGE_LEVEL = 15


@dataclass(frozen=True)
class Photo:
    """An aerial photo of a site: a year of a collection, which `aerial` knows
    how to read."""

    collection: str
    # The first, for a collection of a southern summer.
    year: int
    # Finest level of its tiles, and the ground size of its pixels.
    level: int
    metres: float
    # Quarters of the year that it can be from.
    seasons: tuple[str, ...]
    source: str
    organisation: str
    license: str
    attribution: str
    # The names of its files where no code can fetch or read them: a person saves them.
    saved: tuple[str, ...] = ()

    @property
    def has_infrared(self) -> bool:
        if self.collection == SWISSIMAGE:
            return self.year >= _SWISS_INFRARED
        if self.collection == MAARUUM:
            return self.year <= _ESTONIAN_INFRARED
        spain, australia = (PNOA, PNOA_NEWEST), (ACT, NSW, TASMANIA, HOBART)
        north = NLS, GNWT, "ea-rgb"
        central = ESTRIE, BAVARIA, HESSE, CUZK, *BEV
        south = AGEA, BASILICATA, IGN_ARGENTINA, IGN_CORDOBA, DGU
        others = (GSI, NGS, *central, *spain, *australia, *north, *south)
        return self.collection not in others

    @property
    def edge_level(self) -> int:
        """The level that says where the edge of its water is."""
        return min(_EDGE_LEVEL, self.level)


@dataclass(frozen=True)
class ImagerySite:
    slug: str
    name: str
    # Its pads, and what else it shows: longitude, latitude.
    places: tuple[tuple[float, float], ...]
    photo: Photo | None = None
    # Only on ground that the photo shows.
    structures: Structures | None = None
    # The photo of the other years, where that is of another collection.
    others: Photo | None = None
    # The slug and the places of the site whose 10 m patch has its ground: it has
    # none itself.
    host: str | None = None
    ground: tuple[tuple[float, float], ...] = ()
    # The places of a site whose 10 m patch has some tiles that its own then lacks.
    beside: tuple[tuple[float, float], ...] = ()
    # How far the photo goes from a place, where that is less than usual.
    near_km: float | None = None
    # Those of its places that the photo is around, where that is not all of them.
    shown: tuple[tuple[float, float], ...] = ()
    # Whether its ground is as dark as water: black lava, and the shade of cliffs.
    lava: bool = False
    # Whether its shade is so wide and deep that Sentinel-2 has it below zero.
    cliffs: bool = False
    # The quarters, as "Q3", whose mosaic is mostly cloud or polar night: they have
    # the ground of the one before.
    cloudy: tuple[str, ...] = ()

    @property
    def wide_id(self) -> str:
        """The id of its 10 m patch. That of its photo is its slug."""
        return f"{self.slug}-10m"

    @property
    def ids(self) -> list[str]:
        """Those of its patches."""
        return [self.slug] if self.host else [self.wide_id, self.slug]

    @property
    def first_level(self) -> int:
        """The first level of its photo."""
        return HOSTED_LEVEL if self.host else PHOTO_LEVEL


def _naip(
    year: int,
    level: int,
    metres: float,
    seasons: tuple[str, ...],
    collection: str = "naip",
) -> Photo:
    return Photo(
        collection=collection,
        year=year,
        level=level,
        metres=metres,
        seasons=seasons,
        source="https://naip-usdaonline.hub.arcgis.com/",
        organisation="USDA",
        license="Public domain",
        attribution=f"Imagery: USDA Farm Service Agency, NAIP {year}.",
    )


def _linz(
    region: str, year: int, metres: float, seasons: tuple[str, ...], licensor: str
) -> Photo:
    return Photo(
        collection=region,
        year=year,
        level=16,
        metres=metres,
        seasons=seasons,
        source="https://data.linz.govt.nz/data/category/aerial-photos/",
        organisation="LINZ",
        license="CC BY 4.0",
        attribution=f"Sourced from the LINZ Data Service and licensed by {licensor} "
        "for re-use under the Creative Commons Attribution 4.0 International "
        "licence. Colours changed.",
    )


def _gsi(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=GSI,
        year=year,
        # The last zoom of the tiles is 0.5 m there.
        level=15,
        metres=0.6,
        seasons=seasons,
        source="https://maps.gsi.go.jp/development/ichiran.html",
        organisation="GSI",
        license="PDL 1.0",
        attribution="Source: website of the Geospatial Information Authority of "
        f"Japan, aerial photos of {year}. Edited by Space Map.",
    )


def _pnoa(
    year: int, metres: float, seasons: tuple[str, ...], collection: str = PNOA
) -> Photo:
    return Photo(
        collection=collection,
        year=year,
        level=16,
        metres=metres,
        seasons=seasons,
        source="https://pnoa.ign.es/",
        organisation="IGN",
        license="CC BY 4.0",
        # The words that the IGN asks for on derived works.
        attribution=f"Obra derivada de PNOA {year} CC-BY 4.0 scne.es.",
    )


def _bd_ortho(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=BD_ORTHO,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://geoservices.ign.fr/bdortho",
        organisation="IGN France",
        license="Licence Ouverte 2.0",
        # The licence asks for the source and its date.
        attribution=f"Imagery: IGN, BD ORTHO® {year}. Edited by Space Map.",
    )


def _swissimage(year: int, metres: float, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=SWISSIMAGE,
        year=year,
        level=16,
        # 0.25 over the Alps, though its files have pixels of 0.1 there too.
        metres=metres,
        seasons=seasons,
        source="https://www.swisstopo.admin.ch/en/orthoimage-swissimage-10",
        organisation="swisstopo",
        license="OGD swisstopo",
        attribution=f"Imagery: ©swisstopo, SWISSIMAGE {year}. Edited by Space Map.",
    )


def _nrw(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=NRW,
        year=year,
        level=16,
        metres=0.1,
        seasons=seasons,
        source="https://www.opengeodata.nrw.de/produkte/geobasis/lusat/akt/dop/",
        organisation="Geobasis NRW",
        license="dl-de/zero-2-0",
        attribution=f"Imagery: Geobasis NRW, {year}. Edited by Space Map.",
    )


def _bavaria(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=BAVARIA,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://geodaten.bayern.de/opengeodata/OpenDataDetail.html?pn=dop20rgb",
        organisation="Bayerische Vermessungsverwaltung",
        license="CC BY 4.0",
        attribution="Imagery: Bayerische Vermessungsverwaltung – "
        f"www.geodaten.bayern.de, {year}. Edited by Space Map.",
    )


def _brandenburg(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=BRANDENBURG,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://data.geobasis-bb.de/geobasis/daten/dop/",
        organisation="GeoBasis-DE/LGB",
        license="dl-de/by-2-0",
        attribution=f"Imagery: © GeoBasis-DE/LGB, dl-de/by-2-0, {year}. Edited by "
        "Space Map.",
    )


def _hamburg(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=HAMBURG,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://suche.transparenz.hamburg.de/dataset/luftbilder-hamburg-dop-zeitreihe-belaubt5",
        organisation="LGV Hamburg",
        license="dl-de/by-2-0",
        attribution="Imagery: Freie und Hansestadt Hamburg, Landesbetrieb "
        f"Geoinformation und Vermessung (LGV), dl-de/by-2-0, {year}. Edited by Space "
        "Map.",
    )


def _hesse(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=HESSE,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://gds.hessen.de/",
        organisation="HVBG",
        license="dl-de/zero-2-0",
        attribution="Imagery: Hessische Verwaltung für Bodenmanagement und "
        f"Geoinformation (HVBG), {year}. Edited by Space Map.",
    )


def _lower_saxony(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=LOWER_SAXONY,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://ni-lgln-opengeodata.hub.arcgis.com/",
        organisation="LGLN",
        license="CC BY 4.0",
        # The second is the year of the download, which the terms ask for.
        attribution=f"Imagery of {year}: © GeoBasis-DE/LGLN 2026. Edited by Space Map.",
    )


def _thuringia(year: int, seasons: tuple[str, ...], saved: tuple[str, ...]) -> Photo:
    return Photo(
        collection=THURINGIA,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://geoportal.thueringen.de/gdi-th/download-offene-geodaten",
        organisation="GDI-Th",
        license="CC BY 4.0",
        # The words that the terms ask for.
        attribution=f"Imagery of {year}: © GDI-Th / CC BY 4.0. Edited by Space Map.",
        saved=saved,
    )


def _bev(flight: str, year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=flight,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://data.bev.gv.at/",
        organisation="BEV",
        license="CC BY 4.0",
        attribution="Imagery: © Bundesamt für Eich- und Vermessungswesen (BEV), "
        f"{year}. Edited by Space Map.",
    )


def _ortho_hr(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=ORTHO_HR,
        year=year,
        level=16,
        metres=0.08,
        seasons=seasons,
        source="https://www.beeldmateriaal.nl/dataroom",
        organisation="Beeldmateriaal Nederland",
        license="CC BY 4.0",
        attribution=f"Imagery: beeldmateriaal.nl, {year}. Edited by Space Map.",
    )


def _printemps(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=PRINTEMPS,
        year=year,
        level=16,
        metres=0.25,
        seasons=seasons,
        source="https://geoportail.wallonie.be/",
        organisation="SPW",
        license="CC BY 4.0",
        attribution="Imagery: Service public de Wallonie (SPW), Orthophotos "
        f"{year} Printemps. Edited by Space Map.",
    )


def _omz(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=OMZ,
        year=year,
        level=16,
        metres=0.4,
        seasons=seasons,
        source="https://www.vlaanderen.be/datavindplaats",
        organisation="Digitaal Vlaanderen",
        license="Modellicentie Gratis Hergebruik v1.0",
        # The words that the record of the data asks for.
        attribution=f"Bron: Luchtopnamen Digitaal Vlaanderen, {year}. "
        "Edited by Space Map.",
    )


def _maaruum(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=MAARUUM,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://geoportaal.maaruum.ee/eng/spatial-data/orthophotos-p662.html",
        organisation="Maa- ja Ruumiamet",
        license="Estonian open data licence",
        # The licence asks for the title, the year, its owner and its own address.
        attribution=f"Imagery: orthophoto {year}, Republic of Estonia Land and Spatial "
        "Development Board (geoportaal.maaruum.ee/opendata-licence). Edited by Space "
        "Map.",
    )


def _lgia(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=LGIA,
        # From 2016 to 2018, by the part of the country.
        year=year,
        level=16,
        metres=0.25,
        seasons=seasons,
        source="https://www.lgia.gov.lv/en/6-cikla-2016-2018-gads-ortofotokartes",
        organisation="LĢIA",
        license="CC BY 4.0",
        attribution="Imagery: © Latvian Geospatial Information Agency (LĢIA), "
        f"orthophoto maps of the 6th cycle, {year}. Edited by Space Map.",
    )


def _gugik(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=GUGIK,
        year=year,
        level=16,
        metres=0.25,
        seasons=seasons,
        source="https://www.geoportal.gov.pl/pl/dane/ortofotomapa-orto/",
        organisation="GUGiK",
        license="Open data",
        # The rules of the portal ask for the source.
        attribution=f"Imagery: GUGiK, geoportal.gov.pl, {year}. Edited by Space Map.",
    )


def _cuzk(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=CUZK,
        year=year,
        level=16,
        metres=0.125,
        seasons=seasons,
        source="https://geoportal.cuzk.gov.cz/",
        organisation="ČÚZK",
        license="CC BY 4.0",
        # The terms ask for the name and the year, and for a word on changes.
        attribution=f"Imagery: ČÚZK, {year}. Edited by Space Map.",
    )


def _lantmateriet(
    year: int, seasons: tuple[str, ...], collection: str = "ortofoto-se-16"
) -> Photo:
    return Photo(
        collection=collection,
        year=year,
        level=16,
        metres=LANTMATERIET[collection],
        seasons=seasons,
        source="https://www.lantmateriet.se/sv/geodata/vara-produkter/produktlista/"
        "ortofoto-nedladdning/",
        organisation="Lantmäteriet",
        license="CC BY 4.0",
        # The terms ask for the name of the product and a word on changes.
        attribution=f"Imagery: Ortofoto Nedladdning, {year}, ©Lantmäteriet, CC BY 4.0. "
        "Edited by Space Map.",
    )


def _geodanmark(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=GEODANMARK,
        year=year,
        level=16,
        metres=0.125,
        seasons=seasons,
        # The terms ask for a link to them.
        source="https://www.geodanmark.dk/home/vejledninger/vilkaar-for-data-anvendelse/",
        organisation="GeoDanmark",
        license="CC BY 4.0",
        # The name as the terms write it.
        attribution=f"Imagery: @geodanmark, Ortofoto forår, {year}, CC BY 4.0. Edited by "
        "Space Map.",
    )


def _nls(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=NLS,
        year=year,
        level=16,
        metres=0.5,
        seasons=seasons,
        source="https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/"
        "datasets-and-interfaces/product-descriptions/orthophotos",
        organisation="NLS Finland",
        license="CC BY 4.0",
        # The licence asks for the name of the product and the time of the delivery.
        attribution="Imagery: contains data from the National Land Survey of Finland "
        f"orthophotos {year}, delivered 01/2027, CC BY 4.0. Edited by Space Map.",
    )


def _ea(
    collection: str, year: int, seasons: tuple[str, ...], saved: tuple[str, ...]
) -> Photo:
    return Photo(
        collection=collection,
        year=year,
        level=16,
        metres=EA[collection],
        seasons=seasons,
        source="https://ckan.publishing.service.gov.uk/dataset/"
        "vertical-aerial-photography",
        organisation="Environment Agency",
        license="OGL v3.0",
        # The words that the publisher asks for.
        attribution=f"Imagery of {year}: © Environment Agency copyright and/or "
        "database right 2022. All rights reserved. Edited by Space Map.",
        saved=saved,
    )


def _dgt(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=DGT,
        year=year,
        level=16,
        metres=0.25,
        seasons=seasons,
        source="https://dados.gov.pt/en/datasets/"
        f"ortofotos-25-cm-portugal-continental-{year}/",
        organisation="DGT",
        license="CC BY 4.0",
        # The words that the DGT asks for.
        attribution="Fonte: Direção-Geral do Território (DGT), Ortofotos 25 cm, "
        f"{year}, CC BY 4.0. Edited by Space Map.",
    )


def _tuscany(year: int, seasons: tuple[str, ...]) -> Photo:
    """That of the winter after the summer of ``year``."""
    return Photo(
        collection=TUSCANY,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://www502.regione.toscana.it/geoscopio/cartoteca.html",
        organisation="Regione Toscana",
        license="CC BY 4.0",
        # The words that the region asks for.
        attribution=f"Fonte dei dati: ortofoto {year}/{year + 1} - Regione Toscana - "
        "Base Informativa Territoriale regionale, art. 55 della L.R. 65/2014. "
        "CC BY 4.0. Edited by Space Map.",
    )


def _wpm(scene: str, seasons: tuple[str, ...], level: str = "L4") -> Photo:
    """A scene by its day, path and row. INPE has placed those of ``level`` L4 with
    points on the ground."""
    return Photo(
        collection=f"{WPM}-{scene}" + ("" if level == "L4" else f"_{level}"),
        year=int(scene[:4]),
        # Finer than the scene: outlines and trees are read a level under the photo.
        level=15,
        metres=2,
        seasons=seasons,
        source=f"https://data.inpe.br/stac/browser/collections/CB4A-WPM-{level}-DN-1",
        organisation="INPE",
        license="CC BY 4.0",
        attribution=f"Imagery: CBERS-4A/WPM, INPE, CC BY 4.0, {scene[:4]}. Edited by "
        "Space Map.",
    )


def _earthview(scene: str, seasons: tuple[str, ...]) -> Photo:
    """A pass by its day, time, satellite and zone."""
    return Photo(
        collection=f"{EARTHVIEW}-{scene}",
        year=int(scene[:4]),
        level=16,
        metres=1,
        seasons=seasons,
        source="https://satellogic-earthview.s3.us-west-2.amazonaws.com/index.html",
        organisation="Satellogic",
        license="CC BY 4.0",
        attribution=f"Imagery: Satellogic EarthView, CC BY 4.0, {scene[:4]}. Edited by "
        "Space Map.",
    )


_MACS_2020 = Photo(
    collection=MACS,
    year=2020,
    level=16,
    metres=0.1,
    seasons=("Q3",),
    source="https://doi.org/10.1594/PANGAEA.972779",
    organisation="AWI / DLR",
    license="CC BY 4.0",
    attribution="Imagery: Hammar et al. (2024), PANGAEA, doi.org/10.1594/PANGAEA.972779, "
    "CC BY 4.0, flown in 2020. Edited by Space Map.",
)


def _agea(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=AGEA,
        year=year,
        level=16,
        # The last zoom of the tiles is 0.45 m there.
        metres=0.45,
        seasons=seasons,
        source="https://geoportale.agea.gov.it/",
        organisation="AGEA",
        license="CC BY 4.0",
        attribution=f"Imagery: © AGEA, ortofoto {year}, CC BY 4.0. Edited by Space Map.",
    )


_BASILICATA_2013 = Photo(
    collection=BASILICATA,
    year=2013,
    level=16,
    metres=0.2,
    seasons=("Q2", "Q3"),
    source="https://rsdi.regione.basilicata.it/",
    organisation="Regione Basilicata",
    license="IODL 2.0",
    attribution="Imagery: Regione Basilicata, Ortofoto 2013, IODL 2.0. Edited by Space "
    "Map.",
)


# The west of Croatia, flown in 2020. Those of 2022 and 2024 have a mark on them.
_DGU_2020 = Photo(
    collection=DGU,
    year=2020,
    level=16,
    metres=0.5,
    # Nobody says the day.
    seasons=("Q2", "Q3"),
    source="https://geoportal.dgu.hr/",
    organisation="DGU",
    license="Otvorena dozvola",
    attribution="Imagery: Državna geodetska uprava, Digitalni ortofoto 2020, Otvorena "
    "dozvola (data.gov.hr/otvorena-dozvola). Edited by Space Map.",
)


_MALARGUE_2014 = Photo(
    collection=IGN_ARGENTINA,
    year=2014,
    level=16,
    metres=0.5,
    # Nobody says the day: the poplars are yellow.
    seasons=("Q2",),
    source="https://www.ign.gob.ar/",
    organisation="IGN Argentina",
    license="Ley 27.275",
    attribution="Fuente: Instituto Geográfico Nacional de la República Argentina, 2014. "
    "Edited by Space Map.",
)


_GRAN_CORDOBA_2016 = replace(
    _MALARGUE_2014,
    collection=IGN_CORDOBA,
    year=2016,
    metres=0.2,
    # Nobody says the day: the jacarandas are in bloom.
    seasons=("Q4",),
    attribution="Fuente: Instituto Geográfico Nacional de la República Argentina, 2016. "
    "Edited by Space Map.",
)


def _ontario(project: str, year: int, metres: float, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=project,
        year=year,
        level=16,
        metres=metres,
        seasons=seasons,
        source="https://data.ontario.ca/dataset/open-ontario-imagery",
        organisation="Ontario MNR",
        license="OGL-Ontario 1.0",
        # The words that the ministry asks for.
        attribution="Imagery: Data provided by the Ontario Ministry of Natural "
        f"Resources © Kings Printer for Ontario, {year}. Licensed under the Ontario "
        "Open Government Licence. Edited by Space Map.",
    )


def _gnwt(year: int, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=GNWT,
        year=year,
        level=16,
        metres=0.2,
        seasons=seasons,
        source="https://www.image.geomatics.gov.nt.ca/arcgis/rest/services/Mosaics/"
        "NWTCG_AirPhoto_External_Referenced/ImageServer",
        organisation="GNWT",
        license="OGL-Northwest Territories 1.0",
        # The words that the licence asks for.
        attribution="Imagery: Government of the Northwest Territories, "
        f"{year}. Contains information licensed under the Open Government Licence – "
        "Northwest Territories. Edited by Space Map.",
    )


_ESTRIE_2023 = Photo(
    collection=ESTRIE,
    year=2023,
    level=16,
    metres=0.2,
    seasons=("Q2",),
    source="https://www.donneesquebec.ca/recherche/dataset/"
    "geomont-orthophotographies-2023-region-de-l-estrie",
    organisation="Géomont",
    license="CC BY 4.0",
    attribution="Imagery: © Géomont, 2023. Edited by Space Map.",
)


_ACT_2025 = Photo(
    collection=ACT,
    year=2025,
    level=16,
    metres=0.075,
    seasons=("Q4",),
    source="https://www.actmapi.act.gov.au/",
    organisation="ACT Government",
    license="CC BY 4.0",
    # The words that the ACT asks for, with the holders that its licence names.
    attribution="Imagery: “ACT Aerial Imagery 202512” from ACTmapi ©Australian "
    "Capital Territory and Aerometrex. Edited by Space Map.",
)


_HOBART_2013 = Photo(
    collection=HOBART,
    year=2013,
    level=16,
    metres=0.2,
    seasons=("Q1",),
    source="https://thredds.nci.org.au/thredds/catalog/rr1/Elevation/http/"
    "Tasmania_LIDAR_2013/catalog.html",
    organisation="Geoscience Australia",
    license="CC BY 4.0",
    attribution="Imagery of 2013: © Commonwealth of Australia (Geoscience Australia) "
    "2014, CC BY 4.0. Edited by Space Map.",
)


def _nsw(year: int, metres: float, seasons: tuple[str, ...]) -> Photo:
    return Photo(
        collection=NSW,
        year=year,
        level=16,
        metres=metres,
        seasons=seasons,
        source="https://data.nsw.gov.au/data/dataset/nsw-imagery",
        organisation="NSW Government",
        license="CC BY 4.0",
        attribution="Imagery: © State of New South Wales (Department of Customer "
        f"Service), {year}, CC BY 4.0. Edited by Space Map.",
    )


def _tasmania(year: int, seasons: tuple[str, ...]) -> Photo:
    """That of the summer from ``year`` to the next one."""
    return Photo(
        collection=TASMANIA,
        year=year,
        level=16,
        metres=0.44,
        seasons=seasons,
        source="https://www.thelist.tas.gov.au/",
        organisation="State of Tasmania",
        license="CC BY 3.0 AU",
        attribution=f"Imagery: the LIST, {year}/{year + 1}, © State of Tasmania, "
        "CC BY 3.0 AU. Edited by Space Map.",
    )


_NGS_2026 = Photo(
    collection=NGS,
    # The host gives no day. The files are of 26 February.
    year=2026,
    level=16,
    metres=0.3,
    seasons=("Q1",),
    source="https://storms.ngs.noaa.gov/",
    organisation="NOAA",
    license="Public domain",
    attribution="Imagery: NOAA National Geodetic Survey, 2026. Edited by Space Map.",
)


@dataclass(frozen=True)
class _Pictured:
    """What the launch range alone does not say of a site with a photo."""

    name: str
    photo: Photo
    also: tuple[tuple[float, float], ...] = ()
    structures: Structures | None = None
    others: Photo | None = None
    near_km: float | None = None
    shown: tuple[tuple[float, float], ...] = ()


# GCAT has them under another code of the same range.
_SLC_6, _SLC_8 = (-120.6269, 34.5813), (-120.6324, 34.5764)

_PICTURED = {
    "cape-canaveral": _Pictured(
        "Cape Canaveral",
        _naip(2025, 16, 0.3, ("Q2", "Q3")),
        # The Vehicle Assembly Building: rockets roll out from it.
        also=((-80.6509, 28.5861),),
        structures=CAPE_CANAVERAL,
    ),
    "wallops": _Pictured(
        "Wallops Island", _naip(2025, 16, 0.3, ("Q2",)), structures=WALLOPS
    ),
    "alcantara": _Pictured(
        "Alcântara Launch Center",
        _wpm("20241217_205_116", ("Q4",), level="L2"),
        structures=ALCANTARA,
    ),
    "kourou": _Pictured(
        "Europe's Spaceport",
        _wpm("20230906_218_106", ("Q3",), level="L2"),
        # The station Diane of ESA, on the ground of the photo.
        also=((-52.8047, 5.25144),),
        structures=KOUROU,
    ),
    "starbase": _Pictured(
        "Starbase",
        _NGS_2026,
        # The factory, down the road from the pads.
        also=((-97.187, 25.988),),
        structures=STARBASE,
        others=_naip(2024, 16, 0.6, ("Q4",)),
    ),
    "mahia": _Pictured(
        "Rocket Lab Launch Base",
        _linz("hawkes-bay", 2025, 0.2, ("Q4", "Q1"), "Hawke's Bay Regional Council"),
        structures=MAHIA,
        others=_linz(
            "hawkes-bay",
            2023,
            0.25,
            ("Q1", "Q4"),
            "the National Institute of Water and Atmospheric Research",
        ),
    ),
    "tanegashima": _Pictured(
        "Tanegashima Space Center",
        _gsi(2025, ("Q3", "Q4")),
        structures=TANEGASHIMA,
    ),
    "uchinoura": _Pictured(
        "Uchinoura Space Center", _gsi(2020, ("Q4",)), structures=UCHINOURA
    ),
    "san-marco": _Pictured(
        "San Marco Launch Platform",
        _wpm("20250226_098_117", ("Q1",), level="L2"),
        # The ground station on the shore.
        also=((40.1946, -2.9958),),
        structures=SAN_MARCO,
    ),
    # Not Space Port Kii: the last photo of it is from before it was built.
}

# Sites without a pad of GCAT. One whose ground is on the 10 m tiles of another site
# names that one, which comes first, as its ``host``: `_placed` says what they share.
_WITHOUT_PAD = (
    ImagerySite(
        "masseys",
        "Massey's Test Site",
        ((-97.249, 25.9515),),
        _naip(2024, 16, 0.6, ("Q4",)),
        MASSEYS,
        host="starbase",
        near_km=1.8,
    ),
    ImagerySite(
        "kitt-peak",
        "Kitt Peak National Observatory",
        (
            # Mayall, WIYN and McMath-Pierce, then the 12 m dish, MDM and the VLBA.
            (-111.60004, 31.96403),
            (-111.60072, 31.95806),
            (-111.59500, 31.95840),
            (-111.61484, 31.95329),
            (-111.61589, 31.95157),
            (-111.61243, 31.95631),
        ),
        _naip(2023, 16, 0.3, ("Q2",)),
        KITT_PEAK,
    ),
    ImagerySite(
        "maunakea",
        "Maunakea Observatories",
        (
            # Keck, Subaru, the SMA, JCMT, CFHT, Gemini North and UKIRT, then the
            # VLBA.
            (-155.47441, 19.8263),
            (-155.47611, 19.82556),
            (-155.478, 19.8243),
            (-155.47705, 19.82286),
            (-155.46889, 19.82528),
            (-155.46906, 19.82381),
            (-155.47069, 19.8225),
            (-155.4555, 19.80138),
        ),
        _naip(2022, 16, 0.6, ("Q4",), NAIP_HAWAII),
        MAUNAKEA,
        lava=True,
    ),
    ImagerySite(
        "haleakala",
        "Haleakalā Observatories",
        (
            # The Inouye, AEOS, Faulkes North and Pan-STARRS.
            (-156.25625, 20.70678),
            (-156.257, 20.7082),
            (-156.25753, 20.707),
            (-156.25589, 20.70732),
        ),
        _naip(2022, 16, 0.6, ("Q1",), NAIP_HAWAII),
        HALEAKALA,
        lava=True,
    ),
    ImagerySite(
        "palomar",
        "Palomar Observatory",
        (
            # Hale, Samuel Oschin and the 60-inch, then the interferometer.
            (-116.86489, 33.35628),
            (-116.85978, 33.35731),
            (-116.85975, 33.34839),
            (-116.86400, 33.35710),
        ),
        _naip(2022, 16, 0.6, ("Q2",)),
        PALOMAR,
    ),
    ImagerySite(
        "mount-wilson",
        "Mount Wilson Observatory",
        (
            # Hooker, the 60-inch and the 150-foot tower, then the Snow and the
            # Infrared Spatial Interferometer.
            (-118.05714, 34.22585),
            (-118.05747, 34.22458),
            (-118.05866, 34.22449),
            (-118.05862, 34.22399),
            (-118.05634, 34.22499),
        ),
        _naip(2022, 16, 0.6, ("Q2",)),
        MOUNT_WILSON,
        cliffs=True,
    ),
    ImagerySite(
        "lick",
        "Lick Observatory",
        (
            # Shane, the 36-inch refractor and the Nickel, then the Crossley, the
            # Automated Planet Finder and KAIT.
            (-121.63714, 37.34304),
            (-121.64300, 37.34110),
            (-121.64287, 37.34173),
            (-121.64426, 37.33824),
            (-121.63826, 37.34254),
            (-121.63482, 37.34334),
        ),
        _naip(2024, 16, 0.6, ("Q2",)),
        LICK,
    ),
    ImagerySite(
        "mcdonald",
        "McDonald Observatory",
        (
            # Hobby-Eberly, Harlan J. Smith and Otto Struve, then the laser station.
            (-104.01474, 30.68141),
            (-104.02201, 30.67175),
            (-104.02279, 30.67152),
            (-104.02358, 30.68047),
        ),
        _naip(2024, 16, 0.6, ("Q4",)),
        MCDONALD,
    ),
    ImagerySite(
        "apache-point",
        "Apache Point and Sunspot observatories",
        (
            # The 3.5 m and the Sloan, then the Dunn and the Evans at Sunspot.
            (-105.82041, 32.78034),
            (-105.82037, 32.77957),
            (-105.82053, 32.78730),
            (-105.81929, 32.78670),
        ),
        _naip(2024, 16, 0.3, ("Q2",)),
        APACHE_POINT,
    ),
    ImagerySite(
        "roque-de-los-muchachos",
        "Roque de los Muchachos Observatory",
        (
            # GTC, Galileo, the Nordic one, Herschel and Newton, then the
            # Cherenkov telescopes.
            (-17.89203, 28.75661),
            (-17.88814, 28.75400),
            (-17.88508, 28.75728),
            (-17.88174, 28.76066),
            (-17.87750, 28.76222),
            (-17.89150, 28.76156),
        ),
        _pnoa(2024, 0.2, ("Q2",)),
        ROQUE_DE_LOS_MUCHACHOS,
        lava=True,
        cliffs=True,
    ),
    ImagerySite(
        "teide",
        "Teide Observatory",
        (
            # GREGOR, THEMIS, the ground station of ESA, and the Two-meter Twin.
            (-16.51072, 28.30180),
            (-16.50883, 28.30336),
            (-16.51183, 28.30100),
            (-16.50956, 28.29878),
        ),
        _pnoa(2024, 0.2, ("Q1",)),
        TEIDE,
        lava=True,
    ),
    ImagerySite(
        "green-bank",
        "Green Bank Observatory",
        (
            # The 100 m, the 43 m, the three of 26 m, and the visitor centre.
            (-79.83983, 38.43312),
            (-79.83584, 38.43756),
            (-79.82808, 38.43589),
            (-79.84333, 38.42956),
            (-79.85247, 38.42572),
            (-79.81790, 38.43020),
        ),
        _naip(2022, 16, 0.6, ("Q4",)),
        GREEN_BANK,
        near_km=2,
    ),
    ImagerySite(
        "vla",
        "Karl G. Jansky Very Large Array",
        (
            # The middle, and the last dish of each arm.
            (-107.61773, 34.07875),
            (-107.6242, 34.1301),
            (-107.5586, 34.0533),
            (-107.6694, 34.0499),
        ),
        _naip(2024, 16, 0.3, ("Q2",)),
        VLA,
        near_km=1.5,
    ),
    ImagerySite(
        "arecibo",
        "Arecibo Observatory",
        (
            # The dish of 305 m and that of 12 m.
            (-66.75270, 18.34422),
            (-66.75157, 18.34833),
        ),
        _naip(2022, 16, 0.3, ("Q4",)),
        ARECIBO,
    ),
    ImagerySite(
        "yerkes",
        "Yerkes Observatory",
        ((-88.55673, 42.57035),),
        _naip(2024, 16, 0.6, ("Q4",)),
        YERKES,
    ),
    ImagerySite(
        "mount-graham",
        "Mount Graham International Observatory",
        (
            # The Large Binocular Telescope, the Submillimeter Telescope and the VATT.
            (-109.88921, 32.70143),
            (-109.89124, 32.70161),
            (-109.89204, 32.70124),
        ),
        _naip(2023, 16, 0.3, ("Q4",)),
        MOUNT_GRAHAM,
    ),
    ImagerySite(
        "whipple",
        "Fred Lawrence Whipple Observatory",
        (
            # The MMT, the Tillinghast telescope, MEarth, and VERITAS.
            (-110.8852, 31.68887),
            (-110.87838, 31.681),
            (-110.87807, 31.68418),
            (-110.952, 31.6751),
        ),
        _naip(2025, 16, 0.6, ("Q3",)),
        WHIPPLE,
    ),
    ImagerySite(
        "canberra-deep-space",
        "Canberra Deep Space Communication Complex",
        (
            # DSS-43, 34, 35, 36, 45 and 46.
            (148.98128, -35.40239),
            (148.98197, -35.39846),
            (148.98146, -35.39578),
            (148.97856, -35.39508),
            (148.97770, -35.39844),
            (148.98309, -35.40499),
        ),
        _ACT_2025,
        CANBERRA_DSCC,
        cliffs=True,
    ),
    ImagerySite(
        "honeysuckle-creek",
        "Honeysuckle Creek Tracking Station",
        # The slab of the dish, then that of the building.
        ((148.9778, -35.5832), (148.977, -35.5836)),
        _ACT_2025,
        HONEYSUCKLE_CREEK,
        host="canberra-deep-space",
        cliffs=True,
    ),
    ImagerySite(
        "mount-stromlo",
        "Mount Stromlo Observatory",
        (
            # The 74-inch, the Yale-Columbia refractor, the Great Melbourne, the
            # Reynolds and the laser ranging, then the offices.
            (149.00888, -35.31907),
            (149.00977, -35.31848),
            (149.00745, -35.32037),
            (149.00634, -35.32076),
            (149.00985, -35.31628),
            (149.00715, -35.32068),
        ),
        _ACT_2025,
        MOUNT_STROMLO,
        host="canberra-deep-space",
        near_km=2.7,
        cliffs=True,
    ),
    ImagerySite(
        "effelsberg",
        "Effelsberg Radio Telescope",
        ((6.88360, 50.52480),),
        _nrw(2025, ("Q2",)),
        EFFELSBERG,
    ),
    ImagerySite(
        "stockert",
        "Stockert Radio Telescope",
        ((6.72201, 50.56944),),
        _nrw(2025, ("Q1",)),
        STOCKERT,
        host="effelsberg",
    ),
    ImagerySite(
        "tira",
        "TIRA Radar",
        ((7.1296, 50.6166),),
        _nrw(2025, ("Q2",)),
        TIRA,
        host="effelsberg",
    ),
    ImagerySite(
        "lowell-discovery-telescope",
        "Lowell Discovery Telescope",
        ((-111.42233, 34.74439),),
        _naip(2025, 16, 0.6, ("Q2",)),
        LOWELL_DISCOVERY_TELESCOPE,
    ),
    ImagerySite(
        "lowell",
        "Lowell Observatory",
        (
            # The Clark, and the one that found Pluto.
            (-111.66402, 35.20232),
            (-111.66574, 35.20392),
        ),
        _naip(2025, 16, 0.6, ("Q2",)),
        LOWELL,
        host="lowell-discovery-telescope",
        near_km=2,
    ),
    ImagerySite(
        "anderson-mesa",
        "Anderson Mesa Station",
        (
            (-111.534, 35.0959),  # NPOI
            (-111.53678, 35.09706),  # the Perkins
        ),
        _naip(2025, 16, 0.6, ("Q2",)),
        ANDERSON_MESA,
        host="lowell",
    ),
    ImagerySite(
        "usno-flagstaff",
        "US Naval Observatory Flagstaff Station",
        (
            (-111.74064, 35.18406),  # the Strand
            (-111.73822, 35.18436),  # the east dome
        ),
        _naip(2025, 16, 0.6, ("Q2",)),
        USNO_FLAGSTAFF,
        host="lowell",
        # Further, it would share a tile with the photo of Mars Hill.
        near_km=2.6,
    ),
    ImagerySite(
        "mount-lemmon",
        "Mount Lemmon and Catalina Station observatories",
        (
            # The survey and the 40-inch, then the Kuiper and the Schmidt.
            (-110.78869, 32.44283),
            (-110.78889, 32.44258),
            (-110.73267, 32.41692),
            (-110.73256, 32.41678),
        ),
        _naip(2025, 16, 0.6, ("Q3",)),
        MOUNT_LEMMON,
    ),
    ImagerySite(
        "david-dunlap",
        "David Dunlap Observatory",
        ((-79.4227, 43.8629),),
        _ontario("SCOOP2023", 2023, 0.16, ("Q2",)),
        DAVID_DUNLAP,
        near_km=2,
    ),
    ImagerySite(
        "mont-megantic",
        "Mont-Mégantic Observatory",
        ((-71.1527, 45.45575),),
        _ESTRIE_2023,
        MONT_MEGANTIC,
    ),
    ImagerySite(
        "snolab",
        "SNOLAB",
        ((-81.1869, 46.4719),),
        _ontario("COOP2021", 2021, 0.2, ("Q2",)),
        SNOLAB,
    ),
    ImagerySite(
        "algonquin",
        "Algonquin Radio Observatory",
        ((-78.07275, 45.9555),),
        _ontario("ALGONQUIN2015", 2015, 0.2, ("Q2",)),
        ALGONQUIN,
    ),
    ImagerySite(
        "gornergrat",
        "Gornergrat Observatory",
        ((7.78358, 45.9834),),
        _swissimage(2023, 0.25, ("Q3",)),
        GORNERGRAT,
    ),
    ImagerySite(
        "jungfraujoch",
        "Jungfraujoch and Sphinx Observatory",
        ((7.98501, 46.5475),),
        _swissimage(2024, 0.25, ("Q3",)),
        JUNGFRAUJOCH,
    ),
    ImagerySite(
        "zimmerwald",
        "Zimmerwald Observatory",
        ((7.46508, 46.87696),),
        _swissimage(2024, 0.1, ("Q2",)),
        ZIMMERWALD,
        host="jungfraujoch",
    ),
    ImagerySite(
        "sauverny",
        "Geneva Observatory",
        (
            # The buildings, then the dome in the clearing.
            (6.13396, 46.30834),
            (6.13497, 46.30918),
        ),
        _swissimage(2026, 0.1, ("Q2",)),
        SAUVERNY,
    ),
    ImagerySite(
        "big-bear",
        "Big Bear Solar Observatory",
        ((-116.92129, 34.25835),),
        _naip(2024, 16, 0.6, ("Q3",)),
        BIG_BEAR,
    ),
    ImagerySite(
        "magdalena-ridge",
        "Magdalena Ridge Observatory",
        (
            (-107.18560, 33.97828),
            (-107.18935, 33.98487),
            (-107.18129, 33.97528),
        ),
        _naip(2024, 16, 0.3, ("Q2",)),
        MAGDALENA_RIDGE,
        host="vla",
    ),
    ImagerySite(
        "lincoln-laboratory-test-site",
        "Lincoln Laboratory Experimental Test Site",
        ((-106.65916, 33.81777),),
        _naip(2024, 16, 0.3, ("Q2",)),
        LINCOLN_LABORATORY_TEST_SITE,
        host="magdalena-ridge",
    ),
    ImagerySite(
        "table-mountain",
        "Table Mountain Observatory",
        (
            (-117.68193, 34.38200),
            (-117.66394, 34.38219),
        ),
        # The strip north of the facility was flown in May, the rest in August.
        _naip(2024, 16, 0.6, ("Q2", "Q3")),
        TABLE_MOUNTAIN,
        host="mount-wilson",
    ),
    ImagerySite(
        "goddard-geophysical-observatory",
        "Goddard Geophysical and Astronomical Observatory",
        ((-76.827, 39.0217),),
        _naip(2023, 16, 0.3, ("Q3",)),
        GODDARD_GEOPHYSICAL_OBSERVATORY,
    ),
    ImagerySite(
        "usno-washington",
        "United States Naval Observatory",
        ((-77.06694, 38.92139),),
        _naip(2023, 16, 0.3, ("Q3",)),
        USNO_WASHINGTON,
        host="goddard-geophysical-observatory",
        near_km=0.7,
    ),
    ImagerySite(
        "jhu-apl",
        "Johns Hopkins Applied Physics Laboratory",
        ((-76.89846, 39.1675),),
        _naip(2023, 16, 0.3, ("Q3",)),
        JHU_APL,
        host="goddard-geophysical-observatory",
        near_km=1,
    ),
    ImagerySite(
        "ondrejov",
        "Ondřejov Observatory",
        (
            (14.78142, 49.90925),
            (14.781, 49.91514),
        ),
        _cuzk(2025, ("Q2",)),
        ONDREJOV,
    ),
    ImagerySite(
        "klet",
        "Kleť Observatory",
        ((14.28466, 48.86391),),
        _cuzk(2025, ("Q2",)),
        KLET,
    ),
    ImagerySite(
        "torun",
        "Piwnice Observatory",
        (
            (18.56406, 53.09547),
            (18.55407, 53.0942),
        ),
        _gugik(2025, ("Q3",)),
        TORUN,
    ),
    ImagerySite(
        "borowiec",
        "Borowiec Astrogeodynamic Observatory",
        ((17.0746, 52.277),),
        _gugik(2025, ("Q2",)),
        BOROWIEC,
    ),
    ImagerySite(
        "tautenburg",
        "Karl Schwarzschild Observatory",
        ((11.7112, 50.98013),),
        _thuringia(
            2024,
            ("Q2",),
            tuple(
                f"dop20rgbi_32_{east}_{north}_1_th_2024.tif"
                for east in (689, 690)
                for north in (5650, 5651)
            ),
        ),
        TAUTENBURG,
        near_km=1,
    ),
    ImagerySite(
        "madrid-deep-space",
        "Madrid Deep Space Communications Complex",
        (
            (-4.25206, 40.42596),  # DSS-56
            (-4.24801, 40.43121),  # DSS-63
            (-4.25341, 40.42708),  # DSS-53
            (-4.2541, 40.42562),  # DSS-54
            (-4.25263, 40.42429),  # DSS-55
            (-4.2507, 40.4272),  # DSS-65
            (-4.24902, 40.4287),  # DSS-61
            (-4.25142, 40.42997),  # DSS-66
        ),
        _pnoa(2023, 0.25, ("Q3",)),
        MADRID_DEEP_SPACE,
    ),
    ImagerySite(
        "cebreros",
        "Cebreros Station",
        ((-4.36755, 40.45269),),
        _pnoa(2023, 0.25, ("Q3",)),
        CEBREROS,
        host="madrid-deep-space",
    ),
    ImagerySite(
        "villafranca",
        "European Space Astronomy Centre",
        ((-3.95159, 40.44254),),
        _pnoa(2023, 0.25, ("Q3",)),
        VILLAFRANCA,
        host="madrid-deep-space",
    ),
    ImagerySite(
        "yebes",
        "Yebes Observatory",
        (
            (-3.08685, 40.52468),  # 40 m
            (-3.08942, 40.52416),  # 14 m
            (-3.08852, 40.52348),  # RAEGE, 13 m
            (-3.09086, 40.5237),  # the double astrograph
        ),
        _pnoa(2024, 0.25, ("Q3",)),
        YEBES,
    ),
    ImagerySite(
        "javalambre",
        "Astrophysical Observatory of Javalambre",
        (
            (-1.0163, 40.042),  # JST
            (-1.01658, 40.0427),  # JAST80
        ),
        _pnoa(2024, 0.25, ("Q3",)),
        JAVALAMBRE,
    ),
    ImagerySite(
        "mallorca-observatory",
        "Astronomical Observatory of Mallorca",
        ((2.95039, 39.64232),),  # the planetarium
        _pnoa(2024, 0.25, ("Q2",)),
        MALLORCA_OBSERVATORY,
    ),
    ImagerySite(
        "onsala",
        "Onsala Space Observatory",
        (
            (11.91778, 57.3931),  # 25 m
            (11.92635, 57.39583),  # 20 m
            (11.91976, 57.3936),  # the twins
            (11.91895, 57.39309),
            (11.93028, 57.39875),  # LOFAR
        ),
        _lantmateriet(2026, ("Q2",)),
        ONSALA,
    ),
    ImagerySite(
        "uraniborg",
        "Uraniborg and Stjerneborg",
        (
            (12.69661, 55.90786),  # Uraniborg
            (12.69708, 55.90688),  # Stjerneborg
        ),
        _lantmateriet(2026, ("Q2",)),
        URANIBORG,
    ),
    ImagerySite(
        "tartu-observatory",
        "Tartu Observatory",
        # The dome of the 1.5 m telescope, then that of the main building.
        ((26.4597, 58.26581), (26.4659, 58.26574)),
        _maaruum(2025, ("Q2", "Q3")),
        TARTU_OBSERVATORY,
        others=_maaruum(2023, ("Q2",)),
    ),
    ImagerySite(
        "eiscat-kiruna",
        "EISCAT Kiruna",
        # The ground of the dish that was taken down after 2022, and the IRF.
        ((20.43387, 67.86063), (20.41042, 67.84071)),
        _lantmateriet(2025, ("Q3",)),
        EISCAT_KIRUNA,
        # The photo of that year goes no further north and east.
        near_km=1.7,
    ),
    ImagerySite(
        "kiruna-station",
        "Kiruna Station",
        ((20.96433, 67.85712),),
        _lantmateriet(2021, ("Q3",), "ortofoto-se-40"),
        KIRUNA_STATION,
        host="eiscat-kiruna",
        # Further, it would share a tile with the photo of Esrange.
        near_km=1,
    ),
    ImagerySite(
        "esrange",
        "Esrange Space Center",
        (
            (21.062, 67.8793),  # the satellite station
            (21.081, 67.892),  # the main base
            (21.1052, 67.8932),  # LC1
            (21.1655, 67.877),  # LC3
        ),
        _lantmateriet(2021, ("Q3",), "ortofoto-se-40"),
        ESRANGE,
        host="eiscat-kiruna",
        near_km=2.7,
    ),
    ImagerySite(
        "vlba-hancock",
        "Hancock VLBA Station",
        ((-71.98658, 42.933602),),
        _naip(2023, 16, 0.3, ("Q3",)),
        VLBA_HANCOCK,
    ),
    ImagerySite(
        "vlba-pie-town",
        "Pie Town VLBA Station",
        ((-108.119164, 34.301005),),
        _naip(2024, 16, 0.3, ("Q2",)),
        VLBA_PIE_TOWN,
        host="vla",
        # Further, the photo is over the edge of the patch of the VLA.
        near_km=1.2,
    ),
    ImagerySite(
        "vlba-los-alamos",
        "Los Alamos VLBA Station",
        ((-106.245592, 35.775121),),
        _naip(2024, 16, 0.3, ("Q2",)),
        VLBA_LOS_ALAMOS,
    ),
    ImagerySite(
        "vlba-fort-davis",
        "Fort Davis VLBA Station",
        ((-103.944824, 30.635025),),
        _naip(2024, 16, 0.6, ("Q4",)),
        VLBA_FORT_DAVIS,
        host="mcdonald",
    ),
    ImagerySite(
        "vlba-brewster",
        "Brewster VLBA Station",
        ((-119.683266, 48.131226),),
        _naip(2023, 16, 0.6, ("Q3",)),
        VLBA_BREWSTER,
    ),
    ImagerySite(
        "vlba-north-liberty",
        "North Liberty VLBA Station",
        ((-91.574135, 41.771413),),
        _naip(2023, 16, 0.3, ("Q3",)),
        VLBA_NORTH_LIBERTY,
    ),
    ImagerySite(
        "vlba-st-croix",
        "St. Croix VLBA Station",
        ((-64.583628, 17.756582),),
        _naip(2022, 16, 0.6, ("Q1",)),
        VLBA_ST_CROIX,
    ),
    ImagerySite(
        "haystack",
        "Haystack Observatory",
        (
            (-71.48816, 42.62329),  # 37 m
            (-71.49125, 42.61958),  # Millstone Hill, 46 m
            (-71.49379, 42.61294),  # Westford
        ),
        _naip(2023, 16, 0.3, ("Q3",)),
        HAYSTACK,
        host="vlba-hancock",
    ),
    ImagerySite(
        "oak-ridge",
        "Oak Ridge Observatory",
        ((-71.5578, 42.50536),),
        _naip(2023, 16, 0.3, ("Q3",)),
        OAK_RIDGE,
        host="haystack",
    ),
    ImagerySite(
        "pari",
        "Pisgah Astronomical Research Institute",
        ((-82.87192, 35.20012),),
        _naip(2025, 16, 0.3, ("Q4",)),
        PARI,
    ),
    ImagerySite(
        "morehead-21m",
        "Morehead State University 21 m Antenna",
        ((-83.43887, 38.19188),),
        _naip(2024, 16, 0.6, ("Q3",)),
        MOREHEAD_21M,
    ),
    ImagerySite(
        "white-sands-ground-terminal",
        "White Sands Ground Terminal",
        ((-106.60854, 32.50074),),
        _naip(2024, 16, 0.3, ("Q2",)),
        WHITE_SANDS_GROUND_TERMINAL,
    ),
    ImagerySite(
        "pic-du-midi",
        "Pic du Midi Observatory",
        (
            # The domes, then the Bernard Lyot.
            (0.14166, 42.93668),
            (0.14065, 42.9373),
        ),
        _bd_ortho(2025, ("Q2",)),
        PIC_DU_MIDI,
    ),
    ImagerySite(
        "haute-provence",
        "Haute-Provence Observatory",
        (
            # The telescopes of 1.93, 1.52 and 1.2 m.
            (5.71243, 43.93148),
            (5.71163, 43.93336),
            (5.71515, 43.93175),
        ),
        _bd_ortho(2024, ("Q3",)),
        HAUTE_PROVENCE,
    ),
    ImagerySite(
        "nancay",
        "Nançay Radio Observatory",
        (
            # The radio telescope, the heliograph, NenuFAR, the decameter array, EMBRACE.
            (2.19722, 47.37083),
            (2.19533, 47.38146),
            (2.19336, 47.37594),
            (2.19322, 47.38049),
            (2.19936, 47.38201),
        ),
        _bd_ortho(2023, ("Q3",)),
        NANCAY,
    ),
    ImagerySite(
        "calern",
        "CERGA Observatory",
        ((6.9226, 43.75294),),
        _bd_ortho(2023, ("Q3",)),
        CALERN,
    ),
    ImagerySite(
        "noema",
        "Northern Extended Millimeter Array",
        ((5.90792, 44.63389),),
        _bd_ortho(2025, ("Q2",)),
        NOEMA,
    ),
    ImagerySite(
        "brorfelde",
        "Brorfelde Observatory",
        (
            (11.66394, 55.62453),  # the Schmidt telescope
            (11.66474, 55.62466),
        ),
        _geodanmark(2026, ("Q2",)),
        BRORFELDE,
    ),
    ImagerySite(
        "allen-telescope-array",
        "Allen Telescope Array",
        ((-121.469, 40.8171),),
        _naip(2024, 16, 0.6, ("Q3",)),
        ALLEN_TELESCOPE_ARRAY,
    ),
    ImagerySite(
        "ligo-hanford",
        "LIGO Hanford Observatory",
        # The corner, then the middle and the end of each arm.
        (
            (-119.4077, 46.4551),
            (-119.42303, 46.46964),
            (-119.43836, 46.48418),
            (-119.4288, 46.44454),
            (-119.4499, 46.43397),
        ),
        _naip(2023, 16, 0.6, ("Q2",)),
        LIGO_HANFORD,
        near_km=1.2,
    ),
    ImagerySite(
        "ligo-livingston",
        "LIGO Livingston Observatory",
        (
            (-90.7742, 30.5629),
            (-90.79408, 30.55741),
            (-90.81395, 30.55192),
            (-90.76785, 30.54572),
            (-90.7615, 30.52854),
        ),
        _naip(2025, 16, 0.6, ("Q2",)),
        LIGO_LIVINGSTON,
        near_km=1.2,
    ),
    ImagerySite(
        "allegheny",
        "Allegheny Observatory",
        ((-80.0208, 40.4825),),
        _naip(2022, 16, 0.6, ("Q2",)),
        ALLEGHENY,
        near_km=0.7,
    ),
    ImagerySite(
        "harvard-college-observatory",
        "Harvard College Observatory",
        ((-71.12837, 42.38146),),
        _naip(2023, 16, 0.3, ("Q3",)),
        HARVARD_COLLEGE_OBSERVATORY,
        host="haystack",
        near_km=0.6,
    ),
    ImagerySite(
        "mauna-loa",
        "Mauna Loa Observatory",
        (
            (-155.57658, 19.53551),  # the Solar Observatory
            (-155.57612, 19.5361),
        ),
        _naip(2022, 16, 0.6, ("Q1",), NAIP_HAWAII),
        MAUNA_LOA,
        host="maunakea",
        near_km=2.5,
        lava=True,
    ),
    ImagerySite(
        "kokee-park",
        "Kokee Park Geophysical Observatory",
        ((-159.66508, 22.1266),),
        _naip(2022, 16, 0.6, ("Q4",), NAIP_HAWAII),
        KOKEE_PARK,
    ),
    ImagerySite(
        "telescope-array",
        "Telescope Array",
        (
            (-112.9087, 39.2969),
            (-112.9939, 39.4729),
            (-112.7121, 39.1885),
            (-113.1215, 39.2079),
        ),
        _naip(2024, 16, 0.6, ("Q3",)),
        TELESCOPE_ARRAY,
        near_km=0.6,
    ),
    ImagerySite(
        "paris-observatory",
        "Paris Observatory",
        ((2.3364, 48.8362),),
        _bd_ortho(2024, ("Q3",)),
        PARIS_OBSERVATORY,
        near_km=0.5,
    ),
    ImagerySite(
        "meudon-observatory",
        "Meudon Observatory",
        ((2.23109, 48.80503),),
        _bd_ortho(2024, ("Q3",)),
        MEUDON_OBSERVATORY,
        host="paris-observatory",
        near_km=0.5,
    ),
    ImagerySite(
        "nice-observatory",
        "Nice Observatory",
        ((7.29907, 43.72744),),
        _bd_ortho(2023, ("Q2",)),
        NICE_OBSERVATORY,
        host="calern",
        near_km=1.2,
    ),
    ImagerySite(
        "aussaguel",
        "Issus Aussaguel Ground Station",
        ((1.49778, 43.42889),),
        _bd_ortho(2025, ("Q2",)),
        AUSSAGUEL,
    ),
    ImagerySite(
        "les-makes",
        "Makes Observatory",
        ((55.40974, -21.19904),),
        _bd_ortho(2025, ("Q3",)),
        LES_MAKES,
    ),
    ImagerySite(
        "wendelstein",
        "Wendelstein Observatory",
        ((12.0121, 47.7036),),
        _bavaria(2024, ("Q2",)),
        WENDELSTEIN,
    ),
    ImagerySite(
        "wettzell",
        "Geodetic Observatory Wettzell",
        ((12.87743, 49.14503),),
        _bavaria(2026, ("Q2",)),
        WETTZELL,
    ),
    ImagerySite(
        "weilheim-raisting",
        "Weilheim and Raisting ground stations",
        (
            (11.0841, 47.8812),
            (11.1158, 47.9022),
        ),
        _bavaria(2024, ("Q3",)),
        WEILHEIM_RAISTING,
    ),
    ImagerySite(
        "geo600",
        "GEO600",
        (
            (9.80739, 52.24506),
            (9.80328, 52.25003),
            (9.81535, 52.24714),
        ),
        _lower_saxony(2025, ("Q1",)),
        GEO600,
    ),
    ImagerySite(
        "bergedorf",
        "Hamburg Observatory",
        ((10.241, 53.4805),),
        _hamburg(2024, ("Q2",)),
        BERGEDORF,
    ),
    ImagerySite(
        "westerbork",
        "Westerbork Synthesis Radio Telescope",
        ((6.5917, 52.9153), (6.6034, 52.9148), (6.6318, 52.9153)),
        _ortho_hr(2025, ("Q1",)),
        WESTERBORK,
    ),
    ImagerySite(
        "dwingeloo",
        "Dwingeloo Radio Observatory",
        ((6.39611, 52.81194),),
        _ortho_hr(2025, ("Q2",)),
        DWINGELOO,
        host="westerbork",
    ),
    ImagerySite(
        "lofar",
        "LOFAR",
        ((6.8698, 52.915),),
        _ortho_hr(2025, ("Q1",)),
        LOFAR,
        host="westerbork",
    ),
    ImagerySite(
        "estec",
        "ESTEC",
        ((4.4196, 52.2191),),
        _ortho_hr(2025, ("Q1",)),
        ESTEC,
    ),
    ImagerySite(
        "redu",
        "Redu Station",
        ((5.14666, 50.00189),),
        _printemps(2026, ("Q2",)),
        REDU,
    ),
    ImagerySite(
        "uccle",
        "Royal Observatory of Belgium",
        ((4.35863, 50.79818),),
        _omz(2024, ("Q3",)),
        UCCLE,
        near_km=0.6,
    ),
    ImagerySite(
        "garching",
        "ESO Headquarters",
        ((11.67111, 48.26),),
        _bavaria(2024, ("Q3",)),
        GARCHING,
        host="weilheim-raisting",
    ),
    ImagerySite(
        "esoc",
        "European Space Operations Centre",
        ((8.62278, 49.87111),),
        _hesse(2025, ("Q2",)),
        ESOC,
    ),
    ImagerySite(
        "telegrafenberg",
        "Telegrafenberg",
        ((13.06361, 52.37889),),
        _brandenburg(2024, ("Q2",)),
        TELEGRAFENBERG,
    ),
    ImagerySite(
        "figl",
        "Leopold Figl Observatory",
        ((15.92065, 48.08257),),
        _bev("bev-2023250", 2023, ("Q2", "Q3")),
        FIGL,
    ),
    ImagerySite(
        "vienna-observatory",
        "Vienna Observatory",
        ((16.33417, 48.23188),),
        _bev("bev-2024460", 2024, ("Q3",)),
        VIENNA_OBSERVATORY,
        host="figl",
        near_km=0.6,
    ),
    ImagerySite(
        "awarua",
        "Awarua Satellite Ground Station",
        ((168.3805, -46.5285),),
        _linz("invercargill", 2022, 0.1, ("Q1",), "Invercargill City Council"),
        AWARUA,
    ),
    ImagerySite(
        "warkworth",
        "Warkworth Radio Astronomical Observatory",
        # The dish of 30 m.
        ((174.66295, -36.43313),),
        _linz("auckland", 2024, 0.075, ("Q1",), "Auckland Council"),
        WARKWORTH,
    ),
    ImagerySite(
        "mount-john",
        "Mount John University Observatory",
        # The MOA and the McLellan telescopes.
        ((170.46412, -43.98519), (170.46397, -43.98717)),
        _linz("mackenzie", 2021, 0.3, ("Q1",), "Environment Canterbury"),
        MOUNT_JOHN,
    ),
    ImagerySite(
        "mitaka",
        "NAOJ Mitaka Campus",
        (
            (139.53769, 35.67546),
            # The dish of 6 m, the solar tower and TAMA 300.
            (139.53567, 35.67471),
            (139.53671, 35.67334),
            (139.53617, 35.67661),
        ),
        _gsi(2019, ("Q4",)),
        MITAKA,
        near_km=0.8,
    ),
    ImagerySite(
        "sagamihara",
        "ISAS Sagamihara Campus",
        ((139.39525, 35.55839),),
        _gsi(2019, ("Q3",)),
        SAGAMIHARA,
        host="mitaka",
        near_km=0.8,
    ),
    ImagerySite(
        "higashi-hiroshima",
        "Higashi-Hiroshima Observatory",
        ((132.77696, 34.37769),),
        _gsi(2023, ("Q2",)),
        HIGASHI_HIROSHIMA,
    ),
    ImagerySite(
        "nishi-harima",
        "Nishi-Harima Astronomical Observatory",
        ((134.33561, 35.02539),),
        _gsi(2020, ("Q4",)),
        NISHI_HARIMA,
    ),
    ImagerySite(
        "calar-alto",
        "Calar Alto Observatory",
        (
            (-2.54679, 37.22086),  # 3.5 m
            (-2.54619, 37.22314),  # 2.2 m
            (-2.54834, 37.225),  # 1.5 m
            (-2.54818, 37.224),  # Schmidt
        ),
        _pnoa(2025, 0.15, ("Q2",), PNOA_NEWEST),
        CALAR_ALTO,
    ),
    ImagerySite(
        "sierra-nevada",
        "Sierra Nevada Observatory",
        (
            (-3.3926, 37.06614),  # IRAM, 30 m
            (-3.38594, 37.06287),  # the domes
        ),
        _pnoa(2025, 0.15, ("Q2",), PNOA_NEWEST),
        SIERRA_NEVADA,
    ),
    ImagerySite(
        "la-sagra",
        "La Sagra Observatory",
        ((-2.56604, 37.98283),),
        _pnoa(2025, 0.15, ("Q3",), PNOA_NEWEST),
        LA_SAGRA,
    ),
    ImagerySite(
        "montsec",
        "Montsec Astronomical Observatory",
        ((0.72966, 42.05166),),
        _pnoa(2024, 0.25, ("Q3",)),
        MONTSEC,
    ),
    ImagerySite(
        "lisbon-observatory",
        "Astronomical Observatory of Lisbon",
        ((-9.18744, 38.71052),),
        _dgt(2025, ("Q2", "Q3")),
        LISBON_OBSERVATORY,
        near_km=0.8,
    ),
    ImagerySite(
        "irbene",
        "Ventspils International Radio Astronomy Centre",
        # The dish of 32 m.
        ((21.854787, 57.553373),),
        _lgia(2016, ("Q2",)),
        IRBENE,
    ),
    ImagerySite(
        "virgo",
        "Virgo (European Gravitational Observatory)",
        # The corner, then the middle and the end of each arm.
        (
            (10.50452, 43.63138),
            (10.511, 43.6444),
            (10.51696, 43.65711),
            (10.48648, 43.63598),
            (10.46932, 43.64047),
        ),
        _tuscany(2024, ("Q4",)),
        VIRGO,
        near_km=1.2,
    ),
    ImagerySite(
        "nobeyama",
        "Nobeyama Radio Observatory",
        (
            (138.47175, 35.94149),
            (138.472516, 35.944509),  # the 45 m dish
            (138.47387, 35.9421),  # the middle of the radioheliograph
        ),
        _gsi(2022, ("Q4",)),
        NOBEYAMA,
    ),
    ImagerySite(
        "okayama-observatory",
        "Okayama Astrophysical Observatory",
        (
            (133.59388, 34.57715),  # 1.88 m
            (133.596706, 34.57689),  # Seimei
        ),
        _gsi(2022, ("Q4",)),
        OKAYAMA,
    ),
    ImagerySite(
        "kiso",
        "Kiso Observatory",
        ((137.62542, 35.79722),),
        _gsi(2020, ("Q2",)),
        KISO,
    ),
    ImagerySite(
        "usuda",
        "Usuda Deep Space Center and Misasa Deep Space Station",
        # So near each other that their photos would share tiles.
        ((138.362756, 36.132416), (138.35213, 36.14098)),
        _gsi(2013, ("Q4",)),
        USUDA,
        host="nobeyama",
    ),
    ImagerySite(
        "mizusawa",
        "Mizusawa VLBI Observatory",
        ((141.13261, 39.13347),),
        _gsi(2024, ("Q3",)),
        MIZUSAWA,
        near_km=1.5,
    ),
    ImagerySite(
        "metsahovi",
        "Metsähovi Radio Observatory",
        (
            (24.39312, 60.2178),  # 14 m
            (24.39504, 60.21673),  # the geodetic dish
            (24.39449, 60.22051),  # the optical telescope
        ),
        _nls(2024, ("Q2",)),
        METSAHOVI,
        near_km=1.5,
    ),
    ImagerySite(
        "tuorla",
        "Tuorla Observatory",
        # The tower of the 1 m telescope, then the two domes east of it.
        ((22.44453, 60.4159), (22.44598, 60.41628), (22.44635, 60.41618)),
        _nls(2026, ("Q2",)),
        TUORLA,
        near_km=1.5,
    ),
    ImagerySite(
        "sodankyla",
        "Sodankylä Geophysical Observatory",
        # The observatory, then the dish of EISCAT.
        ((26.62833, 67.36517), (26.6307, 67.36375)),
        _nls(2024, ("Q3",)),
        SODANKYLA,
        near_km=1.5,
    ),
    ImagerySite(
        "inuvik-station",
        "Inuvik Satellite Station Facility",
        ((-133.5491, 68.31952), (-133.55419, 68.31971), (-133.54387, 68.31828)),
        _gnwt(2021, ("Q3",)),
        INUVIK_STATION,
        near_km=1.5,
    ),
    ImagerySite(
        "paranal",
        "Paranal Observatory",
        (
            # The VLT, VISTA and SPECULOOS.
            (-70.40417, -24.62722),
            (-70.3975, -24.61583),
            (-70.3906, -24.616),
        ),
        _wpm("20260113_232_144", ("Q1",)),
        PARANAL,
    ),
    ImagerySite(
        "canopus-hill",
        "Canopus Hill Observatory",
        ((147.43282, -42.84745),),
        _tasmania(2022, ("Q1",)),
        CANOPUS_HILL,
        near_km=1,
    ),
    ImagerySite(
        "mount-pleasant",
        "Mount Pleasant Radio Observatory",
        # The dish of 26 m, with the Vela antenna beside it, then that of AuScope.
        ((147.44052, -42.80363), (147.43814, -42.80558)),
        _HOBART_2013,
        MOUNT_PLEASANT,
        host="canopus-hill",
        near_km=0.8,
    ),
    ImagerySite(
        "greenhill",
        "Greenhill Observatory",
        ((147.28769, -42.43108),),
        _tasmania(2023, ("Q1",)),
        GREENHILL,
        host="canopus-hill",
        near_km=1.2,
    ),
    ImagerySite(
        "siding-spring",
        "Siding Spring Observatory",
        # The Anglo-Australian, that of 2.3 m, and the Schmidt.
        ((149.06729, -31.27556), (149.06235, -31.27169), (149.07113, -31.27235)),
        _nsw(2011, 0.5, ("Q2",)),
        SIDING_SPRING,
        # Short of the tiles of Mopra's photo.
        near_km=1.2,
    ),
    ImagerySite(
        "mopra",
        "Mopra Telescope",
        ((149.09963, -31.26781),),
        _nsw(2011, 0.5, ("Q2",)),
        MOPRA,
        host="siding-spring",
        near_km=1.2,
    ),
    ImagerySite(
        "parkes",
        "Parkes Observatory",
        # The dishes of 64 and of 12 m.
        ((148.26351, -32.99841), (148.26779, -32.99869)),
        _nsw(2009, 0.1, ("Q2",)),
        PARKES,
        near_km=1.2,
    ),
    ImagerySite(
        "paul-wild",
        "Paul Wild Observatory",
        # The middle of the array, its sixth dish and its eastern end, then the
        # interferometer.
        (
            (149.56444, -30.3129),
            (149.51887, -30.3129),
            (149.5785, -30.3129),
            (149.54939, -30.32071),
        ),
        _nsw(2016, 0.5, ("Q2",)),
        PAUL_WILD,
        near_km=1.2,
    ),
    ImagerySite(
        "molonglo",
        "Molonglo Observatory Synthesis Telescope",
        ((149.42468, -35.37072),),
        _nsw(2013, 0.5, ("Q3",)),
        MOLONGLO,
        host="canberra-deep-space",
        near_km=0.8,
    ),
    ImagerySite(
        "sardinia-radio-telescope",
        "Sardinia Radio Telescope",
        ((9.24515, 39.49307),),
        _agea(2022, ("Q2",)),
        SARDINIA_RADIO_TELESCOPE,
        near_km=1.5,
    ),
    ImagerySite(
        "medicina-observatory",
        "Medicina Radio Observatory",
        # The dish, and where the arms of the Northern Cross meet.
        ((11.646933, 44.520492), (11.64586, 44.52366)),
        _agea(2023, ("Q2",)),
        MEDICINA_OBSERVATORY,
        near_km=1.5,
    ),
    ImagerySite(
        "loiano",
        "Loiano Observatory",
        ((11.334408, 44.259123),),
        _agea(2023, ("Q2", "Q3")),
        LOIANO,
        host="medicina-observatory",
        near_km=1.5,
    ),
    ImagerySite(
        "noto-observatory",
        "Noto Radio Observatory",
        ((14.989032, 36.876043),),
        _agea(2022, ("Q3",)),
        NOTO_OBSERVATORY,
        near_km=1.5,
    ),
    ImagerySite(
        "serra-la-nave",
        "Serra La Nave Observatory",
        # The 91 cm, then ASTRI-Horn.
        ((14.973171, 37.692474), (14.974624, 37.693261)),
        _agea(2022, ("Q2", "Q3")),
        SERRA_LA_NAVE,
        near_km=1.5,
    ),
    ImagerySite(
        "asiago",
        "Asiago Astrophysical Observatory",
        # The Galileo, then the Copernico on Cima Ekar.
        ((11.5264, 45.8665), (11.569001, 45.848598)),
        _agea(2024, ("Q3",)),
        ASIAGO,
        near_km=1.5,
    ),
    ImagerySite(
        "pino-torinese",
        "Turin Astrophysical Observatory",
        ((7.76513, 45.04129),),
        _agea(2024, ("Q3",)),
        PINO_TORINESE,
        near_km=1.5,
    ),
    ImagerySite(
        "campo-imperatore",
        "Campo Imperatore Observatory",
        ((13.55788, 42.44416),),
        _agea(2022, ("Q2",)),
        CAMPO_IMPERATORE,
        near_km=1.5,
    ),
    ImagerySite(
        "owens-valley",
        "Owens Valley Radio Observatory",
        (
            (-118.28272, 37.23145),  # 40 m
            (-118.28396, 37.23338),  # the DSA-110 and those of 10.4 m
            (-118.27706, 37.23162),  # VLBA
            (-118.29403, 37.23145),  # 27 m
        ),
        _naip(2024, 16, 0.6, ("Q3",)),
        OWENS_VALLEY,
    ),
    ImagerySite(
        "goldstone",
        "Goldstone Deep Space Communications Complex",
        (
            (-116.88954, 35.4259),  # DSS-14
            (-116.7945, 35.247),  # DSS-13
            (-116.87479, 35.33988),  # DSS-24
            (-116.87535, 35.3376),  # DSS-25
            (-116.87301, 35.33568),  # DSS-26
            (-116.87214, 35.33956),  # DSS-23
            (-116.84941, 35.38947),  # DSS-11
        ),
        _naip(2024, 16, 0.6, ("Q2",)),
        GOLDSTONE,
    ),
    ImagerySite(
        "bisei",
        "Bisei Spaceguard Center",
        (
            # The Spaceguard Center, then the Bisei Astronomical Observatory.
            (133.54424, 34.67239),
            (133.54525, 34.67183),
        ),
        _gsi(2022, ("Q4", "Q1")),
        BISEI,
        host="okayama-observatory",
    ),
    ImagerySite(
        "gunma-observatory",
        "Gunma Astronomical Observatory",
        (
            # The telescope of 1.5 m, then that of 65 cm.
            (138.97316, 36.59675),
            (138.97355, 36.59691),
        ),
        _gsi(2016, ("Q4",)),
        GUNMA_OBSERVATORY,
    ),
    ImagerySite(
        "kashima-space-technology-center",
        "Kashima Space Technology Center",
        (
            # The offices, then the dish and the dome.
            (140.66289, 35.95513),
            (140.66306, 35.95387),
            (140.66275, 35.95369),
        ),
        _gsi(2024, ("Q3", "Q4")),
        KASHIMA_SPACE_TECHNOLOGY_CENTER,
    ),
    ImagerySite(
        "nayoro-observatory",
        "Nayoro Observatory",
        ((142.48281, 44.37417),),
        _gsi(2016, ("Q3",)),
        NAYORO_OBSERVATORY,
    ),
    ImagerySite(
        "okinawa-station",
        "Okinawa Tracking and Communication Station",
        (
            # The two balls, then the dishes of 18 m and of 10 m.
            (127.90387, 26.4996),
            (127.90261, 26.49938),
            (127.90177, 26.49828),
            (127.90045, 26.49819),
        ),
        _gsi(2023, ("Q4",)),
        OKINAWA_STATION,
    ),
    ImagerySite(
        "vera-iriki",
        "VERA Iriki Station",
        (
            # The dish, then the telescope of 1 m.
            (130.43989, 31.74789),
            (130.44039, 31.74909),
        ),
        _gsi(2023, ("Q2", "Q3")),
        VERA_IRIKI,
    ),
    ImagerySite(
        "vera-ishigakijima",
        "VERA Ishigakijima Station",
        ((124.171, 24.41218),),
        _gsi(2015, ("Q3",)),
        VERA_ISHIGAKIJIMA,
        # So that the two photos share no tile.
        near_km=1.5,
    ),
    ImagerySite(
        "ishigakijima",
        "Ishigakijima Astronomical Observatory",
        ((124.1393, 24.37329),),
        _gsi(2015, ("Q3",)),
        ISHIGAKIJIMA,
        host="vera-ishigakijima",
        near_km=1.5,
    ),
    ImagerySite(
        "vera-ogasawara",
        "VERA Ogasawara Station",
        ((142.21662, 27.09182),),
        _gsi(2013, ("Q3",)),
        VERA_OGASAWARA,
    ),
    ImagerySite(
        "fucino",
        "Fucino Space Centre",
        ((13.60172, 41.97825),),
        _agea(2022, ("Q2",)),
        FUCINO,
        host="campo-imperatore",
        near_km=1.5,
    ),
    ImagerySite(
        "matera-observatory",
        "Giuseppe Colombo Centre for Space Geodesy",
        # The dish of 20 m.
        ((16.704016, 40.649523),),
        _BASILICATA_2013,
        MATERA_OBSERVATORY,
        near_km=0.75,
    ),
    ImagerySite(
        "pierre-auger",
        "Pierre Auger Observatory, Malargüe",
        # The campus: the detectors are on the plain around the town.
        ((-69.58486, -35.463395),),
        _MALARGUE_2014,
        PIERRE_AUGER,
        near_km=1.5,
    ),
    ImagerySite(
        "extremely-large-telescope",
        "Extremely Large Telescope",
        ((-70.1916, -24.5893),),
        _wpm("20260113_232_144", ("Q1",)),
        EXTREMELY_LARGE_TELESCOPE,
        host="paranal",
    ),
    ImagerySite(
        "chajnantor",
        "Llano de Chajnantor Observatory",
        (
            (-67.755, -23.02278),
            (-67.75318, -23.01928),
            (-67.75917, -23.00583),
            (-67.70278, -22.97139),
            (-67.74222, -22.98667),
            (-67.7875, -22.95861),
            (-67.74028, -22.98592),
            (-67.70222, -22.96972),
            (-67.76169, -23.02847),
            (-67.76667, -23.03333),
        ),
        _wpm("20260527_230_142", ("Q2",)),
        CHAJNANTOR,
    ),
    ImagerySite(
        "cerro-tololo",
        "Cerro Tololo Inter-American Observatory",
        (
            (-70.80652, -30.16966),
            (-70.804, -30.16722),
            (-70.7992, -30.17215),
        ),
        _wpm("20251117_231_151", ("Q4",)),
        CERRO_TOLOLO,
    ),
    ImagerySite(
        "cerro-pachon",
        "Cerro Pachón Observatory",
        (
            (-70.743, -30.2425),
            (-70.74942, -30.24464),
            (-70.73669, -30.24075),
            (-70.73372, -30.238),
            (-70.74772, -30.2448),
        ),
        _wpm("20251117_231_151", ("Q4",)),
        CERRO_PACHON,
        host="cerro-tololo",
    ),
    ImagerySite(
        "la-silla",
        "La Silla and Las Campanas observatories",
        (
            (-70.7337, -29.259),
            (-70.7313, -29.2612),
            (-70.73665, -29.25786),
            (-70.73892, -29.25587),
            (-70.7379, -29.257),
            (-70.73333, -29.25),
            (-70.73942, -29.25453),
            (-70.69208, -29.01597),
            (-70.68361, -29.04833),
            (-70.70395, -29.00739),
            (-70.70164, -29.00994),
            (-70.70036, -29.01203),
        ),
        _wpm("20261225_231_150", ("Q4",)),
        LA_SILLA,
    ),
    ImagerySite(
        "ctao-south",
        "CTAO South",
        ((-70.316, -24.683),),
        _wpm("20260113_232_144", ("Q1",)),
        CTAO_SOUTH,
        host="paranal",
    ),
    ImagerySite(
        "el-sauce",
        "El Sauce Observatory",
        ((-70.763, -30.4725),),
        _wpm("20251117_231_151", ("Q4",)),
        EL_SAUCE,
        host="cerro-tololo",
    ),
    ImagerySite(
        "el-leoncito",
        "Leoncito Astronomical Complex",
        ((-69.2956, -31.7986),),
        _wpm("20241020_229_153", ("Q4",)),
        EL_LEONCITO,
    ),
    ImagerySite(
        "llama",
        "Large Latin American Millimeter Array",
        ((-66.47483, -24.19206),),
        _wpm("20261214_227_144", ("Q4",)),
        LLAMA,
    ),
    ImagerySite(
        "iar",
        "Argentine Institute of Radio Astronomy",
        ((-58.14, -34.867),),
        _wpm("20261222_213_157", ("Q4",)),
        IAR,
    ),
    ImagerySite(
        "cordoba-ground-station",
        "Teófilo Tabanera Space Center",
        ((-64.464, -31.524),),
        _wpm("20260430_223_153", ("Q2",)),
        CORDOBA_GROUND_STATION,
    ),
    ImagerySite(
        "bosque-alegre",
        "Bosque Alegre Astrophysical Station",
        ((-64.546, -31.5985),),
        _wpm("20260430_223_153", ("Q2",)),
        BOSQUE_ALEGRE,
        host="cordoba-ground-station",
    ),
    ImagerySite(
        "cordoba-observatory",
        "Argentine National Observatory",
        ((-64.19877, -31.42),),
        _GRAN_CORDOBA_2016,
        CORDOBA_OBSERVATORY,
        host="cordoba-ground-station",
        near_km=1.5,
    ),
    ImagerySite(
        "itapetinga",
        "Itapetinga Radio Observatory",
        ((-46.5583, -23.18522),),
        _wpm("20260507_203_142", ("Q2",)),
        ITAPETINGA,
    ),
    ImagerySite(
        "pico-dos-dias",
        "Pico dos Dias Observatory",
        ((-45.5825, -22.53444),),
        _wpm("20250706_202_141", ("Q3",)),
        PICO_DOS_DIAS,
    ),
    ImagerySite(
        "santiago-peldehue",
        "Santiago Satellite Station",
        ((-70.667, -33.151),),
        _wpm("20250721_230_155", ("Q3",)),
        SANTIAGO_PELDEHUE,
    ),
    ImagerySite(
        "sonear",
        "SONEAR Observatory",
        ((-44.785, -20.71),),
        _wpm("20250911_201_139", ("Q3",)),
        SONEAR,
    ),
    ImagerySite(
        "hida",
        "Hida Observatory",
        ((137.3051, 36.2522),),
        _gsi(2017, ("Q4",)),
        HIDA,
        host="kiso",
    ),
    ImagerySite(
        "norikura",
        "Norikura Solar Observatory",
        ((137.55256, 36.11691),),
        _gsi(2021, ("Q3",)),
        NORIKURA,
        host="hida",
    ),
    ImagerySite(
        "takahagi",
        "Takahagi Radio Telescope",
        ((140.692163, 36.697456),),
        _gsi(2017, ("Q3",)),
        TAKAHAGI,
    ),
    ImagerySite(
        "ceduna",
        "Ceduna Radio Observatory",
        ((133.8098, -31.86771),),
        _wpm("20241219_428_153", ("Q4",), level="L2"),
        CEDUNA,
        near_km=1.5,
    ),
    ImagerySite(
        "katsuura",
        "Katsuura Tracking and Communication Station",
        ((140.301, 35.20924),),
        _gsi(2024, ("Q3",)),
        KATSUURA,
    ),
    ImagerySite(
        "katherine-radio-telescope",
        "Katherine Radio Telescope",
        ((132.15241, -14.37545),),
        _wpm("20241009_436_131", ("Q4",), level="L2"),
        KATHERINE,
        near_km=1.5,
    ),
    ImagerySite(
        "dao-victoria",
        "Dominion Astrophysical Observatory",
        ((-123.4183, 48.5198),),
        _earthview("20221001_220030_SN29_10N", ("Q4",)),
        DAO_VICTORIA,
        # The pass ends 1.4 km west of it.
        near_km=1.5,
    ),
    ImagerySite(
        "learmonth",
        "Learmonth Solar Observatory",
        ((114.103, -22.2197),),
        _earthview("20220814_030241_SN24_50S", ("Q3",)),
        LEARMONTH,
        # The pass ends 1.6 km east of it, over the sea.
        near_km=1.5,
    ),
    ImagerySite(
        "ny-alesund",
        "Ny-Ålesund Geodetic Observatory",
        (
            # The old dish at Rabben, and the two new ones at Brandal.
            (11.8697, 78.9291),
            (11.855, 78.943),
        ),
        _MACS_2020,
        NY_ALESUND,
        # The photo ends 0.7 km east of Rabben.
        near_km=1,
    ),
    ImagerySite(
        "visnjan",
        "Višnjan Observatory",
        ((13.74936, 45.29088),),
        _DGU_2020,
        VISNJAN,
    ),
    ImagerySite(
        "island-lagoon",
        "Island Lagoon Tracking Station",
        ((136.8873, -31.3818),),
        _wpm("20241002_425_153", ("Q4",), level="L2"),
        ISLAND_LAGOON,
        host="woomera",
        near_km=1.5,
    ),
    ImagerySite(
        "entoto",
        "Entoto Observatory and Research Center",
        ((38.80749, 9.10935),),
        _wpm("20250304_103_101", ("Q1",), level="L2"),
        ENTOTO,
        near_km=1.5,
    ),
    ImagerySite(
        "mauritius-radio-telescope",
        "Mauritius Radio Telescope",
        ((57.7253, -20.1392),),
        _wpm("20200813_070_138", ("Q3",), level="L2"),
        MAURITIUS,
        near_km=1.5,
    ),
    ImagerySite("jodrell-bank", "Jodrell Bank Observatory", ((-2.30714, 53.23625),)),
    ImagerySite(
        "goonhilly", "Goonhilly Satellite Earth Station", ((-5.18194, 50.04806),)
    ),
    ImagerySite("mrao", "Mullard Radio Astronomy Observatory", ((0.03264, 52.1674),)),
    ImagerySite("armagh-observatory", "Armagh Observatory", ((-6.64998, 54.353),)),
    ImagerySite(
        "leviathan-of-parsonstown", "Leviathan of Parsonstown", ((-7.91758, 53.09677),)
    ),
    ImagerySite("dunsink", "Dunsink Observatory", ((-6.33756, 53.38708),)),
    ImagerySite(
        "eiscat-tromso",
        "EISCAT Tromsø",
        (
            (19.22586, 69.58649),
            (20.3133, 69.3401),  # EISCAT 3D
        ),
    ),
    ImagerySite("moletai", "Molėtai Astronomical Observatory", ((25.56333, 55.31597),)),
    ImagerySite("rozhen", "Rozhen Observatory", ((24.73782, 41.69333),)),
    ImagerySite(
        "chelmos",
        "Chelmos Observatory",
        (
            (22.1983, 37.9857),
            (22.61862, 37.97196),  # Kryoneri
        ),
    ),
    ImagerySite("skinakas", "Skinakas Observatory", ((24.8975, 35.2118),)),
    ImagerySite("maspalomas", "Maspalomas Station", ((-15.6335, 27.76339),)),
    ImagerySite("santa-maria-station", "Santa Maria Station", ((-25.136, 36.997),)),
    ImagerySite(
        "drao", "Dominion Radio Astrophysical Observatory", ((-119.62081, 49.32075),)
    ),
    ImagerySite("rothney", "Rothney Astrophysical Observatory", ((-114.291, 50.8684),)),
    ImagerySite(
        "poker-flat",
        "Poker Flat Research Range",
        (
            (-147.46, 65.117),
            (-147.5122, 64.976),  # Gilmore Creek
            (-147.851, 64.8592),  # the Alaska Satellite Facility
        ),
    ),
    ImagerySite(
        "san-pedro-martir",
        "National Astronomical Observatory of San Pedro Mártir",
        ((-115.4637, 31.0439),),
    ),
    ImagerySite("tonantzintla", "Tonantzintla Observatory", ((-98.3151, 19.0315),)),
    ImagerySite(
        "large-millimeter-telescope",
        "Large Millimeter Telescope",
        (
            (-97.31472, 18.98583),
            (-97.30758, 18.99478),  # HAWC
        ),
    ),
    ImagerySite("espacio-lejano", "Espacio Lejano Station", ((-70.1495, -38.1914),)),
    ImagerySite(
        "punta-arenas-station", "Punta Arenas Ground Station", ((-70.85, -52.93),)
    ),
    ImagerySite("hess", "High Energy Stereoscopic System", ((16.5, -23.27133),)),
    ImagerySite(
        "ghana-radio-observatory",
        "Ghana Radio Astronomy Observatory",
        ((-0.30514, 5.75028),),
        cloudy=("Q3",),
    ),
    ImagerySite(
        "kottamia", "Kottamia Astronomical Observatory", ((31.82778, 29.93402),)
    ),
    ImagerySite("oukaimeden", "Oukaïmeden Observatory", ((-7.86639, 31.20611),)),
    ImagerySite(
        "ascension-station", "Ascension Island Tracking Station", ((-14.3323, -7.9164),)
    ),
    ImagerySite(
        "murchison",
        "Murchison Radio-astronomy Observatory",
        (
            (116.637, -26.6973),
            (116.60447, -26.71483),  # EDGES
            (116.7494, -26.8385),  # SKA-Low
        ),
    ),
    ImagerySite(
        "carnarvon-station", "Carnarvon Tracking Station", ((113.721, -24.9042),)
    ),
    ImagerySite(
        "new-norcia",
        "New Norcia Station",
        (
            (116.191, -31.0482),
            (115.71311, -31.35595),  # Zadko
        ),
    ),
    ImagerySite("sutherland", "Sutherland Observatory", ((20.8108, -32.3759),)),
    ImagerySite("meerkat", "MeerKAT", ((21.44306, -30.71322),)),
    ImagerySite(
        "hartrao",
        "Hartebeesthoek Radio Astronomy Observatory",
        (
            (27.68558, -25.89037),
            (27.7062, -25.8852),  # SANSA
        ),
    ),
    ImagerySite("piszkesteto", "Piszkéstető Station", ((19.8943, 47.91807),)),
    ImagerySite(
        "fast",
        "Five-hundred-meter Aperture Spherical Telescope",
        ((106.85667, 25.65306),),
        cloudy=("Q1", "Q2", "Q3"),
    ),
    ImagerySite("gmrt", "Giant Metrewave Radio Telescope", ((74.04974, 19.09652),)),
    ImagerySite(
        "special-astrophysical-observatory",
        "Special Astrophysical Observatory",
        (
            (41.44067, 43.64668),
            (41.58714, 43.826),  # RATAN-600
        ),
    ),
    ImagerySite(
        "mcmurdo",
        "McMurdo Station",
        ((166.6554, -77.8324),),
        cloudy=("Q2", "Q3"),
    ),
    ImagerySite("greenland-telescope", "Greenland Telescope", ((-68.68582, 76.5351),)),
    ImagerySite(
        "svalsat",
        "Svalbard Satellite Station",
        (
            (15.4078, 78.2298),
            (16.02975, 78.15281),  # EISCAT
        ),
    ),
    ImagerySite(
        "concordia",
        "Concordia Station",
        ((123.33261, -75.09998),),
        cloudy=("Q2", "Q3"),
    ),
    ImagerySite("haarp", "HAARP", ((-145.15, 62.39167),)),
    ImagerySite(
        "cape-observatory",
        "Royal Observatory, Cape of Good Hope",
        ((18.47739, -33.93436),),
    ),
    ImagerySite("pulkovo", "Pulkovo Observatory", ((30.32611, 59.77167),)),
    ImagerySite("ulugh-beg", "Ulugh Beg Observatory", ((67.00556, 39.67472),)),
)


@dataclass(frozen=True)
class _Pad:
    range: LaunchSiteSpec
    code: str
    place: tuple[float, float]


def _pads() -> list[_Pad]:
    ranges = {
        place: site for site in LAUNCH_SITES if site.on_map for place in site.gcat_sites
    }
    found, vague = [], Counter()
    with (SOURCES_POSITION_DIR / "gcat" / "lp.tsv").open(encoding="utf-8") as file:
        for row in csv.reader(file, delimiter="\t"):
            if row[0] not in ranges:
                continue
            spec = ranges[row[0]]
            try:
                lon, lat, error = (float(row[column]) for column in (10, 11, 12))
            except ValueError:
                vague[spec.slug] += 1
                continue
            if error <= _PAD_ERROR_DEG:
                found.append(_Pad(spec, row[1], (lon, lat)))
            else:
                vague[spec.slug] += 1
    log.info("pads without a good position: %s", dict(vague))
    return found


def imagery_sites() -> list[ImagerySite]:
    """Every launch range with a pad that GCAT places well, and the sites without
    one. Pads whose ground is on the same tiles are one site, and a range can have
    several."""
    groups: list[tuple[Box, list[int]]] = []
    pads = _pads()
    for number, pad in enumerate(pads):
        members, box = [number], _ground([pad.place])
        # The box of two groups can reach a third.
        while near := [group for group in groups if not _apart(box, group[0])]:
            groups = [group for group in groups if group not in near]
            members += [member for _, group in near for member in group]
            box = _ground([pads[member].place for member in members])
        groups.append((box, sorted(members)))
    sites: list[ImagerySite] = []
    slugs: set[str] = set()
    # In the order of GCAT, so that a new pad does not move a name.
    for box, members in sorted(groups, key=lambda group: group[1][0]):
        spec, code = pads[members[0]].range, pads[members[0]].code
        slug, name = spec.slug, re.split(r", | \(", spec.name)[0]
        if slug in slugs:
            slug = f"{slug}-{re.sub(r'[^a-z0-9]+', '-', code.lower())}"
            name = f"{name} ({code})"
        slugs.add(slug)
        if why := _refused(box):
            log.warning("%s is left out: %s", slug, why)
            continue
        own = _PICTURED.get(slug)
        places = {pads[member].place for member in members}
        sites.append(
            ImagerySite(
                slug,
                own.name if own else name,
                tuple(sorted(places | set(own.also if own else ()))),
                own.photo if own else None,
                own.structures if own else None,
                own.others if own else None,
                near_km=own.near_km if own else None,
                shown=own.shown if own else (),
            )
        )
    for site in _WITHOUT_PAD:
        placed = _placed(site, sites)
        if isinstance(placed, str):
            log.warning("%s is left out: %s", site.slug, placed)
        else:
            sites.append(placed)
    return sites


def _placed(site: ImagerySite, others: list[ImagerySite]) -> ImagerySite | str:
    """``site`` with the 10 m patch that it stands on, or why it has none: that of its
    host if all of its photo is there, or else its own, beside that one."""
    if not site.host:
        return _shares(site, others) or site
    host = next((o for o in others if o.slug == site.host and not o.host), None)
    if not host:
        return f"no site {site.host} with a 10 m patch"
    if _apart(_ground(site.places), _ground(host.places)):
        return f"it shares no tile with {site.host}"
    own = replace(site, host=None, ground=(), beside=host.places)
    plan = Plan(own)
    may, _ = plan.footprint(np.zeros(plan.wide.at(9).shape, bool))
    up = BLOCK_LEVEL - WIDE_LEVELS[0]
    pictured = {(x >> up, y >> up) for x, y in plan.blocks(may).all}

    def has(rows: dict[int, tuple[int, int]]) -> bool:
        return all(y in rows and rows[y][0] <= x <= rows[y][1] for x, y in pictured)

    if has(Plan(host).rows):
        return replace(site, ground=host.places)
    if has(plan.rows):
        return _shares(own, others) or own
    return f"its photo is over the edge of the patch of {site.host}"


def _shares(site: ImagerySite, others: list[ImagerySite]) -> str | None:
    """Why a site cannot have a 10 m patch beside those of ``others``."""
    box = _ground(site.places)
    near = [
        other.slug
        for other in others
        if not other.host
        and other.places != site.beside
        and not _apart(box, _ground(other.places))
    ]
    return _refused(box) or (f"it shares tiles with {near[0]}" if near else None)


def _refused(box: Box) -> str | None:
    """Why the ground of a site cannot be a patch."""
    if not box.whole:
        return "not in one piece on its chart"
    x0, y0, x1, y1 = box.tiles()
    if (count := (x1 - x0 + 1) * (y1 - y0 + 1)) > _MAX_TILES:
        return f"{count} tiles are too many"
    return None


def _ground(places: Sequence[tuple[float, float]]) -> Box:
    """The whole tiles of the first level around ``places``, on their chart."""
    coarse = WIDE_LEVELS[0]
    if min(abs(lat) for _, lat in places) >= CAP_LAT:
        cap = NorthCap if places[0][1] > 0 else SouthCap
        return cap.around(places, _WIDE_KM * 1000, coarse)
    degrees = Box(coarse, 0, 0, 1, 1).step * TILE
    north_south = _WIDE_KM * 1000 / DEGREE_M
    columns, rows = [], []
    for lon, lat in places:
        east_west = north_south / math.cos(math.radians(lat))
        columns += [lon + 180 - east_west, lon + 180 + east_west]
        rows += [90 - lat - north_south, 90 - lat + north_south]
    return Box.of_tiles(
        coarse,
        int(min(columns) / degrees),
        int(min(rows) / degrees),
        int(max(columns) / degrees),
        int(max(rows) / degrees),
    )


def _apart(a: Box, b: Box) -> bool:
    if a.chart != b.chart:
        return True
    return a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0


def _past(mask: np.ndarray, km: float, pixel_km: float) -> np.ndarray:
    """Ground of ``mask`` further than ``km`` from its edge."""
    return ndimage.distance_transform_edt(mask) * pixel_km > km


@dataclass(frozen=True)
class Plan:
    """What a site shows, and at which tiles."""

    site: ImagerySite

    @cached_property
    def wide(self) -> Box:
        """The ground of the Sentinel-2 patch, at its finest level: whole
        tiles of its first."""
        return _ground(self.site.ground or self.site.places).at(WIDE_LEVELS[1])

    @cached_property
    def beside(self) -> Box | None:
        """The ground of the patch whose tiles this one lacks."""
        if not self.site.beside:
            return None
        return _ground(self.site.beside).at(self.wide.level)

    @cached_property
    def rows(self) -> dict[int, tuple[int, int]]:
        """The first and last column of each row of tiles of the Sentinel-2 patch, at
        its first level."""
        coarse = WIDE_LEVELS[0]
        x0, y0, x1, y1 = self.wide.at(coarse).tiles()
        spans = dict.fromkeys(range(y0, y1 + 1), (x0, x1))
        if self.beside:
            left, top, right, bottom = self.beside.at(coarse).tiles()
            for row in range(max(y0, top), min(y1, bottom) + 1):
                # A row has no gaps: it goes on where it is longer.
                parts = (x0, min(x1, left - 1)), (max(x0, right + 1), x1)
                spans[row] = max(parts, key=lambda part: part[1] - part[0])
        return {row: span for row, span in spans.items() if span[0] <= span[1]}

    def near(
        self, box: Box, places: tuple[tuple[float, float], ...] = ()
    ) -> np.ndarray:
        """How far each pixel of ``box`` is from the nearest of some ``places``, or of
        all, in km."""
        near = np.full(box.shape, np.inf, np.float32)
        for place in places or self.site.places:
            np.minimum(near, box.km_from(*place), out=near)
        return near

    def footprint(self, sea: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Ground that the photo may show, and that it must, on ``wide`` at
        the finest level of the map: the discs around the pads joined, with
        the ground between them, and no far sea."""
        box = self.wide.at(9)
        pixel_km = box.metres / 1000
        near = self.near(box, self.site.shown)
        reach = self.site.near_km or _NEAR_KM

        def joined(km: float) -> np.ndarray:
            around = near < km
            return _past(~_past(~around, _NEAR_KM, pixel_km), _NEAR_KM, pixel_km) | (
                around
            )

        may = joined(reach)
        must = joined(_MUST_KM * reach / _NEAR_KM) & may
        may &= ndimage.distance_transform_edt(sea) * pixel_km < _SEA_KM
        return may, must & may

    def blocks(self, may: np.ndarray) -> PhotoBlocks:
        """The tiles of the photo, with room for it to move some metres."""
        wide = self.wide
        side = TILE >> (BLOCK_LEVEL - wide.level)
        fine = cv2.resize(
            may.astype(np.uint8), wide.shape[::-1], interpolation=cv2.INTER_NEAREST
        )
        grid = (wide.shape[0] // side, wide.shape[1] // side)

        def touched(mask: np.ndarray) -> np.ndarray:
            """Columns and rows of the blocks that ``mask`` touches."""
            rows, columns = np.nonzero(shrunk(mask, grid) > 0)
            return np.stack([columns + wide.x0 // side, rows + wide.y0 // side])

        step = BLOCK_LEVEL - PHOTO_LEVEL
        x, y = touched(fine) >> step
        box = wide.of_tiles(PHOTO_LEVEL, x.min(), y.min(), x.max(), y.max())
        spans: dict[int, tuple[int, int]] = {}
        for column, row in touched(cv2.dilate(fine, np.ones((5, 5)))).T.tolist():
            if x.min() <= column >> step <= x.max() and (
                y.min() <= row >> step <= y.max()
            ):
                first, last = spans.get(row, (column, column))
                spans[row] = min(first, column), max(last, column)
        # `rows` of a patch has no gaps: between pads far apart, the rows show
        # Sentinel-2 under the span above them.
        for row in range(min(spans), max(spans)):
            spans.setdefault(row + 1, spans[row])
        return PhotoBlocks(box.at(WORK_LEVEL), dict(sorted(spans.items())))


def coarser(spans: Mapping[int, tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """The first and last column of each row of tiles, one level up."""
    out: dict[int, tuple[int, int]] = {}
    for row, (first, last) in spans.items():
        a, b = out.get(row >> 1, (first >> 1, last >> 1))
        out[row >> 1] = min(a, first >> 1), max(b, last >> 1)
    return out


@dataclass(frozen=True)
class PhotoBlocks:
    """The tiles of a photo: whole tiles of its first level, and the first and
    last column of each row of blocks."""

    box: Box
    spans: dict[int, tuple[int, int]]

    @property
    def all(self) -> list[tuple[int, int]]:
        return [
            (column, row)
            for row, (first, last) in self.spans.items()
            for column in range(first, last + 1)
        ]
