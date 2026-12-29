import json
import shutil
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from space_map_data.export.sidecar_io import write_atomic
from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.launch_imagery.cap import NorthCap
from space_map_data.launch_imagery.grid import TILE, Box
from space_map_data.launch_imagery.served import (
    Served,
    _copy,
    _draw,
    _tile,
    frame,
    save_tile,
)
from space_map_data.launch_imagery.sites import ImagerySite, Plan


def _flat(value: int, alpha: int = 0) -> np.ndarray:
    return np.full((TILE, TILE, 4), (value, value, value, alpha), np.float32)


@pytest.fixture
def served(tmp_path: Path) -> Served:
    descriptor = tmp_path / "metadata.json"
    info = {"version": "map", "max_level": 9, "ocean": [13, 25, 38]}
    descriptor.write_text(json.dumps(info))
    root = tmp_path / "v1/tiles/naif-399"
    for quarter in QUARTERS:
        for level in (7, 8, 9):
            save_tile(frame(root, quarter), level, 0, 0, _flat(40))
    return Served(root, descriptor)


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


def _standing(built: Path, **files: str) -> Path:
    """The site of ``_built``, with mesh tiles."""
    site = json.loads((built / "site.json").read_text())
    [patch] = site["patches"]
    patch["structures"] = {"version": "-".join(files.values())}
    (built / "site.json").write_text(json.dumps(site))
    (built / "structures/16").mkdir(parents=True)
    for name, text in files.items():
        (built / "structures/16" / f"{name}.glb").write_text(text)
    return built


def _meshes(served: Served) -> dict[str, str]:
    """Each mesh tile that is served, and what is in it."""
    return {
        str(path.relative_to(served.structures)): path.read_text()
        for path in served.structures.rglob("*.glb")
    }


def _listed(served: Served) -> str | None:
    """The version of the mesh tiles that the descriptor names."""
    patches = json.loads(served.descriptor.read_text())["patches"]
    return patches[0]["structures"]["version"] if patches else None


def _served_as(served: Served) -> tuple[dict[str, str], int]:
    """The mesh tiles of the site ``a``, and the value of its photo."""
    folder = served.structures / "a-10m"
    meshes = {path.stem: path.read_text() for path in folder.rglob("*.glb")}
    [value] = {
        10 * round(int(_tile(path)[100, 100, 0]) / 10)
        for quarter in QUARTERS
        for path in frame(served.root, quarter).glob("1[01]/*/*.webp")
    }
    return meshes, value


def _stop_at(patched: pytest.MonkeyPatch, last: int) -> list[str]:
    """Stop an install before its step ``last``, and list those it began. The
    copies of its tiles count as one until something else is done."""
    steps = []

    def counted(name: str, do: Callable) -> Callable:
        def step(*args, **options):
            if name != "_copy" or steps[-1:] != [name]:
                steps.append(name)
            if len(steps) > last:
                raise KeyboardInterrupt
            return do(*args, **options)

        return step

    module = "space_map_data.launch_imagery.served"
    patched.setattr(f"{module}.write_atomic", counted("write_atomic", write_atomic))
    patched.setattr(f"{module}._copy", counted("_copy", _copy))
    patched.setattr(f"{module}._draw", counted("_draw", _draw))
    patched.setattr("shutil.copytree", counted("copytree", shutil.copytree))
    patched.setattr("shutil.rmtree", counted("rmtree", shutil.rmtree))
    patched.setattr(Path, "rename", counted("rename", Path.rename))
    return steps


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


class TestStructures:
    def test_come_and_go_with_the_site(self, served, tmp_path):
        built = _standing(_built(tmp_path / "a", "a", 0, 200), one="old", two="old")
        _install(served, built, "a")
        assert _meshes(served) == {
            "a-10m/16/one.glb": "old",
            "a-10m/16/two.glb": "old",
        }
        built = _standing(_built(tmp_path / "a", "a", 0, 90), one="new")
        _install(served, built, "a")
        assert _meshes(served) == {"a-10m/16/one.glb": "new"}
        served.keep([ImagerySite("a", "A", ())])
        assert _meshes(served) == {"a-10m/16/one.glb": "new"}
        served.keep([])
        assert not [*served.structures.iterdir()]

    def test_go_when_the_site_has_none_anymore(self, served, tmp_path):
        built = _standing(_built(tmp_path / "a", "a", 0, 200), one="old")
        _install(served, built, "a")
        _install(served, _built(tmp_path / "a", "a", 0, 90), "a")
        assert not [*served.structures.iterdir()]

    def test_a_stop_at_any_step_leaves_no_mix(self, served, tmp_path, monkeypatch):
        # One season is enough, and the pictures are made once: they are slow.
        for module in (f"{__name__}", "space_map_data.launch_imagery.served"):
            monkeypatch.setattr(f"{module}.QUARTERS", QUARTERS[:1])
        site = ImagerySite("a", "A", ())
        before = _built(tmp_path / "before", "a", 0, 200)
        _install(served, _standing(before, one="old", two="old"), "a")
        shutil.copytree(tmp_path / "v1", tmp_path / "old")
        listing = served.descriptor.read_bytes()
        after = _built(tmp_path / "after", "a", 0, 90)
        _standing(after, one="new", three="new")
        ends = set()
        for step in range(100):
            shutil.rmtree(tmp_path / "v1")
            shutil.copytree(tmp_path / "old", tmp_path / "v1")
            served.descriptor.write_bytes(listing)
            built = tmp_path / "a"
            shutil.copytree(after, built, dirs_exist_ok=True)
            with monkeypatch.context() as patched:
                steps = _stop_at(patched, step)
                try:
                    _install(served, built, "a")
                except KeyboardInterrupt:
                    pass
                else:
                    break
            listed = _listed(served)
            ends.add(listed)
            if listed == "old-old":
                assert _served_as(served) == ({"one": "old", "two": "old"}, 200)
            elif listed == "new-new":
                assert _served_as(served) == ({"one": "new", "three": "new"}, 90)
            served.keep([site])
            left = [path.name for path in served.structures.iterdir()]
            assert left == (["a-10m"] if _listed(served) else [])
            if _listed(served) != "new-new":
                _install(served, built, "a")
            assert _served_as(served) == ({"one": "new", "three": "new"}, 90)
            assert [path.name for path in served.structures.iterdir()] == ["a-10m"]
        assert ends == {"old-old", None, "new-new"}
        assert {"copytree", "_copy", "rename", "_draw", "rmtree"} <= {*steps}

    def test_what_cannot_be_deleted_stops_nothing(self, served, tmp_path, monkeypatch):
        built = _standing(_built(tmp_path / "a", "a", 0, 200), one="old")
        _install(served, built, "a")
        (served.structures / "notes.txt").touch()
        (served.structures / ".gone.retired").mkdir()
        rmtree = shutil.rmtree

        def busy(path: Path) -> None:
            if served.structures in path.parents:
                raise OSError("busy")
            rmtree(path)

        with monkeypatch.context() as patched:
            patched.setattr("shutil.rmtree", busy)
            served.keep([ImagerySite("a", "A", ())])
            built = _standing(_built(tmp_path / "a", "a", 0, 90), one="new")
            _install(served, built, "a")
        assert _served_as(served) == ({"one": "new"}, 90)
        served.keep([ImagerySite("a", "A", ())])
        names = {path.name for path in served.structures.iterdir()}
        assert names == {"a-10m", "notes.txt"}

    def test_come_back_on_a_new_pyramid(self, served, tmp_path):
        site = ImagerySite("a", "A", ())
        built = _standing(_built(tmp_path / "a", "a", 0, 200), one="old", two="old")
        _install(served, built, "a")
        info = {"version": "newer", "max_level": 9, "ocean": [13, 25, 38]}
        served.descriptor.write_text(json.dumps(info))
        served.keep([site])
        built = _standing(_built(tmp_path / "a", "a", 0, 90, "newer"), one="new")
        _install(served, built, "a")
        assert _meshes(served) == {"a-10m/16/one.glb": "new"}
        served.descriptor.write_text(json.dumps(info))
        served.keep([])
        assert not [*served.structures.iterdir()]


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
        box = NorthCap.of_tiles(9, 0, 0, 0, 0)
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
            "space_map_data.launch_imagery.served.imagery_sites", lambda: [near, far]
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
