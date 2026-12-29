"""The downloads that say what stands on a site.

On disk, in the folder of the site::

    overture-<level>-<tiles>/<kind>.parquet
        what is mapped on those tiles, with its release in the metadata
    gsi-<level>-<tiles>/building.geojson
        what the GSI has there, for a site in Japan
    bdtopo-<level>-<tiles>/building.geojson
        what the BD TOPO has there, for a site in France
    canopy-<level>-<tiles>/<quadkey>.tif
        the heights of trees there, for a site without lidar
    lidar-<dataset>/<node>.laz, nodes.json
        the point cloud, and which of its files the site needs. One that a person
        saves has no list
    seams-<level>-<tiles>/<service>-<layer>.geojson
        the parts of the mosaic of a year that touch those tiles, with their
        times
    nasa-3d-<commit>/<name>.glb, 3d/<name>.glb
        models placed by hand, of NASA and of others
"""

import hashlib
import json
import logging
import math
import re
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
import numpy as np
import shapely

from space_map_data.download.downloader import DownloadError
from space_map_data.export.sidecar_io import write_atomic

from ..grid import Box
from ..sites import BLOCK_LEVEL
from . import bdtopo, canopy, frames, gsi, lidar, outlines, prints
from .config import Flight, Structures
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


def block_box(chart: Box, block: Block, level: int) -> Box:
    """The ground of ``block`` on the chart of some box."""
    return chart.of_tiles(BLOCK_LEVEL, *block, *block).at(level)


def _reached(chart: Box, building: shapely.Geometry) -> set[Block]:
    """The blocks that a building on ``chart`` can lean over or put in shadow."""
    box = chart.over(BLOCK_LEVEL, *building.bounds)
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
            or not all(
                path.exists() for path in (*self._gsi, *self._bdtopo, *self.canopy)
            )
            or not all(self.seams(flight).exists() for flight in self._with_seams)
            or any(self._missing_nodes(cloud, blocks) for cloud in self._clouds)
            or self._missing_models()
        )

    def download(
        self, client: httpx.Client, blocks: list[Block], *, force: bool
    ) -> None:
        """Fetch what is missing for the ground of ``blocks``, or everything but what
        a person has to save."""
        if by_hand := [
            str(self._node(cloud, node))
            for cloud in self._clouds
            if self._saved(cloud)
            for node in self._missing_nodes(cloud, blocks)
        ]:
            raise DownloadError(f"only a person can save {', '.join(by_hand)}")
        if force or self._missing_outlines():
            found = outlines.fetch(client, self.structures.mapped)
            for kind, content in found.items():
                write_atomic(self._outline(kind), content)
        for path in self._gsi:
            if force or not path.exists():
                write_atomic(path, gsi.fetch(client, self.structures.mapped))
        for path in self._bdtopo:
            if force or not path.exists():
                write_atomic(path, bdtopo.fetch(client, self.structures.mapped))
        for path in self.canopy:
            if force or not path.exists():
                agent = client.headers["User-Agent"]
                found = canopy.fetch(agent, path.stem, self.structures.mapped)
                write_atomic(path, found)
        for flight in self.structures.flights:
            if flight.seams and (force or not self.seams(flight).exists()):
                found = frames.fetch(client, flight.seams, self.structures.mapped)
                write_atomic(self.seams(flight), found)
        for file in self._models if force else self._missing_models():
            if own := prints.PRINTS.get(file):
                content = prints.converted(fetched(client, own.url), own)
            else:
                url = quote(f"{_NASA}/{file}", safe=":/")
                content = fetched(client, url)
            write_atomic(self.model(file), content)
        for cloud in self._clouds:
            if self._saved(cloud):
                continue
            if force or not self._lists(cloud, blocks):
                listed = lidar.listing(
                    client,
                    cloud,
                    [block_box(self.mapped, block, BLOCK_LEVEL) for block in blocks],
                    _shapes(self._rows("building")),
                )
                content = json.dumps(listed | self._asked(blocks))
                write_atomic(self._list(cloud), content.encode())
            listed = self._listed(cloud)
            nodes = listed["nodes"]
            todo = nodes if force else self._missing_nodes(cloud, blocks)
            log.info("%s: %d files of %s to fetch", self.folder.name, len(todo), cloud)

            def fetch(node: str, cloud: str = cloud, listed: dict = listed) -> None:
                content = lidar.fetch(client, cloud, listed, node)
                write_atomic(self._node(cloud, node), content)

            with ThreadPoolExecutor(_WORKERS) as pool:
                list(pool.map(fetch, todo))

    def all(self) -> list[Path]:
        """The files that the site reads. Some may be missing."""
        return [
            *map(self._outline, outlines.KINDS),
            *self._gsi,
            *self._bdtopo,
            *self.canopy,
            *(
                self._node(cloud, node)
                for cloud in self._clouds
                if self._has_list(cloud)
                for node in self._listed(cloud)["nodes"]
            ),
            *map(self.seams, self._with_seams),
            *map(self.model, self._models),
            HEIGHTS,
        ]

    @property
    def mapped(self) -> Box:
        """The ground whose outlines are there, on the chart of the site."""
        return self.structures.mapped

    def outlines(self, kind: str) -> list[dict]:
        """The rows of a kind, with their ``geometry`` on the chart of the site."""
        return self._charted(self._rows(kind))

    def _charted(self, rows: list[dict]) -> list[dict]:
        def place(points: np.ndarray) -> np.ndarray:
            return np.stack(self.mapped.place(*points.T), -1)

        shapes = shapely.transform(_shapes(rows), place)
        return [
            row | {"geometry": shape} for row, shape in zip(rows, shapes, strict=True)
        ]

    def _rows(self, kind: str) -> list[dict]:
        """The rows of Overture of a kind, with their ``geometry`` in degrees,
        and the buildings of the GSI and the towers that it lacks. Those of the BD
        TOPO are in place of the ones on their ground."""
        rows = outlines.read(self._outline(kind))
        if kind == "building" and (named := self.structures.parts):
            rows = [row for row in rows if row["id"] not in named]
            rows += [
                row | {"class": None}
                for row in outlines.read(self._outline("building_part"))
                if row["building_id"] in named or row["id"] in named
            ]
        rows = self._placed(rows)
        if kind == "building":
            for path in self._gsi:
                rows = gsi.merged(rows, gsi.read(path.read_bytes()))
            for path in self._bdtopo:
                own = self._placed(bdtopo.read(path.read_bytes()))
                rows = gsi.merged(own, rows)
            rows += [
                outlines.unmapped(tower.building, tower.height, *tower.foot)
                for tower in self.structures.towers
                if tower.foot
            ]
            rows += [
                outlines.moved(
                    outlines.unmapped(name, None, lon, lat, across), 0, 0, across
                )
                for name, lon, lat, across in self.structures.unmapped_domes
            ]
            rows += [
                outlines.unmapped(name, None, 0, 0, 0)
                | {"geometry": shapely.Polygon(corners)}
                for name, corners in self.structures.unmapped_buildings
            ]
        given = self.structures.given
        return [row | {"height": given.get(row["id"], row["height"])} for row in rows]

    def _placed(self, rows: list[dict]) -> list[dict]:
        """``rows`` with the shapes of ``traced`` and those of ``moved`` in their place,
        then what is beside those of ``annexed``."""
        traced = dict(self.structures.traced)
        rows = [
            row | {"geometry": shapely.Polygon(traced[row["id"]])}
            if row["id"] in traced
            else row
            for row in rows
        ]
        moved = {name: metres for name, *metres in self.structures.moved}
        placed = [
            outlines.moved(row, *moved[row["id"]]) if row["id"] in moved else row
            for row in rows
        ]
        return placed + [
            outlines.beside(row, dome)
            for row, dome in zip(rows, placed, strict=True)
            if row["id"] in self.structures.annexed
        ]

    def built(self, blocks: list[Block]) -> list[Block]:
        """Those of ``blocks`` that a building or a dish can lean over or put in
        shadow."""
        dishes = [
            shapely.Point(self.mapped.place(np.array(spot.lon), np.array(spot.lat)))
            for spot in self.structures.stood
        ]
        shapes = *_shapes(self.outlines("building")), *dishes
        near = set[Block]().union(*(_reached(self.mapped, one) for one in shapes))
        return [block for block in blocks if block in near]

    def standing(self, blocks: Collection[Block]) -> list[dict]:
        """The buildings and water towers that can do so to one of
        ``blocks``."""
        rows = self._rows("building")
        rows += [
            outlines.unmapped(
                tower.work,
                tower.height,
                *shapely.get_coordinates(row["geometry"].centroid)[0],
                tower.tank or _LEGS_M,
            )
            for row in self._rows("infrastructure")
            for tower in self.structures.water_towers
            if tower.has(row)
        ]
        rows += [
            outlines.unmapped(
                tower.work, tower.height, *tower.place, tower.tank or _LEGS_M
            )
            for tower in self.structures.water_towers
            if tower.place
        ]
        return [
            row
            for row in self._charted(rows)
            if not _reached(self.mapped, row["geometry"]).isdisjoint(blocks)
        ]

    @property
    def _clouds(self) -> list[str]:
        """The point clouds, that which comes first first."""
        return [*filter(None, (self.structures.lidar, self.structures.older_lidar))]

    def lidar(self, box: Box) -> list[list[Path]]:
        """The files with points on ``box`` of each point cloud: a later one is
        for the ground that the first lacks."""
        return [
            [
                self._node(cloud, node)
                for node in lidar.nodes_over(self._listed(cloud), box)
            ]
            for cloud in self._clouds
        ]

    @property
    def _gsi(self) -> list[Path]:
        """What the GSI has mapped, if the site takes it."""
        folder = self.folder / f"gsi-{self._mapped}"
        return [folder / "building.geojson"] if self.structures.gsi else []

    @property
    def _bdtopo(self) -> list[Path]:
        """What the BD TOPO has mapped, if the site takes it."""
        folder = self.folder / f"bdtopo-{self._mapped}"
        return [folder / "building.geojson"] if self.structures.bdtopo else []

    @property
    def bdtopo_updated(self) -> str:
        """The day of the last change to it, or nothing."""
        return "".join(bdtopo.updated(path.read_bytes()) for path in self._bdtopo)

    @property
    def lidar_updated(self) -> str:
        """The day of the newest edition of its point cloud, or nothing where the names
        of the files do not say it."""
        names = (
            name
            for cloud in self._clouds
            if self._has_list(cloud)
            for name in self._listed(cloud)["nodes"]
        )
        days = (re.search(r"\d{4}-\d\d-\d\d$", name) for name in names)
        return max((day[0] for day in days if day), default="")

    @property
    def canopy(self) -> list[Path]:
        """The heights of the trees of a site without lidar."""
        if self.structures.lidar:
            return []
        folder = self.folder / f"canopy-{self._mapped}"
        keys = canopy.files_over(self.structures.mapped)
        return [folder / f"{key}.tif" for key in keys]

    @property
    def _with_seams(self) -> list[Flight]:
        return [flight for flight in self.structures.flights if flight.seams]

    def seams(self, flight: Flight) -> Path:
        """What ``frames`` reads of a flight that has seams."""
        if not flight.seams:
            raise ValueError(f"nobody publishes the seams of {flight.year}")
        name = f"{flight.seams.service}-{flight.seams.layer}.geojson"
        return self.folder / f"seams-{self._mapped}" / name

    @property
    def _models(self) -> list[str]:
        """The files of the models: one can stand in many places."""
        return [*dict.fromkeys(model.file for model in self.structures.models)]

    def model(self, file: str) -> Path:
        source = "3d" if file in prints.PRINTS else f"nasa-3d-{_NASA_COMMIT[:10]}"
        return self.folder / source / file.rpartition("/")[2]

    def _outline(self, kind: str) -> Path:
        return self.folder / f"overture-{self._mapped}" / f"{kind}.parquet"

    @property
    def _mapped(self) -> str:
        ground = self.structures.mapped
        return "-".join(map(str, (ground.level, *ground.tiles())))

    def _list(self, cloud: str) -> Path:
        return self.folder / f"lidar-{cloud}" / "nodes.json"

    def _node(self, cloud: str, node: str) -> Path:
        name = node if self._saved(cloud) else f"{node}.laz"
        return self._list(cloud).with_name(name)

    def _saved(self, cloud: str) -> list[str]:
        """The files of a point cloud that a person saves."""
        return [*self.structures.saved] if cloud == self.structures.lidar else []

    def _has_list(self, cloud: str) -> bool:
        return bool(self._saved(cloud)) or self._list(cloud).exists()

    def _listed(self, cloud: str) -> dict:
        if saved := self._saved(cloud):
            return {"dataset": cloud, "nodes": saved}
        return json.loads(self._list(cloud).read_text())

    def _asked(self, blocks: list[Block]) -> dict:
        """What a list of the lidar is for, as JSON has it."""
        paths = self._outline("building"), *self._bdtopo
        mapped = b"".join(path.read_bytes() for path in paths)
        feet = [tower.foot for tower in self.structures.towers if tower.foot]
        asked = hashlib.sha256(mapped + json.dumps(feet).encode())
        return {
            "blocks": [*map(list, blocks)],
            "buildings": asked.hexdigest()[:10],
        }

    def _lists(self, cloud: str, blocks: list[Block]) -> bool:
        """Whether the list is there, for ``blocks`` and the buildings mapped
        now."""
        if self._saved(cloud):
            return True
        if not self._list(cloud).exists() or not self._outline("building").exists():
            return False
        return self._asked(blocks).items() <= self._listed(cloud).items()

    def _missing_outlines(self) -> bool:
        return not all(self._outline(kind).exists() for kind in outlines.KINDS)

    def _missing_models(self) -> list[str]:
        return [file for file in self._models if not self.model(file).exists()]

    def _missing_nodes(self, cloud: str, blocks: list[Block]) -> list[str]:
        """The files of a point cloud that are missing, or its list."""
        if not self._lists(cloud, blocks):
            return [self._list(cloud).name]
        there = {path.name for path in self._list(cloud).parent.glob("*")}
        nodes = self._listed(cloud)["nodes"]
        return [node for node in nodes if self._node(cloud, node).name not in there]


def _shapes(rows: list[dict]) -> np.ndarray:
    return np.array([row["geometry"] for row in rows], object)
