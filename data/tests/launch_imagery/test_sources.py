from dataclasses import replace

import pytest

from space_map_data.launch_imagery import sources
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import SITES

CAPE = SITES["cape-canaveral"]
WIDE = Box.of_tiles(11, 1126, 694, 1135, 703)


@pytest.fixture
def downloaded(tmp_path, monkeypatch) -> sources.Sources:
    monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
    files = sources.Sources(CAPE, WIDE)
    for kind in ("colour", "infrared"):
        path = files._block_path(kind, 1, 2)
        path.parent.mkdir(parents=True)
        path.touch()
    return files


class TestSources:
    def test_a_block_without_its_infrared_is_missing(self, downloaded):
        downloaded._block_path("colour", 3, 2).touch()
        assert downloaded.missing([(1, 2), (3, 2)]) == [(3, 2)]

    @pytest.mark.parametrize("change", [{"level": 15}, {"year": 2023}])
    def test_another_photo_does_not_reuse_the_files(self, downloaded, change):
        assert CAPE.photo
        site = replace(CAPE, photo=replace(CAPE.photo, **change))
        assert sources.Sources(site, WIDE).missing([(1, 2)]) == [(1, 2)]

    def test_another_box_does_not_reuse_the_satellite(self, downloaded):
        path = downloaded._sentinel_path("2026-Q1", sources.COLOUR)
        path.parent.mkdir()
        path.touch()
        assert len(downloaded.signature()) == 3
        moved = sources.Sources(CAPE, Box.of_tiles(11, 1126, 694, 1137, 703))
        assert len(moved.signature()) == 2
