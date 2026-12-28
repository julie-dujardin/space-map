"""Who made what the buildings and trees of a site come from."""

from collections import defaultdict

from ..sites import ImagerySite, Photo
from ..squares import HRDEM
from . import act, bdtopo, gsi, prints
from .config import Structures
from .files import StructureFiles

_OPENSTREETMAP = "OpenStreetMap"
# That of the themes of Overture that the outlines are from.
_ODBL = "ODbL 1.0"
_CANOPY = "https://registry.opendata.aws/dataforgood-fb-forestsv2/"
_CANELEVATION = {
    "organisation": "Natural Resources Canada",
    "source": "https://open.canada.ca/data/en/dataset/"
    "7069387e-9986-4297-9f55-0288e9676947",
    "license": "OGL-Canada 2.0",
    # The words that the licence asks for.
    "attribution": "Heights and trees: Natural Resources Canada, CanElevation Series. "
    "Contains information licensed under the Open Government Licence – Canada.",
}
# What is known of a point cloud by its name, without its year, and of all others.
_LIDARS = {
    "NZ23_Hawkes": {
        "organisation": "NIWA",
        "source": "https://doi.org/10.5069/G9Q81B9R",
        "license": "CC BY 4.0",
        # NIWA gives the words for derived works.
        "attribution": "Heights and trees: made from the lidar of Hawke's Bay, "
        "New Zealand 2023 - 2024, through OpenTopography (CC BY 4.0). Copyright in "
        "the underlying dataset from which this work has been derived is owned by "
        "National Institute of Water and Atmospheric Research Limited (NIWA).",
    },
    "swisssurface3d": {
        "organisation": "swisstopo",
        "source": "https://www.swisstopo.admin.ch/en/height-model-swisssurface3d",
        "license": "OGD swisstopo",
        "attribution": "Heights and trees: ©swisstopo, swissSURFACE3D. Edited by "
        "Space Map.",
    },
    "3dm_nw": {
        "organisation": "Geobasis NRW",
        "source": "https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/",
        "license": "dl-de/zero-2-0",
        "attribution": "Heights and trees: Geobasis NRW, 3D-Messdaten. Edited by "
        "Space Map.",
    },
    **{
        ahn: {
            "organisation": "AHN",
            "source": "https://www.ahn.nl/dataroom",
            "license": "CC BY 4.0",
            "attribution": f"Heights and trees: Actueel Hoogtebestand Nederland, "
            f"{ahn}. Edited by Space Map.",
        }
        for ahn in ("AHN5", "AHN6")
    },
    "GTA_2023": _CANELEVATION,
    "ON_Sudbury_UTM17_2023": _CANELEVATION,
    HRDEM: _CANELEVATION
    | {
        "source": "https://open.canada.ca/data/en/dataset/"
        "957782bf-847c-4644-a757-e383c0057995"
    },
    "fri_spl": {
        "organisation": "Ontario MNR",
        "source": "https://geohub.lio.gov.on.ca/maps/"
        "lio::forest-resources-inventory-leaf-on-lidar/about",
        "license": "OGL-Ontario 1.0",
        "attribution": "Heights and trees: Ontario Ministry of Natural Resources, "
        "Forest Resources Inventory. Contains information licensed under the Open "
        "Government Licence – Ontario.",
    },
    act.DATASET: {
        "organisation": "ACT Government",
        "source": "https://thredds.nci.org.au/thredds/catalog/rr1/Elevation/http/ACT2015/catalog.html",
        "license": "CC BY 4.0",
        "attribution": "Heights and trees: made from “ACT Elevation Acquisition "
        "2015” ©Australian Capital Territory, through the NCI.",
    },
}
_USGS = {
    "organisation": "USGS",
    "source": "https://www.usgs.gov/3d-elevation-program",
    "license": "Public domain",
    "attribution": "Heights and trees: U.S. Geological Survey, "
    "3D Elevation Program lidar.",
}


def structure_credits(files: StructureFiles, site: ImagerySite) -> list[dict]:
    """The credits of the meshes: ``organisation``, ``source``, ``license`` and
    ``attribution`` of each."""
    others = _other_sources(files)
    credits = [
        {
            "organisation": "OpenStreetMap contributors",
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
        (_own_lidar(files.structures) or _USGS)
        if files.structures.lidar
        else {
            "organisation": "Meta and World Resources Institute",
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


def photo_attribution(files: StructureFiles, site: ImagerySite) -> str:
    """The credit line of a photo whose buildings are put upright."""
    outlines = ["© OpenStreetMap contributors (ODbL)", *_other_sources(files)]
    lidar = "the USGS 3D Elevation Program"
    if own := _own_lidar(files.structures):
        lidar = f"{own['organisation']} ({own['license']}), edited"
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


def _own_lidar(structures: Structures) -> dict | None:
    """What is known of its point cloud, if that is not of the USGS."""
    return _LIDARS.get((structures.lidar or "").partition("-")[0])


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
