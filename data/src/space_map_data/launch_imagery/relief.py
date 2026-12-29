"""The ground of a site as its lidar has it: a patch of Earth's height pyramid.

The pyramid is 76 m wide in a pixel, and of the tops of the trees. The patch
keeps its broad heights and takes all that is finer from the lidar
(``PatchBuilder``). What stands on the site stands on the tiles as they are
built, which is what the renderer draws.

A tile of the first levels is wide enough for two sites. The tiles of each site
are thus kept in ``.sites/{id}/{z}/{x}/{y}.webp`` of the pyramid, and a served
tile is made from those of every site on it.
"""

import io
import json
import logging
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from space_map_data.export.sidecar_io import write_atomic
from space_map_data.ingest.providers.textures import config, patches, tiles

from .cap import RADIUS_M, CapBox, NorthCap, SouthCap
from .grid import CAP_LAT, Box
from .structures import lidar
from .structures.files import Block, block_box

log = logging.getLogger(__name__)

# The builder of a patch, by which the ingest of the textures leaves it alone.
BUILDER = "launch_imagery"
# Bumped when a change here changes the heights.
RECIPE = 1
# 4.8 m on a pixel: the floats of the renderer hold no finer grid on Earth.
LEVEL = 12
# In pixels of the pyramid. Over some 600 m the pyramid says how high the ground
# is, so that a wrong height as wide as a big dish does not stay.
_SIGMA = 8.0
# The level that the lidar is read at.
_RASTER_LEVEL = LEVEL + 1
# Metres from the last point of the ground to where the survey ends.
_REACH_M = 100
_OWN_DIR = ".sites"


def raster(
    chart: Box, blocks: Sequence[Block], lows: Iterable[np.ndarray]
) -> tuple[Box, np.ndarray]:
    """Metres over the sea of the ground on ``blocks`` of a chart, and where that is: NaN
    past the survey. ``lows`` are the lowest points of the ground on each block
    (`lidar.cells`), of a finer level."""
    boxes = [block_box(chart, block, _RASTER_LEVEL) for block in blocks]
    whole = type(boxes[0])(
        _RASTER_LEVEL,
        min(box.x0 for box in boxes),
        min(box.y0 for box in boxes),
        max(box.x1 for box in boxes),
        max(box.y1 for box in boxes),
    )
    ground = np.full(whole.shape, np.inf, np.float32)
    surveyed = np.zeros(whole.shape, bool)
    for box, low in zip(boxes, lows, strict=True):
        side = low.shape[0] // box.shape[0]
        cells = low.reshape(box.shape[0], side, box.shape[1], side)
        known = np.isfinite(cells)
        count = known.sum((1, 3))
        total = np.where(known, cells, 0).sum((1, 3), dtype=np.float64)
        part = box.within(whole)
        ground[part] = np.where(count > 0, total / np.maximum(count, 1), np.inf)
        surveyed[part] = True
    away = ndimage.distance_transform_edt(~np.isfinite(ground))
    # A roof or a lake can be wider, and has the survey all around it.
    inside = ndimage.binary_fill_holes(away * whole.metres <= _REACH_M)
    ground = np.where(inside & surveyed, lidar.ground(ground), np.nan)
    return whole, ground.astype(np.float32)


@dataclass(frozen=True)
class Heights:
    """Earth's height pyramid as it is served."""

    root: Path
    descriptor: Path

    @property
    def info(self) -> dict:
        return json.loads(self.descriptor.read_text())

    @property
    def signature(self) -> list:
        """What decides the heights of a patch beside its site."""
        return [RECIPE, patches.HEIGHT_RECIPE, self.info["version"]]

    def version(self, name: str) -> str | None:
        """The version of the site ``name`` whose patch is served."""
        return next((p["build"] for p in _own(self.info) if p["id"] == name), None)

    def build(
        self,
        name: str,
        ground: np.ndarray,
        box: Box,
        shift: tuple[float, float],
        out: Path,
    ) -> dict:
        """Write the tiles of a patch to ``out`` and return what the descriptor
        says of them. ``ground`` is a `raster` on ``box``, which the chart shows
        ``shift`` of its units further to the right and up."""
        info = self.info
        shutil.rmtree(out, ignore_errors=True)
        builder = patches.PatchBuilder(
            f"{name} ground",
            self.root / box.chart,
            info["max_level"],
            [_layer(ground / 1000, box, shift)],
            out / box.chart,
            _SIGMA,
            LEVEL,
            _coding(info),
        )
        # A vertex on the other side takes its heights from the other chart.
        past = [abs(lat) >= CAP_LAT for lat in (builder.south, builder.north)]
        if past != 2 * [bool(box.chart)]:
            raise ValueError(
                f"{name}: its ground is on both sides of {CAP_LAT} degrees"
            )
        stats = builder.build()
        x0, x1, y0, y1 = builder.tile_range(LEVEL)
        return {
            "builder": BUILDER,
            "pyramid": info["version"],
            **({"cap": box.chart} if box.chart else {}),
            "max_level": LEVEL,
            "map_levels": 0,
            "x": [x0, x1],
            "y": [y0, y1],
            "full_width": builder.full_width,
            "bounds": {
                edge: round(getattr(builder, edge), 6)
                for edge in ("west", "east", "south", "north")
            },
            "levels": stats.levels(info["max_level"] + 1),
            "processed_at": datetime.now(UTC).isoformat(),
        }

    def drawn(self, out: Path, patch: dict) -> tuple[Box, np.ndarray]:
        """The finest tiles of a patch in ``out``, as one: metres over the sea."""
        chart, root = _chart(patch), out / patch.get("cap", "")
        (x0, x1), (y0, y1) = patch["x"], patch["y"]
        coding = _coding(self.info)
        box = chart.of_tiles(LEVEL, x0, y0, x1, y1)
        metres = np.empty(box.shape, np.float32)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                pixels = _pixels(root / str(LEVEL) / str(x) / f"{y}.webp")
                part = chart.of_tiles(LEVEL, x, y, x, y).within(box)
                metres[part] = coding.unpack(pixels) * 1000
        return box, metres

    def check(self, patch: dict) -> None:
        """Raise where ``patch`` is not of this pyramid, or shares a tile with
        one that another builder draws alone."""
        info = self.info
        if patch["pyramid"] != info["version"]:
            raise ValueError(
                f"{patch['id']} was made from heights {patch['pyramid']}, and "
                f"{info['version']} is served: build it again"
            )
        for other in _others(info):
            if _share(info, patch, other):
                raise ValueError(
                    f"the ground of {patch['id']} shares tiles with {other['id']}"
                )

    def aside(self, name: str) -> Path:
        """Where the tiles of a patch wait until its site is served."""
        return self.root / f".patch-{name}"

    def settle(self, ids: list[str], patch: dict | None) -> None:
        """Serve ``patch``, whose tiles are `aside`, in place of the patches of
        ``ids``. One that was stopped is done again from its start."""
        if not self.descriptor.exists():
            return
        info = self.info
        own = {each["id"]: each for each in _own(info)}
        old = [own.pop(name) for name in ids if name in own]
        if patch:
            aside, kept = self.aside(patch["id"]), self._kept(patch["id"])
            if aside.exists():
                shutil.rmtree(kept, ignore_errors=True)
                kept.parent.mkdir(exist_ok=True)
                aside.rename(kept)
            own[patch["id"]] = {**patch, "build": patch["version"]}
        if old or patch:
            base, sites = info["max_level"], list(own.values())
            reach = {each["id"]: _names(base, each) for each in sites}
            changed = set[Path]().union(*(_names(base, each) for each in old))
            if patch:
                changed |= reach[patch["id"]]
            for name in sorted(changed):
                self._draw(name, [each for each in sites if name in reach[each["id"]]])
            for each in sites:
                on = [other for other in sites if _share(info, each, other)]
                each["version"] = _version(on, each)
            info["patches"] = _others(info) + sites
            if not info["patches"]:
                del info["patches"]
            write_atomic(self.descriptor, json.dumps(info, indent=2).encode())
        for name in ids:
            shutil.rmtree(self.aside(name), ignore_errors=True)
            if name not in own:
                shutil.rmtree(self._kept(name), ignore_errors=True)

    def _kept(self, name: str) -> Path:
        return self.root / _OWN_DIR / name

    def _draw(self, name: Path, sites: list[dict]) -> None:
        """Make a tile from those of the ``sites`` on it."""
        shown = self.root / name
        if not sites:
            shown.unlink(missing_ok=True)
            return
        first, *others = (self._kept(site["id"]) / name for site in sites)
        if not others:
            write_atomic(shown, first.read_bytes())
            return
        level, x, y = int(name.parts[-3]), int(name.parts[-2]), int(name.stem)
        tile = _chart(sites[0]).of_tiles(level, x, y, x, y)
        pixels = _pixels(first).copy()
        # Past its own blocks, each site has the map.
        for site, path in zip(sites[1:], others, strict=True):
            theirs = _pixels(path)
            for block in site["blocks"]:
                part = block_box(tile, tuple(block), level).overlap(tile)
                if part.x0 < part.x1 and part.y0 < part.y1:
                    pixels[part.within(tile)] = theirs[part.within(tile)]
        out = io.BytesIO()
        Image.fromarray(pixels).save(out, "webp", **config.TILE_LOSSLESS_KWARGS)
        write_atomic(shown, out.getvalue())


def _pixels(path: Path) -> np.ndarray:
    with Image.open(path) as tile:
        return np.asarray(tile.convert("RGB"))


def _own(info: dict) -> list[dict]:
    return [p for p in info.get("patches") or [] if p.get("builder") == BUILDER]


def _others(info: dict) -> list[dict]:
    return [p for p in info.get("patches") or [] if p.get("builder") != BUILDER]


def _version(sharing: list[dict], patch: dict) -> str:
    """What the URLs of its tiles have: it changes with each site on them."""
    if len(sharing) == 1:
        return patch["build"]
    return tiles.signature_version({each["id"]: each["build"] for each in sharing})


def _names(base: int, patch: dict) -> set[Path]:
    """The tiles of a patch past level ``base``."""
    (x0, x1), (y0, y1) = patch["x"], patch["y"]
    top = patch["max_level"]
    return {
        Path(patch.get("cap", ""), str(level), str(x), f"{y}.webp")
        for level in range(base + 1, top + 1)
        for x in range(x0 >> top - level, (x1 >> top - level) + 1)
        for y in range(y0 >> top - level, (y1 >> top - level) + 1)
    }


def _chart(patch: dict) -> type[Box]:
    return {"north": NorthCap, "south": SouthCap}.get(patch.get("cap", ""), Box)


def _layer(
    values: np.ndarray, box: Box, shift: tuple[float, float]
) -> tiles.Layer | tiles.PolarRegionLayer:
    """``values`` on ``box``, moved by ``shift``, as `PatchBuilder` reads them."""
    left, bottom, right, top = box.bounds
    across, up = shift
    if isinstance(box, CapBox):
        place = tiles.PolarPlacement(
            north=box.pole > 0,
            left_m=left + across,
            top_m=top + up,
            step_m=box.step,
            meridian_deg=-90,
            scale=1,
            radius_m=RADIUS_M,
        )
        polar = tiles.PolarRegion(values, place, blank=np.nan)
        return tiles.PolarRegionLayer(polar, to_values=np.asarray)
    region = tiles.Region(
        values, left + across, right + across, top + up, bottom + up, blank=np.nan
    )
    return tiles.Layer(region, tiles.Placement(), to_values=np.asarray)


def _coding(info: dict) -> tiles.HeightCoding:
    bias = info["displacement_bias_km"]
    step = info["displacement_scale_km"] / tiles.HEIGHT_LEVELS
    return tiles.HeightCoding(bias, step, bias)


def _share(info: dict, a: dict, b: dict) -> bool:
    """Whether two patches have a tile in common."""
    if a.get("cap") != b.get("cap"):
        return False
    first = (
        patches.first_range(info["max_level"], p["max_level"], p["x"], p["y"])
        for p in (a, b)
    )
    return patches.share_tiles(*first)
