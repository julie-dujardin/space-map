"""The downloads that say what stands on a site.

On disk, in the folder of the site::

    overture-<level>-<tiles>/<kind>.parquet
        what is mapped on those tiles, with its release in the metadata
    lidar-<dataset>/<node>.laz, nodes.json
        the point cloud, and which of its files the site needs
    seams-<level>-<tiles>/<service>-<layer>.geojson
        the parts of the mosaic of a year that touch those tiles, with their
        times
    nasa-3d-<commit>/<name>.glb
        models placed by hand
"""

import hashlib
import json
import logging
import math
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
import numpy as np
import shapely

from space_map_data.export.sidecar_io import write_atomic

from ..grid import Box
from ..sites import BLOCK_LEVEL
from . import frames, lidar, outlines
from .config import Flight, Model, Structures
from .fetch import fetched
from .terrain import HEIGHTS

log = logging.getLogger(__name__)

_NASA_COMMIT = "11ebb4ee043715aefbba6aeec8a61746fad67fa7"
_NASA = (
    f"https://raw.githubusercontent.com/nasa/NASA-3D-Resources/{_NASA_COMMIT}/3D Models"
)
_WORKERS = 2

# Metres that a building can lie in a picture or put the ground in shadow, and
# so those around a block that its window has too. The longest shadow at the
# Cape is 247 m, that of the towers of SLC-36 in 2023. A shadow ends up to 8 m
# from where it should, and the colours of a flight blur over some 200 m.
MARGIN_M = 260

# Metres that the legs of a water tower stand apart.
_LEGS_M = 18

# The column and the row of a block of the photo.
Block = tuple[int, int]


def block_box(block: Block, level: int) -> Box:
    return Box.of_tiles(BLOCK_LEVEL, *block, *block).at(level)


def _reached(building: shapely.Geometry) -> set[Block]:
    """The blocks that a building can lean over or put in shadow."""
    box = Box.over(BLOCK_LEVEL, *building.bounds)
    pixels = MARGIN_M / (box.metres * box.shrink)
    x0, y0, x1, y1 = box.grown(math.ceil(pixels)).tiles()
    return {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


@dataclass(frozen=True)
class StructureFiles:
    structures: Structures
    # That of the site.
    folder: Path

    def complete(self, blocks: list[Block]) -> bool:
        """Whether all is there for the ground of ``blocks``."""
        return HEIGHTS.exists() and not (
            self._missing_outlines()
            or self._missing_seams()
            or self._missing_nodes(blocks)
            or self._missing_models()
        )

    def download(
        self, client: httpx.Client, blocks: list[Block], *, force: bool
    ) -> None:
        """Fetch what is missing for the ground of ``blocks``, or everything."""
        if force or self._missing_outlines():
            found = outlines.fetch(client, self.structures.mapped)
            for kind, content in found.items():
                write_atomic(self._outline(kind), content)
        flights = self.structures.flights
        for flight in flights if force else self._missing_seams():
            found = frames.fetch(client, flight.seams, self.structures.mapped)
            write_atomic(self.seams(flight), found)
        for model in self.structures.models if force else self._missing_models():
            url = f"{_NASA}/{model.file}"
            write_atomic(self.model(model), fetched(client, quote(url, safe=":/")))
        if force or not self._lists(blocks):
            listed = lidar.listing(
                client,
                self.structures.lidar,
                [block_box(block, BLOCK_LEVEL) for block in blocks],
                self._buildings(),
            )
            content = json.dumps(listed | self._asked(blocks))
            write_atomic(self._list, content.encode())
        todo = self._listed["nodes"] if force else self._missing_nodes(blocks)
        log.info("%s: %d files of lidar to fetch", self.folder.name, len(todo))

        def fetch(node: str) -> None:
            url = lidar.node_url(self.structures.lidar, node)
            write_atomic(self._node(node), fetched(client, url))

        with ThreadPoolExecutor(_WORKERS) as pool:
            list(pool.map(fetch, todo))

    def all(self) -> list[Path]:
        """The files that the site reads. Some may be missing."""
        return [
            *map(self._outline, outlines.KINDS),
            *(map(self._node, self._listed["nodes"]) if self._list.exists() else ()),
            *map(self.seams, self.structures.flights),
            *map(self.model, self.structures.models),
            HEIGHTS,
        ]

    def outlines(self, kind: str) -> list[dict]:
        """The rows of Overture of a kind, with their ``geometry`` in shapely,
        and the towers that it lacks."""
        rows = outlines.read(self._outline(kind))
        if kind == "building":
            rows += [
                outlines.unmapped(tower.building, tower.height, *tower.foot)
                for tower in self.structures.towers
                if tower.foot
            ]
        return rows

    def built(self, blocks: list[Block]) -> list[Block]:
        """Those of ``blocks`` that a building can lean over or put in shadow."""
        near = set().union(*map(_reached, self._buildings()))
        return [block for block in blocks if block in near]

    def standing(self, blocks: Collection[Block]) -> list[dict]:
        """The buildings and water towers that can do so to one of
        ``blocks``."""
        rows = self.outlines("building")
        rows += [
            outlines.unmapped(
                tower.work,
                tower.height,
                *shapely.get_coordinates(row["geometry"].centroid)[0],
                _LEGS_M,
            )
            for row in self.outlines("infrastructure")
            for tower in self.structures.water_towers
            if tower.has(row)
        ]
        return [row for row in rows if not _reached(row["geometry"]).isdisjoint(blocks)]

    def _buildings(self) -> np.ndarray:
        rows = self.outlines("building")
        return np.array([row["geometry"] for row in rows], object)

    def lidar(self, box: Box) -> list[Path]:
        """The files with points on ``box``."""
        return [self._node(node) for node in lidar.nodes_over(self._listed, box)]

    def seams(self, flight: Flight) -> Path:
        """What ``frames`` reads of a flight."""
        name = f"{flight.seams.service}-{flight.seams.layer}.geojson"
        return self.folder / f"seams-{self._mapped}" / name

    def model(self, model: Model) -> Path:
        folder = self.folder / f"nasa-3d-{_NASA_COMMIT[:10]}"
        return folder / model.file.rpartition("/")[2]

    def _outline(self, kind: str) -> Path:
        return self.folder / f"overture-{self._mapped}" / f"{kind}.parquet"

    @property
    def _mapped(self) -> str:
        ground = self.structures.mapped
        return "-".join(map(str, (ground.level, *ground.tiles())))

    @property
    def _list(self) -> Path:
        return self.folder / f"lidar-{self.structures.lidar}" / "nodes.json"

    def _node(self, node: str) -> Path:
        return self._list.with_name(f"{node}.laz")

    @property
    def _listed(self) -> dict:
        return json.loads(self._list.read_text())

    def _asked(self, blocks: list[Block]) -> dict:
        """What a list of the lidar is for, as JSON has it."""
        mapped = self._outline("building").read_bytes()
        feet = [tower.foot for tower in self.structures.towers if tower.foot]
        asked = hashlib.sha256(mapped + json.dumps(feet).encode())
        return {
            "blocks": [*map(list, blocks)],
            "buildings": asked.hexdigest()[:10],
        }

    def _lists(self, blocks: list[Block]) -> bool:
        """Whether the list is there, for ``blocks`` and the buildings mapped
        now."""
        if not self._list.exists() or not self._outline("building").exists():
            return False
        return self._asked(blocks).items() <= self._listed.items()

    def _missing_outlines(self) -> bool:
        return not all(self._outline(kind).exists() for kind in outlines.KINDS)

    def _missing_seams(self) -> list[Flight]:
        return [
            flight
            for flight in self.structures.flights
            if not self.seams(flight).exists()
        ]

    def _missing_models(self) -> list[Model]:
        return [
            model for model in self.structures.models if not self.model(model).exists()
        ]

    def _missing_nodes(self, blocks: list[Block]) -> list[str]:
        """The files of the lidar that are missing, or its list."""
        if not self._lists(blocks):
            return [self._list.name]
        there = {path.stem for path in self._list.parent.glob("*.laz")}
        return [node for node in self._listed["nodes"] if node not in there]
