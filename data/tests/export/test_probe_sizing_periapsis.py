"""Tests for the periapsis gate on probe sub-chunk fits."""

import math

import numpy as np
import pytest
import spiceypy

from space_map_data.export.position.probes import sizing
from space_map_data.probes.zones import ZONES_BY_KEY

MU_MARS = 42_828.37
R_MARS = 3_396.19
DAY_S = 86_400.0
T0 = 8.0e8


class LowPassOrbit:
    """Eccentric Mars orbit whose conic dips under the surface, lifted near
    each periapsis by a smooth radial bump, as drag or a source quirk can.

    A Kepler record fits the conic and misses only the bump, so it meets the
    500 km short-orbit threshold while it cuts through the planet.
    """

    def __init__(
        self,
        *,
        rp_alt_km: float = -190.0,
        ra_alt_km: float = 3_000.0,
        bump_km: float = 250.0,
        bump_s: float = 1_200.0,
        inc: float = 1.2,
        argp: float = 2.0,
        m0: float = 0.3,
    ) -> None:
        rp, ra = R_MARS + rp_alt_km, R_MARS + ra_alt_km
        self.a = 0.5 * (rp + ra)
        self.e = (ra - rp) / (ra + rp)
        self.n = math.sqrt(MU_MARS / self.a**3)
        self.bump_km = bump_km
        self.bump_s = bump_s
        self.inc = inc
        self.argp = argp
        self.m0 = m0

    def kepler_fit(self, t0: float, t1: float) -> sizing.SubChunkFit:
        """This orbit's conic, without the bump, as a shipped Kepler record."""
        elts = {
            "a_km": self.a,
            "e": self.e,
            "i_rad": self.inc,
            "om0": 1.1,
            "w0": self.argp,
            "m0": self.m0,
            "mu": MU_MARS,
            "t_mid": T0,
            "om_dot": 0.0,
            "w_dot": 0.0,
            "n_mean_rad_s": 0.0,
            "mode": "pure",
        }
        return sizing.SubChunkFit(
            sizing.METHOD_KEPLER_PURE, t0, t1, 28, 100.0, "pure", kepler_elts=elts
        )

    @property
    def period_s(self) -> float:
        return 2 * math.pi / self.n

    def state(self, et: float) -> np.ndarray:
        m = self.m0 + self.n * (et - T0)
        elts = [self.a * (1 - self.e), self.e, self.inc, 1.1, self.argp, m, et, MU_MARS]
        st = np.array(spiceypy.conics(elts, et))
        from_peri_s = ((m + math.pi) % (2 * math.pi) - math.pi) / self.n
        lift = self.bump_km * math.exp(-((from_peri_s / self.bump_s) ** 2))
        st[:3] += lift * st[:3] / np.linalg.norm(st[:3])
        return st

    def apoapsis_after(self, et: float) -> float:
        """First apoapsis epoch after `et`."""
        m = (self.m0 + self.n * (et - T0)) % (2 * math.pi)
        return et + ((math.pi - m) % (2 * math.pi)) / self.n


@pytest.fixture
def synthetic_spice(monkeypatch: pytest.MonkeyPatch):
    """Route the sizing's SPICE reads to a synthetic orbit around Mars and
    count them."""
    calls: list[float] = []

    def install(orbit, radii=(R_MARS, R_MARS, R_MARS)) -> list[float]:
        def spkezr(_n, et, _f, _c):
            calls.append(et)
            return orbit.state(et), 0.0

        monkeypatch.setattr(sizing, "_safe_spkezr", spkezr)
        monkeypatch.setattr(
            sizing.spiceypy,
            "bodvrd",
            lambda _b, item, _n: (
                (1, np.array([MU_MARS])) if item == "GM" else (3, np.array(radii))
            ),
        )
        # Body-fixed axes along ECLIPJ2000, so the pole is +z.
        monkeypatch.setattr(sizing.spiceypy, "cidfrm", lambda _b: (0, "IAU_MARS", True))
        monkeypatch.setattr(sizing.spiceypy, "pxform", lambda _a, _b, _et: np.eye(3))
        monkeypatch.setattr(sizing, "_fit_center_radius_cache", {})
        monkeypatch.setattr(sizing, "_gate_surface_cache", {})
        return calls

    return install


def _sub_chunk(orbit: LowPassOrbit, days: float = 0.5) -> tuple[float, float]:
    """A sub-chunk centred on an apoapsis, so the Kepler snapshot misses the bumps."""
    mid = orbit.apoapsis_after(T0 + 5 * orbit.period_s)
    return mid - 0.5 * days * DAY_S, mid + 0.5 * days * DAY_S


def _lowest_alt_km(fit: sizing.SubChunkFit, ets: np.ndarray) -> float:
    return float(np.linalg.norm(sizing._fit_positions(fit, ets), axis=1).min()) - R_MARS


def _true_alt_km(orbit: LowPassOrbit, ets: np.ndarray) -> float:
    return min(float(np.linalg.norm(orbit.state(et)[:3])) for et in ets) - R_MARS


def _fit_gated(orbit: LowPassOrbit, t0: float, t1: float):
    """The fit before and after the gate, in the mars zone."""
    zone = ZONES_BY_KEY["mars"]
    ungated, threshold_km, _ = sizing._fit_sub_chunk_to_threshold(
        -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
    )
    fit = sizing._fit_sub_chunk(
        -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
    )
    return ungated, fit, threshold_km


class TestPeriapsisGate:
    """A fit that cuts a low pass under the surface moves to finer Chebyshev."""

    def test_kepler_under_the_surface_escalates(
        self, synthetic_spice, caplog: pytest.LogCaptureFixture
    ) -> None:
        orbit = LowPassOrbit()
        synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit)
        ungated, threshold_km, _ = sizing._fit_sub_chunk_to_threshold(
            -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
        )
        ets = np.linspace(t0, t1, 4001)
        assert ungated.method in (sizing.METHOD_KEPLER_PURE, sizing.METHOD_KEPLER_DRIFT)
        assert ungated.max_err_km <= threshold_km
        assert _lowest_alt_km(ungated, ets) < 0 < _true_alt_km(orbit, ets)

        with caplog.at_level("INFO", logger=sizing.__name__):
            fit = sizing._fit_sub_chunk(
                -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
            )
        assert fit.method == sizing.METHOD_CHEBYSHEV
        assert "peri-gate" in fit.detail
        assert "failed" not in fit.detail
        assert fit.max_err_km <= threshold_km
        assert _lowest_alt_km(fit, ets) >= 0.5 * _true_alt_km(orbit, ets)
        assert "periapsis" in caplog.text

    @pytest.mark.parametrize(("center", "n_coarse"), [(499, 33), (10, 0)])
    def test_far_from_any_body_adds_no_work(
        self, synthetic_spice, center: int, n_coarse: int
    ) -> None:
        # 20,000 km circular: far above the band around Mars.
        orbit = LowPassOrbit(rp_alt_km=16_600.0, ra_alt_km=16_610.0, bump_km=0.0)
        calls = synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit, days=1.0)
        fit, threshold_km, period_s = sizing._fit_sub_chunk_to_threshold(
            -1, zone, center, MU_MARS, t0, t1, zone.accuracy_threshold_km
        )
        calls.clear()
        gated = sizing._periapsis_gate(
            -1, zone, center, MU_MARS, fit, threshold_km, period_s
        )
        assert gated is fit
        assert len(calls) == n_coarse

    def test_fails_at_the_finest_length_ships_the_best_and_logs(
        self,
        synthetic_spice,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Every Chebyshev fit sits 1.2 % low, as across a source step, so none
        # reaches half the true altitude; each still meets the threshold.
        orbit = LowPassOrbit()
        synthetic_spice(orbit)
        fit_chebyshev = sizing._fit_chebyshev_subchunk
        tried: list[float] = []

        def biased(*args, **kwargs):
            tried.append(args[4])
            result = fit_chebyshev(*args, **kwargs)
            assert result is not None
            coeffs, err = result
            return 0.988 * coeffs, err

        monkeypatch.setattr(sizing, "_fit_chebyshev_subchunk", biased)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit)
        with caplog.at_level("WARNING", logger=sizing.__name__):
            fit = sizing._fit_sub_chunk(
                -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
            )
        assert tried[-1] == sizing.INTLEN_SWEEP_DAYS[-1] * DAY_S
        assert fit.method == sizing.METHOD_CHEBYSHEV
        assert "peri-gate failed" in fit.detail
        assert "source step or spike" in caplog.text
        ets = np.linspace(t0, t1, 4001)
        assert 0 < _lowest_alt_km(fit, ets) < 0.5 * _true_alt_km(orbit, ets)

    @pytest.mark.parametrize(
        ("rp_alt_km", "bump_km"), [(-200.0, 800.0), (-150.0, 700.0)]
    )
    def test_under_the_surface_below_a_high_pass_escalates(
        self, synthetic_spice, rp_alt_km: float, bump_km: float
    ) -> None:
        # Truth 550-600 km up, above the low-pass band; the forced Kepler
        # record carries ~650 km error and cuts under the surface.
        orbit = LowPassOrbit(rp_alt_km=rp_alt_km, bump_km=bump_km)
        synthetic_spice(orbit)
        t0, t1 = _sub_chunk(orbit)
        ets = np.linspace(t0, t1, 4001)
        ungated, fit, _ = _fit_gated(orbit, t0, t1)
        assert _true_alt_km(orbit, ets) > sizing._PERI_LOW_PASS_KM
        assert _lowest_alt_km(ungated, ets) < 0
        assert "peri-gate" in fit.detail
        assert "failed" not in fit.detail
        assert _lowest_alt_km(fit, ets) >= 0

    def test_polar_pass_under_the_largest_radius_is_checked(
        self, synthetic_spice
    ) -> None:
        # Periapsis over the pole, 15 km above the polar radius and 5 km under
        # the equatorial one: a pass, not a source fault.
        r_polar = 3_376.2
        orbit = LowPassOrbit(
            rp_alt_km=r_polar - 150.0 - R_MARS,
            bump_km=165.0,
            inc=math.pi / 2,
            argp=math.pi / 2,
        )
        synthetic_spice(orbit, radii=(R_MARS, R_MARS, r_polar))
        t0, t1 = _sub_chunk(orbit)
        ets = np.linspace(t0, t1, 4001)
        assert -10.0 < _true_alt_km(orbit, ets) < 0.0
        ungated, fit, _ = _fit_gated(orbit, t0, t1)
        assert ungated.method in (sizing.METHOD_KEPLER_PURE, sizing.METHOD_KEPLER_DRIFT)
        assert "peri-gate" in fit.detail
        assert "failed" not in fit.detail
        surface = sizing._gate_surface(499)
        assert surface is not None
        alt = surface.altitudes_km(
            sizing._fit_positions(fit, ets), surface.rotations(ets)
        )
        assert float(alt.min()) >= 0.0

    def test_ellipsoid_altitude_follows_latitude(self, synthetic_spice) -> None:
        synthetic_spice(LowPassOrbit(), radii=(R_MARS, R_MARS, 3_376.2))
        surface = sizing._gate_surface(499)
        assert surface is not None
        pos = np.array([[R_MARS + 100.0, 0.0, 0.0], [0.0, 0.0, 3_376.2 + 100.0]])
        alt = surface.altitudes_km(pos, surface.rotations(np.zeros(2)))
        assert alt == pytest.approx([100.0, 100.0])

    def test_fit_dipping_away_from_every_truth_pass_fires(
        self, synthetic_spice
    ) -> None:
        # The truth's periapsis is 60 km up and the fit follows it there; the
        # fit's own periapsis, half an orbit later, is under the surface at
        # the truth's 3,000 km apoapsis.
        orbit = LowPassOrbit()
        synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit)
        shifted = LowPassOrbit(m0=0.3 + math.pi).kepler_fit(t0, t1)
        check = sizing._periapsis_check(-1, zone, 499, MU_MARS, shifted)
        assert check is not None
        own = check.windows[len(check.scan.truth_windows) :]
        assert own
        for w in own:
            mid = 0.5 * (w.ets[0] + w.ets[-1])
            assert all(
                abs(mid - c) > sizing._PERI_HALF_WINDOW_S
                for c in check.scan.truth_centres
            )
            assert w.alt_true_km > 2_000.0
        on_truth_only = sizing._periapsis_shortfall_km(
            shifted, check.scan.truth_windows, check.surface
        )
        assert on_truth_only <= 0.0 < check.shortfall_km

    def test_chebyshev_input_escalates_past_its_own_segment_count(
        self, synthetic_spice, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        orbit = LowPassOrbit()
        synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit)
        coarse = sizing._fit_chebyshev_only(
            -1, 499, t0, t1, 1.0e9, sizing._chebyshev_bytes_per_segment(False), 0.0
        )
        assert coarse.chebyshev_coeffs is not None
        n_input = coarse.chebyshev_coeffs.shape[0]
        assert n_input == 1
        fit_chebyshev = sizing._fit_chebyshev_subchunk
        tried: list[int] = []

        def counting(*args, **kwargs):
            tried.append(sizing._chebyshev_sub_interval_count(args[4], t1 - t0))
            return fit_chebyshev(*args, **kwargs)

        monkeypatch.setattr(sizing, "_fit_chebyshev_subchunk", counting)
        fit = sizing._periapsis_gate(-1, zone, 499, MU_MARS, coarse, 500.0, None)
        assert "peri-gate" in fit.detail
        assert "failed" not in fit.detail
        assert tried and min(tried) > n_input
        assert tried == sorted(set(tried))
        assert tried[0] == 2  # the 0.3 d length, the next one finer than the input

    def test_spice_miss_on_a_finer_length_tries_the_next(
        self,
        synthetic_spice,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        orbit = LowPassOrbit()
        synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        t0, t1 = _sub_chunk(orbit)
        ungated, threshold_km, period_s = sizing._fit_sub_chunk_to_threshold(
            -1, zone, 499, MU_MARS, t0, t1, zone.accuracy_threshold_km
        )
        passing = sizing._periapsis_gate(
            -1, zone, 499, MU_MARS, ungated, threshold_km, period_s
        )
        fit_chebyshev = sizing._fit_chebyshev_subchunk
        missing = {passing.chebyshev_intlen_s}

        def gappy(*args, **kwargs):
            if args[4] in missing:
                return None
            return fit_chebyshev(*args, **kwargs)

        monkeypatch.setattr(sizing, "_fit_chebyshev_subchunk", gappy)
        fit = sizing._periapsis_gate(
            -1, zone, 499, MU_MARS, ungated, threshold_km, period_s
        )
        assert "failed" not in fit.detail
        assert fit.chebyshev_intlen_s is not None
        assert passing.chebyshev_intlen_s is not None
        assert fit.chebyshev_intlen_s < passing.chebyshev_intlen_s

        missing.update(d * DAY_S for d in sizing.INTLEN_SWEEP_DAYS)
        with caplog.at_level("WARNING", logger=sizing.__name__):
            fit = sizing._periapsis_gate(
                -1, zone, 499, MU_MARS, ungated, threshold_km, period_s
            )
        assert "peri-gate failed" in fit.detail
        assert "not served by SPICE" in caplog.text
        assert "source step or spike" not in caplog.text
