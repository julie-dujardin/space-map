"""Tests for the tile pyramids of the cloud snapshots."""

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from scipy import ndimage

from space_map_data.download.providers.images import (
    earth_cloud_height,
    earth_cloud_mask,
)
from space_map_data.ingest.providers.textures import cloud_tiles, config, tiles
from space_map_data.ingest.providers.textures.encoding import webp_kwargs
from space_map_data.ingest.providers.textures.processor import (
    TextureProcessor,
    _source_digest,
)

GUTTER = cloud_tiles.GUTTER
OLD = config.EARTH_CLOUDS_OBJECT_ID
STACK = config.EARTH_CLOUD_STACK_ID


def _coded(picture: np.ndarray) -> np.ndarray:
    """``picture`` through lossy WebP at the quality of the tiles."""
    buffer = io.BytesIO()
    Image.fromarray(picture).save(buffer, "webp", **webp_kwargs(lossless=False))
    with Image.open(buffer) as decoded:
        return np.asarray(decoded.convert("L")).astype(int)


class TestLayout:
    """Opacity over height, with a gutter between them."""

    def test_the_gutter_repeats_the_edge_of_each_half(self):
        opacity = np.arange(32, dtype=np.uint8).reshape(4, 8)
        height = opacity + 100

        tile = cloud_tiles.stack(opacity, height)

        assert tile.shape == (8 + GUTTER, 8)
        assert (tile[:4] == opacity).all()
        assert (tile[4 : 4 + GUTTER // 2] == opacity[-1]).all()
        assert (tile[4 + GUTTER // 2 : 4 + GUTTER] == height[0]).all()
        assert (tile[-4:] == height).all()

    @staticmethod
    def _texture(seed: int, low: int, high: int) -> np.ndarray:
        """Smooth noise from ``low`` to ``high``, like cloud."""
        noise = np.random.default_rng(seed).random((256, 256))
        smooth = ndimage.gaussian_filter(noise, 8)
        smooth = (smooth - smooth.min()) / np.ptp(smooth)
        return (low + smooth * (high - low)).astype(np.uint8)

    @pytest.mark.parametrize(
        ("top", "bottom"),
        [
            ((255, 255), (0, 0)),
            ((0, 0), (255, 255)),
            ((215, 255), (0, 40)),
            ((0, 40), (215, 255)),
            # Smaller steps are the ones that the encoder's filter smooths.
            ((60, 200), (60, 200)),
            ((100, 160), (120, 200)),
        ],
    )
    def test_lossy_webp_keeps_the_halves_apart(self, top, bottom):
        opacity, height = self._texture(1, *top), self._texture(2, *bottom)
        size = len(opacity)

        tile = _coded(cloud_tiles.stack(opacity, height))

        # The rows beside the gutter have the error of their half coded alone.
        for half, coded, rows in (
            (opacity, tile[:size], slice(-8, None)),
            (height, tile[size + GUTTER :], slice(0, 8)),
        ):
            error = np.abs(coded[rows] - half[rows]).max()
            alone = np.abs(_coded(half)[rows] - half[rows]).max()
            assert error <= alone + 2


class TestShrinkHeight:
    """Height over blocks, weighted by the opacity."""

    def test_a_clear_pixel_adds_nothing(self):
        height = np.array([[240, 20], [20, 20]], dtype=np.uint8)
        opacity = np.array([[255, 0], [0, 0]], dtype=np.uint8)

        assert cloud_tiles.shrink_height(height, opacity, 2).tolist() == [[240]]

    def test_thick_cloud_counts_more_than_thin(self):
        height = np.array([[100, 200], [100, 200]], dtype=np.uint8)
        opacity = np.array([[51, 204], [51, 204]], dtype=np.uint8)

        assert cloud_tiles.shrink_height(height, opacity, 2).tolist() == [[180]]

    def test_a_clear_block_takes_the_plain_mean(self):
        height = np.array([[40, 80, 7, 7], [40, 80, 7, 7]], dtype=np.uint8)
        opacity = np.array([[0, 0, 9, 9], [0, 0, 9, 9]], dtype=np.uint8)

        assert cloud_tiles.shrink_height(height, opacity, 2).tolist() == [[60, 7]]

    def test_bands_join(self, monkeypatch):
        monkeypatch.setattr(cloud_tiles, "_BAND", 3)
        rng = np.random.default_rng(3)
        height, opacity = rng.integers(0, 256, (2, 28, 8), dtype=np.uint8)

        banded = cloud_tiles.shrink_height(height, opacity, 4)
        monkeypatch.setattr(cloud_tiles, "_BAND", 100)

        assert (banded == cloud_tiles.shrink_height(height, opacity, 4)).all()


class TestTiers:
    """The tiers of one snapshot."""

    def test_every_tier_has_the_layout_of_a_tile(self, tmp_path):
        opacity = np.zeros((2048, 4096), dtype=np.uint8)
        opacity[:, 2048:] = 255
        mask = tmp_path / "00.png"
        Image.merge(
            "LA", (Image.new("L", (4096, 2048), 255), Image.fromarray(opacity))
        ).save(mask)
        height = tmp_path / "height.png"
        Image.new("L", (2048, 1024), 150).save(height)

        names = cloud_tiles.write_tiers(mask, height, tmp_path, "_x")

        assert names == ["low", "medium"]
        for name, width in (("low", 2048), ("medium", 4096)):
            with Image.open(tmp_path / f"{name}_x.webp") as tier:
                grey = np.asarray(tier.convert("L")).astype(int)
            rows = width // 2
            assert grey.shape == (2 * rows + GUTTER, width)
            assert abs(grey[rows // 2, width // 4]) <= 2
            assert abs(grey[rows // 2, -width // 4] - 255) <= 2
            assert (abs(grey[-rows:] - 150) <= 2).all()


class TestEnlarged:
    """The height map at the size of the opacity."""

    def test_wraps_across_the_date_line(self):
        grey = np.zeros((2, 4), dtype=np.uint8)
        grey[:, -1] = 200

        wide = cloud_tiles._enlarged(Image.fromarray(grey), (8, 4), wrap=True)

        assert wide.shape == (4, 8)
        # A quarter of the way from the first column to the last, past the edge.
        assert wide[0, 0] == 50
        assert wide[0, -1] == 150


class TestBuild:
    """One snapshot's pyramid, on tiles of 16 pixels."""

    def _build(self, tmp_path, monkeypatch, stacked: bool = True):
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
        # Heights at half size: 60 in the north half of the map, 180 in the south.
        height = np.full((64, 128), 60, dtype=np.uint8)
        height[32:] = 180
        heights = {"map": tmp_path / "height.png"}
        Image.fromarray(height).save(heights["map"])
        for cap, value in zip(tiles.CAP_FOLDERS, (90, 120), strict=True):
            heights[cap] = tmp_path / f"height-{cap}.png"
            Image.new("L", (64, 64), value).save(heights[cap])
        out_dir = tmp_path / "2026121203"
        built = cloud_tiles.build(mask, caps, out_dir, heights if stacked else None)
        return out_dir, built

    @staticmethod
    def _value(path, half: int = 0, rows: int = 32 + GUTTER) -> int:
        """Mean of the opacity half of a tile, or of the height half with 1."""
        with Image.open(path) as tile:
            assert tile.size == (16, rows)
            grey = np.asarray(tile.convert("L"))
        return int(grey[half * (16 + GUTTER) :][:16].mean().round())

    @pytest.mark.parametrize("stacked", [True, False])
    def test_tiles_hold_the_opacity_at_every_level(
        self, tmp_path, monkeypatch, stacked
    ):
        out_dir, _ = self._build(tmp_path, monkeypatch, stacked)
        rows = 32 + GUTTER if stacked else 16

        def value(path: str) -> int:
            return self._value(out_dir / path, rows=rows)

        for level, east in ((0, 1), (3, 15)):
            assert value(f"{level}/0/0.webp") <= 2
            assert value(f"{level}/{east}/0.webp") >= 253
        for level in (1, 4):
            corner = f"{level}/{level // 4}/{level // 4}.webp"
            assert abs(value(f"north/{corner}") - 40) <= 2
            assert abs(value(f"south/{corner}") - 200) <= 2

    def test_tiles_hold_the_height_below_the_opacity(self, tmp_path, monkeypatch):
        out_dir, _ = self._build(tmp_path, monkeypatch)

        assert abs(self._value(out_dir / "3/0/0.webp", 1) - 60) <= 2
        assert abs(self._value(out_dir / "3/15/7.webp", 1) - 180) <= 2
        assert abs(self._value(out_dir / "north/4/1/1.webp", 1) - 90) <= 2
        assert abs(self._value(out_dir / "south/1/0/0.webp", 1) - 120) <= 2

    @pytest.mark.parametrize("stacked", [True, False])
    def test_the_finest_cap_level_has_the_tiles_of_its_patch(
        self, tmp_path, monkeypatch, stacked
    ):
        out_dir, (count, size) = self._build(tmp_path, monkeypatch, stacked)

        written = sorted(p for p in out_dir.rglob("*") if p.is_file())
        assert (count, size) == (len(written), sum(p.stat().st_size for p in written))
        first, last = cloud_tiles.patches({}, cloud_tiles.VERSION)[0]["x"]
        columns = sorted(int(p.name) for p in (out_dir / "north/4").iterdir())
        assert columns == list(range(first, last + 1))
        # 170 of the map, 21 and 36 of each cap.
        assert count == 170 + 2 * (21 + 36)


class TestProcess:
    """Keeping the pyramids of all snapshots up to date, in both sets."""

    FRAMES = ("2026121200", "2026121203", "2026121206")

    @pytest.fixture
    def built(self, tmp_path, monkeypatch) -> list[tuple[str, str]]:
        """Stored snapshots, and the list that their builds go to, as (set,
        frame)."""
        for name, folder in (
            ("EARTH_CLOUDS_DIR", "masks"),
            ("EARTH_CLOUD_CAPS_DIR", "caps"),
            ("PROCESSED_DIR", "textures"),
            ("TILES_PROCESSED_DIR", "tiles"),
            ("TILES_METADATA_DIR", "tiles-metadata"),
        ):
            monkeypatch.setattr(config, name, tmp_path / folder)
        monkeypatch.setattr(earth_cloud_height, "HEIGHT_DIR", tmp_path / "heights")
        for frame in self.FRAMES:
            for path in self._sources(frame):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(frame)
        self._bundle(self.FRAMES)
        done: list[tuple[str, str]] = []

        def build(
            mask: Path, caps: dict[str, Path], out_dir: Path, heights: dict | None
        ) -> tuple[int, int]:
            assert (heights is not None) == (out_dir.parent.name == STACK)
            out_dir.mkdir(parents=True, exist_ok=True)
            done.append((out_dir.parent.name, out_dir.name))
            return 1, 1

        monkeypatch.setattr(cloud_tiles, "build", build)
        return done

    @staticmethod
    def _bundle(frames, stack_frames=None) -> None:
        """The tier bundle's metadata, with a stacked set of ``stack_frames``
        (``frames`` by default); ``()`` for none, as main's ingest wrote it."""
        bundle = config.PROCESSED_DIR / OLD / "metadata.json"
        bundle.parent.mkdir(parents=True, exist_ok=True)
        meta: dict = {"frames": list(frames), "type": "clouds_overlay"}
        stack_frames = frames if stack_frames is None else stack_frames
        if stack_frames:
            meta["stack"] = {"id": STACK, "frames": list(stack_frames)}
        bundle.write_text(json.dumps(meta))

    @staticmethod
    def _sources(frame: str) -> list[Path]:
        day = config.EARTH_CLOUDS_DIR / frame[:4] / frame[4:6] / frame[6:8]
        caps = [
            config.EARTH_CLOUD_CAPS_DIR / c / f"{frame}.png" for c in ("north", "south")
        ]
        heights = [
            earth_cloud_height.height_path(part, frame)
            for part in ("north", "south", "map")
        ]
        return [day / f"{frame[8:]}.png", *caps, *heights]

    @staticmethod
    def _run(object_id: str = STACK) -> dict:
        TextureProcessor.__new__(TextureProcessor)._process_cloud_tiles()
        folder = config.TILES_METADATA_DIR / object_id
        return json.loads((folder / "metadata.json").read_text())

    @classmethod
    def _frames(cls, built, object_id: str) -> list[str]:
        return [frame for name, frame in built if name == object_id]

    def test_builds_each_set_into_its_own_folder(self, built):
        stacked, older = self._run(), self._run(OLD)

        assert stacked["version"] == cloud_tiles.STACK_VERSION
        assert older["version"] == cloud_tiles.VERSION != cloud_tiles.STACK_VERSION
        assert {p["version"] for p in stacked["patches"]} == {stacked["version"]}
        assert {p["version"] for p in older["patches"]} == {older["version"]}
        assert "height_km" not in stacked
        for object_id in (OLD, STACK):
            folder = config.TILES_PROCESSED_DIR / object_id
            assert sorted(p.name for p in folder.iterdir()) == list(self.FRAMES)

    def test_builds_only_what_is_new_or_changed(self, built):
        metadata = self._run()
        assert metadata["since"] == self.FRAMES[0]
        assert self._frames(built, STACK) == list(reversed(self.FRAMES))
        assert self._frames(built, OLD) == list(reversed(self.FRAMES))

        self._sources(self.FRAMES[1])[0].write_text("another mask")
        self._sources(self.FRAMES[2])[-1].write_text("another height")
        built.clear()
        self._run()
        assert self._frames(built, STACK) == [self.FRAMES[2], self.FRAMES[1]]
        # The older set has no height.
        assert self._frames(built, OLD) == [self.FRAMES[1]]

    def test_keeps_the_older_pyramids_of_main(self, built):
        """Pyramids with the version and digests of main's ingest are not
        built again."""
        main_version = tiles.signature_version(
            {"recipe": 1, "mask": earth_cloud_mask.RECIPE}
        )
        for frame in self.FRAMES:
            (config.TILES_PROCESSED_DIR / OLD / frame).mkdir(parents=True)
        digests = {f: _source_digest(self._sources(f)[0], None) for f in self.FRAMES}
        metadata = config.TILES_METADATA_DIR / OLD / "metadata.json"
        metadata.parent.mkdir(parents=True)
        metadata.write_text(json.dumps({"version": main_version, "digests": digests}))

        self._run()

        assert self._frames(built, OLD) == []
        assert self._frames(built, STACK) == list(reversed(self.FRAMES))
        assert self._run(OLD)["version"] == main_version

    def test_a_snapshot_without_caps_keeps_the_older_pyramids(self, built):
        self._run()
        self._sources(self.FRAMES[1])[1].unlink()

        assert self._run()["since"] == self.FRAMES[2]
        assert self._run(OLD)["since"] == self.FRAMES[2]

        folder = config.TILES_PROCESSED_DIR / STACK
        assert sorted(p.name for p in folder.iterdir()) == list(self.FRAMES)

    def test_the_stacked_set_has_the_frames_with_a_height(self, built):
        self._sources(self.FRAMES[1])[-1].unlink()
        self._bundle(self.FRAMES, [self.FRAMES[0], self.FRAMES[2]])

        assert self._run()["since"] == self.FRAMES[0]
        assert self._frames(built, STACK) == [self.FRAMES[2], self.FRAMES[0]]
        assert self._frames(built, OLD) == list(reversed(self.FRAMES))

    def test_a_stacked_frame_that_lost_its_height_stops_only_its_set(self, built):
        self._run()
        self._sources(self.FRAMES[0])[-1].unlink()
        self._sources(self.FRAMES[1])[0].write_text("another mask")
        built.clear()

        assert self._run()["since"] == self.FRAMES[1]
        assert self._run(OLD)["since"] == self.FRAMES[0]
        assert built == [(OLD, self.FRAMES[1]), (STACK, self.FRAMES[1])]

    def test_a_frame_whose_mask_is_gone_needs_no_height(self, built):
        """A slot whose mask was moved away can never get a height."""
        sources = self._sources(self.FRAMES[0])
        for path in (sources[0], sources[-1]):
            path.unlink()

        assert self._run()["since"] == self.FRAMES[1]

    def test_goes_on_after_a_stop(self, built, monkeypatch):
        build, stop_at = cloud_tiles.build, self.FRAMES[0]

        def stopped(
            mask: Path, caps: dict, out_dir: Path, heights: dict | None
        ) -> tuple[int, int]:
            if out_dir.name == stop_at:
                raise KeyboardInterrupt
            return build(mask, caps, out_dir, heights)

        monkeypatch.setattr(cloud_tiles, "build", stopped)
        with pytest.raises(KeyboardInterrupt):
            self._run()
        built.clear()
        monkeypatch.setattr(cloud_tiles, "build", build)

        self._run()
        # The stacked set had not started.
        assert built == [(OLD, stop_at), *((STACK, f) for f in reversed(self.FRAMES))]
