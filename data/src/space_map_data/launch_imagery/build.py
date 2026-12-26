"""Build the two patches of a site, for each quarter of the pyramid."""

import json
import logging
import multiprocessing
import shutil
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import cv2
import numpy as np

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.ingest.providers.textures.tiles import signature_version
from space_map_data.utils.paths import CACHE_DIR

from . import ground, photo, water
from .grid import (
    TILE,
    Box,
    blur,
    enlarged,
    shrunk,
    smooth,
    to_linear,
    to_srgb,
)
from .served import STRUCTURES, Served, frame, save_tile
from .sites import (
    BLOCK_LEVEL,
    MAP_LEVELS,
    PHOTO_LEVEL,
    WIDE_LEVELS,
    WORK_LEVEL,
    ImagerySite,
    coarser,
)
from .sources import INFRARED, Sources, moved
from .store import Store
from .structures import buildings, pack, tiles
from .structures.credits import photo_attribution, structure_credits
from .structures.site import Site
from .structures.upright import straighten

log = logging.getLogger(__name__)

BUILD_DIR = CACHE_DIR / "launch-sites"
# Bumped when a change to the build changes the bytes of the tiles.
_RECIPE = 2
# The same for the sites with structures alone.
_STRUCTURES_RECIPE = 4
# Processes that cut tiles, of 1.6 GB each.
_WORKERS = 3
# Windows of structures at a time, of 3.5 GB each.
_WINDOWS = 2
# Light added to both sides of a ratio, so that black is not noise.
_FLOOR = 0.01
_SENTINEL_M = 10
_EQUATOR_M = 40_075_017


def refresh() -> None:
    """Build and serve each launch site that the map lacks or shows out of
    date, and take out those that are gone from the list."""
    served = Served()
    if not served.descriptor.exists():
        return
    try:
        sites = served.sites()
    except FileNotFoundError as error:
        log.warning("no launch sites without GCAT's pads: %s", error)
        return
    served.keep(sites)
    for site in sites:
        try:
            builder = SiteBuilder(site, served)
            if served.version(site) != builder.version:
                if not builder.sources.complete:
                    log.warning("%s: not downloaded, so not built", site.slug)
                    continue
                builder.build(_WORKERS)
                served.install(builder.out, site)
            # What stopped runs left.
            shutil.rmtree(builder.out.parent, ignore_errors=True)
        except Exception:
            # The other sites, and the rest of the ingest, do not need it.
            log.exception("%s: not built", site.slug)


class SiteBuilder:
    def __init__(self, site: ImagerySite, served: Served) -> None:
        self.site = site
        self.served = served
        self.sources = Sources(site)
        self.wide = self.sources.wide
        signature = {
            "recipe": _RECIPE,
            "pyramid": served.info["version"],
            "site": asdict(site),
            "files": self.sources.signature(),
        }
        if site.structures:
            signature["structures"] = _STRUCTURES_RECIPE
        else:
            # A key more would build every site again.
            del signature["site"]["structures"]
        self.version = signature_version(signature)
        self.out = BUILD_DIR / site.slug / self.version
        self.store = Store(BUILD_DIR / site.slug / f"{self.version}.work")
        self.standing = None
        if site.structures:
            self.sources = replace(self.sources, upright=self.store.folder / "upright")
            self.standing = Site(self.sources, self.store, _WINDOWS)

    def build(self, workers: int) -> None:
        """Build what is missing of the folder to install, ``out``."""
        done = self.out / "site.json"
        if done.exists():
            log.info("%s %s is already built", self.site.slug, self.version)
            return
        extra: dict = {}
        if self.standing:
            # What can fail on a new download or on another machine does so
            # before the hours of work.
            pack.check()
            buildings.check(self.standing)
            files, picture = self.sources.structures, self.sources.photo
            extra = {
                "attribution": photo_attribution(files, picture),
                STRUCTURES: {"credits": structure_credits(files, picture)},
            }
        self.store.folder.mkdir(parents=True, exist_ok=True)
        for quarter in QUARTERS:
            self._ground(quarter)
        if self.standing:
            straighten(self.standing)
        if self.site.photo:
            self._overview()
            for quarter in QUARTERS:
                self._photo(quarter)
            if self.standing:
                extra[STRUCTURES] |= tiles.cut(self.standing, self.out / STRUCTURES)
        self._water()
        wide: Counter[tuple[int, str]] = Counter()
        fine: Counter[tuple[int, str]] = Counter()
        for quarter in QUARTERS:
            if self.site.photo:
                fine += self._cut_photo(quarter, workers)
            wide += self._cut_wide(quarter)
            log.info("%s %s: cut", self.site.slug, quarter)
        site = {
            "pyramid": self.served.info["version"],
            "patches": self._patches(wide, fine, extra),
        }
        done.write_text(json.dumps(site, indent=2))
        shutil.rmtree(self.store.folder)

    def _ground(self, quarter: str) -> np.ndarray:
        def make() -> np.ndarray:
            served = self.served.read(quarter, self.wide.at(9))
            seasons = {name: self.sources.sentinel(name) for name in QUARTERS}
            log.info("%s %s: ground", self.site.slug, quarter)
            return ground.ground(seasons, quarter, self.sources.sea, served, self.wide)

        return self.store.made(f"ground-{quarter}", make)

    def _year(self) -> np.ndarray:
        return self.store.made(
            "brightness",
            lambda: ground.brightness(
                {q: self._ground(q) for q in QUARTERS}, ground.can_snow(self.wide)
            ),
        )

    def _loose(self) -> np.ndarray:
        """How far the photo may follow Sentinel-2: freely on lasting water
        and in the wild, where its glint and wet marsh must not stay."""

        def make() -> np.ndarray:
            seasons = {
                q: ground.is_water(
                    self.sources.sentinel(q), self.sources.sentinel(q, INFRARED)
                )
                for q in QUARTERS
            }
            wet = water.lasting(seasons, 0)
            built = water.near_built(self._year(), wet, self.wide)
            soft = blur(wet.astype(np.float32), 8 / self.wide.metres)
            return np.maximum(1 - built, soft).astype(np.float16)

        return self.store.made("loose", make)

    def _overview(self) -> None:
        """The photo at the work level, moved onto Sentinel-2."""
        if self.store.path("photo").exists():
            return
        box = self.sources.blocks.box
        colours = np.zeros((*box.shape, 3), np.float32)
        seen = np.zeros(box.shape, np.uint8)
        for column, row in self.sources.blocks.all:
            values = self.sources.block(column, row)
            block = Box.of_tiles(BLOCK_LEVEL, column, row, column, row).at(box.level)
            part = block.within(box)
            has = values[..., 3] > 0
            colours[part] = to_srgb(shrunk(to_linear(values[..., :3]), block.shape))
            seen[part] = shrunk(has, block.shape) > 0.99
        moves = []
        for quarter in QUARTERS:
            base = enlarged(self._ground(quarter), self.wide, box)
            moves.append(photo.offset(colours, seen > 0, base, box))
            log.info(
                "%s %s: photo off by %.1f m east, %.1f m south",
                self.site.slug,
                quarter,
                moves[-1][0] * box.metres * box.shrink,
                moves[-1][1] * box.metres,
            )
        # One move for the year, in whole pixels of the photo.
        scale = self._scale(box.level)
        shift = np.rint(np.median(moves, 0) * scale).astype(np.int32)
        self.store.keep("shift", shift)
        east, south = (float(v) / scale for v in shift)
        colours = moved(colours, east, south, cv2.INTER_CUBIC)
        seen = moved(seen, east, south, cv2.INTER_NEAREST)
        self.store.keep("seen", cv2.erode(seen, np.ones((5, 5))) > 0)
        self.store.keep("photo", np.clip(colours, 0, 255).astype(np.float16))

    def _scale(self, level: int) -> int:
        """Pixels of the photo for one of ``level``."""
        return 1 << (self.sources.photo.level - level)

    def _photo(self, quarter: str) -> None:
        """The photo in the colours of ``quarter``, and joined to its ground."""
        if self.store.path(f"depth-{quarter}").exists():
            return
        box = self.sources.blocks.box
        base = enlarged(self._ground(quarter), self.wide, box)
        seen = np.asarray(self.store.get("seen"))
        loose = enlarged(self._loose(), self.wide, box).clip(0, 1)
        picture = np.asarray(self.store.get("photo"), np.float32)
        colours = photo.match(picture, seen, base, loose, box)
        del picture, loose
        self.store.keep(f"matched-{quarter}", colours.astype(np.float16))
        coarse = self.wide.at(9)
        may, must = (
            enlarged(mask.astype(np.float32), coarse, box) > 0.5
            for mask in self.sources.plan.footprint(self.sources.sea)
        )
        wet = ground.is_water(
            self.sources.sentinel(quarter), self.sources.sentinel(quarter, INFRARED)
        )
        wet = enlarged(wet.astype(np.float32), self.wide, box) > 0.5
        shown, depth = photo.seam(colours, base, must, may & seen, wet, box)
        joined = photo.join(colours, base, shown, depth, box)
        self.store.keep(f"joined-{quarter}", joined.astype(np.float16))
        self.store.keep(f"depth-{quarter}", depth.astype(np.float16))
        log.info("%s %s: photo matched and joined", self.site.slug, quarter)

    def _water(self) -> None:
        if not all(self.store.path(f"water-{q}").exists() for q in QUARTERS):
            masks = water.season_masks(
                {q: self.sources.sentinel(q) for q in QUARTERS},
                {q: self.sources.sentinel(q, INFRARED) for q in QUARTERS},
                self._year(),
                self.sources.sea,
                {q: self.served.read(q, self.wide.at(9))[..., 3] for q in QUARTERS},
                self.wide,
            )
            for quarter, mask in masks.items():
                self.store.keep(f"water-{quarter}", mask)
        if self.site.photo:
            self.store.made("levels", self._infrared_levels)
        log.info("%s: water masks", self.site.slug)

    def _infrared_levels(self) -> np.ndarray:
        box = self.sources.blocks.box.at(self.wide.level)
        infrared = np.zeros(box.shape, np.float32)
        seen = np.zeros(box.shape, bool)
        east, south = self.store.get("shift")
        for column, row in self.sources.blocks.all:
            tile = Box.of_tiles(BLOCK_LEVEL, column, row, column, row)
            part = tile.at(box.level)
            values, has = _infrared(
                self.sources, tile.at(self.sources.photo.edge_level), east, south
            )
            infrared[part.within(box)] = shrunk(values, part.shape)
            seen[part.within(box)] = shrunk(has, part.shape) > 0.99
        masks = [
            self.store.get(f"water-{quarter}")[box.within(self.wide)]
            for quarter in QUARTERS
            if quarter.endswith(self.sources.photo.seasons)
        ]
        mask = np.mean(masks, 0)
        return water.infrared_levels(infrared, seen, mask / 255, box).astype(np.float16)

    def _cut_photo(self, quarter: str, workers: int) -> Counter[tuple[int, str]]:
        box = self.sources.blocks.box
        wide = self.store.get(f"water-{quarter}")
        # Each block writes its part, and the levels above read it whole.
        mask = np.lib.format.open_memmap(
            self.store.path(f"fine-water-{quarter}"), "w+", np.uint8, box.shape
        )
        mask[:] = enlarged(wide, self.wide, box).clip(0, 255)
        mask.flush()
        cut = partial(
            _cut_block,
            self.sources,
            self.store,
            self.wide,
            box,
            quarter,
            frame(self.out, quarter),
        )
        counts: Counter[tuple[int, str]] = Counter()
        # A fork takes a copy of the locks of OpenCV's threads, and waits on them.
        with ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            for part in pool.map(cut, self.sources.blocks.all):
                counts += part
        # The levels that are coarser than a block.
        picture = np.dstack(
            [
                np.asarray(self.store.get(f"joined-{quarter}"), np.float32),
                np.asarray(mask, np.float32),
            ]
        )
        spans = self.sources.blocks.spans
        for level in range(WORK_LEVEL, PHOTO_LEVEL - 1, -1):
            spans = coarser(spans)
            own = box.at(level)
            for y, (first, last) in spans.items():
                for x in range(first, last + 1):
                    tile = picture[Box.of_tiles(level, x, y, x, y).within(own)]
                    counts += _saved(frame(self.out, quarter), level, x, y, tile)
            picture = shrunk(picture, own.at(level - 1).shape)
        self.store.keep(f"under-{quarter}", picture.astype(np.float16))
        return counts

    def _cut_wide(self, quarter: str) -> Counter[tuple[int, str]]:
        picture = np.dstack(
            [
                np.asarray(self._ground(quarter), np.float32),
                np.asarray(self.store.get(f"water-{quarter}"), np.float32),
            ]
        )
        if self.site.photo:
            part = self.sources.blocks.box.at(self.wide.level)
            picture[part.within(self.wide)] = self.store.get(f"under-{quarter}")
        counts: Counter[tuple[int, str]] = Counter()
        root = frame(self.out, quarter, self.wide.chart)
        first, last = WIDE_LEVELS
        for level in range(last, first - 1, -1):
            own = self.wide.at(level)
            x0, y0, x1, y1 = own.tiles()
            for y in range(y0, y1 + 1):
                for x in range(x0, x1 + 1):
                    tile = picture[Box.of_tiles(level, x, y, x, y).within(own)]
                    counts += _saved(root, level, x, y, tile)
            picture = shrunk(picture, own.at(level - 1).shape)
        return counts

    def _patches(
        self,
        wide: Counter[tuple[int, str]],
        fine: Counter[tuple[int, str]],
        extra: dict,
    ) -> list[dict]:
        """``extra`` is what the patch of the photo says of its structures."""

        def patch(box: Box, level: int, counts: Counter, metres: float) -> dict:
            x0, y0, x1, y1 = box.at(level).tiles()
            edges = zip(("west", "south", "east", "north"), box.bounds, strict=True)
            return {
                "version": self.version,
                "max_level": level,
                "x": [x0, x1],
                "y": [y0, y1],
                "full_width": round(_EQUATOR_M / metres),
                "bounds": {edge: round(value, 6) for edge, value in edges},
                "levels": [
                    {
                        "level": z,
                        "tiles": counts[z, "tiles"],
                        "size_bytes": counts[z, "size_bytes"],
                    }
                    for z in sorted({z for z, _ in counts})
                ],
                "processed_at": datetime.now(UTC).isoformat(),
            }

        info = self.served.info
        years = sorted({quarter[:4] for quarter in QUARTERS})
        patches = [
            {
                "id": self.site.wide_id,
                "name": self.site.name,
                "source": info["source"],
                "organisation": info["organisation"],
                "attribution": "Contains modified Copernicus Sentinel data "
                f"{'–'.join(years)}.",
                "map_levels": MAP_LEVELS,
                **({"cap": self.wide.chart} if self.wide.chart else {}),
                **patch(self.wide, WIDE_LEVELS[1], wide, _SENTINEL_M),
            }
        ]
        picture = self.site.photo
        if picture:
            spans = self.sources.blocks.spans
            columns = [column for span in spans.values() for column in span]
            box = Box.of_tiles(
                BLOCK_LEVEL, min(columns), min(spans), max(columns), max(spans)
            )
            patches.append(
                {
                    "id": self.site.slug,
                    "name": self.site.name,
                    "source": picture.source,
                    "organisation": picture.organisation,
                    "license": picture.license,
                    "attribution": picture.attribution,
                    "min_level": PHOTO_LEVEL,
                    **patch(box, picture.level, fine, picture.metres),
                    "rows": {
                        "level": BLOCK_LEVEL,
                        "x": [list(span) for span in spans.values()],
                    },
                    **extra,
                }
            )
        return patches


def _saved(
    root: Path, level: int, x: int, y: int, pixels: np.ndarray
) -> Counter[tuple[int, str]]:
    size = save_tile(root, level, x, y, pixels)
    return Counter({(level, "tiles"): 1, (level, "size_bytes"): size})


def _infrared(
    sources: Sources, box: Box, east: int, south: int
) -> tuple[np.ndarray, np.ndarray]:
    """The photo's infrared on ``box``, moved onto Sentinel-2."""
    scale, pad = 1 << (sources.photo.level - box.level), 8
    values, seen = sources.read_infrared(box.grown(pad))
    values = moved(values, east / scale, south / scale, cv2.INTER_LINEAR)
    has = moved(seen.astype(np.uint8), east / scale, south / scale, cv2.INTER_NEAREST)
    inner = slice(pad, -pad)
    return values[inner, inner], has[inner, inner] > 0


def _cut_block(
    sources: Sources,
    store: Store,
    wide: Box,
    work: Box,
    quarter: str,
    root: Path,
    block: tuple[int, int],
) -> Counter[tuple[int, str]]:
    """The tiles of one block: the photo's own detail on what was matched at
    the work level."""
    cv2.setNumThreads(1)
    column, row = block
    tile = Box.of_tiles(BLOCK_LEVEL, column, row, column, row)
    box = tile.at(sources.photo.level)
    joined, matched, depth = (
        store.get(f"{name}-{quarter}") for name in ("joined", "matched", "depth")
    )
    mask = store.get(f"water-{quarter}")
    colours = enlarged(joined, work, box)
    wet = enlarged(mask, wide, box).clip(0, 255)
    inside = enlarged(depth, work, box)
    if (inside > 0).any():
        east, south = (int(v) for v in store.get("shift"))
        there = Box(
            box.level, box.x0 - east, box.y0 - south, box.x1 - east, box.y1 - south
        )
        picture, seen = sources.read_photo(there)
        light = to_linear(picture)
        here = tile.at(work.level)
        wanted = to_linear(np.asarray(matched[here.within(work)], np.float32))
        gain = (wanted + _FLOOR) / (shrunk(light, here.shape) + _FLOOR)
        gain = cv2.resize(
            blur(np.clip(gain, 0.05, 8), 0.7),
            box.shape[::-1],
            interpolation=cv2.INTER_LINEAR,
        )
        fine = to_srgb((light + _FLOOR) * gain - _FLOOR)
        share = smooth(np.clip(inside, 0, 1)) * seen
        colours = colours + (fine - enlarged(matched, work, box)) * share[..., None]
        edge = tile.at(sources.photo.edge_level).grown(water.SHARP_MARGIN)
        infrared, has = _infrared(sources, edge, east, south)
        sharp = water.sharpened(
            mask, wide, infrared, has, store.get("levels"), work.at(wide.level), edge
        )
        sharp = cv2.resize(sharp * 255, box.shape[::-1], interpolation=cv2.INTER_LINEAR)
        wet = wet + (sharp - wet) * share
    picture = np.dstack([colours, wet])
    counts: Counter[tuple[int, str]] = Counter()
    for level in range(box.level, BLOCK_LEVEL - 1, -1):
        side = 1 << (level - BLOCK_LEVEL)
        for j in range(side):
            for i in range(side):
                part = picture[j * TILE : (j + 1) * TILE, i * TILE : (i + 1) * TILE]
                counts += _saved(root, level, column * side + i, row * side + j, part)
        picture = shrunk(picture, (len(picture) // 2, len(picture) // 2))
    whole = np.load(store.path(f"fine-water-{quarter}"), mmap_mode="r+")
    part = tile.at(work.level).within(work)
    whole[part] = np.rint(picture[..., 3])
    whole.flush()
    return counts
