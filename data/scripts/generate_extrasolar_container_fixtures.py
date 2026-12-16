"""Write small extrasolar container files for the frontend parser test.

The production writer (`export/extrasolar/container.py`) encodes them, so the
frontend test ([frontend/src/lib/fetch/extrasolar/container.test.ts]) reads
the same bytes as a real export. `expected.json` holds the values the test
compares with. The fixtures are committed; regenerate them after a change of
the container format.

    cd data && uv run python scripts/generate_extrasolar_container_fixtures.py
"""

import json
import struct
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "data" / "src"))

from space_map_data.export.extrasolar import container, nebulae, render
from space_map_data.export.extrasolar.container import Column
from space_map_data.extrasolar.galaxies import structure
from space_map_data.extrasolar.tables import CROSS_ID

OUTPUT_DIR = REPO_ROOT / "frontend/src/lib/fetch/extrasolar/__fixtures__"
TOKEN = b"0123456789abcdef"

TILE_PIXEL = 335040
TILE_LEVEL = 8
TILE_TABLE = 1

NODE_CENTRE = (-8.0, 8.0, -8.0)
NODE_HALF = 8.0
NODE_CHILD_RANGE = (0.0, 12.5, 0.0, 0.0, 3.25, 0.0, 0.0, 0.0)
NODE_DEPTH = 14
# A node of the nebula tree: its ranges are those of the nebulae.
NEBULA_CHILD_RANGE = (0.0, 0.0, 0.0, 0.0, 6.5, 0.0, 0.0, 0.0)
NEBULA_IDS = (2**40 + 3, 2**40 + 9)
NEBULA_NAMES = ("Ring Nebula", None)


def tile_columns() -> list[Column]:
    cross = pa.array(
        [
            [
                {"catalogue": "gaia", "release": "dr4", "catalogue_id": "123"},
                {"catalogue": "hip", "release": "2007", "catalogue_id": "32349"},
            ],
            None,
            [
                {"catalogue": "hip", "release": "2007", "catalogue_id": "7"},
                {"catalogue": "iau", "release": "wgsn", "catalogue_id": "Sîrius"},
                {"catalogue": "gaia", "release": "dr4", "catalogue_id": "9"},
            ],
        ],
        pa.list_(CROSS_ID),
    )
    return [
        Column("id", "id", pa.array([22137869, 2**53 - 1, 564339647], pa.int64())),
        Column("ra", "float64", pa.array([101.287, None, -3.25])),
        Column("mag", "float32", pa.array([-1.5, 2.25, None], pa.float32())),
        Column("flag", "bool", pa.array([True, None, False])),
        Column("i8", "int8", pa.array([-128, 0, 127], pa.int8())),
        Column("i16", "int16", pa.array([None, -5, 7], pa.int16())),
        Column("i32", "int32", pa.array([-2147483648, 1, 2147483647], pa.int32())),
        Column("u8", "uint8", pa.array([0, 200, 255], pa.uint8())),
        Column("u16", "uint16", pa.array([65535, 1, None], pa.uint16())),
        Column("mask", "uint32", pa.array([2, 0, 4294967295], pa.uint32())),
        Column("name", "string", pa.array(["α Cen", None, ""])),
        Column("source", "dict", pa.array(["gaia-dr4", "hipparcos-2007", None])),
        Column("cross_ids", "cross_ids", cross),
        Column("alias_target", "id", pa.array([None, None, 27468735], pa.int64())),
        Column("flags", "uint64", pa.array([2**57 + 64, None, 2**64 - 1], pa.uint64())),
        Column(
            "corr_vec",
            "float32_list",
            pa.array([[0.5, float("nan"), -0.25], None, []], pa.list_(pa.float32())),
        ),
    ]


LIST_ROWS = 3


def list_values() -> tuple[pa.Array, pa.Array]:
    """A list of structs, with a list in each item, and a list of strings."""
    member = pa.struct(
        [
            pa.field("id", pa.int64()),
            pa.field("kind", pa.string()),
            pa.field("separation", pa.float64()),
            pa.field("known", pa.list_(pa.string())),
        ]
    )
    members = pa.array(
        [
            [
                {
                    "id": 27424668,
                    "kind": "star",
                    "separation": 1.5,
                    "known": ["visual"],
                },
                {"id": None, "kind": "entry", "separation": None, "known": []},
            ],
            None,
            [{"id": 564339647, "kind": "system", "separation": 3.25, "known": None}],
        ],
        pa.list_(member),
    )
    sources = pa.array([["msc", "wds"], [], None], pa.list_(pa.string()))
    return members, sources


def list_columns() -> list[Column]:
    members, sources = list_values()
    fields = [pa.field("members", members.type), pa.field("sources", sources.type)]
    dictionary = frozenset({"members.kind", "sources.item"})
    kinds = {
        name: kind
        for f in fields
        for name, kind in container.column_types(f, dictionary)
    }
    return [
        column
        for f, values in zip(fields, (members, sources))
        for column in container.columns_of(f, values, kinds)
    ]


def node_columns() -> list[Column]:
    f32 = pa.float32()
    return [
        Column("x", "float32", pa.array([0.5, -7.75, 1.0, 0.0, 3.0], f32)),
        Column("y", "float32", pa.array([-0.25, 6.5, 0.0, 2.0, -3.0], f32)),
        Column("z", "float32", pa.array([7.0, 0.125, -1.0, 0.0, 0.5], f32)),
        Column("range", "float32", pa.array([40.0, 30.0, 20.0, 15.0, 13.0], f32)),
        Column("mag", "float32", pa.array([1.42, 4.83, 13.41, 9.0, 10.5], f32)),
        Column("colour", "float32", pa.array([0.0, 0.82, 3.8, None, 1.5], f32)),
        Column("class", "uint8", pa.array([1, 1, 1, 1, 1], pa.uint8())),
    ]


def node_info(min_range: float, max_range: float, child_range) -> bytes:
    return render.NODE_INFO.pack(
        *NODE_CENTRE,
        NODE_HALF,
        min_range,
        max_range,
        *child_range,
        NODE_DEPTH,
        sum(1 << k for k, r in enumerate(child_range) if r > 0),
    )


# The shapes of the node's 5 rows as a `gx` node: M 51, NGC 891, M 31, an
# elliptical, and a star cluster with none. M 51 has its outer disc and bulge
# of Salo et al. 2015 (table 1: PA 39.1°, ellipticity 0.160; table 7: B/T
# 0.128, n 0.995, Re 21.62″ over the disc's h 84.20″). M 31 has a card with
# the first view table.
SHAPE_GALAXIES = {
    "ra": [202.4696, 35.6392, 10.6847, 187.7059, 10.8],
    "dec": [47.1952, 42.3491, 41.269, 12.3911, 41.2],
    "axis_ratio": [0.8, 0.2, 0.3, 0.8, None],
    "position_angle": [163.0, 22.0, 38.0, 158.0, None],
    "inclination": [22.0, 89.0, 77.0, None, None],
    "shape_source": ["hecate"] * 4 + [None],
    "morphological_type": ["SAbc", "SAb", "SAb", "E0", None],
    "disc_axis_ratio": [0.84, None, None, None, None],
    "disc_position_angle": [39.1, None, None, None, None],
    "moment_axis_ratio": [None] * 5,
    "moment_position_angle": [None] * 5,
    "kinematic_inclination": [None] * 5,
    "kinematic_position_angle": [None] * 5,
    "near_side": [None] * 5,
    "bulge_share": [0.128, None, None, None, None],
    "bulge_sersic_index": [0.995, None, None, None, None],
    "bulge_radius_ratio": [21.62 / 84.20, None, None, None, None],
    "bulge_fit_quality": pa.array([5, None, None, None, None], pa.int8()),
}
SHAPE_RADIUS_MPC = [0.0045, 0.0062, 0.0061, 0.0078, float("nan")]
SHAPE_RANGES = (40.5, 0.0, 3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 12.25)


def shape_rows() -> dict[str, np.ndarray]:
    n = len(SHAPE_RADIUS_MPC)
    table = pa.table({"id": pa.array(range(1, n + 1), pa.int64())} | SHAPE_GALAXIES)
    none = np.full(n, np.nan)
    imaged = {
        "rest_gr": np.where(np.arange(n) == 2, 0.8, np.nan),
        "position_angle": none,
        "axis_ratio": none,
        "inclination": none,
        "dust_view": np.where(np.arange(n) == 2, 1.0, np.nan),
    }
    rows, _ = structure.shape_rows(
        table, np.array(SHAPE_RADIUS_MPC), np.zeros(n), imaged
    )
    return rows


def nebula_node_columns() -> list[Column]:
    f32 = pa.float32()
    values = {
        "x": [0.5, -1.0],
        "y": [-0.25, 2.0],
        "z": [7.0, 0.0],
        "range": [25.0, 8.0],
        "mag": [-1.5, None],
        "class": [4, 8],
        "size": [0.1, None],
        "minor": [0.075, None],
        "angle": [60.0, None],
    }
    assert [name for name, _ in nebulae.NODE_COLUMNS] == list(values)
    return [
        Column(
            name, kind, pa.array(values[name], pa.uint8() if kind == "uint8" else f32)
        )
        for name, kind in nebulae.NODE_COLUMNS
    ]


def write(name: str, payload: bytes) -> None:
    (OUTPUT_DIR / name).write_bytes(container.gzip_payload(payload))


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    tile = tile_columns()
    tile_info = struct.pack("<IBB2x", TILE_PIXEL, TILE_LEVEL, TILE_TABLE)
    write(
        "tile.bin.gz",
        container.encode(container.KIND_TILE, 3, tile, tile_info, TOKEN),
    )
    node = node_columns()
    write(
        "node.bin.gz",
        container.encode(
            container.KIND_NODE, 5, node, node_info(13.0, 40.0, NODE_CHILD_RANGE), TOKEN
        ),
    )
    nebula = nebula_node_columns()
    write(
        "nebula-node.bin.gz",
        container.encode(
            container.KIND_NODE,
            2,
            nebula,
            node_info(8.0, 25.0, NEBULA_CHILD_RANGE),
            TOKEN,
        ),
    )
    write(
        "nebula-ids.bin.gz",
        container.encode(
            container.KIND_IDS,
            2,
            [
                Column("id", "id", pa.array(NEBULA_IDS, pa.int64())),
                Column("name", "string", pa.array(NEBULA_NAMES, pa.string())),
            ],
            b"",
            TOKEN,
        ),
    )
    write(
        "lists.bin.gz",
        container.encode(
            container.KIND_TILE, LIST_ROWS, list_columns(), tile_info, TOKEN
        ),
    )
    shapes = shape_rows()
    shape_count = len(SHAPE_RADIUS_MPC)
    write(
        "shape-node.bin.gz",
        container.encode(
            container.KIND_NODE,
            shape_count,
            node,
            node_info(13.0, 40.0, NODE_CHILD_RANGE)
            + render.SHAPE_INFO.pack(*SHAPE_RANGES),
            TOKEN,
        ),
    )
    write(
        "shape.bin.gz",
        container.encode(
            container.KIND_SHAPE,
            shape_count,
            [
                Column(name, kind, pa.array(shapes[name]))
                for name, kind in structure.COLUMNS
            ],
            b"",
            TOKEN,
        ),
    )
    normals = structure.from_octahedral(shapes["normal_u"], shapes["normal_v"])
    bits = np.array([1, 0, 0, 1, 0, 1, 1, 0, 1, 0, 0], bool)
    write(
        "split.bin.gz",
        container.encode(
            container.KIND_SPLIT, len(bits), [Column("split", "bits", bits)], b"", TOKEN
        ),
    )

    def json_value(kind: str, value):
        # JSON numbers lose integers past 2^53 and hold no NaN.
        if value is None:
            return None
        if kind == "uint64":
            return str(value)
        if kind == "float32_list":
            return [None if np.isnan(x) else x for x in value]
        return value

    def values(columns: list[Column]) -> dict:
        out = {}
        for column in columns:
            assert isinstance(column.values, pa.Array)
            out[column.name] = {
                "type": column.kind,
                "values": [
                    json_value(column.kind, v) for v in column.values.to_pylist()
                ],
            }
        return out

    expected = {
        "token": TOKEN.decode(),
        "tile": {
            "pixel": TILE_PIXEL,
            "level": TILE_LEVEL,
            "table": TILE_TABLE,
            "columns": values(tile),
        },
        "node": {
            "centre": NODE_CENTRE,
            "half": NODE_HALF,
            "min_range": 13.0,
            "max_range": 40.0,
            "child_range": NODE_CHILD_RANGE,
            "depth": NODE_DEPTH,
            "columns": values(node),
        },
        "nebula_node": {
            "min_range": 8.0,
            "max_range": 25.0,
            "child_range": NEBULA_CHILD_RANGE,
            "columns": values(nebula),
        },
        "nebula_ids": {"id": [str(i) for i in NEBULA_IDS], "name": NEBULA_NAMES},
        "split": [bool(b) for b in bits],
        "shape": {
            "shape_range": SHAPE_RANGES[0],
            "child_shape_range": SHAPE_RANGES[1:],
            "radius_pc": [
                None if np.isnan(r) else float(r) * 1e3 for r in shapes["radius"]
            ],
            "normal": normals.tolist(),
            "type": shapes["type"].tolist(),
            "flags": shapes["flags"].tolist(),
            "thickness": shapes["thickness"].tolist(),
            "bulge": shapes["bulge"].tolist(),
            "bulge_index": shapes["bulge_index"].tolist(),
            "bulge_ratio": shapes["bulge_ratio"].tolist(),
            "dust_view": shapes["dust_view"].tolist(),
        },
        "lists": {
            "columns": [[c.name, c.kind] for c in list_columns()],
            "members": list_values()[0].to_pylist(),
            "sources": list_values()[1].to_pylist(),
        },
    }
    text = json.dumps(expected, indent="\t", ensure_ascii=False) + "\n"
    (OUTPUT_DIR / "expected.json").write_text(text)
    print(f"Wrote 6 files and expected.json to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
