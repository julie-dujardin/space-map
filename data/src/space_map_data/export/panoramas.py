"""Surface panoramas: the entries a body's global bundle lists under
`panoramas`, and the sphere textures they point at under `v1/panoramas/`.

A product is exported when it has a position, a capture time and a sphere
texture, and the reuse terms of its release are settled.

Fields that say how well a sphere is known:

- `geometry`: the angular bounds are archival, or fitted by eye.
- `orientation`: how north was established. When it is `unknown`, the entry
  has no north offset and the viewer draws no heading.
- `altitude_m`: the camera was above the surface.
- `hfov_deg`: the width of the mosaic's frame, which holds what the archive
  planned and not what was shot.
- `horizon_deg`: degrees of azimuth where the sphere's pixels hold the
  horizon.
- `distribution`: the terms of the sphere do not allow commercial reuse. The
  values are those of the textures.

Entries are sorted by mission, then by time. Neighbours in the list are
neighbours on the traverse.
"""

import hashlib
import logging
import re
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np
import orjson
from PIL import Image
from tqdm import tqdm

from space_map_data.export.in_place import patch_global_bundles, refresh_versions
from space_map_data.export.sidecar_io import write_atomic
from space_map_data.panoramas.missions import page_id, probe_id
from space_map_data.utils.content_stamp import content_stamps
from space_map_data.utils.paths import CACHE_DIR, EXPORT_DIR, PANORAMA_DERIVED_DIR

logger = logging.getLogger(__name__)

ASSET_DIR = "panoramas"
# What `/view` reads to know which traverses exist before any body bundle is
# fetched.
INDEX_FILE = "panoramas.json"
# Timeline cards show the observed strip at thumbnail size.
PREVIEW_WIDTH = 512
# Threads reading the panoramas' metadata files: each a small read, latency-bound
# on the NAS mount.
_READ_WORKERS = 16


class Product(NamedTuple):
    entry: dict
    image: Path
    preview: Path | None


def _sphere_geometry_is_archival(meta: dict) -> bool:
    return (
        meta.get("grid_geometry_status") != "estimated"
        and meta.get("geometry_status") != "estimated"
    )


def _orientation(meta: dict) -> str | None:
    """How north was established, or None where the archive itself states it."""
    if meta.get("north_azimuth_offset_deg") is None:
        return "unknown"
    status = meta.get("orientation_status")
    return status if status and status != "archival" else None


# The reuse status that keeps a product local. A product that states no reuse
# status is exported.
REUSE_WITHHELD = "permission-pending"

# Reuse is a property of the release, not of each file, so the missions whose
# terms are unsettled are named here too. A product written before the terms
# were recorded carries no reuse field, and must not publish on that silence.
WITHHELD_MISSIONS = frozenset({"zhurong", "yutu-2"})

# How far down the textures' `distribution` ladder a published sphere may be
# drawn, by the reuse status its release records. Absent is open: the reader
# draws it anywhere. Withheld releases never reach this.
DISTRIBUTION_BY_REUSE = {"educational-editorial-informational-only": "non-commercial"}


def _skip_reason(meta: dict) -> str | None:
    if (meta.get("reuse") or {}).get("status") == REUSE_WITHHELD:
        return "reuse permission pending"
    if meta.get("mission") in WITHHELD_MISSIONS:
        return "reuse permission pending for the release"
    if not meta.get("body_id"):
        return "no body id"
    if not meta.get("position"):
        return "no position"
    if not meta.get("image"):
        return "no sphere texture"
    if not (meta.get("start_time") or meta.get("capture_time")):
        return "undated"
    return None


def _seconds(iso: str | None) -> str | None:
    """Drop fractional seconds: a mosaic spans minutes, and the viewer keys
    its URL on this string."""
    return re.sub(r"\.\d+(?=Z$)", "", iso) if iso else None


def _entry(meta: dict) -> dict:
    """The exported shape of one product the caller has found exportable."""
    position = meta["position"]
    coverage = meta.get("coverage") or {}
    source_coverage = meta.get("source_coverage") or {}
    sources = meta.get("sources") or {}
    reuse = meta.get("reuse") or {}
    entry = {
        "id": meta["id"],
        "mission": meta.get("mission"),
        "instrument": meta.get("instrument"),
        "sol": meta.get("sol"),
        "time": _seconds(meta.get("start_time") or meta.get("capture_time")),
        "time_end": _seconds(meta.get("stop_time")),
        "lat": position["latitude"],
        "lon": position["longitude"],
        "elevation_m": position.get("elevation_m"),
        # How far the marker can be from where the camera stood. Absent where
        # the archive states the position outright, which is most of them.
        "position_uncertainty_m": position.get("uncertainty_m"),
        # Set only where the camera was not on the ground, so the viewer can
        # say so rather than let a descent view pass for a surface one.
        "altitude_m": meta.get("observer_altitude_m"),
        "title": meta.get("title"),
        # An unknown north leaves the sphere as rendered; the viewer reads
        # `orientation` and draws no heading rather than a wrong one.
        "north_offset_deg": meta.get("north_azimuth_offset_deg") or 0,
        "orientation": _orientation(meta),
        "geometry": None if _sphere_geometry_is_archival(meta) else "estimated",
        # The archive's own coordinate overlay is still drawn on this texture.
        # Recorded so the imagery can be told apart and replaced, not shown.
        "source_grid": coverage.get("includes_source_grid") or None,
        "azimuth_start_deg": source_coverage.get("azimuth_start_deg"),
        "hfov_deg": coverage.get("horizontal_degrees"),
        "sphere_percent": coverage.get("sphere_percent"),
        "color": meta.get("color"),
        "distribution": DISTRIBUTION_BY_REUSE.get(reuse.get("status") or ""),
        "credit": meta.get("credit"),
        "credit_url": meta.get("reuse_policy_url") or reuse.get("policy_url"),
        "source_url": sources.get("label_url") or meta.get("selected_url"),
    }
    return {k: v for k, v in entry.items() if v is not None}


def load_panoramas(
    derived_dir: Path = PANORAMA_DERIVED_DIR,
) -> dict[str, list[Product]]:
    """Exportable products by body id, each with its texture path, in
    mission-then-time order."""
    by_body: dict[str, list[Product]] = {}
    if not derived_dir.is_dir():
        # An absent cache is indistinguishable from one holding nothing, and the
        # export treats nothing as "delete what was published". The cache lives
        # on a mount, so absence usually means unmounted, not emptied on purpose.
        raise FileNotFoundError(
            f"Panorama cache {derived_dir} is missing. Exporting now would delete"
            " every published panorama. Mount the share, or pass an empty"
            " directory to publish none on purpose."
        )
    catalogs = [
        (path, orjson.loads(path.read_bytes()).get("panoramas", []))
        for path in sorted(derived_dir.glob("*/catalog.json"))
    ]
    skipped: Counter[str] = Counter()
    meta_paths = [
        derived_dir / item["metadata"] for _, items in catalogs for item in items
    ]
    with (
        ThreadPoolExecutor(_READ_WORKERS) as pool,
        tqdm(total=len(meta_paths), desc="Panoramas", unit="pano") as progress,
    ):
        for meta_path, raw in zip(
            meta_paths, pool.map(Path.read_bytes, meta_paths), strict=True
        ):
            progress.update(1)
            meta = orjson.loads(raw)
            reason = _skip_reason(meta)
            if reason:
                skipped[reason] += 1
                logger.debug("Panorama %s not exported: %s", meta.get("id"), reason)
                continue
            folder = meta_path.parent
            preview = folder / meta["preview"] if meta.get("preview") else None
            by_body.setdefault(meta["body_id"], []).append(
                Product(_entry(meta), folder / meta["image"], preview)
            )
    for body_id, entries in by_body.items():
        entries.sort(key=lambda p: (p.entry.get("mission", ""), p.entry["time"]))
        unique, repeats = _dedupe(entries)
        if repeats:
            skipped["repeats a sphere already exported"] += repeats
        kept = _measure_horizons(unique)
        if len(kept) < len(unique):
            skipped["no image in its sphere"] += len(unique) - len(kept)
        by_body[body_id] = kept
    by_body = {body_id: entries for body_id, entries in by_body.items() if entries}
    exported = sum(len(v) for v in by_body.values())
    logger.info(
        "Panoramas: %d of %d exported across %d bodies",
        exported,
        len(meta_paths),
        len(by_body),
    )
    for reason, count in skipped.most_common():
        logger.info("  %6d skipped: %s", count, reason)
    return by_body


def _address(entry: dict) -> tuple:
    """Where and when a panorama was taken, as the archive states it.

    A stop a rover held for days leaves mosaics the archive dates from the
    first frame of the campaign, so this is shared by everything shot there
    rather than unique to one product.
    """
    return entry["time"], entry["lat"], entry["lon"]


# Sphere digests keyed by path, validated by size and mtime. The spheres sit
# on the network mount and only change when re-tiled, so hashing them once
# saves minutes of reads on every later run.
_DIGEST_CACHE_PATH = CACHE_DIR / "panorama_digests.json"


def _sphere_digest(path: Path, digest_cache: dict[str, list]) -> str:
    st = path.stat()
    key = str(path)
    cached = digest_cache.get(key)
    if cached and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
        return cached[2]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    digest_cache[key] = [st.st_size, st.st_mtime_ns, digest]
    return digest


def _load_digest_cache() -> dict[str, list]:
    try:
        return orjson.loads(_DIGEST_CACHE_PATH.read_bytes())
    except OSError, orjson.JSONDecodeError:
        return {}


def _dedupe(entries: list[Product]) -> tuple[list[Product], int]:
    """Everything but the products that repeat a texture already kept.

    Mosaics shot at one stop share a time and a place, and many are the same
    sphere delivered twice under different product names. Those are dropped on
    the bytes rather than on the address, which several genuinely different
    views of a long stop also share.
    """
    crowded = Counter(_address(product.entry) for product in entries)
    seen: dict[tuple, set[str]] = {}
    kept = []
    digest_cache = _load_digest_cache()
    for product in entries:
        address = _address(product.entry)
        # Nothing shares this time and place, so there is nothing it can repeat
        # and no reason to read the sphere back off the disk to find out.
        if crowded[address] == 1:
            kept.append(product)
            continue
        digests = seen.setdefault(address, set())
        digest = _sphere_digest(product.image, digest_cache)
        if digest in digests:
            logger.debug(
                "Panorama %s repeats a sphere already exported",
                product.entry["id"],
            )
            continue
        digests.add(digest)
        kept.append(product)
    _DIGEST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(_DIGEST_CACHE_PATH, orjson.dumps(digest_cache))
    return kept, len(entries) - len(kept)


# Bump when a measure would change: a sphere's digest says nothing about that.
_HORIZON_RECIPE = 2
# Sphere content digest to horizon, which holds across checkouts and moves. One
# file a recipe: checkouts on two recipes share the cache directory.
_HORIZON_CACHE_PATH = CACHE_DIR / f"panorama_horizons_{_HORIZON_RECIPE}.json"
# Kills skip `finally`, and a first run reads every sphere.
_HORIZON_FLUSH_EVERY = 512
_HORIZON_WORKERS = 8
# Texels per degree the alpha is read at: enough to see a stray frame.
_HORIZON_TEXELS = 4
# Alpha at or under this is the encoder's edge, not data.
_HORIZON_ALPHA = 8
# A shorter run is a stray frame or a grid line, and its edge says no tilt.
_HORIZON_MIN_SPAN_DEG = 5
# The band around the level that must hold the view to count as the horizon.
# A camera on a rise sees a true horizon a little under the level, and frames
# are jagged. Over a third is enough: many mosaics stop at their horizon, and
# a grid line fills less.
_HORIZON_BAND_DEG = 3
_HORIZON_BAND_SHARE = 1 / 3
# A tilted mosaic's top edge is one sine wave around the turn. An arc fits any
# wave, so it takes most of a turn. A step between two kinds of view leaves a
# residual over a quarter of the wave's size, and no slope a rover stood on
# passes the largest size.
_TILT_MIN_TURN = 0.75
_TILT_MAX_RESIDUAL_DEG = 5
_TILT_MAX_RESIDUAL_SHARE = 0.25
_TILT_MAX_DEG = 30


def _longest_run_tops(shown: np.ndarray, min_rows: float) -> np.ndarray:
    """First row of each column's longest run of at least `min_rows`, or -1."""
    height, width = shown.shape
    padded = np.zeros((height + 2, width), dtype=np.int8)
    padded[1:-1] = shown
    # Transposed, nonzero walks column by column, so rises pair with falls.
    steps = np.diff(padded, axis=0).T
    columns, starts = np.nonzero(steps == 1)
    _, ends = np.nonzero(steps == -1)
    long_enough = ends - starts >= min_rows
    columns, starts, ends = (
        columns[long_enough],
        starts[long_enough],
        ends[long_enough],
    )
    shortest_first = np.lexsort((ends - starts, columns))
    tops = np.full(width, -1)
    tops[columns[shortest_first]] = starts[shortest_first]
    return tops


def _tilt(shown: np.ndarray) -> np.ndarray:
    """Per column, how far a tilted camera lifts the horizon, in degrees."""
    height, width = shown.shape
    per_degree = height / 180
    tops = _longest_run_tops(shown, _HORIZON_MIN_SPAN_DEG * per_degree)
    azimuth = (np.arange(width) + 0.5) * 2 * np.pi / width
    wave = np.column_stack((np.cos(azimuth), np.sin(azimuth)))
    viewed = tops >= 0
    if viewed.mean() < _TILT_MIN_TURN:
        return np.zeros(width)
    top = 90 - tops[viewed] / per_degree
    design = np.column_stack((np.ones_like(top), wave[viewed]))
    fit = np.linalg.lstsq(design, top, rcond=None)[0]
    residual = np.std(top - design @ fit)
    size = np.hypot(*fit[1:])
    if (
        residual > _TILT_MAX_RESIDUAL_DEG
        or residual > _TILT_MAX_RESIDUAL_SHARE * size
        or size > _TILT_MAX_DEG
    ):
        return np.zeros(width)
    return wave @ fit[1:]


def _held(shown: np.ndarray, tilt: np.ndarray) -> float:
    """The share of azimuths that hold the band, read along `tilt`."""
    height, width = shown.shape
    per_degree = height / 180
    reach = int(_HORIZON_BAND_DEG * per_degree)
    band = (np.arange(-reach, reach) + 0.5) / per_degree
    rows = (90 - (tilt[:, None] + band)) * per_degree
    held = shown[rows.astype(int).clip(0, height - 1), np.arange(width)[:, None]]
    return float((held.mean(axis=1) > _HORIZON_BAND_SHARE).mean())


def horizon_degrees(shown: np.ndarray) -> float:
    """Degrees of azimuth where the view holds the horizon.

    `shown` is the sphere's equirectangular mask, north pole on top. A tilted
    rover's horizon is a wave, so the band is also read along that wave. A dip
    in the view's edge can pass for one, so the better reading stands.
    `hfov_deg` cannot say this: a ring of ground fills a 360° frame.
    """
    level = _held(shown, np.zeros(shown.shape[1]))
    return round(360 * max(level, _held(shown, _tilt(shown))), 1)


def _sphere_horizon(path: Path) -> float | None:
    """None for a file that holds no image: it can show nothing. A failed read
    says nothing about the file, and must not be cached as if it did."""
    size = (360 * _HORIZON_TEXELS, 180 * _HORIZON_TEXELS)
    try:
        with Image.open(path) as im:
            rgba = im if "A" in im.getbands() else im.convert("RGBA")
            alpha = rgba.getchannel("A")
    except OSError as error:
        if error.errno is not None:
            raise
        return None
    resized = alpha.resize(size, Image.Resampling.NEAREST)
    return horizon_degrees(np.asarray(resized) > _HORIZON_ALPHA)


def _load_horizons() -> dict[str, float | None]:
    try:
        stored = orjson.loads(_HORIZON_CACHE_PATH.read_bytes())
    except OSError, orjson.JSONDecodeError:
        return {}
    return stored if isinstance(stored, dict) else {}


def _write_horizons(measured: dict[str, float | None]) -> None:
    # Checkouts share the file: what another one wrote since stays.
    write_atomic(_HORIZON_CACHE_PATH, orjson.dumps(_load_horizons() | measured))


def _measure_horizons(entries: list[Product]) -> list[Product]:
    """Write each sphere's `horizon_deg`, leaving out spheres with no image.
    The export measures, for every builder alike: no label can speak for the
    pixels."""
    stamps = content_stamps([product.image for product in entries])
    digests = {}
    for path, stamp in stamps.items():
        if stamp is None:
            raise FileNotFoundError(f"Panorama sphere {path} is missing")
        digests[path] = stamp["digest"]
    horizons = _load_horizons()
    misses = {d: p for p, d in digests.items() if d not in horizons}
    if misses:
        try:
            with ThreadPoolExecutor(_HORIZON_WORKERS) as pool:
                results = zip(misses, pool.map(_sphere_horizon, misses.values()))
                for done, (digest, horizon) in enumerate(
                    tqdm(results, total=len(misses), desc="Horizons", unit="pano"), 1
                ):
                    horizons[digest] = horizon
                    if done % _HORIZON_FLUSH_EVERY == 0:
                        _write_horizons(horizons)
        finally:
            _write_horizons(horizons)
    kept = []
    for product in entries:
        horizon = horizons[digests[product.image]]
        if horizon is None:
            logger.warning("Panorama %s has no image", product.entry["id"])
            continue
        product.entry["horizon_deg"] = horizon
        kept.append(product)
    return kept


@cache
def _cached() -> dict[str, list[Product]]:
    return load_panoramas()


def panoramas_block(object_id: str) -> list[dict] | None:
    entries = _cached().get(object_id)
    return [p.entry for p in entries] if entries else None


def write_panorama_index(out_dir: Path) -> None:
    """Write `v1/panoramas.json`: every traverse that has coverage, as body
    plus mission with its span and the page it belongs to. The points
    themselves stay in the body bundle."""
    bodies = []
    for body_id, products in sorted(_cached().items()):
        missions: dict[str, list[dict]] = {}
        for product in products:
            missions.setdefault(product.entry.get("mission") or "", []).append(
                product.entry
            )
        summaries = []
        for mission, entries in sorted(missions.items()):
            summary = {
                "mission": mission,
                # Released SDK versions read the craft, not the page.
                "probe": probe_id(mission),
                "page": page_id(mission),
                "count": len(entries),
                "first_time": entries[0]["time"],
                "last_time": entries[-1]["time"],
            }
            summaries.append({k: v for k, v in summary.items() if v is not None})
        bodies.append({"id": body_id, "missions": summaries})
    path = out_dir / INDEX_FILE
    write_atomic(path, orjson.dumps({"bodies": bodies}, option=orjson.OPT_INDENT_2))
    logger.info("Panorama index: %d bodies in %s", len(bodies), path)


def _write_preview(source: Path, target: Path) -> None:
    with Image.open(source) as im:
        im.thumbnail((PREVIEW_WIDTH, PREVIEW_WIDTH))
        im.save(target, "WEBP", quality=80)


def write_panorama_assets(out_dir: Path) -> None:
    """Copy every exportable sphere texture to `v1/panoramas/<id>.webp`, with
    a `<id>-preview.webp` thumbnail beside it."""
    asset_dir = out_dir / ASSET_DIR
    asset_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    wanted: set[Path] = set()
    for entries in _cached().values():
        for entry, image, preview in entries:
            target = asset_dir / f"{entry['id']}{image.suffix}"
            wanted.add(target)
            if not (target.exists() and target.stat().st_size == image.stat().st_size):
                shutil.copyfile(image, target)
                copied += 1
            if preview is None:
                continue
            thumb = asset_dir / f"{entry['id']}-preview.webp"
            wanted.add(thumb)
            if not thumb.exists() or thumb.stat().st_mtime < preview.stat().st_mtime:
                _write_preview(preview, thumb)
                copied += 1
    stale = [p for p in asset_dir.iterdir() if p not in wanted]
    for path in stale:
        path.unlink()
    logger.info(
        "Panorama assets: %d copied, %d stale removed in %s",
        copied,
        len(stale),
        asset_dir,
    )


def _patch_global_bundles(out_dir: Path) -> None:
    """Rewrite `panoramas` on every global bundle: set on the bodies that have
    some, cleared on the ones that no longer do."""
    by_body = _cached()
    seen: set[str] = set()

    def patch(body_id: str, data: dict) -> bool:
        if body_id in by_body:
            data["panoramas"] = [p.entry for p in by_body[body_id]]
            seen.add(body_id)
            return True
        if data.pop("panoramas", None) is not None:
            logger.info("Panoramas: %s has none any more", body_id)
            return True
        return False

    patch_global_bundles(out_dir, patch)
    for body_id in sorted(set(by_body) - seen):
        logger.warning(
            "%s not in any global bundle; its panoramas are unreachable", body_id
        )


def export_panoramas_only() -> None:
    """`space-map-export --only panoramas` — assets plus in-place bundle
    patches, then fresh cache tokens for both classes."""
    out_dir = EXPORT_DIR / "v1"
    metadata_path = out_dir / "metadata.json"
    if not metadata_path.exists():
        raise SystemExit(f"Export dir {out_dir} missing — run a full export first.")
    write_panorama_assets(out_dir)
    write_panorama_index(out_dir)
    _patch_global_bundles(out_dir)
    refresh_versions(out_dir, "objects", ASSET_DIR)
