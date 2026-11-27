"""The gates of the model light. Each writes its numbers to `<build>/gates/`."""

import json
import logging
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.store import write_json
from space_map_data.galaxy import calibrate, model, photometry, sources
from space_map_data.galaxy.geometry import R0
from space_map_data.galaxy.model import Model

logger = logging.getLogger(__name__)

# Lian et al. 2024, and the targets the report sets beside it.
LIAN_HALF_LIGHT_PC = (5750.0, 380.0)
FLYNN_SIGMA_V = 24.4
TARGET_M_V = -21.4
TARGET_G_R = (0.68, 0.72)
TARGET_B_V = 0.73
# Lian's profile ends at 17 kpc (their R0 = 8.2 kpc).
LIAN_REACH_PC = 17_000.0 * R0 / sources.LIAN_R0
RING_STEP_PC = 50.0
RING_REACH_PC = 30_000.0
AZIMUTHS = 96


def _heights() -> np.ndarray:
    """Heights for an integral through the disc, dense at the plane."""
    half = 2.0 * np.sinh(np.linspace(0.0, np.arcsinh(15_000.0 / 2.0), 400))
    return np.concatenate((-half[:0:-1], half))


def face_on_rings(m: Model, names) -> dict[str, dict[str, np.ndarray]]:
    """Per component, the light in each ring about the centre, in G and V flux."""
    edges = np.arange(0.0, RING_REACH_PC + RING_STEP_PC, RING_STEP_PC)
    middle = 0.5 * (edges[1:] + edges[:-1])
    angle = (np.arange(AZIMUTHS) + 0.5) / AZIMUTHS * 2 * np.pi
    R, A = np.meshgrid(middle, angle, indexing="ij")
    x, y = R0 + R.ravel() * np.cos(A.ravel()), R.ravel() * np.sin(A.ravel())
    heights = _heights()
    dz = np.gradient(heights)
    area = np.pi * np.diff(edges**2)
    out = {
        name: {"G": np.zeros(len(middle)), "V": np.zeros(len(middle))} for name in names
    }
    for h, step in zip(heights, dz, strict=True):
        z = np.full(len(x), h - 21.0)
        for name, density in m.densities(x, y, z, names).items():
            column = density.reshape(len(middle), AZIMUTHS).mean(axis=1) * step
            bp = (
                np.interp(middle, m.radius, m.thin_bp_rp)
                if name == "thin"
                else m.bp_rp[name]
            )
            out[name]["G"] += column * area
            out[name]["V"] += (
                column * area * 10.0 ** (0.4 * photometry.gaia_minus_v(bp))
            )
    out["_edges"] = {"G": edges, "V": edges}
    return out


def half_light(rings: dict, names, band: str, reach: float) -> float:
    edges = rings["_edges"][band]
    total = sum(rings[name][band] for name in names)
    keep = edges[1:] <= reach
    cumulative = np.cumsum(total[keep])
    return float(np.interp(0.5 * cumulative[-1], cumulative, edges[1:][keep]))


def lian_half_light(values: np.ndarray) -> float:
    """The half-light radius of a Lian profile as their method takes it: linear
    between ring centres on 10 pc steps."""
    lian = sources.lian_profiles()
    fine = np.arange(0.0, lian.edges[-1], 10.0)
    sigma = np.interp(fine, lian.radius, values)
    light = np.cumsum(2 * np.pi * fine * sigma * 10.0)
    return float(np.interp(0.5 * light[-1], light, fine))


def band_totals(m: Model, rings: dict, names) -> dict:
    """Absolute magnitudes and colours of the summed light of `names`."""
    flux = {band: 0.0 for band in ("G", "V", "B", "g", "r")}
    for name in names:
        if name in rings:
            g_flux = rings[name]["G"]
            bp = (
                np.interp(
                    0.5 * (rings["_edges"]["G"][1:] + rings["_edges"]["G"][:-1]),
                    m.radius,
                    m.thin_bp_rp,
                )
                if name == "thin"
                else np.full(len(g_flux), m.bp_rp[name])
            )
        else:
            g_flux, bp = np.array([m.flux[name]]), np.array([m.bp_rp[name]])
        offsets = photometry.band_magnitudes(np.zeros(len(bp)), bp)
        for band in flux:
            flux[band] += float((g_flux * 10.0 ** (-0.4 * offsets[band])).sum())
    mags = {band: -2.5 * np.log10(value) for band, value in flux.items()}
    return {
        "M_G": mags["G"],
        "M_V": mags["V"],
        "L_V_sun": 10.0 ** (-0.4 * (mags["V"] - photometry.SUN_V)),
        "g_r": mags["g"] - mags["r"],
        "B_V": mags["B"] - mags["V"],
    }


def galaxy_gate(out: Path, glow_dir: Path, far_side: float) -> None:
    """Gates 1 to 3: half-light radius, the column at the Sun, the whole Galaxy."""
    m = Model.load(out / calibrate.CALIBRATION, far_side)
    disc_names = (*model.DISC, *model.CENTRE, "halo")
    rings = face_on_rings(m, disc_names)
    lian_like = (*model.DISC, "bulge", "bar", "superthin")
    lian = sources.lian_profiles()
    half = {
        band: {
            "as_lian_to_17_kpc": half_light(rings, lian_like, band, LIAN_REACH_PC),
            "with_nuclear_disc": half_light(
                rings, (*lian_like, "nsd", "nsc"), band, LIAN_REACH_PC
            ),
            "all_to_30_kpc": half_light(rings, disc_names, band, RING_REACH_PC),
        }
        for band in ("G", "V")
    }
    half["lian_files"] = {
        "bolometric": lian_half_light(lian.bolometric),
        "r": lian_half_light(lian.r),
        "H": lian_half_light(lian.h),
    }
    column = json.loads((out / calibrate.CALIBRATION).read_text())["column"]
    parts = calibrate.model_column(m, (*model.DISC, *model.CENTRE, "halo"))
    model_g = sum(part["g"] for part in parts.values())
    model_rgb = sum(part["rgb"] for part in parts.values())
    bp_model = float(photometry.bp_rp_of_display(model_rgb))
    bp_cat = column["column_bp_rp"]

    def to_v(flux_g: float, bp: float) -> float:
        flux_v = flux_g * 10.0 ** (0.4 * photometry.gaia_minus_v(bp))
        return float(flux_v / 10.0 ** (-0.4 * photometry.SUN_V))

    lian_r_sun = float(np.interp(R0, lian.radius, lian.r))
    local = {
        "catalogue_g_per_pc2": column["column_g_per_pc2"],
        "model_g_per_pc2": model_g,
        "catalogue_l_v_per_pc2": to_v(column["column_g_per_pc2"], bp_cat),
        "model_l_v_per_pc2": to_v(model_g, bp_model),
        "flynn_l_v_per_pc2": FLYNN_SIGMA_V,
        "lian_r_at_sun_l_r_per_pc2": lian_r_sun,
        "column_height_pc": calibrate.COLUMN_HEIGHT_PC,
        "model_bp_rp": bp_model,
        "catalogue_bp_rp": bp_cat,
        "share_by_component": {k: v["g"] / model_g for k, v in parts.items()},
    }
    everything = band_totals(m, rings, disc_names)
    by_component = {name: band_totals(m, rings, (name,)) for name in disc_names}
    clouds = {name: band_totals(m, rings, (name,)) for name in ("lmc", "smc")}
    result = {
        "half_light_pc": half,
        "half_light_target_pc": LIAN_HALF_LIGHT_PC,
        "local": local,
        "galaxy": everything,
        "galaxy_targets": {"M_V": TARGET_M_V, "g_r": TARGET_G_R, "B_V": TARGET_B_V},
        "components": by_component,
        "clouds": clouds,
        "far_side": far_side,
    }
    write_json(out / "gates" / "galaxy.json", result)
    logger.info("galaxy: R_half %s, M_V %.2f", half["G"], everything["M_V"])
