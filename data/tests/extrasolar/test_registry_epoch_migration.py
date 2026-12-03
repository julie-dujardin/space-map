"""The one-time move of the registry's positions from J2016.0 to J2017.5."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.registry import Registry, RegistryError
from space_map_data.extrasolar.sources.hipparcos import HIPPARCOS
from tests.extrasolar.test_systems_ingest import rows_for

SCRIPT = Path(__file__).parents[2] / "scripts" / "migrate_registry_epoch_2017_5.py"
spec = importlib.util.spec_from_file_location("migrate_registry_epoch", SCRIPT)
assert spec is not None and spec.loader is not None
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

# 1 arcsec/yr east at the equator: 1.5 arcsec in 1.5 years.
PMRA = 1000.0


def dr3_era_registry(root: Path) -> Registry:
    """A registry of two stars whose ingest has no epoch, as before DR4: one
    with a proper motion, one without."""
    with IngestRun.start(root, root / "backup") as run:
        rows = rows_for(
            run,
            HIPPARCOS,
            {
                "catalogue_id": ["1", "2"],
                "mint": [True, True],
                "match_ra": [10.0, 20.0],
                "match_dec": [0.0, 0.0],
                "match_pmra": [PMRA, None],
                "match_pmdec": [0.0, None],
                "match_mag": [5.0, 5.0],
                "match_error": [0.01, 0.01],
                "ra": [10.0, 20.0],
                "dec": [0.0, 0.0],
                "epoch": [2016.0, 2016.0],
                "class": ["star", "star"],
            },
        )
        run.add(HIPPARCOS, [rows])
        run.commit()
    manifest_path = root / "registry" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["ingests"]:
        del entry["epoch"]
    manifest_path.write_text(json.dumps(manifest))
    return Registry(root)


def positions(registry: Registry) -> dict[int, tuple[float, float]]:
    found = {}
    for region in registry.part_regions("positions"):
        table = registry.positions(region)
        for id_, ra, dec in zip(
            table["id"].to_pylist(), table["ra"].to_pylist(), table["dec"].to_pylist()
        ):
            found[id_] = (ra, dec)
    return found


class TestMigration:
    def test_reading_old_positions_fails(self, tmp_path):
        registry = dr3_era_registry(tmp_path)
        with pytest.raises(RegistryError, match="migrate_registry_epoch_2017_5"):
            positions(registry)

    def test_dry_run_counts_and_writes_nothing(self, tmp_path):
        registry = dr3_era_registry(tmp_path)
        counts = migration.migrate(tmp_path, dry_run=True, backup_root=None)
        assert dict(counts) == {
            "live": 2,
            "already_2017_5": 0,
            "converted": 1,
            "no_pm_kept": 1,
        }
        assert Registry(tmp_path).last_ingest == registry.last_ingest

    def test_moves_each_live_id_once(self, tmp_path):
        dr3_era_registry(tmp_path)
        migration.migrate(tmp_path, dry_run=False, backup_root=None)
        registry = Registry(tmp_path)
        (one,) = registry.lookup("hip", "2007", ["1"])
        (two,) = registry.lookup("hip", "2007", ["2"])
        found = positions(registry)
        years = sky.GAIA_EPOCH - 2016.0
        assert found[int(one)][0] == pytest.approx(10.0 + years * PMRA / 3.6e6)
        assert found[int(two)] == (20.0, 0.0)
        again = migration.migrate(tmp_path, dry_run=True, backup_root=None)
        assert again["already_2017_5"] == 2 and again["converted"] == 0
        assert migration.verify(tmp_path)["live_positions"] == 2
        assert np.isclose(found[int(one)][1], 0.0)
