"""Who made what the buildings and trees of a site come from."""

from collections import defaultdict

from ..sites import ImagerySite, Photo
from . import gsi
from .config import Structures
from .files import StructureFiles

_OPENSTREETMAP = "OpenStreetMap"
# That of the themes of Overture that the outlines are from.
_ODBL = "ODbL 1.0"
_LIDAR = "https://www.usgs.gov/3d-elevation-program"
_CANOPY = "https://registry.opendata.aws/dataforgood-fb-forestsv2/"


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
        {
            "organisation": "USGS",
            "source": _LIDAR,
            "license": "Public domain",
            "attribution": "Heights and trees: U.S. Geological Survey, "
            "3D Elevation Program lidar.",
        }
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
    if files.structures.models:
        # Each model is in a folder of its name.
        names = dict.fromkeys(
            model.file.partition("/")[0] for model in files.structures.models
        )
        credits.append(
            {
                "organisation": "NASA",
                "source": "https://github.com/nasa/NASA-3D-Resources",
                "license": "Public domain",
                "attribution": f"{', '.join(names)}: NASA 3D Resources.",
            }
        )
    return credits


def photo_attribution(files: StructureFiles, site: ImagerySite) -> str:
    """The credit line of a photo whose buildings are put upright."""
    outlines = ["© OpenStreetMap contributors (ODbL)", *_other_sources(files)]
    lines = " ".join(line for _, line in _pictures(files.structures, site))
    heights = (
        ", and with lidar of the USGS 3D Elevation Program"
        if files.structures.lidar
        else ", and with canopy heights of Meta and the World Resources Institute "
        "(CC BY 4.0), edited"
    )
    own = ", and of the vector tiles of the GSI" if files.structures.gsi else ""
    return (
        f"{lines} Buildings put upright with "
        f"outlines of {', '.join(outlines)}, through Overture Maps{own}{heights}."
    )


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
    found.pop(_OPENSTREETMAP, None)
    return dict(sorted(found.items()))
