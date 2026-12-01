"""Unit tests for the Horizons synthetic-SPK download helpers."""

import json
from typing import ClassVar
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest

from space_map_data.download.providers.spice.synth import horizons_api, index, refine


class TestTimeHelpers:
    """Round-trip checks for the JD/ET/ISO conversions."""

    def test_jd_to_iso_at_j2000(self):
        # J2000 epoch is 2000-01-01 12:00 TT, which we round down to date.
        assert horizons_api._jd_to_iso(2451545.0) == "2000-01-01"

    def test_jd_to_iso_at_voyager_launch(self):
        # 1977-AUG-20 15:32 TDB → JD 2443376.148...
        assert horizons_api._jd_to_iso(2443376.148) == "1977-08-20"

    def test_et_jd_round_trip(self):
        from space_map_data.utils.time import et_to_jd

        for jd in (2451545.0, 2443376.148, 2461110.5, 2415020.5):
            et = (jd - 2451545.0) * 86400.0
            assert et_to_jd(et) == pytest.approx(jd)


class TestCoarseStepFor:
    """Cadence tiering by span length."""

    def test_short_window_uses_1h(self):
        # Apollo S-IVB stages have ~20-day coverage.
        assert refine._coarse_step_for(20) == "1 h"
        assert refine._coarse_step_for(60) == "1 h"

    def test_year_window_uses_1d(self):
        # Tianwen-1 has ~6 months, NISAR ~year.
        assert refine._coarse_step_for(61) == "1 d"
        assert refine._coarse_step_for(180) == "1 d"
        assert refine._coarse_step_for(365) == "1 d"

    def test_long_window_uses_7d(self):
        # Voyager 2 spans 122 years.
        assert refine._coarse_step_for(366) == "7 d"
        assert refine._coarse_step_for(122 * 365) == "7 d"


_SAMPLE_CSV = """\
API VERSION: 1.2
API SOURCE: NASA/JPL Horizons API

[header text]

$$SOE
2460676.500000000, A.D. 2025-Jan-01 00:00:00.0000,  5.734902866007734E+09, -8.913897076915403E+09, -1.781075837096583E+10,  4.218560195726143E+00, -4.071034191379132E+00, -1.411082680475604E+01,
2460677.500000000, A.D. 2025-Jan-02 00:00:00.0000,  5.735267349281271E+09, -8.914248813766993E+09, -1.781197754541512E+10,  4.218552617767505E+00, -4.071022558716548E+00, -1.411080396628405E+01,
$$EOE
"""


class TestParseHorizonsCsv:
    def test_extracts_two_samples(self):
        samples = horizons_api._parse_horizons_csv(_SAMPLE_CSV)
        assert len(samples) == 2

    def test_first_sample_state_matches_csv(self):
        samples = horizons_api._parse_horizons_csv(_SAMPLE_CSV)
        # JD 2460676.5 = 2025-01-01 00:00 TDB. ET = (jd - J2000) * 86400.
        assert samples[0].et == pytest.approx((2460676.5 - 2451545.0) * 86400.0)
        # State vector x, y, z, vx, vy, vz.
        assert samples[0].state[0] == pytest.approx(5.734902866007734e9)
        assert samples[0].state[5] == pytest.approx(-1.411082680475604e1)

    def test_missing_block_returns_empty(self):
        assert horizons_api._parse_horizons_csv("no SOE block here") == []

    def test_malformed_lines_skipped(self):
        text = "$$SOE\nnot-a-csv-row\n2460676.5, foo, 1, 2, 3, 4, 5, 6\n$$EOE\n"
        samples = horizons_api._parse_horizons_csv(text)
        # The date field (parts[1]) is never parsed, so "foo" there still parses fine.
        assert len(samples) == 1


_TWO_CHUNK_CSV = """\
header1
$$SOE
2460676.5, A.D. 2025-Jan-01 00:00:00.0,  1.0,  2.0,  3.0,  0.1,  0.2,  0.3,
2460677.5, A.D. 2025-Jan-02 00:00:00.0,  4.0,  5.0,  6.0,  0.4,  0.5,  0.6,
$$EOE
header2
$$SOE
2460677.5, A.D. 2025-Jan-02 00:00:00.0,  4.0,  5.0,  6.0,  0.4,  0.5,  0.6,
2460678.5, A.D. 2025-Jan-03 00:00:00.0,  7.0,  8.0,  9.0,  0.7,  0.8,  0.9,
$$EOE
"""


class TestParseChunks:
    def test_dedups_adjacent_overlap(self):
        # Horizons repeats the boundary sample across chunks; drop the duplicate.
        samples = horizons_api._parse_chunks(_TWO_CHUNK_CSV)
        assert len(samples) == 3
        # Strictly increasing epochs.
        ets = [s.et for s in samples]
        assert ets == sorted(set(ets))


# NAIF ID is right-aligned in a 9-char column; miscounting the padding
# truncates "-32" to "-3".
_SAMPLE_MB = """\
   ID#      Name                               Designation  IAU/aliases/other
  -------  ---------------------------------- -----------  -------------------
      -32  Voyager 2 (spacecraft)             1977-076A    VGR2
       -3  Mars Orbiter Mission (spacecraft)  2013-060A
      -25  Lunar Prospector (LP) (spacecraft) 1998-001A
     -152  Chandrayaan-2 (ORBITER) (spacecraft2019-042A    CH2 CH-2
     -171  Carruthers Geocorona Observatory (s2025-215C    CGO
  -937001  2017 PDC (simulation)
  -999789  2023 NM (debris)
 -9901492  Luna-25 STAGE (spacecraft)
-54054450  Surveyor-2 Centaur RB
  -999742  LISA Pathfinder Propulsion Module
      399  Earth
"""


class TestParseHorizonsSpacecraft:
    def test_keeps_real_spacecraft(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        ids = {n for n, *_ in out}
        assert -32 in ids
        assert -3 in ids
        assert -25 in ids

    def test_drops_simulations(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        ids = {n for n, *_ in out}
        assert -937001 not in ids

    def test_drops_debris(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        ids = {n for n, *_ in out}
        assert -999789 not in ids

    def test_drops_stages_and_boosters(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        ids = {n for n, *_ in out}
        assert -9901492 not in ids  # Luna-25 STAGE
        assert -54054450 not in ids  # Centaur RB
        assert -999742 not in ids  # Propulsion Module

    def test_drops_positive_ids(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        ids = {n for n, *_ in out}
        assert 399 not in ids

    def test_extracts_cospar_designator(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        cospars = {n: c for n, _, c in out}
        assert cospars[-32] == "1977-076A"
        assert cospars[-3] == "2013-060A"
        assert cospars[-25] == "1998-001A"

    def test_names_carry_no_kind_qualifier(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        names = {n: name for n, name, _ in out}
        assert names[-32] == "Voyager 2"
        assert names[-25] == "Lunar Prospector (LP)"

    def test_a_truncated_name_keeps_its_last_character(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        names = {n: name for n, name, _ in out}
        assert names[-152] == "Chandrayaan-2 (ORBITER)"
        assert names[-171] == "Carruthers Geocorona Observatory"

    def test_a_truncated_row_still_yields_its_designator(self):
        out = index._parse_horizons_spacecraft(_SAMPLE_MB)
        cospars = {n: c for n, _, c in out}
        assert cospars[-152] == "2019-042A"
        assert cospars[-171] == "2025-215C"


_VOYAGER_OBJ = {
    "result": (
        "*******************************************************************************\n"
        " Revised: Aug 19, 2022   Voyager 2 Spacecraft (interplanetary) / (Sun)     -32\n"
        "                        http://www.jpl.nasa.gov/missions/voyager-2/\n"
    ),
    "signature": {"source": "NASA/JPL Horizons API", "version": "1.2"},
}


class TestFetchObjData:
    def test_parses_revised_and_name(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = _VOYAGER_OBJ
        mock_resp.raise_for_status.return_value = None
        client = MagicMock(spec=httpx.Client)
        client.get.return_value = mock_resp

        obj = horizons_api.fetch_obj_data(client, -32)
        assert obj.revised == "Aug 19, 2022"
        assert "Voyager 2" in obj.name

    def test_unknown_revised_falls_back(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"result": "no header here"}
        mock_resp.raise_for_status.return_value = None
        client = MagicMock(spec=httpx.Client)
        client.get.return_value = mock_resp

        obj = horizons_api.fetch_obj_data(client, -42)
        assert obj.revised == "unknown"
        assert obj.name == "NAIF -42"


class TestDetectWindow:
    """Precise coverage-edge detection from Horizons boundary errors.

    Guards against Artemis II's splashdown, which a whole-day ±1d clamp used to drop.
    """

    _PRIOR = (
        'No ephemeris for target "Artemis II (spacecraft)" prior to '
        "A.D. 2026-APR-02 01:58:32.3050 TDB"
    )
    _AFTER = (
        'No ephemeris for target "Artemis II (spacecraft)" after '
        "A.D. 2026-APR-10 23:54:22.8576 TDB"
    )

    def _client(self, responses: list[str]) -> MagicMock:
        """A fake httpx client whose successive GETs return `responses`."""
        client = MagicMock(spec=httpx.Client)
        it = iter(responses)

        def _get(*_a, **_k):
            resp = MagicMock()
            resp.text = next(it)
            resp.raise_for_status.return_value = None
            return resp

        client.get.side_effect = _get
        return client

    def test_pins_precise_edges_including_partial_days(self):
        # prior-to error → after error → in-coverage samples (no error).
        inside = (
            "$$SOE\n"
            "2461132.583, A.D. 2026-Apr-02 02:03:00.0,  1,2,3,0.1,0.2,0.3,\n"
            "2461141.494, A.D. 2026-Apr-10 23:49:00.0,  4,5,6,0.4,0.5,0.6,\n"
            "$$EOE\n"
        )
        client = self._client([self._PRIOR, self._AFTER, inside])
        start, end = horizons_api.detect_window(client, -1024)
        # Boundaries ± the 5-min margin, sub-day precision retained.
        assert start == "2026-04-02 02:03:32"
        assert end == "2026-04-10 23:49:22"

    def test_end_covers_the_landing_day(self):
        # End must stay on Apr-10, not clamp back to Apr-09.
        inside = "$$SOE\n2461141.0, A.D. 2026-Apr-10 12:00:00.0,  1,2,3,0.1,0.2,0.3,\n$$EOE\n"
        client = self._client([self._PRIOR, self._AFTER, inside])
        _, end = horizons_api.detect_window(client, -1024)
        assert end.startswith("2026-04-10")


def _batch(get_body_state):
    """A per-epoch body-state stub as the batch getter the window finder calls."""
    return lambda body, ets: np.array([get_body_state(body, et) for et in ets])


class TestIdentifyRefinementWindows:
    # Single-body stub Hill table — value is irrelevant for window-logic tests
    # since the proximity check below uses a body at (0,0,0) or 1e20 km away.
    _STUB_HILL: ClassVar[dict[int, float]] = {199: 1.0e6}
    # No GM for the stub body, so no orbit sets a step: proximity alone.
    _TABLES: ClassVar[dict] = {
        "hill_table": _STUB_HILL,
        "gm_table": {},
        "radius_table": {},
    }
    _HERE: ClassVar[np.ndarray] = np.zeros(6)
    _FAR: ClassVar[np.ndarray] = np.array([1e20, 0, 0, 0, 0, 0])

    def _make_samples(self, n: int, day_step: float = 7.0) -> list[horizons_api.Sample]:
        """N samples spaced `day_step` apart starting at ET 0."""
        return [
            horizons_api.Sample(et=i * day_step * 86400.0, state=(0, 0, 0, 0, 0, 0))
            for i in range(n)
        ]

    def test_no_proximity_no_windows(self):
        samples = self._make_samples(20)
        # Stub `get_body_state` returns a body 10^20 km away — always far.
        windows = refine._identify_refinement_windows(
            samples,
            get_body_states=_batch(lambda _b, _t: self._FAR),
            coverage_start_iso="2000-01-01",
            coverage_end_iso="2010-01-01",
            **self._TABLES,
        )
        assert windows == []

    def test_proximity_at_one_sample(self):
        samples = self._make_samples(20)

        # Body coincides with spacecraft at sample 10 only.
        def get_body_state(_b, et):
            if et == samples[10].et:
                return self._HERE
            return self._FAR

        windows = refine._identify_refinement_windows(
            samples,
            get_body_states=_batch(get_body_state),
            coverage_start_iso="2000-01-01",
            coverage_end_iso="2010-01-01",
            **self._TABLES,
        )
        assert len(windows) == 1

    def test_two_separate_windows(self):
        samples = self._make_samples(30)

        # Body close at samples 5..7 and 20..22.
        def get_body_state(_b, et):
            for idx in (5, 6, 7, 20, 21, 22):
                if et == samples[idx].et:
                    return self._HERE
            return self._FAR

        windows = refine._identify_refinement_windows(
            samples,
            get_body_states=_batch(get_body_state),
            coverage_start_iso="2000-01-01",
            coverage_end_iso="2010-01-01",
            **self._TABLES,
        )
        assert len(windows) == 2

    def test_windows_clamped_to_coverage(self):
        # First sample sits at coverage start; padding must clamp, not underflow.
        samples = self._make_samples(5)

        def get_body_state(_b, et):
            if et == samples[0].et:
                return self._HERE
            return self._FAR

        windows = refine._identify_refinement_windows(
            samples,
            get_body_states=_batch(get_body_state),
            coverage_start_iso="2000-01-01",
            coverage_end_iso="2010-01-01",
            **self._TABLES,
        )
        # Start must be on or after 2000-01-02 (coverage_start + 1d margin).
        assert windows[0][0] >= "2000-01-02"


class TestOrbitSteps:
    """Step sized to one radian of sweep at periapsis; 0 where none applies."""

    _CERES_MU = 62.63

    def _step(self, state, mu, radius, **kw) -> int:
        return int(refine._orbit_steps(state[None, :], mu, radius, **kw)[0][0])

    def _periapsis_state(self, rp: float, ra: float, mu: float) -> np.ndarray:
        a = (rp + ra) / 2
        vp = np.sqrt(mu * (2 / rp - 1 / a))
        return np.array([rp, 0, 0, 0, vp, 0])

    def test_dawn_last_orbit_takes_a_sub_20_minute_step(self):
        # 541 x 4463 km from Ceres' centre: about 20 min per radian at periapsis.
        state = self._periapsis_state(541.0, 4463.0, self._CERES_MU)
        assert self._step(state, self._CERES_MU, 446.0) == 15

    def test_any_point_of_the_orbit_gives_the_same_step(self):
        mu = self._CERES_MU
        rp, ra = 541.0, 4463.0
        a = (rp + ra) / 2
        va = np.sqrt(mu * (2 / ra - 1 / a))
        apoapsis = np.array([-ra, 0, 0, 0, -va, 0])
        assert self._step(apoapsis, mu, 446.0) == 15

    def test_wide_orbit_keeps_the_default_step(self):
        state = self._periapsis_state(13_000.0, 14_000.0, self._CERES_MU)
        assert self._step(state, self._CERES_MU, 446.0) == 60

    def test_sharp_flyby_is_sized_like_an_orbit(self):
        # At periapsis, 1000 km out at 1 km/s: bent by ~8°, 17 min per radian.
        state = np.array([1000.0, 0, 0, 0, 1.0, 0])
        assert self._step(state, self._CERES_MU, 446.0) == 15

    def test_flyby_the_body_barely_bends_keeps_the_default_step(self):
        # Rosetta past Lutetia: 3170 km at 15 km/s, bent by metres.
        state = np.array([3170.0, 0, 0, 0, 15.0, 0])
        assert self._step(state, 1.7, 49.0) == 0

    def test_flybys_only_skips_orbits(self):
        mu = 398_600.4
        orbit = self._periapsis_state(6_800.0, 7_000.0, mu)
        flyby = np.array([7_400.0, 0, 0, 0, 13.0, 0])
        assert self._step(orbit, mu, 6_357.0, flybys_only=True) == 0
        assert self._step(flyby, mu, 6_357.0, flybys_only=True) == 5

    def test_periapsis_under_the_surface_has_no_orbit(self):
        # Sitting on the surface: radial distance at the radius, almost no speed.
        state = np.array([470.0, 0, 0, 0, 0.05, 0])
        assert self._step(state, self._CERES_MU, 446.0) == 0


class TestRelativeStates:
    """The daily screen before hourly body lookups."""

    _ETS: ClassVar[np.ndarray] = np.arange(49) * 3600.0  # two days, hourly

    def test_pass_between_two_marks_is_kept(self):
        # Through the craft at hour 12, 10 km/s: 432 000 km off at each mark.
        craft = np.zeros((49, 6))

        def body_at(ets):
            return np.array([[10.0 * (t - 43200), 0, 0, 10.0, 0, 0] for t in ets])

        rel = refine._relative_states(craft, self._ETS, body_at, 1000.0, 0.0)
        assert np.linalg.norm(rel[12, :3]) == pytest.approx(0.0)

    def test_body_out_of_reach_is_only_placed_at_the_marks(self):
        craft = np.zeros((49, 6))
        asked: list[float] = []

        def body_at(ets):
            asked.extend(ets)
            return np.tile([1e9, 0, 0, 0, 0, 0], (len(ets), 1))

        rel = refine._relative_states(craft, self._ETS, body_at, 1000.0, 0.0)
        assert asked == [0.0, 86400.0, 172800.0]
        assert np.isnan(rel[1:24]).all()


class TestRefinementSteps:
    """Windows split where an orbit about the innermost body needs a finer step."""

    _MU = 62.63
    _HILL = 2.0e5
    _TABLES: ClassVar[dict] = {
        "hill_table": {2000001: _HILL},
        "gm_table": {2000001: _MU},
        "radius_table": {2000001: 446.0},
    }

    def _samples(self, n: int) -> list[horizons_api.Sample]:
        return [
            horizons_api.Sample(et=i * 7 * 86400.0, state=(0, 0, 0, 0, 0, 0))
            for i in range(n)
        ]

    def _orbit_rel(self) -> np.ndarray:
        a = (541.0 + 4463.0) / 2
        vp = np.sqrt(self._MU * (2 / 541.0 - 1 / a))
        return np.array([541.0, 0, 0, 0, vp, 0])

    def _approach_rel(self) -> np.ndarray:
        # Inside 5 Hill radii, outside one: refined at the default step.
        return np.array([3 * self._HILL, 0, 0, 0, 0, 0])

    def _getter(self, samples, rel_at):
        """Body state such that the craft (at the origin) sits at `rel_at(i)`."""
        index = {s.et: i for i, s in enumerate(samples)}
        return lambda _b, et: -rel_at(index[et])

    def _windows(self, samples, rel_at, **kw):
        return refine._identify_refinement_windows(
            samples,
            get_body_states=_batch(self._getter(samples, rel_at)),
            coverage_start_iso="2000-01-01",
            coverage_end_iso="2010-01-01",
            **self._TABLES,
            **kw,
        )

    def test_orbit_stretch_gets_its_own_finer_window(self):
        samples = self._samples(30)
        windows = self._windows(
            samples,
            lambda i: self._orbit_rel() if 10 <= i < 20 else self._approach_rel(),
        )
        assert [w[2] for w in windows] == [60, 15, 60]

    def test_arrival_does_not_set_the_orbit_step(self):
        # A steep hyperbolic arrival, then the orbit: the orbit keeps its 15 min.
        samples = self._samples(30)
        arrival = np.array([600.0, 0, 0, 0, 1.0, 0])
        windows = self._windows(
            samples,
            lambda i: (
                arrival
                if i == 9
                else self._orbit_rel()
                if i > 9
                else self._approach_rel()
            ),
        )
        assert sorted(w[2] for w in windows) == [10, 15, 60]

    def test_short_gap_in_an_orbit_does_not_split_it(self):
        samples = self._samples(30)
        windows = self._windows(
            samples,
            lambda i: self._approach_rel() if i in (14, 15) else self._orbit_rel(),
        )
        assert [w[2] for w in windows] == [15]

    def test_fixed_step_covers_the_whole_run(self):
        samples = self._samples(30)
        windows = self._windows(
            samples,
            lambda i: self._orbit_rel() if 10 <= i < 20 else self._approach_rel(),
            fixed_step_min=1,
        )
        assert [w[2] for w in windows] == [1]

    def test_agency_coverage_is_cut_out(self):
        # The pieces reach into the cut by less than a day each, so together
        # they still cover everything outside it.
        samples = self._samples(30)
        cut = (60.75 * 86400.0, 120.75 * 86400.0)  # 2000-03-02 06:00 → 05-01 06:00
        windows = self._windows(samples, lambda _i: self._orbit_rel(), exclude=[cut])
        assert windows[0][1] == "2000-03-03"
        assert windows[1][0] == "2000-05-01"
        assert [w[2] for w in windows] == [15, 15]


class TestFetchVectorsChunked:
    """A Horizons refusal must not be cached as an empty stretch."""

    def _client(self, text: str) -> MagicMock:
        client = MagicMock(spec=httpx.Client)
        resp = MagicMock()
        resp.text = text
        resp.raise_for_status.return_value = None
        client.get.return_value = resp
        return client

    def test_line_limit_refusal_raises(self):
        refusal = "Projected output length (~131953) exceeds 90024 line max -- change step-size"
        with pytest.raises(RuntimeError, match="no samples"):
            horizons_api._fetch_vectors_chunked(
                self._client(refusal), -116609, "1986-02-21", "1986-02-22", "1 h"
            )

    def test_samples_pass_through(self):
        text = horizons_api._fetch_vectors_chunked(
            self._client(_SAMPLE_CSV), -1, "2025-01-01", "2025-01-02", "1 d"
        )
        assert len(horizons_api._parse_chunks(text)) == 2


class TestSliceSamples:
    def test_keeps_only_rows_inside_the_dates(self):
        text = horizons_api._slice_samples(_TWO_CHUNK_CSV, "2025-01-02", "2025-01-03")
        ets = [s.et for s in horizons_api._parse_chunks(text)]
        assert ets == [
            pytest.approx((jd - 2451545.0) * 86400.0) for jd in (2460677.5, 2460678.5)
        ]


class TestComputeMajorBodyHillKm:
    """Cross-check the computed Hill table against published NASA fact-sheet values."""

    @pytest.fixture(autouse=True)
    def _spice(self):
        from space_map_data.utils.paths import SOURCES_POSITION_DIR

        kernels_root = SOURCES_POSITION_DIR / "spice-kernels"
        required = [
            kernels_root / "lsk" / "naif0012.tls",
            kernels_root / "spk" / "planets" / "de440.bsp",
        ]
        missing = [p for p in required if not p.exists()]
        if missing:
            pytest.skip(f"SPICE kernels not downloaded: {missing}")
        # Clear the cache so each test recomputes against freshly-furnished kernels.
        refine._HILL_CACHE = None
        paths = refine._furnish_planets()
        yield
        for p in paths:
            import spiceypy

            spiceypy.unload(str(p))
        refine._HILL_CACHE = None

    def test_planet_hill_radii_match_published(self):
        hill = refine.compute_major_body_hill_km()
        # Published Hill radii (Mkm). Moon gets a looser tolerance: its J2000
        # osculating elements wobble ~7% off the mean orbit.
        expected_mkm = {
            199: (0.22, 0.05),
            299: (1.01, 0.05),
            399: (1.50, 0.05),
            301: (0.061, 0.10),
            4: (1.08, 0.05),
            5: (53.1, 0.05),
            6: (65.0, 0.05),
            7: (70.0, 0.05),
            8: (116.0, 0.05),
        }
        for body, (want, tol) in expected_mkm.items():
            got_mkm = hill[body] / 1e6
            assert abs(got_mkm - want) / want < tol, (
                f"body {body}: computed {got_mkm:.3f} Mkm vs published {want} Mkm"
            )

    def test_sun_entry_satisfies_alias_condition(self):
        # r_trigger = Sun "Hill" × REFINE_HILL_FACTOR; the chord swept there in
        # one coarse step should equal _SUN_REFINE_CHORD_TO_R × r_trigger.
        hill = refine.compute_major_body_hill_km()
        gm_sun = refine._gm_table_km3_s2()[10]
        r_trigger = hill[10] * refine.REFINE_HILL_FACTOR
        import math

        v_circ = math.sqrt(gm_sun / r_trigger)
        chord = v_circ * refine._COARSE_STEP_S
        assert chord / r_trigger == pytest.approx(
            refine._SUN_REFINE_CHORD_TO_R, rel=1e-6
        )

    def test_sun_entry_catches_psp_perihelion_region(self):
        # PSP perihelion sits at ~22 Mkm from the Sun; the trigger must clear
        # that but stay under ~70 Mkm or every cruise inside Mercury's orbit refines.
        hill = refine.compute_major_body_hill_km()
        trigger_mkm = hill[10] * refine.REFINE_HILL_FACTOR / 1e6
        assert 22 < trigger_mkm < 70, (
            f"Sun trigger {trigger_mkm:.1f} Mkm outside expected 22..70 Mkm range"
        )


class TestQidDedupedSynthNaifs:
    """Cross-mission deduplication of HORIZONS-SYNTH probes by Wikidata QID."""

    @staticmethod
    def _missions_dir_with(tmp_path, names):
        """Create stub mission dirs with empty `_index.json` for each name."""
        missions = tmp_path / "spice-kernels" / "missions"
        missions.mkdir(parents=True)
        for n in names:
            (missions / n).mkdir()
            (missions / n / "_index.json").write_text("{}")
        return missions

    @staticmethod
    def _entry(mission: str, naif_id: int, qid: str | None) -> dict:
        return {
            "naif_id": naif_id,
            "wikidata_qid": qid,
            "kernel_sources": [{"mission": mission, "naif_id": naif_id}],
        }

    def test_dedups_synth_naif_against_spk_backed_agency(self, tmp_path, monkeypatch):
        # INTEGRAL case: ESA SPK at -275, Horizons synth at -198, both Q50021.
        self._missions_dir_with(tmp_path, ["INTEGRAL"])
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        registry = [
            self._entry("INTEGRAL", -275, "Q50021"),
            self._entry("HORIZONS-SYNTH", -198, "Q50021"),
        ]
        assert index.qid_deduped_synth_naifs(registry) == {-198}

    def test_ignores_metadata_only_buckets(self, tmp_path, monkeypatch):
        # EVENTS-DB has no SPK dir, so it must not count as an agency match.
        self._missions_dir_with(tmp_path, ["INTEGRAL"])  # arbitrary; not the match
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        registry = [
            self._entry("EVENTS-DB", -90000051, "Q49011"),
            self._entry("HORIZONS-SYNTH", -86, "Q49011"),
        ]
        assert index.qid_deduped_synth_naifs(registry) == set()

    def test_no_match_when_qids_differ(self, tmp_path, monkeypatch):
        self._missions_dir_with(tmp_path, ["JUNO"])
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        registry = [
            self._entry("JUNO", -61, "Q186287"),
            self._entry("HORIZONS-SYNTH", -227, "Q15839"),  # Kepler, no collision
        ]
        assert index.qid_deduped_synth_naifs(registry) == set()

    def test_empty_registry_returns_empty_set(self, tmp_path, monkeypatch):
        self._missions_dir_with(tmp_path, ["INTEGRAL"])
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        assert index.qid_deduped_synth_naifs([]) == set()

    def test_synth_without_qid_is_kept(self, tmp_path, monkeypatch):
        # Brand-new synth entries lack a curated QID — never dedup them.
        self._missions_dir_with(tmp_path, ["INTEGRAL"])
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        registry = [
            self._entry("INTEGRAL", -275, "Q50021"),
            self._entry("HORIZONS-SYNTH", -198, None),
        ]
        assert index.qid_deduped_synth_naifs(registry) == set()


class TestSampleRuns:
    """Exclusion intervals split samples into hole-free runs."""

    @staticmethod
    def _samples(*ets):
        from space_map_data.download.providers.spice.synth.horizons_api import Sample

        state = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        return [Sample(et=et, state=state) for et in ets]

    def test_no_exclusions_is_one_run(self):
        from space_map_data.download.providers.spice.synth.spk import _sample_runs

        samples = self._samples(0, 1, 2)
        assert _sample_runs(samples, []) == [samples]

    def test_suffix_exclusion_trims_tail(self):
        from space_map_data.download.providers.spice.synth.spk import _sample_runs

        samples = self._samples(0, 1, 2, 3)
        runs = _sample_runs(samples, [(2.0, 10.0)])
        assert [[s.et for s in r] for r in runs] == [[0, 1]]

    def test_interior_exclusion_splits_runs(self):
        from space_map_data.download.providers.spice.synth.spk import _sample_runs

        samples = self._samples(0, 1, 2, 3, 4, 5)
        runs = _sample_runs(samples, [(1.5, 3.5)])
        assert [[s.et for s in r] for r in runs] == [[0, 1], [4, 5]]

    def test_fully_excluded_yields_no_runs(self):
        from space_map_data.download.providers.spice.synth.spk import _sample_runs

        assert _sample_runs(self._samples(0, 1, 2), [(-1.0, 3.0)]) == []


class TestBuildOne:
    """A craft whose samples are all excluded fails alone, leaving no file."""

    def test_fully_excluded_raises_runtime_error(self, tmp_path, monkeypatch):
        import orjson

        from space_map_data.download.providers.spice.synth import spk

        cache = tmp_path / "cache"
        (cache / "-1").mkdir(parents=True)
        (cache / "-1" / "coarse.csv").write_text(_TWO_CHUNK_CSV)
        meta = {
            "name": "Test craft",
            "revised": "2025-01-01",
            "coarse": {"file": "coarse.csv"},
            "refined": [],
        }
        (cache / "-1" / "meta.json").write_bytes(orjson.dumps(meta))
        monkeypatch.setattr(spk, "SYNTH_CACHE_ROOT", cache)
        monkeypatch.setattr(spk, "SYNTH_KERNELS_DIR", tmp_path / "kernels")

        with pytest.raises(RuntimeError, match="no usable segments"):
            spk.build_one(-1, exclude=[(-1e12, 1e12)])
        assert list((tmp_path / "kernels").iterdir()) == []


class TestEarthOrbitExcludes:
    """Candidates SATCAT places in Earth orbit, which synthesis skips."""

    @staticmethod
    def _satcat(tmp_path, rows: list[tuple[str, str]]):
        """Write a satcat.csv holding `(cospar, orbit_centre)` rows."""
        celestrak = tmp_path / "celestrak"
        celestrak.mkdir(parents=True)
        lines = ["OBJECT_ID,ORBIT_CENTER"]
        lines += [f"{cospar},{centre}" for cospar, centre in rows]
        (celestrak / "satcat.csv").write_text("\n".join(lines) + "\n")

    @staticmethod
    def _registry(monkeypatch, manifested: dict[int, tuple[str | None, int | None]]):
        """Point the filter at a manifest of `{probe_id: (cospar, synth naif)}`."""
        entries = [
            {
                "probe_id": pid,
                "cospar_id": cospar,
                "naif_id": naif or -1,
                "kernel_sources": (
                    [{"mission": "HORIZONS-SYNTH", "naif_id": naif}] if naif else []
                ),
            }
            for pid, (cospar, naif) in manifested.items()
        ]
        monkeypatch.setattr(
            "space_map_data.probes.probe_id.load_registry", lambda: entries
        )
        monkeypatch.setattr(
            "space_map_data.probes.events.manifest_probe_ids",
            lambda: frozenset(manifested),
        )

    def test_drops_an_uncurated_earth_orbiter(self, tmp_path, monkeypatch):
        # Mir: decayed, so absent from the active feed, but still Earth-bound.
        self._satcat(tmp_path, [("1986-017A", "EA")])
        self._registry(monkeypatch, {})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [
            (-116609, "Mir (spacecraft)", "1986-017A")
        ]
        assert index.earth_orbit_excludes(candidates) == {-116609}

    def test_keeps_an_earth_orbiter_the_manifest_claims(self, tmp_path, monkeypatch):
        # TESS: SATCAT records the parking orbit, and the synth kernel is the
        # only trajectory it has. The manifest outranks the orbit centre.
        self._satcat(tmp_path, [("2018-038A", "EA")])
        self._registry(monkeypatch, {109834240: ("2018-038A", None)})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [(-95, "TESS", "2018-038A")]
        assert index.earth_orbit_excludes(candidates) == set()

    def test_keeps_an_earth_orbiter_claimed_by_synth_naif(self, tmp_path, monkeypatch):
        # Chang'e 3: Horizons designates it differently from SATCAT, so only
        # the registry's own HORIZONS-SYNTH key matches.
        self._satcat(tmp_path, [("2013-070A", "EA")])
        self._registry(monkeypatch, {114270209: (None, -139459)})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [
            (-139459, "Chang'e 3", "2013-070A")
        ]
        assert index.earth_orbit_excludes(candidates) == set()

    def test_keeps_a_heliocentric_probe(self, tmp_path, monkeypatch):
        self._satcat(tmp_path, [("1977-076A", "SU")])
        self._registry(monkeypatch, {})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [
            (-32, "Voyager 2", "1977-076A")
        ]
        assert index.earth_orbit_excludes(candidates) == set()

    def test_keeps_the_earth_lagrange_and_barycentre_centres(
        self, tmp_path, monkeypatch
    ):
        # Where a departing craft's catalogue entry ends up; not Earth orbit.
        self._satcat(tmp_path, [("1995-065A", "EL1"), ("2025-010A", "EM")])
        self._registry(monkeypatch, {})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [
            (-21, "SOHO", "1995-065A"),
            (-2711, "Blue Ghost 1", "2025-010A"),
        ]
        assert index.earth_orbit_excludes(candidates) == set()

    def test_keeps_a_candidate_with_no_catalogue_row(self, tmp_path, monkeypatch):
        self._satcat(tmp_path, [])
        self._registry(monkeypatch, {})
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        candidates: list[tuple[int, str, str | None]] = [
            (-98, "New Horizons", None),
            (-121, "Ramses", "2029-000A"),
        ]
        assert index.earth_orbit_excludes(candidates) == set()

    def test_missing_satcat_keeps_everything(self, tmp_path, monkeypatch):
        monkeypatch.setattr(index, "SOURCES_POSITION_DIR", tmp_path)
        assert index.earth_orbit_excludes([(-116609, "Mir", "1986-017A")]) == set()


class TestStripKindQualifier:
    """Horizons' "(spacecraft)" tag, whole or cut off by the column width."""

    def test_drops_the_whole_tag(self):
        assert index.strip_kind_qualifier("Mariner 2 (spacecraft)") == "Mariner 2"

    def test_ignores_case(self):
        assert index.strip_kind_qualifier("ICPS (Spacecraft)") == "ICPS"

    def test_drops_a_bracket_the_column_cut(self):
        for name, expected in (
            ("Herschel Space Observatory (spacecr", "Herschel Space Observatory"),
            ("Carruthers Geocorona Observatory (s", "Carruthers Geocorona Observatory"),
            ("Chandrayaan-2 (ORBITER) (spacecraft", "Chandrayaan-2 (ORBITER)"),
            # Not the kind tag, but half a word is no more a name than half a tag.
            ("Kepler Booster (Third Stag", "Kepler Booster"),
        ):
            assert index.strip_kind_qualifier(name) == expected

    def test_keeps_a_closed_bracket_that_says_something(self):
        # (ORBITER) is the only thing telling the two Chandrayaan-2 craft apart.
        for name in (
            "Stardust (SRC)",
            "Lunar Prospector (LP)",
            "Chandrayaan-2 (ORBITER)",
            "Kepler Booster (Third Stage)",
            "CONTOUR-C (SPACECRAFT FRAGMENT)",
        ):
            assert index.strip_kind_qualifier(name) == name

    def test_keeps_a_name_with_no_bracket(self):
        assert index.strip_kind_qualifier("New Horizons") == "New Horizons"


class TestWriteIndex:
    """The synth index rewrite and the entries other providers own."""

    def test_keeps_other_providers_entries(self, tmp_path, monkeypatch):
        """An extrap entry survives the rewrite, while a stale synth entry and one
        whose file is gone do not."""
        monkeypatch.setattr(index, "SYNTH_KERNELS_DIR", tmp_path)
        monkeypatch.setattr(index, "SYNTH_CACHE_ROOT", tmp_path / "cache")
        monkeypatch.setattr(index, "spk_coverage", lambda _p, _n: [(0.0, 1.0)])
        for name in ("-6.bsp", "-6-extrap.bsp"):
            (tmp_path / name).write_bytes(b"x")
        extrap = {
            "name": "-6-extrap.bsp",
            "propagation": {"state_hash": "abc"},
            "size_bytes": 1,
            "targets": [-6],
        }
        old = {
            "files": [
                {"name": "-5.bsp", "targets": [-5]},
                extrap,
                {"name": "-7-extrap.bsp", "targets": [-7]},
            ],
        }
        (tmp_path / "_index.json").write_text(json.dumps(old))

        index._write_index({-6: "Craft"})

        idx = json.loads((tmp_path / "_index.json").read_text())
        assert [f["name"] for f in idx["files"]] == ["-6-extrap.bsp", "-6.bsp"]
        assert idx["files"][0] == extrap
        assert idx["targets"] == {"-6": ["-6-extrap.bsp", "-6.bsp"]}


class TestMergeWindows:
    def test_same_step_overlaps_join(self):
        windows = [("2020-01-01", "2020-02-01", 60), ("2020-01-20", "2020-03-01", 60)]
        assert refine._merge_windows(windows) == [("2020-01-01", "2020-03-01", 60)]

    def test_identical_windows_collapse(self):
        w = ("2020-01-01", "2020-02-01", 15)
        assert refine._merge_windows([w, w]) == [w]

    def test_window_inside_a_finer_one_goes(self):
        windows = [("2020-01-01", "2020-03-01", 5), ("2020-01-20", "2020-02-01", 15)]
        assert refine._merge_windows(windows) == [windows[0]]

    def test_different_steps_stay_apart(self):
        windows = [("2020-01-01", "2020-02-01", 60), ("2020-01-20", "2020-03-01", 15)]
        assert refine._merge_windows(windows) == windows


class TestSmallBodyTables:
    """Small bodies are placed inside their own kernels, under their table ids."""

    @pytest.fixture(autouse=True)
    def _spice(self):
        from space_map_data.utils.paths import DERIVED_POSITION_DIR

        if not (DERIVED_POSITION_DIR / "tables" / "gm.csv").exists():
            pytest.skip("position tables not downloaded")
        paths = refine._furnish_planets()
        yield
        import spiceypy

        for p in paths:
            spiceypy.unload(str(p))

    def test_comet_and_spk_numbered_asteroid_get_a_hill_radius(self):
        hill, gm, radius = refine.compute_small_body_tables(
            refine.small_body_coverage(refine.small_body_kernels())
        )
        # 67P's kernel (upper-case .BSP) covers 2014-2017 only; Didymos is
        # listed by SPK id 20065803, tabled as 2065803.
        for naif in (1000012, 20065803, 2000001):
            assert hill[naif] > 0
            assert gm[naif] > 0
            assert radius[naif] > 0


def _rows(start_jd: float, n: int, step_days: float) -> str:
    lines = [
        f"{start_jd + i * step_days:.9f}, A.D. x, 1.0, 2.0, 3.0, 0.1, 0.2, 0.3,"
        for i in range(n)
    ]
    return "$$SOE\n" + "\n".join(lines) + "\n$$EOE\n"


class TestFetchOneCache:
    """Window reuse, slicing, refetch of holes, and when files are deleted."""

    _JD_2020 = 2458849.5  # 2020-01-01 00:00

    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        from space_map_data.download.providers.spice.synth import cache

        monkeypatch.setattr(cache, "SYNTH_CACHE_ROOT", tmp_path)
        monkeypatch.setattr(
            cache,
            "fetch_obj_data",
            lambda _c, _n: horizons_api.HorizonsObj(name="Craft", revised="R1", raw=""),
        )
        fetched: list[tuple[str, str, str]] = []

        def fake_fetch(_c, _n, ws, we, step):
            fetched.append((ws, we, step))
            days = (np.datetime64(we) - np.datetime64(ws)).astype(int)
            per_day = 24 if step == "1 h" else 1440 // int(step.split()[0])
            return _rows(
                self._JD_2020
                + (np.datetime64(ws) - np.datetime64("2020-01-01")).astype(int),
                days * per_day + 1,
                1 / per_day,
            )

        monkeypatch.setattr(cache, "_fetch_vectors_chunked", fake_fetch)
        plan: list[tuple[str, str, int]] = []
        monkeypatch.setattr(
            cache,
            "plan_refinement",
            lambda _n, _runs, tag, *_a, **_k: [
                w for w in plan if w[2] < refine.step_min_of_tag(tag)
            ],
        )
        d = tmp_path / "-1"
        d.mkdir()
        (d / "coarse.csv").write_text(_rows(self._JD_2020, 10, 7))
        return cache, d, fetched, plan

    def _meta(self, d, refined):
        import orjson

        (d / "meta.json").write_bytes(
            orjson.dumps(
                {
                    "revised": "R1",
                    "window_start": "2020-01-01",
                    "window_end": "2020-03-11",
                    "coarse": {"file": "coarse.csv", "cadence": "7d", "count": 10},
                    "refined": refined,
                }
            )
        )

    def _entry(self, d, ws, we, tag, count):
        fn = f"refine_{ws}_{we}_{tag}.csv"
        start = self._JD_2020 + (
            np.datetime64(ws) - np.datetime64("2020-01-01")
        ).astype(int)
        (d / fn).write_text(_rows(start, count, 1 / 24))
        return {"start": ws, "end": we, "cadence": tag, "file": fn, "count": count}

    def test_complete_window_is_reused(self, env):
        cache, d, fetched, plan = env
        self._meta(d, [self._entry(d, "2020-01-02", "2020-01-05", "1h", 73)])
        plan.append(("2020-01-02", "2020-01-05", 60))
        cache.fetch_one(MagicMock(), -1)
        assert fetched == []

    def test_flyby_found_in_the_hourly_samples_gets_its_own_window(
        self, env, monkeypatch
    ):
        cache, d, fetched, _plan = env
        self._meta(d, [])
        flyby = ("2020-01-03", "2020-01-04", 5)

        def fake_plan(_n, runs, tag, *_a, **_k):
            if tag == "7d":
                return [("2020-01-02", "2020-01-05", 60)]
            assert len(runs) == 1 and len(runs[0]) == 73
            return [flyby]

        monkeypatch.setattr(cache, "plan_refinement", fake_plan)
        meta = cache.fetch_one(MagicMock(), -1)
        assert fetched == [
            ("2020-01-02", "2020-01-05", "1 h"),
            ("2020-01-03", "2020-01-04", "5 m"),
        ]
        assert [r["cadence"] for r in meta["refined"]] == ["1h", "5m"]
        fetched.clear()
        cache.fetch_one(MagicMock(), -1)
        assert fetched == []

    def test_window_with_a_hole_is_fetched_again(self, env):
        cache, d, fetched, plan = env
        self._meta(d, [self._entry(d, "2020-01-02", "2020-01-05", "1h", 40)])
        plan.append(("2020-01-02", "2020-01-05", 60))
        meta = cache.fetch_one(MagicMock(), -1)
        assert fetched == [("2020-01-02", "2020-01-05", "1 h")]
        assert meta["refined"][0]["count"] == 73

    def test_cut_window_is_sliced_and_the_old_file_goes(self, env):
        cache, d, fetched, plan = env
        old = self._entry(d, "2020-01-02", "2020-01-10", "1h", 193)
        self._meta(d, [old])
        plan.append(("2020-01-03", "2020-01-06", 60))
        meta = cache.fetch_one(MagicMock(), -1)
        assert fetched == []
        assert meta["refined"][0]["count"] == 73
        assert not (d / old["file"]).exists()
        assert (d / meta["refined"][0]["file"]).exists()

    def test_failed_fetch_leaves_meta_and_files(self, env, monkeypatch):
        cache, d, _fetched, plan = env
        old = self._entry(d, "2020-01-02", "2020-01-05", "1h", 73)
        self._meta(d, [old])
        before = (d / "meta.json").read_bytes()
        plan.append(("2020-01-02", "2020-01-05", 15))

        def boom(*_a):
            raise RuntimeError("refused")

        monkeypatch.setattr(cache, "_fetch_vectors_chunked", boom)
        with pytest.raises(RuntimeError):
            cache.fetch_one(MagicMock(), -1)
        assert (d / "meta.json").read_bytes() == before
        assert (d / old["file"]).exists()

    def test_window_left_by_an_interrupted_run_is_kept(self, env):
        cache, d, fetched, plan = env
        self._meta(d, [])
        orphan = self._entry(d, "2020-01-02", "2020-01-05", "1h", 73)
        plan.append(("2020-01-02", "2020-01-05", 60))
        meta = cache.fetch_one(MagicMock(), -1)
        assert fetched == []
        assert meta["refined"][0]["file"] == orphan["file"]
