"""Per-probe fit cache for incremental probe export.

Stores one fitted `ChunkProbeRecord` per (probe_id, zone, chunk_idx) under
``EXPORT_METADATA_DIR/position/probes/_fits/{probe_id}/{zone}/{chunk_idx}.fit``
with a sibling `.fit.meta.json` signature. Re-fits only on a signature
mismatch, so a kernel edit on one probe doesn't force re-fits of unchanged
probes sharing its chunks.

Pickle is used since the payload never ships to clients and the dataclasses
+ numpy arrays serialize cleanly. Any schema change to `ChunkProbeRecord`,
`SubChunkFit`, or `LandedFit` must bump `INTERMEDIATE_VERSION`.
"""

import hashlib
import json
import logging
import math
import pickle
import shutil
from pathlib import Path

from space_map_data.export.position.probes.plan import ChunkProbeRecord
from space_map_data.export.position.probes.sidecar import (
    FIT_VERSION,
    LANDED_VERSION,
    _kernel_entry,
    zone_signature,
)
from space_map_data.export.sidecar_io import write_atomic
from space_map_data.probes.zones import Zone
from space_map_data.utils.paths import EXPORT_METADATA_DIR

INTERMEDIATE_VERSION = 2

FITS_ROOT = EXPORT_METADATA_DIR / "position" / "probes" / "_fits"

logger = logging.getLogger(__name__)


def fit_path(probe_id: int, zone_key: str, chunk_idx: int) -> Path:
    return FITS_ROOT / str(probe_id) / zone_key / f"{chunk_idx}.fit"


def sig_path(probe_id: int, zone_key: str, chunk_idx: int) -> Path:
    return FITS_ROOT / str(probe_id) / zone_key / f"{chunk_idx}.fit.meta.json"


def kernel_entries(kernels: list[Path], download_dir: Path) -> list[dict]:
    """The `kernels` part of a fit signature. Shared by every (zone, chunk) of
    a probe, so callers build it once per probe: each entry stats the file."""
    return sorted(
        (_kernel_entry(k, download_dir) for k in kernels), key=lambda d: d["path"]
    )


def build_fit_signature(
    zone: Zone,
    kernels: list[dict],
    candidates_hash: str,
    events_hash: str,
    has_flying: bool,
    has_landed: bool,
    flight_window: tuple[float, float] | None = None,
) -> dict:
    """Per-probe signature for the cached `ChunkProbeRecord` — captures only
    inputs that affect the fit (trajectory data), not the wire-header bits.
    `kernels` is the probe's `kernel_entries`.

    `candidates_hash`/`events_hash` only fold in when the probe has a
    flying/landed contribution respectively, keeping invalidation tight (a
    Mercury events edit doesn't re-fit Voyager's interplanetary fits).
    `object_type_ordinal`/`has_localized` are deliberately excluded — they
    live in `sidecar.build_chunk_signature` so an i18n change repacks the
    chunk binary without re-fitting the trajectory.
    """
    sig: dict = {
        "fit_version": FIT_VERSION,
        "intermediate_version": INTERMEDIATE_VERSION,
        "zone_hash": zone_signature(zone),
        "kernels": kernels,
    }
    if has_flying:
        sig["candidates_hash"] = candidates_hash
    # Only a chunk the flight window cuts carries it, so no other fit moves.
    if flight_window is not None:
        sig["flight_window"] = [
            bound if math.isfinite(bound) else None for bound in flight_window
        ]
    if has_landed:
        sig["events_hash"] = events_hash
        sig["landed_version"] = LANDED_VERSION
    return sig


def signature_hash(sig: dict) -> str:
    """Short stable hash of a fit signature — folded into the chunk sidecar
    so the chunk repacks iff any of its probes' fits changed."""
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()[:16]


def read_sig(probe_id: int, zone_key: str, chunk_idx: int) -> dict | None:
    path = sig_path(probe_id, zone_key, chunk_idx)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except OSError, json.JSONDecodeError:
        return None


def is_cached(probe_id: int, zone_key: str, chunk_idx: int, expected_sig: dict) -> bool:
    """True iff the on-disk signature matches `expected_sig`. A sig-only
    entry (no `.fit` binary) marks "tried, produced no record" so the next
    export skips re-trying; `load` returns None in that case."""
    return read_sig(probe_id, zone_key, chunk_idx) == expected_sig


def load(probe_id: int, zone_key: str, chunk_idx: int) -> ChunkProbeRecord | None:
    path = fit_path(probe_id, zone_key, chunk_idx)
    try:
        return pickle.loads(path.read_bytes())
    except OSError, pickle.UnpicklingError, EOFError, AttributeError:
        return None


def save(
    probe_id: int,
    zone_key: str,
    chunk_idx: int,
    record: ChunkProbeRecord | None,
    sig: dict,
) -> None:
    """Write `.fit` (pickled record) + `.fit.meta.json` (signature).

    `record=None` means the probe tried this (zone, chunk) but produced no
    output — the signature still saves so the next export skips re-trying,
    and any prior `.fit` is removed so a future match can't revive stale data.
    """
    fp = fit_path(probe_id, zone_key, chunk_idx)
    if record is None:
        fp.unlink(missing_ok=True)
    else:
        write_atomic(
            fp,
            pickle.dumps(record, protocol=pickle.HIGHEST_PROTOCOL),
        )
    write_atomic(
        sig_path(probe_id, zone_key, chunk_idx),
        json.dumps(sig, sort_keys=True, indent=2).encode(),
    )


def prune_orphans(expected_keys: set[tuple[int, str, int]]) -> None:
    """Walk `_fits/` and delete entries (or whole probe / zone subtrees) not
    in `expected_keys = {(probe_id, zone_key, chunk_idx), ...}` — otherwise a
    stale `.fit` accumulates forever and could resurface via
    `collect_for_repack` if the probe ever re-touched the chunk.
    """
    if not FITS_ROOT.exists():
        return
    expected_probes = {pid for pid, _, _ in expected_keys}
    expected_zone_chunks: dict[int, set[tuple[str, int]]] = {}
    for pid, zone_key, chunk_idx in expected_keys:
        expected_zone_chunks.setdefault(pid, set()).add((zone_key, chunk_idx))

    n_probes_removed = 0
    n_chunks_removed = 0
    for probe_dir in FITS_ROOT.iterdir():
        if not probe_dir.is_dir():
            continue
        try:
            probe_id = int(probe_dir.name)
        except ValueError:
            continue
        if probe_id not in expected_probes:
            shutil.rmtree(probe_dir)
            n_probes_removed += 1
            continue
        kept = expected_zone_chunks.get(probe_id, set())
        for zone_dir in probe_dir.iterdir():
            if not zone_dir.is_dir():
                continue
            zone_key = zone_dir.name
            for fit_file in zone_dir.glob("*.fit"):
                try:
                    chunk_idx = int(fit_file.stem)
                except ValueError:
                    continue
                if (zone_key, chunk_idx) in kept:
                    continue
                fit_file.unlink(missing_ok=True)
                sig_path(probe_id, zone_key, chunk_idx).unlink(missing_ok=True)
                n_chunks_removed += 1
            # Sigs without their fit twin (sig-only "tried but empty" entries)
            for sig_file in zone_dir.glob("*.fit.meta.json"):
                stem = sig_file.name.removesuffix(".fit.meta.json")
                try:
                    chunk_idx = int(stem)
                except ValueError:
                    continue
                if (zone_key, chunk_idx) in kept:
                    continue
                sig_file.unlink(missing_ok=True)
                n_chunks_removed += 1
            try:
                zone_dir.rmdir()
            except OSError:
                pass
    if n_probes_removed or n_chunks_removed:
        logger.info(
            "Probes export: pruned %d orphan probe dir(s) + %d orphan (zone, "
            "chunk) entr(ies) from fit cache",
            n_probes_removed,
            n_chunks_removed,
        )
