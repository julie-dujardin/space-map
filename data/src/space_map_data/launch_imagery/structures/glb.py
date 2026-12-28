"""Plain glTF binaries, for ``pack`` to compress."""

import io
import json
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

_FLOAT, _UINT = 5126, 5125


@dataclass(frozen=True)
class Mesh:
    """One draw. Its name is also that of its material."""

    name: str
    # By their glTF names.
    attributes: dict[str, np.ndarray]
    triangles: np.ndarray
    picture: Image.Image | None = None
    # Where its node is, which then has its name.
    hinge: tuple[float, float, float] | None = None


def write(path: Path, meshes: list[Mesh]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(binary(meshes))


def binary(meshes: list[Mesh]) -> bytes:
    blob = bytearray()
    views, accessors, images, materials = [], [], [], []

    def view(content: bytes) -> int:
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(content)})
        blob.extend(content)
        blob.extend(bytes(-len(blob) % 4))
        return len(views) - 1

    def accessor(values: np.ndarray, kind: str, component: int) -> int:
        entry = {
            "bufferView": view(values.tobytes()),
            "componentType": component,
            "count": len(values),
            "type": kind,
            # The format wants them for positions.
            "min": values.reshape(len(values), -1).min(0).tolist(),
            "max": values.reshape(len(values), -1).max(0).tolist(),
        }
        accessors.append(entry)
        return len(accessors) - 1

    entries = []
    for mesh in meshes:
        surface: dict = {"metallicFactor": 0, "roughnessFactor": 1}
        if mesh.picture:
            content = io.BytesIO()
            mesh.picture.save(content, "PNG")
            surface["baseColorTexture"] = {"index": len(images)}
            images.append(
                {"bufferView": view(content.getvalue()), "mimeType": "image/png"}
            )
        materials.append({"name": mesh.name, "pbrMetallicRoughness": surface})
        primitive = {
            "attributes": {
                name: accessor(values.astype("<f4"), f"VEC{values.shape[1]}", _FLOAT)
                for name, values in mesh.attributes.items()
            },
            "indices": accessor(mesh.triangles.ravel().astype("<u4"), "SCALAR", _UINT),
            "material": len(materials) - 1,
        }
        entries.append({"name": mesh.name, "primitives": [primitive]})
    count = range(len(meshes))
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(count)}],
        "nodes": [
            {"mesh": number}
            | ({"name": mesh.name, "translation": mesh.hinge} if mesh.hinge else {})
            for number, mesh in enumerate(meshes)
        ],
        "meshes": entries,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    if images:
        document["images"] = images
        document["textures"] = [{"source": number} for number in range(len(images))]
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob))
        + struct.pack("<I4s", len(text), b"JSON")
        + text
        + struct.pack("<I4s", len(blob), b"BIN\0")
        + blob
    )
