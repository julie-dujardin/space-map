"""The downloads that say what stands on a site.

On disk, in the folder of the site::

    overture-<level>-<tiles>/<kind>.parquet
        what is mapped on those tiles, with its release in the metadata
    lidar-<dataset>-<tiles>/<node>.laz, nodes.json
        the point cloud over those tiles of its finest level, and the list of
        its files
    seams-<level>-<tiles>/<service>-<layer>.geojson
        the parts of the mosaic of a year that touch those tiles, with their
        times
    nasa-3d-<commit>/<name>.glb
        models placed by hand
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx

from space_map_data.export.sidecar_io import write_atomic

from ..grid import Box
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


def _tiles(box: Box) -> str:
    return "-".join(map(str, box.tiles()))


@dataclass(frozen=True)
class StructureFiles:
    structures: Structures
    # That of the site.
    folder: Path

    @property
    def complete(self) -> bool:
        return HEIGHTS.exists() and not (
            self._missing_outlines()
            or self._missing_seams()
            or self._missing_nodes()
            or self._missing_models()
        )

    def download(self, client: httpx.Client, *, force: bool) -> None:
        """Fetch what is missing, or everything."""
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
        if force or not self._list.exists():
            nodes = lidar.nodes(client, self.structures.lidar, self.structures.area)
            write_atomic(self._list, json.dumps(nodes).encode())
        todo = self._nodes() if force else self._missing_nodes()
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
            *sorted(self._list.parent.glob("*.laz")),
            *map(self.seams, self.structures.flights),
            *map(self.model, self.structures.models),
            HEIGHTS,
        ]

    def outlines(self, kind: str) -> list[dict]:
        """The rows of Overture of a kind, with their ``geometry`` in shapely."""
        return outlines.read(self._outline(kind))

    def lidar(self) -> list[Path]:
        return [self._node(node) for node in self._nodes()]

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
        return f"{ground.level}-{_tiles(ground)}"

    @property
    def _list(self) -> Path:
        name = f"lidar-{self.structures.lidar}-{_tiles(self.structures.area)}"
        return self.folder / name / "nodes.json"

    def _node(self, node: str) -> Path:
        return self._list.with_name(f"{node}.laz")

    def _nodes(self) -> list[str]:
        return json.loads(self._list.read_text())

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

    def _missing_nodes(self) -> list[str]:
        """The files of the lidar that are missing, or its list."""
        if not self._list.exists():
            return [self._list.name]
        there = {path.stem for path in self._list.parent.glob("*.laz")}
        return [node for node in self._nodes() if node not in there]
