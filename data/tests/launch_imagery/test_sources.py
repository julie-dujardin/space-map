from dataclasses import replace

import numpy as np
import pytest

from space_map_data.launch_imagery import sites, sources
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.sources import Sources

PLACE = (-80.6, 28.6)
PHOTO = sites._naip(2025, 16, 0.3, ("Q2",))


@pytest.fixture
def site(tmp_path, monkeypatch) -> ImagerySite:
    """A site of one place, with every file of it there but empty."""
    monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
    monkeypatch.setattr(
        Sources, "sea", property(lambda self: np.zeros(self.wide.at(9).shape, bool))
    )
    site = ImagerySite("cape", "Cape", (PLACE,), PHOTO)
    files = Sources(site)
    for quarter, bands in files._missing_sentinel():
        _touch(files._sentinel_path(quarter, bands))
    for block in files.blocks.all:
        _touch(files._block_path("colour", *block))
        _touch(files._block_path("infrared", *block))
    return site


def _touch(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


class TestComplete:
    def test_is_when_every_file_is_there(self, site):
        assert Sources(site).complete

    def test_is_not_without_the_infrared_of_a_block(self, site):
        files = Sources(site)
        files._block_path("infrared", *files.blocks.all[0]).unlink()
        assert not files.complete

    @pytest.mark.parametrize("change", [{"level": 15}, {"year": 2023}])
    def test_another_photo_does_not_reuse_the_files(self, site, change):
        assert site.photo
        other = replace(site, photo=replace(site.photo, **change))
        assert not Sources(other).complete

    def test_a_wider_site_does_not_reuse_the_satellite(self, site):
        other = replace(site, photo=None, places=(PLACE, (-81.6, 28.6)))
        assert not Sources(other).complete

    def test_a_site_without_a_photo_needs_only_the_satellite(self, site):
        assert Sources(replace(site, photo=None)).complete
