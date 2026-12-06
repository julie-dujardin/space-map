"""Write the level-2 image set: each galaxy's field and the brick list (`extrasolar/galaxies/image_set.py`).

Run it from `data/`:

    uv run python scripts/galaxy_image_set.py --out <dir>

It reads HECATE, SGA-2020 and the DR11 brick tables from the downloads, writes
`<dir>/set.json.gz`, and rewrites the brick list of the `legacy-dr11`
manifest entry. A galaxy export will give the set instead, once one exists.
"""

import argparse
import logging
from collections import Counter
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies import image_set
from space_map_data.extrasolar.galaxies.sources import hecate
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

STRUCTURE = SOURCES_CATALOGUES_DIR / "galaxy-structure"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    selection = image_set.from_catalogues(
        hecate.DIRECTORY, STRUCTURE / "sga-2020" / "SGA-2020.fits"
    )
    bricks = image_set.Bricks(STRUCTURE / "legacy-dr11")
    entries, left = image_set.fields(selection, bricks)
    listed = image_set.write(entries, args.out)
    per = np.array([len(e["bricks"]) for e in entries])
    regions = Counter(e["region"] for e in entries)
    print(
        f"{len(selection.name)} galaxies, {len(entries)} in DR11 ({dict(regions)}),"
        f" {left['outside DR11']} outside; bricks: {listed} listed,"
        f" {per.sum()} over the fields (median {np.median(per):.0f},"
        f" p95 {np.percentile(per, 95):.0f}, max {per.max()});"
        f" {sum(1 for e in entries if e['missing'])} fields with a missing brick;"
        f" SGA-2020 at the centre {sum(1 for e in entries if e['sga2020'])}"
    )


if __name__ == "__main__":
    main()
