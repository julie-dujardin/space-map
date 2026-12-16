"""Read an extrasolar export with the steps that a client takes.

For an ID: check it against the table numbers in metadata.json, take the cell
and the home table from it, find the leaf of the cell in the split tables of
Metadata and of the home table, read both tiles, check their tokens, and find
the row by binary search on the ID column. An alias row sends the lookup on to
its target. The mask names the other tables with a row, at the same cell.
"""

import gzip
import json
from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.export.extrasolar import container, render, system_index, tiles
from space_map_data.export.extrasolar.container import Container
from space_map_data.export.extrasolar.planets import alias_key
from space_map_data.export.extrasolar.render import TreeShape
from space_map_data.export.extrasolar.tiles import Split
from space_map_data.extrasolar.ids import cell_of, parse, table_of
from space_map_data.extrasolar.tables import METADATA


class TokenMismatch(Exception):
    pass


# Files in flight in `ExportReader._read_all`.
READ_AHEAD = 8


@dataclass
class Lookup:
    id: int
    metadata: dict
    rows: dict[str, dict] = field(default_factory=dict)
    redirected_from: int | None = None


@dataclass(frozen=True)
class NodeInfo:
    centre: tuple[float, float, float]
    half: float
    min_range: float
    max_range: float
    child_range: tuple[float, ...]
    depth: int
    child_mask: int
    # A tree with shapes only.
    shape_range: float = 0.0
    child_shape_range: tuple[float, ...] = (0.0,) * 8

    @classmethod
    def of(cls, node: Container) -> NodeInfo:
        size = len(node.info)
        if size not in (
            render.NODE_INFO.size,
            render.NODE_INFO.size + render.SHAPE_INFO.size,
        ):
            raise container.FormatError(f"a node info block of {size} bytes")
        values = render.NODE_INFO.unpack_from(node.info)
        shapes = (0.0,) * 9
        if size > render.NODE_INFO.size:
            shapes = render.SHAPE_INFO.unpack_from(node.info, render.NODE_INFO.size)
        return cls(
            tuple(values[0:3]),
            values[3],
            values[4],
            values[5],
            tuple(values[6:14]),
            values[14],
            values[15],
            shapes[0],
            tuple(shapes[1:]),
        )


class ExportReader:
    def __init__(self, root: Path) -> None:
        """`root` is the `v1/x` directory."""
        self.root = root
        self.metadata = json.loads((root / "metadata.json").read_text())
        self._splits: dict[str, Split] = {}

    @property
    def numbers(self) -> dict[int, str]:
        return {
            entry["number"]: slug
            for slug, entry in self.metadata["tables"].items()
            if entry["number"] is not None
        }

    def read(self, path: str, token: str) -> Container:
        file = container.read(self.root / path)
        if file.token != token:
            raise TokenMismatch(f"{path}: token {file.token}, expected {token}")
        return file

    def _read_all(self, paths: list[str], token: str) -> Iterator[Container]:
        """`read` of each of `paths`, in order, READ_AHEAD files ahead in
        threads: one at a time, NFS latency dominates."""
        with ThreadPoolExecutor(READ_AHEAD) as pool:
            pending: deque[Future[Container]] = deque()
            for path in paths:
                pending.append(pool.submit(self.read, path, token))
                if len(pending) > READ_AHEAD:
                    yield pending.popleft().result()
            while pending:
                yield pending.popleft().result()

    def split(self, slug: str) -> Split:
        if slug not in self._splits:
            entry = self.metadata["tables"][slug]
            bits = self.read(entry["split"], entry["token"]).numpy("split")
            self._splits[slug] = Split.from_bits(bits, entry["split"])
        return self._splits[slug]

    def tile(self, slug: str, cell: int) -> tuple[str, Container]:
        leaf = int(self.split(slug).leaf_of(np.array([cell]))[0])
        return self._leaf_path(slug, leaf), self.leaf(slug, leaf)

    def leaf(self, slug: str, leaf: int) -> Container:
        """The tile of leaf `leaf` of the split of `slug`."""
        path = self._leaf_path(slug, leaf)
        return self.read(path, self.metadata["tables"][slug]["token"])

    def tiles(
        self, slug: str, leaves: Iterable[int] | None = None
    ) -> Iterator[Container]:
        """The tiles of `leaves` of the split of `slug`, in order, every leaf
        by default."""
        if leaves is None:
            leaves = range(len(self.split(slug).level))
        return self._read_all(
            [self._leaf_path(slug, leaf) for leaf in leaves],
            self.metadata["tables"][slug]["token"],
        )

    def _leaf_path(self, slug: str, leaf: int) -> str:
        split = self.split(slug)
        return tiles.tile_path(slug, int(split.level[leaf]), int(split.pixel[leaf]))

    def row(self, slug: str, id_: int) -> dict | None:
        _, tile = self.tile(slug, cell_of(id_))
        ids = tile.numpy("id")
        at = int(np.searchsorted(ids, id_))
        if at == ids.size or ids[at] != id_:
            return None
        return tile.table().slice(at, 1).to_pylist()[0]

    def rows(self, slug: str, ids: list[int], columns: list[str]) -> dict[int, dict]:
        """The `columns` of each of `ids` that has a row, reading each tile once."""
        split = self.split(slug)
        leaves = split.leaf_of(np.array([cell_of(id_) for id_ in ids], np.int64))
        by_leaf: dict[int, list[int]] = {}
        for id_, leaf in zip(ids, leaves.tolist()):
            by_leaf.setdefault(leaf, []).append(id_)
        out: dict[int, dict] = {}
        tiles_read = self._read_all(
            [self._leaf_path(slug, leaf) for leaf in by_leaf],
            self.metadata["tables"][slug]["token"],
        )
        for wanted, tile in zip(by_leaf.values(), tiles_read, strict=True):
            found = tile.numpy("id")
            if found.size == 0:
                continue
            at = np.minimum(np.searchsorted(found, wanted), found.size - 1)
            hit = found[at] == np.array(wanted)
            at = pa.array(at[hit])
            values = {name: tile.column(name).take(at).to_pylist() for name in columns}
            for n, id_ in enumerate(np.array(wanted)[hit].tolist()):
                out[id_] = {name: values[name][n] for name in columns}
        return out

    def lookup(self, text: str) -> Lookup | None:
        """The records of the ID in a URL segment, or None for a 404."""
        id_ = parse(text, set(self.numbers))
        if id_ is None:
            return None
        meta = self.row(METADATA.slug, id_)
        if meta is None:
            return None
        if meta["alias_target"] is not None:
            target = self.lookup(str(meta["alias_target"]))
            if target is not None:
                target.redirected_from = id_
            return target
        found = Lookup(id_, meta)
        home = self.numbers[table_of(id_)]
        for number, slug in self.numbers.items():
            if meta["mask"] >> number & 1 or slug == home:
                row = self.row(slug, id_)
                if row is not None:
                    found.rows[slug] = row
        return found

    def json_file(self, path: str, section: str) -> dict:
        """A JSON file, checked against the token of its section."""
        content = json.loads(gzip.decompress((self.root / path).read_bytes()))
        token = self.metadata[section]["token"]
        if content["token"] != token:
            raise TokenMismatch(f"{path}: token {content['token']}, expected {token}")
        return content

    # The sky cultures

    def culture(self, path: str) -> dict:
        return self.json_file(path, "skycultures")

    # The planets

    def planet_index(self) -> dict:
        return self.json_file(self.metadata["planets"]["index"], "planets")

    def planet_hosts(self) -> dict[int, dict]:
        """The index entry of each host, by host ID."""
        return {host["id"]: host for host in self.planet_index()["hosts"]}

    def system(self, key: int) -> dict:
        pattern = self.metadata["planets"]["system"]
        return self.json_file(pattern.replace("{key}", str(key)), "planets")

    def planet(self, host: int, number: int) -> dict | None:
        """The planet of `/x/{host}/b/{number}`, through an alias number,
        which can lead to another host, or None for a 404."""
        index = self.planet_index()
        host, number = index["aliases"].get(alias_key((host, number)), (host, number))
        entry = {h["id"]: h for h in index["hosts"]}.get(host)
        if entry is None or number not in entry["planets"]:
            return None
        planets = self.system(entry["system"])["planets"]
        return next(p for p in planets if (p["host"], p["number"]) == (host, number))

    # The star systems

    def system_index(self) -> dict:
        section = self.metadata[system_index.SECTION]
        return self.json_file(section["index"], system_index.SECTION)

    # The render tree

    @property
    def tree(self) -> dict:
        return self.metadata["trees"][render.MW.name]

    def node(self, name: str, tree: TreeShape = render.MW) -> Container:
        token = self.metadata["trees"][tree.name]["token"]
        return self.read(render.node_path(tree, name), token)

    def node_ids(self, name: str, tree: TreeShape = render.MW) -> np.ndarray:
        token = self.metadata["trees"][tree.name]["token"]
        return self.read(render.ids_path(tree, name), token).numpy("id")

    def node_shapes(self, name: str, tree: TreeShape) -> Container | None:
        """The shape file of a node, None for a node with no shape."""
        path = render.shape_path(tree, name)
        if not (self.root / path).exists():
            return None
        return self.read(path, self.metadata["trees"][tree.name]["token"])

    def find_render(
        self,
        id_: int,
        position: tuple[float, float, float],
        tree: TreeShape = render.MW,
    ) -> tuple[str, int] | None:
        """The node and row of `id_`, walking down from the root to the octant
        that holds `position`, in the tree's unit."""
        name = "r"
        while True:
            ids = self.node_ids(name, tree)
            hits = np.flatnonzero(ids == id_)
            if hits.size:
                return name, int(hits[0])
            info = NodeInfo.of(self.node(name, tree))
            k = sum(
                1 << axis for axis in range(3) if position[axis] >= info.centre[axis]
            )
            if not info.child_mask >> k & 1:
                return None
            name += str(k)
