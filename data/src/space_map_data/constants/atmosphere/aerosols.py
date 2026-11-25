"""Aerosol microphysics + column optics per body.

Two phase-function families:

- `LogNormalMie` — spherical droplets/particles; the export runs Mie theory
  over a log-normal size distribution (effective radius + variance).
- `DoubleHenyeyGreenstein` — per-channel empirical fits for irregular
  particles (Mars dust, Titan fractal aggregates) that sphere-based Mie
  theory cannot represent.

Columns are given at the body's render reference level at the render
wavelengths (680/550/440 nm). Unlike the Rayleigh side, aerosol burdens are
weather — every value here is a *representative clear-conditions* pick from
the cited range, and scaling them is legitimate tuning.
"""

from typing import NamedTuple


class LogNormalMie(NamedTuple):
    """Spherical-particle population for the Mie phase precompute."""

    refractive_index_real: float
    # Positive convention; the export negates it into the m = n - ik solver form.
    refractive_index_imag: float
    effective_radius_um: float
    effective_variance: float


class DoubleHenyeyGreenstein(NamedTuple):
    """p = w·HG(g_forward) + (1-w)·HG(g_back)."""

    forward_weight: float
    g_forward: float
    g_back: float


class Aerosol(NamedTuple):
    """One body's haze layer: phase model (by key into PHASE_MODELS, so bodies
    with the same particle population share one exported LUT) + column optics
    at the reference level."""

    phase: str
    scale_height_km: float
    scatter_per_km: tuple[float, float, float]
    absorption_per_km: tuple[float, float, float]
    # Scattering that feeds the renderer's multiple-scatter ambient, when it
    # differs from the single-scatter column: light scattered many times takes
    # the albedo once per bounce, which the one-bounce march cannot.
    multi_scatter_per_km: tuple[float, float, float] | None = None


# Red: the MSL engineering-camera fit (Chen-Chen et al. 2019, Icarus 330, 16;
# implements Wolff et al. 2009 dust) at 650 nm, w=0.743±0.106, g1=0.889±0.098,
# g2=0.094±0.250, overall g=0.687. Shorter wavelengths are more forward-peaked
# (Tomasko et al. 1999, table 8: g = 0.777 at 443.6 nm, 0.677 at 670.8 nm):
# the diffraction lobe narrows as λ/r, so 1 - g1 scales with λ, and the lobe
# weight is set to reach the measured g (0.730 at 550 nm, interpolated). That
# lobe is what turns the sky around a low Sun blue.
_MARS_DHG_RED = DoubleHenyeyGreenstein(0.743, 0.889, 0.094)


def _mars_dhg(wavelength_nm: float, g: float) -> DoubleHenyeyGreenstein:
    red = _MARS_DHG_RED
    g_forward = 1.0 - (1.0 - red.g_forward) * wavelength_nm / 650.0
    weight = (g - red.g_back) / (g_forward - red.g_back)
    return DoubleHenyeyGreenstein(weight, g_forward, red.g_back)


_MARS_DHG = {
    "r": _MARS_DHG_RED,
    "g": _mars_dhg(550.0, 0.730),
    "b": _mars_dhg(440.0, 0.777),
}

# Empirical stand-in for Tomasko et al. 2008's tabulated fractal-aggregate
# phase functions (paywalled): strong forward peak + modest back lobe, blue
# slightly more forward-peaked (smaller effective scatterer). Aggregates of
# ~3000×0.05 µm monomers are outside sphere-Mie's reach.
_TITAN_DHG = {
    "r": DoubleHenyeyGreenstein(0.85, 0.66, -0.38),
    "g": DoubleHenyeyGreenstein(0.86, 0.70, -0.40),
    "b": DoubleHenyeyGreenstein(0.87, 0.75, -0.42),
}


# Particle populations, keyed for LUT sharing across bodies.
PHASE_MODELS: dict[str, LogNormalMie | dict[str, DoubleHenyeyGreenstein]] = {
    "continental": LogNormalMie(1.44, 0.006, 0.30, 0.20),
    "mars_dust": _MARS_DHG,
    "h2so4_cloud": LogNormalMie(1.44, 0.0, 1.05, 0.07),
    "titan_tholin": _TITAN_DHG,
    "nh3_haze": LogNormalMie(1.42, 0.001, 0.55, 0.20),
    "ice_giant_haze": LogNormalMie(1.40, 0.0, 0.05, 0.30),
    "pluto_tholin": LogNormalMie(1.69, 0.018, 0.15, 0.25),
    "triton_haze": LogNormalMie(1.50, 0.001, 0.17, 0.25),
}


AEROSOLS: dict[str, Aerosol] = {
    # OPAC continental-average mixture (Hess, Koepke & Schult 1998, BAMS 79,
    # 831, table 3 at RH 80%): σ_ext(550) = 0.075/km, ω0 = 0.925, Ångström
    # α = 1.42 → scatter ∝ λ^-1.42; column τ(550) ≈ 0.09 with the 1.2 km
    # scale height ≈ the observed global-mean AOD. H = 1.2 km is Elterman's
    # 1968 tropospheric profile (the Bruneton/Nishita convention; OPAC's own
    # continental profile is a 2 km mixed layer). Phase: RH-swollen
    # water-soluble mode, n ≈ 1.44 (Shettle & Fenn 1979 dry 1.53-0.006i
    # toward water 1.33), r_eff 0.3 µm; Mie g ≈ 0.75 vs OPAC's 0.70.
    "continental": Aerosol(
        phase="continental",
        scale_height_km=1.2,
        scatter_per_km=(0.0513, 0.0694, 0.0952),
        absorption_per_km=(5.6e-3, 5.6e-3, 5.6e-3),
    ),
    # Mars dust, clear-season background: τ_ext ≈ 0.15 (low end of the
    # 0.15-0.4 clear-conditions range — higher picks storm-veil the surface
    # albedo features that define the disc) over an 11 km well-mixed column
    # (Conrath 1975 profile ≈ gas scale height) → β_ext ≈ 0.0136/km, grey
    # across the visible (r_eff 1.6 µm » λ; Tomasko et al. 1999).
    # Single-scattering albedo: ω(650) = 0.975 (Wolff et al. 2009 via
    # Chen-Chen 2019), ω(443.6) = 0.755 (Tomasko 1999 table 8), ω(550) =
    # 0.846 interpolated between Tomasko's 443.6 and 670.8 nm values. The
    # butterscotch sky away from the Sun is light scattered several times
    # (and off the red ground), so the multiple-scatter column is fitted to
    # the Pathfinder sky instead: blue/red ≈ 0.4 from 90° out, green/red ≈ 0.6
    # (Tomasko 1999 table 9 divided by the solar spectrum; Thomas et al.
    # 1999, JGR 104, 8795). The march then follows table 9's rise toward the
    # Sun: blue/red 0.56 at 20° as measured, 0.66 at 12° against 0.75.
    "mars_dust": Aerosol(
        phase="mars_dust",
        scale_height_km=11.0,
        scatter_per_km=(0.0133, 0.0115, 0.0103),
        absorption_per_km=(3.4e-4, 2.1e-3, 3.4e-3),
        multi_scatter_per_km=(0.0133, 0.0065, 0.0025),
    ),
    # Venus upper haze above the ~70 km low-latitude cloud tops the texture
    # shows — the deck is latitude-dependent, so structure.py ships VIRA's
    # 65 km global reference rather than this one:
    # τ(0.63 µm) 0.2-1.0, H = 4.4±1.0 km low latitudes (Titov et al. 2018,
    # SSR 214, 126), grey (1 µm droplets). The top of that range, τ ≈ 1 →
    # β_sca ≈ 0.22/km: the overlay sits on the shell's datum, so this haze
    # alone is the veil the disc reads through, and τ ≈ 1 keeps the cream
    # look. Absorption: the unknown UV absorber (0.32-0.5 µm band, upper
    # cloud; Titov 2018) tails into the blue channel — magnitude tunable,
    # composition literally unknown to science. Phase: Hansen & Hovenier
    # 1974 mode-2 H₂SO₄: r_eff 1.05±0.10 µm, v_eff 0.07, n = 1.44 at 550 nm
    # (Palmer & Williams 1975: 75 wt% acid).
    "h2so4_cloud": Aerosol(
        phase="h2so4_cloud",
        scale_height_km=4.4,
        scatter_per_km=(0.222, 0.222, 0.222),
        absorption_per_km=(4e-3, 7e-3, 2.8e-2),
    ),
    # Titan tholin haze: the DISR column, τ ≈ 5.0/7.0/10 at 680/550/440 nm
    # at the surface (Doose et al. 2016 fig. 4, read off the 400-1000 nm
    # curves; Tomasko et al. 2008 fig. 50 runs ~15% higher), over the
    # H = 60 km normalisation of profiles.py's shape → β_ext(550) ≈
    # 0.117/km, 0.047/km below 55 km. Albedo: the tholin's ω(680) ≈ 0.95
    # (Khare et al. 1984, k = 0.0024 at the red edge) is kept; green and
    # blue carry roughly the cube of their single-scattering values,
    # ω(550) ≈ 0.85 and ω(440) ≈ 0.55 (k = 0.11 at the blue edge) — the
    # disc is light scattered several times through a τ ≈ 7 column and the
    # march scatters it once, so the single-scattering albedo renders Titan
    # cream. Calibrated on Cassini ISS natural colour: blue/red ≈ 0.2,
    # green/red ≈ 0.55 in linear light. deep_column.py holds the
    # single-scattering values.
    "titan_tholin": Aerosol(
        phase="titan_tholin",
        scale_height_km=60.0,
        scatter_per_km=(7.9e-2, 6.8e-2, 3.5e-2),
        absorption_per_km=(4.3e-3, 4.9e-2, 1.32e-1),
    ),
    # Jupiter + Saturn stratospheric/NH₃ haze above the 1-bar deck: compact
    # sub-µm particles (r = 0.2-0.5 µm, Zhang et al. 2013 low latitudes;
    # NH₃-ice n ≈ 1.42). Thin veil — columns are tunable small numbers, the
    # deck itself is baked into the texture.
    "nh3_haze": Aerosol(
        phase="nh3_haze",
        scale_height_km=25.0,
        scatter_per_km=(1e-3, 1e-3, 1e-3),
        absorption_per_km=(1e-4, 1e-4, 1e-4),
    ),
    # Saturn variant: same particles, deeper column (H tracks its taller gas
    # scale height).
    "nh3_haze_saturn": Aerosol(
        phase="nh3_haze",
        scale_height_km=50.0,
        scatter_per_km=(1e-3, 1e-3, 1e-3),
        absorption_per_km=(1e-4, 1e-4, 1e-4),
    ),
    # Uranus/Neptune "Aerosol-3" (Irwin et al. 2022, JGR 127, e2022JE007189):
    # extended r ≈ 0.05 µm photochemical haze from ~1.6 bar up through the
    # stratosphere, ~λ⁻⁴ scattering — the visually dominant Aerosol-2 deck
    # (1.4-2.1 bar) is baked into the textures. λ⁻⁴ slope applied around a
    # tunable thin-veil magnitude.
    "ice_giant_haze": Aerosol(
        phase="ice_giant_haze",
        scale_height_km=28.0,
        scatter_per_km=(2.1e-4, 5e-4, 1.22e-3),
        absorption_per_km=(5e-5, 5e-5, 5e-5),
    ),
    # Neptune variant of the same haze, H tracking its gas scale height.
    "ice_giant_haze_neptune": Aerosol(
        phase="ice_giant_haze",
        scale_height_km=21.0,
        scatter_per_km=(2.1e-4, 5e-4, 1.22e-3),
        absorption_per_km=(5e-5, 5e-5, 5e-5),
    ),
    # Pluto: tholin aggregates (monomers ~0.01 µm, aggregate r ≳ 0.1-0.2 µm,
    # Gladstone et al. 2016 / Cheng et al. 2017), brightness scale height
    # ~50 km, measured vertical scattering τ ≈ 0.013-0.018 → β_sca(550) ≈
    # 3.6e-4/km at the top of the range. Blue: blue/red I/F > 2 → ~λ⁻³
    # slope. n = 1.69, k = 0.018 at 607.6 nm (Khare et al. 1984 tholins).
    # Faint column; visibility leans on the forward phase lobe + physical
    # backlit sun.
    "pluto_tholin": Aerosol(
        phase="pluto_tholin",
        scale_height_km=50.0,
        scatter_per_km=(1.9e-4, 3.6e-4, 7.0e-4),
        absorption_per_km=(5e-5, 5e-5, 5e-5),
    ),
    # Triton: hydrocarbon-ice haze, cross-section-averaged r = 0.173±0.012 µm,
    # H = 11.0±0.6 km, scattering τ ≈ 0.001-0.01 (~0.003 typical) — Rages &
    # Pollack 1992 (Icarus 99, 289) → β_sca(550) ≈ 2.7e-4/km, ~λ⁻³ slope.
    # Refractive index not pinned by the source; 1.50 assumed (ice/tholin mix).
    "triton_haze": Aerosol(
        phase="triton_haze",
        scale_height_km=11.0,
        scatter_per_km=(1.4e-4, 2.7e-4, 5.3e-4),
        absorption_per_km=(2e-5, 2e-5, 2e-5),
    ),
}
