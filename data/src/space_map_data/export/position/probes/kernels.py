"""SPICE kernel discovery and ordering for the probes exporter.

Walks `missions/`, `landed_missions/`, and the generic-kernel tree under
`kernels/`, applying the active include patterns and the recon/predict
precedence rule. `enumerate_probes` yields one record per spacecraft NAIF
ID with its furnish-ready kernel list. `spk_segments` gives the bodies and
time spans each SPK holds, `segment_digests` the content of each segment.
`dense_kernels` and `write_spk_windows` cut an SPK too long for SPICE to
search.
"""

import hashlib
import json
import logging
import math
import re
import struct
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import spiceypy

from space_map_data.download.providers.spice.bodies.names import (
    load_excluded_naif_ids,
)
from space_map_data.download.providers.spice.probes import (
    LANDED_INCLUDE,
    LANDED_MISSIONS_DIR,
    MISSION_INCLUDE,
    MISSIONS_DIR,
)

# The generic-kernel walk lives with the on-disk layout it describes, so the
# download-side extraction can use it too; re-exported here because this module
# is where the exporter and the diagnostic scripts already look for it.
from space_map_data.download.providers.spice.probes.layout import (
    collect_generic_kernels as collect_generic_kernels,  # noqa: PLC0414
)
from space_map_data.download.providers.spice.synth import qid_deduped_synth_naifs
from space_map_data.export.sidecar_io import write_atomic
from space_map_data.probes.probe_id import is_spacecraft_naif
from space_map_data.utils.content_stamp import content_stamps
from space_map_data.utils.paths import CACHE_DIR, DERIVED_POSITION_DIR
from space_map_data.utils.spk import merge_intervals

logger = logging.getLogger(__name__)

# Kernels we never furnish: stationary post-mission ephemerides extend
# coverage by decades at fixed coords and corrupt zone classification.
STATIONARY_PATTERNS = ("_imp_", "_crashsite_")

# Filename-token markers that classify a kernel by trajectory provenance.
# Reconstruction-class kernels furnshed LAST so SPICE last-loaded-wins picks
# them over any predict-class kernel that also covers the same ET. Tokens
# match against case-folded `_`/`.`/`-` splits of the filename so accidental
# substring hits (e.g. "merged" containing "rg") don't trigger.
_RECON_TOKENS: frozenset[str] = frozenset(
    {"rec", "recon", "reconstruct", "reconstruction", "reconstructed", "fcp", "final"}
)
_PREDICT_TOKENS: frozenset[str] = frozenset(
    {"pre", "pred", "predict", "predicted", "flp", "ref", "forecast", "extrap"}
)

# Keyed by content stamp: reading the segment summaries of every mission SPK
# over NFS takes minutes.
_SEGMENTS_MEMO_PATH = CACHE_DIR / "spk_segments.json"


def kernel_precedence(name: str) -> int:
    """Lower = furnshed first (loses), higher = furnshed last (wins).

    Three tiers: 0 predict/forward-looking, 1 default, 2 reconstruction.
    Breaks SPICE last-loaded-wins ties in favor of the higher-quality kernel
    when two cover the same ET — e.g. GAIA's `gaia_rec_*` over `gaia_flp_*`,
    JUNO's `juno_rec_orbit` over `juno_pred_orbit`.

    Design-reference arcs (ORX `pgaa*`, DEEPIMPACT `drm*`) are predict-tier:
    they span launch→return in one file, and ORX's `spk_`-prefixed variant
    name-sorts after every od reconstruction — it put OSIRIS-REx 30 km from
    Bennu (vs 0.9 km real) while Bennu itself came from an od file.
    DEEPIMPACT `preenc*` joins them: it is a pre-encounter nav solution
    spanning both comet encounters, and must not displace either final
    reconstruction.

    Galileo's `raj*` reanalysis is recon-tier so it outranks the `s<date>`
    cruise series it overlaps.
    """
    tokens = re.split(r"[_.\-]", name.lower())
    if any(t in _RECON_TOKENS or t.startswith("raj") for t in tokens):
        return 2
    if any(
        t in _PREDICT_TOKENS or t.startswith(("pgaa", "drm", "preenc")) for t in tokens
    ):
        return 0
    return 1


def kernels_from_index(mdir: Path) -> list[Path]:
    """Return mission kernels from `_index.json`'s `files` list, filtered and
    sorted ready to furnish.

    Reads names from `_index.json` rather than a directory glob (which would
    pick up excluded files like `MEX/ORMM_*` monthlies), re-applies the
    current `MISSION_INCLUDE` pattern so tightening it takes effect without
    re-download, drops stationary kernels, and sorts by
    `(kernel_precedence, name)` so reconstruction wins under SPICE's
    last-loaded-wins.

    Shared between the writer's classify/fit passes and the benchmark, so
    both sides see identical truth.
    """
    return _kernels_from_index_with(mdir, MISSION_INCLUDE, skip_stationary=True)


def landed_kernels_from_index(mission_name: str) -> list[Path]:
    """Same shape as `kernels_from_index` but for the `landed_missions/<M>/`
    bucket, filtering against `LANDED_INCLUDE` instead of `MISSION_INCLUDE`.
    Stationary-pattern filtering is OFF — landed kernels are *meant* to be
    stationary (Viking/Phoenix landers, MSL runout tail)."""
    mdir = LANDED_MISSIONS_DIR / mission_name
    if not mdir.exists():
        return []
    return _kernels_from_index_with(mdir, LANDED_INCLUDE, skip_stationary=False)


def _kernels_from_index_with(
    mdir: Path,
    include_map: dict[str, tuple[str, ...]],
    skip_stationary: bool,
) -> list[Path]:
    idx_path = mdir / "_index.json"
    if not idx_path.exists():
        return []
    idx = json.loads(idx_path.read_text())
    include_pats = tuple(
        re.compile(p, re.IGNORECASE) for p in include_map.get(mdir.name, ())
    )
    candidates: list[Path] = []
    seen: set[str] = set()
    for entry in idx.get("files", []):
        name = entry["name"]
        path = mdir / name
        if not path.exists():
            continue
        if skip_stationary and any(p in name for p in STATIONARY_PATTERNS):
            continue
        # Synthesised extrap kernels (Type 5 two-body extensions written by
        # `download/providers/spice/probes/propagation.py`) bypass the
        # include pattern — they're emitted by us, not downloaded, so the
        # per-mission whitelist that gates upstream archives doesn't apply.
        is_extrap = name.endswith("-extrap.bsp")
        if (
            not is_extrap
            and include_pats
            and not any(p.match(name) for p in include_pats)
        ):
            logger.debug(
                "drop %s/%s: no longer matches include patterns", mdir.name, name
            )
            continue
        candidates.append(path)
        seen.add(name)
    # Extrap kernels can be absent from the index: a re-download regenerates
    # `_index.json` from the downloaded files only, dropping our synthetic
    # entries. The file on disk is the source of truth — pick it up directly.
    for path in sorted(mdir.glob("*-extrap.bsp")):
        if path.name not in seen:
            candidates.append(path)
    return sorted(candidates, key=lambda p: (kernel_precedence(p.name), p.name))


def enumerate_probes() -> list[tuple[Path, list[Path], int]]:
    """Return `[(mission_dir, kernels, naif_id)]` for every spacecraft NAIF.

    Includes every negative target from trajectory + landed indexes, minus
    the simulation/debris set and landing-site/instrument sub-NAIFs filtered
    by `is_spacecraft_naif` — the same exclusions ingest applies, so export
    never assigns probe_ids for which ingest created no Object row.
    """
    out: list[tuple[Path, list[Path], int]] = []
    mission_names: set[str] = set()
    if MISSIONS_DIR.exists():
        mission_names.update(p.name for p in MISSIONS_DIR.iterdir() if p.is_dir())
    if LANDED_MISSIONS_DIR.exists():
        mission_names.update(
            p.name for p in LANDED_MISSIONS_DIR.iterdir() if p.is_dir()
        )
    synth_qid_dups = qid_deduped_synth_naifs()
    excluded_naif_ids = load_excluded_naif_ids(DERIVED_POSITION_DIR / "tables")
    for name in sorted(mission_names):
        mdir = MISSIONS_DIR / name
        trajectory_kernels = (
            kernels_from_index(mdir) if (mdir / "_index.json").exists() else []
        )
        landed_kernels = landed_kernels_from_index(name)
        if not trajectory_kernels and not landed_kernels:
            continue
        targets: set[int] = set()
        if (mdir / "_index.json").exists():
            traj_idx = json.loads((mdir / "_index.json").read_text())
            targets.update(int(s) for s in traj_idx.get("targets", {}))
        # An extrap kernel's NAIF may be missing from the index (re-download
        # clobbered it); recover it from the `<naif>-extrap.bsp` filename so
        # the probe still enumerates.
        for ek in mdir.glob("*-extrap.bsp"):
            try:
                targets.add(int(ek.name[: -len("-extrap.bsp")]))
            except ValueError:
                logger.warning("extrap kernel with unparseable NAIF: %s", ek)
        landed_idx_path = LANDED_MISSIONS_DIR / name / "_index.json"
        if landed_idx_path.exists():
            landed_idx = json.loads(landed_idx_path.read_text())
            targets.update(int(s) for s in landed_idx.get("targets", {}))
        spacecraft_ids = sorted(
            t
            for t in targets
            if t not in excluded_naif_ids and is_spacecraft_naif(t, targets)
        )
        filtered = sorted(set(targets) - set(spacecraft_ids))
        if filtered:
            logger.debug(
                "mission=%s: filtered %d non-spacecraft targets: %s",
                name,
                len(filtered),
                filtered,
            )
        # Furnish trajectory first then landed so landed wins under SPICE
        # last-loaded-wins where ET coverage overlaps (EDL window).
        combined = trajectory_kernels + landed_kernels
        for naif_id in spacecraft_ids:
            if name != "HORIZONS-SYNTH":
                out.append((mdir, combined, naif_id))
                continue
            if naif_id in synth_qid_dups:
                logger.debug(
                    "skipping HORIZONS-SYNTH naif=%d: QID already covered "
                    "by an agency mission probe",
                    naif_id,
                )
                continue
            # Each synth SPK holds only the craft it is named after, so the
            # others cannot move it; listing them would refit and reclassify
            # every synth craft whenever Horizons revises any one of them.
            own = {f"{naif_id}.bsp", f"{naif_id}-extrap.bsp"}
            out.append((mdir, [k for k in combined if k.name in own], naif_id))
    return out


type Segments = list[tuple[int, int, float, float]]


def spk_segments(paths: list[Path]) -> dict[Path, Segments | None]:
    """Each SPK's `(body, center, start_et, end_et)` spans, merged per body
    and center.

    SPICE serves an epoch only from a segment whose span holds it. None for a
    file that cannot be read as an SPK: the caller has to take it as holding
    every body at all times.
    """
    stamps = content_stamps(paths)
    try:
        memo: dict[str, list[list]] = json.loads(_SEGMENTS_MEMO_PATH.read_bytes())
    except OSError, json.JSONDecodeError:
        memo = {}
    n_memo = len(memo)
    out: dict[Path, Segments | None] = {}
    for path in paths:
        stamp = stamps[path]
        key = f"{stamp['size']}:{stamp['digest']}" if stamp else None
        rows = memo.get(key) if key else None
        if key and rows is None:
            rows = _read_spk_segments(path)
            if rows is not None:
                memo[key] = rows
        out[path] = (
            None
            if rows is None
            else [(int(b), int(c), float(s), float(e)) for b, c, s, e in rows]
        )
    if len(memo) > n_memo:
        write_atomic(_SEGMENTS_MEMO_PATH, json.dumps(memo).encode())
    return out


def _read_spk_segments(path: Path) -> list[list] | None:
    spans: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    try:
        if spiceypy.getfat(str(path)) != ("DAF", "SPK"):
            return None
        handle = spiceypy.dafopr(str(path))
        try:
            spiceypy.dafbfs(handle)
            while spiceypy.daffna():
                (start, end), ints = spiceypy.dafus(spiceypy.dafgs(), 2, 6)
                spans[(int(ints[0]), int(ints[1]))].append((float(start), float(end)))
        finally:
            spiceypy.dafcls(handle)
    except spiceypy.exceptions.SpiceyError, OSError:
        return None
    rows = [
        [body, center, start, end]
        for (body, center), raw in sorted(spans.items())
        for start, end in merge_intervals(raw)
    ]
    if not all(math.isfinite(v) for row in rows for v in row[2:]):
        return None
    return rows


class SegmentDigest(NamedTuple):
    body: int
    start_et: float
    end_et: float
    digest: bytes


def segment_digests(path: Path) -> list[SegmentDigest] | None:
    """A digest per segment of an SPK, in file order, over its descriptor and
    data. The segment's name and address are left out: a new issue changes
    both for an arc it repeats. None for a file that cannot be read as an SPK.
    """
    descriptors = []
    try:
        if spiceypy.getfat(str(path)) != ("DAF", "SPK"):
            return None
        handle = spiceypy.dafopr(str(path))
        try:
            spiceypy.dafbfs(handle)
            while spiceypy.daffna():
                (start, end), ints = spiceypy.dafus(spiceypy.dafgs(), 2, 6)
                descriptors.append((float(start), float(end), [int(i) for i in ints]))
        finally:
            spiceypy.dafcls(handle)
        out: list[SegmentDigest] = []
        with path.open("rb") as f:
            for start, end, (*kind, first, last) in descriptors:
                h = hashlib.blake2b(digest_size=16)
                h.update(struct.pack("<2d4q", start, end, *kind))
                f.seek((first - 1) * 8)
                h.update(f.read((last - first + 1) * 8))
                out.append(SegmentDigest(kind[0], start, end, h.digest()))
    except spiceypy.exceptions.SpiceyError, OSError:
        return None
    return out


# SPICE keeps 100,000 segments of all furnished SPKs in memory. Past that it
# rereads the file on each call (~100 ms). Its search is linear in the count,
# so the limit is well below.
_DENSE_SEGMENTS = 10_000
_DAF_RECORD_BYTES = 1024
_SPK_SUMMARY_DOUBLES = 5


def dense_kernels(paths: list[Path]) -> set[Path]:
    """Those of `paths` with more segments than SPICE searches fast."""
    with ThreadPoolExecutor(max_workers=8) as ex:
        counts = ex.map(_segment_count, paths)
        return {
            p for p, n in zip(paths, counts, strict=True) if n and n > _DENSE_SEGMENTS
        }


def _segment_count(path: Path) -> int | None:
    """Read from the DAF summary records: the SPICE calls are not thread-safe."""
    try:
        with path.open("rb") as f:
            head = f.read(_DAF_RECORD_BYTES)
            if not head.startswith(b"DAF/SPK"):
                return None
            order = ">" if head[88:96] == b"BIG-IEEE" else "<"
            (record,) = struct.unpack_from(f"{order}i", head, 76)
            count = 0
            while record:
                f.seek((record - 1) * _DAF_RECORD_BYTES)
                following, _, n = struct.unpack(f"{order}3d", f.read(24))
                count += int(n)
                record = int(following)
    except OSError, struct.error:
        return None
    return count


def write_spk_windows(
    path: Path, windows: list[tuple[float, float]], out: Path
) -> bool:
    """Copy to `out`, whole and in file order, the segments of `path` that
    touch one of `windows`. SPICE gives the same states from both files there.
    False, with no file, when there are none.
    """
    source = spiceypy.dafopr(str(path))
    try:
        segments = []
        spiceypy.dafbfs(source)
        while spiceypy.daffna():
            summary = spiceypy.dafgs(_SPK_SUMMARY_DOUBLES)
            if any(summary[0] <= hi and summary[1] >= lo for lo, hi in windows):
                segments.append((summary, spiceypy.dafgn()))
        if not segments:
            return False
        target = spiceypy.spkopn(str(out), "window", 0)
        try:
            for summary, name in segments:
                spiceypy.spksub(source, summary, name, summary[0], summary[1], target)
        finally:
            spiceypy.dafcls(target)
    finally:
        spiceypy.dafcls(source)
    return True
