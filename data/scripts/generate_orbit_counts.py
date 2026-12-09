"""Count the Earth satellites and debris on each year's date of the /about
Earth orbit video.

Each year's count comes from the export snapshot nearest that date. The app
draws the same snapshot. Satellites and debris are counted by object type. The
total counts every object in any snapshot up to that date. Starlink counts the
`const-starlink` members in a snapshot.

Emits ``frontend/src/lib/about/orbit-counts.json``. Run after an export:

    uv run python scripts/generate_orbit_counts.py
"""

import argparse
import gzip
import json
import logging
import sys
from datetime import date
from pathlib import Path

import numpy as np

from space_map_data.export.position.format import (
    HEADER_SIZE,
    OBJECT_TYPE_ORDINAL,
    align8,
    unpack_elements_header,
)
from space_map_data.models.object.main import ObjectType
from space_map_data.utils.paths import EXPORT_DIR, PROJECT_ROOT

logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
logger = logging.getLogger(__name__)

_OUT = PROJECT_ROOT / "frontend" / "src" / "lib" / "about" / "orbit-counts.json"
SATELLITE = OBJECT_TYPE_ORDINAL[ObjectType.spacecraft]
DEBRIS = OBJECT_TYPE_ORDINAL[ObjectType.debris]
# The video's dates: `scenarios/earth-orbit.ts`. The export has no 1972.
FIRST_YEAR, LAST_YEAR = 1959, 2026
SKIPPED = {1972}
DAY = {1966: (11, 7)}
STARLINK_YEARS = (2020,)


def read_snapshot(folder: Path) -> tuple[np.ndarray, np.ndarray]:
    """NORAD ids and object types of every part of one snapshot."""
    ids, types = [], []
    for part in sorted(folder.glob("*.bin.gz")):
        buf = gzip.decompress(part.read_bytes())
        n = unpack_elements_header(buf).row_count
        ids.append(np.frombuffer(buf, "<i4", n, HEADER_SIZE))
        types.append(np.frombuffer(buf, "u1", n, HEADER_SIZE + align8(4 * n)))
    return np.concatenate(ids), np.concatenate(types)


def nearest(snapshots: list[date], day: date) -> date:
    """The snapshot the app draws for `day`: the nearest, earlier on a tie."""
    return min(snapshots, key=lambda s: (abs((s - day).days), s > day))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", type=Path, default=EXPORT_DIR)
    args = parser.parse_args()
    v1 = args.export_dir / "v1"
    zone = json.loads((v1 / "metadata.json").read_text())["position"]["zones"]["earth"]
    snapshots = sorted(date.fromisoformat(d) for d in zone["parts_by_date"])
    with gzip.open(v1 / "membership" / "earth.json.gz") as f:
        starlink = np.array(
            [
                int(m.removeprefix("norad_satcat-"))
                for m in json.load(f)["const-starlink"]
            ]
        )

    shown = {
        year: nearest(snapshots, date(year, *DAY.get(year, (10, 4))))
        for year in range(FIRST_YEAR, LAST_YEAR + 1)
        if year not in SKIPPED
    }
    seen: set[int] = set()
    years: dict[str, list[int]] = {}
    starlink_counts: dict[str, int] = {}
    pending = sorted(shown.items(), key=lambda kv: kv[1])
    for snapshot in snapshots:
        if not pending:
            break
        ids, types = read_snapshot(v1 / "position" / "earth" / snapshot.isoformat())
        seen.update(ids.tolist())
        while pending and pending[0][1] == snapshot:
            year = pending.pop(0)[0]
            satellites = int((types == SATELLITE).sum())
            debris = int((types == DEBRIS).sum())
            years[str(year)] = [satellites, debris, len(seen)]
            if year in STARLINK_YEARS:
                starlink_counts[str(year)] = int(np.isin(ids, starlink).sum())
            logger.info(
                "%d (%s): %d, %d, %d", year, snapshot, satellites, debris, len(seen)
            )

    # Prettier's layout: one year per line.
    rows = ",\n".join(f'\t\t"{year}": {json.dumps(row)}' for year, row in years.items())
    starlink_json = json.dumps(starlink_counts).replace("{", "{ ").replace("}", " }")
    _OUT.write_text(
        f'{{\n\t"years": {{\n{rows}\n\t}},\n\t"starlink": {starlink_json}\n}}\n'
    )
    logger.info("Wrote %d years to %s", len(years), _OUT)


if __name__ == "__main__":
    main()
