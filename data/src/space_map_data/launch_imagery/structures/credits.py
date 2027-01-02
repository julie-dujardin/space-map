"""Who made what the buildings and trees of a site come from."""

from collections import defaultdict

from .. import sheets
from ..sites import ImagerySite, Photo
from ..squares import (
    BEV_ALS,
    GREATER_HOBART,
    HRDEM,
    ICGC,
    LIDAR_HD,
    LIDAR_HD_REUNION,
    REDIAM,
)
from . import act, bdtopo, gsi, prints
from .config import Structures
from .files import StructureFiles

_OPENSTREETMAP = "OpenStreetMap"
# That of the themes of Overture that the outlines are from.
_ODBL = "ODbL 1.0"
_CANOPY = "https://registry.opendata.aws/dataforgood-fb-forestsv2/"


def _lidar(organisation: str, source: str, license: str, words: str) -> dict[str, str]:
    return {
        "organisation": organisation,
        "source": source,
        "license": license,
        "attribution": f"Heights and trees: {words}",
    }


def _new_zealand(organisation: str, owner: str, name: str, doi: str) -> dict[str, str]:
    return _lidar(
        organisation,
        f"https://doi.org/10.5069/{doi}",
        "CC BY 4.0",
        # The owners give the words for derived works.
        f"made from the lidar of {name}, through OpenTopography (CC BY 4.0). Copyright "
        "in the underlying dataset from which this work has been derived is owned by "
        f"{owner}.",
    )


_CANELEVATION = _lidar(
    "Natural Resources Canada",
    "https://open.canada.ca/data/en/dataset/7069387e-9986-4297-9f55-0288e9676947",
    "OGL-Canada 2.0",
    # The words that the licence asks for.
    "Natural Resources Canada, CanElevation Series. Contains information licensed "
    "under the Open Government Licence – Canada.",
)
_LIDAR_HD = _lidar(
    "IGN France",
    "https://www.data.gouv.fr/datasets/mns-lidar-hd",
    bdtopo.LICENSE,
    # The licence asks for the source and its date.
    "IGN, LiDAR HD, {date}. Edited by Space Map.",
)
# What is known of a point cloud by its name, without its year, and of all others. A
# credit can have a place for its {date}, a day or that year.
_LIDARS = {
    "NZ23_Hawkes": _new_zealand(
        "NIWA",
        "National Institute of Water and Atmospheric Research Limited (NIWA)",
        "Hawke's Bay, New Zealand 2023 - 2024",
        "G9Q81B9R",
    ),
    "NZ16_Canterbury": _new_zealand(
        "Environment Canterbury",
        "Environment Canterbury Regional Council",
        "Canterbury, New Zealand 2016 - 2017",
        "G9707ZJH",
    ),
    "NZ24_Auckland2": _new_zealand(
        "Auckland Council",
        "Auckland Council",
        "Auckland Part 2, New Zealand 2024",
        "G9M906V9",
    ),
    "NZ21_South": _new_zealand(
        "Environment Southland",
        "Environment Southland",
        "Southland, New Zealand 2020 - 2024",
        "G9TM78B1",
    ),
    act.DATASET: _lidar(
        "ACT Government",
        "https://thredds.nci.org.au/thredds/catalog/rr1/Elevation/http/ACT2015/catalog.html",
        "CC BY 4.0",
        "made from “ACT Elevation Acquisition 2015” ©Australian Capital Territory, "
        "through the NCI.",
    ),
    GREATER_HOBART: _lidar(
        "Geoscience Australia",
        "https://thredds.nci.org.au/thredds/catalog/rr1/Elevation/http/"
        "Tasmania_LIDAR_2013/catalog.html",
        "CC BY 4.0",
        "made from the lidar of Greater Hobart 2013, © Commonwealth of Australia "
        "(Geoscience Australia) 2014, CC BY 4.0, through the NCI.",
    ),
    "swisssurface3d": _lidar(
        "swisstopo",
        "https://www.swisstopo.admin.ch/en/height-model-swisssurface3d",
        "OGD swisstopo",
        "©swisstopo, swissSURFACE3D. Edited by Space Map.",
    ),
    "3dm_nw": _lidar(
        "Geobasis NRW",
        "https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/",
        "dl-de/zero-2-0",
        "Geobasis NRW, 3D-Messdaten. Edited by Space Map.",
    ),
    "laser_by": _lidar(
        "Bayerische Vermessungsverwaltung",
        "https://geodaten.bayern.de/opengeodata/OpenDataDetail.html?pn=laserdaten",
        "CC BY 4.0",
        "Bayerische Vermessungsverwaltung – www.geodaten.bayern.de. Edited by Space Map.",
    ),
    "als_bb": _lidar(
        "GeoBasis-DE/LGB",
        "https://data.geobasis-bb.de/geobasis/daten/als/",
        "dl-de/by-2-0",
        "© GeoBasis-DE/LGB, dl-de/by-2-0. Edited by Space Map.",
    ),
    "dom1_hh": _lidar(
        "LGV Hamburg",
        "https://suche.transparenz.hamburg.de/dataset/digitales-hoehenmodell-hamburg-bdom8",
        "dl-de/by-2-0",
        "Freie und Hansestadt Hamburg, Landesbetrieb Geoinformation und Vermessung "
        "(LGV), dl-de/by-2-0. Edited by Space Map.",
    ),
    "dom1_he": _lidar(
        "HVBG",
        "https://gds.hessen.de/",
        "dl-de/zero-2-0",
        "Hessische Verwaltung für Bodenmanagement und Geoinformation (HVBG). Edited by "
        "Space Map.",
    ),
    "dom1_ni": _lidar(
        "LGLN",
        "https://ni-lgln-opengeodata.hub.arcgis.com/",
        "CC BY 4.0",
        # The year of the download, which the terms ask for.
        "© GeoBasis-DE/LGLN 2026. Edited by Space Map.",
    ),
    "TH": _lidar(
        "GDI-Th",
        "https://geoportal.thueringen.de/gdi-th/download-offene-geodaten",
        "CC BY 4.0",
        # The words that the terms ask for.
        "airborne laser scanning {date}, © GDI-Th / CC BY 4.0. Edited by Space Map.",
    ),
    BEV_ALS: _lidar(
        "BEV",
        "https://data.bev.gv.at/",
        "CC BY 4.0",
        "© Bundesamt für Eich- und Vermessungswesen (BEV) and the states of Austria. "
        "Edited by Space Map.",
    ),
    REDIAM: _lidar(
        "Junta de Andalucía",
        "https://portalrediam.cica.es/geonetwork/srv/api/records/"
        "fb916b4f-76c4-4d8f-a3d2-4fd3641e509d",
        "CC BY 4.0",
        # The terms of the portal ask for the source and its date.
        "REDIAM, Junta de Andalucía, MDE del PNOA-LiDAR de Andalucía 2020-21, {date}. "
        "Edited by Space Map.",
    ),
    "PNOA": _lidar(
        "IGN",
        "https://pnoa.ign.es/pnoa-lidar",
        "CC BY 4.0",
        # The words that the IGN asks for on derived works.
        "Obra derivada de LiDAR-PNOA-cob3 2022-2025 CC-BY 4.0 scne.es.",
    ),
    ICGC: _lidar(
        "ICGC",
        "https://www.icgc.cat/en/Geoinformation-and-Maps/Data-and-products/Elevations/"
        "Territorial-elevations/Elevation-models",
        "CC BY 4.0",
        # The words of the ICGC for derived works.
        "derived from the surface and elevation models of Catalonia 1 m (lidar "
        "2021-2023) of the Institut Cartogràfic i Geològic de Catalunya (ICGC), used "
        "under a CC BY 4.0 license.",
    ),
    **{
        ahn: _lidar(
            "AHN",
            "https://www.ahn.nl/dataroom",
            "CC BY 4.0",
            f"Actueel Hoogtebestand Nederland, {ahn}. Edited by Space Map.",
        )
        for ahn in ("AHN5", "AHN6")
    },
    "lgia_las": _lidar(
        "LĢIA",
        "https://www.lgia.gov.lv/en/atvertie-dati",
        "CC BY 4.0",
        "© Latvian Geospatial Information Agency (LĢIA), base data of the digital "
        "elevation model. Edited by Space Map.",
    ),
    sheets.DATASET: _lidar(
        "GUGiK",
        "https://www.geoportal.gov.pl/pl/dane/dane-pomiarowe-lidar-lidar/",
        "Open data",
        "GUGiK, geoportal.gov.pl, {date}. Edited by Space Map.",
    ),
    "ea_lidar": _lidar(
        "Environment Agency",
        "https://ckan.publishing.service.gov.uk/dataset/national-lidar-programme",
        "OGL v3.0",
        # The words that the publisher asks for.
        "© Environment Agency copyright and/or database right 2022. All rights "
        "reserved. Edited by Space Map.",
    ),
    "nls_laser": _lidar(
        "NLS Finland",
        "https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/"
        "datasets-and-interfaces/product-descriptions/laser-scanning-data-05-p",
        "CC BY 4.0",
        # The licence asks for the name of the product and the time of the delivery.
        "contains data from the National Land Survey of Finland laser scanning data "
        "{date}, delivered 01/2027. Edited by Space Map.",
    ),
    "laserdata_skog": _lidar(
        "Lantmäteriet",
        "https://www.lantmateriet.se/sv/geodata/vara-produkter/produktlista/"
        "laserdata-nedladdning-skog/",
        "CC BY 4.0",
        # The terms ask for the name of the product and a word on changes.
        "Laserdata Nedladdning, skog, {date}, ©Lantmäteriet, CC BY 4.0. Edited by "
        "Space Map.",
    ),
    "dhm_dk": _lidar(
        "Klimadatastyrelsen",
        "https://dmikg.dk/om-dmi-kort-og-grunddata/vilkaar-og-priser",
        "CC BY 4.0",
        "Klimadatastyrelsen, Danmarks Højdemodel, CC BY 4.0. Edited by Space Map.",
    ),
    "dmpok_cz": _lidar(
        "ČÚZK",
        "https://geoportal.cuzk.gov.cz/",
        "CC BY 4.0",
        "ČÚZK, {date}. Edited by Space Map.",
    ),
    "GTA_2023": _CANELEVATION,
    "ON_Sudbury_UTM17_2023": _CANELEVATION,
    "Inuvik_UTM8_2021": _CANELEVATION,
    **dict.fromkeys(
        HRDEM,
        _CANELEVATION
        | {
            "source": "https://open.canada.ca/data/en/dataset/"
            "957782bf-847c-4644-a757-e383c0057995"
        },
    ),
    "maaruum_tava": _lidar(
        "Maa- ja Ruumiamet",
        "https://geoportaal.maaruum.ee/eng/spatial-data/elevation-data/"
        "download-elevation-data-p664.html",
        "Estonian open data licence",
        # The licence asks for the title, the year, its owner and its own address.
        "elevation data {date}, Republic of Estonia Land and Spatial Development Board "
        "(geoportaal.maaruum.ee/opendata-licence). Edited by Space Map.",
    ),
    LIDAR_HD: _LIDAR_HD,
    LIDAR_HD_REUNION: _LIDAR_HD,
    "fri_spl": _lidar(
        "Ontario MNR",
        "https://geohub.lio.gov.on.ca/maps/"
        "lio::forest-resources-inventory-leaf-on-lidar/about",
        "OGL-Ontario 1.0",
        "Ontario Ministry of Natural Resources, Forest Resources Inventory. Contains "
        "information licensed under the Open Government Licence – Ontario.",
    ),
}
_USGS = _lidar(
    "USGS",
    "https://www.usgs.gov/3d-elevation-program",
    "Public domain",
    "U.S. Geological Survey, 3D Elevation Program lidar.",
)


def structure_credits(files: StructureFiles, site: ImagerySite) -> list[dict]:
    """The credits of the meshes: ``organisation``, ``source``, ``license`` and
    ``attribution`` of each."""
    others = _other_sources(files)
    credits = [
        {
            "organisation": "OpenStreetMap",
            "source": "https://www.openstreetmap.org/copyright",
            "license": _ODBL,
            "attribution": "Buildings: © OpenStreetMap contributors (ODbL), "
            "through Overture Maps.",
        },
        *(
            [
                {
                    "organisation": "GSI",
                    "source": gsi.SOURCE,
                    "license": "PDL 1.0",
                    "attribution": "Buildings: made by editing the vector tiles of "
                    "the Geospatial Information Authority of Japan (GSI), "
                    "国土地理院ベクトルタイル提供実験.",
                }
            ]
            if files.structures.gsi
            else []
        ),
        *(
            [
                {
                    "organisation": "IGN France",
                    "source": bdtopo.SOURCE,
                    "license": bdtopo.LICENSE,
                    # The licence asks for the source and its date.
                    "attribution": f"Buildings: IGN, BD TOPO®, {day}. Edited by "
                    "Space Map.",
                }
            ]
            if (day := files.bdtopo_updated)
            else []
        ),
        (_own_lidar(files) or _USGS)
        if files.structures.lidar
        else {
            "organisation": "Meta / WRI",
            "source": _CANOPY,
            "license": "CC BY 4.0",
            "attribution": "Trees: Meta and World Resources Institute (WRI), 2026, "
            "Version 2 High Resolution Canopy Height Maps (CHMv2). Source imagery "
            "for CHM © 2016 Vantor. Edited by Space Map.",
        },
        *(
            {
                "organisation": photo.organisation,
                "source": photo.source,
                "license": photo.license,
                "attribution": line,
            }
            for photo, line in _pictures(files.structures, site)
        ),
    ]
    if others:
        credits.insert(
            1,
            {
                "organisation": "Overture Maps Foundation",
                "source": "https://docs.overturemaps.org/attribution/",
                "license": ", ".join(sorted(set().union(*others.values()))),
                "attribution": f"Buildings: {', '.join(others)}, "
                "through Overture Maps.",
            },
        )
    placed = dict.fromkeys(model.file for model in files.structures.models)
    # Each of NASA's is in a folder of its name.
    if names := dict.fromkeys(
        file.partition("/")[0] for file in placed if file not in prints.PRINTS
    ):
        credits.append(
            {
                "organisation": "NASA",
                "source": "https://github.com/nasa/NASA-3D-Resources",
                "license": "Public domain",
                "attribution": f"{', '.join(names)}: NASA 3D Resources.",
            }
        )
    credits += [
        {
            "organisation": own.author,
            "source": own.source,
            "license": own.license,
            "attribution": f"3D model of the {own.name}: {own.author} ({own.license}). "
            "Edited by Space Map.",
        }
        for file, own in prints.PRINTS.items()
        if file in placed
    ]
    return credits


def ground_credit(files: StructureFiles) -> dict[str, str]:
    """The credit of the ground that is made from the lidar."""
    credit = _own_lidar(files) or _USGS
    line = credit["attribution"].replace("Heights and trees: ", "Ground: ")
    return credit | {"attribution": line}


def photo_attribution(files: StructureFiles, site: ImagerySite) -> str:
    """The credit line of a photo whose buildings are put upright."""
    outlines = ["© OpenStreetMap contributors (ODbL)", *_other_sources(files)]
    lidar = "the USGS 3D Elevation Program"
    if own := _own_lidar(files):
        said = ", ".join(filter(None, (own["license"], files.lidar_updated)))
        lidar = f"{own['organisation']} ({said}), edited"
    lines = " ".join(line for _, line in _pictures(files.structures, site))
    heights = (
        f", and with lidar of {lidar}"
        if files.structures.lidar
        else ", and with canopy heights of Meta and the World Resources Institute "
        "(CC BY 4.0), edited"
    )
    own = ", and of the vector tiles of the GSI" if files.structures.gsi else ""
    if day := files.bdtopo_updated:
        own = f", and of the BD TOPO® of the IGN, {day}"
    return (
        f"{lines} Buildings put upright with "
        f"outlines of {', '.join(outlines)}, through Overture Maps{own}{heights}."
    )


def _own_lidar(files: StructureFiles) -> dict | None:
    """What is known of its point cloud, if that is not of the USGS."""
    name, _, year = (files.structures.lidar or "").partition("-")
    if not (known := _LIDARS.get(name)):
        return None
    line = known["attribution"].replace("{date}", files.lidar_updated or year)
    return known | {"attribution": line}


def _pictures(structures: Structures, site: ImagerySite) -> list[tuple[Photo, str]]:
    """The photo of ``site`` and that of the other years, if it is of another
    collection, each with its credit line for all of its flights."""
    out = []
    if not site.photo:
        return out
    first = site.photo.year
    for photo in filter(None, (site.photo, site.others)):
        years = sorted(
            str(flight.year)
            for flight in structures.flights
            if not site.others or (flight.year == first) == (photo is site.photo)
        )
        named = " and ".join(filter(None, (", ".join(years[:-1]), years[-1])))
        out.append((photo, photo.attribution.replace(str(photo.year), named)))
    return out


def _other_sources(files: StructureFiles) -> dict[str, set[str]]:
    """The licences of each data set in the outlines but OpenStreetMap."""
    found = defaultdict(set)
    for kind in ("building", "infrastructure"):
        for row in files.outlines(kind):
            for source in row["sources"]:
                licence = source["license"] or _ODBL
                found[source["dataset"]].add(licence.replace("ODbL-", "ODbL "))
    # They have credits of their own.
    for name in (_OPENSTREETMAP, bdtopo.DATASET):
        found.pop(name, None)
    return dict(sorted(found.items()))
