"""TextureProcessor: drives the per-entry pipelines and DB availability flag."""

import gc
import hashlib
import json
import logging
import shutil
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import cached_property, partial
from pathlib import Path

import numpy as np
import py360convert
from PIL import Image

from space_map_data.constants.manifests.textures import (
    ALT_INFIX,
    LAYER_INFIX,
    TILES_EXTERNAL,
    TILES_ONLY,
    builds_tiers,
    frame_layers,
    layer_files,
    layer_grid,
    load_entries,
    rank_by_body,
)
from space_map_data.download.providers.images import earth_cloud_model
from space_map_data.download.providers.images.earth_cloud_height import (
    HEIGHT_KM,
    PARTS,
    height_path,
)
from space_map_data.export.sidecar_io import mirror_path, write_atomic
from space_map_data.models.object import Object
from space_map_data.utils.db import get_session
from space_map_data.utils.paths import SOURCES_TEXTURES_DIR

from . import charts, cloud_tiles, config, deshade, patches, skybox, tiles
from .alignment import align_cylindrical, entry_alignment
from .encoding import resize, save_webp, size_target, tier_for_size
from .image_io import (
    ChunkedTiff,
    HeightMap,
    colour_ramp,
    colour_values,
    mend_column,
    open_displacement_source,
    open_height_raster,
    open_image,
    open_specular_source,
    place_on_globe,
    raster_size,
)
from .metadata import (
    CLOUD_OUTPUT_RE,
    any_export_over_cap,
    cloud_frame_id,
    cube_exposure,
    drawing_digest,
    expand_entry_files,
    refresh_metadata_from_yaml,
    scraped_attribution,
    stale_metadata_reason,
)
from .unit_maps import open_units

log = logging.getLogger(__name__)


def _height_fields(entry: dict, layer: dict) -> dict:
    """How the samples of a height raster are read: the file's own statement,
    unless the patch's file or the entry says otherwise. A file that fills
    its gaps from a coarser model also gives the side of its blocks."""
    fields = {
        "unit": layer.get("height_unit") or entry.get("height_unit") or "m",
        **{
            key: layer.get(f"height_{key}", entry.get(f"height_{key}"))
            for key in ("scale", "offset", "nodata")
        },
    }
    # The fields are part of the version of a patch. Other files keep theirs.
    for key in ("fill_block", "shift_m"):
        if layer.get(key):
            fields[key] = layer[key]
    return fields


def _height_signature(fields: dict) -> dict:
    """The fields of a height raster as part of a version. A file with fill
    also counts how its fill is read."""
    if "fill_block" in fields:
        return {**fields, "fill_recipe": tiles.FILL_RECIPE}
    return fields


def _patch_raster(
    path: Path, layer: dict, entry: dict, coding: tiles.HeightCoding | None
) -> patches.Raster:
    """A file of a patch: heights for a height pyramid, else brightness. A
    polar stereographic file is read on the cap of its pole."""
    gamma, shift_m = layer.get("gamma"), layer.get("shift_m")
    fill = bool(layer.get("fill_zeros"))
    if tiles.is_polar(path):
        if coding is None:
            return tiles.open_polar_region_layer(path, gamma, shift_m, fill)
        return tiles.open_polar_height_region_layer(
            path, **_height_fields(entry, layer)
        )
    if coding is None:
        return tiles.open_region_layer(path, gamma, shift_m, fill)
    return tiles.open_height_region_layer(path, **_height_fields(entry, layer))


def _described_files(names: list[str]) -> dict:
    """A layer's files for the descriptor: listed, or counted past a few."""
    if len(names) <= 16:
        return {"files": names}
    return {"file_count": len(names), "first_file": names[0], "last_file": names[-1]}


# The sibling layers that get a tile pyramid, by entry type. Clouds have a
# builder of their own, `cloud_tiles`.
_TILED_SIBLINGS = {
    "cylindrical_displacement": config.DISPLACEMENT_SUFFIX,
    "cylindrical_specular": config.SPECULAR_SUFFIX,
    "cylindrical_night_lights": config.NIGHT_SUFFIX,
    "cylindrical_glow": config.GLOW_SUFFIX,
}

# The cube type whose source also gets a pyramid, in linear light. The
# starless cube does not: the glow reads it at 256 px a face.
_SKY_TYPE = "cubemap_skybox"

# The emissive sibling layers, by entry type. Only the renderer tells them
# apart: night lights glow on the unlit side, a glow on both.
_EMISSIVE_SIBLINGS = {
    "cylindrical_night_lights": config.NIGHT_SUFFIX,
    "cylindrical_glow": config.GLOW_SUFFIX,
}

# A cloud snapshot's model picture: ``{MODEL_TIER}_{frame}.webp``. It is
# lossless, so the order of its heights holds exactly.
MODEL_TIER = "model"

# Cloud frames encoded at once. Each holds up to about 1.4 GB. Pillow and numpy
# release the GIL for nearly all of the work.
_CLOUD_WORKERS = 4


def _coverage_runs(slots: list[str]) -> list[list[str]]:
    """``[first, last]`` slot id for each contiguous run of snapshots.

    Built from every slot on disk, repeats included: a frozen upstream still
    describes that time, it just doesn't change the picture. Only a missing
    slot breaks a run, which is what the renderer must not hold a frame across.
    """
    step = timedelta(hours=config.CLOUDS_SLOT_HOURS)
    runs: list[list[str]] = []
    previous: datetime | None = None
    for fid in slots:
        moment = datetime.strptime(fid, "%Y%m%d%H").replace(tzinfo=UTC)
        if previous is not None and moment - previous == step:
            runs[-1][1] = fid
        else:
            runs.append([fid, fid])
        previous = moment
    return runs


def _source_digest(path: Path, cached: dict | None) -> dict:
    """sha256 of ``path``, reused from ``cached`` while its size and mtime hold.

    A slot can be composed again, so a digest keyed by frame id alone would go
    stale.
    """
    stat = path.stat()
    signature = [stat.st_size, int(stat.st_mtime)]
    if cached and cached.get("signature") == signature:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return {"signature": signature, "sha256": digest.hexdigest()}


def _cloud_mask(frame: str) -> Path:
    """The stored mask of a ``YYYYMMDDHH`` frame."""
    return config.EARTH_CLOUDS_DIR.joinpath(
        frame[:4], frame[4:6], frame[6:8], f"{frame[8:]}.png"
    )


def _cloud_digest(mask: Path, height: Path, cached: dict | None) -> dict:
    """Digests of a snapshot's mask and height, and ``sha256`` of the pair."""
    cached = cached or {}
    parts = {
        "mask": _source_digest(mask, cached.get("mask")),
        "height": _source_digest(height, cached.get("height")),
    }
    pair = hashlib.sha256(
        (parts["mask"]["sha256"] + parts["height"]["sha256"]).encode()
    )
    return {**parts, "sha256": pair.hexdigest()}


def _model_digest(path: Path, height: str, cached: dict | None) -> dict:
    """Digest of a stored model picture, with the sha256 of its slot's
    ``height``, the models it is made of and the current recipe of the first,
    so that a recipe bump changes it."""
    source = _source_digest(path, cached)
    models = (
        source["models"]
        if source is cached
        else list(earth_cloud_model.models_of(path))
    )
    model = earth_cloud_model.MODELS.get(models[0]) if models else None
    return {
        "signature": source["signature"],
        "sha256": source["sha256"],
        "height": height,
        "models": models,
        "recipe": model and model.recipe,
    }


def _distinct_frames(
    object_id: str, slots: list[str], digests: dict[str, dict]
) -> list[str]:
    """``slots`` without those whose digest repeats the one before: upstream
    freezes for days at a time, and a held picture needs one file."""
    frames = [
        slot
        for i, slot in enumerate(slots)
        if i == 0 or digests[slot]["sha256"] != digests[slots[i - 1]]["sha256"]
    ]
    if len(frames) < len(slots):
        log.info(
            "clouds %s: %d of %d slots repeat the frame before them",
            object_id,
            len(slots) - len(frames),
            len(slots),
        )
    return frames


class _CloudSet:
    """The pictures of one kind of the cloud snapshots, ``{tier}_{frame}.webp``
    in ``out_dir``: the tiers of a layout, or the model pictures.

    ``digests``, ``frames`` and ``tiers`` cover the finished frames only. A
    digest in the metadata means that all files of its frame are complete.
    """

    def __init__(
        self,
        out_dir: Path,
        names: tuple[str, ...],
        frames: list[str],
        digests: dict[str, dict],
        unchanged: set[str],
        encode: Callable[[str], list[str]],
    ) -> None:
        """``digests`` are those of every slot, ``unchanged`` the slots whose
        digest is that of the last run. ``encode`` writes the files of a frame
        and returns their tiers, none for a frame without a picture."""
        self.out_dir = out_dir
        self.names = names
        self.encode = encode
        self._frames = frames
        self._digests = digests
        self.pending = [
            frame
            for frame in frames
            if frame not in unchanged
            or not (out_dir / f"{names[0]}_{frame}.webp").exists()
        ]
        self._unfinished = set(self.pending)
        self._blank: set[str] = set()
        self.tiers = sorted(
            name
            for frame in self.frames[:1]
            for name in names
            if (out_dir / f"{name}_{frame}.webp").exists()
        )

    @property
    def digests(self) -> dict[str, dict]:
        return {f: d for f, d in self._digests.items() if f not in self._unfinished}

    @property
    def frames(self) -> list[str]:
        without = self._unfinished | self._blank
        return [frame for frame in self._frames if frame not in without]

    def finish(self, frame: str, written: list[str]) -> None:
        self._unfinished.remove(frame)
        if not written:
            self._blank.add(frame)
        if frame == self.pending[0] or not self.tiers:
            self.tiers = sorted(written)

    def prune(self) -> None:
        """Delete the files of the frames that are not in the set."""
        frames = set(self._frames)
        stale = [
            path
            for path in self.out_dir.glob("*.webp")
            if (m := CLOUD_OUTPUT_RE.match(path.name))
            and m.group(1) in self.names
            and m.group(2) not in frames
        ]
        for path in stale:
            path.unlink()
        if stale:
            log.info(
                "removed %d stale cloud files from %s", len(stale), self.out_dir.name
            )


def _encode_clouds(sets: list[_CloudSet], save: Callable[[], None]) -> None:
    """Encode the pending frames of ``sets``. ``save`` stores their state
    before the first write and after each frame, so a stopped run goes on from
    there. The first error stops the run."""
    save()
    for cloud_set in sets:
        cloud_set.out_dir.mkdir(parents=True, exist_ok=True)
        cloud_set.prune()
    pool = ThreadPoolExecutor(_CLOUD_WORKERS)
    jobs = {
        pool.submit(cloud_set.encode, frame): (cloud_set, frame)
        for cloud_set in sets
        for frame in cloud_set.pending
    }
    try:
        for job in as_completed(jobs):
            cloud_set, frame = jobs.pop(job)
            cloud_set.finish(frame, job.result())
            save()
    finally:
        pool.shutdown(cancel_futures=True)
        # The frames that were still being encoded when the run stopped.
        for job, (cloud_set, frame) in jobs.items():
            if not job.cancelled() and job.exception() is None:
                cloud_set.finish(frame, job.result())
        save()


def _write_cloud_model(frame: str, out_dir: Path) -> list[str]:
    """Write the model picture of ``frame``, and return its tier. A stored
    picture of another recipe gives none."""
    path = out_dir / f"{MODEL_TIER}_{frame}.webp"
    picture = earth_cloud_model.served(frame)
    if picture is None:
        path.unlink(missing_ok=True)
        return []
    Image.fromarray(picture).save(path, "webp", lossless=True, quality=100)
    return [MODEL_TIER]


def _cloud_stack_block(stack: _CloudSet, models: _CloudSet) -> dict:
    """The ``stack`` block of the metadata."""
    block: dict = {
        "id": config.EARTH_CLOUD_STACK_ID,
        "tiers": stack.tiers,
        "frames": stack.frames,
        "height_km": HEIGHT_KM,
        "digests": stack.digests,
        "model_digests": models.digests,
    }
    if frames := models.frames:
        block["model"] = {
            "frames": frames,
            "coverage": _coverage_runs(frames),
            "fields": list(earth_cloud_model.FIELDS),
            "height_km": HEIGHT_KM,
            "wind_ms": earth_cloud_model.WIND_MS,
        }
    return block


def _refresh_cloud_credits(meta_path: Path, download_meta: dict) -> None:
    """Patch the fields from the download sidecar (license, attribution,
    artist_impression) onto an existing cloud metadata.json on skip, so a
    credit edit ships with no re-encode. Clouds have their own metadata
    shape, so ``refresh_metadata_from_yaml`` does not cover them."""
    try:
        current = json.loads(meta_path.read_text())
    except OSError, json.JSONDecodeError:
        return
    desired = {
        "license": download_meta.get("license"),
        "attribution": download_meta.get("attribution"),
        "artist_impression": download_meta.get("artist_impression"),
    }
    if all(current.get(k) == v for k, v in desired.items()):
        return
    current.update(desired)
    meta_path.write_text(json.dumps(current, indent=2))
    log.info(
        "refreshed cloud credits from download metadata: %s", meta_path.parent.name
    )


class TextureProcessor:
    def __init__(self) -> None:
        self._raw_meta: list[dict] = load_entries(SOURCES_TEXTURES_DIR)

    @cached_property
    def _bundles(self) -> dict[str, str]:
        """Where each surface map exports to, once the candidates for a body
        have been ranked against each other. Derived from the entries rather
        than set up front, so it holds however the processor was built."""
        return rank_by_body(self._raw_meta)

    def _reset_texture_available(self) -> None:
        session = get_session()
        session.query(Object).update({Object.map_texture_available: False})
        session.commit()

    def _mark_texture_available(
        self, object_id: str, layer: dict | None = None
    ) -> None:
        """Flag that the body has a default map, which a ``layer`` is not."""
        if layer:
            return
        session = get_session()
        session.query(Object).filter(Object.id == object_id).update(
            {Object.map_texture_available: True}
        )
        session.commit()

    def _export(
        self,
        img: Image.Image | HeightMap,
        object_id: str,
        out_dir: Path,
        filename_suffix: str = "",
    ) -> dict[str, dict]:
        """Export image at applicable sizes; promotes largest to lossless high if source is below the high tier.

        ``filename_suffix`` is appended to each tier name in the on-disk file
        (e.g. ``"_01"`` → ``low_01.webp``); the returned dict is still keyed
        by bare tier name so callers can nest under a frame key.
        """
        w, h = img.size
        capped = min(max(w, h), config.WEBP_MAX)
        sizes = [s for s in config.EXPORT_SIZES if s < capped]
        sizes.append(capped)

        exports: dict[str, dict] = {}
        nulls = isinstance(img, HeightMap)
        draw = img.resized if isinstance(img, HeightMap) else partial(resize, img)

        for size in sizes:
            tier = tier_for_size(size)
            rec = save_webp(
                draw(size),
                out_dir / f"{tier}{filename_suffix}.webp",
                lossless=False,
                exact=nulls,
            )
            exports[tier] = rec

            target = size_target(size)
            if target and rec["size_bytes"] > target:
                log.warning(
                    "%s/%s%s.webp: %.0f KiB exceeds %d KiB target",
                    object_id,
                    tier,
                    filename_suffix,
                    rec["size_bytes"] / 1024,
                    target // 1024,
                )

        # If no high was produced (source ≤ 8192), promote the largest export to high
        # as a lossless copy — but only if it's small enough to be worth it
        if "high" not in exports:
            largest_rec = exports[max(exports, key=lambda t: exports[t]["width"])]
            if largest_rec["size_bytes"] < 300 * 1024:
                exports["high"] = save_webp(
                    draw(largest_rec["width"]),
                    out_dir / f"high{filename_suffix}.webp",
                    lossless=True,
                    exact=nulls,
                )

        return exports

    def _try_skip(
        self,
        out_dir: Path,
        entry: dict,
        *,
        attribution_file: str,
        label: str,
    ) -> bool:
        """Refresh yaml fields and return True if processing can be skipped.

        Returns False when metadata is missing, the entry's shape has
        diverged from the on-disk metadata (monthly frame-count/template
        change, or a fresher clouds snapshot on disk), or any export
        exceeds the file cap. In all other cases yaml-sourced fields are
        patched into the existing metadata.json and the texture is marked
        available.
        """
        meta_path = mirror_path(out_dir / "metadata.json")
        if not meta_path.exists():
            return False

        try:
            existing = json.loads(meta_path.read_text())
        except OSError, json.JSONDecodeError:
            existing = {}

        reason = stale_metadata_reason(existing, entry)
        if reason:
            log.info("reprocessing %s: %s", label, reason)
            return False

        if any_export_over_cap(out_dir):
            log.info(
                "reprocessing %s: existing export(s) exceed %.1f MiB cap",
                label,
                config.MAX_FILE_BYTES / 1024 / 1024,
            )
            return False

        log.debug("skipping %s (already processed, use force=True to reprocess)", label)
        refresh_metadata_from_yaml(out_dir, entry, attribution_file)
        self._mark_texture_available(entry["body"], entry.get("layer"))
        return True

    def _prune_stale_tiers(self, out_dir: Path, exports: dict, object_id: str) -> None:
        """Drop tier files a reprocess no longer produces (e.g. after a tier-size
        or source change) — leftovers would ship alongside fresh exports."""
        for tier in ("low", "medium", "high"):
            if tier in exports:
                continue
            stale = out_dir / f"{tier}.webp"
            if stale.exists():
                stale.unlink()
                log.info("removed stale export %s/%s.webp", object_id, tier)

    def _write_metadata(
        self,
        out_dir: Path,
        entry: dict,
        *,
        source_file: str,
        attribution_file: str,
        source_dims: list[int] | None,
        exports: dict,
        extra_fields: dict | None = None,
    ) -> None:
        """Build and write metadata.json; mark the texture available.

        ``source_file`` is what gets recorded in metadata (the literal raw
        filename or the monthly template); ``attribution_file`` is the
        concrete filename used to look up scraped attribution (the first
        frame for monthly entries).
        """
        self._mark_texture_available(entry["body"], entry.get("layer"))
        attribution = entry.get("attribution") or scraped_attribution(attribution_file)
        metadata: dict = {
            # The bundle, not the body: a sibling layer and a body's
            # second-best map both live beside it under their own name, and
            # this is what the renderer builds their URLs from.
            "id": out_dir.name,
            "source": entry["source"],
            "organisation": entry["organisation"],
            "license": entry.get("license"),
            "distribution": entry.get("distribution"),
            "artist_impression": entry.get("artist_impression"),
            "fallback_only": entry.get("fallback_only"),
            "layer": entry.get("layer"),
            "observers": entry.get("observers"),
            "attribution": attribution,
            "description": entry.get("description"),
            "type": entry["type"],
            **(extra_fields or {}),
            "source_file": source_file,
            "source_dimensions": source_dims,
            "drawing": drawing_digest(entry),
            "processed_at": datetime.now(UTC).isoformat(),
            "exports": exports,
        }
        meta_path = mirror_path(out_dir / "metadata.json")
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(metadata, indent=2))

    def process_all(self, force: bool = False) -> None:
        """Process all textures listed in the manifests.

        Warns about any image files in RAW_DIR not referenced by the metadata.
        """
        # Ranking raises on a bad manifest: first, while the flags still stand.
        _ = self._bundles
        self._reset_texture_available()
        # `known_files` only gates the RAW_DIR untracked-files check below, so
        # we restrict it to entries actually sourced from raw/. misc/ entries
        # have their own per-subdir manifests and aren't expected in raw/.
        known_files: set[str] = set()
        for entry in self._raw_meta:
            if entry["_source_dir"] == config.RAW_DIR:
                known_files.update(expand_entry_files(entry))

        for entry in self._raw_meta:
            if not builds_tiers(entry):
                continue
            if entry.get("type") == "cylindrical_monthly":
                self._process_monthly(entry, force=force)
                continue
            if entry.get("type") == "cylindrical_specular":
                self._process_specular(entry, force=force)
                continue
            if entry.get("type") in _EMISSIVE_SIBLINGS:
                self._process_emissive(entry, force=force)
                continue
            if entry.get("type") == "cylindrical_displacement":
                self._process_displacement(entry, force=force)
                continue
            if entry.get("type") in config.CUBEMAP_TIER_SIZES:
                self._process_skybox(entry, force=force)
                continue
            missing = [
                name
                for name in expand_entry_files(entry)
                if not (entry["_source_dir"] / name).exists()
            ]
            if missing:
                log.warning("listed in metadata but not found: %s", missing[0])
                continue
            self.process(entry["_source_dir"] / entry["file"], force=force)
        self._prune_stale_variants()

        self._process_clouds(force=force)

        for f in sorted(config.RAW_DIR.iterdir()):
            if f.suffix.lower() in config.IMAGE_EXTS and f.name not in known_files:
                log.warning("untracked file not in the texture manifests: %s", f.name)

    def process(self, src: Path | str, force: bool = False) -> Path:
        """Process a raw texture into WebP exports.

        Reads body info from the root texture manifest.
        Exports are written to PROCESSED_DIR/<object_id>/ alongside a metadata.json.
        Returns the output directory.
        """
        src = Path(src)
        entries = [b for b in self._raw_meta if b.get("file") == src.name]
        if not entries:
            log.warning("%s not found in the texture manifests", src.name)
            return config.PROCESSED_DIR
        # A file may also be listed as the source of a pyramid alone, or of
        # another sort of map.
        entry = next(
            (b for b in entries if builds_tiers(b) and b.get("type") == "cylindrical"),
            None,
        )
        if entry is None:
            log.debug("skipping %s (no tiers asked for in the manifest)", src.name)
            return config.PROCESSED_DIR

        object_id = self._bundles.get(src.name)
        if object_id is None:
            log.debug("skipping %s (not a ranked map)", src.name)
            return config.PROCESSED_DIR
        out_dir = config.PROCESSED_DIR / object_id

        if not force and self._try_skip(
            out_dir, entry, attribution_file=src.name, label=src.name
        ):
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)
        path = charts.compose(entry, src.parent) if charts.is_chart(entry) else src
        if entry.get("colour_from_scale"):
            img = colour_values(
                path,
                entry["layer"]["scale"],
                entry.get("values"),
                entry.get("lat_range"),
                entry.get("dead_columns"),
                [[src.parent / name for name in row] for row in layer_grid(entry)],
                [src.parent / name for name in entry.get("masks", [])],
            )
        elif "units" in entry:
            img = open_units(path, entry["units"])
        elif charts.is_chart(entry):
            img = open_image(path)
        else:
            img = open_image(path, nodata=entry.get("nodata"))
        source_dims = (
            [img.width, img.height]
            if "units" in entry
            else raster_size(path, entry.get("values"))
        )
        if "dead_column" in entry:
            # The manifest counts the columns of the file. A wide file is averaged.
            block = max(1, source_dims[0] // img.width)
            img = mend_column(img, min(entry["dead_column"] // block, img.width - 1))
        if (
            "lat_range" in entry
            and not entry.get("colour_from_scale")
            and not charts.is_chart(entry)
        ):
            img = place_on_globe(img, entry["lat_range"])
        img = align_cylindrical(img, **entry_alignment(entry))
        exports = self._export(img, object_id, out_dir)
        self._prune_stale_tiers(out_dir, exports, object_id)

        self._write_metadata(
            out_dir,
            entry,
            source_file=src.name,
            attribution_file=src.name,
            source_dims=source_dims,
            exports=exports,
            extra_fields={"alignment": entry_alignment(entry)},
        )
        log.info("processed %s → %s (%d exports)", src.name, object_id, len(exports))
        return out_dir

    def process_tiles(self, force: bool = False) -> None:
        """Build a tile pyramid for every map but those with a builder of
        their own. Drop the pyramids of maps that are gone, and the ones that
        a new build replaced."""
        sources: dict[str, dict] = {}
        # Masks that ride in the alpha of their body's colour tiles, by body.
        alphas: dict[str, dict] = {}
        for entry in self._raw_meta:
            if entry.get("skip"):
                continue
            if entry.get("tiles") is False:
                continue
            if entry.get("tiles_alpha"):
                alphas[entry["body"]] = entry
            pyramid_id = self._pyramid_id(entry)
            if pyramid_id is None:
                continue
            current = sources.get(pyramid_id)
            dedicated = entry.get("tiles") == TILES_ONLY
            if current is None or (dedicated and current.get("tiles") != TILES_ONLY):
                sources[pyramid_id] = entry
            elif dedicated:
                log.warning(
                    "%s: %s already has a tile source, ignoring",
                    entry.get("file", entry["body"]),
                    pyramid_id,
                )
        for body in alphas.keys() - sources.keys():
            log.warning("%s: no colour pyramid takes its tiles_alpha mask", body)
        for pyramid_id, entry in sources.items():
            if entry.get("tiles") == TILES_EXTERNAL:
                log.debug("skipping tiles for %s (built outside ingest)", pyramid_id)
                continue
            alpha = alphas.get(pyramid_id) if pyramid_id == entry["body"] else None
            if alpha and entry.get("patches"):
                # A patch redraws tiles as RGB and would drop the mask.
                raise ValueError(f"{pyramid_id}: patches on a pyramid with alpha")
            self._process_tiles(entry, pyramid_id, force=force, alpha=alpha)
            self._process_patches(entry, pyramid_id)
        self._process_cloud_tiles(force=force)

        for root in (
            config.TILES_PROCESSED_DIR,
            mirror_path(config.TILES_METADATA_DIR),
        ):
            if not root.exists():
                continue
            for child in root.iterdir():
                # A stopped build of a map waits for its next run: it can hold
                # days of work. A pyramid that a new build replaced goes.
                name = child.name.removesuffix(".building")
                if (
                    child.is_dir()
                    and name not in sources
                    and name
                    not in (config.EARTH_CLOUDS_OBJECT_ID, config.EARTH_CLOUD_STACK_ID)
                ):
                    shutil.rmtree(child)
                    log.info("removed stale tile pyramid %s", child)

    def _process_cloud_tiles(self, force: bool = False) -> None:
        """Build the pyramids of every cloud snapshot, in the older set and,
        where the bundle has one, the stacked set (see ``cloud_tiles``)."""
        bundle_path = mirror_path(
            config.PROCESSED_DIR / config.EARTH_CLOUDS_OBJECT_ID / "metadata.json"
        )
        if not bundle_path.exists():
            return
        bundle = json.loads(bundle_path.read_text())
        stack = bundle.get("stack")
        described = {
            key: bundle.get(key)
            for key in ("source", "organisation", "license", "attribution")
        }
        self._cloud_pyramids(bundle, described, stacked=False, force=force)
        if stack:
            self._cloud_pyramids(bundle, described, stacked=True, force=force)

    def _cloud_pyramids(
        self, bundle: dict, credit: dict, *, stacked: bool, force: bool
    ) -> None:
        """Build the pyramid of every snapshot of one set, newest first, and
        drop those of snapshots that are gone. The descriptor's ``since`` is the
        first snapshot from which on all that the set's tiers show have one."""
        object_id = (
            config.EARTH_CLOUD_STACK_ID if stacked else config.EARTH_CLOUDS_OBJECT_ID
        )
        version = cloud_tiles.STACK_VERSION if stacked else cloud_tiles.VERSION
        out_dir = config.TILES_PROCESSED_DIR / object_id
        meta_path = mirror_path(config.TILES_METADATA_DIR / object_id / "metadata.json")
        existing: dict = {}
        if meta_path.exists() and not force:
            existing = json.loads(meta_path.read_text())
            if existing.get("version") != version:
                existing = {}
        frames = set(bundle["stack"]["frames"] if stacked else bundle["frames"])
        digests: dict[str, dict] = {
            frame: digest
            for frame, digest in (existing.get("digests") or {}).items()
            if frame in frames
        }

        def save(since: str) -> None:
            metadata = {
                "id": object_id,
                **credit,
                "description": bundle.get("description"),
                "type": bundle["type"],
                "version": version,
                "tile_size": config.TILE_SIZE,
                "max_level": cloud_tiles.MAX_LEVEL,
                "patches": cloud_tiles.patches(credit, version),
                "since": since,
                "digests": digests,
                "processed_at": datetime.now(UTC).isoformat(),
            }
            write_atomic(meta_path, json.dumps(metadata, indent=2).encode())

        since = None
        for frame in sorted(frames, reverse=True):
            mask = _cloud_mask(frame)
            caps = {
                cap: config.EARTH_CLOUD_CAPS_DIR / cap / f"{frame}.png"
                for cap in tiles.CAP_FOLDERS
            }
            heights = (
                {part: height_path(part, frame) for part in PARTS} if stacked else {}
            )
            if not all(
                path.exists() for path in (mask, *caps.values(), *heights.values())
            ):
                break
            # A map is written after its caps, so its digest covers them.
            known = digests.get(frame)
            digest = (
                _cloud_digest(mask, heights["map"], known)
                if stacked
                else _source_digest(mask, known)
            )
            since = frame
            if (
                known is None
                or known["sha256"] != digest["sha256"]
                or not (out_dir / frame).exists()
            ):
                count, size = cloud_tiles.build(
                    mask, caps, out_dir / frame, heights or None
                )
                log.info(
                    "tiled clouds %s %s: %d tiles, %.1f MiB",
                    object_id,
                    frame,
                    count,
                    size / 2**20,
                )
                digests[frame] = digest
                # A stopped run goes on from here.
                save(since)
        if since is None:
            return
        save(since)
        for child in out_dir.iterdir():
            if child.name not in frames:
                shutil.rmtree(child)
                log.info("removed stale cloud tiles %s/%s", object_id, child.name)

    def _pyramid_id(self, entry: dict) -> str | None:
        """The bundle a pyramid refines: it shares the id of that bundle's
        tiers, whichever entry those come from. None for what is not tiled."""
        type_ = entry.get("type", "")
        if type_ in ("cylindrical", "cylindrical_monthly"):
            # An entry written for a pyramid refines the bundle whose tiers
            # come from its file: a body with a second map can sharpen both.
            # With a file of its own it refines the body's best map.
            bundle = self._bundles.get(entry.get("file", ""))
            if bundle is None and entry.get("tiles") == TILES_ONLY:
                return entry["body"]
            return bundle
        if entry.get("tiles_alpha"):
            return None
        if type_ == _SKY_TYPE:
            return entry["body"]
        suffix = _TILED_SIBLINGS.get(type_)
        return None if suffix is None else f"{entry['body']}{suffix}"

    def _process_tiles(
        self, entry: dict, pyramid_id: str, force: bool, alpha: dict | None = None
    ) -> None:
        """Build one pyramid. ``alpha`` is a mask entry whose ``tiles_alpha``
        file becomes the alpha of the tiles."""
        source_dir = entry["_source_dir"]
        alpha_path = alpha["_source_dir"] / alpha["tiles_alpha"] if alpha else None
        is_height = entry["type"] == "cylindrical_displacement"
        light = tiles.LightCoding() if entry["type"] == _SKY_TYPE else None
        coloured = bool(entry.get("colour_from_scale"))
        # One pyramid per frame; a single-frame map has one, unnamed.
        frames: dict[str, list[dict]]
        if entry["type"] == "cylindrical_monthly":
            frames = {
                f"{frame:02d}": [layer]
                for frame, layer in enumerate(frame_layers(entry), 1)
            }
        else:
            frames = {"": [entry, *(entry.get("insets") or [])]}
        base_specs = [spec for specs in frames.values() for spec in specs]
        brightness_specs = entry.get("brightness") or []

        missing = [
            name
            for spec in (*base_specs, *brightness_specs, *(entry.get("sheets") or []))
            for name, _ in layer_files(spec)
            if not (source_dir / name).exists()
        ]
        if alpha_path and not alpha_path.exists():
            missing.append(alpha_path.name)
        if missing:
            log.warning(
                "tile source missing for %s: %d files, first %s",
                pyramid_id,
                len(missing),
                missing[0],
            )
            return

        if charts.is_chart(entry):
            # The drawn map covers the whole globe with its gaps in grey, and its
            # name holds a digest of what it is made of.
            path = charts.compose(entry, source_dir)
            source_dir = path.parent
            entry = {k: v for k, v in entry.items() if k not in ("lat_range", "nodata")}
            entry["file"] = path.name
            frames = {"": [entry]}
            base_specs = [entry]

        alignment = entry_alignment(entry)
        height_fields = {
            key: entry.get(key)
            for key in ("height_unit", "height_scale", "height_offset", "height_nodata")
        }

        def signed_files(spec: dict) -> dict:
            if "grid" not in spec:
                path = source_dir / spec["file"]
                return {"file": spec["file"], "size": path.stat().st_size}
            return {
                "files": [
                    [name, (source_dir / name).stat().st_size]
                    for name, _ in layer_files(spec)
                ]
            }

        def blank_of(spec: dict) -> tuple[int, int, int] | None:
            """The colour of the ground outside a map's band of latitude."""
            banded = spec is entry and spec.get("lat_range")
            taken = (
                is_height
                or light is not None
                or entry["type"] == "cylindrical_specular"
            )
            return config.NO_DATA_RGB if banded and not taken else None

        signature: dict = {
            "recipe": tiles.RECIPE,
            "tile_size": config.TILE_SIZE,
            "max_level": entry.get("tiles_max_level"),
            "alignment": alignment,
            "nodata_fill_km": entry.get("nodata_fill_km"),
            "layers": [
                {
                    **signed_files(spec),
                    "lat_range": spec.get("lat_range"),
                    **{k: spec.get(k, v) for k, v in height_fields.items()},
                    **(
                        {"dead_column": spec["dead_column"]}
                        if "dead_column" in spec
                        else {}
                    ),
                    **({"blank": blank} if (blank := blank_of(spec)) else {}),
                    **(
                        {"nodata": [spec["nodata"], config.NO_DATA_RGB]}
                        if "nodata" in spec
                        else {}
                    ),
                }
                for spec in base_specs
            ],
        }
        sharpen_sigma = entry.get("sharpen_sigma", config.TILE_SHARPEN_SIGMA)
        if brightness_specs:
            signature["brightness"] = {
                "recipe": tiles.SHARPEN_RECIPE,
                "sigma": sharpen_sigma,
                "range": config.TILE_SHARPEN_RANGE,
                "layers": [
                    {
                        "files": [
                            [name, (source_dir / name).stat().st_size]
                            for name, _ in layer_files(spec)
                        ],
                        "lat_range": spec.get("lat_range"),
                        "projection": spec.get("projection"),
                        "alignment": entry_alignment(spec),
                        **({"gamma": spec["gamma"]} if spec.get("gamma") else {}),
                    }
                    for spec in brightness_specs
                ],
            }
            if entry.get("soften_colour"):
                signature["brightness"]["soften_colour"] = True
        if alpha_path:
            assert alpha is not None
            signature["alpha"] = {
                "file": alpha_path.name,
                "size": alpha_path.stat().st_size,
                "type": alpha["type"],
                "alignment": entry_alignment(alpha),
                "quality": config.TILE_ALPHA_QUALITY,
            }
        if "null_km" in entry:
            signature["null"] = {
                "recipe": tiles.NULL_RECIPE,
                "km": entry["null_km"],
            }
        if light is not None:
            signature["light_gamma"] = light.gamma
        if coloured:
            signature["values"] = {
                "recipe": tiles.VALUES_RECIPE,
                "drawing": drawing_digest(entry),
            }
        # The colour a sparse pyramid shows where its layers have no data.
        ocean: tuple[int, int, int] | None = None
        if entry.get("tiles_ocean"):
            red, green, blue = entry["tiles_ocean"]
            ocean = (red, green, blue)
            signature["ocean"] = {"recipe": tiles.OCEAN_RECIPE, "colour": ocean}
        version = tiles.signature_version(signature)
        credit = {
            "id": pyramid_id,
            "source": entry["source"],
            "organisation": entry["organisation"],
            "license": entry.get("license"),
            "distribution": entry.get("distribution"),
            "artist_impression": entry.get("artist_impression"),
            "observers": entry.get("observers"),
            "attribution": entry.get("attribution")
            or scraped_attribution(layer_files(base_specs[0])[0][0]),
            "description": entry.get("description"),
            "type": entry["type"],
            "height_accuracy_m": entry.get("height_accuracy_m"),
            "height_accuracy_nearby_m": entry.get("height_accuracy_nearby_m"),
        }

        out_dir = config.TILES_PROCESSED_DIR / pyramid_id
        meta_path = mirror_path(
            config.TILES_METADATA_DIR / pyramid_id / "metadata.json"
        )
        # Built aside, so a failed run never leaves half a pyramid in place.
        # The first part to build tells whether what is there can be kept.
        building = out_dir.with_name(f"{out_dir.name}.building")
        first = next(iter(frames))
        # A run that stopped before the descriptor named its build left the
        # saves in the pyramid it had just put in place.
        if not building.exists() and tiles.resumable(out_dir / first, version):
            out_dir.rename(building)
        pending = building.exists() and tiles.resumable(building / first, version)
        existing = (
            json.loads(meta_path.read_text())
            if meta_path.exists() and out_dir.exists()
            else None
        )
        current = existing and existing.get("version") == version
        if existing and current and not (force or pending):
            if any(existing.get(k) != v for k, v in credit.items()):
                meta_path.write_text(json.dumps({**existing, **credit}, indent=2))
                log.info("refreshed tile credits from yaml: %s", pyramid_id)
            log.debug("skipping tiles for %s (already built)", pyramid_id)
            return

        brightness = [
            self._open_brightness_layer(source_dir, spec) for spec in brightness_specs
        ]
        described = [
            {
                **_described_files([name for name, _ in layer_files(spec)]),
                "source": spec["source"],
                "dimensions": layer.dimensions,
                "full_width": layer.width,
                "lat_range": spec.get("lat_range"),
                "role": "brightness",
            }
            for spec, layer in zip(brightness_specs, brightness)
        ]

        alpha_layer = None
        if alpha_path:
            assert alpha is not None
            alpha_layer = tiles.Layer(
                ChunkedTiff(alpha_path),
                tiles.Placement(
                    lat_top=90.0, lat_bottom=-90.0, **entry_alignment(alpha)
                ),
            )
            described.append(
                {
                    "file": alpha_path.name,
                    "source": alpha["source"],
                    "dimensions": alpha_layer.dimensions,
                    "full_width": alpha_layer.width,
                    "role": "alpha",
                }
            )

        if building.exists() and not pending:
            shutil.rmtree(building)
        max_level = entry.get("tiles_max_level")
        stats: tiles.PyramidStats | None = None
        cap_stats: tiles.PyramidStats | None = None
        parts: list[Path] = []
        coding: tiles.HeightCoding | tiles.LightCoding | tiles.ValueCoding | None = (
            light
        )
        if coloured:
            coding = tiles.ValueCoding(
                colour_ramp(entry["layer"]["scale"], entry.get("values"))
            )
        for frame, specs in frames.items():
            layers = []
            quanta = []
            for spec in specs:
                grid = [[source_dir / name for name in row] for row in layer_grid(spec)]
                path = grid[0][0]
                lat_bottom, lat_top = spec.get("lat_range") or (-90.0, 90.0)
                placement = tiles.Placement(
                    lat_top=lat_top, lat_bottom=lat_bottom, **alignment
                )
                if is_height:
                    raster = open_height_raster(
                        path,
                        unit=spec.get("height_unit")
                        or height_fields["height_unit"]
                        or "m",
                        scale=spec.get("height_scale", height_fields["height_scale"]),
                        offset=spec.get(
                            "height_offset", height_fields["height_offset"]
                        ),
                        nodata=spec.get(
                            "height_nodata", height_fields["height_nodata"]
                        ),
                        # Earth's merged grid is tens of gigabytes compressed.
                        chunked=tiles.is_compressed(path),
                    )
                    quanta.append(tiles.height_quantum_km(raster))
                    layers.append(
                        replace(
                            tiles.height_layer(raster, placement),
                            repair=bool(entry.get("repair_gaps")),
                        )
                    )
                elif light is not None:
                    layers.append(tiles.open_light_layer(path, placement))
                elif coloured:
                    layers.append(
                        tiles.open_value_layer(path, placement, entry.get("values"))
                    )
                elif entry["type"] == "cylindrical_specular":
                    mask = np.asarray(open_specular_source(path))
                    layers.append(tiles.Layer(mask, placement))
                else:
                    layer = tiles.open_colour_grid(
                        grid, placement, spec.get("dead_column")
                    )
                    if brightness_specs and entry.get("soften_colour"):
                        layer = tiles.softened(layer, sharpen_sigma)
                    if blank := blank_of(spec):
                        layer = replace(layer, blank=blank)
                    if "nodata" in spec:
                        layer = replace(layer, nodata=spec["nodata"])
                    layers.append(layer)
            if max_level is None:
                max_level = tiles.finest_level(
                    max(layer.width for layer in (*layers, *brightness))
                )
            if stats is None or cap_stats is None:
                stats = tiles.PyramidStats.empty(max_level)
                cap_stats = tiles.PyramidStats.empty(max_level)
                described[:0] = [
                    {
                        **(
                            {"file": spec["file"]}
                            if "file" in spec
                            else _described_files(
                                [name for name, _ in layer_files(spec)]
                            )
                        ),
                        "source": spec["source"],
                        "dimensions": layer.dimensions,
                        "full_width": layer.width,
                        "lat_range": spec.get("lat_range"),
                    }
                    for spec, layer in zip(specs, layers)
                ]
            if is_height:
                lo, hi, gaps = tiles.height_range_km(layers)
                nulls = "null_km" in entry
                if gaps and not nulls:
                    raise ValueError(
                        f"{pyramid_id}: {gaps} samples have no height, and the "
                        "entry has no `null_km`"
                    )
                coding = tiles.HeightCoding.for_range(
                    lo, hi, min(quanta), entry.get("nodata_fill_km"), nulls
                )
                layers = [replace(layer, shares=nulls) for layer in layers]
                log.info(
                    "%s: %.3f..%.3f km in %.2f m steps, %d source px unmapped",
                    pyramid_id,
                    lo,
                    hi,
                    coding.step_km * 1000,
                    gaps,
                )
            name = f"{pyramid_id} {frame}".strip()
            shared = (layers, max_level, coding, brightness, sharpen_sigma, version)
            builder = tiles.PyramidBuilder(
                name,
                layers,
                building / frame,
                *shared[1:],
                alpha=alpha_layer,
                ocean=ocean,
            )
            stats.add(builder.build())
            parts.append(Path(frame))
            if max_level >= tiles.CapBuilder.min_level:
                for folder, north in tiles.CAP_FOLDERS.items():
                    cap = tiles.CapBuilder(
                        f"{name} {folder} cap",
                        north,
                        layers,
                        building / frame / folder,
                        *shared[1:],
                        alpha=alpha_layer,
                        ocean=ocean,
                    )
                    cap_stats.add(cap.build())
                    parts.append(Path(frame, folder))
            # The builders keep the frame's layers until the next frame's
            # replace them: what they read goes now, or two months stay held.
            for layer in layers:
                layer.release()
        assert stats is not None and cap_stats is not None and max_level is not None
        # The old pyramid serves until the new one takes its place. Its delete
        # can take hours, so the sweep at the end of the run does it.
        retired = out_dir.with_name(f"{out_dir.name}.retired")
        if out_dir.exists():
            if retired.exists():
                shutil.rmtree(retired)
            out_dir.rename(retired)
        building.rename(out_dir)

        metadata: dict = {
            **credit,
            "version": version,
            "tile_size": config.TILE_SIZE,
            "max_level": max_level,
            "layers": described,
            "levels": stats.levels(),
            "cap_levels": cap_stats.levels(tiles.CapBuilder.min_level),
            "processed_at": datetime.now(UTC).isoformat(),
        }
        if entry["type"] == "cylindrical_monthly":
            metadata["frames"] = len(frames)
        if alpha is not None:
            # The layer that the alpha of the tiles holds.
            metadata["alpha"] = "specular"
        if ocean:
            metadata["ocean"] = list(ocean)
        if isinstance(coding, tiles.HeightCoding):
            metadata["displacement_bias_km"] = coding.bias_km
            metadata["displacement_scale_km"] = coding.step_km * tiles.HEIGHT_LEVELS
            metadata["absolute_radius"] = bool(entry.get("absolute_radius", False))
            if coding.nulls:
                metadata["null_km"] = entry["null_km"]
        if light is not None:
            metadata["light_gamma"] = light.gamma
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(metadata, indent=2))
        # Last: until the descriptor names this build, the saves are all that
        # keeps the next run from starting it over.
        for part in parts:
            tiles.clear_state(out_dir / part)
        log.info(
            "tiled %s: levels 0-%d, %d tiles, %.2f GiB",
            pyramid_id,
            max_level,
            sum(stats.tiles) + sum(cap_stats.tiles),
            (sum(stats.size_bytes) + sum(cap_stats.size_bytes)) / 2**30,
        )

    def _process_patches(self, entry: dict, pyramid_id: str) -> None:
        """Build the patches of a pyramid that are not there, and take out the
        ones its entry no longer names."""
        out_dir = config.TILES_PROCESSED_DIR / pyramid_id
        meta_path = mirror_path(
            config.TILES_METADATA_DIR / pyramid_id / "metadata.json"
        )
        if not (out_dir.exists() and meta_path.exists()):
            return
        metadata = json.loads(meta_path.read_text())
        built = {patch["id"]: patch for patch in metadata.get("patches") or []}
        wanted = {spec["id"]: spec for spec in entry.get("patches") or []}
        if not (built or wanted):
            self._drop_copies(pyramid_id, set())
            return
        source_dir = entry["_source_dir"]
        base_level = metadata["max_level"]
        # A height pyramid: its patches are heights in its own coding.
        coding = None
        if "displacement_scale_km" in metadata:
            coding = tiles.HeightCoding(
                metadata["displacement_bias_km"],
                metadata["displacement_scale_km"] / tiles.HEIGHT_LEVELS,
                metadata["displacement_bias_km"],
            )

        def save() -> None:
            metadata["patches"] = list(built.values())
            if not built:
                del metadata["patches"]
            meta_path.write_text(json.dumps(metadata, indent=2))

        for patch_id in built.keys() - wanted.keys():
            gone = built.pop(patch_id)
            patches.remove(out_dir / gone.get("cap", ""), base_level, gone)
            save()
            log.info("removed patch %s of %s", patch_id, pyramid_id)

        # Mosaics with their Sun's shading taken out, kept for the next build.
        # A source out of reach for a run keeps its copies.
        copies_dir = config.DESHADED_DIR / pyramid_id
        kept_copies: set[str] = set()
        kept_mosaics: list[str] = []

        for patch_id, spec in wanted.items():
            files = [name for layer in spec["files"] for name, _ in layer_files(layer)]
            terrain = None
            if spec.get("deshade"):
                terrain = self._site_terrain(entry["body"], patch_id)
                if terrain is None:
                    log.error(
                        "patch %s %s: no terrain model to deshade it by",
                        pyramid_id,
                        patch_id,
                    )
                    continue
            missing = [
                path
                for path in [source_dir / name for name in files]
                + [path for path, _ in terrain or []]
                if not path.exists()
            ]
            if missing:
                log.warning(
                    "patch source missing for %s %s: %s",
                    pyramid_id,
                    patch_id,
                    missing[0].name,
                )
                if terrain is not None:
                    kept_mosaics.extend(files)
                continue
            sigma = spec.get("sharpen_sigma", config.PATCH_SIGMA)
            signature: dict = {
                "recipe": patches.RECIPE,
                "pyramid": metadata["version"],
                "sigma": sigma,
                "max_level": spec.get("tiles_max_level"),
                # A shift and the filling of zeros count only where they are
                # given, so other patches keep their versions.
                "files": [
                    [name, (source_dir / name).stat().st_size, layer.get("gamma")]
                    + [
                        layer[key]
                        for key in ("shift_m", "fill_zeros")
                        if layer.get(key)
                    ]
                    for layer in spec["files"]
                    for name, _ in layer_files(layer)
                ],
            }
            if coding is not None:
                signature["recipe"] = patches.HEIGHT_RECIPE
                signature["heights"] = [
                    _height_signature(_height_fields(entry, layer))
                    for layer in spec["files"]
                ]
            copy_keys: dict[str, str] = {}
            if terrain is not None:
                signature["deshade"] = [
                    deshade.RECIPE,
                    [
                        [path.name, path.stat().st_size, _height_signature(how)]
                        for path, how in terrain
                    ],
                ]
                for name in files:
                    copy_keys[name] = tiles.signature_version(
                        {
                            "mosaic": [name, (source_dir / name).stat().st_size],
                            "deshade": signature["deshade"],
                        }
                    )
                    kept_copies.add(deshade.copy_name(name, copy_keys[name]))
            version = tiles.signature_version(signature)
            credit = {
                key: spec.get(key)
                for key in (
                    "id",
                    "name",
                    "source",
                    "organisation",
                    "license",
                    "attribution",
                )
            }
            current = built.get(patch_id)
            if current and current["version"] == version:
                if any(current.get(key) != value for key, value in credit.items()):
                    built[patch_id] = {**current, **credit}
                    save()
                continue

            try:
                models = [
                    tiles.open_height_region_layer(path, **how)
                    for path, how in terrain or []
                ]
                rasters = []
                for layer in spec["files"]:
                    for name, _ in layer_files(layer):
                        path = source_dir / name
                        if models and coding is None:
                            path = deshade.deshaded(
                                path, models, copy_keys[name], copies_dir
                            )
                        rasters.append(_patch_raster(path, layer, entry, coding))
                # A cap patch goes in the cap's folder.
                chart_dir = out_dir / patches.chart(rasters)
                # Built aside, and the tiles it replaces stay until it is
                # whole: a stopped build leaves the pyramid as it was.
                building = chart_dir / f".patch-{patch_id}"
                if building.exists():
                    shutil.rmtree(building)
                builder = patches.PatchBuilder(
                    f"{pyramid_id} {patch_id}",
                    chart_dir,
                    base_level,
                    rasters,
                    building,
                    sigma,
                    spec.get("tiles_max_level"),
                    coding,
                )
            except ValueError as error:
                # A file this build cannot place: the other patches still can.
                log.error("patch %s %s: %s", pyramid_id, patch_id, error)
                continue
            # The tiles of the first level are the widest. One that two
            # patches share would be written by each without the other's
            # detail, and deleted with either.
            reach = builder.tile_range(base_level + 1)
            shared = [
                other["id"]
                for other in built.values()
                if other["id"] != patch_id
                and other.get("cap", "") == builder.chart
                and patches.share_tiles(
                    reach,
                    patches.first_range(
                        base_level, other["max_level"], other["x"], other["y"]
                    ),
                )
            ]
            if shared:
                log.error(
                    "patch %s %s shares tiles with %s: they belong in one patch",
                    pyramid_id,
                    patch_id,
                    shared[0],
                )
                continue
            stats = builder.build()
            if current:
                del built[patch_id]
                save()
                patches.remove(out_dir / current.get("cap", ""), base_level, current)
            patches.put_in_place(building, chart_dir, patch_id)
            x0, x1, y0, y1 = builder.tile_range(builder.level)
            built[patch_id] = {
                **credit,
                **({"cap": builder.chart} if builder.chart else {}),
                "version": version,
                "max_level": builder.level,
                "map_levels": builder.map_levels,
                "x": [x0, x1],
                "y": [y0, y1],
                "files": files,
                "full_width": builder.full_width,
                "bounds": {
                    edge: round(getattr(builder, edge), 6)
                    for edge in ("west", "east", "south", "north")
                },
                "levels": stats.levels(base_level + 1),
                "processed_at": datetime.now(UTC).isoformat(),
            }
            save()
            log.info(
                "patched %s %s: levels %d-%d, %d tiles, %.2f GiB",
                pyramid_id,
                patch_id,
                base_level + 1,
                builder.level,
                sum(stats.tiles),
                sum(stats.size_bytes) / 2**30,
            )

        self._drop_copies(pyramid_id, kept_copies, kept_mosaics)

    @staticmethod
    def _drop_copies(
        pyramid_id: str, keep: set[str], mosaics: Sequence[str] = ()
    ) -> None:
        """Delete the deshaded copies of a pyramid that are not in ``keep``
        and not of one of ``mosaics``."""
        folder = config.DESHADED_DIR / pyramid_id
        if not folder.exists():
            return
        for copy in folder.iterdir():
            if copy.name in keep or any(deshade.copy_of(copy.name, m) for m in mosaics):
                continue
            copy.unlink()
            log.info("removed deshaded copy %s", copy.name)

    def _site_terrain(self, body: str, patch_id: str) -> list[tuple[Path, dict]] | None:
        """The terrain models of a site: the files of the patch of the same id
        in the body's height pyramid, and how each is read."""
        for entry in self._raw_meta:
            if (
                entry.get("skip")
                or entry.get("type") != "cylindrical_displacement"
                or entry["body"] != body
            ):
                continue
            for spec in entry.get("patches") or []:
                if spec["id"] == patch_id:
                    found = [
                        (entry["_source_dir"] / name, _height_fields(entry, layer))
                        for layer in spec["files"]
                        for name, _ in layer_files(layer)
                    ]
                    return found or None
        return None

    def _open_brightness_layer(self, source_dir: Path, spec: dict) -> tiles.Source:
        lat_bottom, lat_top = spec.get("lat_range") or (-90.0, 90.0)
        placement = tiles.Placement(
            lat_top=lat_top, lat_bottom=lat_bottom, **entry_alignment(spec)
        )
        grid = [[source_dir / name for name in row] for row in layer_grid(spec)]
        if spec.get("projection") == "polar_stereographic":
            return tiles.open_polar_brightness_layer(
                grid[0][0], placement, spec.get("gamma")
            )
        return tiles.open_brightness_layer(grid, placement, spec.get("gamma"))

    def _process_specular(self, entry: dict, force: bool = False) -> Path:
        """Process a `cylindrical_specular` entry.

        Output goes to ``{body}_specular/`` — a sibling of the surface texture
        and ``_clouds`` bundle; the renderer routes it into whichever material
        slot (roughness, specular intensity) it sees fit. The source is a
        ready-made grayscale mask, used as-is.
        """
        src = entry["_source_dir"] / entry["file"]
        if not src.exists():
            log.warning("specular source missing: %s", entry["file"])
            return config.PROCESSED_DIR

        object_id = f"{entry['body']}{config.SPECULAR_SUFFIX}"
        out_dir = config.PROCESSED_DIR / object_id

        # Helpers (`_try_skip`, `_write_metadata`, `_mark_texture_available`)
        # all key off entry["body"]. Override it to the suffixed export id so
        # the on-disk metadata.json's `id` matches the directory — same
        # convention `_process_clouds` uses for `naif-399_clouds`. The DB
        # update for `naif-399_specular` is a harmless no-op (no such row).
        entry = {**entry, "body": object_id}

        if not force and self._try_skip(
            out_dir, entry, attribution_file=src.name, label=object_id
        ):
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)
        img = open_specular_source(src)
        source_dims = [img.width, img.height]
        img = align_cylindrical(img, **entry_alignment(entry))
        exports = self._export(img, object_id, out_dir)
        self._prune_stale_tiers(out_dir, exports, object_id)

        self._write_metadata(
            out_dir,
            entry,
            source_file=src.name,
            attribution_file=src.name,
            source_dims=source_dims,
            exports=exports,
            extra_fields={"alignment": entry_alignment(entry)},
        )
        log.info(
            "processed specular %s → %s (%d exports)", src.name, object_id, len(exports)
        )
        return out_dir

    def _process_emissive(self, entry: dict, force: bool = False) -> Path:
        """Process a `cylindrical_night_lights` or `cylindrical_glow` entry.

        Output goes to ``{body}_night/`` or ``{body}_glow/``, a sibling of the
        surface texture with the single-frame shape of ``_specular``. The
        image is a plain RGB cylindrical map.
        """
        src = entry["_source_dir"] / entry["file"]
        if not src.exists():
            log.warning("emissive source missing: %s", entry["file"])
            return config.PROCESSED_DIR

        object_id = f"{entry['body']}{_EMISSIVE_SIBLINGS[entry['type']]}"
        out_dir = config.PROCESSED_DIR / object_id

        # The helpers key off entry["body"], and the metadata `id` is the bundle.
        entry = {**entry, "body": object_id}

        if not force and self._try_skip(
            out_dir, entry, attribution_file=src.name, label=object_id
        ):
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)
        img = open_image(src)
        source_dims = [img.width, img.height]
        img = align_cylindrical(img, **entry_alignment(entry))
        exports = self._export(img, object_id, out_dir)
        self._prune_stale_tiers(out_dir, exports, object_id)

        self._write_metadata(
            out_dir,
            entry,
            source_file=src.name,
            attribution_file=src.name,
            source_dims=source_dims,
            exports=exports,
            extra_fields={"alignment": entry_alignment(entry)},
        )
        log.info(
            "processed emissive %s → %s (%d exports)",
            src.name,
            object_id,
            len(exports),
        )
        return out_dir

    def _process_displacement(self, entry: dict, force: bool = False) -> Path:
        """Process a `cylindrical_displacement` entry — height-map sibling.

        Output goes to ``{body}_displacement/`` (single-frame, like ``_specular``).
        Records the km at texel 0/255 so the renderer scales displacement true.
        """
        src = entry["_source_dir"] / entry["file"]
        if not src.exists():
            log.warning("displacement source missing: %s", entry["file"])
            return config.PROCESSED_DIR

        object_id = f"{entry['body']}{config.DISPLACEMENT_SUFFIX}"
        out_dir = config.PROCESSED_DIR / object_id

        # The helpers key off entry["body"], and the metadata `id` is the bundle.
        entry = {**entry, "body": object_id}

        if not force and self._try_skip(
            out_dir, entry, attribution_file=src.name, label=object_id
        ):
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)
        img, elev_min_km, elev_max_km = open_displacement_source(
            src,
            entry_alignment(entry),
            unit=entry.get("height_unit", "m"),
            scale=entry.get("height_scale"),
            offset=entry.get("height_offset"),
            nodata=entry.get("height_nodata"),
            null_km=entry.get("null_km"),
        )
        source_dims = list(img.size)
        exports = self._export(img, object_id, out_dir)
        self._prune_stale_tiers(out_dir, exports, object_id)

        self._write_metadata(
            out_dir,
            entry,
            source_file=src.name,
            attribution_file=src.name,
            source_dims=source_dims,
            exports=exports,
            extra_fields={
                "alignment": entry_alignment(entry),
                # Value km = bias + scale·texel. For absolute_radius grids the
                # renderer subtracts its sphere radius and skips triaxial.
                "displacement_bias_km": elev_min_km,
                "displacement_scale_km": elev_max_km - elev_min_km,
                "absolute_radius": bool(entry.get("absolute_radius", False)),
                **({"null_km": entry["null_km"]} if "null_km" in entry else {}),
            },
        )
        log.info(
            "processed displacement %s → %s (%d exports, %.2f..%.2f km)",
            src.name,
            object_id,
            len(exports),
            elev_min_km,
            elev_max_km,
        )
        return out_dir

    def _process_skybox(self, entry: dict, force: bool = False) -> Path:
        """Process a cube entry (``config.CUBEMAP_TIER_SIZES``) from an HDR
        equirectangular EXR.

        Loads the source EXR linear-light, applies an exposure-bumped Reinhard
        tonemap, projects to six cubemap faces (px, nx, py, ny, pz, nz) at
        each tier size, and writes one WebP per face per tier:
        ``{tier}_{face}.webp`` under ``PROCESSED_DIR/<body>/``. A single
        metadata.json records the face list, tier sizes, and per-file size
        records (nested ``{tier: {face: rec}}``).

        The starless map is read at the size the glow reads it, so its faces
        are averaged down in linear light, as the GPU's mips average the
        skybox's, and kept lossless.

        Skip semantics mirror the other processors: ``_try_skip`` short-
        circuits when metadata exists, the entry shape is unchanged, and no
        export exceeds the size cap.
        """
        src = entry["_source_dir"] / entry["file"]
        if not src.exists():
            log.warning("skybox source missing: %s", entry["file"])
            return config.PROCESSED_DIR

        object_id = entry["body"]
        out_dir = config.PROCESSED_DIR / object_id
        tier_sizes = config.CUBEMAP_TIER_SIZES[entry["type"]]
        starless = entry["type"] == "cubemap_starless"
        downsample = 1 if starless else config.SKYBOX_DOWNSAMPLE
        exposure = cube_exposure(entry)

        if not force and self._try_skip(
            out_dir, entry, attribution_file=src.name, label=f"{object_id} skybox"
        ):
            return out_dir

        # Pre-flight: the streaming loader downsamples to ~384 MiB and
        # py360convert's 4K-per-face cubemap working set adds another ~1 GiB;
        # 2 GiB available is comfortable headroom.
        SKYBOX_MIN_AVAILABLE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
        avail = skybox.mem_available_bytes()
        if avail is not None and avail < SKYBOX_MIN_AVAILABLE_BYTES:
            log.error(
                "skybox %s: insufficient memory (%.1f GiB available, need ≥%d GiB); "
                "close other apps and rerun",
                object_id,
                avail / 1024**3,
                SKYBOX_MIN_AVAILABLE_BYTES / 1024**3,
            )
            return config.PROCESSED_DIR

        out_dir.mkdir(parents=True, exist_ok=True)

        log.info("loading + tonemapping skybox EXR %s (streaming)…", src.name)
        ldr_equirect = skybox.load_and_tonemap_streaming(src, downsample, exposure)
        h, w, _ = ldr_equirect.shape
        # Source dims for metadata are the *original* EXR dimensions, not the
        # downsampled working buffer — record both via the explicit factor.
        src_w = w * downsample
        src_h = h * downsample
        gc.collect()

        exports: dict[str, dict[str, dict]] = {}
        # A face at the equirect's own sampling: a quarter of its width.
        work_size = w // 4 if starless else max(tier_sizes.values())
        log.info("extracting cubemap faces at %dpx…", work_size)
        # Single e2c pass; the tiers are made from it below.
        raw_faces = py360convert.e2c(
            ldr_equirect, face_w=work_size, mode="bilinear", cube_format="dict"
        )
        # Remap py360convert's F/R/B/L/U/D keys to WebGL axis labels.
        work_faces = {config.PY360_TO_FACE[k]: v for k, v in raw_faces.items()}
        del ldr_equirect, raw_faces
        gc.collect()

        for tier, face_size in tier_sizes.items():
            tier_exports: dict[str, dict] = {}
            for face in config.SKYBOX_FACES:
                if starless:
                    img = Image.fromarray(
                        skybox.mean_down(work_faces[face], work_size // face_size),
                        mode="RGB",
                    )
                else:
                    img = Image.fromarray(work_faces[face], mode="RGB")
                    if face_size != work_size:
                        img = img.resize(
                            (face_size, face_size), Image.Resampling.LANCZOS
                        )
                rec = save_webp(img, out_dir / f"{tier}_{face}.webp", lossless=starless)
                tier_exports[face] = rec

                target = size_target(face_size)
                if target and rec["size_bytes"] > target:
                    log.warning(
                        "%s/%s_%s.webp: %.0f KiB exceeds %d KiB target",
                        object_id,
                        tier,
                        face,
                        rec["size_bytes"] / 1024,
                        target // 1024,
                    )
            exports[tier] = tier_exports
        del work_faces
        gc.collect()

        self._write_metadata(
            out_dir,
            entry,
            source_file=src.name,
            attribution_file=src.name,
            source_dims=[src_w, src_h],
            exports=exports,
            extra_fields={
                "encoding": "webp",
                "frame": "j2000",
                "faces": list(config.SKYBOX_FACES),
                "tiers": list(tier_sizes),
                "tier_face_size": dict(tier_sizes),
                "exposure": exposure,
                "working_equirect_size": [w, h],
                "downsample_from_source": downsample,
            },
        )
        log.info(
            "processed skybox %s → %s (%d faces × %d tiers)",
            src.name,
            object_id,
            len(config.SKYBOX_FACES),
            len(tier_sizes),
        )
        return out_dir

    def _process_monthly(self, entry: dict, force: bool = False) -> Path:
        """Process a ``cylindrical_monthly`` entry: one body, ``frames`` frames.

        Each frame's tier files land as ``{tier}_{NN}.webp`` in the body's
        directory; one ``metadata.json`` records all of them with ``exports``
        keyed by zero-padded month string.

        Skip semantics mirror ``process()``: if metadata exists and no export
        exceeds the file cap, the image work is skipped and only the
        yaml-sourced fields are refreshed. Use ``force=True`` to redo the
        webp encoding (e.g. after changing tier sizes).
        """
        object_id = entry["body"]
        out_dir = config.PROCESSED_DIR / object_id
        layers = frame_layers(entry)
        file_template = entry["file"]
        expected_files = expand_entry_files(entry)
        source_dir: Path = entry["_source_dir"]

        missing = [f for f in expected_files if not (source_dir / f).exists()]
        if missing:
            for f in missing:
                log.warning("monthly source missing: %s", f)
            if len(missing) == len(layers):
                # Nothing to process at all; bail before touching out_dir.
                return config.PROCESSED_DIR

        if not force and self._try_skip(
            out_dir,
            entry,
            attribution_file=expected_files[0],
            label=f"{object_id} monthly",
        ):
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)

        # Strip prior flat-layout outputs (low/medium/high.webp) when migrating
        # a body from a single-frame entry to a monthly one. Leaving them
        # around would ship stale assets the renderer might pick up.
        for stale in ("low.webp", "medium.webp", "high.webp"):
            stale_path = out_dir / stale
            if stale_path.exists():
                stale_path.unlink()
                log.info("removed stale single-frame export %s", stale_path.name)

        all_exports: dict[str, dict[str, dict]] = {}
        source_dims: list[int] | None = None

        align = entry_alignment(entry)
        for frame, layer in enumerate(layers, 1):
            src = source_dir / layer["file"]
            if not src.exists():
                continue
            img = open_image(src)
            if source_dims is None:
                source_dims = [img.width, img.height]
            img = align_cylindrical(img, **align)
            suffix = f"_{frame:02d}"
            exports = self._export(img, object_id, out_dir, suffix)
            all_exports[f"{frame:02d}"] = exports

        if not all_exports:
            # Every source was missing — we logged per-file warnings above.
            return out_dir

        tier_count = len(next(iter(all_exports.values())))
        self._write_metadata(
            out_dir,
            entry,
            source_file=file_template,
            attribution_file=expected_files[0],
            source_dims=source_dims,
            exports=all_exports,
            extra_fields={"frames": len(layers), "alignment": align},
        )
        log.info(
            "processed %s → %s monthly (%d frames × %d tiers)",
            file_template,
            object_id,
            len(all_exports),
            tier_count,
        )
        return out_dir

    def _process_clouds(self, force: bool = False) -> None:
        """Dispatch each entry in ``CLOUD_SOURCES`` to the timeseries or static path.

        Per-body cloud sources live under ``CLOUDS_DIR/<name>/``. The name
        maps to a body id, NAIF or an exoplanet page id, and the processed
        bundle lands at ``PROCESSED_DIR/<body_id>_clouds/``. Directories with image files at
        the top level are treated as a single static texture (e.g. Venus);
        directories holding a date tree of snapshots go through the
        timeseries path (e.g. Earth).
        """
        for subdir_name, body_id in config.CLOUD_SOURCES.items():
            src_dir = config.CLOUDS_DIR / subdir_name
            if not src_dir.exists():
                log.debug("clouds: %s does not exist, skipping", src_dir)
                continue
            top_images = [
                p
                for p in src_dir.iterdir()
                if p.is_file() and p.suffix.lower() in config.IMAGE_EXTS
            ]
            if top_images:
                self._process_clouds_static(body_id, src_dir, top_images, force=force)
            else:
                self._process_clouds_timeseries(body_id, src_dir, force=force)
        self._prune_stale_clouds()

    def _prune_stale_clouds(self) -> None:
        """Delete cloud bundles for bodies no longer in ``CLOUD_SOURCES``."""
        wanted = {
            config.clouds_object_id(body_id)
            for body_id in config.CLOUD_SOURCES.values()
        }
        self._prune_bundles(
            lambda name: name.endswith(config.CLOUDS_SUFFIX) and name not in wanted
        )

    def _prune_stale_variants(self) -> None:
        """Delete the bundles of alternates and instrument layers that no
        manifest names."""
        wanted = set(self._bundles.values())
        self._prune_bundles(
            lambda name: (
                (ALT_INFIX in name or LAYER_INFIX in name) and name not in wanted
            )
        )

    @staticmethod
    def _prune_bundles(stale: Callable[[str], bool]) -> None:
        """Delete each bundle whose name is ``stale``, with its metadata. The
        export reads the bundles off disk, so one ships until it goes."""
        for root in (config.PROCESSED_DIR, mirror_path(config.PROCESSED_DIR)):
            if not root.exists():
                continue
            for bundle in root.iterdir():
                if bundle.is_dir() and stale(bundle.name):
                    log.info("pruning stale bundle: %s", bundle)
                    shutil.rmtree(bundle)

    def _process_clouds_timeseries(
        self, body_id: str, src_dir: Path, force: bool = False
    ) -> Path:
        """Process a date-tree of cloud-cover snapshots into per-frame WebP exports.

        Walks every PNG under ``src_dir`` (a ``YYYY/MM/DD/HH.png`` tree
        written by a snapshot downloader), derives a sortable
        ``YYYYMMDDHH`` frame id from each path, and exports as
        ``{tier}_{frame_id}.webp`` under ``{body_id}_clouds/``. A single
        top-level metadata.json carries the union of frames; per-frame
        ``size_bytes`` / ``source_file`` are intentionally omitted — they'd
        just repeat across thousands of snapshots.

        Earth's frames that have a height are also written in the stacked set
        (see ``cloud_tiles``) to ``EARTH_CLOUD_STACK_ID``: the tiers with the
        height of the cloud tops, and the model pictures. ``stack`` in the
        same metadata describes them. A frame gets its stacked files on the
        first run after its height lands; the older set does not depend on
        heights.

        Only the frames whose PNG is new or changed are encoded, and outputs
        for vanished snapshots are deleted. ``force=True`` re-encodes every
        frame. The metadata of a stopped run describes the finished frames, and
        the next run encodes the others.
        """
        pngs = sorted(src_dir.rglob("*.png"))
        if not pngs:
            log.warning("no cloud snapshots in %s", src_dir)
            return config.PROCESSED_DIR

        inputs: list[tuple[str, Path]] = []
        seen: set[str] = set()
        for p in pngs:
            fid = cloud_frame_id(p)
            if fid is None:
                log.warning(
                    "cloud snapshot at unexpected path: %s",
                    p.relative_to(src_dir).as_posix(),
                )
                continue
            if fid in seen:
                continue
            seen.add(fid)
            inputs.append((fid, p))
        slots = [fid for fid, _ in inputs]
        coverage = _coverage_runs(slots)
        existing: dict = {}

        object_id = config.clouds_object_id(body_id)
        out_dir = config.PROCESSED_DIR / object_id
        meta_path = mirror_path(out_dir / "metadata.json")
        stacked = object_id == config.EARTH_CLOUDS_OBJECT_ID

        download_meta_path = src_dir / "metadata.json"
        download_meta: dict = {}
        if download_meta_path.exists():
            try:
                download_meta = json.loads(download_meta_path.read_text())
            except OSError, json.JSONDecodeError:
                log.warning(
                    "failed to read clouds download metadata at %s", download_meta_path
                )

        if not force and meta_path.exists():
            try:
                existing = json.loads(meta_path.read_text())
            except OSError, json.JSONDecodeError:
                existing = {}
        # Cached digests keep a rerun off a full rehash.
        cached_digests: dict = {} if force else dict(existing.get("digests") or {})
        digests = {
            fid: _source_digest(src, cached_digests.get(fid)) for fid, src in inputs
        }
        cached_stack: dict = {} if force else dict(existing.get("stack") or {})
        cached_stack_digests: dict = dict(cached_stack.get("digests") or {})
        stack_digests = {
            fid: _cloud_digest(
                src,
                height,
                {**cached_stack_digests.get(fid, {}), "mask": digests[fid]},
            )
            for fid, src in inputs
            if stacked and (height := height_path("map", fid)).exists()
        }
        # The model picture of a slot is made of its stored picture and its
        # height.
        cached_models: dict = dict(cached_stack.get("model_digests") or {})
        model_digests = {
            fid: _model_digest(path, digest["height"]["sha256"], cached_models.get(fid))
            for fid, digest in stack_digests.items()
            if (path := earth_cloud_model.model_path(fid)).exists()
        }
        if (
            existing
            and cached_digests == digests
            and cached_stack_digests == stack_digests
            and cached_models == model_digests
        ):
            log.debug(
                "skipping clouds (already processed %d slots, use force=True to reprocess)",
                len(slots),
            )
            _refresh_cloud_credits(meta_path, download_meta)
            self._mark_texture_available(object_id)
            return out_dir

        sources = dict(inputs)
        tier_names = ("low", "medium", "high")

        def encode(frame: str) -> list[str]:
            img = open_image(sources[frame], keep_alpha=True)
            img = img.reduce(max(img.width // config.CLOUDS_TIER_WIDTH, 1))
            return list(self._export(img, object_id, out_dir, f"_{frame}"))

        def unchanged(now: dict[str, dict], cached: dict) -> set[str]:
            return {
                fid
                for fid, digest in now.items()
                if cached.get(fid, {}).get("sha256") == digest["sha256"]
            }

        target_frames = _distinct_frames(object_id, slots, digests)
        flat = _CloudSet(
            out_dir,
            tier_names,
            target_frames,
            digests,
            unchanged(digests, cached_digests),
            encode,
        )
        sets = [flat]
        if stacked:
            stack_dir = config.PROCESSED_DIR / config.EARTH_CLOUD_STACK_ID
            with_height = [fid for fid in target_frames if fid in stack_digests]
            stack = _CloudSet(
                stack_dir,
                tier_names,
                _distinct_frames(
                    config.EARTH_CLOUD_STACK_ID, with_height, stack_digests
                ),
                stack_digests,
                unchanged(stack_digests, cached_stack_digests),
                lambda frame: cloud_tiles.write_tiers(
                    sources[frame], height_path("map", frame), stack_dir, f"_{frame}"
                ),
            )
            models = _CloudSet(
                stack_dir,
                (MODEL_TIER,),
                list(model_digests),
                model_digests,
                {f for f, d in model_digests.items() if cached_models.get(f) == d},
                lambda frame: _write_cloud_model(frame, stack_dir),
            )
            sets += [stack, models]

        def save() -> None:
            metadata: dict = {
                "id": object_id,
                "source": download_meta.get("source_url", ""),
                "organisation": "EUMETSAT, NOAA",
                "license": download_meta.get("license"),
                "attribution": download_meta.get("attribution"),
                "description": "Near-real-time cloud-cover overlay (3-hour cadence), from geostationary infrared and, over the poles, VIIRS passes.",
                "type": "clouds_overlay",
                "tiers": flat.tiers,
                "frames": flat.frames,
                "coverage": coverage,
                # Build-only, dropped by clouds_block: the slot inventory drives the
                # cheap skip check, the digests spare a rerun the full rehash.
                "slots": slots,
                "digests": flat.digests,
            }
            if stacked:
                metadata["stack"] = _cloud_stack_block(stack, models)
            metadata["processed_at"] = datetime.now(UTC).isoformat()
            write_atomic(meta_path, json.dumps(metadata, indent=2).encode())

        _encode_clouds(sets, save)
        self._mark_texture_available(object_id)
        if stacked:
            log.info(
                "processed clouds → %s: %d frames, %d with a height, %d without; "
                "%d stacked frames × %d tiers, %d model pictures, %d of another "
                "recipe left out",
                config.EARTH_CLOUD_STACK_ID,
                len(target_frames),
                len(with_height),
                len(target_frames) - len(with_height),
                len(stack.frames),
                len(stack.tiers),
                len(models.frames),
                len(model_digests) - len(models.frames),
            )
        log.info(
            "processed clouds → %s (%d frames × %d tiers)",
            object_id,
            len(target_frames),
            len(flat.tiers),
        )
        return out_dir

    def _process_clouds_static(
        self,
        body_id: str,
        src_dir: Path,
        images: list[Path],
        force: bool = False,
    ) -> Path:
        """Process a single static cloud texture into ``{tier}_static.webp`` exports.

        ``src_dir`` holds one cylindrical image plus a ``metadata.json``
        sidecar from the downloader (source URL, attribution, description).
        The output mirrors the timeseries layout — same URL template
        ``{tier}_{frame}.webp`` — using ``"static"`` as the sentinel frame
        id so the frontend's cloud loader needs no special-case branch.
        """
        if len(images) > 1:
            log.warning(
                "static clouds %s: expected 1 image, found %d (using %s)",
                src_dir,
                len(images),
                images[0].name,
            )
        src = images[0]

        object_id = config.clouds_object_id(body_id)
        out_dir = config.PROCESSED_DIR / object_id
        meta_path = mirror_path(out_dir / "metadata.json")

        download_meta_path = src_dir / "metadata.json"
        download_meta: dict = {}
        if download_meta_path.exists():
            try:
                download_meta = json.loads(download_meta_path.read_text())
            except OSError, json.JSONDecodeError:
                log.warning(
                    "failed to read clouds download metadata at %s", download_meta_path
                )

        if not force and meta_path.exists() and (out_dir / "low_static.webp").exists():
            log.debug(
                "skipping static clouds %s (already processed, use force=True to reprocess)",
                object_id,
            )
            _refresh_cloud_credits(meta_path, download_meta)
            self._mark_texture_available(object_id)
            return out_dir

        out_dir.mkdir(parents=True, exist_ok=True)
        img = open_image(src, keep_alpha=True)
        source_dims = [img.width, img.height]
        exports = self._export(img, object_id, out_dir, filename_suffix="_static")
        tiers = sorted(exports.keys())

        self._mark_texture_available(object_id)
        organisation, description = config.CLOUDS_STATIC_META.get(
            body_id, ("Unknown", "Cloud overlay.")
        )
        metadata: dict = {
            "id": object_id,
            "source": download_meta.get("source_url", ""),
            "organisation": organisation,
            "license": download_meta.get("license"),
            "attribution": download_meta.get("attribution"),
            "description": description,
            "artist_impression": download_meta.get("artist_impression"),
            "type": "clouds_overlay",
            "tiers": tiers,
            "frames": ["static"],
            "source_file": src.name,
            "source_dimensions": source_dims,
            "processed_at": datetime.now(UTC).isoformat(),
        }
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(metadata, indent=2))
        log.info(
            "processed static clouds %s → %s (%d tiers)",
            src.name,
            object_id,
            len(tiers),
        )
        return out_dir
