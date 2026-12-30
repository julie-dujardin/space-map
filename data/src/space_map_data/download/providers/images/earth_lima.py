"""Download the LIMA natural-colour mosaic of Antarctica for 80–82.5°S.

Sentinel-2 stops at 80°S and MOA is greyscale, so this ring fills the gap
between them. The USGS ArcGIS service draws layers 80–85
(``LANDSAT_15M_RGB_REF_0x``, the LIMA natural-colour mosaic, 15 m) in
EPSG:3031. The band reaches 0.5° beyond the ring on each side, for blending.
It is read at 40 m in windows of 4096² pixels (164 km).

Licence: public domain. Credit "LIMA Project (USGS, BAS, NASA, NSF)".

On-disk layout::

    sources/textures/surfaces/lima-ring/x<xmin>_y<ymax>.tif
    sources/textures/surfaces/lima-ring/metadata.json

A window file is an RGBA uint8 GeoTIFF in EPSG:3031. Pixel scale 40 m, the
tiepoint is the upper-left corner, and the file name gives that corner in
metres.
"""

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS

from .arcgis_polar import PolarExportDownloader

SERVICE = (
    "https://nimbus.cr.usgs.gov/arcgis/rest/services/Antarctica/"
    "USGS_EROS_Antarctica_LANDSAT/MapServer"
)


class EarthLimaDownloader(PolarExportDownloader):
    """Fetch the 80–82.5°S ring of LIMA at 40 m."""

    name = PROVIDERS.EARTH_LIMA
    title = "Landsat Image Mosaic of Antarctica (LIMA)"
    page_url = "https://lima.usgs.gov/"
    observers = (Observer(id=spacecraft_ids.LANDSAT_7, instrument="ETM+"),)
    service = SERVICE
    layers = "80,81,82,83,84,85"
    resolution = 40.0
    outer_lat = 79.5
    inner_lat = 83.0
    subdir = "lima-ring"
    credit = "LIMA Project (USGS, BAS, NASA, NSF)"
