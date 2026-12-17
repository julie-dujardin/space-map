"""The aggregates of the extrasolar kind pages: scatter plots, value charts,
record cards and discovery years.

Each needs the families of rows that no smaller file lists, so it reads the
Metadata masks. One pass over the Metadata tiles feeds every builder
(`scan_metadata`): `PlotScan` keeps the rows that the plots read, `Members`
the compact-object and galaxy family members, which the charts and the
records share.
"""

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from space_map_data.export.extrasolar.build import served
from space_map_data.export.extrasolar.container import Container
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups.distributions import Members, build_distributions
from space_map_data.export.groups.kind_plots import KindPlots, PlotScan
from space_map_data.export.groups.records import KindRecords, build_kind_records
from space_map_data.export.names import ObjectNames
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import StarObject
from space_map_data.extrasolar.tables import METADATA
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)


class MetadataConsumer(Protocol):
    def add(self, ids: np.ndarray, tile: Container) -> None:
        """Take what it needs of a Metadata tile with rows `ids` (int64)."""

    def finish(self) -> None:
        """Called once after the last tile."""


def scan_metadata(reader: ExportReader, consumers: Sequence[MetadataConsumer]) -> None:
    """Read each Metadata tile once and give it to every consumer."""
    start = time.monotonic()
    for tile in reader.tiles(METADATA.slug):
        ids = tile.numpy("id").astype(np.int64)
        if ids.size:
            for consumer in consumers:
                consumer.add(ids, tile)
    for consumer in consumers:
        consumer.finish()
    logger.info("Kind pages: Metadata scan in %.0f s", time.monotonic() - start)


@dataclass
class KindPages:
    plots: KindPlots = field(default_factory=KindPlots)
    charts: dict[str, list[dict]] = field(default_factory=dict)
    records: KindRecords = field(default_factory=KindRecords)


def build_kind_pages(
    listed_stars: list[NotableObject],
    star_objects: list[StarObject],
    names: ObjectNames,
    extrasolar_dir: Path = TILES_DIR,
) -> KindPages:
    """The plots, the charts and the records of the kind pages from the
    served extrasolar export, none with no export served. `listed_stars` are
    the stars that the Stars page lists; `star_objects` the entries that
    name a record."""
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("Kind pages: no export at %s", root)
            return KindPages()
        reader = ExportReader(root)
        plots = PlotScan(reader)
        members = Members(reader)
        scan_metadata(reader, (plots, members))
        return KindPages(
            plots.plots(listed_stars, star_objects),
            build_distributions(reader, members),
            build_kind_records(reader, members, star_objects, names),
        )
