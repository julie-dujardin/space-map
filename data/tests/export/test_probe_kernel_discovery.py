"""Extrap kernels must reach the exporter even when absent from the index.

A re-download regenerates `_index.json` from disk only, dropping the
synthetic `<naif>-extrap.bsp` entry, so discovery falls back to disk presence.
"""

import json
from pathlib import Path

import pytest

from space_map_data.download.providers.spice.probes.downloader import (
    _existing_extrap_records,
)
from space_map_data.export.position.probes import kernels
from space_map_data.export.position.probes.kernels import (
    collect_generic_kernels,
    kernels_from_index,
)


def _write_index(mdir: Path, files: list[dict], targets: dict) -> None:
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "_index.json").write_text(json.dumps({"files": files, "targets": targets}))


def test_extrap_picked_up_when_missing_from_index(tmp_path: Path) -> None:
    mdir = tmp_path / "PIONEER10"
    _write_index(mdir, files=[{"name": "p10-a.bsp"}], targets={"-23": ["p10-a.bsp"]})
    (mdir / "p10-a.bsp").touch()
    (mdir / "-23-extrap.bsp").touch()  # on disk, NOT in the index

    names = [p.name for p in kernels_from_index(mdir)]
    assert names == ["-23-extrap.bsp", "p10-a.bsp"]  # extrap (predict) furnshed first


def test_extrap_not_double_counted_when_in_index(tmp_path: Path) -> None:
    mdir = tmp_path / "M2"
    _write_index(
        mdir,
        files=[{"name": "m2.bsp"}, {"name": "-2-extrap.bsp"}],
        targets={"-2": ["m2.bsp", "-2-extrap.bsp"]},
    )
    (mdir / "m2.bsp").touch()
    (mdir / "-2-extrap.bsp").touch()

    names = [p.name for p in kernels_from_index(mdir)]
    assert names.count("-2-extrap.bsp") == 1


def test_downloader_preserves_existing_extrap_records(tmp_path: Path) -> None:
    mdir = tmp_path / "HELIOS"
    _write_index(
        mdir,
        files=[
            {"name": "helios.bsp", "targets": [-301]},
            {"name": "-301-extrap.bsp", "targets": [-301], "propagation": {}},
        ],
        targets={"-301": ["helios.bsp", "-301-extrap.bsp"]},
    )
    (mdir / "-301-extrap.bsp").touch()

    records = _existing_extrap_records(mdir)
    assert [r["name"] for r in records] == ["-301-extrap.bsp"]


def test_downloader_drops_extrap_record_when_file_gone(tmp_path: Path) -> None:
    mdir = tmp_path / "HELIOS"
    _write_index(
        mdir,
        files=[{"name": "-301-extrap.bsp", "targets": [-301]}],
        targets={"-301": ["-301-extrap.bsp"]},
    )
    # File deleted (verdict flipped PROPAGATE → SKIP) but index lagging.
    assert _existing_extrap_records(mdir) == []


def test_landed_missions_excluded_from_generic_pool(tmp_path: Path) -> None:
    """Excluded from the generic pool: furnshed last, a recycled NAIF (MSL's
    -76 = old Mariner 10) would otherwise win last-loaded-wins and drag the
    earlier probe onto the lander's body."""
    (tmp_path / "spk").mkdir()
    (tmp_path / "spk" / "de440.bsp").touch()
    (tmp_path / "lsk").mkdir()
    (tmp_path / "lsk" / "naif.tls").touch()
    (tmp_path / "landed-missions" / "MSL").mkdir(parents=True)
    (tmp_path / "landed-missions" / "MSL" / "msl_atls_ops.bsp").touch()
    (tmp_path / "missions" / "M10").mkdir(parents=True)
    (tmp_path / "missions" / "M10" / "M10_archive_1.bsp").touch()

    lsk_pck, generic_spk = collect_generic_kernels(tmp_path)
    names = {p.name for p in generic_spk}
    assert names == {"de440.bsp"}
    assert [p.name for p in lsk_pck] == ["naif.tls"]


def test_a_synth_craft_lists_only_its_own_kernels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Horizons revision of one synth craft must not touch the others' caches."""
    synth = tmp_path / "missions" / "HORIZONS-SYNTH"
    _write_index(
        synth,
        files=[{"name": "-23.bsp"}, {"name": "-24.bsp"}, {"name": "-23-extrap.bsp"}],
        targets={"-23": ["-23.bsp"], "-24": ["-24.bsp"]},
    )
    for name in ("-23.bsp", "-24.bsp", "-23-extrap.bsp"):
        (synth / name).touch()
    monkeypatch.setattr(kernels, "MISSIONS_DIR", tmp_path / "missions")
    monkeypatch.setattr(kernels, "LANDED_MISSIONS_DIR", tmp_path / "landed")
    monkeypatch.setattr(kernels, "qid_deduped_synth_naifs", set)
    monkeypatch.setattr(kernels, "load_excluded_naif_ids", lambda _: set())

    listed = {naif: [p.name for p in ks] for _, ks, naif in kernels.enumerate_probes()}
    assert listed == {-24: ["-24.bsp"], -23: ["-23-extrap.bsp", "-23.bsp"]}
