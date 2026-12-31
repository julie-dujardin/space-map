"""Normalize natural-body shape-model source files to Wavefront OBJ.

Covers every encoding the bodies manifests list: passthrough meshes Blender
reads directly (obj/ply/stl), gzip wrappers, Gaskell ICQ cube grids, the three
PDS plate-table dialects, lat/lon/radius grids (either column order), binary
SPICE DSK type-2 tessellations, Celestia CMOD meshes, and VRML2 IndexedFaceSet.
"""

import gzip
import logging
import math
import re
import shutil
import struct
from pathlib import Path

import numpy as np
import spiceypy as spice
from spiceypy.utils.exceptions import NotFoundError

log = logging.getLogger(__name__)

# Formats Blender imports as-is; the rest need normalising to OBJ first.
_BLENDER_NATIVE = frozenset({"obj", "ply", "stl"})

# Vertices/plates read per DSK call — the arrays are returned by value, so a
# whole 3M-plate segment in one call would materialise ~150 MB of Python floats.
_DSK_CHUNK = 50_000


def normalize_to_mesh(
    src: Path, fmt: str, work_dir: Path, *, lon_first: bool = False, scale: float = 1.0
) -> Path:
    """Return a Blender-importable mesh path for ``src`` (format ``fmt``).

    Passthrough formats return ``src`` unchanged; gzip wrappers are inflated;
    table/grid/VRML/ICQ dialects are converted to OBJ under ``work_dir``.
    ``lon_first`` flips a lat/lon grid's column order (see ``_parse_grid``).
    ``scale`` multiplies every coordinate — used to bring metre-unit archives
    into the km convention the rest of the shape-model pipeline assumes.
    """
    if scale != 1.0 and (
        fmt in _BLENDER_NATIVE or fmt.endswith(".gz") or src.suffix == ".gz"
    ):
        raise ValueError(f"scale unsupported for native mesh format {fmt!r}")
    if fmt in _BLENDER_NATIVE:
        return src
    if fmt.endswith(".gz") or src.suffix == ".gz":
        inflated = work_dir / src.name.removesuffix(".gz")
        with gzip.open(src, "rb") as fh, inflated.open("wb") as out:
            shutil.copyfileobj(fh, out)
        return inflated
    out = work_dir / (src.stem + ".obj")
    if fmt == "icq":
        icq_to_obj(src, out, scale=scale)
    elif fmt == "dsk":
        dsk_to_obj(src, out, scale=scale)
    elif fmt == "cmod":
        cmod_to_obj(src, out, scale=scale)
    elif fmt in ("pds-vertab", "wrl"):
        table_to_obj(src, out, lon_first=lon_first, scale=scale)
    else:
        raise ValueError(f"unknown mesh format {fmt!r} for {src.name}")
    return out


def cmod_to_obj(src: Path, dst: Path, *, scale: float) -> None:
    """Convert Celestia's binary triangle meshes from Y-up to body-fixed Z-up."""
    data = src.read_bytes()
    if not data.startswith(b"#celmodel_binary"):
        raise ValueError(f"{src}: expected a binary CMOD")
    offset = 16

    def read(fmt: str):
        nonlocal offset
        value = struct.unpack_from("<" + fmt, data, offset)
        offset += struct.calcsize("<" + fmt)
        return value[0] if len(value) == 1 else value

    def expect(token: int) -> None:
        if read("H") != token:
            raise ValueError(f"{src}: expected CMOD token {token} at {offset - 2}")

    base = 1
    with dst.open("w") as out:
        while offset < len(data):
            token = read("H")
            if token == 1001:
                while (prop := read("H")) != 1002:
                    if prop in (1003, 1004, 1014):
                        read("Hfff")
                    elif prop in (1005, 1006):
                        read("Hf")
                    elif prop == 1007:
                        _, _, size = read("HHH")
                        offset += size
                    elif prop == 1015:
                        read("H")
                    else:
                        raise ValueError(
                            f"{src}: unknown CMOD material property {prop}"
                        )
                continue
            if token != 1009:
                raise ValueError(f"{src}: expected CMOD mesh, got {token}")
            expect(1011)
            stride = 0
            position = None
            while (semantic := read("H")) != 1012:
                fmt = read("H")
                if fmt not in range(5):
                    raise ValueError(f"{src}: unknown CMOD vertex format {fmt}")
                if semantic == 0 and fmt == 2:
                    position = stride
                stride += (4, 8, 12, 16, 4)[fmt]
            expect(1013)
            count = read("I")
            if position is None or count == 0 or offset + count * stride > len(data):
                raise ValueError(f"{src}: invalid CMOD vertex block")
            vertices = np.ndarray(
                (count, 3),
                dtype="<f4",
                buffer=data,
                offset=offset + position,
                strides=(stride, 4),
            )
            for x, y, z in vertices.astype(float) * scale:
                out.write(f"v {x} {-z} {y}\n")
            offset += count * stride
            while (primitive := read("H")) != 1010:
                _, num = read("II")
                if primitive != 0 or num % 3 or offset + 4 * num > len(data):
                    raise ValueError(f"{src}: expected a CMOD triangle list")
                indices = np.frombuffer(data, dtype="<u4", count=num, offset=offset)
                if np.any(indices >= count):
                    raise ValueError(f"{src}: CMOD vertex index out of bounds")
                for a, b, c in indices.reshape(-1, 3).astype(int) + base:
                    out.write(f"f {a} {b} {c}\n")
                offset += 4 * num
            base += count
    if base == 1:
        raise ValueError(f"{src}: no CMOD vertices")


def icq_to_obj(src: Path, dst: Path, *, scale: float = 1.0) -> None:
    """Gaskell ICQ (Implicitly Connected Quadrilateral) → OBJ.

    Six q×q quad-grid cube faces; connectivity is implicit. Seam vertices are
    duplicated across faces — harmless, Blender's weld pass merges them.
    """
    tokens = src.read_text().split()
    q = int(tokens[0])
    per_face = (q + 1) * (q + 1)
    want = 1 + 6 * per_face * 3
    if len(tokens) < want:
        raise ValueError(f"{src}: expected {want} tokens for q={q}, got {len(tokens)}")
    with dst.open("w") as out:
        it = iter(tokens[1:want])
        for x, y, z in zip(it, it, it):
            if scale != 1.0:
                x, y, z = float(x) * scale, float(y) * scale, float(z) * scale
            out.write(f"v {x} {y} {z}\n")
        for face in range(6):
            base = 1 + face * per_face
            for i in range(q):
                for j in range(q):
                    a = base + i * (q + 1) + j
                    b = a + 1
                    c = a + (q + 1)
                    d = c + 1
                    out.write(f"f {a} {b} {d}\nf {a} {d} {c}\n")


def dsk_to_obj(src: Path, dst: Path, *, scale: float = 1.0) -> None:
    """Binary SPICE DSK (type 2, .bds) → OBJ.

    NAIF ships several shape models only as DSKs — Donaldjohanson (DLR SPG),
    the Dawn SPC cubes for Vesta and Ceres, Cassini's Enceladus. Vertices are
    already km in the body-fixed frame, plate indices already 1-based.
    Multi-segment files are concatenated with their indices rebased.
    """
    handle = spice.dasopr(str(src))
    try:
        with dst.open("w") as out:
            offset = 0
            dla = spice.dlabfs(handle)
            while True:
                nv, npl = spice.dskz02(handle, dla)
                for start in range(1, nv + 1, _DSK_CHUNK):
                    n = min(_DSK_CHUNK, nv - start + 1)
                    for x, y, z in spice.dskv02(handle, dla, start, n):
                        out.write(f"v {x * scale} {y * scale} {z * scale}\n")
                for start in range(1, npl + 1, _DSK_CHUNK):
                    n = min(_DSK_CHUNK, npl - start + 1)
                    for a, b, c in spice.dskp02(handle, dla, start, n):
                        out.write(f"f {a + offset} {b + offset} {c + offset}\n")
                offset += nv
                try:
                    dla = spice.dlafns(handle, dla)
                except NotFoundError:
                    break
    finally:
        spice.dascls(handle)


def table_to_obj(
    src: Path, dst: Path, *, lon_first: bool = False, scale: float = 1.0
) -> tuple[int, int]:
    """PDS plate table (.tab) or VRML2 IndexedFaceSet (.wrl) → OBJ."""
    is_wrl = src.suffix.lower() == ".wrl"
    verts, faces = _parse_wrl(src) if is_wrl else _parse_tab(src, lon_first=lon_first)
    nv = len(verts)
    for f in faces:
        if any(i < 1 or i > nv for i in f):
            raise ValueError(f"{src}: face index out of range: {f}")
    with dst.open("w") as out:
        for v in verts:
            out.write(f"v {v[0] * scale} {v[1] * scale} {v[2] * scale}\n")
        for f in faces:
            out.write(f"f {f[0]} {f[1]} {f[2]}\n")
    return nv, len(faces)


def _parse_vf(lines: list[list[str]]) -> tuple[list, list]:
    """Hudson/Thomas plate table: ``v x y z`` rows then ``f i j k`` rows."""
    verts, faces = [], []
    for parts in lines:
        if parts[0].lower() == "v":
            verts.append(tuple(float(x) for x in parts[1:4]))
        elif parts[0].lower() == "f":
            faces.append(tuple(int(float(x)) for x in parts[1:4]))
    return verts, faces


def _has_leading_index(rows: list[list[str]]) -> bool:
    """True if the block is prefixed with a 0/1-based running index column.

    PDS plate tables come both ways: a leading row index (idx x y z) or a
    trailing status flag (x y z flag). Only a leading index counts up
    row-by-row; distinguishing them decides whether the data is the first or
    last three columns.
    """
    if len(rows[0]) <= 3:
        return False
    sample = rows[: min(len(rows), 8)]
    start = int(float(sample[0][0]))
    if start not in (0, 1):
        return False
    return all(int(float(r[0])) == start + i for i, r in enumerate(sample))


def _parse_counts(lines: list[list[str]]) -> tuple[list, list]:
    """Numeric plate table: header counts, then vertex + plate rows.

    Rows carry the three data columns either first (with an optional trailing
    status flag) or after a leading running-index column; pick accordingly.
    """
    header = [int(float(x)) for x in lines[0]]
    nv = header[0]
    row = 1
    vrows = lines[row : row + nv]
    vcols = slice(1, 4) if _has_leading_index(vrows) else slice(0, 3)
    verts = [tuple(float(x) for x in parts[vcols]) for parts in vrows]
    row += nv
    if len(header) > 1:
        np_ = header[1]
    else:
        np_ = int(float(lines[row][0]))
        row += 1
    frows = lines[row : row + np_]
    fcols = slice(1, 4) if _has_leading_index(frows) else slice(0, 3)
    faces = [tuple(int(float(x)) for x in parts[fcols]) for parts in frows]
    return verts, faces


def _parse_grid(
    lines: list[list[str]], *, lon_first: bool = False
) -> tuple[list, list]:
    """Digital shape model: lat/lon/radius_km rows on a lat/lon grid.

    Column order varies by archive (Thomas: lat,lon,r; Stooke: lon,lat,r); the
    manifest's ``grid_order`` field declares which via ``lon_first``. Normalise
    to (lat, lon, radius).
    """
    raw = [(float(a), float(b), float(c)) for a, b, c in lines]
    rows = [(lat, lon, r) for lon, lat, r in raw] if lon_first else raw
    lats = sorted({r[0] for r in rows})
    lons = sorted({r[1] for r in rows})
    by_key = {(lat, lon): r for lat, lon, r in rows}
    verts, index = [], {}
    for lat in lats:
        for lon in lons:
            r = by_key.get((lat, lon))
            if r is None:
                continue
            la, lo = math.radians(lat), math.radians(lon)
            index[(lat, lon)] = len(verts) + 1
            verts.append(
                (
                    r * math.cos(la) * math.cos(lo),
                    r * math.cos(la) * math.sin(lo),
                    r * math.sin(la),
                )
            )
    faces = []
    wraps = math.isclose(lons[0] % 360.0, lons[-1] % 360.0)
    ncols = len(lons) - 1 if wraps else len(lons)
    for i in range(len(lats) - 1):
        for j in range(ncols):
            j2 = (j + 1) % len(lons)
            quad = [
                index.get((lats[i], lons[j])),
                index.get((lats[i], lons[j2])),
                index.get((lats[i + 1], lons[j2])),
                index.get((lats[i + 1], lons[j])),
            ]
            if None in quad:
                continue
            a, b, c, d = quad
            faces.append((a, b, c))
            faces.append((a, c, d))
    return verts, faces


def _parse_tab(src: Path, *, lon_first: bool = False) -> tuple[list, list]:
    lines = [ln.split() for ln in src.read_text().splitlines() if ln.strip()]
    if any(parts[0].lower() in ("v", "f") for parts in lines[:5]):
        verts, faces = _parse_vf(lines)
    elif len(lines[0]) == 3 and all(len(p) == 3 for p in lines[:50]):
        verts, faces = _parse_grid(lines, lon_first=lon_first)
    else:
        verts, faces = _parse_counts(lines)
    if not verts or not faces:
        raise ValueError(f"{src}: parsed {len(verts)} verts / {len(faces)} faces")
    # 0-based indices exist in the wild; normalize to OBJ's 1-based.
    lo = min(min(f) for f in faces)
    if lo == 0:
        faces = [(a + 1, b + 1, c + 1) for a, b, c in faces]
    elif lo != 1:
        raise ValueError(f"{src}: face indices start at {lo}")
    return verts, faces


def _parse_wrl(src: Path) -> tuple[list, list]:
    text = re.sub(r"#[^\n]*", "", src.read_text())
    pm = re.search(r"point\s*\[(.*?)\]", text, re.DOTALL)
    im = re.search(r"coordIndex\s*\[(.*?)\]", text, re.DOTALL)
    if not pm or not im:
        raise ValueError(f"{src}: no IndexedFaceSet point/coordIndex arrays found")
    coords = [float(x) for x in re.split(r"[,\s]+", pm.group(1).strip()) if x]
    verts = [tuple(coords[i : i + 3]) for i in range(0, len(coords), 3)]
    idx = [int(x) for x in re.split(r"[,\s]+", im.group(1).strip()) if x]
    faces, poly = [], []
    for i in idx:
        if i == -1:
            if len(poly) != 3:
                raise ValueError(f"{src}: non-triangle face with {len(poly)} verts")
            faces.append((poly[0] + 1, poly[1] + 1, poly[2] + 1))
            poly = []
        else:
            poly.append(i)
    if not verts or not faces:
        raise ValueError(f"{src}: parsed {len(verts)} verts / {len(faces)} faces")
    return verts, faces
