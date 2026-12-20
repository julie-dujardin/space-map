"""The glow token binds the star grid, model, Cloud maps and emission.

The volume and lite renderers share one file per Magellanic Cloud.
Separate maps replace the Clouds in the outer model volume so its
light is counted once. The lite Milky Way maps keep their own token.
"""

import json
import logging
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.dust.nest import galactic_to_icrs
from space_map_data.emission import build as emission_build
from space_map_data.emission import credits as emission_credits
from space_map_data.export import swap
from space_map_data.export.credit_kind import classified
from space_map_data.export.extrasolar import container
from space_map_data.export.extrasolar.render import MW
from space_map_data.galaxy import build as model_build
from space_map_data.galaxy import calibrate, cloud_maps, faceon, geometry
from space_map_data.galaxy.credits import WORKS, work_credits
from space_map_data.glow import build, form, light, sky_map
from space_map_data.skycultures.licences import NON_COMMERCIAL, UNDECIDED, combined
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

TEXTURES = ("a", "b")
# The model's boxes, by texture index of the container's volume info.
MODEL_BOXES = {"inner": 2, "outer": 3}
# The emission's volumes, by texture index.
EMISSION_VOLUMES = {"halpha": 4, "scatter": 5}
REGIONS_PATH = "regions.bin.gz"
LITE_DIR = "lite"
# Format 2 clients look for both Clouds in the outer voxels.
FORMAT = 2
CLOUD_FORMAT = 3


def volume_payload(bits: np.ndarray, texture: int, tier: str) -> bytes:
    """One RGBA16F texture in the order of `texImage3D`, one uint16 column of texels.
    Interleaved, because the edges of a voxel often repeat: gzip finds that, and it
    takes 40% off these files against a column per channel."""
    shells, rows, columns, _ = bits.shape
    flat = np.ascontiguousarray(bits).reshape(-1)
    column = container.Column("texels", "uint16", pa.array(flat))
    return container.volume_payload(column, (columns, rows, shells), texture, tier)


def model_payload(bits: np.ndarray, texture: int, tier: str) -> bytes:
    """One R16F model volume, stored [x, y, z], in the order of `texImage3D`."""
    nx, ny, nz = bits.shape
    flat = np.ascontiguousarray(bits.transpose(2, 1, 0)).reshape(-1)
    column = container.Column("texels", "uint16", pa.array(flat))
    return container.volume_payload(column, (nx, ny, nz), texture, tier)


def codes_payload(codes: np.ndarray, texture: int, tier: str) -> bytes:
    """One R8 volume, stored [x, y, z], in the order of `texImage3D`."""
    nx, ny, nz = codes.shape
    flat = np.ascontiguousarray(codes.transpose(2, 1, 0)).reshape(-1)
    column = container.Column("codes", "uint8", pa.array(flat))
    return container.volume_payload(column, (nx, ny, nz), texture, tier)


def half_payload(bits: np.ndarray, texture: int, tier: str) -> bytes:
    """One half-float volume, stored [x, y, z] with channels last, in the order of
    `texImage3D`."""
    nx, ny, nz = bits.shape[:3]
    order = (2, 1, 0, 3) if bits.ndim == 4 else (2, 1, 0)
    flat = np.ascontiguousarray(bits.transpose(order)).reshape(-1)
    column = container.Column("texels", "uint16", pa.array(flat))
    return container.volume_payload(column, (nx, ny, nz), texture, tier)


# The type of each region column that is no float32.
_REGION_TYPES = {"source": "uint8", "id": "id"}


def regions_payload(table: Mapping[str, np.ndarray]) -> bytes:
    """The far H II regions, one row each, with the ID of the nebula of each,
    0 for none."""
    columns = [
        container.Column(
            name, _REGION_TYPES.get(name, "float32"), pa.array(table[name])
        )
        for name in emission_build.REGION_COLUMNS
    ]
    return container.encode(container.KIND_TABLE, len(table["x"]), columns)


def _box_entry(box: dict) -> dict:
    return {
        "half_extent_pc": box["half_extent_pc"],
        "z_map": "asinh" if box["z_scale_pc"] else "linear",
        "z_scale_pc": box["z_scale_pc"],
    }


def _model_metadata(
    files: Mapping[tuple[str, str], container.Written],
    model: dict,
    tiers: Iterable[str],
) -> dict:
    """The model block, with boxes and sizes as the model's `encoding.json` records
    them."""
    encoding, calibration, table = (
        model["encoding"],
        model["calibration"],
        model["table"],
    )
    return {
        "quantity": "the model's light of all stars: summed R + G + B display flux density per pc^3, in flux of M = 0 at 10 pc, no dust; one channel, coloured by `colour`",
        "model": True,
        "texture_scale": encoding["scale"],
        "centre_pc": encoding["centre_pc"],
        "boxes": {name: _box_entry(encoding["boxes"][name]) for name in MODEL_BOXES},
        "tiers": {
            tier: {
                name: {
                    "size": encoding["shapes"][model_build.bits_name(name, tier)],
                    "path": files[(tier, f"model-{name}")].path,
                    "bytes": files[(tier, f"model-{name}")].size,
                }
                for name in MODEL_BOXES
            }
            for tier in tiers
        },
        "colour": table,
        # The column the model was scaled to, so the two never come from two samples.
        "fainter": calibration["column"]["fainter"],
        "far_side_arms": encoding["far_side"],
        "components": {
            "g_flux": calibration["flux"],
            "bp_rp": calibration["bp_rp"],
            "lian_scale": calibration["fit"]["lian_scale"],
        },
        "frame": {"sun_radius_pc": geometry.R0, "sun_height_pc": geometry.Z0},
    }


def _emission_metadata(
    files: Mapping[tuple[str, str], container.Written],
    emission: dict,
    tiers: Iterable[str],
) -> dict:
    """The emission block, as the emission's `encoding.json` records it."""
    encoding = emission["encoding"]
    shapes = encoding["shapes"]
    box = encoding["j_box"]
    regions_file = files[("all", "regions")]
    return {
        "quantity": "light that is not starlight, in the glow's unit: summed R + G + B display flux density per pc^3, in flux of M = 0 at 10 pc, no dust",
        "lines": {
            "halpha_nii_hbeta": "H-alpha, [N II] 6584 at 0.25 and 6548 at 0.083 of it, H-beta at 1 / 2.87; the red channel holds the 656 nm lines, green and blue H-beta",
            "colour": encoding["lines"]["colour"],
            "k_rgb": encoding["lines"]["k_rgb"],
        },
        "halpha": {
            "model": True,
            "half_extent_pc": encoding["halpha_half_extent_pc"],
            "encoding": "floor * (exp(code / 255 * log(1 + top / floor)) - 1)",
            "tiers": {
                tier: {
                    "size": shapes[emission_build.halpha_name(tier)],
                    "floor": encoding["halpha"][tier]["floor"],
                    "top": encoding["halpha"][tier]["top"],
                    "path": files[(tier, "halpha")].path,
                    "bytes": files[(tier, "halpha")].size,
                }
                for tier in tiers
            },
            "scaled_to": "Finkbeiner 2003 less the far regions and a scattered share",
            "scale": encoding["scale"],
            "factor_by_light": encoding["factor_by_light"],
        },
        "scatter": {
            "model": True,
            "albedo": encoding["albedo"],
            "tau_per_mag": encoding["tau_per_mag"],
            "centre_pc": box["centre_pc"],
            **_box_entry(box),
            "form": encoding["j"],
            "tiers": {
                tier: {
                    "size": shapes[emission_build.j_bits_name(tier)][:3],
                    "path": files[(tier, "scatter")].path,
                    "bytes": files[(tier, "scatter")].size,
                }
                for tier in tiers
            },
        },
        "regions": {
            "path": regions_file.path,
            "bytes": regions_file.size,
            "rows": regions_file.rows,
            "columns": {
                "x": "pc, nest axes",
                "y": "pc",
                "z": "pc",
                "sigma_pc": "Gaussian sigma of the ball, half the catalogue radius",
                "light": "R + G + B display flux of all lines at 10 pc, no dust",
                "source": "0 radio, 1 infrared, 2 size",
            },
            "sources": encoding["region_sources"],
            "used": encoding["regions"]["used"],
            "by_source": encoding["regions"]["by_source"],
        },
        "inputs": {"dust": encoding["nest"]},
    }


def _grid_entry(
    raw: dict, files: Mapping[tuple[str, str], container.Written], tier: str
) -> dict:
    """A tier as `encoding.json` records it: the shape of its texels and its extent."""
    shape = raw["shapes"][build.bits_name(tier)]
    shells, size = shape[0], shape[1]
    extent = raw["extents"][tier]
    return {
        "size": size,
        "shells": shells,
        "scale_pc": extent["scale_pc"],
        "reach_pc": extent["reach_pc"],
        # Two bytes a half float.
        "mebibytes": math.prod(shape) * 2 / 2**20,
        "files": {
            name: {"path": files[(tier, name)].path, "bytes": files[(tier, name)].size}
            for name in TEXTURES
        },
    }


class Inputs(NamedTuple):
    """Inputs held until the glow directory swap."""

    raw: dict
    table: form.Table
    totals: dict
    model: dict | None
    emission: dict | None
    distribution: str
    clouds: dict


def _metadata(
    files: Mapping[tuple[str, str], container.Written],
    token: str,
    inputs: Inputs,
) -> dict:
    raw, table, totals = inputs.raw, inputs.table, inputs.totals
    model, emission = inputs.model, inputs.emission
    sources = emission_credits.credits() if emission is not None else []
    if inputs.clouds:
        sources.extend(cloud_maps.credits())
    return {
        "clouds": {
            name: {
                **meta,
                "path": files["all", name].path,
                "bytes": files["all", name].size,
            }
            for name, (meta, _) in inputs.clouds.items()
        },
        "format": CLOUD_FORMAT if inputs.clouds else FORMAT,
        "token": token,
        "inputs": {"tree": raw["tree"], "dust": raw["nest"]},
        "distribution": inputs.distribution,
        "quantity": "summed R + G + B display flux density of the stars fainter than each edge, per pc^3, in flux of M = 0 at 10 pc, the Sun's dust taken out",
        "frame": {
            "origin": "the Sun",
            "unit": "pc",
            "axes": "x to the Galactic centre, y to l = 90 deg, z to the north Galactic pole",
            "rotation_to_icrs": galactic_to_icrs().round(10).tolist(),
        },
        "texture_scale": raw["scale"],
        "edges": [None, *form.EDGES],
        "tint_edge": form.EDGES[form.TINT_EDGE],
        "neutral_tint": table.neutral_tint,
        "extinction": {
            "k_g": light.K_G,
            "k_rgb": light.K_RGB.tolist(),
            "bluest_bp_rp": light.BLUEST,
            "reddening": light.REDDENING,
            "brightest_m0": light.BRIGHTEST_M0,
        },
        "table": {
            "magnitudes": table.magnitudes.round(3).tolist(),
            "place": table.place.round(5).tolist(),
            "place_soft": table.place_soft.round(5).tolist(),
            "colour": table.colour.round(5).tolist(),
        },
        "tiers": {tier: _grid_entry(raw, files, tier) for tier in raw["extents"]},
        "stars": {
            "rows": totals["rows"],
            "light": totals["light"],
            "observed": totals["observed"],
            "past_the_cap_rows": totals["capped_rows"],
            "past_the_cap_light": totals["capped_light"],
            "no_colour_rows": totals["no_colour_rows"],
        },
        **(
            {"model": _model_metadata(files, model, raw["extents"])}
            if model is not None
            else {}
        ),
        **(
            {"emission": _emission_metadata(files, emission, raw["extents"])}
            if emission is not None
            else {}
        ),
        # The tree and nest carry their own credits.
        "credits": classified(
            (work_credits(WORKS) if model is not None else []) + sources
        ),
    }


def _distribution(root: Path, emission: dict | None) -> str:
    """The strictest tier of the tree and the nest below `root` and of the
    emission's sources. The works of the model are all `open`. An
    `undecided` tier is refused at the served root."""
    tree, dust = build.tree_metadata(root), sky_map.nest_metadata(root)
    sources = emission_credits.credits() if emission is not None else []
    distribution = combined(
        tree["trees"][MW.name]["distribution"],
        dust["distribution"],
        *(source["distribution"] for source in sources),
    )
    if distribution == UNDECIDED and root.resolve() == TILES_DIR.resolve():
        raise swap.ExportRefused(
            f"the glow is {UNDECIDED}: name a root other than {TILES_DIR}"
        )
    return distribution


def export_glow(
    root: Path,
    build_dir: Path = build.BUILD_DIR,
    model_dir: Path = model_build.BUILD_DIR,
    emission_dir: Path = emission_build.BUILD_DIR,
) -> dict:
    """Write `root/v1/glow/` and return its metadata. Every export holds one lock.

    The model goes with the grid when its build holds an encoding, and one whose
    calibration or colour table changed since is refused. With no model build the
    grid goes alone, and a client draws no glow. The emission goes with the model
    when its build holds an encoding; one made on another nest or model, or from a
    changed source, is refused. With no model the emission is left out. An
    `undecided` tier may not reach the served root.
    """
    with swap.locked(root):
        return _write(root, build_dir, model_dir, emission_dir)


def read_emission(
    emission_dir: Path, model_dir: Path, root: Path, model: dict | None
) -> dict | None:
    """The emission's encoding and region table, or None with no build or no model:
    the scattered light is defined against the model's light."""
    if not (emission_dir / emission_build.ENCODING_FILE).exists():
        logger.warning("glow: no emission build in %s, none is served", emission_dir)
        return None
    if model is None:
        logger.warning(
            "glow: no model, so the emission in %s is not served", emission_dir
        )
        return None
    encoding = emission_build.read_encoding(emission_dir, model_dir, root)
    with np.load(emission_dir / emission_build.REGIONS_TABLE) as table:
        return {"encoding": encoding, "regions": dict(table)}


def read_model(model_dir: Path) -> dict | None:
    """The model's encoding, calibration and colour table, or None with no build."""
    if not (model_dir / model_build.ENCODING_FILE).exists():
        logger.warning("glow: no model build in %s, the grid goes alone", model_dir)
        return None
    try:
        encoding = model_build.read_encoding(model_dir)
    except model_build.StaleModel as e:
        raise swap.ExportRefused(str(e)) from e
    return {
        "encoding": encoding,
        "calibration": json.loads((model_dir / calibrate.CALIBRATION).read_text()),
        "table": json.loads((model_dir / model_build.TABLE_FILE).read_text()),
    }


def _with_foreground(maps: dict, root: Path) -> dict:
    """Each Cloud's map with `foreground_a0`, the nest's column from the Sun to its
    centre. The maps hold the light seen from the Sun, so a client that dims a Cloud
    by its own column gives this one back."""
    nest = sky_map.load_nest("high", root)
    centres = np.array([meta["frame"][0] for meta, _ in maps.values()]) * 1000
    columns = sky_map.sun_column(nest, centres)
    return {
        name: ({**meta, "foreground_a0": round(float(a0), 4)}, bits)
        for (name, (meta, bits)), a0 in zip(maps.items(), columns, strict=True)
    }


def _write(root: Path, build_dir: Path, model_dir: Path, emission_dir: Path) -> dict:
    def read() -> Inputs:
        model = read_model(model_dir)
        emission = read_emission(emission_dir, model_dir, root, model)
        maps = {}
        if model is not None and model["encoding"]["separate_clouds"]:
            # Deployed clients read only the analytic-Cloud format.
            if root.resolve() == TILES_DIR.resolve():
                raise swap.ExportRefused(
                    f"separate Cloud maps: name a root other than {TILES_DIR}"
                )
            maps = _with_foreground(cloud_maps.read(), root)
        distribution = _distribution(root, emission)
        return Inputs(
            build.read_encoding(build_dir, root),
            form.make_table(np.load(build_dir / build.CURVE)),
            json.loads((build_dir / build.TOTALS).read_text()),
            model,
            emission,
            combined(distribution, NON_COMMERCIAL) if maps else distribution,
            maps,
        )

    def write_files(
        staging: Path, inputs: Inputs
    ) -> dict[tuple[str, str], container.Written]:
        files = {}
        for name, (meta, bits) in inputs.clouds.items():
            payload = volume_payload(bits, meta["texture"], "high")
            files["all", name] = container.write(staging, f"{name}.bin.gz", payload)
        for tier in inputs.raw["extents"]:
            bits = np.load(build_dir / build.bits_name(tier))
            for texture, name in enumerate(TEXTURES):
                part = bits[..., 4 * texture : 4 * texture + 4]
                payload = volume_payload(part, texture, tier)
                path = f"{tier}/{name}.bin.gz"
                files[(tier, name)] = container.write(staging, path, payload)
            if inputs.model is None:
                continue
            for box, texture in MODEL_BOXES.items():
                bits = np.load(model_dir / model_build.bits_name(box, tier))
                payload = model_payload(bits, texture, tier)
                path = f"{tier}/model-{box}.bin.gz"
                files[(tier, f"model-{box}")] = container.write(staging, path, payload)
            if inputs.emission is None:
                continue
            codes = np.load(emission_dir / emission_build.halpha_name(tier))
            payload = codes_payload(codes, EMISSION_VOLUMES["halpha"], tier)
            files[(tier, "halpha")] = container.write(
                staging, f"{tier}/halpha.bin.gz", payload
            )
            bits = np.load(emission_dir / emission_build.j_bits_name(tier))
            payload = half_payload(bits, EMISSION_VOLUMES["scatter"], tier)
            files[(tier, "scatter")] = container.write(
                staging, f"{tier}/scatter.bin.gz", payload
            )
        if inputs.emission is not None:
            payload = regions_payload(inputs.emission["regions"])
            files[("all", "regions")] = container.write(staging, REGIONS_PATH, payload)
            faceon.build(
                staging / LITE_DIR,
                model_dir,
                emission_dir,
                inputs.emission,
                inputs.distribution,
            )
        return files

    def metadata_of(
        files: Mapping[tuple[str, str], container.Written],
        token: str,
        inputs: Inputs,
    ) -> dict:
        return _metadata(files, token, inputs)

    return swap.publish(root, "glow", read, write_files, metadata_of)


def export_glow_only(
    root: Path = TILES_DIR,
    build_dir: Path = build.BUILD_DIR,
    model_dir: Path = model_build.BUILD_DIR,
    emission_dir: Path = emission_build.BUILD_DIR,
) -> None:
    metadata = export_glow(root, build_dir, model_dir, emission_dir)
    sizes = {
        tier: sum(entry["bytes"] for entry in metadata["tiers"][tier]["files"].values())
        + sum(
            entry["bytes"]
            for entry in metadata.get("model", {})
            .get("tiers", {})
            .get(tier, {})
            .values()
        )
        + sum(
            metadata["emission"][part]["tiers"][tier]["bytes"]
            for part in ("halpha", "scatter")
            if "emission" in metadata
        )
        for tier in metadata["tiers"]
    }
    logger.info(
        "glow: %s, %s bytes by tier, token %s",
        metadata["distribution"],
        sizes,
        metadata["token"],
    )
