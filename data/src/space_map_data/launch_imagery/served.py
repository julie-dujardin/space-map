"""Earth's colour pyramid as it is served, and the sites drawn into it.

The last levels of the map show the sites too, so a view that goes in does not
change one picture for another. There, the tile that the pyramid was built
with stands aside in ``.map/{z}/{x}/{y}.webp`` of its frame, and the served one
is made from it and from the tiles of each site.

What stands on the ground of a photo is beside the pyramids, in
``v1/structures/{id of its patch}``. The ground of a site can also have a patch
of Earth's height pyramid, which goes in and out with the others.
"""

import json
import logging
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import PIL
from PIL import Image, features

from space_map_data.export.sidecar_io import mirror_path, write_atomic
from space_map_data.ingest.providers.textures import config
from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.ingest.providers.textures.encoding import webp_kwargs
from space_map_data.ingest.providers.textures.patches import own_tile
from space_map_data.ingest.providers.textures.tiles import CAP_FOLDERS

from .grid import TILE, Box, shrunk
from .relief import Heights
from .sites import (
    MAP_LEVELS,
    WIDE_LEVELS,
    ImagerySite,
    Plan,
    coarser,
    imagery_sites,
)

log = logging.getLogger(__name__)

_EARTH = "naif-399"
_DESCRIPTOR = mirror_path(config.TILES_METADATA_DIR / _EARTH / "metadata.json")
_OWN_DIR = ".map"
# The folder of the mesh tiles, in a build and beside the pyramids.
STRUCTURES = "structures"
# The folder of the height tiles in a build, and their patch in its `site.json`.
GROUND = "ground"
# The patches of the install that runs, or that stopped.
_JOURNAL = ".installing.json"
# The mask of a map tile has few steps; that of a site is an edge.
_SITE_ALPHA_QUALITY = 80
_ENCODING = {**webp_kwargs(lossless=False), "exact": True}
# What decides the bytes of a tile of a site with the same pixels.
ENCODER = (
    _ENCODING,
    _SITE_ALPHA_QUALITY,
    PIL.__version__,
    features.version("webp"),
)
# A site has land this near to a pad: the platforms of San Marco are 5 km out.
_SHORE_KM = 10.0


def frame(root: Path, quarter: str, chart: str = "") -> Path:
    """The tiles of a quarter on the map, or on a cap."""
    return root / f"{QUARTERS.index(quarter) + 1:02d}" / chart


def save_tile(root: Path, level: int, x: int, y: int, pixels: np.ndarray) -> int:
    """Write a tile of 0..255 colours and water, and return its size. It has
    no alpha where it is all water, as in the rest of the pyramid."""
    path = root / str(level) / str(x) / f"{y}.webp"
    path.parent.mkdir(parents=True, exist_ok=True)
    values = np.rint(np.clip(pixels, 0, 255)).astype(np.uint8)
    if (values[..., 3] == 255).all():
        values = np.ascontiguousarray(values[..., :3])
    alpha = (
        _SITE_ALPHA_QUALITY if level >= WIDE_LEVELS[0] else config.EARTH_ALPHA_QUALITY
    )
    partial = path.with_suffix(".partial")
    Image.fromarray(values).save(partial, "webp", **_ENCODING, alpha_quality=alpha)
    partial.replace(path)
    return path.stat().st_size


def _tile(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


@dataclass(frozen=True)
class Served:
    root: Path = config.TILES_PROCESSED_DIR / _EARTH
    descriptor: Path = _DESCRIPTOR

    @property
    def structures(self) -> Path:
        """Where the mesh tiles of each patch are."""
        return self.root.parents[1] / STRUCTURES

    @property
    def heights(self) -> Heights:
        name = f"{_EARTH}_displacement"
        return Heights(
            self.root.with_name(name),
            self.descriptor.parent.with_name(name) / self.descriptor.name,
        )

    @property
    def info(self) -> dict:
        return json.loads(self.descriptor.read_text())

    def read(self, quarter: str, box: Box) -> np.ndarray:
        """The pyramid's own tiles on ``box``, without the sites: red, green,
        blue and water."""
        out = np.empty((*box.shape, 4), np.uint8)
        # A tile that the pyramid leaves out is open ocean.
        out[:] = (*self.info["ocean"], 255)
        x0, y0, x1, y1 = box.tiles()
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                path = own_tile(frame(self.root, quarter, box.chart), box.level, x, y)
                if not path.exists():
                    continue
                tile = box.of_tiles(box.level, x, y, x, y)
                part = tile.overlap(box)
                out[part.within(box)] = _tile(path)[part.within(tile)]
        return out

    def sites(self) -> list[ImagerySite]:
        """The sites that the map can show. Rockets also fly from ships and
        planes, over open sea."""
        sites = imagery_sites()
        ashore = [site for site in sites if self._ashore(site)]
        log.info(
            "%d sites, and %d in open sea are left out",
            len(ashore),
            len(sites) - len(ashore),
        )
        return ashore

    def _ashore(self, site: ImagerySite) -> bool:
        plan = Plan(site)
        box = plan.wide.at(9)
        land = self.read(QUARTERS[0], box)[..., 3] < 128
        return bool((land & (plan.near(box) < _SHORE_KM)).any())

    def version(self, site: ImagerySite) -> str | None:
        """The version of the patches of ``site`` that are served, all of them."""
        versions = {patch["id"]: patch["version"] for patch in self._patches()}
        version = versions.get(site.ids[0])
        if site.structures and site.structures.lidar:
            # A new height pyramid lists no patch.
            return version if self.heights.version(site.slug) == version else None
        return version

    def _patches(self) -> list[dict]:
        return self.info.get("patches") or []

    def install(self, built: Path, site: ImagerySite) -> None:
        """Serve the patches in ``built`` in place of those of ``site``."""
        build = json.loads((built / "site.json").read_text())
        if build["pyramid"] != self.info["version"]:
            raise ValueError(
                f"{built} was made from pyramid {build['pyramid']}, and "
                f"{self.info['version']} is served: build it again"
            )
        self._replace(site.ids, build["patches"], built, build.get(GROUND))
        shutil.rmtree(built)

    def keep(self, sites: Iterable[ImagerySite]) -> None:
        """Take out the patches of every other site, and what a stopped
        install left."""
        self._settle()
        wanted = {name for site in sites for name in site.ids}
        # A new pyramid of the colours lists no patch, that of the heights still does.
        there = {*(patch["id"] for patch in self._patches()), *self.heights.names}
        if gone := sorted(there - wanted):
            self._replace(gone, [], None)
        # A new pyramid lists no patch, but the meshes are not in it.
        for folder in self.structures.glob("*"):
            if folder.name not in wanted:
                _discard(folder)

    def _replace(
        self,
        ids: list[str],
        new: list[dict],
        built: Path | None,
        ground: dict | None = None,
    ) -> None:
        """Put the patches ``new``, and ``ground`` of the heights, in place of
        those named ``ids``."""
        self._settle()
        old, others = [], []
        for patch in self._patches():
            (old if patch["id"] in ids else others).append(patch)
        if shared := _names(new) & _names(others):
            raise ValueError(f"{ids[0]} shares {len(shared)} tiles with a neighbour")
        if ground:
            self.heights.check(ground)
        state = {"ids": ids, "old": old, "new": new, GROUND: ground}
        write_atomic(self._journal, json.dumps(state).encode())
        if built:
            if ground:
                aside = self.heights.aside(ground["id"])
                _discard(aside)
                shutil.copytree(built / GROUND, aside)
            standing = [patch["id"] for patch in new if STRUCTURES in patch]
            for name in standing:
                _discard(self._aside(name))
                shutil.copytree(built / STRUCTURES, self._aside(name))
            # A stop from here on leaves files of two versions.
            self._list(ids, [])
            for quarter in QUARTERS:
                source, root = frame(built, quarter), frame(self.root, quarter)
                for path in sorted(source.rglob("*.webp")):
                    _copy(path, root / path.relative_to(source))
            for name in standing:
                served, retired = self.structures / name, self._retired(name)
                _discard(retired)
                if served.exists():
                    served.rename(retired)
                self._aside(name).rename(served)
        self._show(state)

    def _aside(self, name: str) -> Path:
        """Where the mesh tiles of a patch wait until all are there."""
        return self.structures / f".{name}"

    def _retired(self, name: str) -> Path:
        """Where those that they replace wait to be deleted."""
        return self.structures / f".{name}.retired"

    def _list(self, ids: list[str], new: list[dict]) -> list[dict]:
        """Name ``new`` in the descriptor in place of the patches ``ids``, and
        return all that it has."""
        info = self.info
        others = [patch for patch in self._patches() if patch["id"] not in ids]
        info["patches"] = others + new
        write_atomic(self.descriptor, json.dumps(info, indent=2).encode())
        return info["patches"]

    @property
    def _journal(self) -> Path:
        return self.root / _JOURNAL

    def _settle(self) -> None:
        """Finish an install that was stopped, or take its site out where its
        tiles are part old and part new."""
        if not self._journal.exists():
            return
        state = json.loads(self._journal.read_text())
        listed = [patch for patch in self._patches() if patch["id"] in state["ids"]]
        if listed != state["new"]:
            state |= {"old": state["old"] + state["new"], "new": [], GROUND: None}
        self._show(state)

    def _show(self, state: dict) -> None:
        """List the new patches, whose tiles are in place, and let the old go.
        Once they are listed, a stop here is finished by the next run."""
        ids, old, new = state["ids"], state["old"], state["new"]
        listed = self._list(ids, new)
        for quarter in QUARTERS:
            root = frame(self.root, quarter)
            for chart in ("", *CAP_FOLDERS):
                _draw(
                    root / chart,
                    *(
                        [patch for patch in group if patch.get("cap", "") == chart]
                        for group in (listed, old + new)
                    ),
                )
            for name in _names(old) - _names(new):
                (root / name).unlink(missing_ok=True)
        self.heights.settle(ids, state[GROUND])
        standing = {patch["id"] for patch in new if STRUCTURES in patch}
        for name in ids:
            _discard(self._aside(name))
            _discard(self._retired(name))
            if name not in standing:
                _discard(self.structures / name)
        self._journal.unlink()
        log.info("%s: %s", ", ".join(ids), "served" if new else "taken out")


def _discard(folder: Path) -> None:
    """Delete a folder that no patch lists. One that cannot go takes only
    space, so it stops nothing."""
    if not folder.exists():
        return
    try:
        shutil.rmtree(folder)
    except OSError as error:
        log.warning("%s is not deleted: %s", folder, error)


def _copy(source: Path, target: Path) -> None:
    """Copy a tile so that a reader never sees half of it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".partial")
    shutil.copyfile(source, part)
    part.replace(target)


def _ranges(patch: dict, level: int) -> list[tuple[int, int, int]]:
    """The tiles of a patch at one of its levels: row, first and last column."""
    top, at = patch["y"][0], patch["max_level"]
    if rows := patch.get("rows"):
        top >>= at - rows["level"]
        at = rows["level"]
        spans = {top + index: (a, b) for index, (a, b) in enumerate(rows["x"])}
    else:
        first, last = patch["x"]
        spans = {row: (first, last) for row in range(top, patch["y"][1] + 1)}
    for _ in range(at - level):
        spans = coarser(spans)
    finer = max(level - at, 0)
    return [
        (y, a << finer, ((b + 1) << finer) - 1)
        for row, (a, b) in sorted(spans.items())
        for y in range(row << finer, (row + 1) << finer)
    ]


def _names(patches: list[dict]) -> set[Path]:
    """The tiles of ``patches``, in the directory of a frame."""
    return {
        Path(patch.get("cap", ""), str(level), str(x), f"{y}.webp")
        for patch in patches
        for level in range(
            patch.get("min_level", WIDE_LEVELS[0]), patch["max_level"] + 1
        )
        for y, first, last in _ranges(patch, level)
        for x in range(first, last + 1)
    }


def _draw(root: Path, patches: list[dict], touched: list[dict]) -> None:
    """Make the tiles of a chart, in ``root``, under ``touched`` again, from
    the pyramid's own and the first level of every wide patch on them."""
    first = WIDE_LEVELS[0]
    wide = [patch for patch in patches if patch["max_level"] == WIDE_LEVELS[1]]
    for level in range(first - 1, first - 1 - MAP_LEVELS, -1):
        shift = first - level
        side = TILE >> shift
        names = {
            (x >> shift, y >> shift)
            for patch in touched
            if patch["max_level"] == WIDE_LEVELS[1]
            for y, x0, x1 in _ranges(patch, first)
            for x in range(x0, x1 + 1)
        }
        for x, y in sorted(names):
            own = own_tile(root, level, x, y)
            # A tile that the pyramid leaves out is open ocean here too.
            if not own.exists():
                continue
            pixels = _tile(own).copy()
            drawn = False
            for patch in wide:
                for row, x0, x1 in _ranges(patch, first):
                    if row >> shift != y:
                        continue
                    for column in range(x0, x1 + 1):
                        if column >> shift != x:
                            continue
                        tile = _tile(root / str(first) / str(column) / f"{row}.webp")
                        top, left = (
                            (row % (1 << shift)) * side,
                            (column % (1 << shift)) * side,
                        )
                        pixels[top : top + side, left : left + side] = np.rint(
                            shrunk(tile, (side, side))
                        )
                        drawn = True
            name = Path(str(level), str(x), f"{y}.webp")
            shown, aside = root / name, root / _OWN_DIR / name
            if not drawn:
                if aside.exists():
                    aside.replace(shown)
                continue
            if not aside.exists():
                _copy(shown, aside)
            save_tile(root, level, x, y, pixels)
