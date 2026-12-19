"""Tests for the tile pyramids of the cloud snapshots."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from space_map_data.ingest.providers.textures import cloud_tiles, config, tiles
from space_map_data.ingest.providers.textures.processor import TextureProcessor


class TestBuild:
    """One snapshot's pyramid, on tiles of 16 pixels."""

    def _build(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "TILE_SIZE", 16)
        # West half clear, east half opaque.
        opacity = np.zeros((128, 256), dtype=np.uint8)
        opacity[:, 128:] = 255
        mask = tmp_path / "03.png"
        Image.merge(
            "LA", (Image.new("L", (256, 128), 255), Image.fromarray(opacity))
        ).save(mask)
        caps = {}
        for cap, value in zip(tiles.CAP_FOLDERS, (40, 200), strict=True):
            caps[cap] = tmp_path / f"{cap}.png"
            Image.new("L", (128, 128), value).save(caps[cap])
        out_dir = tmp_path / "2026121203"
        return out_dir, cloud_tiles.build(mask, caps, out_dir)

    @staticmethod
    def _value(path) -> int:
        with Image.open(path) as tile:
            assert tile.size == (16, 16)
            return int(np.asarray(tile.convert("L")).mean().round())

    def test_tiles_hold_the_opacity_at_every_level(self, tmp_path, monkeypatch):
        out_dir, _ = self._build(tmp_path, monkeypatch)

        for level, east in ((0, 1), (3, 15)):
            assert self._value(out_dir / f"{level}/0/0.webp") <= 2
            assert self._value(out_dir / f"{level}/{east}/0.webp") >= 253
        for level in (1, 4):
            assert (
                abs(
                    self._value(
                        out_dir / f"north/{level}/{level // 4}/{level // 4}.webp"
                    )
                    - 40
                )
                <= 2
            )
            assert (
                abs(
                    self._value(
                        out_dir / f"south/{level}/{level // 4}/{level // 4}.webp"
                    )
                    - 200
                )
                <= 2
            )

    def test_the_finest_cap_level_has_the_tiles_of_its_patch(
        self, tmp_path, monkeypatch
    ):
        out_dir, (count, size) = self._build(tmp_path, monkeypatch)

        written = sorted(p for p in out_dir.rglob("*") if p.is_file())
        assert (count, size) == (len(written), sum(p.stat().st_size for p in written))
        first, last = cloud_tiles.patches({})[0]["x"]
        columns = sorted(int(p.name) for p in (out_dir / "north/4").iterdir())
        assert columns == list(range(first, last + 1))
        # 170 of the map, 21 and 36 of each cap.
        assert count == 170 + 2 * (21 + 36)


class TestProcess:
    """Keeping the pyramids of all snapshots up to date."""

    FRAMES = ("2026121200", "2026121203", "2026121206")

    @pytest.fixture
    def built(self, tmp_path, monkeypatch) -> list[str]:
        """Stored snapshots, and the list that their builds go to."""
        for name, folder in (
            ("EARTH_CLOUDS_DIR", "masks"),
            ("EARTH_CLOUD_CAPS_DIR", "caps"),
            ("PROCESSED_DIR", "textures"),
            ("TILES_PROCESSED_DIR", "tiles"),
            ("TILES_METADATA_DIR", "tiles-metadata"),
        ):
            monkeypatch.setattr(config, name, tmp_path / folder)
        for frame in self.FRAMES:
            for path in self._sources(frame):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(frame)
        bundle = config.PROCESSED_DIR / config.EARTH_CLOUDS_OBJECT_ID / "metadata.json"
        bundle.parent.mkdir(parents=True)
        bundle.write_text(json.dumps({"frames": self.FRAMES, "type": "clouds_overlay"}))
        done: list[str] = []

        def build(mask: Path, caps: dict[str, Path], out_dir: Path) -> tuple[int, int]:
            out_dir.mkdir(parents=True, exist_ok=True)
            done.append(out_dir.name)
            return 1, 1

        monkeypatch.setattr(cloud_tiles, "build", build)
        return done

    @staticmethod
    def _sources(frame: str) -> list[Path]:
        day = config.EARTH_CLOUDS_DIR / frame[:4] / frame[4:6] / frame[6:8]
        caps = [
            config.EARTH_CLOUD_CAPS_DIR / c / f"{frame}.png" for c in ("north", "south")
        ]
        return [day / f"{frame[8:]}.png", *caps]

    @staticmethod
    def _run() -> dict:
        TextureProcessor.__new__(TextureProcessor)._process_cloud_tiles()
        folder = config.TILES_METADATA_DIR / config.EARTH_CLOUDS_OBJECT_ID
        return json.loads((folder / "metadata.json").read_text())

    def test_builds_only_what_is_new_or_changed(self, built):
        assert self._run()["since"] == self.FRAMES[0]
        assert built == list(reversed(self.FRAMES))

        self._sources(self.FRAMES[1])[0].write_text("another mask")
        built.clear()
        self._run()
        assert built == [self.FRAMES[1]]

    def test_a_snapshot_without_caps_keeps_the_older_pyramids(self, built):
        self._run()
        self._sources(self.FRAMES[1])[1].unlink()

        assert self._run()["since"] == self.FRAMES[2]

        folder = config.TILES_PROCESSED_DIR / config.EARTH_CLOUDS_OBJECT_ID
        assert sorted(p.name for p in folder.iterdir()) == list(self.FRAMES)

    def test_goes_on_after_a_stop(self, built, monkeypatch):
        build, stop_at = cloud_tiles.build, self.FRAMES[0]

        def stopped(mask: Path, caps: dict, out_dir: Path) -> tuple[int, int]:
            if out_dir.name == stop_at:
                raise KeyboardInterrupt
            return build(mask, caps, out_dir)

        monkeypatch.setattr(cloud_tiles, "build", stopped)
        with pytest.raises(KeyboardInterrupt):
            self._run()
        built.clear()
        monkeypatch.setattr(cloud_tiles, "build", build)

        self._run()
        assert built == [stop_at]
