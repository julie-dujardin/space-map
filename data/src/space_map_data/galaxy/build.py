"""The steps of the model volumes. Each writes to the build directory and the next
reads it, so a step can run again alone. The catalogue sets the scale and the share
of light fainter than a cut, from its column at the Sun, and nothing else, so the
model is the same wherever the catalogue is deep or thin: `column calibrate bake
light encode`.

Each step records what it read, and the next refuses inputs that another run wrote:
`bake.json` names the calibration, `light.json` the bake, and `encoding.json` all of
them, with the digest and shape of every texture. The export reads the column from
the calibration, which holds the one it was scaled to, so the two cannot part.
"""

import json
import logging
from pathlib import Path

import numpy as np

from space_map_data.dust.sources import atomic_npy, file_digest
from space_map_data.extrasolar.store import write_json
from space_map_data.galaxy import calibrate, cloud_maps, light, volumes
from space_map_data.galaxy.model import COMPONENTS, Model
from space_map_data.glow import build as glow_build
from space_map_data.glow import encode as glow_encode
from space_map_data.utils.paths import CACHE_DIR

logger = logging.getLogger(__name__)

BUILD_DIR = CACHE_DIR / "milky-way-3d" / "model-build"
BOXES = ("inner", "outer")
TIERS = ("high", "low")
BAKE_FILE = "bake.json"
LIGHT_FILE = "light.json"
ENCODING_FILE = "encoding.json"
TABLE_FILE = "colour_table.json"


class StaleModel(Exception):
    pass


def glow_inputs(glow_dir: Path) -> dict:
    """What the model takes from the glow build: its tokens and texture digests."""
    raw = json.loads((glow_dir / glow_build.ENCODING_FILE).read_text())
    return {"tree": raw["tree"], "nest": raw["nest"], "grid": raw["digests"]}


def build_column(out: Path, glow_dir: Path, far_side: float) -> None:
    column = calibrate.catalogue_column(glow_dir / glow_build.SAMPLE)
    write_json(out / calibrate.COLUMN, column | {"glow": glow_inputs(glow_dir)})


def build_calibration(out: Path, glow_dir: Path, far_side: float) -> None:
    column = json.loads((out / calibrate.COLUMN).read_text())
    if column["glow"] != glow_inputs(glow_dir):
        raise StaleModel(f"{calibrate.COLUMN} is from another glow build: run column")
    calibrate.calibrate(column, out)


def bake_name(box: str) -> str:
    return f"bake.{box}.npy"


def build_bake(
    out: Path,
    glow_dir: Path,
    far_side: float,
    workers: int = 8,
    *,
    separate_clouds: bool = False,
) -> None:
    """Model RGB as voxel means of the high boxes."""
    calibration = file_digest(out / calibrate.CALIBRATION)
    model = Model.load(out / calibrate.CALIBRATION, far_side)

    if separate_clouds and not cloud_maps.available():
        raise FileNotFoundError(
            "Build both Magellanic maps before baking separate Clouds"
        )
    names = tuple(
        key for key in COMPONENTS if not separate_clouds or key not in cloud_maps.FRAMES
    )

    def read(points: np.ndarray) -> np.ndarray:
        return model.rgb(*points.T, names)

    digests = {}
    for box in BOXES:
        shape = volumes.TIERS["high"][box]
        baked = volumes.bake(shape, read, 3, workers)
        atomic_npy(out / bake_name(box), baked)
        digests[bake_name(box)] = file_digest(out / bake_name(box))
        logger.info("bake %s: %s", box, baked.shape)
    write_json(
        out / BAKE_FILE,
        {
            "far_side": far_side,
            "calibration": calibration,
            "digests": digests,
            "separate_clouds": separate_clouds,
        },
    )


def read_layout(path: Path) -> dict:
    record = json.loads(path.read_text())
    if not isinstance(record.get("separate_clouds"), bool):
        raise StaleModel(
            f"{path}: invalid Cloud layout. Run space-map-galaxy bake light encode"
        )
    return record


def read_listed(out: Path, record: dict, step: str) -> None:
    """Refuse files that are not those whose digests `record` lists."""
    for name, digest in record["digests"].items():
        if file_digest(out / name) != digest:
            raise StaleModel(f"{out / name} is not the file of its record: run {step}")


def light_name(box: str, tier: str) -> str:
    return f"light.{box}.{tier}.npy"


def build_light(out: Path, glow_dir: Path, far_side: float) -> None:
    """The R + G + B light of each box and tier, `low` the block mean of `high`, the
    colour table, and `light.json` with the bake they come from."""
    held = read_layout(out / BAKE_FILE)
    if held["far_side"] != far_side:
        raise StaleModel("the bake is of another far side: bake")
    read_listed(out, held, "bake")
    rows = []
    digests = {}
    for box in BOXES:
        high = volumes.TIERS["high"][box]
        rgb = np.load(out / bake_name(box))
        for tier in TIERS:
            shape = volumes.TIERS[tier][box]
            summed = (
                rgb.sum(-1) if tier == "high" else volumes.block_mean(rgb, high).sum(-1)
            )
            path = out / light_name(box, tier)
            atomic_npy(path, summed.astype(np.float32))
            digests[path.name] = file_digest(path)
            logger.info("light %s %s: %s", box, tier, shape.size)
        rows.append((light.voxel_centres(high), rgb.reshape(-1, 3)))
    table = light.colour_table(
        np.concatenate([r[0] for r in rows]), np.concatenate([r[1] for r in rows])
    )
    write_json(
        out / TABLE_FILE,
        {
            "radius_step_pc": light.TABLE_RADIUS_STEP_PC,
            "radii": light.TABLE_RADII,
            "height_step_pc": light.TABLE_HEIGHT_STEP_PC,
            "heights": light.TABLE_HEIGHTS,
            "reach_pc": light.TABLE_REACH_PC,
            "shells_pc": list(light.TABLE_SHELLS_PC),
            "rgb": np.round(table, 6).tolist(),
        },
    )
    digests[TABLE_FILE] = file_digest(out / TABLE_FILE)
    write_json(out / LIGHT_FILE, {"bake": held, "digests": digests})


def bits_name(box: str, tier: str) -> str:
    return f"bits.{box}.{tier}.npy"


# Mantissa bits kept of the half floats. Seven of ten halve the wire on `high` (12.3
# to 6.4 MB for the inner box) for a mean error of 0.14% in light.
MANTISSA_BITS = 7


def rounded_bits(bits: np.ndarray, keep: int = MANTISSA_BITS) -> np.ndarray:
    """Half floats rounded to `keep` mantissa bits, to nearest. A carry moves into the
    exponent, as it should; values are positive and stay finite."""
    drop = 10 - keep
    if drop <= 0:
        return bits
    wide = bits.astype(np.uint32) + (1 << (drop - 1))
    return np.minimum((wide >> drop) << drop, 0x7BFF).astype(np.uint16)


def _box_record(box: volumes.Box) -> dict:
    return {"half_extent_pc": list(box.half), "z_scale_pc": box.z_scale}


def build_encoded(out: Path, glow_dir: Path, far_side: float) -> None:
    """Half floats of every light volume, one scale for all, and `encoding.json`
    with their digests and shapes, the boxes, and the bake and calibration they
    come from. It refuses light of another bake, and a bake of another
    calibration."""
    bake = read_layout(out / BAKE_FILE)
    made = json.loads((out / LIGHT_FILE).read_text())
    if (
        made["bake"].get("separate_clouds") is not bake["separate_clouds"]
        or made["bake"] != bake
    ):
        raise StaleModel("the light is from another bake: run light")
    read_listed(out, made, "light")
    calibration = file_digest(out / calibrate.CALIBRATION)
    if bake["calibration"] != calibration:
        raise StaleModel(f"the bake is from another {calibrate.CALIBRATION}: run bake")
    top = max(
        float(np.load(out / light_name(box, "high"), mmap_mode="r").max())
        for box in BOXES
    )
    scale = glow_encode.scale_of(np.array([top]))
    digests, shapes = {}, {}
    for box in BOXES:
        for tier in TIERS:
            values = np.load(out / light_name(box, tier))
            bits = rounded_bits(
                glow_encode.half_bits(values.astype(np.float64) * scale)
            )
            path = out / bits_name(box, tier)
            atomic_npy(path, bits)
            digests[path.name] = file_digest(path)
            shapes[path.name] = list(bits.shape)
    write_json(
        out / ENCODING_FILE,
        {
            "scale": scale,
            "separate_clouds": bake["separate_clouds"],
            "digests": digests,
            "shapes": shapes,
            "centre_pc": list(volumes.CENTRE),
            "boxes": {box: _box_record(volumes.TIERS["high"][box]) for box in BOXES},
            "far_side": far_side,
            "table": file_digest(out / TABLE_FILE),
            "calibration": calibration,
        },
    )


def read_encoding(out: Path) -> dict:
    """The encoding. It refuses textures it does not list, or a colour table or a
    calibration that has changed since."""
    raw = read_layout(out / ENCODING_FILE)
    read_listed(out, raw, "encode")
    if raw["table"] != file_digest(out / TABLE_FILE):
        raise StaleModel(f"{TABLE_FILE} changed: run encode")
    if raw["calibration"] != file_digest(out / calibrate.CALIBRATION):
        raise StaleModel(f"{calibrate.CALIBRATION} changed: run bake light encode")
    return raw
