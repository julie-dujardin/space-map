"""Tests for Earth's tier sources, assembled from its sparse colour pyramid."""

import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from space_map_data.ingest.providers.textures import earth_tiers, tiles
from space_map_data.ingest.providers.textures.image_io import open_image

_SIZE = 4
_OCEAN = [24, 53, 78]
_INFO = {"tile_size": _SIZE, "max_level": 2, "ocean": _OCEAN, "frames": 4}
# Level 1 is 4 × 2 tiles; these exist.
_TILES = {(0, 0), (3, 1)}


def _colour(frame: int, x: int, y: int) -> list[int]:
    return [40 * frame, 10 * x, 100 + y]


def _pyramid(root: Path, frames: int = 4) -> Path:
    """Frames whose level-1 tiles are flat colours with an alpha, and whose
    ``presence.bin`` at level 2 lists the tiles under them."""
    for frame in range(1, frames + 1):
        folder = root / f"{frame:02d}"
        covered = np.zeros((4, 8), bool)
        for x, y in _TILES:
            tile = np.zeros((_SIZE, _SIZE, 4), np.uint8)
            tile[..., :3] = _colour(frame, x, y)
            tile[..., 3] = 7
            path = folder / "1" / str(x) / f"{y}.webp"
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(tile).save(path, lossless=True)
            # One of the four level-2 tiles under it is enough.
            covered[2 * y + 1, 2 * x] = True
        (folder / tiles.PRESENCE_FILE).write_bytes(
            zlib.compress(np.packbits(covered).tobytes())
        )
    return root


@pytest.fixture
def sources(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(earth_tiers, "SOURCES_TEXTURES_DIR", tmp_path / "sources")
    return tmp_path / "sources" / "surfaces"


def test_each_quarter_becomes_the_file_the_manifest_reads(tmp_path, sources):
    earth_tiers.write_sources(_pyramid(tmp_path / "pyramid"), _INFO, level=1)

    files = sorted(sources.rglob("*.tif"))
    assert [f.relative_to(sources).as_posix() for f in files] == [
        f"earth-quarterly/{frame:02d}.tif" for frame in range(1, 5)
    ]
    for frame, path in enumerate(files, 1):
        image = np.asarray(open_image(path))
        assert image.shape == (2 * _SIZE, 4 * _SIZE, 3)
        for x in range(4):
            for y in range(2):
                colour = _colour(frame, x, y) if (x, y) in _TILES else _OCEAN
                cell = image[y * _SIZE : (y + 1) * _SIZE, x * _SIZE : (x + 1) * _SIZE]
                assert (cell == colour).all(), (frame, x, y)
    assert not list(sources.rglob(".*"))


def test_a_listed_tile_that_is_gone_stops_the_run(tmp_path, sources):
    pyramid = _pyramid(tmp_path / "pyramid")
    (pyramid / "02" / "1" / "3" / "1.webp").unlink()

    with pytest.raises(FileNotFoundError):
        earth_tiers.write_sources(pyramid, _INFO, level=1)


def test_a_pyramid_with_other_frames_is_refused(tmp_path, sources):
    pyramid = _pyramid(tmp_path / "pyramid", frames=2)

    with pytest.raises(ValueError, match="4 frames, the pyramid 2"):
        earth_tiers.write_sources(pyramid, {**_INFO, "frames": 2}, level=1)
