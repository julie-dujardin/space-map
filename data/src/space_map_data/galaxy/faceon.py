"""Face-on maps of the model Galaxy for the light renderer: no 3D textures, so it
draws on phones that cannot hold the glow's volumes.

Map `a` holds the surface densities of the disc components and the warp's height;
their vertical shapes, and the bulge, bars, nuclear disc and Clouds, are analytic in
the client from the constants in the metadata, so this map and `model` are one
model. Map `b` holds the dust nest's density as one Gaussian layer a column (its
A0, mean height and spread) with the catalogued H II regions; `local-dust` holds
the nest's level 1 the same way, finer, about the Sun. Map `c` holds the model's
dust, which the client draws from far, where the nest's spokes from the Sun show,
and the starlight that dust scatters per unit of A0, from the glow's J grid.

`local-volume` holds the nest's level 2 as a small 3D texture: a column of one
layer cannot hold clouds at several heights, and the clouds near the Sun are
what a view from inside the disc shows of the dust.

Densities are stored as log10 in 8 bits over each channel's own range, so a faint
outer disc keeps its arms next to the bright centre.

The glow export writes the maps to `v1/glow/lite/` (`export.glow`): they read the
model, the emission and the nest builds that the glow serves.
"""

import gzip
import hashlib
import json
import logging
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates

from space_map_data.dust import far
from space_map_data.dust.encode import Encoding, compensate
from space_map_data.dust.march import linear_fetch
from space_map_data.dust.merge import merged_dir
from space_map_data.dust.nest import LEVELS
from space_map_data.emission import build as emission_build
from space_map_data.export.dust import galactic_to_icrs
from space_map_data.galaxy import (
    calibrate,
    clouds,
    geometry,
    model,
    photometry,
    volumes,
)
from space_map_data.galaxy.geometry import R0, Z0

logger = logging.getLogger(__name__)

FORMAT = 3
SIZES = (1024, 2048)
HALF_PC = 20_000.0
# Decades kept below each channel's peak: past them a texel reads as empty.
DECADES = 5.0
WARP_RANGE_PC = 2_000.0
SUPERSAMPLE = 3
THIN_LUT = 128
# The nest's density, not its codes: those are compensated for a filtered
# read, so a plain read of them reads high.
NEST_VARIANT = "open"
# The dust's mean height is stored over this range (pc) on the whole map, and
# over the second on the local map, which holds clouds off the plane near the Sun.
DUST_HEIGHT_PC = 2_000.0
LOCAL_HEIGHT_PC = 600.0
# The local map: level 1 of the nest, about the Sun.
LOCAL_HALF_PC = 3_000.0
LOCAL_SIZE = 256
# The local volume: level 2 of the nest, its voxels per side and in height
# by map size. Height is on asinh(z / scale), so voxels are fine at the plane,
# where the clouds are, and the box still holds the whole level.
VOLUME_LEVEL = 2
VOLUME_SIZES = {1024: (128, 32), 2048: (256, 64)}
VOLUME_Z_SCALE_PC = 100.0
VOLUME_FLOOR = 1e-6
# Least spread (pc) of a column's dust, so a thin layer keeps a width.
LEAST_SPREAD_PC = 20.0
# The lines' colour as the glow's emission holds it: R + G + B is 1.
LINES_RGB = (0.793347, 0.071671, 0.134982)
# Gauss-Hermite nodes through a column's dust layer for the scattered light.
LAYER_NODES = 5


def regions_map(size: int, table: dict[str, np.ndarray]) -> np.ndarray:
    """The catalogued H II regions' light (R + G + B at 10 pc, no dust) per pc²,
    each a Gaussian of its size, at least a texel wide."""
    texel = 2 * HALF_PC / size
    out = np.zeros((size, size))
    centres = -HALF_PC + (np.arange(size) + 0.5) * texel
    for x, y, sigma, light in zip(
        table["x"], table["y"], table["sigma_pc"], table["light"], strict=True
    ):
        s = max(float(sigma), 0.5 * texel)
        reach = int(np.ceil(3 * s / texel)) + 1
        i0 = int((y + HALF_PC) / texel)
        j0 = int((x - R0 + HALF_PC) / texel)
        rows = slice(max(i0 - reach, 0), min(i0 + reach + 1, size))
        cols = slice(max(j0 - reach, 0), min(j0 + reach + 1, size))
        gy = centres[rows][:, None] - y
        gx = centres[cols][None, :] - (x - R0)
        w = np.exp(-0.5 * (gx * gx + gy * gy) / (s * s))
        if w.sum() > 0:
            out[rows, cols] += light * w / (w.sum() * texel * texel)
    return out


def _columns(m: model.Model, x: np.ndarray, y: np.ndarray) -> dict[str, np.ndarray]:
    R, beta, _ = geometry.galactocentric(x, y, np.zeros_like(x))
    field, mean = geometry.contrasted_arms(x, R, beta, m.far_side)
    ratio = np.where(mean > 1e-3, field / np.maximum(mean, 1e-3), 1.0)
    inner = 0.5 * R0
    radial = np.exp(-(np.maximum(R, inner) - R0) / geometry.DUST_SCALE_LENGTH_PC)
    hole = np.exp(-((np.minimum(R - inner, 0.0) / (0.25 * R0)) ** 2))
    cut = np.where(
        R > geometry.DUST_ARM_CUTOFF_PC,
        np.exp(
            -(
                ((R - geometry.DUST_ARM_CUTOFF_PC) / geometry.DUST_ARM_CUTOFF_LENGTH_PC)
                ** 2
            )
        ),
        1.0,
    )
    peak = geometry.DUST_ARM_DENSITY * np.exp(R0 / geometry.DUST_SCALE_LENGTH_PC)
    return {
        "thin": m._profile(m.thin, R) * geometry.old_arms(R, beta),
        "young": m._profile(m.young, R) * ratio,
        "thick": m._profile(m.thick, R),
        "dust_disc": radial * hole,
        "dust_arms": peak * cut * field,
        "warp": geometry.warp_height(R, beta),
    }


def bake(m: model.Model, size: int) -> dict[str, np.ndarray]:
    """Texel means of each channel on a `size`² grid centred on the Galactic centre,
    indexed [y, x], each from its low end."""
    texel = 2 * HALF_PC / size
    offsets = (np.arange(SUPERSAMPLE) + 0.5) / SUPERSAMPLE - 0.5
    centres = -HALF_PC + (np.arange(size) + 0.5) * texel
    out: dict[str, np.ndarray] = {}
    for dy in offsets:
        for dx in offsets:
            gy, gx = np.meshgrid(
                centres + dy * texel, centres + dx * texel, indexing="ij"
            )
            cols = _columns(m, (R0 + gx).ravel(), gy.ravel())
            for name, values in cols.items():
                out[name] = out.get(name, 0.0) + values.reshape(size, size)
    n = SUPERSAMPLE * SUPERSAMPLE
    return {name: values / n for name, values in out.items()}


def encode_log(values: np.ndarray) -> tuple[np.ndarray, list[float]]:
    hi = float(np.log10(values.max()))
    lo = hi - DECADES
    with np.errstate(divide="ignore"):
        logs = np.log10(values)
    code = np.where(values > 10**lo, 1 + np.round((logs - lo) / (hi - lo) * 254), 0)
    return code.astype(np.uint8), [lo, hi]


def encode_warp(values: np.ndarray) -> np.ndarray:
    t = np.clip(values / WARP_RANGE_PC * 0.5 + 0.5, 0, 1)
    return np.round(t * 255).astype(np.uint8)


def thin_colours(m: model.Model) -> list[list[float]]:
    radius = np.linspace(0, HALF_PC, THIN_LUT)
    bp_rp = np.interp(radius, m.radius, m.thin_bp_rp)
    return np.round(photometry.display(bp_rp), 5).tolist()


def _moments(density: np.ndarray, z: np.ndarray, dz: np.ndarray) -> np.ndarray:
    """Column (A0), mean height and spread (pc) of each (x, y) of a volume
    indexed [x, y, z]."""
    w = density * dz
    column = w.sum(-1)
    safe = np.maximum(column, 1e-12)
    mean = (w * z).sum(-1) / safe
    spread = np.sqrt(np.maximum((w * z * z).sum(-1) / safe - mean * mean, 0.0))
    return np.stack((column, mean, np.maximum(spread, LEAST_SPREAD_PC)), -1)


def _sample(moments: np.ndarray, half: np.ndarray, centre, x, y) -> tuple:
    """Moments at points (nest axes) from a grid over centre ± half, and
    whether each point is inside it."""
    n = moments.shape[0]
    u = (x - centre[0] + half[0]) / (2 * half[0]) * n - 0.5
    v = (y - centre[1] + half[1]) / (2 * half[1]) * n - 0.5
    out = np.stack(
        [
            map_coordinates(moments[..., k], [u, v], order=1, mode="nearest")
            for k in range(3)
        ],
        -1,
    )
    inside = (np.abs(x - centre[0]) < half[0]) & (np.abs(y - centre[1]) < half[1])
    return out, inside


def _level(index: int):
    return next(level for level in LEVELS if level.index == index)


def nest_moments(index: int) -> tuple[np.ndarray, np.ndarray]:
    half = np.asarray(_level(index).half)
    density = np.load(merged_dir(NEST_VARIANT) / f"l{index}.density.npy", mmap_mode="r")
    nz = density.shape[2]
    dz = 2 * half[2] / nz
    z = -half[2] + (np.arange(nz) + 0.5) * dz
    out = np.zeros(density.shape[:2] + (3,))
    for i in range(0, density.shape[0], 32):
        out[i : i + 32] = _moments(np.asarray(density[i : i + 32]), z, np.full(nz, dz))
    return out, half


def far_moments() -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    box = far.FAR_TIERS["high"]
    density = far.read_built(NEST_VARIANT)
    half = np.asarray(box.half)
    span = np.arcsinh(half[2] / box.z_scale)
    edges = box.z_scale * np.sinh(np.linspace(-span, span, density.shape[2] + 1))
    z = 0.5 * (edges[1:] + edges[:-1]) + volumes.CENTRE[2]
    return _moments(density, z, np.diff(edges)), half, volumes.CENTRE


def dust_map(size: int) -> np.ndarray:
    """The nest's dust as column, mean height and spread on the face-on grid:
    level 0 where it holds the point, the far volume elsewhere, faded over
    the last kpc of level 0."""
    texel = 2 * HALF_PC / size
    centres = -HALF_PC + (np.arange(size) + 0.5) * texel
    gy, gx = np.meshgrid(centres, centres + R0, indexing="ij")
    x, y = gx.ravel(), gy.ravel()
    level0, half0 = nest_moments(0)
    near, inside = _sample(level0, half0, (0.0, 0.0), x, y)
    farm, half_f, centre_f = far_moments()
    far, _ = _sample(farm, half_f, centre_f, x, y)
    edge = np.minimum(half0[0] - np.abs(x), half0[1] - np.abs(y))
    w = np.clip(edge / 1000.0, 0, 1) * inside
    out = near * w[:, None] + far * (1 - w[:, None])
    return out.reshape(size, size, 3)


def scatter_map(
    dust: np.ndarray, j: np.ndarray, box: volumes.Box, shield: dict
) -> np.ndarray:
    """J (R + G + B) as the volume glow reads it, times its shield at the dust's
    density, mean over each column's dust layer of `dust_map`. Times A0, albedo,
    K and tau per mag, and the J colour table, it is the column's scattered light.
    `j` is the J grid on `box`, indexed [x, y, z]."""
    size = dust.shape[0]
    texel = 2 * HALF_PC / size
    centres = -HALF_PC + (np.arange(size) + 0.5) * texel
    nodes, weights = np.polynomial.hermite_e.hermegauss(LAYER_NODES)
    weights = weights / weights.sum()
    log_nodes = np.asarray(shield["log10_density_nodes"])
    factor = np.asarray(shield["factor"])
    out = np.zeros(size * size)
    rows = 64
    for start in range(0, size, rows):
        at = slice(start * size, (start + rows) * size)
        column, mean, spread = dust[start : start + rows].reshape(-1, 3).T
        gy, gx = np.meshgrid(centres[start : start + rows], centres + R0, indexing="ij")
        for node, weight in zip(nodes, weights, strict=True):
            points = np.column_stack((gx.ravel(), gy.ravel(), mean + node * spread))
            rho = column * np.exp(-0.5 * node * node) / (np.sqrt(2 * np.pi) * spread)
            got = linear_fetch(j, box.uvw(points)) * box.inside(points)
            shielded = np.interp(np.log10(np.maximum(rho, 1e-12)), log_nodes, factor)
            out[at] += weight * got * shielded
    return out.reshape(size, size)


def local_dust() -> np.ndarray:
    """Level 1 about the Sun, as `dust_map` holds it, on its own grid."""
    level1, half1 = nest_moments(1)
    n = level1.shape[0]
    if n != LOCAL_SIZE or half1[0] != LOCAL_HALF_PC:
        raise ValueError(f"level 1 is {n} texels over {half1[0]} pc")
    return level1.transpose(1, 0, 2)


def _halve(values: np.ndarray, thickness: np.ndarray) -> tuple:
    """The next mip as the GPU sizes it (each side halved, at least 1), its
    mean density by volume, so a column through it keeps its dust."""
    nx, ny, nz = values.shape
    if nx > 1 and ny > 1:
        values = values.reshape(nx // 2, 2, ny // 2, 2, nz).mean((1, 3))
    if nz > 1:
        w = values * thickness
        values = (w[..., 0::2] + w[..., 1::2]) / (thickness[0::2] + thickness[1::2])
        thickness = thickness[0::2] + thickness[1::2]
    return values, thickness


def volume_half() -> float:
    """The local volume's half extent (pc) on each axis, level 2's."""
    extent = _level(VOLUME_LEVEL).half
    if len(set(extent)) != 1:
        raise ValueError(f"level {VOLUME_LEVEL} is not a cube")
    return float(extent[0])


def local_volume(nxy: int, nz: int) -> list[np.ndarray]:
    """Level 2's mean density (mag/pc) on `nxy`² by `nz` voxels, indexed
    [x, y, z], asinh in height, and its mips."""
    half = volume_half()
    density = np.load(merged_dir(NEST_VARIANT) / f"l{VOLUME_LEVEL}.density.npy")
    n = density.shape[2]
    dz = 2 * half / n
    # Height by the column to each voxel edge, so each slice keeps its dust.
    column = np.concatenate(
        (np.zeros(density.shape[:2] + (1,)), np.cumsum(density * dz, -1, "f8")), -1
    )
    span = np.arcsinh(half / VOLUME_Z_SCALE_PC)
    edges = VOLUME_Z_SCALE_PC * np.sinh(np.linspace(-span, span, nz + 1))
    at = (edges + half) / dz
    i = np.clip(np.floor(at).astype(int), 0, n - 1)
    f = at - i
    cut = column[..., i] + f * (column[..., i + 1] - column[..., i])
    thickness = np.diff(edges)
    values = np.diff(cut, axis=-1) / thickness
    k = density.shape[0] // nxy
    values = values.reshape(nxy, k, nxy, k, nz).mean((1, 3))
    levels = [values]
    while max(values.shape) > 1:
        values, thickness = _halve(values, thickness)
        levels.append(values)
    return levels


def volume_codes(levels: list[np.ndarray]) -> tuple[bytes, Encoding]:
    """Every mip's codes, x fastest, fine first, as `texImage3D` reads them."""
    encoding = Encoding(VOLUME_FLOOR, float(levels[0].max()))
    raw = b"".join(
        np.ascontiguousarray(
            compensate(level.astype("f4"), encoding).transpose(2, 1, 0)
        ).tobytes()
        for level in levels
    )
    return raw, encoding


def encode_linear(values: np.ndarray, reach: float) -> np.ndarray:
    return np.round(np.clip(values / reach * 0.5 + 0.5, 0, 1) * 255).astype(np.uint8)


def _rounded(v) -> list[float]:
    return np.round(np.asarray(v, float), 6).tolist()


def clouds_record() -> dict:
    """The Clouds' frames on nest axes (pc), for the client's copy of `clouds`."""
    lmc_centre, nodes, across, normal = clouds.lmc_frame()
    core, centre, toward, sigma = clouds.smc_frame()
    return {
        "lmc": {
            "centre_pc": _rounded(lmc_centre),
            "nodes": _rounded(nodes),
            "across": _rounded(across),
            "normal": _rounded(normal),
            "scale_pc": clouds.LMC_SCALE_PC,
            "z0_pc": list(clouds.LMC_Z0_PC),
            "reach_pc": clouds.LMC_REACH_PC,
        },
        "smc": {
            "core_pc": _rounded(core),
            "centre_pc": _rounded(centre),
            "toward": _rounded(toward),
            "sigma_pc": float(sigma),
            "core_share": clouds.SMC_CORE_SHARE,
            "core_scale_pc": clouds.SMC_CORE_SCALE_PC,
            "depth_pc": clouds.SMC_DEPTH_PC,
        },
    }


def metadata(
    m: model.Model,
    size: int,
    ranges: dict[str, list[float]],
    encoding: dict,
    distribution: str,
) -> dict:
    colours = {
        name: np.round(photometry.display(m.bp_rp[name])[0], 5).tolist()
        for name in m.bp_rp
    }
    return {
        "format": FORMAT,
        "distribution": distribution,
        "size": size,
        "half_pc": HALF_PC,
        "frame": {
            "origin": "the Sun",
            "unit": "pc",
            "axes": "x to the Galactic centre, y to l = 90 deg, z to the north Galactic pole",
            "rotation_to_icrs": galactic_to_icrs().round(10).tolist(),
        },
        "quantity": "G flux per pc^2 (surface) or per pc^3, M_G = 0 at 10 pc is 1",
        "maps": {
            "a": {
                "file": f"faceon-a.{size}.png",
                "channels": ["thin", "young", "thick", "warp"],
            },
            "b": {
                "file": f"faceon-b.{size}.png",
                "channels": ["dust", "dust_height", "hii", "dust_spread"],
            },
            "c": {
                "file": f"faceon-c.{size}.png",
                "channels": ["dust_disc", "dust_arms", "scatter", None],
            },
        },
        "scatter": {
            "quantity": "J (R + G + B) seen by the dust, per texel; times A0 (mag), albedo, K, tau per mag and the colour, the scattered light",
            "albedo": encoding["albedo"],
            "tau_per_mag": encoding["tau_per_mag"],
            "colour": encoding["j"]["colour"],
        },
        "log_ranges": ranges,
        "warp_range_pc": WARP_RANGE_PC,
        "thin_colour_lut": thin_colours(m),
        "colours": colours,
        "lines_rgb": list(LINES_RGB),
        "flux": m.flux,
        "clouds": clouds_record(),
        "shape": {
            "r0_pc": R0,
            "z0_pc": Z0,
            "thin_height_pc": model.THIN_HEIGHT_PC,
            "thick_height_pc": model.THICK_HEIGHT_PC,
            "young_sigma_pc": geometry.REID_SCALE * geometry.YOUNG_SIGMA_Z_PC,
            "flare_start_pc": geometry.YOUNG_FLARE_START_PC * geometry.REID_SCALE,
            "flare_slope": geometry.YOUNG_FLARE_SLOPE,
            "dust_height_pc": geometry.DUST_SCALE_HEIGHT_PC,
            "dust_arm_sigma_pc": geometry.DUST_ARM_SIGMA_PC,
            "bulge_scales_pc": list(model.BULGE_SCALES_PC),
            "bulge_angle_rad": float(model.BULGE_ANGLE),
            "bar_angle_rad": float(model.BAR_ANGLE),
            "bar_scales_pc": list(model.BAR_SCALES_PC),
            "bar_exponent": model.BAR_EXPONENT,
            "bar_out_pc": list(model.BAR_OUT_PC),
            "bar_in_pc": list(model.BAR_IN_PC),
            "bar_height_pc": model.BAR_HEIGHT_PC,
            "superthin_height_pc": model.SUPERTHIN_HEIGHT_PC,
            "bar_planform_integral": model.bar_planform_integral(),
            "nsd_scales_pc": list(model.NSD_SCALES_PC),
        },
    }


def build(
    out: Path,
    model_dir: Path,
    emission_dir: Path,
    emission: dict,
    distribution: str,
    sizes: tuple[int, ...] = SIZES,
) -> None:
    """Write the maps to `out` from the model build, and from the emission build as
    `export.glow.read_emission` returns it."""
    m = model.Model.load(model_dir / calibrate.CALIBRATION)
    j_form = emission["encoding"]["j"]
    j_bits = np.load(emission_dir / emission_build.j_bits_name("high"))
    j = j_bits.view(np.float16).astype(np.float32) / j_form["texture_scale"]
    j_box = emission_build.j_box("high")
    out.mkdir(parents=True, exist_ok=True)
    meta = None
    tiers = {}
    for size in sizes:
        cols = bake(m, size)
        a_codes, ranges = [], {}
        for name in ("thin", "young", "thick"):
            code, ranges[name] = encode_log(cols[name])
            a_codes.append(code)
        a_codes.append(encode_warp(cols["warp"]))
        dust = dust_map(size)
        b_codes = []
        code, ranges["dust"] = encode_log(dust[..., 0])
        b_codes.append(code)
        b_codes.append(encode_linear(dust[..., 1], DUST_HEIGHT_PC))
        code, ranges["hii"] = encode_log(regions_map(size, emission["regions"]))
        b_codes.append(code)
        code, ranges["dust_spread"] = encode_log(dust[..., 2])
        b_codes.append(code)
        c_codes = []
        for name in ("dust_disc", "dust_arms"):
            code, ranges[name] = encode_log(cols[name])
            c_codes.append(code)
        code, ranges["scatter"] = encode_log(
            scatter_map(dust, j, j_box, j_form["shield"])
        )
        c_codes += [code, np.full_like(code, 255)]
        Image.fromarray(np.stack(c_codes, -1), "RGBA").save(
            out / f"faceon-c.{size}.png", optimize=True
        )
        Image.fromarray(np.stack(a_codes, -1), "RGBA").save(
            out / f"faceon-a.{size}.png", optimize=True
        )
        Image.fromarray(np.stack(b_codes, -1), "RGBA").save(
            out / f"faceon-b.{size}.png", optimize=True
        )
        meta = metadata(m, size, ranges, emission["encoding"], distribution)
        nxy, nz = VOLUME_SIZES[size]
        volume_file = f"local-volume.{nxy}.bin.gz"
        levels = local_volume(nxy, nz)
        raw, encoding = volume_codes(levels)
        (out / volume_file).write_bytes(gzip.compress(raw, 9, mtime=0))
        tiers[str(size)] = {
            "maps": meta.pop("maps"),
            "log_ranges": meta.pop("log_ranges"),
            "volume": {
                "file": volume_file,
                "size": [nxy, nxy, nz],
                "levels": len(levels),
                "floor": encoding.floor,
                "top": encoding.top,
            },
        }
        logger.info("face-on %d: %s", size, {k: v for k, v in ranges.items()})
    assert meta is not None
    meta["tiers"] = tiers
    local = local_dust()
    codes, local_ranges = [], {}
    code, local_ranges["dust"] = encode_log(local[..., 0])
    codes += [code, encode_linear(local[..., 1], LOCAL_HEIGHT_PC)]
    code, local_ranges["dust_spread"] = encode_log(local[..., 2])
    codes += [code, np.full_like(code, 255)]
    Image.fromarray(np.stack(codes, -1), "RGBA").save(
        out / "local-dust.png", optimize=True
    )
    meta["local_dust"] = {
        "file": "local-dust.png",
        "half_pc": LOCAL_HALF_PC,
        "channels": ["dust", "dust_height", "dust_spread", None],
        "log_ranges": local_ranges,
        "height_range_pc": LOCAL_HEIGHT_PC,
    }
    meta["dust_height_range_pc"] = DUST_HEIGHT_PC
    meta["local_volume"] = {
        "half_pc": volume_half(),
        "z_scale_pc": VOLUME_Z_SCALE_PC,
        "encoding": "floor * expm1(code / 255 * log1p(top / floor))",
        "axes": "x fastest; height on asinh(z / z_scale_pc) over the half extent",
    }
    # The files' digest: the client asks for each file with it, so a rebuilt
    # map is never served from a cache.
    digest = hashlib.sha256()
    for path in sorted([*out.glob("*.png"), *out.glob("*.bin.gz")]):
        digest.update(path.read_bytes())
    meta["token"] = digest.hexdigest()[:16]
    meta["dust_quantity"] = (
        "A0 at 550 nm (mag) of the column, its mean height and spread (pc) on nest axes"
    )
    meta.pop("size")
    (out / "metadata.json").write_text(json.dumps(meta, indent=1))
