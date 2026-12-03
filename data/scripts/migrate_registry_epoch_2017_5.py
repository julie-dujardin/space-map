"""One-time migration of the extrasolar registry's positions to J2017.5.

The ingests before Gaia DR4 stored their positions at J2016.0, with no
`epoch` in their manifest entry. This appends one J2017.5 position per live
ID whose latest position is at J2016.0, moved by the ID's stored proper
motion, in a segment of its own with a manifest entry at epoch 2017.5. An ID
without a proper motion keeps its position. `Registry.positions` refuses a
registry that still has J2016.0 positions.

Run from data/, dry run first:

    uv run python scripts/migrate_registry_epoch_2017_5.py --root <root> --dry-run
    uv run python scripts/migrate_registry_epoch_2017_5.py --root <root> \\
        --backup-root <backup root>
"""

import argparse
import logging
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "data" / "src"))

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.registry import (
    LIVE,
    Registry,
    RegistryError,
    sort_by_cell,
)
from space_map_data.extrasolar.store import region_file
from space_map_data.utils.files import write_parquet

logger = logging.getLogger("migrate_registry_epoch")

OLD_EPOCH = 2016.0
NAME = "positions J2016.0 -> J2017.5"


def latest_live(registry: Registry, region: int) -> pa.Table:
    """The latest position record of each live ID of `region`."""
    records = registry.read_part("positions", region)
    if not records.num_rows:
        return records
    ids = records["id"].to_numpy()
    _, last = np.unique(ids[::-1], return_index=True)
    latest = records.take(np.sort(ids.size - 1 - last))
    live = registry.id_states([region]).has_status(latest["id"].to_numpy(), LIVE)
    return latest.filter(pa.array(live))


def convert(registry: Registry, region: int, counts: Counter) -> pa.Table | None:
    """The new records of `region`, and its counts added to `counts`."""
    latest = latest_live(registry, region)
    epochs = {
        entry["ingest"]: entry.get("epoch", OLD_EPOCH) for entry in registry.ingests
    }
    epoch = np.array(
        [epochs[i] for i in latest["ingest"].to_pylist()], np.float64
    ).reshape(-1)
    unknown = sorted(set(epoch.tolist()) - {OLD_EPOCH, sky.GAIA_EPOCH})
    if unknown:
        raise RegistryError(f"region {region}: positions at epochs {unknown}")
    old = epoch == OLD_EPOCH
    counts["live"] += latest.num_rows
    counts["already_2017_5"] += int((~old).sum())
    if not old.any():
        return None
    rows = latest.filter(pa.array(old))
    pmra = rows["pmra"].to_numpy(zero_copy_only=False).astype(np.float64)
    pmdec = rows["pmdec"].to_numpy(zero_copy_only=False).astype(np.float64)
    moving = np.isfinite(pmra) & np.isfinite(pmdec)
    counts["converted"] += int(moving.sum())
    counts["no_pm_kept"] += int((~moving).sum())
    ra, dec = sky.to_gaia_epoch(
        rows["ra"].to_numpy(), rows["dec"].to_numpy(), pmra, pmdec, OLD_EPOCH
    )
    rows = rows.set_column(rows.schema.get_field_index("ra"), "ra", pa.array(ra))
    return rows.set_column(rows.schema.get_field_index("dec"), "dec", pa.array(dec))


def commit_version() -> tuple[str | None, bool]:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return None, False
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    return head, dirty


def migrate(root: Path, dry_run: bool, backup_root: Path | None) -> Counter:
    registry = Registry(root)
    counts: Counter = Counter()
    with registry.writer():
        if not registry.manifest:
            raise RegistryError(f"no registry in {root}")
        registry.clean()
        ingest = registry.last_ingest + 1
        segment = registry.segment_dir(ingest)
        for region in registry.part_regions("positions"):
            rows = convert(registry, region, counts)
            if rows is None or dry_run:
                continue
            rows = rows.set_column(
                rows.schema.get_field_index("ingest"),
                "ingest",
                pa.array(np.full(rows.num_rows, ingest), pa.uint32()),
            )
            path = region_file(segment / "positions", region)
            write_parquet(sort_by_cell(rows), path, sync=True)
        logger.info("%s%s", "dry run: " if dry_run else "", dict(counts))
        if dry_run or not counts["converted"] + counts["no_pm_kept"]:
            return counts
        commit, dirty = commit_version()
        entry = {
            "ingest": ingest,
            "date": datetime.now(UTC).isoformat(),
            "commit": commit,
            "dirty": dirty,
            "complete": False,
            "epoch": sky.GAIA_EPOCH,
            "migration": NAME,
            "sources": [],
            "counts": {"merged": 0, **counts},
            "reviewed": None,
        }
        registry.commit(entry, registry.manifest.get("tables", {}))
        if backup_root is not None:
            logger.info("backed up to %s", registry.backup(backup_root))
    return counts


def verify(root: Path) -> Counter:
    """Read every region by the production paths: `Registry.positions` refuses
    any live position that is not at sky.GAIA_EPOCH, and `IngestRun.objects`
    returns each live ID with a position once."""
    counts: Counter = Counter()
    run = IngestRun.start(root)
    try:
        registry = run.registry
        for region in registry.part_regions("positions"):
            live = latest_live(registry, region)
            positions = registry.positions(region)
            objects = run.objects(region)
            ids = [
                np.sort(table[name].to_numpy())
                for table, name in ((live, "id"), (positions, "id"), (objects, "key"))
            ]
            if not all(np.array_equal(ids[0], other) for other in ids[1:]):
                raise RegistryError(f"region {region}: positions do not match")
            counts["regions"] += 1
            counts["live_positions"] += positions.num_rows
    finally:
        run.abort()
    logger.info("verified: %s", dict(counts))
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--backup-root", type=Path)
    parser.add_argument(
        "--verify", action="store_true", help="only check the migrated registry"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.verify:
        verify(args.root)
        return
    migrate(args.root, args.dry_run, args.backup_root)


if __name__ == "__main__":
    main()
