"""Tests for the record of the image bakes and their driver (`bake_state`,
`scripts/bake_galaxy_images.py`, `scripts/galaxy_image_sheets.py`)."""

import argparse
import dataclasses
import importlib.util
import json
import logging
import os
import signal
import tarfile
from functools import partial
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from astropy.io import fits

from space_map_data.extrasolar.galaxies import bake_state, image_set, images, legacy
from tests.extrasolar.test_galaxy_image_set import _bricks
from tests.extrasolar.test_galaxy_images import DEC, RA, _wcs

SCRIPTS = Path(__file__).parents[2] / "scripts"


@pytest.fixture(autouse=True)
def _no_tables(monkeypatch):
    """A test starts as a process does, with no table loaded."""
    for tables in ("_sga", "_sga_rows", "_bricks"):
        monkeypatch.setattr(driver, tables, {})


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


driver = _script("bake_galaxy_images")
sheets = _script("galaxy_image_sheets")


def fake_bake(entry: dict, out: Path) -> dict:
    """A stand-in for `bake_one`: writes a card that holds its metadata. The
    galaxy `fails` fails after it wrote the card, `faint` is not detected,
    `waits` needs two bricks; `kills` kills its worker."""
    if entry["name"] == "kills":
        os.kill(os.getpid(), signal.SIGKILL)
    meta = {
        "token": entry["token"],
        "id": entry["id"],
        "distribution": "open",
        "geometry_source": "shape row",
        "rest_gr": 0.5,
        "position_angle": 0.0,
        "axis_ratio": 1.0,
        "inclination": 0.0,
        "texel_arcsec": 0.6,
        "map_size": None,
    }
    path = out / images.CARD_PATH.format(id=entry["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(meta)
    path.write_text(f"{images.META_SENTINEL}{len(body)}:{body}")
    head = {k: entry[k] for k in ("id", "name", "token")}
    if entry["name"] == "fails":
        return head | {
            "outcome": bake_state.FAILED,
            "error": "ValueError: no light",
            "trace": "Traceback",
        }
    if entry["name"] == "faint":
        return head | {"outcome": bake_state.NOT_DETECTED, "error": "no ring"}
    if entry["name"] == "waits":
        bricks = [["south", "b12"], ["north", "b11"]]
        return head | {
            "outcome": bake_state.NEEDS_BRICKS,
            "error": "bricks not on disk",
            "bricks": bricks,
        }
    if entry["name"] == "masked":
        return head | {"outcome": bake_state.MASKED, "error": "fill"}
    return head | {"seconds": 0.0, "bytes": {}, "flags": []}


def fake_hero(entry: dict, out: Path) -> dict:
    """A stand-in for `hero_one`: notes each call in `calls.txt` and writes
    the hero picture, but for `dim`, which fails."""
    with (out / "calls.txt").open("a") as calls:
        calls.write(f"{entry['name']}\n")
    assert entry["baked"]["name"] == entry["name"]
    if entry["name"] == "dim":
        return {"error": "ValueError: no sky"}
    path = out / images.HERO_PATH.format(id=entry["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("hero")
    return {}


def test_each_baked_galaxy_gets_its_hero_picture_once(tmp_path):
    out, state_dir = tmp_path / "out", tmp_path / "state"
    manifest = _entries(["a", "dim", "faint"])
    bake, heroes = partial(fake_bake, out=out), partial(fake_hero, out=out)
    driver.run(manifest, bake, out, state_dir, workers=1, hero_task=heroes)
    assert sorted(p.name for p in (out / "hero").iterdir()) == ["1.webp"]
    # A failed hero picture leaves the map; the next run tries it again.
    assert (out / images.CARD_PATH.format(id=2)).exists()
    driver.run(manifest, bake, out, state_dir, workers=1, hero_task=heroes)
    calls = (out / "calls.txt").read_text().split()
    assert sorted(calls) == ["a", "dim", "dim"]
    # `only` keeps the other galaxies' hero pictures for later.
    (out / images.CARD_PATH.format(id=4)).parent.mkdir(exist_ok=True)
    driver.run(manifest, bake, out, state_dir, workers=1, only={"a"}, hero_task=heroes)
    assert (out / "calls.txt").read_text().split().count("dim") == 2


def _touch_hero(galaxy, reach: float, root: Path) -> dict:
    """A stand-in for `hero.write`."""
    path = root / images.HERO_PATH.format(id=galaxy.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return {}


def _entries(names: list[str], token: str = "new") -> list[dict]:
    return [
        {"id": k + 1, "name": name, "pgc": 0, "token": token}
        for k, name in enumerate(names)
    ]


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_image_tree_keeps_only_the_baked_galaxies_of_the_token(tmp_path):
    out, state_dir = tmp_path / "out", tmp_path / "state"
    old = _entries(["a", "b", "c"], "old") + [
        {"id": 99, "name": "gone", "pgc": 0, "token": "old"}
    ]
    for entry in old:
        fake_bake(entry, out)
    state = bake_state.BakeState(state_dir, writer=True)
    for entry in old:
        state.add({k: entry[k] for k in ("id", "name", "token")} | {"flags": []})
    # M 81 (PGC 28630) has a seam in the defect list.
    manifest = _entries(["a", "fails", "c", "faint", "waits", "masked"])
    manifest[0]["pgc"] = 28630
    task = partial(fake_bake, out=out)

    driver.run(manifest, task, out, state_dir, workers=2)
    assert images.summaries(out)["token"].tolist() == ["new"]
    assert sorted(p.name for p in (out / "card").iterdir()) == ["1.webp", "3.webp"]
    baked, unbaked = bake_state.BakeState(state_dir).latest("new")
    assert sorted(baked) == [1, 3]
    assert {i: r["outcome"] for i, r in unbaked.items()} == {
        2: bake_state.FAILED,
        4: bake_state.NOT_DETECTED,
        5: bake_state.NEEDS_BRICKS,
        6: bake_state.MASKED,
    }
    assert baked[1]["known_defects"] == ["seam"]
    assert baked[3]["known_defects"] == []
    needed = (state_dir / bake_state.NEEDED_BRICKS).read_text()
    assert needed == "north b11\nsouth b12\n"

    # A second run bakes again the failed galaxy and the one that waits for
    # bricks, not the galaxies at level 1 (too faint, or masked).
    lines = len(_lines(state_dir / bake_state.BAKED))
    driver.run(manifest, task, out, state_dir, workers=2)
    assert len(_lines(state_dir / bake_state.BAKED)) == lines
    again = [r["name"] for r in _lines(state_dir / bake_state.UNBAKED)[4:]]
    assert sorted(again) == ["fails", "waits"]


def test_a_map_that_is_mostly_fill_writes_no_card(tmp_path, monkeypatch):
    share = images.FILL_SHARE
    entry = {"id": 7, "pgc": 7, "name": "dense", "token": "t", "sga2020": None}
    args = argparse.Namespace(
        sga=None,
        legacy=None,
        mosaics=tmp_path / "m",
        out=tmp_path / "out",
        keep_mosaics=False,
        structure=tmp_path,
    )
    galaxy = argparse.Namespace(
        name="dense", id=7, z=0.01, r26_arcsec=10.0, neighbours=[]
    )
    baked = argparse.Namespace(meta={"outer_masked_share": share + 0.01})
    written = []
    monkeypatch.setattr(driver, "_load_sga", lambda _: None)
    monkeypatch.setattr(driver, "_structure", lambda *_: (None, None))
    monkeypatch.setattr(driver, "_galaxy", lambda *_: (galaxy, [], None, None))
    monkeypatch.setattr(images, "bake", lambda *_: baked)
    monkeypatch.setattr(images, "write_images", lambda *a: written.append(a))

    record = driver.bake_one(entry, args, "open")
    assert record["outcome"] == bake_state.MASKED
    assert written == []

    # At the share itself the map is kept.
    baked.meta["outer_masked_share"] = share
    monkeypatch.setattr(images, "write_images", lambda *a: {})
    monkeypatch.setattr(driver.hero, "write", _touch_hero)
    baked.meta["half_arcsec"] = [1.0]
    baked.meta |= {
        k: 0
        for k in ("size", "texel_arcsec", "frame", "v_mag", "rest_gr", "masked_share")
    }
    assert "outcome" not in driver.bake_one(entry, args, "open")

    # A galaxy on the defect list keeps its card past the share.
    baked.meta["outer_masked_share"] = share + 0.01
    monkeypatch.setattr(images, "defects", lambda: {7: ()})
    assert "outcome" not in driver.bake_one(entry, args, "open")


def test_a_manifest_of_two_tokens_is_refused(tmp_path):
    manifest = _entries(["a"]) + _entries(["b"], "other")
    with pytest.raises(ValueError, match="one token"):
        driver.run(manifest, fake_bake, tmp_path / "out", tmp_path / "state", 1)


def test_a_killed_worker_fails_only_its_galaxy(tmp_path):
    out, state_dir = tmp_path / "out", tmp_path / "state"
    manifest = _entries(["a", "b", "kills", "d", "e", "f"])
    driver.run(manifest, partial(fake_bake, out=out), out, state_dir, workers=2)
    baked = _lines(state_dir / bake_state.BAKED)
    assert sorted(r["name"] for r in baked) == ["a", "b", "d", "e", "f"]
    (killed,) = _lines(state_dir / bake_state.UNBAKED)
    assert (killed["name"], killed["outcome"], killed["error"]) == (
        "kills",
        bake_state.FAILED,
        driver.KILLED,
    )
    assert not (out / images.CARD_PATH.format(id=3)).exists()


def test_a_later_unbaked_attempt_outranks_a_bake(tmp_path):
    # Galaxy 1 baked, lost its card, then waits for bricks, then is masked.
    out, state_dir = tmp_path / "out", tmp_path / "state"
    task = partial(fake_bake, out=out)
    driver.run(_entries(["a"]), task, out, state_dir, workers=1)
    (out / images.CARD_PATH.format(id=1)).unlink()
    driver.run(_entries(["waits"]), task, out, state_dir, workers=1)
    baked, unbaked = bake_state.BakeState(state_dir).latest("new")
    assert baked == {} and unbaked[1]["outcome"] == bake_state.NEEDS_BRICKS
    needed = (state_dir / bake_state.NEEDED_BRICKS).read_text()
    assert needed == "north b11\nsouth b12\n"
    assert sheets.picks(bake_state.BakeState(state_dir), "sample", 5, 0)[0] == []

    driver.run(_entries(["masked"]), task, out, state_dir, workers=1)
    driver.run(_entries(["masked"]), task, out, state_dir, workers=1)
    assert [r["outcome"] for r in _lines(state_dir / bake_state.UNBAKED)] == [
        bake_state.NEEDS_BRICKS,
        bake_state.MASKED,
    ]


class _Pool:
    """A stand-in for ProcessPoolExecutor that runs a task at submit. The
    pools made follow `plans`: `idle` breaks at its first submit, as when an
    idle worker died; `dies` breaks under its first task."""

    plans: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs) -> None:
        self.plan = _Pool.plans.pop(0) if _Pool.plans else "ok"

    def submit(self, task, entry):
        if self.plan == "idle":
            raise driver.BrokenProcessPool("a worker died")
        future = driver.Future()
        if self.plan == "dies":
            self.plan = "idle"
            future.set_exception(driver.BrokenProcessPool("a worker died"))
        else:
            future.set_result(task(entry))
        return future

    def shutdown(self, cancel_futures: bool = False) -> None:
        pass


@pytest.mark.parametrize("plans", [["idle"], ["dies", "idle"]])
def test_a_pool_that_breaks_while_idle_is_replaced(monkeypatch, plans):
    monkeypatch.setattr(driver, "ProcessPoolExecutor", _Pool)
    monkeypatch.setattr(_Pool, "plans", list(plans))
    entries = _entries(["a", "b", "c"])
    done = list(driver.results(lambda e: {"name": e["name"]}, entries, 2))
    assert sorted(r["name"] for _, r in done) == ["a", "b", "c"]


def test_a_worker_starts_with_the_tables_of_the_driver(tmp_path, monkeypatch):
    made = {}

    class Pool(_Pool):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()
            made.update(kwargs)

    monkeypatch.setattr(driver, "ProcessPoolExecutor", Pool)

    def task(entry: dict) -> dict:
        return {"name": entry["name"]}

    list(driver.results(task, _entries(["a"]), 1))
    assert made["initializer"] is None
    bricks = object()
    monkeypatch.setitem(driver._bricks, tmp_path, bricks)
    list(driver.results(task, _entries(["a"]), 1))
    assert made["initializer"].func is driver._seed
    # A new worker holds no tables until the seed, then loads none.
    monkeypatch.setattr(driver, "_bricks", {})
    monkeypatch.setattr(driver.image_set, "Bricks", None)
    made["initializer"]()
    assert driver._brick_tables(tmp_path) is bricks


def test_a_torn_last_line_is_cut_and_the_run_resumes(tmp_path, caplog):
    out, state_dir = tmp_path / "out", tmp_path / "state"
    manifest = _entries(["a", "b"])
    fake_bake(manifest[0], out)
    state_dir.mkdir()
    done = {"id": 1, "name": "a", "token": "new", "flags": [], "seq": 0}
    (state_dir / bake_state.BAKED).write_text(json.dumps(done) + "\n" + '{"id": 2, "na')
    with caplog.at_level(logging.WARNING):
        assert bake_state.BakeState(state_dir).latest("new")[0] == {1: done}
    assert "torn last line" in caplog.text
    driver.run(manifest, partial(fake_bake, out=out), out, state_dir, workers=1)
    assert [r["name"] for r in _lines(state_dir / bake_state.BAKED)] == ["a", "b"]


def test_the_latest_record_of_the_token_counts(tmp_path):
    state = bake_state.BakeState(tmp_path, writer=True)
    flag = {"kind": "seam", "value": 0.6, "detail": ""}
    failed = {"outcome": bake_state.FAILED, "error": "ValueError", "trace": ""}
    for record in (
        {"id": 1, "name": "a", "token": "old", "flags": [flag]},
        {"id": 1, "name": "a", "token": "new"} | failed,
        {"id": 1, "name": "a", "token": "new", "flags": []},
        {"id": 2, "name": "b", "token": "new", "flags": []},
        {"id": 2, "name": "b", "token": "new", "flags": [flag]},
        {"id": 3, "name": "c", "token": "new"} | failed,
        {"id": 4, "name": "d", "token": "new"} | failed,
        {"id": 4, "name": "d", "token": "new", "outcome": "not detected", "error": ""},
    ):
        state.add(record)
    baked, unbaked = state.latest("new")
    assert baked[1]["flags"] == [] and baked[2]["flags"] == [flag]
    assert {i: r["outcome"] for i, r in unbaked.items()} == {
        3: bake_state.FAILED,
        4: bake_state.NOT_DETECTED,
    }
    # The sheets show the flags of the last record only, and list the
    # galaxies with no map by outcome.
    picked, flags, unbaked = sheets.picks(state, "flagged", 0, 0)
    assert picked == [2] and flags[1] == [] and sorted(unbaked) == [3, 4]
    assert sheets.unbaked_list(unbaked).splitlines() == [
        "## failed: 1",
        "c 3 ValueError",
        "## not detected: 1",
        "d 4 ",
        "## needs bricks: 0",
        "## masked: 0",
    ]
    assert sheets.picks(state, "flagged", 0, 0, "old")[0] == [1]
    assert sheets.picks(state, "sample", 5, 0)[0] == [1, 2]
    assert len(_lines(tmp_path / bake_state.FLAGS)) == 2


def _on_disk(root: Path, brick: str, files=legacy.BRICK_FILES) -> None:
    for name in files:
        path = legacy.brick_file(root, brick, name)
        path.parent.mkdir(exist_ok=True)
        path.touch()


def test_a_field_with_no_brick_list_takes_the_brick_tables(tmp_path):
    _bricks(tmp_path)
    entry = {
        "name": "G",
        "ra": 0.7,
        "dec": 0.0,
        "field_arcsec": image_set.FIELD_SHARE * 100,
    }
    # b02 is covered and not on disk; b03 is covered by no region.
    with pytest.raises(driver.BricksAbsent) as absent:
        driver.field(tmp_path, entry)
    assert absent.value.bricks == [["south", "b02"]]
    # A brick of a partial fetch is not on disk until it has every file.
    _on_disk(tmp_path, "b02", legacy.BRICK_FILES[1:])
    with pytest.raises(driver.BricksAbsent, match="b02"):
        driver.field(tmp_path, entry)
    _on_disk(tmp_path, "b02")
    found = driver.field(tmp_path, entry)
    assert (found["region"], found["bricks"], found["missing"]) == (
        "south",
        [["south", "b02"]],
        ["b03"],
    )
    with pytest.raises(driver.BricksAbsent, match="b01"):
        driver.field(tmp_path, entry | {"bricks": [["south", "b01"]], "missing": []})


@pytest.mark.parametrize(
    ("sga", "outgrown", "outcome", "fields"),
    [
        # R26 50″: the field grows to 92″, all on b02.
        (None, [50.0], None, [36.8, 92.0]),
        # R26 300″: the field of 552″ reaches the bricks of the upper row.
        (None, [300.0], bake_state.NEEDS_BRICKS, [36.8, 552.0]),
        # A map that outgrows every field fails after FIELD_GROWTHS growths.
        (None, [50.0, 60.0, 70.0], bake_state.FAILED, [36.8, 92.0, 110.4]),
        # A field past MAX_FIELD_ARCSEC is not tried: the map fails.
        (None, [3000.0], bake_state.FAILED, [36.8]),
        # A DR11 field no larger than the last fails; an SGA-2020 mosaic
        # gives way to the bricks of the entry's own field.
        (None, [10.0], bake_state.FAILED, [36.8]),
        (True, [10.0], None, [36.8, 36.8]),
    ],
)
def test_an_outgrown_field_grows_or_waits_for_its_bricks(
    tmp_path, monkeypatch, sga, outgrown, outcome, fields
):
    _bricks(tmp_path)
    _on_disk(tmp_path, "b02")
    survey = images.Survey("s", "c", "l", "u", "open")
    galaxy = images.Galaxy(1, "G", 0.7, 0.0, 0.0, 0.1, False, {}, {}, survey)
    seen, credits = [], []

    def fake_galaxy(entry, root, mosaics, tier, given):
        seen.append(entry["field_arcsec"])
        credits.append(entry.get("credit"))
        # An SGA-2020 mosaic is a fixed image.
        fixed = entry.get("survey") == "sga-2020"
        return (
            dataclasses.replace(galaxy, field_grows=not fixed),
            np.zeros((0, 4)),
            {},
            driver.field(root, entry),
        )

    def fake_bake(galaxy, stars, token):
        if len(seen) <= len(outgrown):
            raise images.FieldOutgrown("G", outgrown[len(seen) - 1], "the map")
        meta = {"half_arcsec": [1.0, 1.0], "id": 1} | dict.fromkeys(
            (
                "size",
                "texel_arcsec",
                "frame",
                "v_mag",
                "rest_gr",
                "masked_share",
            )
        )
        meta["outer_masked_share"] = 0.0
        return images.Baked(np.ones((2, 2)), np.zeros((2, 2)), meta)

    built = []
    monkeypatch.setattr(driver, "_load_sga", lambda path: None)
    monkeypatch.setattr(
        driver, "_structure", lambda *a: built.append(a) or (None, None)
    )
    monkeypatch.setattr(driver, "_galaxy", fake_galaxy)
    monkeypatch.setattr(driver.images, "bake", fake_bake)
    monkeypatch.setattr(driver.image_checks, "check", lambda *a: [])
    monkeypatch.setattr(driver.images, "write_images", lambda baked, out: {})
    monkeypatch.setattr(driver.hero, "write", _touch_hero)
    entry = {"id": 1, "name": "G", "token": "t", "ra": 0.7, "dec": 0.0}
    entry["field_arcsec"] = round(image_set.field_half(20.0), 2)
    if sga:
        entry |= image_set.SGA_SURVEY
    args = argparse.Namespace(
        sga=None,
        legacy=tmp_path,
        mosaics=tmp_path / "mosaics",
        out=tmp_path / "out",
        keep_mosaics=False,
        structure=tmp_path,
    )

    record = driver.bake_one(entry, args, "open")
    assert seen == fields
    # The rings and the dust are built once, however often the field grows.
    assert len(built) == 1
    assert record.get("outcome") == outcome
    if outcome is None:
        assert (record["field_growths"], record["field_arcsec"]) == (1, fields[-1])
        assert record["survey"] == "legacy-dr11"
        # The DR11 bricks bake under DR11's credit.
        assert credits[-1] == image_set.SURVEY["credit"]
    if outcome == bake_state.NEEDS_BRICKS:
        assert record["bricks"] == [["south", "b12"], ["south", "b13"]]


def test_an_images_entry_needs_its_ps1_sources(tmp_path):
    entry = {
        "name": "N",
        "ra": 10.0,
        "dec": 20.0,
        "z": 0.001,
        "images": {"g": "g.fits", "r": "r.fits"},
        "gaia_sources": ["gaia.csv"],
    }
    with pytest.raises(KeyError, match="ps1_sources"):
        driver._galaxy(entry, tmp_path, tmp_path, "open", (None, None))


def _fixed_entry(tmp_path: Path) -> dict:
    """A fixed image's entry: 8 × 8 pixels of 60″, so the image reaches 339″."""
    wcs = _wcs()
    wcs.wcs.crpix = [4.5, 4.5]
    wcs.wcs.cd = np.array([[-60 / 3600, 0], [0, 60 / 3600]])
    for band in ("g", "r"):
        fits.PrimaryHDU(np.zeros((8, 8), np.float32), wcs.to_header()).writeto(
            tmp_path / f"{band}.fits"
        )
    (tmp_path / "gaia.csv").write_text(
        "ra,dec,parallax,parallax_error,pmra,pmra_error,pmdec,pmdec_error,phot_g_mean_mag\n"
        f"{RA},{DEC},5.0,0.1,1.0,0.1,1.0,0.1,8.0\n"
    )
    return {
        "id": 1,
        "pgc": 0,
        "name": "N",
        "ra": RA,
        "dec": DEC,
        "z": 0.001,
        "shape": {
            "normal_u": 0,
            "normal_v": 0,
            "thickness": 0,
            "bulge": 0,
            "type": 0,
            "flags": 0,
        },
        "geometry_source": "shape row",
        "zero_points": {"g": 22.5, "r": 22.5},
        "source": "S",
        "credit": "C",
        "license": "L",
        "credit_url": "https://t.test/",
        "distribution": "open",
        "images": {b: str(tmp_path / f"{b}.fits") for b in ("g", "r")},
        "ps1_sources": None,
        "gaia_sources": [str(tmp_path / "gaia.csv")],
    }


@pytest.fixture
def no_sga(monkeypatch):
    columns = driver._SGA_COLUMNS
    monkeypatch.setattr(
        driver,
        "_sga",
        {c: np.array([], "U8" if c == "GALAXY" else float) for c in columns},
    )


class TestFixedImageEntries:
    """A fixed image's entry names its files, stars and neighbours."""

    @pytest.mark.usefixtures("no_sga")
    def test_an_sga_2020_mosaic_is_a_fixed_image(self, tmp_path, monkeypatch):
        monkeypatch.setattr(driver.legacy, "sources", lambda *a: np.zeros((0, 4)))
        entry = _fixed_entry(tmp_path) | {
            "survey": "sga-2020",
            "maskbits": str(tmp_path / "m.fits"),
            "tractor": str(tmp_path / "t.fits"),
            "region": "south",
        }
        galaxy, _, mosaic, _ = driver._galaxy(
            entry, tmp_path, tmp_path, "open", (None, None)
        )
        assert not galaxy.field_grows
        assert mosaic is not None and set(mosaic) == {"g", "r", "maskbits"}

    @pytest.mark.usefixtures("no_sga")
    def test_it_masks_its_neighbours_on_the_image(self, tmp_path):
        # 180″ off: on the image; 0.2° off: past its 339″.
        near = [RA, DEC + 0.05, 1.5, 0.5, 30.0]
        entry = _fixed_entry(tmp_path) | {
            "neighbours": [near, [RA, DEC + 0.2, 1.5, 0.5, 30.0]]
        }
        galaxy, stars, _, _ = driver._galaxy(
            entry, tmp_path, tmp_path, "open", (None, None)
        )
        assert galaxy.neighbours == (
            images.Ellipse(*near, share=images.ROW_NEIGHBOUR_SHARE),
        )
        assert len(stars) == 1
        # SGA-2020 gives none: a fixed image's neighbours come with its entry.
        entry.pop("neighbours")
        galaxy, _, _, _ = driver._galaxy(
            entry, tmp_path, tmp_path, "open", (None, None)
        )
        assert galaxy.neighbours == ()

    @pytest.mark.usefixtures("no_sga")
    def test_an_image_past_the_reach_of_its_neighbours_fails(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(driver.image_set, "NEIGHBOUR_REACH_ARCSEC", 300.0)
        entry = _fixed_entry(tmp_path) | {"neighbours": []}
        with pytest.raises(ValueError, match="reaches 339″"):
            driver._galaxy(entry, tmp_path, tmp_path, "open", (None, None))

    @pytest.mark.usefixtures("no_sga")
    def test_its_archive_members_are_copied_to_the_scratch(self, tmp_path):
        entry = _fixed_entry(tmp_path)
        with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tar:
            for band in ("g", "r"):
                tar.add(tmp_path / f"{band}.fits", f"m-{band}.fit")
        entry |= {
            "archive": str(tmp_path / "a.tar.gz"),
            "images": {"g": "m-g.fit", "r": "m-r.fit"},
        }
        mosaics = tmp_path / "mosaics"
        galaxy, _, mosaic, _ = driver._galaxy(
            entry, tmp_path, mosaics, "open", (None, None)
        )
        assert galaxy.images == {b: mosaics / "1" / f"{b}.fits" for b in ("g", "r")}
        assert (mosaics / "1" / "r.fits").read_bytes() == (
            tmp_path / "r.fits"
        ).read_bytes()
        assert sorted(p.name for p in (mosaics / "1").iterdir()) == [
            "g.fits",
            "r.fits",
        ]
        assert mosaic is None

    def test_its_files_are_under_the_structure_downloads(self, tmp_path):
        entry = {
            "frames": "sdss-x",
            "images": {"g": "t/g.fit", "r": str(tmp_path / "r.fit")},
            "gaia_sources": ["gaia-x/a.csv"],
            "ps1_sources": None,
            "maskbits": "sga/m.fits.fz",
            "tractor": "sga/t.fits",
        }
        rooted = driver._rooted(entry, Path("/s"))
        assert (rooted["maskbits"], rooted["tractor"]) == (
            "/s/sga/m.fits.fz",
            "/s/sga/t.fits",
        )
        assert rooted["frames"] == "/s/sdss-x"
        assert rooted["images"] == {"g": "/s/t/g.fit", "r": str(tmp_path / "r.fit")}
        assert rooted["gaia_sources"] == ["/s/gaia-x/a.csv"]
        assert rooted["ps1_sources"] is None
        assert driver._rooted({"survey": "legacy-dr11"}, Path("/s")) == {
            "survey": "legacy-dr11"
        }
        # An archive's members are named inside it.
        packed = {"archive": "t/a.tar.gz", "images": {"g": "g.fit"}}
        assert driver._rooted(packed, Path("/s")) == {
            "archive": "/s/t/a.tar.gz",
            "images": {"g": "g.fit"},
        }


def test_a_warped_card_maps_back_through_its_rings():
    rings = [[0.0, 30.0, 60.0], [20.0, 30.0, 60.0], [60.0, 45.0, 65.0]]
    meta = {"size": [64, 64], "texel_arcsec": 2.0, "rings": rings}
    xs, ys = np.array([10.0, -25.0, 40.0]), np.array([5.0, 30.0, -20.0])
    east, north, _, _ = images.ring_map(np.array(rings), xs, ys)
    x, y, texel_area = sheets._through_rings(meta, east, north)
    np.testing.assert_allclose(x, xs, atol=0.1)
    np.testing.assert_allclose(y, ys, atol=0.1)
    assert texel_area.shape == (64, 64)
