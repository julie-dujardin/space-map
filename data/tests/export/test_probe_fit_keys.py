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


def _write_spk(path: Path, segments: list[tuple[int, float, float]]) -> None:
    handle = spiceypy.spkopn(str(path), "test", 0)
    for body, lo, hi in segments:
        epochs = np.linspace(lo, hi, 4)
        states = [[7000.0, 0.0, 0.0, 0.0, 7.5, 0.0]] * len(epochs)
        spiceypy.spkw05(
            handle, body, 399, "J2000", lo, hi, "seg", 398600.4, 4, states, epochs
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
