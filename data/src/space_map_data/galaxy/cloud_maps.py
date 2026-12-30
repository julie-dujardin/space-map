"""Magellanic light and extinction columns for the glow march.

Columns follow Sun rays through the young surface. The reference plane
labels rays so that thickness cannot blur the image seen from the Sun.
Light is observed V flux per steradian. Heights and widths are in kpc
along the plane normal. Dust is the full line-of-sight A_V in magnitudes.
"""

import io
import json
import logging
import tarfile
import uuid
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import tifffile
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.dust.nest import galactic_to_icrs
from space_map_data.export.credit_kind import CATALOGUE, PAPER
from space_map_data.extrasolar.galaxies import images
from space_map_data.extrasolar.sources import gaia, magellanic
from space_map_data.galaxy import clouds, photometry, sources, surfaces
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)


def catalogue(directory: Path = gaia.DR4_DIR) -> np.ndarray:
    """RA, Dec, V flux, BP−RP and surface code (−1 for foreground)."""
    magellanic.check_downloads(directory)
    gaia.check_downloads(directory)
    members = magellanic.Members.read(directory)
    main = gaia.region_files(directory / "gaia_source", "gaia_source")
    nss = {
        table: gaia.region_files(directory / table, table) for table in gaia.NSS_TABLES
    }
    columns = [
        "source_id",
        "ra",
        "dec",
        "phot_g_mean_mag",
        "phot_bp_mean_mag",
        "phot_rp_mean_mag",
        "pseudocolour",
        "astrometry_origin",
        *gaia.NSS_ASTROMETRY,
        "ruwe",
        "unreliable_astrometry",
    ]
    parts = []
    for region in sorted(members.source.keys() | members.crowded.keys()):
        known = pq.read_table(main[region], columns=columns)
        extra = members.region(region, known["source_id"].to_numpy(), columns)
        stars = pa.concat_tables([known, extra.rows], promote_options="permissive")
        solutions = {
            table: pq.read_table(
                paths[region], columns=["source_id", *gaia.NSS_ASTROMETRY]
            )
            for table, paths in nss.items()
            if region in paths
        }
        stars, _ = gaia.fill_nss(stars, solutions)
        ids = stars["source_id"].to_numpy()
        positioned = gaia.positionable(stars) & gaia.dr4_quality(stars)
        member = extra.holds(ids) & ~positioned
        keep = (member | positioned) & gaia.usable_member(stars)
        code = np.full(len(ids), -1, np.int8)
        code[member] = extra.cloud_of(ids[member])
        bp = floats(stars, "phot_bp_mean_mag") - floats(stars, "phot_rp_mean_mag")
        pseudo, _ = magellanic.bp_rp_from_pseudocolour(floats(stars, "pseudocolour"))
        colour = np.where(np.isfinite(bp), bp, pseudo)
        v = floats(stars, "phot_g_mean_mag") - photometry.gaia_minus_v(
            np.clip(np.nan_to_num(colour, nan=1.0), *photometry.BP_RP_RANGE)
        )
        parts.append(
            np.stack(
                [floats(stars, "ra"), floats(stars, "dec"), 10 ** (-0.4 * v), bp, code],
                axis=1,
            )[keep]
        )
    return np.concatenate(parts)


# NOIRLab gives north clockwise from the top of each TIFF.
SIZE = 1024
FRAMES = {
    "lmc": (
        "a",
        6737,
        6536,
        15 * (5 + 15 / 60 + 10.99 / 3600),
        -(71 + 33 / 60 + 59.42 / 3600),
        561.0,
        544.26,
        16.9,
    ),
    "smc": (
        "b",
        3827,
        3190,
        15 * (54 / 60 + 38.83 / 3600),
        -(72 + 52 / 60 + 7.66 / 3600),
        318.69,
        265.64,
        -30.1,
    ),
}


def pixels(name, ra, dec):
    _, w, h, a, d, width, height, angle = FRAMES[name]
    east, north, los = surfaces.cosines(
        surfaces.Cloud(name, (a, d), 0, False, False), ra, dec
    )
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    x = (-c * east + s * north) / los
    y = (-s * east - c * north) / los
    u = x / np.radians(width / 60)
    v = y / np.radians(height / 60)
    # Gaia foreground centroids constrain the residual mosaic distortion.
    if name == "lmc":
        dx = (
            -0.225
            - 0.6462 * u
            - 2.0896 * v
            + 10.4481 * u * u
            + 35.7752 * u * v
            + 0.0959 * v * v
        )
        dy = (
            -0.2832
            + 4.4671 * u
            + 2.9093 * v
            - 0.0314 * u * u
            + 9.8209 * u * v
            + 34.4103 * v * v
        )
    else:
        dx = -0.9595 - 3.1965 * u + 1.4173 * v
        dy = 0.1312 - 1.7018 * u - 2.7266 * v
    return (w - 1) / 2 + w * u + dx, (h - 1) / 2 + h * v + dy


def frame(surface: surfaces.Surface) -> tuple[np.ndarray, ...]:
    """Sun-centred Galactic axes. Positive height points away from the Sun."""
    host = surfaces.HOSTS[surface.cloud.name]
    centre = clouds.sky_vectors(host.ra, host.dec)[0] * host.distance / 1000
    sight, north, east = clouds.sky_vectors(*surface.cloud.centre)
    if not surface.cloud.tilted:
        return centre, east, north, sight
    i, theta = np.radians([surface.plane.inclination, surface.plane.nodes])
    nodes = np.cos(theta) * north + np.sin(theta) * east
    near = np.sin(theta) * north - np.cos(theta) * east
    return (
        centre,
        nodes,
        np.cos(i) * near - np.sin(i) * sight,
        np.cos(i) * sight + np.sin(i) * near,
    )


def grid(surface: surfaces.Surface, size: int, half: float) -> tuple[np.ndarray, ...]:
    """Label each Sun ray by its intersection with the reference plane."""
    centre, u, v, n = frame(surface)
    axis = ((np.arange(size) + 0.5) * 2 / size - 1) * half
    pos = centre + axis[:, None, None] * v + axis[None, :, None] * u
    distance = np.linalg.norm(pos, axis=-1)
    mu = (centre @ n) / distance
    solid = mu * (2 * half / size / distance) ** 2
    x, y, z = np.moveaxis(pos @ galactic_to_icrs().T, -1, 0)
    ra, dec = np.degrees(np.arctan2(y, x)), np.degrees(np.arctan2(z, np.hypot(x, y)))
    depth = surface.depth(ra, dec)
    height = (depth.distance - distance[..., None]) * mu[..., None]
    width = depth.thickness * mu[..., None]
    return ra, dec, solid, mu, height, width, depth.share[..., 0]


def extinction(name: str, root: Path, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    path = (
        root
        / "heritage-bembb"
        / f"heritage_{name}_rebin_dust_fit_maps_bembb_19apr14.tar.gz"
    )
    with tarfile.open(path) as archive:
        member = archive.extractfile(f"{name}_bembb_19apr14_dust_param_exp.final.fits")
        if member is None:
            raise ValueError(path)
        with fits.open(io.BytesIO(member.read())) as hdus:
            mass = hdus["log_sigma_mass"]
            density = np.nan_to_num(10.0**mass.data)
            sky = WCS(mass.header)
    y, x = np.indices(density.shape)
    coords = sky.pixel_to_world_values(x, y)
    with fits.open(root / "skowron-2021" / "skowron2020_evi.fits") as hdus:
        ogle = hdus[0]
        u, v = WCS(ogle.header).world_to_pixel_values(*coords)
        evi = ndimage.map_coordinates(ogle.data, [v, u], order=1, cval=np.nan)
    # Nearby non-detections estimate foreground without fitting away diffuse dust.
    host = surfaces.HOSTS[name]
    centre = surfaces.Cloud(name, (host.ra, host.dec), 0, False, False)
    cosine = surfaces.cosines(centre, *coords)[2]
    nearby = cosine > np.cos(np.radians(4 if name == "lmc" else 2))
    good = np.isfinite(evi) & (evi > 0)
    blank = ndimage.gaussian_filter(density, 3) < 1e-4
    offset = np.median(evi[good & nearby & blank])
    valid = good & (density > 0)
    slope = (evi[valid].mean() - offset) / density[valid].mean()
    if not slope > 0:
        raise ValueError("No positive reddening gradient")
    scale = 2 * 3.1 / 1.3 * slope
    logger.info(
        "%s: %d dust pixels, E(V-I) = %.5f + %.5f Σ, A_V/Σ %.5f",
        name,
        valid.sum(),
        offset,
        slope,
        scale,
    )
    u, v = sky.world_to_pixel_values(ra, dec)
    return ndimage.map_coordinates(density, [v, u], order=1) * scale


def credits() -> list[dict]:
    keys = {
        "smash-clouds",
        "skowron-2021",
        "heritage-bembb",
        "jacyszyn-dobrzeniecka-2016",
    }
    entries: list[dict] = [
        {
            "key": c.key,
            "name": c.title,
            "citation": c.reference,
            "kind": CATALOGUE,
            "source": c.terms_url,
            "license": c.license,
            "distribution": c.distribution,
        }
        for c in load_catalogues("galaxy-structure")
        if c.key in keys
    ]
    entries.append(
        {
            "key": "gaia-dr4",
            "name": "Gaia DR4",
            "citation": "ESA/Gaia/DPAC",
            "kind": CATALOGUE,
            "source": "https://www.cosmos.esa.int/web/gaia/dr4",
            "license": "CC BY-NC 3.0 IGO",
            "distribution": "non-commercial",
        }
    )
    for key, citation, doi in [
        ("choi-2018", "Choi et al. 2018", "10.3847/1538-4357/aae083"),
        ("saroon-2022", "Saroon & Subramanian 2022", "10.1051/0004-6361/202141435"),
        ("padoan-2001", "Padoan et al. 2001", "10.1086/321735"),
        (
            "smidge-2021",
            "Yanchulova Merica-Jones et al. 2021",
            "10.3847/1538-4357/abc48b",
        ),
    ]:
        entries.append(
            {
                "key": key,
                "name": citation,
                "citation": citation,
                "kind": PAPER,
                "source": f"https://doi.org/{doi}",
                "license": None,
                "distribution": "open",
            }
        )
    return entries


def available(directory: Path = surfaces.FILE.parent) -> bool:
    present = [(directory / f"{name}.npz").is_file() for name in FRAMES]
    if any(present) and not all(present):
        raise FileNotFoundError("Incomplete Magellanic map pair")
    if not any(present):
        return False
    read(directory)
    return True


def read(directory: Path = surfaces.FILE.parent) -> dict[str, tuple[dict, np.ndarray]]:
    paths = {name: directory / f"{name}.npz" for name in FRAMES}
    maps = {}
    generation = None
    for name, path in paths.items():
        with np.load(path) as product:
            meta = json.loads(product["metadata"].item())
            bits = product["bits"]
            current = meta.pop("generation", None)
            if (
                not isinstance(current, str)
                or not current
                or (generation is not None and current != generation)
            ):
                raise ValueError("Missing or mixed Magellanic map generation")
            generation = current
            if (
                meta.get("texture") != 6 + magellanic.CLOUD_NAMES.index(name)
                or meta.get("size") != SIZE
                or bits.shape != (4, SIZE, SIZE, 4)
                or bits.dtype != "<u2"
            ):
                raise ValueError(f"Invalid {name} map")
            maps[name] = meta, bits
    return maps


def resolved_map(
    surface: surfaces.Surface, stars: np.ndarray, solid: np.ndarray, half: float
) -> tuple[np.ndarray, float]:
    """Resolved column and the flux of members beyond its footprint."""
    centre, u, v, n = frame(surface)
    axes = galactic_to_icrs() @ np.column_stack((u, v, n))
    code = magellanic.CLOUD_NAMES.index(surface.cloud.name)
    size = len(solid)
    out = np.zeros_like(solid)
    outside = 0.0
    for start in range(0, len(stars), 250000):
        batch = stars[start : start + 250000]
        ra, dec, flux, _, _ = batch[batch[:, 4] == code].T
        a, d = np.radians(ra), np.radians(dec)
        ray = np.column_stack((np.cos(a) * np.cos(d), np.sin(a) * np.cos(d), np.sin(d)))
        x, y, z = (ray @ axes).T
        t = (centre @ n) / z
        i, j = (
            np.floor(((q * t - centre @ axis) / half + 1) * size / 2).astype(int)
            for q, axis in ((x, u), (y, v))
        )
        valid = (z > 0) & (i >= 0) & (i < size) & (j >= 0) & (j < size)
        outside += float(flux[~valid].sum())
        np.add.at(out, (j[valid], i[valid]), flux[valid])
    return ndimage.gaussian_filter(out, 0.65) / solid, outside


def render(name: str, stars: np.ndarray) -> tuple[np.ndarray, ...]:
    """Member and foreground PSFs, and the member colour in 32-pixel cells."""
    _, w, h, *_ = FRAMES[name]
    shape = (h, w)
    member, foreground = (np.zeros(shape, "f") for _ in range(2))
    cores = np.zeros(shape, "f")
    colours = np.zeros((h // 32 + 1, w // 32 + 1, 4))
    code = magellanic.CLOUD_NAMES.index(name)
    for start in range(0, len(stars), 250000):
        ra, dec, v, bp, k = stars[start : start + 250000].T
        x, y = pixels(name, ra, dec)
        keep = (x >= 0) & (x < w - 1) & (y >= 0) & (y < h - 1) & ((k == code) | (k < 0))
        x, y, v, bp, k = (a[keep] for a in (x, y, v, bp, k))
        ix, iy = x.astype(int), y.astype(int)
        np.maximum.at(cores, (y.round().astype(int), x.round().astype(int)), v)
        for out, mask in ((member, k == code), (foreground, k < 0)):
            for j in range(2):
                for i in range(2):
                    weight = v * (1 - abs(x - ix - i)) * (1 - abs(y - iy - j))
                    np.add.at(out, (iy[mask] + j, ix[mask] + i), weight[mask])
        at = (k == code) & np.isfinite(bp)
        rgb = photometry.display(bp[at])
        np.add.at(
            colours,
            (iy[at] // 32, ix[at] // 32),
            np.column_stack((rgb * v[at, None], v[at])),
        )
    for out in (member, foreground):
        ndimage.gaussian_filter(out, 0.9, output=out)
    mask = np.zeros(shape, bool)
    for mag, radius in ((13, 4), (10, 9), (8, 20)):
        mask |= ndimage.maximum_filter(cores, 2 * radius + 1) > 10 ** (-0.4 * mag)
    if name == "smc":
        # 47 Tuc, NGC 362 and a saturated foreground halo survive the PSF cut.
        y, x = np.ogrid[:h, :w]
        for a, b, r in ((3140, 355, 315), (751, 615, 135), (2904, 2744, 105)):
            mask |= (x - a) ** 2 + (y - b) ** 2 < r * r
    return member, foreground, mask, colours


def decoded(photo: np.ndarray) -> np.ndarray:
    """Linear RGB above the sky from a 16-bit L*-RGB press TIFF."""
    lightness = photo * np.float32(100 / 65535)
    linear = np.where(
        lightness > 8, ((lightness + 16) / 116) ** 3, lightness / np.float32(903.3)
    )
    # The press stretch keeps a sky floor; read as light it would spread over the square.
    sky = np.percentile(
        ndimage.median_filter(linear[::8, ::8], (9, 9, 1)), 5, axis=(0, 1)
    )
    return np.maximum(linear - sky.astype(np.float32), 0)


def sample(image, x, y, sigma) -> np.ndarray:
    # Large kernels only set the local colour reference.
    if sigma >= 32:
        pooled = ndimage.uniform_filter(image, 8)[4::8, 4::8]
        return sample(pooled, (x - 4) / 8, (y - 4) / 8, sigma / 8)
    blurred = ndimage.gaussian_filter(image, sigma)
    return ndimage.map_coordinates(blurred, [y, x], order=1)


def light(
    name, root, stars, ra, dec, solid, mu, resolved
) -> tuple[np.ndarray, np.ndarray]:
    f, w, h, _, _, width, height, _ = FRAMES[name]
    area = np.radians(width / 60) / w * np.radians(height / 60) / h
    x, y = pixels(name, ra, dec)
    sigma = np.sqrt(np.median(solid) / area) * 0.5
    rim = np.minimum.reduce([x, y, w - 1 - x, h - 1 - y])
    blend = np.clip(rim / 350, 0, 1)
    blend = blend**2 * (3 - 2 * blend)
    member, foreground, mask, colours = render(name, stars)
    photo = decoded(tifffile.imread(root / "smash-clouds" / f"noirlab2030{f}.tif"))
    raw = photo.mean(axis=2)
    flux = 10 ** (-0.4 * sources.lvdb_cloud(name).apparent_v)
    # SMASH compresses crowded fields. Anchor the local zero point to Gaia.
    clean = images.fill(raw, mask)
    local = ndimage.uniform_filter(clean, 96)
    stars_per_pixel = ndimage.uniform_filter(member, 96)
    gain = stars_per_pixel / np.maximum(local, 0.001)
    del stars_per_pixel
    # Retain broad structure even where the rendered cores saturate the photo.
    shape = sample(clean * local, x, y, sigma)
    template = sample(clean, x, y, sigma)
    local_colour = sample(clean, x, y, 120)
    del clean
    outer = np.zeros_like(solid)
    if name == "lmc":
        axis = ((np.arange(len(x)) + 0.5) * 2 / len(x) - 1) * clouds.LMC_REACH_PC
        radius = np.hypot(axis[:, None], axis)
        disc = np.exp(-radius / clouds.LMC_SCALE_PC) / mu
        ring = (radius > 2500) & (radius < 3500) & (blend == 1)
        outer = (
            disc * np.median(shape[ring] / disc[ring]) * (radius < clouds.LMC_REACH_PC)
        )
    else:
        # Continue the SMC wing with the measured member envelope.
        envelope = ndimage.gaussian_filter(resolved, 10)
        rim_cells = (blend > 0.25) & (blend < 0.75) & (envelope > 0)
        outer = envelope * np.median(shape[rim_cells] / envelope[rim_cells])
    remaining = flux - np.sum(resolved * solid)
    if remaining <= 0:
        raise ValueError("Resolved flux exceeds LVDB")
    scale = remaining * area / np.sum((shape * blend + outer * (1 - blend)) * solid)
    residual = np.maximum(raw * (gain + local * scale) - foreground - member, 0)
    del member, foreground, gain, local
    residual = images.fill(residual, mask)
    image = sample(residual, x, y, sigma) / area
    # The clipped PSF wings must not set the large-scale light profile.
    ratio = ndimage.gaussian_filter(shape, 4) / np.maximum(
        ndimage.gaussian_filter(image, 4), 1e-10
    )
    diffuse = image * ratio * blend + outer * (1 - blend)
    diffuse *= remaining / np.sum(diffuse * solid)
    logger.info(
        "%s: V %.3f, scale %.6g, resolved %.5f, masked %.5f",
        name,
        -2.5 * np.log10(flux),
        scale,
        1 - remaining / flux,
        mask.mean(),
    )
    del residual, raw
    # Trust broad photo colours most where the signal is strong.
    smooth = ndimage.gaussian_filter(colours, (1.5, 1.5, 0))
    total = diffuse + resolved
    weight = total * solid
    trust = blend * local_colour**2 / (local_colour**2 + 0.06**2)
    brightness = smooth[..., :3].mean(axis=-1) / np.maximum(smooth[..., 3], 1e-20)
    coords = [(y + 0.5) / 32 - 0.5, (x + 0.5) / 32 - 0.5]
    grey = ndimage.map_coordinates(brightness, coords, order=1)
    trust[grey == 0] = 0
    channels = []
    for channel in range(3):
        data = images.fill(photo[..., channel], mask)
        ratio = sample(data, x, y, sigma) / np.maximum(template, 1e-5)
        reference = sample(data, x, y, 120) / np.maximum(local_colour, 1e-5)
        tint = smooth[..., channel] / np.maximum(smooth[..., 3], 1e-20)
        target = ndimage.map_coordinates(tint, coords, order=1)
        mean = colours[..., channel].sum() / colours[..., 3].sum()
        contrast = np.clip(ratio / np.maximum(reference, 0.001), 0.5, 2)
        photo_tint = trust * grey * np.clip(ratio, 0.5, 2)
        inner = blend * np.where(target > 0, target, mean) * contrast
        channels.append((mean, photo_tint, inner))

    def balance(outer):
        # One gain per channel white-balances the press colours to the drawn stars.
        gains = []
        for (mean, photo_tint, inner), beyond in zip(channels, outer, strict=True):
            colour = photo_tint + (beyond * (1 - blend) + inner) * (1 - trust)
            gains.append(colour * (mean * weight.sum() / np.sum(colour * weight)))
        return np.stack(gains, axis=-1)

    # Past the photo, carry on the colour of its edge so no seam shows.
    edge = (blend > 0.25) & (blend < 1)
    first = balance([mean for mean, _, _ in channels])
    return total, balance(np.average(first[edge], axis=0, weights=weight[edge]))


def bake(
    name: str,
    surface: surfaces.Surface,
    root: Path,
    stars: np.ndarray,
    size: int = SIZE,
) -> tuple[dict, np.ndarray]:
    half = clouds.LMC_REACH_PC / 1000 if name == "lmc" else 6.0
    ra, dec, solid, mu, height, width, near = grid(surface, size, half)
    av = extinction(name, root, ra, dec)
    resolved, outside = resolved_map(surface, stars, solid, half)
    total, rgb = light(name, root, stars, ra, dec, solid, mu, resolved)
    # Stars beyond the square hand over to the whole diffuse column.
    diffuse_flux = float(np.sum((total - resolved) * solid))
    if outside > diffuse_flux:
        raise ValueError("Outlying members exceed diffuse flux")
    dust = height[..., 0]
    spread = width[..., 0]
    if name == "smc":
        dust = near * height[..., 0] + (1 - near) * height[..., 1] - 3 * mu
        spread = 0.5 * mu
    layers = [
        np.dstack((total, resolved, rgb[..., :2])),
        np.dstack((rgb[..., 2], av, dust, spread)),
        np.dstack((height[..., 0], width[..., 0], height[..., 1], width[..., 1])),
        np.dstack((near, mu, 0 * mu, 0 * mu)),
    ]
    values = np.stack(layers).astype("<f2")
    if not np.isfinite(values).all():
        raise ValueError("Invalid map values")
    meta = {
        "outside_diffuse_share": outside / diffuse_flux,
        "layers": [
            ["total_v_sr", "resolved_v_sr", "red", "green"],
            ["blue", "av", "dust_z", "dust_sigma"],
            ["near_z", "near_sigma", "far_z", "far_sigma"],
            ["near_share", "mu", None, None],
        ],
        "size": size,
        "half_kpc": half,
        "frame": [a.tolist() for a in frame(surface)],
        "texture": 6 + magellanic.CLOUD_NAMES.index(name),
    }
    return meta, values.view("<u2")


def build(
    directory: Path = surfaces.FILE.parent,
    root: Path = surfaces.ROOT,
    stars: np.ndarray | None = None,
) -> None:
    if stars is None:
        stars = catalogue()
    grids = surfaces.load()
    directory.mkdir(exist_ok=True, parents=True)
    generation = uuid.uuid4().hex
    for name in FRAMES:
        metadata, bits = bake(name, grids[name, "young"], root, stars)
        metadata["generation"] = generation
        path = directory / f"{name}.npz"
        part = path.with_suffix(".npz.part")
        with part.open("wb") as handle:
            np.savez_compressed(handle, metadata=json.dumps(metadata), bits=bits)
    for name in FRAMES:
        (directory / f"{name}.npz.part").replace(directory / f"{name}.npz")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    build()
