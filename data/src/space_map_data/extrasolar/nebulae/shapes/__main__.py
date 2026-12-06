"""CLI: python -m space_map_data.extrasolar.nebulae.shapes <out dir> [--only <source> ...]"""

import argparse
import logging.config
import tomllib
from pathlib import Path

from space_map_data.extrasolar.nebulae.shapes import sources
from space_map_data.extrasolar.nebulae.shapes.build import build
from space_map_data.utils.paths import DATA_DIR


def cli():
    parser = argparse.ArgumentParser(description="Build the 3D shapes of nebulae")
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--only",
        nargs="+",
        choices=list(sources.READERS),
        help="build these sources only; the manifest then lists only them",
    )
    args = parser.parse_args()
    with open(DATA_DIR / "logging.toml", "rb") as f:
        logging.config.dictConfig(tomllib.load(f))
    build(args.out, args.only)


if __name__ == "__main__":
    cli()
