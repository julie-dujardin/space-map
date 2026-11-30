"""Tests for the least-squares Kepler fit and the sub-chunk boundary gate."""

import math

import numpy as np
import pytest
import spiceypy

from space_map_data.export.position.probes import sizing
from space_map_data.export.position.probes import write as probe_write
from space_map_data.export.position.probes.plan import ChunkProbeRecord
from space_map_data.probes.zones import ZONES_BY_KEY

MU_MARS = 42_828.37
R_MARS = 3_396.19
DAY_S = 86_400.0
T0 = 8.0e8  # ET seconds, on no particular grid


class SyntheticOrbit:
    """Near-circular orbit with J2-like precession and a twice-per-rev bump.

    The mean motion differs from sqrt(mu/a³), as J2 makes it do. A fit that
    takes its rate from the osculating `a` drifts in phase over a day.
    """

    def __init__(
        self,
        *,
        a: float = 3_790.0,
        e: float = 0.004,
        i_deg: float = 70.0,
        n_factor: float = 1.02,
        om_dot: float = 2.0e-7,
        w_dot: float = -1.5e-6,
        bump_km: float = 4.0,
        step_after_et: float | None = None,
        blip_et: float | None = None,
        blip_km: float = 0.0,
    ) -> None:
        self.a = a
        self.e = e
        self.i = math.radians(i_deg)
        self.n = n_factor * math.sqrt(MU_MARS / a**3)
        self.om_dot = om_dot
        self.w_dot = w_dot
        self.bump_km = bump_km
        self.step_after_et = step_after_et
        self.blip_et = blip_et
        self.blip_km = blip_km

    def state(self, et: float) -> np.ndarray:
        dt = et - T0
        m = 0.3 + self.n * dt
        if self.step_after_et is not None and et > self.step_after_et:
            m += 0.2 * (et - self.step_after_et) / 3600.0
        elts = [
            self.a * (1 - self.e),
            self.e,
            self.i,
            1.1 + self.om_dot * dt,
            2.0 + self.w_dot * dt,
            m,
            et,
            MU_MARS,
        ]
        st = np.array(spiceypy.conics(elts, et))
        r_hat = st[:3] / np.linalg.norm(st[:3])
        offset = self.bump_km * math.cos(2.0 * self.n * dt)
        if self.blip_et is not None:
            offset += self.blip_km * math.exp(-(((et - self.blip_et) / 1800.0) ** 2))
        st[:3] += offset * r_hat
        return st

    def states(self, ets: np.ndarray) -> np.ndarray:
        return np.array([self.state(float(et)) for et in ets])


def _fit_window(orbit: SyntheticOrbit, t0: float, t1: float, n: int = 400) -> dict:
    ets = np.linspace(t0, t1, n)
    fit = sizing._fit_lsq_kepler(ets, orbit.states(ets), MU_MARS, 0.5 * (t0 + t1))
    assert fit is not None
    return fit


def _max_err(fit: dict, orbit: SyntheticOrbit, t0: float, t1: float) -> float:
    ets = np.linspace(t0, t1, 997)
    truth = orbit.states(ets)[:, :3]
    return float(
        np.linalg.norm(sizing._kepler_positions(fit, ets) - truth, axis=1).max()
    )


class TestLeastSquaresFit:
    """The fit holds the residual near the bump, at any e and i."""

    @pytest.mark.parametrize(
        ("e", "i_deg"),
        [(0.004, 70.0), (1e-5, 70.0), (0.0, 93.0), (0.004, 0.3), (0.2, 25.0)],
    )
    def test_residual_near_short_period_amplitude(self, e: float, i_deg: float) -> None:
        orbit = SyntheticOrbit(e=e, i_deg=i_deg)
        fit = _fit_window(orbit, T0, T0 + DAY_S)
        assert _max_err(fit, orbit, T0, T0 + DAY_S) < 3 * orbit.bump_km

    def test_recovers_mean_motion_not_osculating_rate(self) -> None:
        orbit = SyntheticOrbit(n_factor=1.02)
        fit = _fit_window(orbit, T0, T0 + DAY_S)
        u_dot = fit["n_mean_rad_s"] + fit["w_dot"]
        assert u_dot == pytest.approx(orbit.n + orbit.w_dot, rel=1e-5)

    def test_shipped_float32_record_keeps_accuracy(self) -> None:
        orbit = SyntheticOrbit()
        t1 = T0 + DAY_S
        fit = _fit_window(orbit, T0, t1)
        raw = probe_write._pack_kepler_payload(
            fit, sizing.METHOD_KEPLER_DRIFT, False, T0
        )
        v = np.frombuffer(raw, dtype=np.float32).astype(np.float64)
        shipped = {
            **dict(
                zip(
                    ("a_km", "e", "i_rad", "om0", "w0", "m0", "om_dot", "w_dot"),
                    v[:8],
                    strict=True,
                )
            ),
            "n_mean_rad_s": v[8],
            "t_mid": T0 + v[9],
            "mu": MU_MARS,
            "mode": "drift",
        }
        assert _max_err(shipped, orbit, T0, t1) < 3 * orbit.bump_km + 1.0

    def test_vector_evaluation_matches_conics(self) -> None:
        fit = _fit_window(SyntheticOrbit(), T0, T0 + DAY_S)
        ets = np.linspace(T0, T0 + DAY_S, 7)
        conics = np.array([sizing._kepler_state_at(fit, float(et)) for et in ets])
        assert np.allclose(sizing._kepler_positions(fit, ets), conics, atol=1e-6)


@pytest.fixture
def synthetic_spice(monkeypatch: pytest.MonkeyPatch):
    """Route the sizing's SPICE reads to a synthetic orbit, served up to
    `served_until`."""

    def install(orbit: SyntheticOrbit, served_until: float = math.inf) -> None:
        monkeypatch.setattr(
            sizing,
            "_safe_spkezr",
            lambda _n, et, _f, _c: (
                (orbit.state(et), 0.0) if et <= served_until else None
            ),
        )
        monkeypatch.setattr(
            sizing.spiceypy,
            "bodvrd",
            lambda _b, item, _n: (
                (1, np.array([MU_MARS])) if item == "GM" else (3, np.full(3, R_MARS))
            ),
        )
        monkeypatch.setattr(sizing, "_fit_center_radius_cache", {})

    return install


class TestBoundaryGate:
    """Adjacent sub-chunks meet within the bound; a bad edge escalates."""

    def test_forced_short_period_uses_lsq_and_bounds_jumps(
        self, synthetic_spice
    ) -> None:
        # At e = 1e-4 the bump moves ω and M by radians, so the snapshot fails.
        synthetic_spice(SyntheticOrbit(e=1e-4, n_factor=1.02))
        zone = ZONES_BY_KEY["mars"]
        sizing_ = sizing.size_chunk(
            -1, zone, T0, T0 + 3 * DAY_S, fit_center_naif_id=499
        )
        assert [s.method for s in sizing_.sub_chunks] == [
            sizing.METHOD_KEPLER_DRIFT
        ] * 3
        assert all("lsq" in s.detail for s in sizing_.sub_chunks)
        jump_km = sizing.max_boundary_jump_km(sizing_.sub_chunks)
        assert jump_km < 20.0
        assert jump_km <= sizing.boundary_jump_bound_km(zone)

    def test_every_variant_and_the_lsq_fit_are_candidates(
        self, synthetic_spice
    ) -> None:
        orbit = SyntheticOrbit(e=1e-4)
        synthetic_spice(orbit)
        drift = _fit_window(orbit, T0, T0 + DAY_S)
        variants = [{**drift, "mode": "pure"}, drift]
        checked = sizing._short_period_candidates(
            -1, 499, MU_MARS, T0, T0 + DAY_S, 7_000.0, variants
        )
        assert len(checked) == len(variants) + 1

    def test_unserved_end_keeps_forced_kepler(self, synthetic_spice) -> None:
        # SPICE stops 600 s before the sub-chunk ends.
        t1 = T0 + DAY_S
        synthetic_spice(SyntheticOrbit(e=1e-4, n_factor=1.02), served_until=t1 - 600)
        zone = ZONES_BY_KEY["mars"]
        fit = sizing._fit_sub_chunk(-1, zone, 499, MU_MARS, T0, t1, 10.0)
        assert fit.method == sizing.METHOD_KEPLER_DRIFT
        assert "lsq" in fit.detail
        assert fit.max_err_km < 20.0

    def test_unserved_end_fails_the_kepler_check(self, synthetic_spice) -> None:
        orbit = SyntheticOrbit()
        t1 = T0 + DAY_S
        fit = _fit_window(orbit, T0, t1)
        ets = np.linspace(T0, t1, 20)
        synthetic_spice(orbit, served_until=t1 - 600)
        assert sizing._kepler_max_err_km(fit, -1, 499, ets) == math.inf
        synthetic_spice(orbit)
        assert sizing._kepler_max_err_km(fit, -1, 499, ets) < 20.0

    def test_uncoverable_chebyshev_falls_back_to_kepler(self, synthetic_spice) -> None:
        t1 = T0 + DAY_S
        orbit = SyntheticOrbit(step_after_et=t1 - 3 * 3600)
        synthetic_spice(orbit, served_until=t1 - 600)
        zone = ZONES_BY_KEY["mars"]
        fit = sizing._fit_sub_chunk(-1, zone, 499, MU_MARS, T0, t1, 10.0)
        assert fit.method in (sizing.METHOD_KEPLER_PURE, sizing.METHOD_KEPLER_DRIFT)
        assert "fallback" in fit.detail

    def test_edge_over_threshold_escalates_to_chebyshev(
        self, synthetic_spice, caplog: pytest.LogCaptureFixture
    ) -> None:
        t1 = T0 + DAY_S
        orbit = SyntheticOrbit(step_after_et=t1 - 3 * 3600)
        synthetic_spice(orbit)
        zone = ZONES_BY_KEY["mars"]
        with caplog.at_level("INFO", logger=sizing.__name__):
            fit = sizing._fit_sub_chunk(-1, zone, 499, MU_MARS, T0, t1, 10.0)
        assert fit.method == sizing.METHOD_CHEBYSHEV
        assert fit.chebyshev_intlen_s is not None
        assert fit.chebyshev_intlen_s <= 2 * (2 * math.pi / orbit.n) * 1.03
        assert "fails its gate" in caplog.text

    def test_interior_error_over_cap_escalates(self, synthetic_spice) -> None:
        # A 2,000 km bump at mid sub-chunk leaves both ends on the orbit.
        t1 = T0 + DAY_S
        synthetic_spice(
            SyntheticOrbit(e=1e-4, blip_et=T0 + 0.5 * DAY_S, blip_km=2_000.0)
        )
        zone = ZONES_BY_KEY["mars"]
        fit = sizing._fit_sub_chunk(-1, zone, 499, MU_MARS, T0, t1, 10.0)
        assert fit.method == sizing.METHOD_CHEBYSHEV

    @pytest.mark.parametrize(
        ("period_s", "sub_days"),
        [(3.2e-4, 1.0), (2_000.0, 7.0), (6_000.0, 7.0)],
    )
    def test_sample_counts_stay_bounded_at_any_period(
        self,
        synthetic_spice,
        monkeypatch: pytest.MonkeyPatch,
        period_s: float,
        sub_days: float,
    ) -> None:
        # Venera 1: a near-radial record gives a period of 3.2e-4 s.
        synthetic_spice(SyntheticOrbit())
        t1 = T0 + sub_days * DAY_S
        cheb_calls: list[tuple] = []
        fit_chebyshev = sizing._fit_chebyshev_subchunk

        def spy(*args, **kwargs):
            cheb_calls.append(args)
            if args[5] > sizing._CHEB_MAX_EVAL:
                return None
            return fit_chebyshev(*args, **kwargs)

        monkeypatch.setattr(sizing, "_fit_chebyshev_subchunk", spy)
        sizing._fit_chebyshev_only(-1, 499, T0, t1, 10.0, 144, math.inf, period_s)
        assert cheb_calls
        assert all(c[5] <= sizing._CHEB_MAX_EVAL for c in cheb_calls)
        if 2 * period_s < sizing.INTLEN_SWEEP_DAYS[-1] * DAY_S:
            assert (
                cheb_calls[0][4] == min(sizing.INTLEN_SWEEP_DAYS[0], sub_days) * DAY_S
            )

        sampled: list[int] = []
        sample_truth = sizing._sample_truth

        def count(naif_id, center, ets):
            sampled.append(len(ets))
            return sample_truth(naif_id, center, ets)

        monkeypatch.setattr(sizing, "_sample_truth", count)
        sizing._short_period_candidates(-1, 499, MU_MARS, T0, t1, period_s, [])
        assert max(sampled) <= sizing._LSQ_MAX_SAMPLES + 1

    def test_jump_metric_sees_a_step(self) -> None:
        orbit = SyntheticOrbit()
        left = _fit_window(orbit, T0, T0 + DAY_S)
        right = {**left, "m0": left["m0"] + 1e-3}
        subs = [
            sizing._kepler_sub_chunk(left, ZONES_BY_KEY["mars"], T0, T0 + DAY_S, 0, ""),
            sizing._kepler_sub_chunk(
                right, ZONES_BY_KEY["mars"], T0 + DAY_S, T0 + 2 * DAY_S, 0, ""
            ),
        ]
        assert sizing.max_boundary_jump_km(subs) == pytest.approx(
            1e-3 * orbit.a, rel=0.05
        )


class TestPackTimeJump:
    """The pack-time jump check spans the previous chunk's last sub-chunk."""

    def _records(self, step: float, center: int) -> tuple:
        orbit = SyntheticOrbit()
        zone = ZONES_BY_KEY["mars"]
        left = _fit_window(orbit, T0, T0 + DAY_S)
        right = {**left, "m0": left["m0"] + step}
        prev = ChunkProbeRecord(probe_id=1, first_offset=0, fit_center_id_value=center)
        prev.flying.append(sizing._kepler_sub_chunk(left, zone, T0, T0 + DAY_S, 0, ""))
        rec = ChunkProbeRecord(probe_id=1, first_offset=0, fit_center_id_value=499)
        rec.flying.append(
            sizing._kepler_sub_chunk(right, zone, T0 + DAY_S, T0 + 2 * DAY_S, 0, "")
        )
        return orbit, prev, rec

    def test_sees_a_step_across_the_chunk_boundary(self) -> None:
        orbit, prev, rec = self._records(1e-3, 499)
        assert probe_write._boundary_jump_km(rec, rec.flying, prev) == pytest.approx(
            1e-3 * orbit.a, rel=0.05
        )

    def test_skips_a_previous_chunk_on_another_center(self) -> None:
        _, prev, rec = self._records(1e-3, 301)
        assert probe_write._boundary_jump_km(rec, rec.flying, prev) == 0.0
