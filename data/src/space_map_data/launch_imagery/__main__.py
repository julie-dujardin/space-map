"""CLI entry point for: space-map-launch-imagery"""

import argparse
import logging
import logging.config
import time
import tomllib

import httpx

from space_map_data.download.common import load_config
from space_map_data.utils.paths import DATA_DIR

from . import build
from .served import Served
from .sites import SITES


def _download(builder: build.SiteBuilder, _workers: int) -> None:
    headers = {"User-Agent": load_config()["download"]["user_agent"]}
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        builder.sources.download_sentinel(client)
        if builder.site.photo:
            builder.sources.download_photo(client, builder.blocks.all)


def _install(builder: build.SiteBuilder, _workers: int) -> None:
    builder.served.install(builder.out, builder.site)


STEPS = {
    "download": _download,
    "build": build.SiteBuilder.build,
    "install": _install,
}


def cli() -> None:
    parser = argparse.ArgumentParser(
        description="Build the imagery of the launch sites"
    )
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("sites", nargs="+", choices=SITES)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    with open(DATA_DIR / "logging.toml", "rb") as f:
        logging.config.dictConfig(tomllib.load(f))
    logger = logging.getLogger("space_map_data.launch_imagery")
    served = Served()
    for slug in args.sites:
        started = time.monotonic()
        STEPS[args.step](build.SiteBuilder(SITES[slug], served), args.workers)
        logger.info("%s %s: %.0f s", args.step, slug, time.monotonic() - started)


if __name__ == "__main__":
    cli()
