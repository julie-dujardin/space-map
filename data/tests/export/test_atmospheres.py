"""Checks for the atmosphere derivation chain against published references.

Three layers: per-gas Rayleigh cross sections vs laboratory measurements,
mixture/scale-height derivations vs published atmosphere numbers, and the
assembled export payload's structural invariants.
"""

import itertools
import math

import pytest

from space_map_data.constants.atmosphere.aerosols import AEROSOLS
from space_map_data.constants.atmosphere.bodies import ATMOSPHERE_BODIES
from space_map_data.constants.atmosphere.deep_column import DEEP_COLUMNS
from space_map_data.constants.atmosphere.photometry import (
    SUN_LIMB_DARKENING_ALPHA_RGB,
    sun_limb_darkening_alpha,
)
from space_map_data.export.atmospheres import build_atmospheres
from space_map_data.export.atmospheres.conditions import render_conditions
from space_map_data.export.atmospheres.deep_column import DEEP_N, eddington_layer
from space_map_data.export.atmospheres.profiles import (
    PROFILE_N,
    conrath_dust_scale_height_km,
)
from space_map_data.export.atmospheres.rayleigh import (
    mean_molar_mass_g_mol,
    mixture_refractivity,
    rayleigh_beta_per_m,
    rayleigh_cross_section,
    scale_height_km,
)


@pytest.fixture(scope="module")
def payload():
    # Once: the Mie phase LUTs take seconds.
    return build_atmospheres()


class TestGasCrossSections:
    """Derived per-gas cross sections vs laboratory measurements (Sneep & Ubachs
    2005, He et al. 2021, Dalgarno & Williams 1962 for H2). Tolerances reflect
    each measurement's error bar."""

    MEASURED_CM2 = (
        ("N2", 532.2e-9, 5.10e-27, 0.05),  # ±0.24e-27 → ~5%
        ("CO2", 532.2e-9, 13.3e-27, 0.02),
        ("CO2", 660.0e-9, 5.52e-27, 0.02),
        ("CH4", 532.2e-9, 11.3e-27, 0.02),
        ("CH4", 660.0e-9, 4.68e-27, 0.02),
        ("O2", 532.2e-9, 4.55e-27, 0.03),
        ("O2", 660.0e-9, 1.95e-27, 0.03),
        ("Ar", 532.2e-9, 4.45e-27, 0.03),  # ±0.30e-27
    )

    @pytest.mark.parametrize("gas,wl,measured,tol", MEASURED_CM2)
    def test_measured_cross_sections(self, gas, wl, measured, tol):
        calc_cm2 = rayleigh_cross_section(gas, wl) * 1e4
        assert calc_cm2 == pytest.approx(measured, rel=tol)

    @pytest.mark.parametrize("wl_nm", [440, 550, 680])
    def test_h2_vs_dalgarno_williams(self, wl_nm):
        angstrom = wl_nm * 10.0
        dw_cm2 = 8.14e-13 / angstrom**4 + 1.28e-6 / angstrom**6 + 1.61 / angstrom**8
        calc_cm2 = rayleigh_cross_section("H2", wl_nm * 1e-9) * 1e4
        # Covers the Peck & Huang vs. ab initio offset and H2's unmodelled King term.
        assert calc_cm2 == pytest.approx(dw_cm2, rel=0.05)


# Earth air at 15 °C / 101.325 kPa, N fixed by those conditions.
_AIR = {"N2": 0.78084, "O2": 0.20946, "Ar": 0.00934, "CO2": 0.0004}
_AIR_P = 101325.0
_AIR_T = 288.15


class TestMixtures:
    """Mixture-level derivations vs published air values."""

    # Bodhaine et al. 1999 (J. Atmos. Ocean. Tech. 16, 1854) table 3: dry-air
    # cross sections at 360 ppm CO2, cm²/molecule.
    BODHAINE_CM2 = (
        (450e-9, 1.0274e-26),
        (500e-9, 6.6614e-27),
        (550e-9, 4.5105e-27),
        (650e-9, 2.2856e-27),
    )

    @pytest.mark.parametrize("wl,sigma_cm2", BODHAINE_CM2)
    def test_air_beta_vs_bodhaine(self, wl, sigma_cm2):
        beta = rayleigh_beta_per_m(_AIR, _AIR_P, _AIR_T, wl)
        n_ref = _AIR_P / (1.380649e-23 * _AIR_T)
        assert beta == pytest.approx(n_ref * sigma_cm2 * 1e-4, rel=0.01)

    def test_air_beta_vs_bruneton_folklore(self):
        # Bruneton's widely-copied betas use rounded n and no depolarisation,
        # so they sit ~15-18% above ours; pin the offset to catch regressions.
        for wl, bruneton in (
            (680e-9, 5.802e-6),
            (550e-9, 13.558e-6),
            (440e-9, 33.1e-6),
        ):
            beta = rayleigh_beta_per_m(_AIR, _AIR_P, _AIR_T, wl)
            assert 1.10 < bruneton / beta < 1.25

    def test_air_molar_mass(self):
        # Bodhaine et al. 1999 eq. 17 at 360 ppm CO2: 28.9649 g/mol.
        assert mean_molar_mass_g_mol(_AIR) == pytest.approx(28.9649, rel=1e-3)

    def test_earth_scale_height(self):
        # kT/(mg) at 288.15 K ≈ 8.4 km — the value Earth renderers use.
        h = scale_height_km(mean_molar_mass_g_mol(_AIR), _AIR_T, 9.80665)
        assert h == pytest.approx(8.4, abs=0.1)

    def test_air_refractivity(self):
        # Standard air, 550 nm: n − 1 ≈ 2.78e-4 (Edlén/Ciddor family).
        assert mixture_refractivity(_AIR, _AIR_P, _AIR_T, 550e-9) == pytest.approx(
            2.78e-4, rel=0.01
        )


class TestBodies:
    """Per-body derivations vs published scale heights / mean molar masses."""

    # NSSDCA fact-sheet check values, re-evaluated at each sheet's own T/g
    # (only composition comes from our constants). Jupiter's tolerance is
    # wider: NSSDCA's He row is Voyager-era, ours adopts Galileo's 13.59%.
    NSSDCA = (
        # (body, T_k, g_eff, published_H_km, published_M_g_mol, rel_tol)
        ("naif-499", 214.0, 3.73, 11.0, 43.49, 0.03),  # Mars datum
        ("naif-299", 737.0, 8.87, 15.9, 43.45, 0.03),  # Venus surface
        ("naif-799", 76.0, 8.69, 27.7, 2.64, 0.03),  # Uranus 1 bar
        ("naif-599", 165.0, 23.12, 27.0, 2.22, 0.07),  # Jupiter 1 bar
    )

    @pytest.mark.parametrize("object_id,t_k,g,h_km,m_pub,tol", NSSDCA)
    def test_scale_heights_at_published_conditions(
        self, object_id, t_k, g, h_km, m_pub, tol
    ):
        level = render_conditions(object_id, ATMOSPHERE_BODIES[object_id])
        molar = mean_molar_mass_g_mol(level.composition)
        assert molar == pytest.approx(m_pub, rel=tol)
        assert scale_height_km(molar, t_k, g) == pytest.approx(h_km, rel=tol)

    def test_titan_scale_height_at_huygens_conditions(self):
        # No NSSDCA block for Titan; check against HASI/GCMS (Fulchignoni et al. 2005).
        level = render_conditions("naif-606", ATMOSPHERE_BODIES["naif-606"])
        molar = mean_molar_mass_g_mol(level.composition)
        assert molar == pytest.approx(27.3, rel=0.01)
        assert scale_height_km(molar, 93.65, 1.35) == pytest.approx(21.1, rel=0.02)

    def test_earth_ozone_band_vs_bruneton(self, payload):
        # Bruneton's values are CIE-band-averaged; ours are point samples, so
        # they agree only to ~±15% (worst in blue, where Chappuis is steep).
        entry = payload["bodies"]["naif-399"]
        for ours, bruneton in zip(
            entry["absorption_per_km"], (0.650e-3, 1.881e-3, 0.085e-3)
        ):
            assert ours == pytest.approx(bruneton, rel=0.20)


class TestPayload:
    """Structural invariants of the assembled atmospheres.json payload."""

    def test_expected_bodies(self, payload):
        assert set(payload["bodies"]) == {
            "naif-299",
            "naif-399",
            "naif-499",
            "naif-599",
            "naif-606",
            "naif-699",
            "naif-799",
            "naif-801",
            "naif-899",
            "naif-999",
        }

    def test_every_body_has_a_phase_lut(self, payload):
        n = payload["phase_n"]
        for object_id, entry in payload["bodies"].items():
            lut = payload["phases"].get(entry["phase"])
            assert lut is not None, object_id
            assert len(lut) == 3 * n

    def test_phase_luts_normalised(self, payload):
        # Each channel integrates to ~1 over the sphere on the warped grid.
        n = payload["phase_n"]
        thetas = [math.pi * (i / (n - 1)) ** 2 for i in range(n)]
        for key, lut in payload["phases"].items():
            for channel in range(3):
                block = lut[channel * n : (channel + 1) * n]
                integral = 0.0
                for i in range(n - 1):
                    mid = 0.5 * (
                        block[i] * math.sin(thetas[i])
                        + block[i + 1] * math.sin(thetas[i + 1])
                    )
                    integral += 2.0 * math.pi * mid * (thetas[i + 1] - thetas[i])
                assert integral == pytest.approx(1.0, rel=0.02), (key, channel)

    def test_positive_finite_coefficients(self, payload):
        for object_id, entry in payload["bodies"].items():
            for field in (
                "rayleigh_scatter_per_km",
                "mie_scatter_per_km",
                "mie_absorption_per_km",
                "absorption_per_km",
            ):
                for v in entry[field]:
                    assert v >= 0.0 and math.isfinite(v), (object_id, field)
            # Each bounce costs albedo, so the multiple-scatter column can only
            # sit at or below the single-scatter one.
            if (multi := entry.get("mie_multi_scatter_per_km")) is not None:
                for m, s in zip(multi, entry["mie_scatter_per_km"], strict=True):
                    assert 0.0 <= m <= s, object_id
            assert entry["rayleigh_scale_height_km"] > 0
            assert entry["mie_scale_height_km"] > 0
            assert entry["top_altitude_km"] > 0

    def test_refractivity_positive_and_dispersive(self, payload):
        # Blue must refract more than red (normal dispersion) for every body.
        for object_id, entry in payload["bodies"].items():
            r, g, b = entry["refractivity"]
            assert 0 < r < g < b < 1e-2, object_id

    def test_ground_albedos(self, payload):
        with_albedo = {
            object_id
            for object_id, entry in payload["bodies"].items()
            if "ground_albedo" in entry
        }
        assert with_albedo == {
            "naif-299",
            "naif-399",
            "naif-499",
            "naif-801",
            "naif-999",
        }
        # Earth couples the clear-sky surface albedo, not the TOA bond value.
        assert payload["bodies"]["naif-399"]["ground_albedo"] == pytest.approx(0.15)
        for object_id in with_albedo:
            assert 0 < payload["bodies"][object_id]["ground_albedo"] <= 1

    def test_sun_limb_darkening(self, payload):
        alphas = payload["sun"]["limb_darkening_alpha"]
        assert tuple(alphas) == SUN_LIMB_DARKENING_ALPHA_RGB
        # Table anchors vs the α(λ) law they were reduced from.
        for alpha, wl in zip(alphas, (680e-9, 550e-9, 440e-9)):
            assert alpha == pytest.approx(sun_limb_darkening_alpha(wl), abs=0.03)

    def test_mie_profiles(self, payload):
        assert payload["profile_n"] == PROFILE_N
        layered = {
            object_id
            for object_id, entry in payload["bodies"].items()
            if "mie_profile" in entry
        }
        assert layered == {"naif-299", "naif-606"}
        for object_id in layered:
            entry = payload["bodies"][object_id]
            profile = entry["mie_profile"]
            assert len(profile) == PROFILE_N
            assert profile[0] > 0
            assert profile[-1] == 0.0
            assert all(0 <= v <= 2.0 for v in profile), object_id
            # LUT integral must equal the exponential's β·H column, so opacity matches.
            dh = entry["top_altitude_km"] / (PROFILE_N - 1)
            column = sum(profile) * dh - 0.5 * dh * profile[0]
            assert column == pytest.approx(entry["mie_scale_height_km"], rel=0.02)

    def test_titan_profile_holds_detached_layer(self, payload):
        # Shell top must reach the ~500 km Cassini-era layer as a local maximum.
        entry = payload["bodies"]["naif-606"]
        top = entry["top_altitude_km"]
        assert top >= 550
        profile = entry["mie_profile"]
        km_per_texel = top / (PROFILE_N - 1)
        peak_i = round(500 / km_per_texel)
        window = profile[peak_i - 5 : peak_i + 6]
        assert max(window) > profile[peak_i - 12]
        assert max(window) > profile[min(peak_i + 12, PROFILE_N - 1)]

    def test_mars_seasonal_table(self, payload):
        seasonal = payload["bodies"]["naif-499"]["seasonal"]
        n = len(seasonal["ls_deg"])
        assert seasonal["ls_deg"][0] == 0.0
        for key in ("dust_tau_factor", "dust_scale_height_km", "pressure_factor"):
            assert len(seasonal[key]) == n
        # Clear season is the shipped baseline; dusty stays non-storm (τ ≤ ~0.45).
        assert min(seasonal["dust_tau_factor"]) == pytest.approx(1.0)
        assert max(seasonal["dust_tau_factor"]) <= 3.0
        # Pressure factors are normalised to the annual mean (the datum).
        mean = sum(seasonal["pressure_factor"]) / n
        assert mean == pytest.approx(1.0, abs=0.005)
        # CO₂ condensation swing ~25% peak-to-trough.
        swing = max(seasonal["pressure_factor"]) - min(seasonal["pressure_factor"])
        assert 0.15 < swing < 0.35
        # Storm-free dust mixes at most to the well-mixed gas column.
        gas_h = payload["bodies"]["naif-499"]["mie_scale_height_km"]
        assert max(seasonal["dust_scale_height_km"]) <= gas_h + 1e-6
        assert min(seasonal["dust_scale_height_km"]) > 0.4 * gas_h

    def test_conrath_scale_height_limits(self):
        # ν → 0 is well-mixed dust: the fitted exponential tends to the gas
        # scale height; ν = 0.3 confines it to roughly half.
        assert conrath_dust_scale_height_km(1e-6, 11.1) == pytest.approx(11.1, rel=0.02)
        assert conrath_dust_scale_height_km(0.3, 11.1) < 0.6 * 11.1

    def test_aerosol_keys_resolve(self):
        from space_map_data.constants.atmosphere.aerosols import PHASE_MODELS

        for object_id, body in ATMOSPHERE_BODIES.items():
            assert body.aerosol in AEROSOLS, object_id
            assert AEROSOLS[body.aerosol].phase in PHASE_MODELS, object_id


class TestDeepColumn:
    """Two-stream layer algebra and the Venus deep-column profile against the
    descent-probe picture (Limaye et al. 2018 §5.2: ~2.5% of the incident
    sunlight absorbed at the ground, blue stripped in the upper cloud)."""

    @pytest.mark.parametrize("tau", [0.1, 1.0, 10.0, 100.0])
    def test_conservative_layer_matches_closed_form(self, tau):
        r, t = eddington_layer(tau, 1.0, 0.0)
        assert r + t == pytest.approx(1.0)
        assert t == pytest.approx(1.0 / (1.0 + 0.75 * tau))

    def test_absorbing_layer_loses_energy_and_darkens_with_depth(self):
        r1, t1 = eddington_layer(5.0, 0.99, 0.7)
        r2, t2 = eddington_layer(20.0, 0.99, 0.7)
        assert r1 + t1 < 1.0
        assert t2 < t1
        assert 0.0 < r1 < r2 < 1.0

    def test_venus_block_shape(self, payload):
        entry = payload["bodies"]["naif-299"]
        assert entry["reference_altitude_km"] == 65.0
        deep = entry["deep_column"]
        n = payload["deep_n"]
        assert n == DEEP_N
        for key in ("flux_down", "flux_up_ratio", "extinction_per_km"):
            assert len(deep[key]) == 3 * n
            assert all(v >= 0.0 for v in deep[key])
        assert deep["top_km"] == 65.0
        assert {k for k, b in payload["bodies"].items() if "deep_column" in b} == {
            "naif-299",
            "naif-606",
        }

    def test_titan_column_sits_under_a_surface_shell(self, payload):
        entry = payload["bodies"]["naif-606"]
        assert "reference_altitude_km" not in entry
        deep = entry["deep_column"]
        assert deep["top_km"] == 120.0
        red, green, blue = deep["surface_flux_fraction"]
        # Huygens: an orange overcast, the blue mostly gone (Tomasko et al.
        # 2005) — the DISR surface colour has green near half of red and
        # blue near a tenth.
        assert red > green > blue
        assert 0.1 < red < 0.6
        assert 0.3 < green / red < 0.7
        assert blue / red < 0.2
        n = payload["deep_n"]
        for c in range(3):
            down = deep["flux_down"][c * n : (c + 1) * n]
            assert all(b >= a for a, b in itertools.pairwise(down))

    def test_venus_surface_light_is_orange_and_a_few_percent(self, payload):
        deep = payload["bodies"]["naif-299"]["deep_column"]
        red, green, blue = deep["surface_flux_fraction"]
        assert 0.04 < red < 0.15
        assert 0.02 < green < 0.07
        assert blue < 0.01
        assert red > green > blue

    def test_venus_top_reflectance_dips_in_the_blue(self, payload):
        # Spherical albedo: bright and flat through the visible, broad
        # depression toward the blue (Limaye et al. 2018 fig. 29).
        red, green, blue = payload["bodies"]["naif-299"]["deep_column"][
            "top_reflectance"
        ]
        assert 0.8 < red < 0.95
        assert 0.6 < blue / green < 0.9

    def test_venus_profile_runs_surface_to_deck(self, payload):
        deep = payload["bodies"]["naif-299"]["deep_column"]
        n = payload["deep_n"]
        surface = [deep["flux_down"][c * n] for c in range(3)]
        # Unit luminance at the surface, colour kept: orange.
        luminance = 0.2126 * surface[0] + 0.7152 * surface[1] + 0.0722 * surface[2]
        assert luminance == pytest.approx(1.0, rel=2e-3)
        assert surface[0] > surface[1] > surface[2]
        ground = DEEP_COLUMNS["naif-299"].ground_albedo
        for c in range(3):
            down = deep["flux_down"][c * n : (c + 1) * n]
            assert all(b >= a for a, b in itertools.pairwise(down))
            assert deep["flux_up_ratio"][c * n] == pytest.approx(ground[c], abs=1e-3)
        # Near-surface extinction: a few km of visibility, bluer is murkier.
        ext = [deep["extinction_per_km"][c * n] for c in range(3)]
        assert ext[0] < ext[1] < ext[2]
        assert 0.2 < ext[0] < 1.0
