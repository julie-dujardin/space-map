"""The buildings of the BD TOPO, the official map of France."""

import json
import logging

import httpx
import shapely

from space_map_data.download.downloader import DownloadError

from ..grid import Box
from .fetch import fetched

log = logging.getLogger(__name__)

SOURCE = "https://geoservices.ign.fr/bdtopo"
DATASET = "BD TOPO"
LICENSE = "Licence Ouverte 2.0"
_WFS = "https://data.geopf.fr/wfs/ows"
# Features in an answer.
_PAGE = 1000
# States of what does not stand yet.
_PLANNED = "En projet", "En construction"


def fetch(client: httpx.Client, box: Box) -> bytes:
    """The buildings that touch ``box``, as GeoJSON."""
    found = features(client, "BDTOPO_V3:batiment", "cleabs", box.bounds)
    if not found:
        raise DownloadError(f"the {DATASET} has no building on {box}")
    log.info("%d buildings of the %s", len(found), DATASET)
    return json.dumps({"type": "FeatureCollection", "features": found}).encode()


def features(
    client: httpx.Client,
    layer: str,
    order: str,
    bounds: tuple[float, float, float, float],
) -> list[dict]:
    """What a layer of the WFS of the IGN has on some degrees, in the ``order`` of a
    property."""
    west, south, east, north = bounds
    query = httpx.QueryParams(
        {
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": layer,
            "SRSNAME": "EPSG:4326",
            "BBOX": f"{south},{west},{north},{east},urn:ogc:def:crs:EPSG::4326",
            "SORTBY": order,
            "COUNT": _PAGE,
            "OUTPUTFORMAT": "application/json",
        }
    )
    found: list[dict] = []
    while True:
        page = json.loads(
            fetched(client, f"{_WFS}?{query.set('STARTINDEX', len(found))}")
        )
        found += page["features"]
        if len(found) >= page["numberMatched"]:
            return found
        if not page["features"]:
            raise DownloadError(f"{_WFS} has no more of {layer} after {len(found)}")


def read(content: bytes) -> list[dict]:
    """The rows of `fetch` that stand, as Overture has them."""
    rows = []
    for feature in json.loads(content)["features"]:
        said = feature["properties"]
        if said["etat_de_l_objet"] in _PLANNED:
            continue
        shape = shapely.force_2d(shapely.geometry.shape(feature["geometry"]))
        parts = shapely.get_parts(shape)
        rows.append(
            {
                "id": said["cleabs"],
                "geometry": parts[0] if len(parts) == 1 else shape,
                "names": None,
                "class": None,
                "height": said["hauteur"] or None,
                "num_floors": said["nombre_d_etages"] or None,
                "is_underground": False,
                # Without a time: that of a row is of any change to it.
                "sources": [
                    {
                        "property": "",
                        "dataset": DATASET,
                        "license": LICENSE,
                        "update_time": None,
                    }
                ],
            }
        )
    return rows


def updated(content: bytes) -> str:
    """The day of the last change to the buildings of `fetch`."""
    return max(
        said["date_modification"] or said["date_creation"]
        for feature in json.loads(content)["features"]
        for said in (feature["properties"],)
    )[:10]
