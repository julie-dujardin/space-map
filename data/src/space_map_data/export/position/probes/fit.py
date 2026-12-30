"""Pass 2 of the probes exporter: per-probe fit cache + chunk dirty check.

Two sub-passes:

  * ``stale_fits`` + ``build_fits`` — per-probe granularity. Each (probe,
    zone, chunk) contribution gets a signature over just the inputs its fit
    reads (the probe's classify output there, the kernels with a segment
    near the chunk, the zone/candidates/events hashes). A cache match skips
    the expensive ``size_chunk``/``fit_landed_chunk`` work; a miss
    re-furnishes, re-fits, and saves the result.

  * ``decide_dirty_chunks`` + ``collect_for_repack`` — chunk granularity.
    The chunk sidecar records each contributing probe's fit-signature hash;
    a mismatch means loading every contributing probe's cached fit for the
    write pass.

This split decouples "a probe's inputs changed" from "this chunk needs
rewriting": a kernel edit on Voyager 2 only re-fits Voyager 2, even when its
interplanetary chunks are shared with Voyager 1, Pioneer, etc.
"""

import dataclasses
import hashlib
import json
import logging
import math
import multiprocessing
import tempfile
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import spiceypy
from tqdm import tqdm

from space_map_data.download.providers.spice.probes.mission_patterns import (
    MISSION_LATEST_ONLY,
)
from space_map_data.export.position.probes import fit_cache, sidecar
from space_map_data.export.position.probes.kernels import (
    SegmentDigest,
    Segments,
    dense_kernels,
    segment_digests,
    spk_segments,
    write_spk_windows,
)
from space_map_data.export.position.probes.landed import (
    fit_landed_chunk,
    sited_landed_chunk,
)
from space_map_data.export.position.probes.plan import (
    ChunkContribution,
    ChunkProbeRecord,
    ProbeMeta,
    ProbePlan,
)
from space_map_data.export.position.probes.sizing import size_chunk, truth_reach_s
from space_map_data.probes.fit_centers import (
    FitCenterCandidate,
    detect_fit_center,
    detect_nearest_center,
    fit_center_header_fields,
)
from space_map_data.probes.small_bodies import SMALL_BODY_ZONE_RADIUS_KM
from space_map_data.probes.zones import INTERPLANETARY, SMALL_BODIES, ZONES_BY_KEY
from space_map_data.utils.spk import merge_intervals
from space_map_data.utils.time import S_PER_DAY, jd_to_et

logger = logging.getLogger(__name__)


def _clip_system_intervals(
    intervals: list[tuple[float, float, int]],
    chunk_start_et: float,
    chunk_end_et: float,
) -> list[tuple[float, float, int]]:
    """Intersect each interval with `[chunk_start_et, chunk_end_et)`, dropping
    any that fall entirely outside."""
    out: list[tuple[float, float, int]] = []
    for s, e, sn in intervals:
        cs = max(chunk_start_et, s)
        ce = min(chunk_end_et, e)
        if ce > cs:
            out.append((cs, ce, sn))
    return out


def _claim_order(
    plans_for_probe: list[ProbePlan], canonical_naif: int | None
) -> list[ProbePlan]:
    """The order a probe's plans claim a (zone, chunk) in; see `build_fits`."""
    return sorted(
        plans_for_probe,
        key=lambda p: (
            p.naif_id != canonical_naif,
            str(p.kernels[0]) if p.kernels else "",
        ),
    )


def _read_craft(
    plan: ProbePlan, segments: dict[Path, Segments | None]
) -> set[int] | None:
    """The spacecraft and sites the fit of `plan` can read: the centre chain
    of its NAIF. None for all of them. Every natural body is read as well."""
    rows_by_kernel = [segments.get(k) for k in plan.kernels]
    # An unreadable kernel can extend the chain to any body.
    if any(rows is None for rows in rows_by_kernel):
        return None
    chain = {plan.naif_id}
    grew = True
    while grew:
        grew = False
        for rows in rows_by_kernel:
            for body, center, _, _ in rows or []:
                if body in chain and center < 0 and center not in chain:
                    chain.add(center)
                    grew = True
    return chain


def _is_read(body: int, craft: set[int] | None) -> bool:
    return body >= 0 or craft is None or body in craft


def _read_spans(
    plan: ProbePlan, segments: dict[Path, Segments | None]
) -> list[list[tuple[float, float]] | None]:
    """Per kernel of `plan`, the spans of its segments the fit can read. None
    where the kernel is unreadable."""
    rows_by_kernel = [segments.get(k) for k in plan.kernels]
    craft = _read_craft(plan, segments)
    return [
        None
        if rows is None
        else merge_intervals(
            [(s, e) for body, _, s, e in rows if _is_read(body, craft)]
        )
        for rows in rows_by_kernel
    ]


def _kernels_by_key(
    plan: ProbePlan,
    segments: dict[Path, Segments | None],
    keys: list[tuple[str, int]],
    anchor_et: float,
) -> dict[tuple[str, int], list[int]]:
    """Indexes into `plan.kernels` of those with a segment the fit of each of
    `keys` reads: in its chunk widened by `truth_reach_s`."""
    kernel_spans = _read_spans(plan, segments)
    out: dict[tuple[str, int], set[int]] = defaultdict(set)
    chunks_by_zone: dict[str, list[int]] = defaultdict(list)
    for zone_key, chunk_idx in keys:
        chunks_by_zone[zone_key].append(chunk_idx)
    for zone_key, chunks in chunks_by_zone.items():
        chunks.sort()
        zone = ZONES_BY_KEY[zone_key]
        chunk_s = zone.chunk_days * S_PER_DAY
        reach = truth_reach_s(zone.kepler_subchunk_days * S_PER_DAY)
        for i, spans in enumerate(kernel_spans):
            if spans is None:
                for c in chunks:
                    out[(zone_key, c)].add(i)
                continue
            for start, end in spans:
                # Bisect on a chunk either side, then test exactly.
                lo = math.floor((start - reach - anchor_et) / chunk_s) - 1
                hi = math.floor((end + reach - anchor_et) / chunk_s) + 1
                for c in chunks[bisect_left(chunks, lo) : bisect_right(chunks, hi)]:
                    chunk_start = anchor_et + c * chunk_s
                    if start <= chunk_start + chunk_s + reach and (
                        end >= chunk_start - reach
                    ):
                        out[(zone_key, c)].add(i)
    return {key: sorted(idx) for key, idx in out.items()}


def _reissue_entry(
    digests: list[SegmentDigest],
    craft: set[int] | None,
    zone_key: str,
    chunk_idx: int,
    anchor_et: float,
) -> dict:
    """What the fit of one chunk reads of a kernel that each issue replaces
    whole. The file name is not in it, so an arc the next issue repeats keeps
    its fits."""
    zone = ZONES_BY_KEY[zone_key]
    chunk_s = zone.chunk_days * S_PER_DAY
    reach = truth_reach_s(zone.kepler_subchunk_days * S_PER_DAY)
    lo = anchor_et + chunk_idx * chunk_s - reach
    hi = anchor_et + (chunk_idx + 1) * chunk_s + reach
    h = hashlib.sha256()
    for seg in digests:
        if seg.start_et <= hi and seg.end_et >= lo and _is_read(seg.body, craft):
            h.update(seg.digest)
    return {"segments": h.hexdigest()[:32]}


def _classify_hash(
    contributions: list[ChunkContribution],
    system_intervals: list[tuple[float, float, int]],
) -> str:
    """Hash of the classify output that the fit of one chunk reads. A kernel
    change can move it in chunks the kernel does not reach."""
    payload = json.dumps(
        [[dataclasses.astuple(c) for c in contributions], system_intervals]
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def expected_fit_sigs(
    plans: list[ProbePlan],
    download_dir: Path,
    candidates_hash_by_zone: dict[str, str],
    start_jd: float,
    canonical_naif_by_probe_id: dict[int, int],
) -> dict[tuple[int, str, int], dict]:
    """Build the expected per-(probe, zone, chunk) signature for every
    contribution in `plans` — see `fit_cache.build_fit_signature`.

    The signature's `plans` holds one entry per plan of the probe on the
    chunk, in claim order. An entry has the NAIF the plan fits, a hash of its
    classify output on the chunk, and the kernels with a segment in the span
    the fit reads. A kernel with no segment in that span does not change the
    signature. A kernel of a `MISSION_LATEST_ONLY` mission is keyed on the
    segments in that span, any other on the stamp of its file.
    """
    events_hash = sidecar.events_files_hash()
    anchor_et = jd_to_et(start_jd)
    paths = list(dict.fromkeys(k for p in plans for k in p.kernels))
    segments = spk_segments(paths)
    kernel_entries = {k: sidecar.kernel_entry(k, download_dir) for k in paths}
    reissued = {
        k: digests
        for k in paths
        if k.parent.name in MISSION_LATEST_ONLY
        and (digests := segment_digests(k)) is not None
    }
    plans_by_probe: dict[int, list[ProbePlan]] = defaultdict(list)
    for p in plans:
        plans_by_probe[p.probe_id].append(p)
    cut_windows: dict[tuple[int, str, int], tuple[float, float]] = {
        (p.probe_id, *key): window
        for p in plans
        for key, window in p.cut_chunks.items()
    }

    sigs: dict[tuple[int, str, int], dict] = {}
    for probe_id, probe_plans in plans_by_probe.items():
        plan_entries: dict[tuple[str, int], list[dict]] = defaultdict(list)
        kinds: dict[tuple[str, int], set[str]] = defaultdict(set)
        for plan in _claim_order(probe_plans, canonical_naif_by_probe_id.get(probe_id)):
            by_key: dict[tuple[str, int], list[ChunkContribution]] = defaultdict(list)
            for c in plan.contributions:
                by_key[(c.zone_key, c.chunk_idx)].append(c)
                kinds[(c.zone_key, c.chunk_idx)].add(c.kind)
            reaching = _kernels_by_key(plan, segments, list(by_key), anchor_et)
            craft = _read_craft(plan, segments)
            for key, contributions in by_key.items():
                zone_key, chunk_idx = key
                intervals: list[tuple[float, float, int]] = []
                if zone_key == INTERPLANETARY.key:
                    chunk_s = ZONES_BY_KEY[zone_key].chunk_days * S_PER_DAY
                    chunk_start = anchor_et + chunk_idx * chunk_s
                    intervals = _clip_system_intervals(
                        plan.system_intervals, chunk_start, chunk_start + chunk_s
                    )
                plan_entries[key].append(
                    {
                        "naif_id": plan.naif_id,
                        "kernels": [
                            _reissue_entry(reissued[k], craft, *key, anchor_et)
                            if k in reissued
                            else kernel_entries[k]
                            for k in (plan.kernels[i] for i in reaching.get(key, []))
                        ],
                        "classify": _classify_hash(contributions, intervals),
                    }
                )
        for (zone_key, chunk_idx), entries in plan_entries.items():
            sigs[(probe_id, zone_key, chunk_idx)] = fit_cache.build_fit_signature(
                zone=ZONES_BY_KEY[zone_key],
                plans=entries,
                candidates_hash=candidates_hash_by_zone.get(zone_key, ""),
                events_hash=events_hash,
                has_flying="flying" in kinds[(zone_key, chunk_idx)],
                has_landed="landed" in kinds[(zone_key, chunk_idx)],
                flight_window=cut_windows.get((probe_id, zone_key, chunk_idx)),
            )
    return sigs


def stale_fits(
    expected_sigs: dict[tuple[int, str, int], dict],
) -> dict[tuple[int, str, int], dict]:
    """Subset of `expected_sigs` whose on-disk cache signature doesn't match.
    These are the (probe, zone, chunk) tuples that need re-fitting."""
    return {
        key: sig
        for key, sig in expected_sigs.items()
        if not fit_cache.is_cached(*key, sig)
    }


# (zone, chunk) keys per worker task. Small: one key of a low lunar orbiter
# takes ~40 s, and a big batch of them holds up the end of the pass. Workers
# keep a plan's kernels furnished between tasks, so most batches reload nothing.
_KEYS_PER_TASK = 4

_worker_ctx: dict = {}


def _fit_worker_init(
    lsk_pck_paths: list[str],
    generic_spk_paths: list[str],
    start_jd: float,
    candidates_by_zone: dict[str, list[FitCenterCandidate]],
    dense: set[Path],
    window_dir: str,
) -> None:
    for p in lsk_pck_paths:
        spiceypy.furnsh(p)
    _worker_ctx["generic"] = generic_spk_paths
    _worker_ctx["start_jd"] = start_jd
    _worker_ctx["candidates"] = candidates_by_zone
    _worker_ctx["dense"] = dense
    _worker_ctx["window_dir"] = window_dir


def _cut_dense(plan: ProbePlan, stale_keys: set[tuple[str, int]]) -> list[str]:
    """`plan.kernels`, with each dense one cut to the spans the fits of
    `stale_keys` read."""
    dense: set[Path] = _worker_ctx.get("dense", set())
    windows = []
    for c in plan.contributions:
        if (c.zone_key, c.chunk_idx) in stale_keys:
            sub_s = ZONES_BY_KEY[c.zone_key].kepler_subchunk_days * S_PER_DAY
            reach = truth_reach_s(sub_s)
            windows.append((c.c_start_et - reach, c.c_end_et + reach))
    out: list[str] = []
    for kernel in plan.kernels:
        if kernel in dense:
            cut = Path(tempfile.mkdtemp(dir=_worker_ctx["window_dir"])) / kernel.name
            if write_spk_windows(kernel, merge_intervals(windows), cut):
                out.append(str(cut))
        else:
            out.append(str(kernel))
    return out


def _furnish(paths: list[str]) -> None:
    """Make `paths`, in this order, the worker's furnished SPKs on top of the
    LSK/PCK. Kept loaded for the next task: furnishing a plan's few hundred
    kernels over NFS costs seconds, and tasks of one probe run back to back.
    """
    furnished: list[str] = _worker_ctx.setdefault("furnished", [])
    if furnished == paths:
        return
    while furnished:
        spiceypy.unload(furnished.pop())
    for p in paths:
        spiceypy.furnsh(p)
        furnished.append(p)


def _fit_worker(
    probe_id: int,
    plans_for_probe: list[ProbePlan],
    stale_keys: list[tuple[str, int]],
) -> tuple[
    int,
    dict[tuple[str, int], ChunkProbeRecord],
    dict[tuple[str, int], list[int]],
    list[str],
]:
    """Fit `stale_keys` for one probe. Returns the per-key records, the
    indexes (into `plans_for_probe`) of plans that contributed flying data
    per key, and warnings for the parent to log."""
    by_chunk, contributing, warnings = _fit_probe_keys(
        probe_id,
        plans_for_probe,
        set(stale_keys),
        _worker_ctx["generic"],
        _worker_ctx["start_jd"],
        _worker_ctx["candidates"],
    )
    return probe_id, by_chunk, contributing, warnings


def _fit_probe_keys(
    probe_id: int,
    plans_for_probe: list[ProbePlan],
    stale_keys: set[tuple[str, int]],
    generic_spk_paths: list[str],
    start_jd: float,
    candidates_by_zone: dict[str, list[FitCenterCandidate]],
) -> tuple[
    dict[tuple[str, int], ChunkProbeRecord],
    dict[tuple[str, int], list[int]],
    list[str],
]:
    """Fit every contribution of `plans_for_probe` whose key is stale.

    Every piece of cross-plan state here is keyed by (zone, chunk), so a
    probe's keys can be split across workers without changing the result:
    the fit center pinned per key, the first plan to claim a key's flying
    data, and the record the plans merge into.
    """
    by_chunk: dict[tuple[str, int], ChunkProbeRecord] = {}
    # None = small-bodies chunk with no matchable target; skip its
    # contributions instead of falling back to a Sun-relative fit.
    fit_center_naif_by_key: dict[tuple[str, int], int | None] = {}
    fit_center_fields_by_key: dict[tuple[str, int], tuple[int, int]] = {}
    # First plan to fit a (zone, chunk) claims it — see build_fits
    # docstring on multi-source dedupe.
    flying_owner_by_key: dict[tuple[str, int], int] = {}
    contributing: dict[tuple[str, int], list[int]] = defaultdict(list)
    warnings: list[str] = []

    for plan_idx, plan in enumerate(plans_for_probe):
        # Generic SPKs last, so they win over a mission kernel on a shared target.
        _furnish([*_cut_dense(plan, stale_keys), *generic_spk_paths])
        for c in plan.contributions:
            key = (c.zone_key, c.chunk_idx)
            if key not in stale_keys:
                continue
            if c.kind == "flying":
                owner = flying_owner_by_key.get(key)
                if owner is not None and owner != plan_idx:
                    continue
            zone = ZONES_BY_KEY[c.zone_key]
            chunk_start_et = (
                jd_to_et(start_jd) + c.chunk_idx * zone.chunk_days * S_PER_DAY
            )
            rec = by_chunk.get(key)
            if c.kind == "flying":
                sub_s = zone.kepler_subchunk_days * S_PER_DAY
                if key not in fit_center_naif_by_key:
                    if zone.key == SMALL_BODIES.key:
                        # Nearest-target attachment, and never the zone
                        # default: a Sun-relative record in this f32 zone
                        # would quantize at ~10 km, so a chunk with no
                        # matchable body is dropped.
                        chosen = detect_nearest_center(
                            candidates_by_zone.get(c.zone_key, []),
                            plan.naif_id,
                            c.c_start_et,
                            c.c_end_et,
                            SMALL_BODY_ZONE_RADIUS_KM,
                        )
                        if chosen is None:
                            warnings.append(
                                f"small-bodies chunk {key} for naif="
                                f"{plan.naif_id} has no matchable target; dropped"
                            )
                    else:
                        chosen = detect_fit_center(
                            candidates_by_zone.get(c.zone_key, []),
                            plan.naif_id,
                            c.c_start_et,
                            c.c_end_et,
                        )
                    center_naif = (
                        chosen.naif_id
                        if chosen is not None
                        else zone.fit_center_naif_id
                    )
                    center_id_value, center_id_type = fit_center_header_fields(chosen)
                    fit_center_naif_by_key[key] = (
                        None
                        if chosen is None and zone.key == SMALL_BODIES.key
                        else center_naif
                    )
                    fit_center_fields_by_key[key] = (
                        center_id_value,
                        center_id_type,
                    )
                    if fit_center_naif_by_key[key] is None:
                        continue
                else:
                    cached_center = fit_center_naif_by_key[key]
                    if cached_center is None:
                        continue
                    center_naif = cached_center
                    center_id_value, center_id_type = fit_center_fields_by_key[key]
                chunk_sizing = size_chunk(
                    plan.naif_id,
                    zone,
                    c.c_start_et,
                    c.c_end_et,
                    fit_center_naif_id=center_naif,
                )
                if not chunk_sizing.sub_chunks:
                    continue
                first_offset = round(
                    (chunk_sizing.sub_chunks[0].t_start_et - chunk_start_et) / sub_s
                )
                if rec is None:
                    rec = ChunkProbeRecord(probe_id=probe_id, first_offset=0)
                    by_chunk[key] = rec
                if not rec.flying:
                    # The record may come from a landed contribution of a
                    # plan sorted first, which knows no grid or center.
                    rec.first_offset = first_offset
                    rec.fit_center_id_value = center_id_value
                    rec.fit_center_id_type = center_id_type
                rec.flying.extend(chunk_sizing.sub_chunks)
                flying_owner_by_key.setdefault(key, plan_idx)
                if plan_idx not in contributing[key]:
                    contributing[key].append(plan_idx)
            elif c.kind == "landed":
                assert c.landed_body_id_value is not None
                assert c.landed_body_id_type is not None
                if c.site_lat_lng is not None:
                    landed_fit = sited_landed_chunk(
                        body_id_value=c.landed_body_id_value,
                        body_id_type=c.landed_body_id_type,
                        is_destroyed=c.landed_destroyed,
                        chunk_start_et=chunk_start_et,
                        c_start_et=c.c_start_et,
                        c_end_et=c.c_end_et,
                        site_lat_lng=c.site_lat_lng,
                        waypoints=c.waypoints,
                    )
                else:
                    landed_fit = fit_landed_chunk(
                        probe_naif_id=plan.naif_id,
                        body_naif_id=c.landed_body_id_value,
                        chunk_start_et=chunk_start_et,
                        c_start_et=c.c_start_et,
                        c_end_et=c.c_end_et,
                    )
                if landed_fit is None:
                    continue
                if rec is None:
                    rec = ChunkProbeRecord(probe_id=probe_id, first_offset=0)
                    by_chunk[key] = rec
                rec.landed = landed_fit
    return by_chunk, dict(contributing), warnings


def _task_plans(
    plans_for_probe: list[ProbePlan], keys: list[tuple[str, int]]
) -> list[ProbePlan]:
    """`plans_for_probe` cut to the contributions on `keys`, so a task pickles
    only what it fits. Every plan stays, as the workers index them."""
    wanted = set(keys)
    return [
        dataclasses.replace(
            p,
            contributions=[
                c for c in p.contributions if (c.zone_key, c.chunk_idx) in wanted
            ],
        )
        for p in plans_for_probe
    ]


def _finish_probe(
    probe_id: int,
    plans_for_probe: list[ProbePlan],
    stale_keys: set[tuple[str, int]],
    by_chunk: dict[tuple[str, int], ChunkProbeRecord],
    contributing: dict[tuple[str, int], list[int]],
    start_jd: float,
    stale_sigs: dict[tuple[int, str, int], dict],
) -> None:
    """System intervals (union across the plans that contributed flying
    data, clipped to the chunk) and the cache write for one probe."""
    for key, rec in by_chunk.items():
        zone_key, chunk_idx = key
        if zone_key != INTERPLANETARY.key:
            continue
        plans_here = [plans_for_probe[i] for i in contributing.get(key, [])]
        if not plans_here:
            continue
        intervals = sorted({iv for plan in plans_here for iv in plan.system_intervals})
        if not intervals:
            continue
        zone = ZONES_BY_KEY[zone_key]
        chunk_start_et = jd_to_et(start_jd) + chunk_idx * zone.chunk_days * S_PER_DAY
        chunk_end_et = chunk_start_et + zone.chunk_days * S_PER_DAY
        rec.system_intervals = _clip_system_intervals(
            intervals, chunk_start_et, chunk_end_et
        )
    for key in stale_keys:
        fit_cache.save(
            probe_id,
            key[0],
            key[1],
            by_chunk.get(key),
            stale_sigs[(probe_id, key[0], key[1])],
        )


def build_fits(
    plans: list[ProbePlan],
    stale_sigs: dict[tuple[int, str, int], dict],
    lsk_pck_paths: list[Path],
    generic_spk_paths: list[Path],
    start_jd: float,
    candidates_by_zone: dict[str, list[FitCenterCandidate]],
    canonical_naif_by_probe_id: dict[int, int],
) -> None:
    """Re-fit every stale (probe, zone, chunk) and save to the cache.

    Plans are grouped by `probe_id`: multiple plans for the same probe
    (e.g. Cassini naif=-82 classified across two mission dirs) MERGE into
    one `ChunkProbeRecord` per (zone, chunk) via a `by_chunk` dict shared
    across the probe's plans, written once so a later plan can't overwrite
    an earlier one's data with an empty record.

    Fit-center detection runs per (probe, chunk); `fit_center_naif_by_key`
    caches the chosen center per key so one probe header encodes one center.
    "First wins" is correct because a probe's dominant primary doesn't
    switch within a single streaming chunk (chunks are sized below typical
    Hill-traversal timescales) — so pinning the center at the earliest
    sub-window covering a split-coverage chunk (e.g. New Horizons'
    Sep-2007→Dec-2014 gap) is safe. Landed contributions don't consult the
    cache; their fit center is implicit in the landing body.

    Per-plan flying dedupe: a probe with multiple plans (INTEGRAL's real SPK
    + HORIZONS-SYNTH backfill, Cassini in CASSINI + HUYGENS) often has
    overlapping plan coverage. Without dedupe, both plans fit the same
    (zone, chunk) and `rec.flying.extend` doubles the sub-chunks — the
    writer's grid padder then puts the decoder out of sync with catastrophic
    errors (verified on INTEGRAL earth-moon chunks). The first plan to fit a
    (zone, chunk) claims it; later plans skip flying contributions there.
    Intra-plan gap contributions still accumulate. Plans are sorted so the
    plan whose naif matches the registry-canonical `naif_id` claims first:
    plan arrival order is `as_completed` (nondeterministic), and for a
    QID-merged spacecraft PAIR like M-MATISSE (Henri -101 / Marguerite
    -102, ~15,000 km apart) the loser of that race once shipped — while
    the benchmark evaluates the canonical naif, reporting the whole fit as
    a systematic inter-spacecraft offset.

    The fits are CPU-bound and independent per (zone, chunk), so each
    probe's stale keys are split into batches and spread over a process
    pool; the parent merges the batches back per probe and writes the cache.

    TODO(source-priority-for-glitchy-kernels): the multi-source probes
    can still ship bad data on specific chunks when their primary SPK
    has a brief glitch and the dedupe lets the primary win. INTEGRAL's
    ``integral_sc_ssm`` reports the spacecraft at 58e6 km from Earth for
    ~2 days around 2021-09-27, then snaps back to LEO — chunk 873 max-err
    is 6e7 km because Kepler faithfully fits the glitch. HORIZONS-SYNTH
    ``-198.bsp`` covers the same span cleanly. Two ways out: (a) reorder
    each affected probe's ``kernel_sources`` so HORIZONS-SYNTH wins and
    bump the canonical naif accordingly (registry-layer change), or
    (b) detect outlier spans in ``classify_trace`` (large jumps in r
    between consecutive samples) and drop them. Both apply to the same
    short list — INTEGRAL/-275, Cassini/-82, Venus Express/-248.
    """
    stale_by_probe: dict[int, set[tuple[str, int]]] = defaultdict(set)
    for probe_id, zone_key, chunk_idx in stale_sigs:
        stale_by_probe[probe_id].add((zone_key, chunk_idx))

    plans_by_probe: dict[int, list[ProbePlan]] = defaultdict(list)
    for p in plans:
        if p.probe_id in stale_by_probe:
            plans_by_probe[p.probe_id].append(p)

    probe_ids = sorted(plans_by_probe)
    logger.info(
        "Probes export: %d stale fits to recompute across %d probes",
        len(stale_sigs),
        len(probe_ids),
    )
    if not probe_ids:
        return

    sorted_plans: dict[int, list[ProbePlan]] = {}
    tasks: list[tuple[int, list[tuple[str, int]]]] = []
    for probe_id in probe_ids:
        canonical_naif = canonical_naif_by_probe_id.get(probe_id)
        sorted_plans[probe_id] = _claim_order(plans_by_probe[probe_id], canonical_naif)
        keys = sorted(stale_by_probe[probe_id])
        for i in range(0, len(keys), _KEYS_PER_TASK):
            tasks.append((probe_id, keys[i : i + _KEYS_PER_TASK]))

    merged_by_probe: dict[int, dict[tuple[str, int], ChunkProbeRecord]] = defaultdict(
        dict
    )
    contributing_by_probe: dict[int, dict[tuple[str, int], list[int]]] = defaultdict(
        dict
    )
    pending_tasks: dict[int, int] = defaultdict(int)
    for probe_id, _ in tasks:
        pending_tasks[probe_id] += 1

    dense = dense_kernels(
        list(
            dict.fromkeys(
                k for ps in sorted_plans.values() for p in ps for k in p.kernels
            )
        )
    )
    n_workers = max(1, min(12, multiprocessing.cpu_count() - 2))
    with (
        tempfile.TemporaryDirectory(prefix="spk-windows-") as window_dir,
        ProcessPoolExecutor(
            max_workers=n_workers,
            initializer=_fit_worker_init,
            initargs=(
                [str(p) for p in lsk_pck_paths],
                [str(p) for p in generic_spk_paths],
                start_jd,
                candidates_by_zone,
                dense,
                window_dir,
            ),
        ) as ex,
    ):
        futures = [
            ex.submit(
                _fit_worker, probe_id, _task_plans(sorted_plans[probe_id], keys), keys
            )
            for probe_id, keys in tasks
        ]
        done_probes = 0
        for fut in tqdm(
            as_completed(futures),
            total=len(futures),
            desc="Fitting probes",
            unit="task",
        ):
            probe_id, by_chunk, contributing, warnings = fut.result()
            for w in warnings:
                logger.warning("%s", w)
            merged_by_probe[probe_id].update(by_chunk)
            contributing_by_probe[probe_id].update(contributing)
            pending_tasks[probe_id] -= 1
            if pending_tasks[probe_id]:
                continue
            merged = merged_by_probe.pop(probe_id)
            _finish_probe(
                probe_id,
                sorted_plans[probe_id],
                stale_by_probe[probe_id],
                merged,
                contributing_by_probe.pop(probe_id),
                start_jd,
                stale_sigs,
            )
            done_probes += 1
            logger.debug(
                "[%d/%d] fit probe_id=%d (%d plans) → %d/%d stale (zone, chunk) "
                "entries produced records",
                done_probes,
                len(probe_ids),
                probe_id,
                len(sorted_plans[probe_id]),
                len(merged),
                len(stale_by_probe[probe_id]),
            )


def decide_dirty_chunks(
    chunk_index: dict[str, dict[int, list[ProbePlan]]],
    expected_sigs: dict[tuple[int, str, int], dict],
    metas_by_probe_id: dict[int, ProbeMeta],
    out_dir: Path,
) -> dict[str, dict[int, dict]]:
    """For each planned chunk, compute its expected chunk signature from the
    per-probe fit signatures + header bits, and compare against the on-disk
    sidecar.

    Per-probe block carries `{fit, ord, has_loc, archive}`: `fit` is a short
    hash of the per-probe fit signature, flipping when the trajectory must
    change; the rest are wire-header fields that flip on an i18n, type-tag or
    credit change, repacking the binary without re-fitting.
    """
    probes_dir = out_dir / "position" / "probes"
    dirty: dict[str, dict[int, dict]] = defaultdict(dict)
    for zone_key, chunks in chunk_index.items():
        zone_obj = ZONES_BY_KEY[zone_key]
        zone_out = probes_dir / zone_key
        for chunk_idx, plan_list in chunks.items():
            probe_block: dict[str, dict] = {}
            for p in plan_list:
                sig = expected_sigs.get((p.probe_id, zone_key, chunk_idx))
                if sig is None:
                    continue
                meta = metas_by_probe_id[p.probe_id]
                probe_block[str(p.probe_id)] = {
                    "fit": fit_cache.signature_hash(sig),
                    "ord": meta.object_type_ordinal,
                    "has_loc": meta.has_localized,
                    "archive": meta.archive_ordinal,
                }
            new_sig = sidecar.build_chunk_signature(zone_obj, probe_block)
            binary_path = zone_out / f"{chunk_idx}.bin.gz"
            sidecar_path = sidecar.mirror_path(zone_out / f"{chunk_idx}.meta.json")
            if binary_path.exists() and sidecar.matches(sidecar_path, new_sig):
                continue
            dirty[zone_key][chunk_idx] = new_sig
    return dirty


def collect_for_repack(
    dirty: dict[str, dict[int, dict]],
    chunk_index: dict[str, dict[int, list[ProbePlan]]],
) -> dict[str, dict[int, list[ChunkProbeRecord]]]:
    """Load cached fits for every (probe, chunk) in a dirty chunk.

    `chunk_index[zone][chunk]` appends the same `ProbePlan` once per
    contribution, so a probe with multiple contributions to the same chunk
    appears multiple times — dedupe on probe_id, since the cached `.fit`
    already merges all of that probe's contributions.
    """
    by_zone_chunk: dict[str, dict[int, list[ChunkProbeRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for zone_key, chunks in dirty.items():
        for chunk_idx in chunks:
            seen: set[int] = set()
            for plan in chunk_index[zone_key][chunk_idx]:
                if plan.probe_id in seen:
                    continue
                seen.add(plan.probe_id)
                rec = fit_cache.load(plan.probe_id, zone_key, chunk_idx)
                if rec is None:
                    continue
                by_zone_chunk[zone_key][chunk_idx].append(rec)
    return by_zone_chunk
