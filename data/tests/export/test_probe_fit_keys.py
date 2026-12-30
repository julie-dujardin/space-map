"""Tests for which inputs key the fit of one probe chunk."""

import dataclasses
from pathlib import Path

import numpy as np
import pytest
import spiceypy

from space_map_data.export.position.probes import fit, kernels, sidecar
from space_map_data.export.position.probes.plan import ChunkContribution, ProbePlan
from space_map_data.export.position.probes.sizing import truth_reach_s
from space_map_data.probes.zones import ZONES_BY_KEY
from space_map_data.utils.time import S_PER_DAY, jd_to_et

_PROBE = 90857472
_START_JD = 2433282.5
_ANCHOR = jd_to_et(_START_JD)
_MARS = ZONES_BY_KEY["mars"]
_CHUNK_S = _MARS.chunk_days * S_PER_DAY
_REACH = truth_reach_s(_MARS.kepler_subchunk_days * S_PER_DAY)
_CHUNKS = (10, 11, 12, 20)


def _chunk_start(chunk_idx: int) -> float:
    return _ANCHOR + chunk_idx * _CHUNK_S


def _plan(naif_id: int, kernel_paths: list[Path]) -> ProbePlan:
    plan = ProbePlan(probe_id=_PROBE, naif_id=naif_id, kernels=kernel_paths)
    for c in _CHUNKS:
        plan.contributions.append(
            ChunkContribution("mars", c, _chunk_start(c), _chunk_start(c + 1))
        )
    return plan


def _sigs(plans: list[ProbePlan], root: Path, canonical: int = -74) -> dict:
    return fit.expected_fit_sigs(plans, root, {}, _START_JD, {_PROBE: canonical})


def _kernels(sigs: dict, chunk_idx: int) -> list[list[str]]:
    sig = sigs[(_PROBE, "mars", chunk_idx)]
    return [[k["path"] for k in p["kernels"]] for p in sig["plans"]]


@pytest.fixture(autouse=True)
def _no_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sidecar, "events_files_hash", lambda: "events")


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    out = {}
    for name in ("all.bsp", "late.bsp", "edge.bsp", "early.bsp"):
        out[name] = tmp_path / name
        out[name].write_bytes(name.encode())
    return out


def _mro(start: float, end: float) -> tuple[int, int, float, float]:
    return (-74, 499, start, end)


class TestKernelsByChunk:
    """A chunk lists the kernels with a segment in its span widened by the reach."""

    def test_a_kernel_keys_only_the_chunks_it_reaches(
        self, files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        segments = {
            files["all.bsp"]: None,
            files["late.bsp"]: [_mro(_chunk_start(20) + 5.0, _chunk_start(20) + 9.0)],
            # Ends where the reach of chunk 12 starts, and one second before.
            files["edge.bsp"]: [_mro(_chunk_start(0), _chunk_start(12) - _REACH)],
            files["early.bsp"]: [_mro(_chunk_start(0), _chunk_start(12) - _REACH - 1)],
        }
        monkeypatch.setattr(fit, "spk_segments", lambda paths: segments)
        root = files["all.bsp"].parent
        sigs = _sigs([_plan(-74, list(files.values()))], root)
        assert _kernels(sigs, 11) == [["all.bsp", "edge.bsp", "early.bsp"]]
        assert _kernels(sigs, 12) == [["all.bsp", "edge.bsp"]]
        assert _kernels(sigs, 20) == [["all.bsp", "late.bsp"]]

    def test_a_kernel_change_moves_only_the_chunks_it_reaches(
        self, files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        segments = {
            files["all.bsp"]: [_mro(_chunk_start(0), _chunk_start(13))],
            files["late.bsp"]: [_mro(_chunk_start(20), _chunk_start(21))],
            files["edge.bsp"]: [],
            files["early.bsp"]: [],
        }
        monkeypatch.setattr(fit, "spk_segments", lambda paths: segments)
        root = files["all.bsp"].parent
        plans = [_plan(-74, list(files.values()))]
        before = _sigs(plans, root)
        files["late.bsp"].write_bytes(b"revised")
        after = _sigs(plans, root)
        changed = {key[2] for key in before if before[key] != after[key]}
        assert changed == {20}

    def test_only_bodies_the_fit_reads_count(
        self, files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A site the craft never moves relative to is out; its own chain and
        every natural body are in."""
        always = (_chunk_start(0), _chunk_start(100))
        late = (_chunk_start(20), _chunk_start(21))
        segments = {
            files["all.bsp"]: [(-74501, 499, *always)],
            files["late.bsp"]: [(-74, -74900, *late), (-74900, 499, *always)],
            files["edge.bsp"]: [(499, 4, *always)],
            files["early.bsp"]: [(-75, 499, *always)],
        }
        monkeypatch.setattr(fit, "spk_segments", lambda paths: segments)
        root = files["all.bsp"].parent
        sigs = _sigs([_plan(-74, list(files.values()))], root)
        assert _kernels(sigs, 10) == [["late.bsp", "edge.bsp"]]


class TestClassifyInputs:
    """The classify output on a chunk and the plan order key the chunk."""

    def test_a_moved_contribution_refits_only_its_chunk(
        self, files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(fit, "spk_segments", lambda paths: {})
        root = files["all.bsp"].parent
        plan = _plan(-74, [])
        before = _sigs([plan], root)
        plan.contributions[1] = dataclasses.replace(
            plan.contributions[1], c_start_et=plan.contributions[1].c_start_et + 60.0
        )
        after = _sigs([plan], root)
        changed = {key[2] for key in before if before[key] != after[key]}
        assert changed == {11}

    def test_the_claim_order_keys_every_chunk_both_plans_reach(
        self, files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(fit, "spk_segments", lambda paths: {})
        root = files["all.bsp"].parent
        plans = [_plan(-74, [files["all.bsp"]]), _plan(-75, [files["late.bsp"]])]
        mro_first = _sigs(plans, root, canonical=-74)
        other_first = _sigs(plans, root, canonical=-75)
        assert [p["naif_id"] for p in mro_first[(_PROBE, "mars", 10)]["plans"]] == [
            -74,
            -75,
        ]
        assert all(mro_first[k] != other_first[k] for k in mro_first)


def _write_spk(
    path: Path,
    segments: list[tuple[int, float, float]],
    name: str = "seg",
    radius_km: float = 7000.0,
) -> None:
    path.parent.mkdir(exist_ok=True)
    handle = spiceypy.spkopn(str(path), "test", 0)
    for body, lo, hi in segments:
        epochs = np.linspace(lo, hi, 4)
        states = [[radius_km, 0.0, 0.0, 0.0, 7.5, 0.0]] * len(epochs)
        spiceypy.spkw05(
            handle, body, 399, "J2000", lo, hi, name, 398600.4, 4, states, epochs
        )
    spiceypy.spkcls(handle)


class TestSpkSegments:
    """The spans of a kernel per body and center, read once per content stamp."""

    def test_spans_merge_per_body(self, tmp_path: Path) -> None:
        path = tmp_path / "k.bsp"
        _write_spk(path, [(-1, 0.0, 100.0), (-2, 50.0, 200.0), (-1, 80.0, 150.0)])
        assert kernels.spk_segments([path]) == {
            path: [(-2, 399, 50.0, 200.0), (-1, 399, 0.0, 150.0)]
        }

    def test_a_known_stamp_reads_no_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "k.bsp"
        _write_spk(path, [(-1, 0.0, 100.0)])
        kernels.spk_segments([path])
        monkeypatch.setattr(kernels, "_read_spk_segments", lambda _path: None)
        assert kernels.spk_segments([path]) == {path: [(-1, 399, 0.0, 100.0)]}

    def test_a_file_spice_cannot_read_has_no_segments(self, tmp_path: Path) -> None:
        path = tmp_path / "k.bsp"
        path.write_bytes(b"not a kernel")
        assert kernels.spk_segments([path, tmp_path / "gone.bsp"]) == {
            path: None,
            tmp_path / "gone.bsp": None,
        }


class TestReissuedKernel:
    """A `MISSION_LATEST_ONLY` kernel keys a chunk on the segments it reads."""

    def _reissue_changes(self, root: Path, mission: str) -> set[int]:
        """The chunks a new issue moves: it repeats the arc over chunks 10 to
        12, under a new file and segment name, and revises chunk 20."""
        flown = (-74, _chunk_start(0), _chunk_start(15))
        old, new = root / mission / "k_01.bsp", root / mission / "k_02.bsp"
        _write_spk(old, [flown, (-74, _chunk_start(15), _chunk_start(30))], "issue 1")
        _write_spk(new, [flown, (-74, _chunk_start(15), _chunk_start(31))], "issue 2")
        before = _sigs([_plan(-74, [old])], root)
        after = _sigs([_plan(-74, [new])], root)
        return {key[2] for key in before if before[key] != after[key]}

    def test_a_new_issue_refits_only_the_arc_it_revises(self, tmp_path: Path) -> None:
        assert self._reissue_changes(tmp_path, "EUCLID") == {20}

    def test_a_kernel_of_any_other_mission_keys_on_its_file(
        self, tmp_path: Path
    ) -> None:
        assert self._reissue_changes(tmp_path, "MRO") == set(_CHUNKS)

    def test_the_data_of_a_segment_keys_it(self, tmp_path: Path) -> None:
        a, b = tmp_path / "a.bsp", tmp_path / "b.bsp"
        _write_spk(a, [(-1, 0.0, 100.0)])
        _write_spk(b, [(-1, 0.0, 100.0)], radius_km=7000.001)
        digests = [kernels.segment_digests(p) for p in (a, b)]
        assert digests[0] != digests[1]

    def test_a_file_spice_cannot_read_has_no_digests(self, tmp_path: Path) -> None:
        path = tmp_path / "k.bsp"
        path.write_bytes(b"not a kernel")
        assert kernels.segment_digests(path) is None


class TestDenseKernel:
    """A kernel with too many segments is cut to the spans a task reads."""

    _BODY = -999

    def _spk(self, path: Path) -> Path:
        """Ten 100 s segments, then one that overrides the fourth."""
        _write_spk(path, [(self._BODY, i * 100.0, (i + 1) * 100.0) for i in range(10)])
        handle = spiceypy.spkopa(str(path))
        states = [[9000.0, 0.0, 0.0, 0.0, 6.5, 0.0]] * 2
        spiceypy.spkw05(
            handle,
            self._BODY,
            399,
            "J2000",
            300.0,
            400.0,
            "late",
            398600.4,
            2,
            states,
            [300.0, 400.0],
        )
        spiceypy.spkcls(handle)
        return path

    def _states(self, path: Path, ets: list[float]) -> list[list[float]]:
        spiceypy.furnsh(str(path))
        try:
            return [
                list(spiceypy.spkgeo(self._BODY, et, "J2000", 399)[0]) for et in ets
            ]
        finally:
            spiceypy.unload(str(path))

    def test_a_cut_gives_the_same_states(self, tmp_path: Path) -> None:
        path, cut = self._spk(tmp_path / "k.bsp"), tmp_path / "cut.bsp"
        assert kernels.write_spk_windows(path, [(310.0, 350.0), (720.0, 730.0)], cut)
        digests = kernels.segment_digests(path)
        assert digests is not None
        assert kernels.segment_digests(cut) == [digests[3], digests[7], digests[10]]
        ets = [310.0, 333.3, 350.0, 720.0, 730.0]
        assert self._states(cut, ets) == self._states(path, ets)

    def test_no_file_where_the_kernel_has_nothing(self, tmp_path: Path) -> None:
        path, cut = self._spk(tmp_path / "k.bsp"), tmp_path / "cut.bsp"
        assert not kernels.write_spk_windows(path, [(5000.0, 6000.0)], cut)
        assert not cut.exists()

    def test_dense_is_over_the_limit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path, bad = self._spk(tmp_path / "k.bsp"), tmp_path / "bad.bsp"
        bad.write_bytes(b"not a kernel")
        monkeypatch.setattr(kernels, "_DENSE_SEGMENTS", 11)
        assert kernels.dense_kernels([path, bad]) == set()
        monkeypatch.setattr(kernels, "_DENSE_SEGMENTS", 10)
        assert kernels.dense_kernels([path, bad]) == {path}

    def test_a_task_furnishes_the_cut_of_its_own_chunks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dense, light = tmp_path / "dense.bsp", tmp_path / "light.bsp"
        arcs = [(-74, _chunk_start(c), _chunk_start(c + 1)) for c in range(8, 23)]
        _write_spk(dense, arcs)
        monkeypatch.setitem(fit._worker_ctx, "dense", {dense})
        monkeypatch.setitem(fit._worker_ctx, "window_dir", str(tmp_path))
        cut, other = fit._cut_dense(_plan(-74, [dense, light]), {("mars", 20)})
        assert other == str(light)
        spans = kernels.segment_digests(Path(cut))
        assert spans is not None
        assert spans[0].start_et <= _chunk_start(20) - _REACH
        assert spans[-1].end_et >= _chunk_start(21) + _REACH
        assert len(spans) < len(arcs)
