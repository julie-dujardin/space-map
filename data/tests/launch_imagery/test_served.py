import json
from pathlib import Path

import numpy as np
import pytest

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.launch_imagery.cap import CapBox
from space_map_data.launch_imagery.grid import TILE, Box
from space_map_data.launch_imagery.served import Served, _tile, frame, save_tile
from space_map_data.launch_imagery.sites import ImagerySite, Plan


def _flat(value: int, alpha: int = 0) -> np.ndarray:
    return np.full((TILE, TILE, 4), (value, value, value, alpha), np.float32)


@pytest.fixture
def served(tmp_path: Path) -> Served:
    descriptor = tmp_path / "metadata.json"
    info = {"version": "map", "max_level": 9, "ocean": [13, 25, 38]}
    descriptor.write_text(json.dumps(info))
    for quarter in QUARTERS:
        for level in (7, 8, 9):
            save_tile(frame(tmp_path / "map", quarter), level, 0, 0, _flat(40))
    return Served(tmp_path / "map", descriptor)


def _built(folder: Path, slug: str, column: int, value: int, pyramid="map") -> Path:
    """A site of one tile at level 10, and the four under it."""
    for quarter in QUARTERS:
        root = frame(folder, quarter)
        save_tile(root, 10, column, 0, _flat(value, 255))
        for x in (2 * column, 2 * column + 1):
            for y in (0, 1):
                save_tile(root, 11, x, y, _flat(value, 255))
    patch = {
        "id": f"{slug}-10m",
        "max_level": 11,
        "version": str(value),
        "x": [2 * column, 2 * column + 1],
        "y": [0, 1],
    }
    (folder / "site.json").write_text(
        json.dumps({"pyramid": pyramid, "patches": [patch]})
    )
    return folder


def _install(served: Served, built: Path, slug: str) -> None:
    served.install(built, ImagerySite(slug, slug, ()))


def _on_cap(served: Served, folder: Path, slug: str) -> Path:
    """The site of ``_built``, on the north cap."""
    for quarter in QUARTERS:
        for level in (7, 8, 9):
            save_tile(frame(served.root, quarter, "north"), level, 0, 0, _flat(60))
    built = _built(folder, slug, 0, 200)
    for quarter in QUARTERS:
        tiles = [*frame(built, quarter).iterdir()]
        cap = frame(built, quarter, "north")
        cap.mkdir()
        for level in tiles:
            level.rename(cap / level.name)
    site = json.loads((built / "site.json").read_text())
    site["patches"][0]["cap"] = "north"
    (built / "site.json").write_text(json.dumps(site))
    return built


def _stop(*_args: object) -> None:
    raise KeyboardInterrupt


class TestInstall:
    def test_draws_the_site_in_the_map_and_keeps_the_maps_own(self, served, tmp_path):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        root = frame(served.root, QUARTERS[0])
        shown = _tile(root / "9/0/0.webp")
        assert abs(int(shown[100, 100, 0]) - 200) < 4
        assert shown[100, 100, 3] > 250
        assert abs(int(shown[100, 900, 0]) - 40) < 4
        own = served.read(QUARTERS[0], Box.of_tiles(9, 0, 0, 0, 0))
        assert abs(int(own[100, 100, 0]) - 40) < 4
        assert not (tmp_path / "a").exists()

    def test_two_sites_share_a_tile_of_the_map(self, served, tmp_path):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _install(served, _built(tmp_path / "b", "b", 1, 120), "b")
        shown = _tile(frame(served.root, QUARTERS[0]) / "9/0/0.webp")
        assert abs(int(shown[100, 100, 0]) - 200) < 4
        assert abs(int(shown[100, 900, 0]) - 120) < 4
        info = json.loads(served.descriptor.read_text())
        assert [patch["id"] for patch in info["patches"]] == ["a-10m", "b-10m"]

    def test_a_site_that_moved_leaves_nothing_behind(self, served, tmp_path):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _install(served, _built(tmp_path / "a", "a", 1, 200), "a")
        root = frame(served.root, QUARTERS[0])
        assert not (root / "10/0/0.webp").exists()
        assert (root / "10/1/0.webp").exists()
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 40) < 4

    def test_a_stop_once_it_is_listed_is_finished(self, served, tmp_path, monkeypatch):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _built(tmp_path / "a", "a", 1, 90)
        with monkeypatch.context() as patched:
            patched.setattr("space_map_data.launch_imagery.served._draw", _stop)
            with pytest.raises(KeyboardInterrupt):
                _install(served, tmp_path / "a", "a")
        served.keep([ImagerySite("a", "A", ())])
        for quarter in QUARTERS:
            root = frame(served.root, quarter)
            assert not (root / "10/0/0.webp").exists()
            shown = _tile(root / "9/0/0.webp")
            assert abs(int(shown[100, 100, 0]) - 40) < 4
            assert abs(int(shown[100, 900, 0]) - 90) < 4

    def test_goes_on_after_it_was_stopped(self, served, tmp_path, monkeypatch):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _built(tmp_path / "a", "a", 0, 90)
        with monkeypatch.context() as patched:
            patched.setattr("space_map_data.launch_imagery.served._draw", _stop)
            with pytest.raises(KeyboardInterrupt):
                _install(served, tmp_path / "a", "a")
        _install(served, tmp_path / "a", "a")
        for quarter in QUARTERS:
            root = frame(served.root, quarter)
            for name in ("11/0/0.webp", "11/1/1.webp", "9/0/0.webp"):
                assert abs(int(_tile(root / name)[100, 100, 0]) - 90) < 4

    def test_another_build_after_a_stop_leaves_nothing_behind(
        self, served, tmp_path, monkeypatch
    ):
        _built(tmp_path / "a", "a", 0, 200)
        with monkeypatch.context() as patched:
            patched.setattr("space_map_data.launch_imagery.served._draw", _stop)
            with pytest.raises(KeyboardInterrupt):
                _install(served, tmp_path / "a", "a")
        _install(served, _built(tmp_path / "other", "a", 1, 120), "a")
        root = frame(served.root, QUARTERS[0])
        assert not (root / "10/0/0.webp").exists()
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 40) < 4

    def test_a_stop_while_the_maps_own_is_copied_loses_nothing(
        self, served, tmp_path, monkeypatch
    ):
        def half(source: Path, target: Path) -> None:
            if ".map" in target.parts:
                target.write_bytes(source.read_bytes()[:50])
                raise KeyboardInterrupt
            target.write_bytes(source.read_bytes())

        _built(tmp_path / "a", "a", 0, 200)
        with monkeypatch.context() as patched:
            patched.setattr("shutil.copyfile", half)
            with pytest.raises(KeyboardInterrupt):
                _install(served, tmp_path / "a", "a")
        _install(served, tmp_path / "a", "a")
        own = served.read(QUARTERS[0], Box.of_tiles(9, 0, 0, 0, 0))
        assert abs(int(own[100, 100, 0]) - 40) < 4

    def test_a_photo_that_is_dropped_goes(self, served, tmp_path):
        built = _built(tmp_path / "a", "a", 0, 200)
        photo = {"id": "a", "min_level": 12, "max_level": 12, "x": [0, 0], "y": [0, 0]}
        site = json.loads((built / "site.json").read_text())
        site["patches"].append(photo)
        (built / "site.json").write_text(json.dumps(site))
        for quarter in QUARTERS:
            save_tile(frame(built, quarter), 12, 0, 0, _flat(220))
        _install(served, built, "a")
        shown = frame(served.root, QUARTERS[0]) / "12/0/0.webp"
        assert shown.exists()
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        assert not shown.exists()
        assert len(json.loads(served.descriptor.read_text())["patches"]) == 1

    def test_a_site_whose_tiles_were_half_copied_goes(
        self, served, tmp_path, monkeypatch
    ):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _built(tmp_path / "a", "a", 0, 90)
        with monkeypatch.context() as patched:
            patched.setattr("space_map_data.launch_imagery.served._copy", _stop)
            with pytest.raises(KeyboardInterrupt):
                _install(served, tmp_path / "a", "a")
        site = ImagerySite("a", "A", ())
        served.keep([site])
        assert served.version(site) is None
        root = frame(served.root, QUARTERS[0])
        assert not (root / "10/0/0.webp").exists()
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 40) < 4

    def test_a_site_that_is_not_listed_goes(self, served, tmp_path):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        _install(served, _built(tmp_path / "b", "b", 1, 120), "b")
        served.keep([ImagerySite("b", "B", ())])
        root = frame(served.root, QUARTERS[0])
        assert not (root / "10/0/0.webp").exists()
        shown = _tile(root / "9/0/0.webp")
        assert abs(int(shown[100, 100, 0]) - 40) < 4
        assert abs(int(shown[100, 900, 0]) - 120) < 4

    def test_refuses_a_site_on_the_tiles_of_another(self, served, tmp_path):
        _install(served, _built(tmp_path / "a", "a", 0, 200), "a")
        with pytest.raises(ValueError, match="neighbour"):
            _install(served, _built(tmp_path / "b", "b", 0, 120), "b")
        shown = _tile(frame(served.root, QUARTERS[0]) / "10/0/0.webp")
        assert abs(int(shown[100, 100, 0]) - 200) < 4

    def test_refuses_a_site_made_from_another_pyramid(self, served, tmp_path):
        built = _built(tmp_path / "a", "a", 0, 200, pyramid="older")
        with pytest.raises(ValueError, match="build it again"):
            _install(served, built, "a")
        assert "patches" not in json.loads(served.descriptor.read_text())


class TestCap:
    def test_draws_the_site_on_its_cap_only(self, served, tmp_path):
        _install(served, _on_cap(served, tmp_path / "a", "a"), "a")
        root = frame(served.root, QUARTERS[0])
        assert (root / "north/10/0/0.webp").exists()
        assert not (root / "10").exists()
        shown = _tile(root / "north/9/0/0.webp")
        assert abs(int(shown[100, 100, 0]) - 200) < 4
        assert abs(int(shown[100, 900, 0]) - 60) < 4
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 40) < 4
        box = CapBox.of_tiles(9, 0, 0, 0, 0)
        assert abs(int(served.read(QUARTERS[0], box)[100, 100, 0]) - 60) < 4

    def test_has_no_tile_in_common_with_a_site_of_the_map(self, served, tmp_path):
        _install(served, _on_cap(served, tmp_path / "a", "a"), "a")
        _install(served, _built(tmp_path / "b", "b", 0, 120), "b")
        root = frame(served.root, QUARTERS[0])
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 120) < 4
        assert abs(int(_tile(root / "north/9/0/0.webp")[100, 100, 0]) - 200) < 4

    def test_gives_the_cap_its_own_tiles_back_when_it_goes(self, served, tmp_path):
        _install(served, _on_cap(served, tmp_path / "a", "a"), "a")
        served.keep([])
        root = frame(served.root, QUARTERS[0], "north")
        assert not (root / "10/0/0.webp").exists()
        assert abs(int(_tile(root / "9/0/0.webp")[100, 100, 0]) - 60) < 4


class TestSites:
    def test_a_site_has_land_near_a_pad(self, served, monkeypatch):
        near, far = (
            ImagerySite(name, name, (place,))
            for name, place in (("near", (-179.5, 57.0)), ("far", (-170.0, 0.0)))
        )
        monkeypatch.setattr(
            "space_map_data.launch_imagery.served.launch_sites", lambda: [near, far]
        )
        for site, pick in ((near, np.argmin), (far, np.argmax)):
            box = Plan(site).wide.at(9)
            away = Plan(site).near(box)
            row, column = np.unravel_index(pick(away), away.shape)
            x, left = divmod(box.x0 + int(column), TILE)
            y, top = divmod(box.y0 + int(row), TILE)
            tile = _flat(40, 255)
            tile[max(top - 30, 0) : top + 30, max(left - 30, 0) : left + 30, 3] = 0
            save_tile(frame(served.root, QUARTERS[0]), 9, x, y, tile)
        assert served.sites() == [near]


def test_map_levels_keep_the_alpha_of_the_earth_pyramid(tmp_path):
    ramp = _flat(100)
    ramp[..., 3] = np.linspace(0, 255, TILE)[None, :]
    save_tile(tmp_path, 9, 0, 0, ramp)

    alpha = _tile(tmp_path / "9" / "0" / "0.webp")[..., 3].astype(int)
    assert np.abs(alpha - np.rint(ramp[..., 3])).max() <= 2
