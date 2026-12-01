"""Cache-aware fetch loop: probe → coarse → auto-refine → meta.json."""

import logging
from datetime import UTC, datetime

import httpx
import numpy as np
import orjson
import spiceypy

from .horizons_api import (
    Sample,
    _fetch_vectors_chunked,
    _parse_chunks,
    _slice_samples,
    detect_window,
    fetch_obj_data,
)
from .layout import SYNTH_CACHE_ROOT
from .refine import (
    REFINE_STEP_MIN,
    TIGHT_REFINE_NAIF_IDS,
    _coarse_step_for,
    _furnish_planets,
    _gm_table_km3_s2,
    _identify_refinement_windows,
    _merge_windows,
    _radius_table_km,
    compute_major_body_hill_km,
    compute_small_body_tables,
    small_body_coverage,
    small_body_kernels,
    step_min_of_tag,
    step_tag,
)

logger = logging.getLogger(__name__)


def _fs_token(window_iso: str) -> str:
    """Drop the spaces/colons in a window's `HH:MM:SS` time for use in a filename."""
    return window_iso.replace(" ", "T").replace(":", "")


def plan_refinement(
    naif_id: int,
    sample_runs: list[list[Sample]],
    sample_tag: str,
    win_start: str,
    win_end: str,
    exclude: list[tuple[float, float]],
    *,
    orbits_only: bool = False,
) -> list[tuple[str, str, int]]:
    """Refinement windows `(start, end, step_min)` for runs of a craft's samples
    at one step, each run read on its own.

    Only windows finer than that step are kept; a TIGHT craft takes 1-minute
    steps throughout.
    """
    furnished = _furnish_planets()
    try:
        coverage = small_body_coverage(small_body_kernels())
        small_hill, small_gm, small_radius = compute_small_body_tables(coverage)

        def get_states(body_id: int, ets: np.ndarray) -> np.ndarray:
            out = np.full((len(ets), 6), np.nan)
            a, b = coverage.get(body_id, (-np.inf, np.inf))
            covered = (ets >= a) & (ets <= b)
            if covered.any():
                states, _ = spiceypy.spkezr(
                    str(body_id), ets[covered], "J2000", "NONE", "0"
                )
                out[covered] = states
            return out

        hill = compute_major_body_hill_km() | small_hill
        gm = _gm_table_km3_s2() | small_gm
        radius = _radius_table_km() | small_radius
        windows = [
            w
            for samples in sample_runs
            for w in _identify_refinement_windows(
                samples,
                get_states,
                coverage_start_iso=win_start,
                coverage_end_iso=win_end,
                hill_table=hill,
                gm_table=gm,
                radius_table=radius,
                exclude=exclude,
                fixed_step_min=1 if naif_id in TIGHT_REFINE_NAIF_IDS else None,
                orbits_only=orbits_only,
            )
        ]
    finally:
        for p in furnished:
            spiceypy.unload(str(p))
    sample_min = step_min_of_tag(sample_tag)
    return _merge_windows([w for w in windows if w[2] < sample_min])


def fetch_one(
    client: httpx.Client,
    naif_id: int,
    *,
    exclude: list[tuple[float, float]] | None = None,
    force: bool = False,
) -> dict:
    """Probe + fetch coarse + refine → write cache. Returns meta dict.

    Cache layout:
      {SYNTH_CACHE_ROOT}/{naif_id}/meta.json
      {SYNTH_CACHE_ROOT}/{naif_id}/coarse_{start}_{end}_{cadence}.csv
      {SYNTH_CACHE_ROOT}/{naif_id}/refine_{start}_{end}_{cadence}.csv  (per window)

    While Horizons' `Revised :` date is unchanged the cached coarse samples
    are kept and only refinement windows that are new are fetched, so a change
    to the window plan costs just the windows it changes. `exclude` is the
    agency-SPK coverage the synth will not serve. A failed fetch raises before
    meta.json is written, so the next run tries again.
    """
    cache_dir = SYNTH_CACHE_ROOT / str(naif_id)
    cache_dir.mkdir(parents=True, exist_ok=True)
    meta_path = cache_dir / "meta.json"

    obj = fetch_obj_data(client, naif_id)
    logger.debug("naif %d → %s (revised %s)", naif_id, obj.name, obj.revised)

    prev = (
        None
        if force or not meta_path.exists()
        else orjson.loads(meta_path.read_bytes())
    )
    reuse_coarse = (
        prev is not None
        and prev.get("revised") == obj.revised
        and (cache_dir / prev["coarse"]["file"]).exists()
    )
    if reuse_coarse:
        win_start, win_end = prev["window_start"], prev["window_end"]
        coarse_name = prev["coarse"]["file"]
        coarse_tag = prev["coarse"]["cadence"]
        coarse_samples = _parse_chunks((cache_dir / coarse_name).read_text())
    else:
        win_start, win_end = detect_window(client, naif_id)
        span_days = (
            datetime.fromisoformat(win_end).date()
            - datetime.fromisoformat(win_start).date()
        ).days
        coarse_step = _coarse_step_for(span_days)
        coarse_tag = coarse_step.replace(" ", "")
        logger.debug(
            "naif %d window: %s → %s (%dd, coarse=%s)",
            naif_id,
            win_start,
            win_end,
            span_days,
            coarse_step,
        )
        coarse_name = (
            f"coarse_{_fs_token(win_start)}_{_fs_token(win_end)}_{coarse_tag}.csv"
        )
        coarse_text = _fetch_vectors_chunked(
            client, naif_id, win_start, win_end, coarse_step
        )
        (cache_dir / coarse_name).write_text(coarse_text)
        coarse_samples = _parse_chunks(coarse_text)
    logger.debug("naif %d: coarse %d samples", naif_id, len(coarse_samples))

    cached = (
        {
            (r["start"], r["end"], r["cadence"]): r
            for r in prev["refined"]
            if _is_complete(r["count"], r["start"], r["end"], r["cadence"])
            and (cache_dir / r["file"]).exists()
        }
        if reuse_coarse
        else {}
    )

    def resolve(window: tuple[str, str, int]) -> tuple[dict, str]:
        """A window's meta entry and samples, from the cache or Horizons."""
        ws, we, step_min = window
        tag = step_tag(step_min).replace(" ", "")
        if (ws, we, tag) in cached:
            entry = cached[(ws, we, tag)]
            return entry, (cache_dir / entry["file"]).read_text()
        fn = f"refine_{ws}_{we}_{tag}.csv"
        path = cache_dir / fn
        # A window an interrupted run finished is kept rather than fetched again.
        text = path.read_text() if path.exists() else ""
        if not _is_complete(len(_parse_chunks(text)), ws, we, tag):
            # A window cut from a cached one at the same step (an agency kernel
            # now covering part of it) is sliced from it rather than fetched.
            outer = next(
                (
                    r
                    for (cs, ce, ctag), r in cached.items()
                    if ctag == tag and cs <= ws and we <= ce
                ),
                None,
            )
            if outer is not None:
                text = _slice_samples((cache_dir / outer["file"]).read_text(), ws, we)
            else:
                logger.debug("naif %d: refining %s..%s @ %s", naif_id, ws, we, tag)
                text = _fetch_vectors_chunked(
                    client, naif_id, ws, we, step_tag(step_min_of_tag(tag))
                )
            path.write_text(text)
        entry = {
            "start": ws,
            "end": we,
            "cadence": tag,
            "file": fn,
            "count": len(_parse_chunks(text)),
        }
        return entry, text

    # A flyby is too brief for the coarse samples to catch inside the body's
    # Hill sphere; the hourly samples around it do, and size its own step.
    windows = plan_refinement(
        naif_id, [coarse_samples], coarse_tag, win_start, win_end, exclude or []
    )
    hourly = [resolve(w) for w in windows if w[2] == REFINE_STEP_MIN]
    finer = _merge_windows(
        [w for w in windows if w[2] < REFINE_STEP_MIN]
        + plan_refinement(
            naif_id,
            [_parse_chunks(text) for _, text in hourly],
            step_tag(REFINE_STEP_MIN).replace(" ", ""),
            win_start,
            win_end,
            exclude or [],
            orbits_only=True,
        )
    )
    refine_meta = [entry for entry, _ in hourly] + [resolve(w)[0] for w in finer]
    if (
        reuse_coarse
        and {(r["start"], r["end"], r["cadence"]) for r in refine_meta} == set(cached)
        and len(cached) == len(prev["refined"])
    ):
        logger.debug("naif %d: cache up to date (revised %s)", naif_id, obj.revised)
        return prev

    meta = {
        "naif_id": naif_id,
        "name": obj.name,
        "revised": obj.revised,
        "window_start": win_start,
        "window_end": win_end,
        "last_fetch": datetime.now(UTC).isoformat(),
        "coarse": {
            "file": coarse_name,
            "cadence": coarse_tag,
            "count": len(coarse_samples),
        },
        "refined": refine_meta,
    }
    meta_path.write_bytes(orjson.dumps(meta, option=orjson.OPT_INDENT_2))
    # Only once meta.json no longer names them, so an interrupted run never
    # leaves it pointing at a deleted file.
    kept_files = {coarse_name} | {r["file"] for r in refine_meta}
    for path in [*cache_dir.glob("coarse_*.csv"), *cache_dir.glob("refine_*.csv")]:
        if path.name not in kept_files:
            path.unlink()
    return meta


def _is_complete(count: int, start_iso: str, end_iso: str, tag: str) -> bool:
    """Whether a window holds (nearly) every sample its step gives it; a short
    one has a hole Horizons left, and is fetched again."""
    span_min = (
        datetime.fromisoformat(end_iso) - datetime.fromisoformat(start_iso)
    ).total_seconds() / 60
    return count >= 0.99 * (span_min / step_min_of_tag(tag) + 1)
