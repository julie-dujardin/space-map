"""The shape file: one file per shape, a JSON header and the Gaussians in binary.

Layout, little-endian:
- 4 bytes magic `NEBS`, u16 format version, u16 zero, u32 header length H.
- H bytes of UTF-8 JSON, padded with spaces to a multiple of 4.
- N x 3 float32 centres, N x 6 float32 covariances (xx, xy, xz, yy, yz, zz), then
  N x B float32 shares, B the number of bands.

Frame: pc about the shape's centre, x east, y north, z away from the observer, so
x, y, z are right-handed. The sky axes are in pc at `reference_distance_pc`. The
export scales x and y by the adopted distance over that one, and z too when
`depth_scales_with_distance` is true. Depth from velocity times a known age does
not scale. Depth from velocity times a fitted angular constant (arcsec per km/s)
scales.

Header fields:
- `version`, `gaussians` (N), `key`, `kind`, `source`, `data` (where the source
  file is, or null), `licence` {`id`, `note`}, or {`id`, `source`, `text`} for a
  licence that asks for its text and a link to the source to travel with the
  data (the Crab's GPL-3). `kind` is `measured` (built from
  the authors' data file) or `rebuilt-from-paper` (built from the model numbers the
  paper prints; `assumes` says where each one is).
- `centre` {`what`, `icrs_deg` [ra, dec] or null, `from`}: the point at the origin.
- `reference_distance_pc`, `depth_scales_with_distance`.
- `lighting`: `emission`, or `reflection` for light from a star.
- `extinction`: the extinction a source states for its totals, {`ebv` (the colour
  excess of the nebula's own light, with `r_v` where the source states one),
  `c_hbeta` (log10 at H-beta) or `a_v` (mag), `citation`, `works`}, or null.
- `brightness`: what sets the light of each part. `assumes`, `lacks`: lists of notes.
- `bands`: list of {`id`, `lines`, `total`, `follows` (optional)}. `total` is
  {`flux_cgs` (erg cm-2 s-1), `observed` (before extinction correction), `citation`,
  `works`, `note` (optional), `source` (optional: the Extended catalogue that gives
  it)} or null when no total is published. A band's shares sum to 1 over the whole
  shape. `works` lists the works behind a value, each {`short` (authors and year),
  `citation`, `url` (or null)}, so a client credits each.
  `follows` names the band whose shares a band takes, where its source gives no
  geometry of its own.
- `role`: `whole`, `coarse` or `detail`.
  - `coarse` has `regions`: list of {`region`, `file`, `coarse` [start, count],
    `share`}. Region r is an octant about the origin: bit 0 east, bit 1 north,
    bit 2 away. Its coarse Gaussians, those centred in it, are the run
    [start, start + count), which its detail file replaces. `share` has one value
    per band: the detail file's shares in that band sum to it.
  - `detail` has `region`.
"""

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

MAGIC = b"NEBS"
VERSION = 1
_PREFIX = struct.Struct("<4sHHI")
_COV_INDEX = ((0, 0), (0, 1), (0, 2), (1, 1), (1, 2), (2, 2))


@dataclass
class Shape:
    """Gaussians and the header that says what they rest on.

    `header` holds every JSON field except the counts, which come from the
    arrays. `covariances` is N x 3 x 3; `shares` is N x B.
    """

    header: dict[str, Any]
    centres: np.ndarray
    covariances: np.ndarray
    shares: np.ndarray
    bands: list[dict[str, Any]]

    @property
    def count(self) -> int:
        return len(self.centres)


def write(path: Path, shape: Shape) -> int:
    """Write the file and return its size in bytes."""
    data = encode(shape)
    path.write_bytes(data)
    return len(data)


def encode(shape: Shape) -> bytes:
    n, b = shape.count, len(shape.bands)
    if shape.shares.shape != (n, b):
        raise ValueError(f"shares {shape.shares.shape} for {n} Gaussians, {b} bands")
    header = dict(shape.header, gaussians=n, bands=shape.bands, version=VERSION)
    text = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode()
    text += b" " * (-len(text) % 4)
    cov = np.stack([shape.covariances[:, i, j] for i, j in _COV_INDEX], axis=1)
    body = b"".join(
        np.ascontiguousarray(a, dtype="<f4").tobytes()
        for a in (shape.centres, cov, shape.shares)
    )
    return _PREFIX.pack(MAGIC, VERSION, 0, len(text)) + text + body


def decode(data: bytes) -> Shape:
    if len(data) < _PREFIX.size:
        raise ValueError(f"not a version {VERSION} shape file")
    magic, version, _, size = _PREFIX.unpack_from(data)
    if magic != MAGIC or version != VERSION:
        raise ValueError(f"not a version {VERSION} shape file")
    start = _PREFIX.size
    header = json.loads(data[start : start + size])
    n, bands = header.pop("gaussians"), header.pop("bands")
    header.pop("version")
    arrays = np.frombuffer(data, dtype="<f4", offset=start + size).copy()
    if arrays.size != n * (9 + len(bands)):
        raise ValueError(f"{arrays.size} floats for {n} Gaussians")
    centres = arrays[: 3 * n].reshape(n, 3)
    packed = arrays[3 * n : 9 * n].reshape(n, 6)
    cov = np.empty((n, 3, 3), dtype=np.float32)
    for k, (i, j) in enumerate(_COV_INDEX):
        cov[:, i, j] = cov[:, j, i] = packed[:, k]
    shares = arrays[9 * n :].reshape(n, len(bands))
    return Shape(header, centres, cov, shares, bands)
