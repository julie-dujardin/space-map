"""The lidar of the whole Australian Capital Territory of 2015, in the open files of
the NCI: LAS files of two kilometres, with heights over the sea (AHD).

That of 2020 has more points, but comes only by an order at elevation.fsdf.org.au.
"""

import io
import re
from collections.abc import Iterator

import httpx
import laspy
from laspy.vlrs.vlrlist import VLRList
from pyproj import CRS, Transformer

from .fetch import fetched

DATASET = "ACT2015"
_FOLDER = f"rr1/Elevation/http/{DATASET}/z55/Mass_Points/LAS/Classified_Tiles/AHD"
_THREDDS = "https://thredds.nci.org.au/thredds"
# The datum of 1994, and that of the photo: 1.5 m apart.
CRS_1994, _PHOTO_CRS = "EPSG:28355", "EPSG:7855"
# Bytes in a request, and points in a part.
_PART, _CHUNK = 1 << 25, 1_000_000


def links(client: httpx.Client, _bounds: tuple[float, ...]) -> Iterator[str]:
    """All files."""
    page = fetched(client, f"{_THREDDS}/catalog/{_FOLDER}/catalog.xml").decode()
    for name in re.findall(r'name="(\w+-C3-AHD_\w+)\.las"', page):
        yield _link(name)


def _link(name: str) -> str:
    return f"{_THREDDS}/fileServer/{_FOLDER}/{name}.las"


def fetch(client: httpx.Client, name: str) -> bytes:
    """A file as LAZ, on the datum of the photo."""
    to_photo = Transformer.from_crs(CRS_1994, _PHOTO_CRS, always_xy=True)
    file = io.BufferedReader(_Remote(client, name), _PART)
    out = io.BytesIO()
    with laspy.open(file) as source:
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


class _Remote(io.RawIOBase):
    """A file of the host, which can be larger than the memory."""

    def __init__(self, client: httpx.Client, name: str) -> None:
        self._client = client
        self._url = _link(name)
        response = client.head(self._url, headers={"Accept-Encoding": "identity"})
        response.raise_for_status()
        self._size, self._at = int(response.headers["Content-Length"]), 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._at = offset + (0, self._at, self._size)[whence]
        return self._at

    def readinto(self, buffer) -> int:
        end = min(self._at + min(len(buffer), _PART), self._size)
        if end <= self._at:
            return 0
        content = fetched(self._client, self._url, (self._at, end))
        buffer[: len(content)] = content
        self._at = end
        return len(content)
