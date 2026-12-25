"""Who made what the buildings and trees of a site come from."""

from collections import defaultdict

from ..sites import Photo
from .config import Structures
from .files import StructureFiles

_OPENSTREETMAP = "OpenStreetMap"
# That of the themes of Overture that the outlines are from.
_ODBL = "ODbL 1.0"
_LIDAR = "https://www.usgs.gov/3d-elevation-program"


def structure_credits(files: StructureFiles, photo: Photo) -> list[dict]:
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
        {
            "organisation": "USGS",
            "source": _LIDAR,
            "license": "Public domain",
            "attribution": "Heights and trees: U.S. Geological Survey, "
            "3D Elevation Program lidar.",
        },
        {
            "organisation": photo.organisation,
            "source": photo.source,
            "license": photo.license,
            "attribution": _of_every_year(files.structures, photo),
        },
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


def photo_attribution(files: StructureFiles, photo: Photo) -> str:
    """The credit line of a photo whose buildings are put upright."""
    outlines = ["© OpenStreetMap contributors (ODbL)", *_other_sources(files)]
    return (
        f"{_of_every_year(files.structures, photo)} Buildings put upright with "
        f"outlines of {', '.join(outlines)}, through Overture Maps, and with "
        "lidar of the USGS 3D Elevation Program."
    )


def _of_every_year(structures: Structures, photo: Photo) -> str:
    """The credit line of ``photo`` with the years of all flights."""
    years = sorted(str(flight.year) for flight in structures.flights)
    named = " and ".join(filter(None, (", ".join(years[:-1]), years[-1])))
    return photo.attribution.replace(str(photo.year), named)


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
