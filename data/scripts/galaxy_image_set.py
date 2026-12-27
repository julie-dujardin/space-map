"""Write the bake manifest of the level-2 image set and its brick list (`extrasolar/galaxies/image_set.py`).

Run it from `data/`:

    uv run python scripts/galaxy_image_set.py --out <dir> --token <token> [--whole]

It reads the registry's Redshift rows under its reader lock, and SGA-2020,
Salo et al. 2015 and the DR11 brick tables from the downloads. It writes
`<dir>/manifest.json.gz` for `scripts/bake_galaxy_images.py` and the brick
list `<dir>/legacy-dr11-bricks.txt.gz`: of the first set, or of the whole
atlas with `--whole` (`image_set.from_rows`). A galaxy with a fixed image
(`image_set.FIXED_IMAGES`) takes its entry, whose files the bake reads
under its `--structure`. `--images` is the image tree of an earlier bake:
its maps give the rows what they give in the export. The `legacy-dr11`
download fetches the bricks of the entry's own list (`BRICK_LIST`) and
deletes those that it does not name, so a new list replaces it only once
that loss is intended.
"""

import argparse
import logging
from collections import Counter
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies import image_set, images
from space_map_data.extrasolar.galaxies.sources import salo
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources.galaxies import home_galaxy
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

STRUCTURE = SOURCES_CATALOGUES_DIR / "galaxy-structure"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--images", type=Path)
    parser.add_argument("--whole", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    maps = images.summaries(args.images) if args.images else None
    with Registry().reader() as registry:
        selection = image_set.from_rows(
            registry,
            STRUCTURE / "sga-2020" / "SGA-2020.fits",
            salo.DIRECTORY / "galaxies.tsv",
            home_galaxy(registry),
            maps,
            args.whole,
        )
    bricks = image_set.Bricks(STRUCTURE / "legacy-dr11")
    entries, left = image_set.fields(selection, bricks)
    listed = image_set.write(entries, args.out, args.token)
    fields = [e for e in entries if "bricks" in e]
    per = np.array([len(e["bricks"]) for e in fields])
    half = np.array([e["field_arcsec"] for e in fields])
    regions = Counter(e["region"] for e in fields)
    print(
        f"{len(selection.name)} galaxies, {len(fields)} in DR11 ({dict(regions)}),"
        f" {left['fixed image']} with a fixed image,"
        f" {left['group mosaic']} on an SGA-2020 group mosaic,"
        f" {left['outside DR11']} outside,"
        f" {left['field over MAX_FIELD_ARCSEC']} over the largest field;"
        f" bricks: {listed} listed,"
        f" {per.sum()} over the fields (median {np.median(per):.0f},"
        f" p95 {np.percentile(per, 95):.0f}, max {per.max()});"
        f" field half-side median {np.median(half):.0f}″,"
        f" p95 {np.percentile(half, 95):.0f}″, max {half.max():.0f}″;"
        f" {sum(1 for e in fields if e['missing'])} fields with a missing brick;"
        f" SGA-2020 at the centre {sum(1 for e in fields if e['sga2020'])}"
    )


if __name__ == "__main__":
    main()
