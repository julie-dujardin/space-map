"""Tests for space_map_data.ingest.providers.textures."""

import gzip
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, ClassVar

import h5py
import numpy as np
import pytest
import tifffile
from astropy.io import fits
from PIL import Image

from space_map_data.constants.manifests.textures import layer_files, source_layers
from space_map_data.download.providers.images import (
    earth_cloud_height,
    earth_cloud_model,
)
from space_map_data.export.sidecar_io import mirror_path
from space_map_data.ingest.providers.textures import (
    EARTH_CLOUDS_OBJECT_ID,
    MAX_FILE_BYTES,
    MIN_QUALITY,
    TextureProcessor,
    any_export_over_cap,
    cloud_tiles,
    config,
    expand_entry_files,
    image_io,
    processor,
    save_webp,
)
from space_map_data.ingest.providers.textures.harmonics import (
    _synthesise,
    gravity_anomaly,
    magnetic_field,
)
from space_map_data.ingest.providers.textures.image_io import (
    colour_values,
    mend_columns,
    open_image,
    place_on_globe,
    repair_thin_gaps,
)
from space_map_data.ingest.providers.textures.metadata import (
    drawing_digest,
    refresh_metadata_from_yaml,
    stale_metadata_reason,
)

STACK = config.EARTH_CLOUD_STACK_ID


def _make_noise(width: int, height: int) -> Image.Image:
    """Random RGB noise: nearly incompressible, great for forcing the cap path."""
    rng = np.random.default_rng(seed=42)
    arr = rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _make_gradient(width: int, height: int) -> Image.Image:
    """Smooth RGB gradient — compresses drastically between quality steps."""
    y, x = np.mgrid[0:height, 0:width]
    r = (x * 255 // max(1, width - 1)).astype(np.uint8)
    g = (y * 255 // max(1, height - 1)).astype(np.uint8)
    b = np.full_like(r, 128)
    return Image.fromarray(np.stack([r, g, b], axis=-1), mode="RGB")


class TestSaveWebpCap:
    """save_webp enforces MAX_FILE_BYTES by reducing quality, then dims."""

    def test_small_image_saves_at_default_quality(self, tmp_path):
        """Trivially small images fit under the cap with no degradation."""
        img = Image.new("RGB", (64, 32), color="red")
        rec = save_webp(img, tmp_path / "out.webp", lossless=False)
        assert rec["width"] == 64
        assert rec["height"] == 32
        assert rec["size_bytes"] < MAX_FILE_BYTES
        assert "quality" not in rec  # default quality, no annotation

    def test_lossless_skips_cap_but_warns(self, tmp_path, caplog):
        """Lossless path preserves the image even if oversized — but warns."""
        caplog.set_level("WARNING")
        img = _make_noise(512, 512)
        # Use an impossibly tight cap to force the warning branch.
        rec = save_webp(img, tmp_path / "out.webp", lossless=True, max_bytes=1024)
        assert rec["lossless"] is True
        assert rec["width"] == 512
        assert any("exceeds cap" in r.message for r in caplog.records)

    def test_quality_drops_to_fit_cap(self, tmp_path):
        """A gradient lands under a mid-range cap after one quality step, no resize."""
        img = _make_gradient(1024, 1024)

        # Encode at q=80 and MIN_QUALITY to bracket the achievable size range.
        (tmp_path / "probe80.webp").write_bytes(b"")  # placate fs
        img.save(tmp_path / "probe80.webp", "webp", quality=80)
        q80 = (tmp_path / "probe80.webp").stat().st_size
        img.save(tmp_path / "probe_min.webp", "webp", quality=MIN_QUALITY)
        q_min = (tmp_path / "probe_min.webp").stat().st_size
        assert q_min < q80  # sanity

        # Midway cap: exactly one quality step should suffice, no resize.
        cap = (q_min + q80) // 2
        rec = save_webp(img, tmp_path / "out.webp", lossless=False, max_bytes=cap)
        assert rec["width"] == 1024  # no resize
        assert rec["size_bytes"] <= cap
        assert rec.get("quality") is not None
        assert MIN_QUALITY <= rec["quality"] < 80

    def test_shrinks_when_quality_floor_hit(self, tmp_path, caplog, monkeypatch):
        """Cap too small for any q≥MIN_QUALITY must downscale."""
        caplog.set_level("INFO")
        monkeypatch.setattr(config, "MIN_DIM_AFTER_SHRINK", 256)
        img = _make_noise(1024, 1024)

        # Noise compresses poorly; a fraction of the MIN_QUALITY size forces a shrink.
        img.save(tmp_path / "probe.webp", "webp", quality=MIN_QUALITY)
        min_q_size = (tmp_path / "probe.webp").stat().st_size
        cap = min_q_size // 5

        rec = save_webp(img, tmp_path / "out.webp", lossless=False, max_bytes=cap)
        assert rec["size_bytes"] <= cap
        # Must have shrunk below the original 1024 longest side.
        assert max(rec["width"], rec["height"]) < 1024
        assert max(rec["width"], rec["height"]) >= 256
        assert any("shrinking" in r.message for r in caplog.records)

    def test_gives_up_at_min_dim_but_still_writes_file(self, tmp_path, caplog):
        """Cap too tight for even MIN_DIM_AFTER_SHRINK: best-effort output
        stays on disk and an error is logged."""
        caplog.set_level("ERROR")
        img = _make_noise(1024, 1024)  # first shrink → 870 < 4096 floor
        rec = save_webp(img, tmp_path / "out.webp", lossless=False, max_bytes=1)
        assert (tmp_path / "out.webp").exists()
        assert rec["size_bytes"] > 1
        assert any("cannot fit" in r.message for r in caplog.records)


class TestRefreshMetadataFromYaml:
    """A skip run rewrites the yaml fields of an existing bundle in place."""

    _ENTRY: ClassVar[dict[str, Any]] = {
        "body": "naif-299",
        "source": "https://example.test/venus",
        "organisation": "USGS",
        "license": "Public domain",
        "type": "cylindrical",
        "variant": "usgs",
    }

    def _seed(self, out_dir: Path, **fields) -> None:
        out_dir.mkdir()
        (out_dir / "metadata.json").write_text(
            json.dumps({"id": out_dir.name, "processed_at": "then", **fields})
        )

    def test_alternate_keeps_its_bundle_id(self, tmp_path):
        """The bundle beside a body's best map is named by the directory,
        not the body — the renderer builds the fallback URL from it."""
        out_dir = tmp_path / "naif-299_alt-usgs"
        self._seed(out_dir, organisation="old")
        refresh_metadata_from_yaml(out_dir, self._ENTRY, "venus.tif")
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["id"] == "naif-299_alt-usgs"
        assert meta["organisation"] == "USGS"
        assert meta["processed_at"] == "then"

    def test_distribution_reaches_an_existing_bundle(self, tmp_path):
        out_dir = tmp_path / "naif-299"
        self._seed(out_dir, organisation="USGS")
        entry = {**self._ENTRY, "distribution": "site-only"}
        refresh_metadata_from_yaml(out_dir, entry, "venus.tif")
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["distribution"] == "site-only"

    @pytest.mark.parametrize("flag", ["artist_impression", "fallback_only"])
    def test_a_flag_reaches_an_existing_bundle(self, tmp_path, flag):
        out_dir = tmp_path / "naif-299_alt-usgs"
        self._seed(out_dir, organisation="USGS")
        refresh_metadata_from_yaml(out_dir, {**self._ENTRY, flag: True}, "venus.tif")
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta[flag] is True


class TestProcessGlow:
    """A `cylindrical_glow` entry exports a `_glow` sibling bundle, as night
    lights export `_night`."""

    def test_writes_the_glow_bundle_with_its_flag(self, tmp_path, monkeypatch):
        entry = {
            "body": "x-5-b-1",
            "source": "https://eyes.nasa.gov/apps/exo/",
            "organisation": "NASA",
            "file": "planet-glow.jpg",
            "type": "cylindrical_glow",
            "artist_impression": True,
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        _make_gradient(256, 128).save(config.RAW_DIR / entry["file"])

        proc._process_emissive(entry, force=True)

        bundle = config.PROCESSED_DIR / "x-5-b-1_glow"
        meta = json.loads((bundle / "metadata.json").read_text())
        assert meta["id"] == "x-5-b-1_glow"
        assert meta["type"] == "cylindrical_glow"
        assert meta["artist_impression"] is True
        assert (bundle / "low.webp").exists()


class TestAnyExportOverCap:
    """any_export_over_cap triggers auto-reprocess when a bundle is stale."""

    def test_returns_true_when_any_export_exceeds(self, tmp_path):
        (tmp_path / "metadata.json").write_text(
            json.dumps(
                {
                    "exports": {
                        "low": {"size_bytes": 1000},
                        "high": {"size_bytes": MAX_FILE_BYTES + 1},
                    }
                }
            )
        )
        assert any_export_over_cap(tmp_path) is True

    def test_returns_false_when_all_under_cap(self, tmp_path):
        (tmp_path / "metadata.json").write_text(
            json.dumps(
                {
                    "exports": {
                        "low": {"size_bytes": 1000},
                        "high": {"size_bytes": MAX_FILE_BYTES - 1},
                    }
                }
            )
        )
        assert any_export_over_cap(tmp_path) is False

    def test_missing_metadata_returns_false(self, tmp_path):
        assert any_export_over_cap(tmp_path) is False

    def test_corrupt_metadata_returns_false(self, tmp_path):
        (tmp_path / "metadata.json").write_text("{not json")
        assert any_export_over_cap(tmp_path) is False

    def test_nested_monthly_exports_detected_over_cap(self, tmp_path):
        """The recursive walk must spot an over-cap record nested one level
        deeper (frame → tier → rec), or stale monthly bundles never reprocess."""
        (tmp_path / "metadata.json").write_text(
            json.dumps(
                {
                    "type": "cylindrical_monthly",
                    "exports": {
                        "01": {
                            "low": {"size_bytes": 1000},
                            "high": {"size_bytes": 1000},
                        },
                        "07": {
                            "low": {"size_bytes": 1000},
                            "high": {"size_bytes": MAX_FILE_BYTES + 1},
                        },
                    },
                }
            )
        )
        assert any_export_over_cap(tmp_path) is True


class TestExpandEntryFiles:
    """expand_entry_files turns a yaml entry into concrete raw filenames."""

    def test_single_frame_identity(self):
        entry = {"file": "mars.tif", "type": "cylindrical"}
        assert expand_entry_files(entry) == ["mars.tif"]

    def test_monthly_template_expands(self):
        entry = {
            "file": "map.{month:02d}.tif",
            "type": "cylindrical_monthly",
            "frames": 12,
        }
        result = expand_entry_files(entry)
        assert len(result) == 12
        assert result[0] == "map.01.tif"
        assert result[5] == "map.06.tif"
        assert result[11] == "map.12.tif"

    def test_monthly_grid_expands_every_file_of_every_frame(self):
        entry = {
            "type": "cylindrical_monthly",
            "frames": 2,
            "dir": "bm",
            "grid": [["w.{frame:02d}.A.tif", "w.{frame:02d}.B.tif"]],
        }
        assert expand_entry_files(entry) == [
            "bm/w.01.A.tif",
            "bm/w.01.B.tif",
            "bm/w.02.A.tif",
            "bm/w.02.B.tif",
        ]

    def test_grid_links_name_the_first_month_of_a_frame(self):
        entry = {
            "type": "cylindrical_monthly",
            "frames": 4,
            "grid": [["w.{month:02d}.{frame}.tif"]],
            "download_dir": "https://example.com/{month_name}",
        }
        links = [url for layer in source_layers(entry) for _, url in layer_files(layer)]
        assert links == [
            "https://example.com/january/w.01.1.tif",
            "https://example.com/april/w.04.2.tif",
            "https://example.com/july/w.07.3.tif",
            "https://example.com/october/w.10.4.tif",
        ]

    def test_frames_that_do_not_split_the_year_are_refused(self):
        entry = {"file": "x.{frame}.tif", "type": "cylindrical_monthly", "frames": 5}
        with pytest.raises(ValueError, match="do not split a year"):
            expand_entry_files(entry)

    def test_monthly_default_frames_is_twelve(self):
        """`frames` defaults to 12 when omitted: one a month."""
        entry = {
            "file": "x.{month}.tif",
            "type": "cylindrical_monthly",
        }
        assert len(expand_entry_files(entry)) == 12


class TestProcessMonthly:
    """End-to-end ingest of a small synthetic monthly series, DB writes stubbed out."""

    @staticmethod
    def _make_processor(monkeypatch, tmp_path, entry: dict) -> TextureProcessor:
        raw = tmp_path / "raw"
        processed = tmp_path / "processed"
        raw.mkdir()
        processed.mkdir()
        monkeypatch.setattr(config, "RAW_DIR", raw)
        monkeypatch.setattr(config, "PROCESSED_DIR", processed)
        proc = TextureProcessor.__new__(TextureProcessor)
        # The manifest loader stamps every entry with its source directory.
        entry["_source_dir"] = raw
        proc._raw_meta = [entry]
        # Skip the DB writes; the texture-availability flag is exercised by the
        # full ingest harness, not this unit test.
        monkeypatch.setattr(proc, "_mark_texture_available", lambda *_: None)
        monkeypatch.setattr(proc, "_reset_texture_available", lambda: None)
        return proc

    def _seed_frames(self, raw_dir, template: str, frames: int) -> None:
        for m in range(1, frames + 1):
            img = Image.new("RGB", (256, 128), color=(20 * m, 100, 200))
            img.save(raw_dir / template.format(frame=m))

    def test_emits_per_frame_tier_files_and_nested_metadata(
        self, tmp_path, monkeypatch
    ):
        entry = {
            "body": "naif-399",
            "body_name": "earth",
            "source": "https://example.com",
            "organisation": "NASA",
            "attribution": "Test attribution",
            "file": "world.{frame:02d}.tif",
            "type": "cylindrical_monthly",
            "frames": 3,
        }
        proc = self._make_processor(monkeypatch, tmp_path, entry)
        self._seed_frames(config.RAW_DIR, entry["file"], entry["frames"])

        proc._process_monthly(entry)

        body_dir = config.PROCESSED_DIR / "naif-399"
        meta = json.loads((body_dir / "metadata.json").read_text())
        assert meta["type"] == "cylindrical_monthly"
        assert meta["frames"] == 3
        assert meta["source_file"] == entry["file"]
        assert sorted(meta["exports"].keys()) == ["01", "02", "03"]
        for frame, tier_recs in meta["exports"].items():
            for tier, rec in tier_recs.items():
                assert rec["file"] == f"{tier}_{frame}.webp"
                assert (body_dir / rec["file"]).exists()

    def test_strips_stale_single_frame_outputs(self, tmp_path, monkeypatch):
        """Bodies migrating from `cylindrical` to `cylindrical_monthly` shouldn't
        ship the old flat-layout webps alongside the new per-month ones."""
        entry = {
            "body": "naif-399",
            "body_name": "earth",
            "source": "https://example.com",
            "organisation": "NASA",
            "file": "w.{frame:02d}.tif",
            "type": "cylindrical_monthly",
            "frames": 2,
        }
        proc = self._make_processor(monkeypatch, tmp_path, entry)
        self._seed_frames(config.RAW_DIR, entry["file"], entry["frames"])
        body_dir = config.PROCESSED_DIR / "naif-399"
        body_dir.mkdir()
        for stale in ("low.webp", "medium.webp", "high.webp"):
            (body_dir / stale).write_bytes(b"stale")

        proc._process_monthly(entry)

        for stale in ("low.webp", "medium.webp", "high.webp"):
            assert not (body_dir / stale).exists()

    def test_missing_source_logs_warning_and_skips_frame(
        self, tmp_path, monkeypatch, caplog
    ):
        caplog.set_level("WARNING")
        entry = {
            "body": "naif-399",
            "body_name": "earth",
            "source": "https://example.com",
            "organisation": "NASA",
            "file": "m.{frame:02d}.tif",
            "type": "cylindrical_monthly",
            "frames": 3,
        }
        proc = self._make_processor(monkeypatch, tmp_path, entry)
        # Seed only frames 1 and 3; 2 is missing.
        for m in (1, 3):
            img = Image.new("RGB", (128, 64), color="blue")
            img.save(config.RAW_DIR / entry["file"].format(frame=m))

        proc._process_monthly(entry)

        meta = json.loads(
            (config.PROCESSED_DIR / "naif-399" / "metadata.json").read_text()
        )
        assert sorted(meta["exports"].keys()) == ["01", "03"]
        assert any("monthly source missing" in r.message for r in caplog.records)
        assert any("m.02.tif" in r.message for r in caplog.records)

    def test_reprocess_when_yaml_shape_changes(self, tmp_path, monkeypatch):
        """If the yaml entry switches `frames` or template, the body must
        reprocess even without force — otherwise stale frame files linger."""
        entry = {
            "body": "naif-399",
            "body_name": "earth",
            "source": "https://example.com",
            "organisation": "NASA",
            "file": "m.{frame:02d}.tif",
            "type": "cylindrical_monthly",
            "frames": 2,
        }
        proc = self._make_processor(monkeypatch, tmp_path, entry)
        self._seed_frames(config.RAW_DIR, entry["file"], entry["frames"])
        proc._process_monthly(entry)

        body_dir = config.PROCESSED_DIR / "naif-399"
        # Mutate yaml to claim 3 frames; add a 3rd source so the processor can
        # produce it.
        img = Image.new("RGB", (128, 64), color="green")
        img.save(config.RAW_DIR / entry["file"].format(frame=3))
        new_entry = {**entry, "frames": 3}

        proc._process_monthly(new_entry)
        meta = json.loads((body_dir / "metadata.json").read_text())
        assert meta["frames"] == 3
        assert sorted(meta["exports"].keys()) == ["01", "02", "03"]


class TestProcessSingleFrame:
    """Single-frame `cylindrical` reprocess via ``TextureProcessor.process``."""

    def test_prunes_tiers_no_longer_exported(self, tmp_path, monkeypatch):
        """A reprocess that yields fewer tiers must drop the leftovers — stale
        files would otherwise ship with the old alignment/content."""
        entry = {
            "body": "naif-601",
            "body_name": "mimas",
            "source": "https://example.com",
            "organisation": "NASA",
            "attribution": "Test attribution",
            "file": "mimas.jpg",
            "type": "cylindrical",
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        _make_gradient(256, 128).save(config.RAW_DIR / entry["file"])
        body_dir = config.PROCESSED_DIR / "naif-601"
        body_dir.mkdir()
        for tier in ("low", "medium", "high"):
            (body_dir / f"{tier}.webp").write_bytes(b"stale")

        proc.process(config.RAW_DIR / entry["file"], force=True)

        meta = json.loads((body_dir / "metadata.json").read_text())
        expected = {f"{tier}.webp" for tier in meta["exports"]}
        assert {p.name for p in body_dir.glob("*.webp")} == expected

    def test_dead_column_takes_the_mean_of_its_neighbours(self, tmp_path, monkeypatch):
        """The neighbours of the first column wrap around to the last."""
        entry = {
            "body": "naif-499",
            "body_name": "mars",
            "source": "https://example.com",
            "organisation": "USGS",
            "attribution": "Test attribution",
            "file": "mars.png",
            "type": "cylindrical",
            "dead_column": 0,
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        pixels = np.full((128, 256, 3), 100, dtype=np.uint8)
        pixels[:, -1] = 140
        pixels[:, 0] = 0
        Image.fromarray(pixels).save(config.RAW_DIR / entry["file"])

        proc.process(config.RAW_DIR / entry["file"], force=True)

        meta = json.loads(
            (config.PROCESSED_DIR / "naif-499" / "metadata.json").read_text()
        )
        tier = next(iter(meta["exports"]))
        with Image.open(config.PROCESSED_DIR / "naif-499" / f"{tier}.webp") as image:
            first = np.asarray(image.convert("RGB"))[:, 0].astype(int)
        assert np.abs(first - 120).max() < 12

    @pytest.mark.parametrize(
        "dead", [{"dead_column": 510}, {"dead_columns": [[508, 511]], "tiles": False}]
    )
    def test_a_wide_file_keeps_its_size_and_the_place_of_its_dead_columns(
        self, tmp_path, monkeypatch, dead
    ):
        """The picture is averaged to 128 px, the numbers are of the file."""
        entry = {
            "body": "naif-199",
            "body_name": "mercury",
            "source": "https://example.com",
            "organisation": "USGS",
            "attribution": "Test attribution",
            "file": "mercury.tif",
            "type": "cylindrical",
            **dead,
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        monkeypatch.setattr(config, "WEBP_MAX", 128)
        pixels = np.full((256, 512, 3), 200, np.uint8)
        pixels[:, 508:] = 0
        tifffile.imwrite(config.RAW_DIR / entry["file"], pixels, photometric="rgb")

        out_dir = proc.process(config.RAW_DIR / entry["file"], force=True)

        meta = json.loads(mirror_path(out_dir / "metadata.json").read_text())
        assert meta["source_dimensions"] == [512, 256]
        with Image.open(out_dir / f"{next(iter(meta['exports']))}.webp") as image:
            assert np.asarray(image.convert("RGB")).min() > 190

    @pytest.mark.parametrize(
        "other", [{"tiles": "only"}, {"type": "cylindrical_displacement"}]
    )
    def test_file_also_listed_for_another_use_still_gets_its_tiers(
        self, tmp_path, monkeypatch, other
    ):
        entry = {
            "body": "naif-601",
            "body_name": "mimas",
            "source": "https://example.com",
            "organisation": "NASA",
            "attribution": "Test attribution",
            "file": "mimas.jpg",
            "type": "cylindrical",
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        proc._raw_meta.insert(0, entry | other)
        _make_gradient(256, 128).save(config.RAW_DIR / entry["file"])

        proc.process(config.RAW_DIR / entry["file"])

        meta = json.loads(
            (config.PROCESSED_DIR / "naif-601" / "metadata.json").read_text()
        )
        assert meta["type"] == "cylindrical"


class TestProcessAll:
    def test_a_bad_manifest_stops_before_the_flags_are_cleared(
        self, tmp_path, monkeypatch
    ):
        entry = {"body": "naif-601", "file": "a.tif", "type": "cylindrical"}
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        proc._raw_meta.append(entry | {"variant": "b"})
        cleared = []
        monkeypatch.setattr(
            proc, "_reset_texture_available", lambda: cleared.append(True)
        )
        with pytest.raises(ValueError, match="the file of two maps"):
            proc.process_all()
        assert not cleared


class TestPruneStaleVariants:
    def test_drops_the_maps_that_no_manifest_names(self, tmp_path, monkeypatch):
        entry = {
            "body": "naif-299",
            "file": "a.tif",
            "type": "cylindrical",
            "variant": "emissivity",
            "layer": {"kind": "fields", "name": "emissivity"},
        }
        proc = TestProcessMonthly._make_processor(monkeypatch, tmp_path, entry)
        kept = ("naif-299", "naif-299_layer-emissivity")
        for name in (*kept, "naif-299_alt-old", "naif-299_layer-old"):
            (config.PROCESSED_DIR / name).mkdir()
        proc._prune_stale_variants()
        assert {p.name for p in config.PROCESSED_DIR.iterdir()} == set(kept)


class TestProcessClouds:
    """End-to-end ingest of a synthetic earth_clouds snapshot tree, DB writes
    stubbed out."""

    EARTH_BODY_ID = "naif-399"

    @classmethod
    def _make_processor(cls, monkeypatch, tmp_path) -> tuple[TextureProcessor, Path]:
        clouds_root = tmp_path / "clouds"
        src_dir = clouds_root / "earth"
        processed = tmp_path / "processed"
        src_dir.mkdir(parents=True)
        processed.mkdir()
        monkeypatch.setattr(config, "CLOUDS_DIR", clouds_root)
        monkeypatch.setattr(config, "EARTH_CLOUDS_DIR", src_dir)
        monkeypatch.setattr(earth_cloud_height, "HEIGHT_DIR", tmp_path / "heights")
        monkeypatch.setattr(earth_cloud_model, "MODEL_DIR", tmp_path / "model")
        monkeypatch.setattr(config, "PROCESSED_DIR", processed)
        monkeypatch.setattr(config, "CLOUD_SOURCES", {"earth": cls.EARTH_BODY_ID})
        proc = TextureProcessor.__new__(TextureProcessor)
        proc._raw_meta = []
        monkeypatch.setattr(proc, "_mark_texture_available", lambda *_: None)
        monkeypatch.setattr(proc, "_reset_texture_available", lambda: None)
        return proc, src_dir

    @staticmethod
    def _seed_snapshot(
        clouds_dir,
        when: tuple[int, int, int, int],
        mode: str = "RGBA",
        fill: int | None = None,
        height: int | None = 100,
    ) -> str:
        """Write one snapshot, and its height map at half size unless ``height``
        is None. Slots differ by default so the ingest keeps them all; pass one
        ``fill`` to two slots to stage a frozen upstream."""
        year, month, day, hour = when
        path = (
            clouds_dir
            / f"{year:04d}"
            / f"{month:02d}"
            / f"{day:02d}"
            / f"{hour:02d}.png"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        grey = fill if fill is not None else (day * 24 + hour) % 200 + 20
        # Upstream serves greyscale+alpha as well as RGBA; the mask is in alpha
        # either way.
        color = (grey, 128) if mode == "LA" else (grey, grey, grey, 128)
        Image.new(mode, (256, 128), color=color).save(path)
        if height is not None:
            frame = f"{year:04d}{month:02d}{day:02d}{hour:02d}"
            km = earth_cloud_height.height_path("map", frame)
            km.parent.mkdir(parents=True, exist_ok=True)
            Image.new("L", (128, 64), height).save(km)
        return path.relative_to(clouds_dir).as_posix()

    @staticmethod
    def _seed_metadata(clouds_dir) -> None:
        (clouds_dir / "metadata.json").write_text(
            json.dumps(
                {
                    "source_url": "https://example.com/clouds.png",
                    "attribution": "Contains modified EUMETSAT data",
                }
            )
        )

    def test_exports_every_snapshot_and_writes_metadata(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 18))

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["id"] == EARTH_CLOUDS_OBJECT_ID
        assert meta["type"] == "clouds_overlay"
        assert meta["attribution"] == "Contains modified EUMETSAT data"
        assert meta["source"] == "https://example.com/clouds.png"
        assert meta["frames"] == ["2026050500", "2026050518"]
        assert meta["tiers"] == sorted(meta["tiers"])
        assert meta["tiers"]
        # Per-frame size_bytes / source_file are intentionally dropped.
        assert "source_file" not in meta
        # Each frame has at least the low tier on disk.
        for fid in meta["frames"]:
            assert (out_dir / f"low_{fid}.webp").exists()

    @pytest.mark.parametrize("mode", ["RGBA", "LA"])
    def test_stacks_the_opacity_over_the_height(self, tmp_path, monkeypatch, mode):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), mode=mode, fill=30, height=170)

        proc._process_clouds()

        meta = self._meta()
        assert "height_km" not in meta
        assert meta["stack"]["id"] == STACK
        assert meta["stack"]["height_km"] == 20.0
        assert meta["stack"]["frames"] == ["2026050500"]
        assert meta["stack"]["tiers"] == ["low"]
        with Image.open(config.PROCESSED_DIR / STACK / "low_2026050500.webp") as tier:
            stacked = np.asarray(tier.convert("L"))
        assert stacked.shape == (2 * 128 + cloud_tiles.GUTTER, 256)
        # The opacity comes from the alpha of the mask, not its colour.
        assert abs(int(np.median(stacked[:128])) - 128) <= 2
        assert abs(int(np.median(stacked[-128:])) - 170) <= 2

    def test_keeps_the_older_layout_at_its_names(self, tmp_path, monkeypatch):
        """``_clouds`` holds what main's ingest writes: square, with the
        opacity in the alpha, and only the tiers."""
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), fill=30)
        self._seed_model("2026050500")

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        assert sorted(p.name for p in out_dir.glob("*.webp")) == [
            f"{tier}_2026050500.webp" for tier in self._meta()["tiers"]
        ]
        with Image.open(out_dir / "low_2026050500.webp") as tier:
            assert (tier.mode, tier.size) == ("RGBA", (256, 128))
            alpha = np.asarray(tier.getchannel("A"))
        assert abs(int(np.median(alpha)) - 128) <= 2

    def test_keeps_the_older_tiers_of_main(self, tmp_path, monkeypatch):
        """Tiers that main's ingest wrote, with its digests, are not encoded
        again: the stacked set is added beside them."""
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 3))
        proc._process_clouds()
        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        meta_path = mirror_path(out_dir / "metadata.json")
        meta = json.loads(meta_path.read_text())
        # Main's metadata: no stacked set, digests of the masks alone.
        meta_path.write_text(
            json.dumps({k: v for k, v in meta.items() if k != "stack"})
        )
        shutil.rmtree(config.PROCESSED_DIR / STACK)
        older = {p.name: p.stat().st_mtime_ns for p in out_dir.glob("*.webp")}
        encoded = []
        monkeypatch.setattr(
            proc,
            "_export",
            lambda *args, **kwargs: encoded.append(args) or {},
        )

        proc._process_clouds()

        assert encoded == []
        assert {p.name: p.stat().st_mtime_ns for p in out_dir.glob("*.webp")} == older
        assert sorted(p.name for p in (config.PROCESSED_DIR / STACK).iterdir()) == [
            "low_2026050500.webp",
            "low_2026050503.webp",
        ]
        assert self._meta()["digests"] == meta["digests"]

    def test_frames_without_a_height_stay_out_of_the_stacked_set(
        self, tmp_path, monkeypatch, caplog
    ):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 3), height=None)
        self._seed_snapshot(src_dir, (2026, 5, 5, 6))
        for hour in (3, 6):
            self._seed_model(f"20260505{hour:02d}")
        frames = ["2026050500", "2026050503", "2026050506"]

        with caplog.at_level(logging.INFO):
            proc._process_clouds()

        meta = self._meta()
        assert meta["frames"] == frames
        assert meta["stack"]["frames"] == [frames[0], frames[2]]
        assert sorted(meta["stack"]["digests"]) == [frames[0], frames[2]]
        assert meta["stack"]["model"]["frames"] == [frames[2]]
        stack_dir = config.PROCESSED_DIR / STACK
        assert sorted(p.name for p in stack_dir.iterdir()) == [
            f"low_{frames[0]}.webp",
            f"low_{frames[2]}.webp",
            f"model_{frames[2]}.webp",
        ]
        assert "3 frames, 2 with a height, 1 without" in caplog.text

        # The height lands: only that frame is encoded.
        stacked = {p.name: p.stat().st_mtime_ns for p in stack_dir.iterdir()}
        self._seed_snapshot(src_dir, (2026, 5, 5, 3))
        proc._process_clouds()
        meta = self._meta()
        assert meta["stack"]["frames"] == frames
        assert meta["stack"]["model"]["frames"] == frames[1:]
        now = {p.name: p.stat().st_mtime_ns for p in stack_dir.iterdir()}
        assert {name: now[name] for name in stacked} == stacked
        assert sorted(set(now) - set(stacked)) == [
            f"low_{frames[1]}.webp",
            f"model_{frames[1]}.webp",
        ]

        # A frame whose mask is gone leaves both sets.
        (src_dir / "2026" / "05" / "05" / "06.png").unlink()
        proc._process_clouds()
        meta = self._meta()
        assert meta["frames"] == meta["stack"]["frames"] == frames[:2]
        assert not any(
            frames[2] in p.name
            for folder in (stack_dir, config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID)
            for p in folder.iterdir()
        )

    def test_the_older_set_needs_no_height(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), height=None)
        self._seed_snapshot(src_dir, (2026, 5, 5, 3), height=None)

        proc._process_clouds()

        meta = self._meta()
        assert meta["frames"] == ["2026050500", "2026050503"]
        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        assert (out_dir / "low_2026050503.webp").exists()
        assert meta["stack"]["frames"] == []

    def test_only_earth_has_a_stacked_set(self, tmp_path, monkeypatch):
        """Another body's date tree leaves Earth's stacked set alone."""
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        monkeypatch.setattr(
            config, "CLOUD_SOURCES", {"earth": self.EARTH_BODY_ID, "mars": "naif-499"}
        )
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        mars = config.CLOUDS_DIR / "mars"
        mars.mkdir()
        self._seed_metadata(mars)
        self._seed_snapshot(mars, (2026, 5, 5, 3))

        proc._process_clouds()

        meta = json.loads(
            (config.PROCESSED_DIR / "naif-499_clouds" / "metadata.json").read_text()
        )
        assert "stack" not in meta
        assert self._meta()["stack"]["frames"] == ["2026050500"]
        assert (config.PROCESSED_DIR / STACK / "low_2026050500.webp").exists()

    def test_encodes_a_changed_height_again(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), fill=40)
        proc._process_clouds()
        stacked = config.PROCESSED_DIR / STACK / "low_2026050500.webp"
        older = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID / "low_2026050500.webp"
        before = stacked.read_bytes(), older.stat().st_mtime_ns

        height = earth_cloud_height.height_path("map", "2026050500")
        Image.new("L", (128, 64), 30).save(height)
        # The digest is cached while size and mtime hold.
        later = height.stat().st_mtime + 10
        os.utime(height, (later, later))
        proc._process_clouds()

        assert stacked.read_bytes() != before[0]
        # The older layout has no height.
        assert older.stat().st_mtime_ns == before[1]

    @staticmethod
    def _seed_model(
        frame: str, value: int = 50, models: tuple[str, ...] = ("icon",)
    ) -> None:
        """A stored model picture of ``models``: heights and covers at
        ``value``, the ground at sea level."""
        fields = {
            name: np.full((8, 16), value, np.uint8) for name in earth_cloud_model.STORED
        }
        fields["ground"][:] = 0
        earth_cloud_model.write_model(
            fields,
            earth_cloud_model.model_path(frame),
            models,
        )

    @staticmethod
    def _meta() -> dict:
        """The bundle's metadata, which describes both sets."""
        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        return json.loads((out_dir / "metadata.json").read_text())

    def test_exports_the_model_picture_of_a_frame(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 3))
        self._seed_model("2026050503", value=90)

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / STACK
        meta = self._meta()
        assert meta["stack"]["model"]["frames"] == ["2026050503"]
        assert meta["stack"]["model"]["coverage"] == [["2026050503", "2026050503"]]
        assert meta["stack"]["model"]["fields"] == list(earth_cloud_model.FIELDS)
        # The export credits the model (see ``systems``).
        assert meta["attribution"] == "Contains modified EUMETSAT data"
        assert meta["organisation"] == "EUMETSAT, NOAA"
        assert not (out_dir / "model_2026050500.webp").exists()
        with Image.open(out_dir / "model_2026050503.webp") as exported:
            picture = np.asarray(exported.convert("L"))
        assert picture.shape == (12 * 8 + 11 * cloud_tiles.GUTTER, 16)
        # Lossless: the covers come back exactly.
        low = earth_cloud_model.FIELDS.index("low") * (8 + cloud_tiles.GUTTER)
        assert (picture[low : low + 8] == 90).all()

    def test_records_the_models_of_each_picture(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_model("2026050500", models=("icon", "gfs"))
        proc._process_clouds()
        digest = self._meta()["stack"]["model_digests"]["2026050500"]
        assert digest["models"] == ["icon", "gfs"]
        assert digest["recipe"] == earth_cloud_model.ICON.recipe
        # The digest is cached while size and mtime hold.
        proc._process_clouds()
        assert self._meta()["stack"]["model_digests"]["2026050500"] == digest

        # A new picture of the slot is read again.
        self._seed_model("2026050500", value=60)
        path = earth_cloud_model.model_path("2026050500")
        later = path.stat().st_mtime + 10
        os.utime(path, (later, later))
        proc._process_clouds()
        digest = self._meta()["stack"]["model_digests"]["2026050500"]
        assert digest["models"] == ["icon"]

    def test_a_model_picture_after_the_frame_is_encoded(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        proc._process_clouds()
        out_dir = config.PROCESSED_DIR / STACK
        assert "model" not in self._meta()["stack"]

        self._seed_model("2026050500")
        proc._process_clouds()
        assert (out_dir / "model_2026050500.webp").exists()

        earth_cloud_model.model_path("2026050500").unlink()
        proc._process_clouds()
        assert not (out_dir / "model_2026050500.webp").exists()
        meta = self._meta()
        assert "model" not in meta["stack"]
        assert meta["attribution"] == "Contains modified EUMETSAT data"

    def test_leaves_out_a_model_picture_of_another_recipe(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        recipe = earth_cloud_model.ICON.recipe
        monkeypatch.setattr(earth_cloud_model.ICON, "recipe", recipe - 1)
        self._seed_model("2026050500")
        monkeypatch.setattr(earth_cloud_model.ICON, "recipe", recipe)

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / STACK
        assert not (out_dir / "model_2026050500.webp").exists()
        assert "model" not in self._meta()["stack"]

    def test_a_new_recipe_drops_the_exported_pictures_of_the_old(
        self, tmp_path, monkeypatch
    ):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_model("2026050500")
        proc._process_clouds()
        out_dir = config.PROCESSED_DIR / STACK
        assert (out_dir / "model_2026050500.webp").exists()

        monkeypatch.setattr(
            earth_cloud_model.ICON, "recipe", earth_cloud_model.ICON.recipe + 1
        )
        proc._process_clouds()

        assert not (out_dir / "model_2026050500.webp").exists()
        assert "model" not in self._meta()["stack"]

    def test_a_new_height_encodes_the_model_picture_again(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), height=200)
        self._seed_model("2026050500", value=150)
        proc._process_clouds()
        out = config.PROCESSED_DIR / STACK / "model_2026050500.webp"
        thin = int(earth_cloud_model._levels(earth_cloud_model.THIN_KM))
        # The ceiling, 150, is the top.
        with Image.open(out) as exported:
            assert np.asarray(exported.convert("L"))[0, 0] == 150 - thin

        self._seed_snapshot(src_dir, (2026, 5, 5, 0), height=100)
        # The digest of a source holds while its size and mtime do.
        height = earth_cloud_height.height_path("map", "2026050500")
        later = height.stat().st_mtime + 10
        os.utime(height, (later, later))
        proc._process_clouds()

        with Image.open(out) as exported:
            assert np.asarray(exported.convert("L"))[0, 0] == 100 - thin

    def test_a_repeated_slot_keeps_its_model_picture(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        for hour in (0, 3, 6):
            self._seed_snapshot(src_dir, (2026, 5, 5, hour), fill=90)
            self._seed_model(f"20260505{hour:02d}")

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / STACK
        meta = self._meta()
        assert meta["frames"] == ["2026050500"]
        assert meta["stack"]["model"]["frames"] == [
            "2026050500",
            "2026050503",
            "2026050506",
        ]
        assert meta["stack"]["model"]["coverage"] == [["2026050500", "2026050506"]]
        assert (out_dir / "model_2026050503.webp").exists()

    def test_drops_snapshots_that_repeat_the_frame_before(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), fill=90)
        self._seed_snapshot(src_dir, (2026, 5, 5, 3), fill=90)
        self._seed_snapshot(src_dir, (2026, 5, 5, 6), fill=90)
        self._seed_snapshot(src_dir, (2026, 5, 5, 9), fill=140)

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        meta = json.loads((out_dir / "metadata.json").read_text())
        # The frozen run ships once, as the start of the span it covers.
        assert meta["frames"] == ["2026050500", "2026050509"]
        assert not (out_dir / "low_2026050503.webp").exists()
        # Frozen time is still covered time, so the run spans every slot.
        assert meta["coverage"] == [["2026050500", "2026050509"]]

    def test_coverage_breaks_at_a_missing_slot(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 3))
        # 06:00 and 09:00 never arrived.
        self._seed_snapshot(src_dir, (2026, 5, 5, 12))

        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["coverage"] == [
            ["2026050500", "2026050503"],
            ["2026050512", "2026050512"],
        ]

    def test_incrementally_adds_new_snapshot(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        assert json.loads((out_dir / "metadata.json").read_text())["frames"] == [
            "2026050500"
        ]

        self._seed_snapshot(src_dir, (2026, 5, 5, 18))
        proc._process_clouds()
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["frames"] == ["2026050500", "2026050518"]
        # Both the pre-existing and the newly added frame are on disk.
        assert (out_dir / "low_2026050500.webp").exists()
        assert (out_dir / "low_2026050518.webp").exists()

    def test_encodes_a_changed_snapshot_again(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0), fill=40)
        self._seed_snapshot(src_dir, (2026, 5, 5, 3), fill=60)
        proc._process_clouds()
        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        before = {p.name: p.read_bytes() for p in out_dir.glob("low_*.webp")}

        # Another opacity, in a file of another size.
        mask = src_dir / "2026/05/05/00.png"
        Image.new("LA", (256, 128), (200, 60)).save(mask)
        proc._process_clouds()

        after = {p.name: p.read_bytes() for p in out_dir.glob("low_*.webp")}
        assert before.keys() == after.keys()
        changed = [name for name in before if before[name] != after[name]]
        assert changed == ["low_2026050500.webp"]

    def test_purges_outputs_for_vanished_snapshots(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        self._seed_snapshot(src_dir, (2026, 5, 5, 18))
        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        assert (out_dir / "low_2026050500.webp").exists()

        # Delete the older snapshot and reprocess; its outputs must go too.
        (src_dir / "2026" / "05" / "05" / "00.png").unlink()
        proc._process_clouds()
        meta = json.loads((out_dir / "metadata.json").read_text())
        assert meta["frames"] == ["2026050518"]
        assert not (out_dir / "low_2026050500.webp").exists()

    def test_skips_when_frame_inventory_unchanged(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)
        self._seed_snapshot(src_dir, (2026, 5, 5, 0))
        proc._process_clouds()

        out_dir = config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID
        first_ts = json.loads((out_dir / "metadata.json").read_text())["processed_at"]

        proc._process_clouds()
        second_ts = json.loads((out_dir / "metadata.json").read_text())["processed_at"]
        assert first_ts == second_ts

    def _seed_day(self, src_dir) -> list[str]:
        """Four slots that differ, each with a height and a model picture."""
        self._seed_metadata(src_dir)
        frames = []
        for hour in (0, 3, 6, 9):
            self._seed_snapshot(src_dir, (2026, 5, 5, hour), height=60 + 10 * hour)
            frames.append(f"20260505{hour:02d}")
            self._seed_model(frames[-1], value=50 + hour)
        return frames

    def test_workers_do_not_change_the_output(self, tmp_path, monkeypatch):
        runs = []
        for workers in (1, 4):
            monkeypatch.setattr(processor, "_CLOUD_WORKERS", workers)
            root = tmp_path / str(workers)
            proc, src_dir = self._make_processor(monkeypatch, root)
            self._seed_day(src_dir)
            for path in root.rglob("*.png"):
                os.utime(path, (1e9, 1e9))
            proc._process_clouds()
            meta = self._meta()
            del meta["processed_at"]
            files = {
                path.relative_to(root): path.read_bytes()
                for path in (root / "processed").rglob("*.webp")
            }
            # The dump also compares the order of the keys.
            runs.append((json.dumps(meta), files))
        assert len(runs[0][1]) >= 12
        assert runs[0] == runs[1]

    @pytest.mark.parametrize("force", [False, True])
    def test_a_stopped_run_goes_on_from_its_finished_frames(
        self, tmp_path, monkeypatch, force
    ):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        frames = self._seed_day(src_dir)
        if force:
            proc._process_clouds()
        write_tiers = cloud_tiles.write_tiers

        def stop_at_the_third(mask, height, out_dir, suffix):
            if suffix == f"_{frames[2]}":
                (out_dir / f"low{suffix}.webp").write_bytes(b"half")
                raise OSError("stopped")
            return write_tiers(mask, height, out_dir, suffix)

        monkeypatch.setattr(processor, "_CLOUD_WORKERS", 1)
        monkeypatch.setattr(cloud_tiles, "write_tiers", stop_at_the_third)
        with pytest.raises(OSError, match="stopped"):
            proc._process_clouds(force=force)

        stack_dir = config.PROCESSED_DIR / STACK
        meta = self._meta()
        assert meta["frames"] == frames
        # The worker can take one more frame before the stop.
        done = meta["stack"]["frames"]
        assert done[:2] == frames[:2]
        assert frames[2] not in done
        assert list(meta["stack"]["digests"]) == done
        finished = [
            *(config.PROCESSED_DIR / EARTH_CLOUDS_OBJECT_ID).glob("*.webp"),
            *(stack_dir / f"low_{frame}.webp" for frame in done),
        ]
        before = {path: path.stat().st_mtime_ns for path in finished}

        monkeypatch.setattr(cloud_tiles, "write_tiers", write_tiers)
        proc._process_clouds()

        assert {path: path.stat().st_mtime_ns for path in finished} == before
        meta = self._meta()
        assert meta["stack"]["frames"] == frames
        assert meta["stack"]["model"]["frames"] == frames
        for frame in frames:
            with Image.open(stack_dir / f"low_{frame}.webp") as tier:
                tier.load()

    def test_a_killed_run_leaves_no_digest_of_a_frame_in_work(
        self, tmp_path, monkeypatch
    ):
        """A kill runs no cleanup, so the metadata on disk must be right while
        a frame is being encoded."""
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        frames = self._seed_day(src_dir)
        proc._process_clouds()
        write_tiers = cloud_tiles.write_tiers
        seen = []

        def look(mask, height, out_dir, suffix):
            seen.append(suffix[1:] in self._meta()["stack"]["digests"])
            return write_tiers(mask, height, out_dir, suffix)

        monkeypatch.setattr(cloud_tiles, "write_tiers", look)
        proc._process_clouds(force=True)
        assert seen == [False] * len(frames)

    def test_a_static_layer_takes_the_flag_of_its_sidecar(self, tmp_path, monkeypatch):
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        (src_dir / "metadata.json").write_text(
            json.dumps({"source_url": "https://e.test", "artist_impression": True})
        )
        Image.new("RGBA", (256, 128), (200, 200, 200, 128)).save(src_dir / "c.png")
        proc._process_clouds(force=True)
        bundle = config.PROCESSED_DIR / f"{self.EARTH_BODY_ID}_clouds"
        meta = json.loads((bundle / "metadata.json").read_text())
        assert meta["frames"] == ["static"]
        assert meta["artist_impression"] is True

    def test_no_snapshots_warns_and_skips(self, tmp_path, monkeypatch, caplog):
        caplog.set_level("WARNING")
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        self._seed_metadata(src_dir)

        proc._process_clouds()
        assert any("no cloud snapshots" in r.message for r in caplog.records)

    def test_missing_clouds_dir_is_silent_noop(self, tmp_path, monkeypatch, caplog):
        caplog.set_level("WARNING")
        proc, src_dir = self._make_processor(monkeypatch, tmp_path)
        # Remove the dir created by _make_processor.
        src_dir.rmdir()

        proc._process_clouds()
        assert not caplog.records


class TestOpenLargeTiff:
    def test_averages_blocks_of_a_wide_map(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "WEBP_MAX", 2)
        pixels = np.zeros((2, 4, 3), np.uint8)
        pixels[0, 0] = [40, 80, 200]
        pixels[:, 2:] = 7
        path = tmp_path / "a.tif"
        for planar in (False, True):
            samples = np.moveaxis(pixels, -1, 0) if planar else pixels
            layout = "separate" if planar else "contig"
            tifffile.imwrite(path, samples, photometric="rgb", planarconfig=layout)
            averaged = np.asarray(open_image(path)).tolist()
            assert averaged == [[[10, 20, 50], [7, 7, 7]]]
        tifffile.imwrite(path, pixels[..., 0])
        assert np.asarray(open_image(path)).tolist() == [[[10] * 3, [7] * 3]]
        tifffile.imwrite(path, pixels, photometric="rgb")
        # Levels of a palette and of a negative are not brightness.
        white = np.full((3, 256), 65535, np.uint16)
        tifffile.imwrite(path, pixels[..., 0], photometric="palette", colormap=white)
        assert np.asarray(open_image(path)).shape == (2, 4, 3)
        tifffile.imwrite(path, pixels[..., 0], photometric="miniswhite")
        assert np.asarray(open_image(path)).shape == (2, 4, 3)
        tifffile.imwrite(path, pixels, photometric="rgb")
        # Only a wide image is averaged.
        monkeypatch.setattr(config, "WEBP_MAX", 3)
        assert np.asarray(open_image(path)).shape == (2, 4, 3)

    def test_ground_with_no_data_is_grey(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "WEBP_MAX", 2)
        pixels = np.full((2, 4), 200, np.uint8)
        pixels[:, :2] = 0
        path = tmp_path / "a.tif"
        tifffile.imwrite(path, pixels)
        averaged = np.asarray(open_image(path, nodata=0)).tolist()
        assert averaged == [[[72] * 3, [200] * 3]]
        tifffile.imwrite(path, np.stack([pixels] * 3, -1), photometric="rgb")
        with pytest.raises(ValueError, match="`nodata`"):
            open_image(path, nodata=0)


class TestPlaceOnGlobe:
    GREY: ClassVar[list[int]] = [72, 72, 72]

    def test_a_band_of_latitude_lands_at_its_rows(self):
        band = np.zeros((4, 12, 3), np.uint8)
        band[:2] = 200
        img = np.asarray(place_on_globe(Image.fromarray(band), [-60, 60]))
        assert img[:, 0].tolist() == [self.GREY, *[[200] * 3] * 2, *[[0] * 3] * 2] + [
            self.GREY
        ]


class TestMendColumns:
    def test_a_run_fades_between_its_sides(self):
        """The second run goes over the seam."""
        row = [9, 40, 9, 9, 10, 50, 9]
        img = Image.fromarray(np.array([[[v] * 3 for v in row]], np.uint8))
        mended = np.asarray(mend_columns(img, [[2, 3], [6, 0]]))
        assert mended[0, :, 0].tolist() == [43, 40, 30, 20, 10, 50, 47]


class TestColourFromScale:
    STOPS: ClassVar[list[list]] = [[0.5, "#000000"], [0.7, "#64c800"]]
    SCALE: ClassVar[dict] = {"stops": STOPS}

    @pytest.fixture(autouse=True)
    def _small_tiers(self, monkeypatch):
        monkeypatch.setattr(config, "EXPORT_SIZES", [2, 8])

    @staticmethod
    def _raster(path, values):
        gdal = (
            '<GDALMetadata><Item name="OFFSET" sample="0" role="offset">0.1</Item>'
            '<Item name="SCALE" sample="0" role="scale">0.001</Item></GDALMetadata>'
        )
        tifffile.imwrite(
            path,
            np.array(values, np.int16),
            extratags=[
                (42112, "s", 0, gdal, True),
                (42113, "s", 0, "-32768", True),
            ],
        )
        return path

    def test_values_take_the_colours_of_the_scale(self, tmp_path):
        """Values follow the GDAL scale and offset, and stay flat past the
        ends."""
        path = self._raster(tmp_path / "values.tif", [[0, 500], [900, 550]])
        assert np.asarray(colour_values(path, self.SCALE)).tolist() == [
            [[0, 0, 0], [50, 100, 0]],
            [[100, 200, 0], [75, 150, 0]],
        ]

    def test_gaps_are_grey(self, tmp_path):
        """A line of one pixel is, and so is a wide gap up to its edges."""
        values = np.full((40, 80), 500)
        values[:, 0] = values[0] = values[5, 7] = -32768
        values[10:30, 20:50] = -32768
        path = self._raster(tmp_path / "a.tif", values)
        grey = (np.asarray(colour_values(path, self.SCALE)) == 72).all(-1)
        assert np.array_equal(grey, values == -32768)

    def test_an_entry_can_have_wider_gaps_filled(self, tmp_path):
        values = np.full((4, 40), 500)
        values[:, 10:22] = -32768
        path = self._raster(tmp_path / "a.tif", values)
        grey = (np.asarray(colour_values(path, self.SCALE)) == 72).all(-1)
        assert grey.sum() == 4 * 12
        assert (
            np.asarray(colour_values(path, self.SCALE, gap_width=12)) == [50, 100, 0]
        ).all()

    def test_ground_with_no_value_in_the_mask_is_a_gap(self, tmp_path):
        values = np.full((4, 40), 500)
        spoilt, blank = values.copy(), values.copy()
        spoilt[:, 10] = 900
        blank[:, 10] = -32768
        path = self._raster(tmp_path / "a.tif", spoilt)
        mask = self._raster(tmp_path / "b.tif", blank)
        img = np.asarray(colour_values(path, self.SCALE, masks=[mask]))
        assert np.array_equal((img == 72).all(-1), blank == -32768)

    def test_a_mask_on_another_grid_is_refused(self, tmp_path):
        path = self._raster(tmp_path / "a.tif", np.full((4, 40), 500))
        mask = self._raster(tmp_path / "b.tif", np.full((4, 20), 500))
        with pytest.raises(ValueError, match=r"^b\.tif: a mask of \(4, 20\)"):
            colour_values(path, self.SCALE, masks=[mask])

    def test_a_float_tiff_takes_the_ends_and_factor_of_its_entry(self, tmp_path):
        path = tmp_path / "a.tif"
        tifffile.imwrite(path, np.array([[0.1, 0.2], [0.3, 0.15]], np.float32))
        scale = {"ends": ["less", "more"], "colours": ["#000000", "#6432c8"]}
        layout = {"scale": 100, "ends": [10, 20]}
        assert np.asarray(colour_values(path, scale, layout)).tolist() == [
            [[0, 0, 0], [100, 50, 200]],
            [[100, 50, 200], [50, 25, 100]],
        ]

    def test_reads_raw_samples_of_a_band_of_latitude(self, tmp_path):
        """The ground outside the band is grey."""
        path = tmp_path / "a.img"
        samples = np.array([[500, -1], [700, 600]], "<i2")
        path.write_bytes(b"header" + samples.tobytes())
        layout = {
            "shape": [2, 2],
            "sample": "<i2",
            "scale": 0.001,
            "nodata": -1,
            "header_bytes": 6,
        }
        img = np.asarray(colour_values(path, self.SCALE, layout, [-45, 45]))
        assert img[:, 0].tolist() == [
            [72, 72, 72],
            [0, 0, 0],
            [100, 200, 0],
            [72, 72, 72],
        ]

    def test_reads_a_text_from_the_south_pole(self, tmp_path):
        path = tmp_path / "a.txt"
        path.write_text("# lat, value\n-90, 0.5\n-90, 0.5\n 0, 0.7\n 0, 0.7\n")
        layout = {"shape": [2, 2], "column": 1, "south_first": True}
        img = np.asarray(colour_values(path, self.SCALE, layout))
        assert img[:, 0].tolist() == [[100, 200, 0], [0, 0, 0]]

    def test_reads_a_text_with_spaces(self, tmp_path):
        path = tmp_path / "a.tab"
        path.write_text("  0  -90.0   5.0E-001\n  1    0.0   7.0E-001\n")
        img = colour_values(path, self.SCALE, {"shape": [1, 2], "column": 2})
        assert np.asarray(img).tolist() == [[[0, 0, 0], [100, 200, 0]]]

    def test_a_cell_takes_the_facet_nearest_to_it_on_the_globe(self, tmp_path):
        """The facet at 350° E is the nearest one across the seams at 0° and
        180°, and the one by the pole for a whole row. An empty facet is a gap."""
        path = tmp_path / "a.fits"
        facets = {
            "LATITUDE": [80, 0, 0, 0, -45],
            "LONGITUDE": [200, 350, 90, 180, 0],
            "VALUE": [0.7, 0.5, 0.6, 0.55, np.nan],
        }
        columns = [fits.Column(k, "E", array=v) for k, v in facets.items()]
        fits.BinTableHDU.from_columns(columns).writeto(path)
        layout = {"shape": [3, 8], "facets": "VALUE"}
        values = image_io._open_facets(path, "VALUE", (3, 8))
        assert np.allclose(values[0], 0.7)
        assert np.allclose(values[1], [0.55, 0.55, 0.5, 0.5, 0.5, 0.6, 0.6, 0.55])
        assert np.isnan(values[2, 3:5]).all()
        # The gap is thin, so the map has it filled.
        img = np.asarray(colour_values(path, self.SCALE, layout))
        assert img[1, [2, 5]].tolist() == [[0, 0, 0], [50, 100, 0]]

    def test_resamples_values_and_not_colours(self, tmp_path, monkeypatch):
        """A wide raster is averaged before it is coloured, and a narrow one
        is enlarged across the seam of the longitudes."""
        path = self._raster(tmp_path / "a.tif", [[0, 900], [0, 900]])
        monkeypatch.setattr(config, "WEBP_MAX", 1)
        monkeypatch.setattr(config, "EXPORT_SIZES", [1])
        assert np.asarray(colour_values(path, self.SCALE)).tolist() == [[[25, 50, 0]]]
        path = self._raster(tmp_path / "b.tif", [[500, 500, 500, 600]] * 2)
        monkeypatch.setattr(config, "WEBP_MAX", 100)
        monkeypatch.setattr(config, "EXPORT_SIZES", [16])
        img = np.asarray(colour_values(path, self.SCALE))
        assert img.shape == (8, 16, 3)
        assert img[0, 0, 1] > img[0, 6, 1]

    def test_ends_are_the_darkest_and_brightest_level(self, tmp_path):
        """The colours are spread evenly over 0 to 255."""
        path = tmp_path / "a.tif"
        tifffile.imwrite(path, np.array([[0, 255], [51, 204]], np.uint8))
        scale = {"ends": ["dark", "bright"], "colours": ["#000000", "#6432c8"]}
        assert np.asarray(colour_values(path, scale)).tolist() == [
            [[0, 0, 0], [100, 50, 200]],
            [[20, 10, 40], [80, 40, 160]],
        ]

    def test_ends_can_be_values_that_go_down(self, tmp_path):
        """A count that is low where the ground has much of a thing."""
        path = tmp_path / "a.txt"
        path.write_text("10\n6\n2\n1\n")
        layout = {"shape": [2, 2], "column": 0, "ends": [10, 2]}
        scale = {"ends": ["less", "more"], "colours": ["#000000", "#6432c8"]}
        assert np.asarray(colour_values(path, scale, layout)).tolist() == [
            [[0, 0, 0], [50, 25, 100]],
            [[100, 50, 200], [100, 50, 200]],
        ]

    def test_dead_columns_take_the_values_beside_them(self, tmp_path):
        """A run can go over the edge of the file."""
        values = np.full((4, 16), 500)
        values[:, [14, 15, 0, 1]] = 900
        path = self._raster(tmp_path / "a.tif", values)
        img = np.asarray(colour_values(path, self.SCALE, dead_columns=[[14, 1]]))
        assert (img == [50, 100, 0]).all()

    def test_a_gap_beside_dead_columns_stays_grey(self, tmp_path):
        values = np.full((4, 16), 500)
        values[1, 3:5] = values[2, 9] = -32768
        path = self._raster(tmp_path / "a.tif", values)
        img = np.asarray(colour_values(path, self.SCALE, dead_columns=[[5, 6]]))
        assert np.array_equal((img == 72).all(-1), values == -32768)

    def test_draws_the_magnetic_field_of_a_magnetic_model(self, tmp_path):
        """In Schmidt's normalisation the terms of degree 1 are 2g sin(lat),
        2g cos(lat) cos(lon) and 2h cos(lat) sin(lon), and fall with the cube
        of the distance."""
        path = tmp_path / "a.sh.gz"
        terms = "2018 1\nn m g h\n1 0 3.0\n1 1 5.0 -7.0\n"
        path.write_bytes(gzip.compress(terms.encode()))
        lat = np.radians([[67.5], [22.5], [-22.5], [-67.5]])
        lon = np.radians(np.arange(-157.5, 180, 45))
        ground = 2 * (
            3 * np.sin(lat) + np.cos(lat) * (5 * np.cos(lon) - 7 * np.sin(lon))
        )
        for altitude, share in ((0, 1), (100, 1 / 8)):
            field = magnetic_field(path, (4, 8), radius_km=100, altitude_km=altitude)
            assert np.allclose(field, ground * share, atol=1e-5)

    def test_draws_the_strength_of_a_magnetic_field(self, tmp_path):
        """A dipole along the axis has the strength g sqrt(1 + 3 sin²(lat)). A
        turn of the axis to the equator turns the field with it."""
        path = tmp_path / "a.sh.gz"
        lat = np.radians([[67.5], [22.5], [-22.5], [-67.5]])
        lon = np.radians(np.arange(-157.5, 180, 45))
        for terms, along in (
            ("0 0 9.0 0.0\n1 0 3.0 0.0\n1 1 0.0 0.0\n", np.sin(lat) + 0 * lon),
            ("1 0 0.0\n1 1 0.0 3.0\n", np.cos(lat) * np.sin(lon)),
        ):
            path.write_bytes(gzip.compress(terms.encode()))
            field = magnetic_field(
                path, (4, 8), radius_km=100, altitude_km=0, strength=True
            )
            assert np.allclose(field, 3 * np.sqrt(1 + 3 * along**2), atol=1e-5)

    def test_a_log_scale_goes_by_the_logarithm_of_the_value(self, tmp_path):
        path = tmp_path / "a.txt"
        path.write_text("10\n1\n0\n1000\n")
        layout = {"shape": [2, 2], "column": 0}
        scale = {"log": True, "stops": [[1, "#000000"], [100, "#6432c8"]]}
        assert np.asarray(colour_values(path, scale, layout)).tolist() == [
            [[50, 25, 100], [0, 0, 0]],
            [[0, 0, 0], [100, 50, 200]],
        ]

    def test_joins_a_grid_of_pds_images_and_leaves_out_values_over_the_max(
        self, tmp_path
    ):
        """One image has a column past its share, and a wide run of bad values
        is grey."""
        west, east = np.full((40, 41), 2, "<f4"), np.full((40, 40), 4, "<f4")
        west[:, 40] = 3
        east[:, 10:30] = 99
        for name, samples in (("w.img", west), ("e.img", east)):
            size = samples.shape[1] * 4
            label = (
                f"RECORD_BYTES = {size}\r\n^IMAGE = 2\r\n"
                "SAMPLE_TYPE = PC_REAL\r\nSAMPLE_BITS = 32\r\n"
                f"LINES = 40\r\nLINE_SAMPLES = {samples.shape[1]}\r\nEND\r\n"
            )
            (tmp_path / name).write_bytes(
                label.encode().ljust(size) + samples.tobytes()
            )
        scale = {"stops": [[2, "#000000"], [4, "#6432c8"]]}
        layout = {"shape": [40, 80], "label": "pds3", "max": 15}
        grid = [[tmp_path / "w.img", tmp_path / "e.img"]]
        img = np.asarray(colour_values(grid[0][0], scale, layout, grid=grid))
        assert img[20, [39, 40, 60]].tolist() == [
            [0, 0, 0],
            [100, 50, 200],
            [72, 72, 72],
        ]
        with pytest.raises(ValueError, match="the grid is"):
            colour_values(grid[0][0], scale, layout | {"shape": [80, 80]}, grid=grid)

    def test_a_cell_is_the_mean_of_the_corners_in_a_text(self, tmp_path):
        path = tmp_path / "a.dat"
        path.write_text("  0\n 400\n 0\n 200\n 200\n 200\n")
        layout = {"shape": [2, 3], "column": 0, "corners": True}
        scale = {"stops": [[0, "#000000"], [400, "#c86428"]]}
        img = np.asarray(colour_values(path, scale, layout))
        assert img.tolist() == [[[100, 50, 20]] * 2]

    def test_a_cell_is_the_mean_of_the_corners_in_plain_samples(self, tmp_path):
        path = tmp_path / "a.fits"
        nodes = np.array([[0, 400, 0], [200, 200, 200]], ">f4")
        path.write_bytes(b"head" + nodes.tobytes())
        layout = {"shape": [2, 3], "sample": ">f4", "header_bytes": 4, "corners": True}
        scale = {"stops": [[0, "#000000"], [400, "#c86428"]]}
        img = np.asarray(colour_values(path, scale, layout))
        assert img.tolist() == [[[100, 50, 20]] * 2]

    def test_blank_latitudes_are_grey_inside_the_range_of_the_map(self, tmp_path):
        """The rows are 30 degrees each, from 60 north. The bad values between
        the equator and 30 south don't show in the rows beside them."""
        path = tmp_path / "a.raw"
        values = np.repeat(np.array([4, 4, 0, 4, 4], "u1"), 4)
        path.write_bytes(values.tobytes())
        layout = {"shape": [5, 4], "sample": "u1", "blank_lats": [[-30, 0]]}
        scale = {"stops": [[0, "#000000"], [4, "#6432c8"]]}
        img = np.asarray(colour_values(path, scale, layout, lat_range=[-90, 60]))
        grey, seen = [72, 72, 72], [100, 50, 200]
        assert img[:, 0].tolist() == [grey, seen, seen, grey, seen, seen]

    def test_a_magnetic_model_has_all_its_terms(self, tmp_path):
        path = tmp_path / "a.sh.gz"
        path.write_bytes(gzip.compress(b"1 0 3.0\n2 0 5.0\n"))
        with pytest.raises(ValueError, match="do not fill"):
            magnetic_field(path, (4, 8), radius_km=100, altitude_km=0)

    @staticmethod
    def _gravity_model(path, normalised=1):
        """GM / R² is 1 Gal. The terms of degree 1 and 3 must not show."""
        terms = {(1, 0): (9, 0), (2, 0): (3, 0), (2, 2): (5, -7), (3, 1): (8, 8)}
        head = f"MARK##1  100.0, 0.1, 0.0, 3, 3, {normalised}, 0.0, 0.0"
        lines = ["LABEL = A, B", head]
        for degree in range(1, 4):
            for order in range(degree + 1):
                c, s = terms.get((degree, order), (0, 0))
                lines.append(f" {degree}, {order}, {c}.0E+00, {s}.0E+00, .1E-9, 0.0")
        path.write_text("\r\n".join(lines))

    def test_draws_the_free_air_anomaly_of_a_gravity_model(self, tmp_path):
        """A term of degree 2 has the weight 2 - 1. Fully normalised, the mean
        of its square over the sphere is 1."""
        path = tmp_path / "a.a01"
        self._gravity_model(path)
        lat = np.radians([[67.5], [22.5], [-22.5], [-67.5]])
        lon = np.radians(np.arange(-157.5, 180, 45))
        zonal = np.sqrt(5) * (3 * np.sin(lat) ** 2 - 1) / 2
        sectoral = np.sqrt(15) / 2 * np.cos(lat) ** 2
        waves = 5 * np.cos(2 * lon) - 7 * np.sin(2 * lon)
        anomaly = gravity_anomaly(path, (4, 8), max_degree=2)
        assert np.allclose(anomaly, 3 * zonal + sectoral * waves, atol=1e-5)

    def test_a_gravity_model_is_normalised_and_has_the_degree(self, tmp_path):
        path = tmp_path / "a.a01"
        self._gravity_model(path)
        with pytest.raises(ValueError, match="no degree 4"):
            gravity_anomaly(path, (4, 8), max_degree=4)
        self._gravity_model(path, normalised=0)
        with pytest.raises(ValueError, match="normalised"):
            gravity_anomaly(path, (4, 8), max_degree=2)

    def test_an_anomaly_can_be_against_the_pull_of_the_ellipsoid(self, tmp_path):
        """The published coefficients of GRS80 leave nothing. With the sphere,
        J2 is an anomaly of about 1 Gal."""
        path = tmp_path / "a.gfc"
        zonals = {2: -0.484166774985e-3, 4: 0.790303733511e-6, 6: -0.168724961151e-8}
        lines = [
            f"gfc {degree} {order} {zonals.get(degree, 0) if order == 0 else 0} 0 0 0"
            for degree in range(7)
            for order in range(degree + 1)
        ]
        head = "earth_gravity_constant 3.986005e14\nradius 6378137.0\nend_of_head =\n"
        path.write_text(head + "\n".join(lines))
        anomaly = gravity_anomaly(path, (8, 16), max_degree=6, ellipsoid="GRS80")
        assert np.abs(anomaly).max() < 1e-5
        assert np.abs(gravity_anomaly(path, (8, 16), max_degree=6)).max() > 0.9

        path.write_text("norm unnormalized\nend_of_head\ngfc 2 0 1 0 0 0")
        with pytest.raises(ValueError, match="normalised"):
            gravity_anomaly(path, (8, 16), max_degree=2)

    def test_a_term_of_high_degree_keeps_its_size(self):
        """At the pole a zonal function has the square n + 1/2. On the equator
        the last order has a mean square of 1/2 over the globe."""
        degree = 1500
        weights = np.zeros((degree + 1, degree + 1), complex)
        weights[degree, 0] = 1
        top = _synthesise(weights, 4, np.radians([89.99999, -89.99999]))
        assert np.allclose(top, np.sqrt(degree + 0.5), rtol=1e-4)
        weights[degree] = 0
        weights[degree, degree] = 1
        lats = np.radians(np.arange(-89.95, 90, 0.1))
        sectoral = _synthesise(weights, 4, lats)[:, 2].astype(float)
        wave = np.cos(np.radians(45 * degree))
        mean = np.average((sectoral / wave) ** 2, weights=np.cos(lats))
        assert np.isclose(mean, 1 / 2, rtol=1e-3)

    def test_draws_one_epoch_of_the_igrf(self, tmp_path):
        path = tmp_path / "igrf.txt"
        path.write_text(
            "# comment\ng/h n m 2020.0 2025.0 2025-30\n"
            "g 1 0 1.0 3.0 0\ng 1 1 1.0 0.0 0\nh 1 1 1.0 0.0 0\n"
        )
        lat = np.radians([67.5, 22.5, -22.5, -67.5])
        field = magnetic_field(path, (4, 8), 100, 0, epoch=2025)
        assert np.allclose(field, (6 * np.sin(lat))[:, None])
        with pytest.raises(ValueError, match="no epoch 2030"):
            magnetic_field(path, (4, 8), 100, 0, epoch=2030)

    def test_adds_up_the_layers_of_a_netcdf_file(self, tmp_path):
        path = tmp_path / "a.nc"
        with h5py.File(path, "w") as file:
            file["top"] = [[100.0, 0], [50, 200]]
            file["base"] = [[100.0, 0], [150, 200]]
        layout = {"shape": [2, 2], "sum_of": ["top", "base"], "south_first": True}
        scale = {"stops": [[0, "#000000"], [400, "#c86428"]]}
        assert np.asarray(colour_values(path, scale, layout)).tolist() == [
            [[100, 50, 20], [200, 100, 40]],
            [[100, 50, 20], [0, 0, 0]],
        ]

    def test_a_cell_is_the_mean_of_the_corners_in_a_netcdf_file(self, tmp_path):
        path = tmp_path / "a.nc"
        with h5py.File(path, "w") as file:
            file["data"] = [[0.0, 400, 0], [200, 200, 200], [100, 300, 100]]
        layout = {"shape": [3, 3], "dataset": "data"}
        scale = {"stops": [[0, "#000000"], [400, "#c86428"]]}
        assert np.asarray(colour_values(path, scale, layout)).tolist() == [
            [[100, 50, 20]] * 2,
            [[100, 50, 20]] * 2,
        ]
        with pytest.raises(ValueError, match="not a dataset"):
            colour_values(path, scale, layout | {"shape": [2, 2]})

    def test_a_gap_keeps_its_size_when_the_raster_is_enlarged(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(config, "EXPORT_SIZES", [320])
        values = np.full((80, 160), 500)
        values[30:50, 60:80] = -32768
        path = self._raster(tmp_path / "a.tif", values)
        blank = (np.asarray(colour_values(path, self.SCALE)) == 72).all(-1)
        known = np.asarray(colour_values(path, self.SCALE))[~blank]
        assert blank.sum() == (2 * 20) ** 2
        assert (known == [50, 100, 0]).all()

    def test_a_changed_drawing_value_draws_the_map_again(self):
        layer = {"kind": "fields", "name": "a", "scale": {"stops": self.STOPS}}
        entry = {
            "type": "cylindrical",
            "file": "a.tif",
            "layer": layer,
            "colour_from_scale": True,
        }
        chart = {
            "type": "cylindrical",
            "file": "a.tif",
            "crop": [0, 0, 9, 9],
            "lat_range": [-60, 60],
        }
        units = {"member": "a.shp", "column": "u", "colours": {"a": "#ca9475"}}
        geology = {"type": "cylindrical", "file": "a.tif", "units": units}
        recoloured = {**units, "colours": {"a": "#80cc28"}}
        for made, new in (
            (entry, entry | {"layer": layer | {"scale": {"stops": self.STOPS[:1]}}}),
            (entry, entry | {"colour_from_scale": False}),
            (entry, entry | {"values": {"shape": [2, 4], "sample": "<f4"}}),
            (chart, chart | {"crop": [0, 0, 9, 8]}),
            (chart, chart | {"turn": 180}),
            (chart, chart | {"sheets": [chart]}),
            (geology, geology | {"units": recoloured}),
            (geology, geology | {"dead_columns": [[0, 1]]}),
            (entry, entry | {"nodata": 0}),
            (entry, entry | {"grid": [["a.tif", "b.tif"]]}),
        ):
            existing = {"source_file": "a.tif", "drawing": drawing_digest(made)}
            assert stale_metadata_reason(existing, made) is None
            described = made | {"description": "new"}
            assert stale_metadata_reason(existing, described) is None
            assert stale_metadata_reason(existing, new) == "drawing values changed"

    def test_new_code_draws_the_maps_it_draws_again(self, monkeypatch):
        """It leaves the other maps as they are."""
        plain = {"type": "cylindrical", "file": "a.tif"}
        layer = {"kind": "fields", "name": "a", "scale": {"stops": self.STOPS}}
        values = plain | {"layer": layer, "colour_from_scale": True}
        band = plain | {"lat_range": [-60, 60]}
        mended = plain | {"dead_column": 0}
        before = [drawing_digest(entry) for entry in (values, band, mended)]
        monkeypatch.setattr(image_io, "RECIPE", image_io.RECIPE + 1)
        after = [drawing_digest(entry) for entry in (values, band, mended)]
        assert [a == b for a, b in zip(before, after, strict=True)] == [
            False,
            False,
            True,
        ]

    def test_a_plain_picture_has_no_drawing(self):
        assert drawing_digest({"type": "cylindrical", "file": "a.tif"}) is None


class TestRepairThinGaps:
    """Nodata slivers interpolate from neighbours; wide gaps fall through."""

    @staticmethod
    def _grid(nan_cols=(), nan_rows=()) -> tuple[np.ndarray, np.ndarray]:
        y, x = np.mgrid[0:8, 0:16]
        elev = (x * 0.25 + y * 0.5).astype(np.float32)
        for c in nan_cols:
            elev[:, c] = np.nan
        for r in nan_rows:
            elev[r, :] = np.nan
        return elev, np.isfinite(elev)

    def test_dead_column_interpolates_from_both_sides(self):
        elev, finite = self._grid(nan_cols=(7,))
        assert repair_thin_gaps(elev, finite) == 8
        assert np.allclose(elev[:, 7], np.arange(8) * 0.5 + 7 * 0.25)

    def test_edge_column_uses_the_longitude_wrap(self):
        # Column 0's left neighbour is the last column: the map is a cylinder.
        elev, finite = self._grid(nan_cols=(0,))
        assert repair_thin_gaps(elev, finite) == 8
        assert np.isfinite(elev[:, 0]).all()

    def test_pole_row_fills_from_the_row_below(self):
        # Latitude clamps, so row 0 has only one valid vertical neighbour.
        elev, finite = self._grid(nan_rows=(0,))
        assert repair_thin_gaps(elev, finite) == 16
        assert np.allclose(elev[0], elev[1])

    def test_wide_gap_keeps_a_core_for_the_flat_fill(self):
        elev, finite = self._grid(nan_cols=range(2, 14))
        repair_thin_gaps(elev, finite)
        assert not np.isfinite(elev[:, 7]).any()

    def test_a_wide_gap_goes_evenly_from_side_to_side(self):
        elev = np.array([[1, 1, *[np.nan] * 9, 11, 11]] * 4, np.float32)
        repair_thin_gaps(elev, np.isfinite(elev), 10)
        assert np.allclose(elev[:, 1:12], np.arange(1, 12), atol=0.3)

    def test_a_gap_over_the_given_width_keeps_its_core(self):
        elev = np.full((4, 40), 5, np.float32)
        elev[:, 10:30] = np.nan
        repair_thin_gaps(elev, np.isfinite(elev), 10)
        assert np.isnan(elev[0]).sum() == 10
        assert np.nanmax(elev) == np.nanmin(elev) == 5

    def test_fully_mapped_grid_is_untouched(self):
        elev, finite = self._grid()
        before = elev.copy()
        assert repair_thin_gaps(elev, finite) == 0
        assert np.array_equal(elev, before)
