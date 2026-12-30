"""Download the MOA greyscale mosaic of the South Pole disc at 125 m.

The USGS ArcGIS service ``USGS_EROS_Antarctica_Reference`` draws layer 126
(``MOA_125_HP1_090_230``, the Mosaic of Antarctica, 125 m, grey values
stretched 90–230) in EPSG:3031. The disc south of 82.5°S is read, with a
margin to 82°S for blending, in windows of 4096² pixels (512 km).

The service gives no edition, date or copyright text for the layer (checked
2026-12-08: ``copyrightText`` is empty). The name matches the MOA 2009 high-pass
product, but that is not confirmed.

Credit: the MOA team, Haran et al. and Scambos et al. 2007 (Remote Sensing of
Environment 111, 242–257). NSIDC distributes MOA freely.

On-disk layout::

    sources/textures/surfaces/moa-pole/x<xmin>_y<ymax>.tif
    sources/textures/surfaces/moa-pole/metadata.json

A window file is a grey + alpha uint8 GeoTIFF in EPSG:3031. Pixel scale 125 m,
the tiepoint is the upper-left corner, and the file name gives that corner in
metres.
"""

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS

from .arcgis_polar import PolarExportDownloader

SERVICE = (
    "https://nimbus.cr.usgs.gov/arcgis/rest/services/Antarctica/"
    "USGS_EROS_Antarctica_Reference/MapServer"
)


class EarthMoaDownloader(PolarExportDownloader):
    """Fetch the disc south of 82.5°S of MOA at 125 m."""

    name = PROVIDERS.EARTH_MOA
    title = "MODIS Mosaic of Antarctica (MOA)"
    page_url = "https://nsidc.org/data/nsidc-0593/versions/1"
    observers = (
        Observer(id=spacecraft_ids.TERRA, instrument="MODIS"),
        Observer(id=spacecraft_ids.AQUA, instrument="MODIS"),
    )
    service = SERVICE
    layers = "126"
    resolution = 125.0
    outer_lat = 82.0
    inner_lat = 90.0
    subdir = "moa-pole"
    credit = "MOA (Haran et al.; Scambos et al. 2007), USGS"
    grey = True
