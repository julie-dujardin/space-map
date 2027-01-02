from dataclasses import replace

import numpy as np
import pytest

from space_map_data.launch_imagery import sites, sources
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.sites import ImagerySite
from space_map_data.launch_imagery.sources import Sources
from space_map_data.launch_imagery.structures import files as structures_files
from space_map_data.launch_imagery.structures.config import CAPE_CANAVERAL
from space_map_data.launch_imagery.structures.files import StructureFiles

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

    def test_a_photo_without_infrared_needs_only_its_colours(self, site):
        files = Sources(replace(site, photo=sites._gsi(2025, ("Q3",))))
        assert not files.complete
        for block in files.blocks.all:
            _touch(files._block_path("colour", *block))
        assert files.complete

    def test_a_site_without_a_photo_needs_only_the_satellite(self, site):
        assert Sources(replace(site, photo=None)).complete


class TestDownload:
    @pytest.mark.parametrize(("host", "fetched"), [(None, True), ("cape", False)])
    def test_the_satellite_of_a_host_is_fetched_once(
        self, site, monkeypatch, host, fetched
    ):
        asked = []
        monkeypatch.setattr(
            Sources,
            "_download_sentinel",
            lambda _self, _client, todo: asked.extend(todo),
        )
        guest = Sources(replace(site, photo=None, host=host))
        guest.download(None, force=True)  # ty: ignore[invalid-argument-type]
        assert bool(asked) == fetched

    def test_the_photo_is_looked_up_on_all_its_blocks_again(self, site, monkeypatch):
        files, looked = Sources(site), []

        def reader(_photo, _client, ground):
            looked.append(ground)
            return lambda _tile: (np.ones((4, 1, 1)), [])

        monkeypatch.setattr(sources.aerial, "reader", reader)
        monkeypatch.setattr(sources, "write_block", lambda *_: None)
        files._block_path("infrared", *files.blocks.all[0]).unlink()
        monkeypatch.setattr(Sources, "_download_sentinel", lambda *_: None)
        for force in (False, True):
            files.download(None, force=force)  # ty: ignore[invalid-argument-type]
        assert looked[0] == looked[1]

    def test_the_files_of_a_person_have_a_folder_of_their_own(self, site, monkeypatch):
        photo = sites._thuringia(2024, ("Q2",), ("a.tif",))
        files, looked = Sources(replace(site, photo=photo)), []

        def saved(photo, folder):
            looked.append(folder)
            return lambda _tile: (np.ones((4, 1, 1)), [])

        monkeypatch.setattr(sources.aerial, "saved", saved)
        monkeypatch.setattr(sources, "write_block", lambda *_: None)
        files.download(
            None,  # ty: ignore[invalid-argument-type] (nothing is fetched)
            force=False,
        )
        assert looked == [files._folder / "TH-DOP20-2024"]
        assert (
            files._folder / "TH-DOP20-2024-16"
            in files._block_path("colour", 0, 0).parents
        )

    def test_a_guest_has_its_own_photo_and_survey(self, site):
        guest = replace(
            site, slug="guest", host="cape", ground=(PLACE,), structures=CAPE_CANAVERAL
        )
        files = Sources(guest)
        assert not files._missing_sentinel()
        assert files._missing_blocks(files.blocks.all) == files.blocks.all
        assert files.structures.folder.name == "guest"

    def test_one_beside_another_has_its_own_satellite(self, site):
        beside = replace(site, beside=((-80.0, 28.6),))
        assert Sources(beside).complete


class TestStructures:
    @pytest.fixture
    def built(self, site, tmp_path, monkeypatch) -> ImagerySite:
        """The site with structures, whose own files are all there."""
        monkeypatch.setattr(structures_files, "HEIGHTS", tmp_path / "heights.tif")
        built = replace(site, structures=CAPE_CANAVERAL)
        files = Sources(built)
        for photo in files._other_photos:
            for block in files.surveyed:
                _touch(photo._block_path("colour", *block))
                _touch(photo._block_path("infrared", *block))
        return built

    def test_needs_its_own_files_and_every_flight(self, built, monkeypatch):
        files = Sources(built)
        assert not files.complete
        monkeypatch.setattr(StructureFiles, "complete", lambda self, blocks: True)
        monkeypatch.setattr(StructureFiles, "built", lambda self, blocks: blocks)
        assert files.complete
        files.flight(2013)._block_path("infrared", *files.surveyed[0]).unlink()
        assert not files.complete

    def test_a_block_of_two_areas_is_done_once(self, site):
        boxes = Box.of_tiles(14, 1, 5, 2, 5), Box.of_tiles(14, 2, 5, 3, 5)
        both = replace(CAPE_CANAVERAL, area=boxes)
        files = Sources(replace(site, structures=both))
        assert files.surveyed == [(1, 5), (2, 5), (3, 5)]

    def test_signs_every_flight_and_only_with_structures(self, site, built):
        plain, more = Sources(site).signature(), Sources(built).signature()
        extra = [entry[0] for entry in more if entry not in plain]
        assert [entry for entry in more if entry in plain] == plain
        assert {name.split("/")[0] for name in extra} == {
            f"naip-{year}-16" for year in (2013, 2017, 2022, 2023)
        }


class TestSentinel:
    def test_a_cloudy_quarter_has_the_ground_of_the_last_clear_one(self, site):
        cloudy = Sources(replace(site, cloudy=("Q3", "Q4")))
        for quarter in sources.QUARTERS:
            path = cloudy._sentinel_path(quarter, sources.COLOUR)
            path.parent.mkdir(parents=True, exist_ok=True)
            np.save(path, int(quarter[-1]))
        shown = {q[-2:]: int(cloudy.sentinel(q)) for q in sources.QUARTERS}
        assert shown == {"Q1": 1, "Q2": 2, "Q3": 2, "Q4": 2}


class TestSea:
    def test_mud_that_one_season_takes_for_land_is_sea(self, monkeypatch):
        files = Sources(ImagerySite("cape", "Cape", (PLACE,), None))
        height, width = 2048, 2048
        monkeypatch.setattr(
            Sources, "wide", property(lambda self: Box(11, 0, 0, width, height))
        )

        def sentinel(self, quarter, bands=sources.COLOUR):
            # Sea, then mud, then a field that one season floods, then land.
            wet = np.zeros((height, width, 1), bool)
            wet[:, :1200] = True
            wet[:, 1200:1300] = not quarter.endswith("Q1")
            wet[:, 1300:1400] = quarter.endswith("Q3")
            if bands == sources.INFRARED:
                return np.where(wet, 100, 2500).astype(np.int16)
            return np.repeat(np.where(wet, 300, 900), 3, -1).astype(np.int16)

        monkeypatch.setattr(Sources, "sentinel", sentinel)
        monkeypatch.setattr(sources, "has_high_sun", lambda quarter, box: True)
        assert files.sea[:, : 1300 // 4].all()
        assert not files.sea[:, 1300 // 4 :].any()


class TestReadInfrared:
    def test_of_a_photo_without_is_less_over_water(self, site):
        files = Sources(replace(site, photo=sites._gsi(2025, ("Q3",))))
        column, row = files.blocks.all[0]
        box = Box.of_tiles(sites.BLOCK_LEVEL, column, row, column, row).at(15)
        bands = np.full((4, *box.shape), 1, np.uint8)
        bands[:3] = np.array([90, 80, 60])[:, None, None]
        bands[:3, :, :100] = np.array([20, 60, 90])[:, None, None]
        bands[3, :50] = 0
        path = files._block_path("colour", column, row)
        path.parent.mkdir(parents=True)
        sources.write_block(path, bands, box)
        infrared, seen = files.read_infrared(box)
        assert infrared[:, :100].max() < infrared[:, 100:].min()
        assert not seen[:50].any() and seen[50:].all()
