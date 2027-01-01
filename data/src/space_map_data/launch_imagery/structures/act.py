"""The lidar of the whole Australian Capital Territory of 2015, in the open files of
the NCI: LAS files of two kilometres, with heights over the sea (AHD).

The newer one of 2020 has to be ordered at elevation.fsdf.org.au.
"""

import io

import httpx
import laspy
from laspy.vlrs.vlrlist import VLRList
from pyproj import CRS, Transformer

from .fetch import remote

DATASET = "ACT2015"
FOLDER = f"rr1/Elevation/http/{DATASET}/z55/Mass_Points/LAS/Classified_Tiles/AHD"
THREDDS = "https://thredds.nci.org.au/thredds"
# The datum of 1994, and that of the photo: 1.5 m apart.
CRS_1994, _PHOTO_CRS = "EPSG:28355", "EPSG:7855"
# Bytes in a request, and points in a part.
_PART, _CHUNK = 1 << 25, 1_000_000


def fetch(client: httpx.Client, name: str) -> bytes:
    """A file as LAZ, on the datum of the photo."""
    to_photo = Transformer.from_crs(CRS_1994, _PHOTO_CRS, always_xy=True)
    out = io.BytesIO()
    link = f"{THREDDS}/fileServer/{FOLDER}/{name}.las"
    with laspy.open(remote(client, link, _PART)) as source:
        header = source.header
        header.vlrs = VLRList()
        header.add_crs(CRS(_PHOTO_CRS))
        with laspy.open(
            out, "w", header=header, do_compress=True, closefd=False
        ) as target:
            for part in source.chunk_iterator(_CHUNK):
                part.x, part.y = to_photo.transform(part.x, part.y)
                target.write_points(part)
    return out.getvalue()
