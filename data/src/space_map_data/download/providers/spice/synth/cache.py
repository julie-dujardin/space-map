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
    TIGHT_REFINE_NAIF_IDS,
    _coarse_step_for,
    _furnish_planets,
    _gm_table_km3_s2,
    _identify_refinement_windows,
    _radius_table_km,
    compute_major_body_hill_km,
    compute_small_body_hill_km,
    step_min_of_tag,
    step_tag,
)

logger = logging.getLogger(__name__)


def _fs_token(window_iso: str) -> str:
    """Drop the spaces/colons in a window's `HH:MM:SS` time for use in a filename."""
    return window_iso.replace(" ", "T").replace(":", "")


def plan_refinement(
    naif_id: int,
    coarse_samples: list[Sample],
    coarse_tag: str,
    win_start: str,
    win_end: str,
    exclude: list[tuple[float, float]],
) -> list[tuple[str, str, int]]:
    """Refinement windows `(start, end, step_min)` for a craft's coarse samples.

    Only windows finer than the coarse step are kept; a TIGHT craft takes
    1-minute steps throughout.
    """
    furnished = _furnish_planets()
    try:

        def get_state(body_id: int, et: float) -> np.ndarray:
            state, _ = spiceypy.spkezr(str(body_id), et, "J2000", "NONE", "0")
            return state

        windows = _identify_refinement_windows(
            coarse_samples,
            get_state,
            coverage_start_iso=win_start,
            coverage_end_iso=win_end,
            hill_table=compute_major_body_hill_km() | compute_small_body_hill_km(),
            gm_table=_gm_table_km3_s2(),
            radius_table=_radius_table_km(),
            exclude=exclude,
            fixed_step_min=1 if naif_id in TIGHT_REFINE_NAIF_IDS else None,
        )
    finally:
        for p in furnished:
            spiceypy.unload(str(p))
    coarse_min = step_min_of_tag(coarse_tag)
    return [w for w in windows if w[2] < coarse_min]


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

    prev = orjson.loads(meta_path.read_bytes()) if meta_path.exists() else None
    reuse_coarse = not force and prev is not None and prev.get("revised") == obj.revised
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

    windows = plan_refinement(
        naif_id, coarse_samples, coarse_tag, win_start, win_end, exclude or []
    )
    cached = (
        {(r["start"], r["end"], r["cadence"]): r for r in prev["refined"]}
        if reuse_coarse
        else {}
    )
    wanted = [(ws, we, step_tag(m).replace(" ", "")) for ws, we, m in windows]
    if reuse_coarse and set(wanted) == set(cached):
        logger.debug("naif %d: cache up to date (revised %s)", naif_id, obj.revised)
        return prev

    refine_meta: list[dict] = []
    for (ws, we, tag), (_, _, step_min) in zip(wanted, windows, strict=True):
        if (ws, we, tag) in cached:
            refine_meta.append(cached[(ws, we, tag)])
            continue
        fn = f"refine_{ws}_{we}_{tag}.csv"
        # A window cut from a cached one at the same step (an agency kernel
        # now covering part of it) is sliced from it rather than fetched.
        outer = next(
            (
                r
                for (cs, ce, ctag), r in cached.items()
                if ctag == tag and cs <= ws and we <= ce and r["count"]
            ),
            None,
        )
        if outer is not None:
            text = _slice_samples((cache_dir / outer["file"]).read_text(), ws, we)
        else:
            logger.debug("naif %d: refining %s..%s @ %s", naif_id, ws, we, tag)
            text = _fetch_vectors_chunked(client, naif_id, ws, we, step_tag(step_min))
        (cache_dir / fn).write_text(text)
        refine_meta.append(
            {
                "start": ws,
                "end": we,
                "cadence": tag,
                "file": fn,
                "count": len(_parse_chunks(text)),
            }
        )
    kept_files = {coarse_name} | {r["file"] for r in refine_meta}
    if prev is not None:
        for name in [prev["coarse"]["file"], *(r["file"] for r in prev["refined"])]:
            if name not in kept_files:
                (cache_dir / name).unlink(missing_ok=True)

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
    return meta
