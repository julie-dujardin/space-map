from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from space_map_data.launch_imagery import build, cut, sites, sources
from space_map_data.launch_imagery.build import SiteBuilder
from space_map_data.launch_imagery.cut import Cutter
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.served import _names as _names_of
from space_map_data.launch_imagery.served import frame
from space_map_data.launch_imagery.sites import ImagerySite, PhotoBlocks
from space_map_data.launch_imagery.sources import Sources, write_block

QUARTER = next(quarter for quarter in build.QUARTERS if quarter.endswith("Q2"))
# Three blocks of a row, in tiles of the first level of a photo.
ROW, COLUMNS = 5592, (9040, 9041, 9042)
WORK = Box.of_tiles(12, 2260, 1398, 2260, 1398).at(13)
WIDE = Box.of_tiles(11, 1130, 699, 1130, 699)
SITE = ImagerySite(
    "cape", "Cape", ((-80.6, 28.6),), sites._naip(2025, 14, 1.2, ("Q2",))
)


class _Pool:
    """Blocks cut in the process of the test, which has its patches."""

    def __init__(self, *_args, **_settings) -> None: ...

    def __enter__(self):
        return self

    def __exit__(self, *_error) -> None: ...

    map = staticmethod(map)


def _write_photo(files: Sources, column: int, seed: int) -> None:
    noise = np.random.default_rng(seed)
    box = Box.of_tiles(14, column, ROW, column, ROW)
    for kind, count in (("colour", 4), ("infrared", 2)):
        bands = noise.integers(60, 200, (count, *box.shape), np.uint8)
        write_block(files._block_path(kind, column, ROW), bands, box)


def _tiles(folder: Path) -> dict[Path, bytes]:
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*.webp")}


@pytest.fixture
def builder(tmp_path, monkeypatch) -> SiteBuilder:
    """A site of three blocks and one quarter, ready to be cut."""
    spans = {ROW: (COLUMNS[0], COLUMNS[-1])}
    monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path / "sources")
    monkeypatch.setattr(Sources, "wide", property(lambda _: WIDE))
    monkeypatch.setattr(Sources, "blocks", property(lambda _: PhotoBlocks(WORK, spans)))
    monkeypatch.setattr(build, "BUILD_DIR", tmp_path / "builds")
    monkeypatch.setattr(build, "KEPT_DIR", tmp_path / "kept")
    monkeypatch.setattr(build, "ProcessPoolExecutor", _Pool)
    for module in (build, cut):
        monkeypatch.setattr(module, "QUARTERS", (QUARTER,))
    monkeypatch.setattr("space_map_data.launch_imagery.served.QUARTERS", (QUARTER,))

    class Served:
        info = {"version": "v1"}  # noqa: RUF012 - a stand-in, never changed

    # The builder reads only the info of a Served.
    builder = SiteBuilder(SITE, Served())  # ty: ignore[invalid-argument-type]
    for column in COLUMNS:
        _write_photo(builder.sources, column, column)
    noise = np.random.default_rng(0)
    store = builder.store
    store.folder.mkdir(parents=True)
    store.keep("shift", np.array([1, 9], np.int32))
    store.keep("shore-shift", np.array([1, 9], np.int32))
    for name in ("joined", "matched"):
        colours = noise.uniform(60, 200, (*WORK.shape, 3)).astype(np.float16)
        store.keep(f"{name}-{QUARTER}", colours)
    store.keep("depth", np.ones(WORK.shape, np.float16))
    water = np.zeros(WIDE.shape, np.uint8)
    water[: WIDE.shape[0] // 2] = 255
    store.keep(f"water-{QUARTER}", water)
    store.keep("levels", np.full((*WORK.at(11).shape, 2), (70, 160), np.float16))
    return builder


def _cutter(builder: SiteBuilder, kept: str = "kept", recipe: int = 1) -> Cutter:
    folder = build.BUILD_DIR / kept
    folder.mkdir(parents=True, exist_ok=True)
    return Cutter(builder.sources, builder.store, builder.out, folder, recipe)


def _names(builder: SiteBuilder, recipe: int = 1) -> list[str]:
    """The folder of each block."""
    cutter = _cutter(builder, recipe=recipe)
    builder.store.keep(f"fine-water-{QUARTER}", np.zeros(WORK.shape, np.uint8))
    return [cutter((column, ROW))[1][0] for column in COLUMNS]


class TestReuse:
    def test_a_changed_photo_gives_the_tiles_of_a_build_from_nothing(
        self, builder, monkeypatch
    ):
        builder._cut_photo(1)
        _write_photo(builder.sources, COLUMNS[0], 77)
        # The photo moves one pixel east, so the next block shows it too.
        drawn = []
        draw = cut._drawn
        monkeypatch.setattr(
            cut, "_drawn", lambda *args: drawn.append(args) or draw(*args)
        )
        counts = builder._cut_photo(1)
        water = np.array(builder.store.get(f"fine-water-{QUARTER}"))
        reused = _tiles(builder.out)
        assert len(drawn) == 2

        monkeypatch.setattr(build, "KEPT_DIR", build.BUILD_DIR / "none")
        builder.out = builder.out.with_name("from-nothing")
        assert builder._cut_photo(1) == counts
        assert len(drawn) == 5
        assert _tiles(builder.out) == reused
        assert (builder.store.get(f"fine-water-{QUARTER}") == water).all()

    def test_keeps_the_tiles_of_the_last_build_alone(self, builder):
        builder._cut_photo(1)
        kept = build.KEPT_DIR / SITE.slug
        first = {folder.name for folder in kept.iterdir()}
        _write_photo(builder.sources, COLUMNS[2], 77)
        (kept / ".stopped.partial").mkdir()
        builder._cut_photo(1)
        last = {folder.name for folder in kept.iterdir()}
        assert len(first) == len(last) == len(COLUMNS)
        assert len(first & last) == 1

    def test_goes_on_after_a_stop_inside_a_block(self, builder):
        builder._cut_photo(1)
        kept = build.KEPT_DIR / SITE.slug
        whole = _tiles(kept)
        for folder in list(kept.iterdir()):
            folder.rename(kept / f".{folder.name}.partial")
        builder._cut_photo(1)
        assert _tiles(kept) == whole

    def test_a_stop_while_deleting_leaves_no_folder_that_looks_whole(
        self, builder, monkeypatch
    ):
        def stop(folder: Path) -> None:
            next(folder.rglob("*.webp")).unlink()
            raise KeyboardInterrupt

        builder._cut_photo(1)
        kept = build.KEPT_DIR / SITE.slug
        whole = _tiles(kept)
        name = min(whole).parts[0]
        with monkeypatch.context() as patch:
            patch.setattr(cut.shutil, "rmtree", stop)
            with pytest.raises(KeyboardInterrupt):
                cut.discard(kept / name)
        builder._cut_photo(1)
        assert _tiles(kept) == whole

    def test_a_block_that_stops_halfway_is_cut_again(self, builder, monkeypatch):
        def stop(*_args) -> int:
            raise OSError

        whole = _names(builder)
        with monkeypatch.context() as patch:
            patch.setattr(cut.np, "save", stop)
            with pytest.raises(OSError):
                _cutter(builder, "other")((COLUMNS[0], ROW))
        other = _cutter(builder, "other")
        assert not (other.kept / whole[0]).exists()
        other((COLUMNS[0], ROW))
        assert _tiles(other.kept / whole[0]) == _tiles(_cutter(builder).kept / whole[0])


class TestName:
    """The folder of a block is another one for each thing that it reads."""

    @pytest.fixture(autouse=True)
    def plain(self, monkeypatch) -> None:
        """What is drawn does not matter to a name."""
        tile = np.zeros((1024, 1024, 4), np.float32)
        monkeypatch.setattr(cut, "_drawn", lambda *_args: tile)

    @pytest.mark.parametrize("name", ["joined", "matched", "depth", "water", "levels"])
    def test_an_array_changes_only_the_blocks_that_read_it(self, builder, name):
        before = _names(builder)
        name = name if name in ("depth", "levels") else f"{name}-{QUARTER}"
        values = np.array(builder.store.get(name))
        # In the middle of the last block.
        box = {"water": WIDE, "level": WORK.at(11)}.get(name[:5], WORK)
        tile = Box.of_tiles(14, COLUMNS[2], ROW, COLUMNS[2], ROW).at(box.level)
        rows, columns = tile.within(box)
        middle = (rows.start + rows.stop) // 2, (columns.start + columns.stop) // 2
        values[middle] = values[middle] / 2
        builder.store.keep(name, values)
        after = _names(builder)
        assert [a == b for a, b in zip(before, after, strict=True)] == [
            True,
            True,
            False,
        ]

    @pytest.mark.parametrize("kind", ["colour", "infrared"])
    def test_a_file_of_the_photo_changes_it(self, builder, kind):
        before = _names(builder)
        path = builder.sources._block_path(kind, COLUMNS[2], ROW)
        path.write_bytes(
            builder.sources._block_path(kind, COLUMNS[0], ROW).read_bytes()
        )
        after = _names(builder)
        assert before[0] == after[0]
        assert before[2] != after[2]

    def test_the_move_of_the_photo_and_the_recipe_change_all(self, builder):
        names = _names(builder)
        names += _names(builder, recipe=2)
        builder.store.keep("shift", np.array([1, 8], np.int32))
        builder.store.keep("shore-shift", np.array([1, 8], np.int32))
        names += _names(builder)
        assert len(set(names)) == len(names)

    def test_another_version_of_a_library_changes_all(self, builder, monkeypatch):
        before = _names(builder)
        monkeypatch.setattr(cut, "_TOOLS", ("another",))
        assert not set(before) & set(_names(builder))

    def test_a_block_without_its_photo_does_not_read_it(self, builder):
        builder.store.keep("depth", np.zeros(WORK.shape, np.float16))
        before = _names(builder)
        for column in COLUMNS:
            _write_photo(builder.sources, column, 77)
        assert _names(builder) == before


class TestInfraredLevels:
    def test_a_changed_building_does_not_change_them(self, builder, tmp_path):
        builder.store.keep(f"water-{QUARTER}", np.zeros(WIDE.shape, np.uint8))
        before = builder._infrared_levels()
        builder.sources = replace(builder.sources, upright=tmp_path / "upright")
        path = builder.sources._block_path("infrared", COLUMNS[0], ROW)
        box = Box.of_tiles(14, COLUMNS[0], ROW, COLUMNS[0], ROW)
        dark = np.zeros((2, *box.shape), np.uint8)
        write_block(tmp_path / "upright" / "infrared" / path.name, dark, box)
        assert (builder._infrared_levels() == before).all()


class TestGaps:
    """A photo with an older one under it, as sharp, where it has no data."""

    @pytest.fixture
    def gappy(self, builder) -> SiteBuilder:
        assert SITE.photo
        photo = replace(SITE.photo, collection=sites.NGS, year=2026)
        site = replace(SITE, photo=photo, others=SITE.photo)
        for column in COLUMNS:
            _write_photo(Sources(site), column, 50 + column)
        builder.site, builder.sources = site, Sources(site)
        return builder

    def test_a_photo_that_ends_on_another_stays_sharp(self, gappy, monkeypatch):
        noise = np.random.default_rng(3)
        first, older = noise.uniform(40, 210, (2, *WORK.shape, 3)).astype(np.float32)
        everywhere = np.ones(WORK.shape, bool)
        seen = everywhere.copy()
        seen[:, 600:] = False
        pictures = {"": (first, seen), "older-": (older, everywhere)}
        coarse = WIDE.at(9).shape
        must = np.zeros(coarse, bool)
        must[tuple(np.s_[side // 16 : -side // 16] for side in coarse)] = True
        for name, value in (
            ("_ground", lambda *_: np.full((*WIDE.shape, 3), 120, np.float32)),
            ("_matched", lambda _, kind, _base: pictures[kind]),
        ):
            monkeypatch.setattr(SiteBuilder, name, value)
        monkeypatch.setattr(sites.Plan, "footprint", lambda *_: (must | True, must))
        monkeypatch.setattr(Sources, "sea", None)
        monkeypatch.setattr(Sources, "sentinel", lambda *_: None)
        monkeypatch.setattr(
            build.ground, "is_water", lambda *_: np.zeros(WIDE.shape, bool)
        )
        gappy.store.path("depth").unlink()
        gappy.store.path(f"joined-{QUARTER}").unlink()
        gappy.store.keep("seen", seen)
        gappy.store.keep("older-seen", everywhere)
        gappy._photo(QUARTER)
        gappy._seam()
        gappy._join(QUARTER)
        joined = np.asarray(gappy.store.get(f"joined-{QUARTER}"), np.float32)
        inner = joined[256:768, 256:768, 0].reshape(16, 32, 16, 32)
        assert inner.std((1, 3)).min() > 0.7 * first.std()
        # Away from the edge each is as it was.
        near = np.s_[300:700, 300:580]
        assert np.allclose(joined[near], first[near], atol=1)
        past = np.s_[300:700, 640:700]
        assert np.allclose(joined[past], older[past], atol=1)

    def test_one_pixel_without_data_is_no_gap(self, gappy, monkeypatch):
        for name in ("photo", "older-photo"):
            assert not gappy.store.path(name).exists()
        monkeypatch.setattr(build.photo, "offset", lambda *_: (0, 0))
        ground = np.full((*WIDE.shape, 3), 120, np.float32)
        monkeypatch.setattr(SiteBuilder, "_ground", lambda *_: ground)
        path = gappy.sources._block_path("colour", COLUMNS[1], ROW)
        tile = Box.of_tiles(14, COLUMNS[1], ROW, COLUMNS[1], ROW)
        bands = gappy.sources.block(COLUMNS[1], ROW).copy()
        bands[300, 300] = 0
        bands[600:660, 600:660] = 0
        write_block(path, bands.transpose(2, 0, 1), tile)
        gappy._overview()
        rows, columns = tile.at(WORK.level).within(WORK)
        seen = gappy.store.get("seen")[rows, columns]
        assert seen[140:160, 140:160].all()
        assert not seen[300:330, 300:330].any()

    def test_the_tiles_have_the_detail_of_the_older_photo_there(self, gappy):
        tile = Box.of_tiles(14, COLUMNS[1], ROW, COLUMNS[1], ROW)
        seen = np.ones(WORK.shape, bool)
        rows, columns = tile.at(WORK.level).within(WORK)
        middle = (columns.start + columns.stop) // 2
        seen[rows, middle:] = False
        gappy.store.keep("seen", seen)
        picture = _cutter(gappy)._picture(tile, tile)
        shore, half = gappy.sources.shore, tile.shape[1] // 2
        moved = Box(tile.level, tile.x0 - 1, tile.y0 - 9, tile.x1 - 1, tile.y1 - 9)
        for files, part in (
            (gappy.sources, np.s_[:, : half - 4]),
            (shore, np.s_[:, half + 4 :]),
        ):
            assert (picture.colours[part] == files.read_photo(moved)[0][part]).all()


def test_a_patch_beside_another_lacks_its_tiles(builder, monkeypatch):
    wide = Box.of_tiles(10, 565, 349, 566, 350).at(11)
    # The south-west tile is on the other.
    other = Box.of_tiles(10, 564, 350, 565, 351).at(11)
    for owner in (Sources, sites.Plan):
        monkeypatch.setattr(owner, "wide", property(lambda _: wide))
    monkeypatch.setattr(sites.Plan, "beside", property(lambda _: other))
    monkeypatch.setattr(
        builder, "_ground", lambda _: np.full((*wide.shape, 3), 90, np.float32)
    )
    builder.store.keep(f"water-{QUARTER}", np.zeros(wide.shape, np.uint8))
    builder.site = replace(SITE, photo=None, beside=SITE.places)
    builder.wide = wide
    builder.sources = Sources(builder.site)
    builder.served.info = {"version": "v1", "source": "", "organisation": ""}
    counts = builder._cut_wide(QUARTER)
    (patch,) = builder._patches(counts, counts, {})
    assert patch["rows"] == {"level": 10, "x": [[565, 566], [566, 566]]}
    assert (patch["x"], patch["y"]) == ([1130, 1133], [698, 701])
    names = {path.with_suffix("") for path in _tiles(frame(builder.out, QUARTER))}
    assert names == {path.with_suffix("") for path in _names_of([patch])}
    assert len(names) == 3 + 12
