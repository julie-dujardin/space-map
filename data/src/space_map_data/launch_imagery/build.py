"""Build the two patches of a site, for each quarter of the pyramid."""

import itertools
import json
import logging
import multiprocessing
import shutil
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

from space_map_data.ingest.providers.textures.earth_quarterly import QUARTERS
from space_map_data.ingest.providers.textures.tiles import signature_version
from space_map_data.utils.paths import CACHE_DIR

from . import ground, photo, relief, water
from .cut import Cutter, discard
from .grid import (
    Box,
    blur,
    enlarged,
    shrunk,
    to_linear,
    to_srgb,
)
from .served import GROUND, STRUCTURES, Served, frame, save_tile
from .sites import (
    BLOCK_LEVEL,
    MAP_LEVELS,
    WIDE_LEVELS,
    WORK_LEVEL,
    ImagerySite,
    coarser,
)
from .sources import INFRARED, Sources, moved
from .store import Store
from .structures import buildings, pack, tiles
from .structures.credits import ground_credit, photo_attribution, structure_credits
from .structures.site import Site
from .structures.upright import straighten

log = logging.getLogger(__name__)

BUILD_DIR = CACHE_DIR / "launch-sites"
# The tiles of each block of a photo as they were last cut.
KEPT_DIR = CACHE_DIR / "launch-site-blocks"
# Bumped when a change to the build changes the bytes of the tiles. Without it,
# a change to the cut goes on serving the kept ones.
_RECIPE = 2
# The same for the sites with structures alone.
_STRUCTURES_RECIPE = 7
# The same for the sites whose photo has another under it.
_GAPS_RECIPE = 1
# The same for the sites with lidar.
_LIDAR_RECIPE = 1
# The same for the sites where a part of a building is a known dome.
_DOMED_PART_RECIPE = 1
# The same for the sites where the lidar has roofs as ground.
_MISTAKEN_RECIPE = 1
# The same for the sites where a building has more than one radome.
_SHARED_RADOMES_RECIPE = 1
# Processes that cut tiles, of 2.2 GB each.
_WORKERS = 3
# Windows of structures at a time, of 3.5 GB each.
_WINDOWS = 2
_SENTINEL_M = 10
_EQUATOR_M = 40_075_017
# What a configuration has said since the first sites were built. Where one says
# nothing of it, its site keeps its version.
_LATER = {
    "structures",
    "others",
    "host",
    "ground",
    "beside",
    "near_km",
    "shown",
    "lava",
    "cliffs",
    "cloudy",
    "older_lidar",
    "day",
    "orbit",
    "leans",
    "split",
    "crowns",
    "shadows",
    "heights",
    "moved",
    "traced",
    "annexed",
    "wooded",
    "tree_m",
    "steady",
    "rebuilt",
    "gsi",
    "bdtopo",
    "parts",
    "by_eye",
    "canopy_off",
    "place",
    "tank",
    "pillar",
    "east_west",
    "alive",
    "fitted",
    "hilly",
    "domes",
    "domes_km",
    "solar_telescopes",
    "cones",
    "pictured",
    "tip",
    "stood",
    "cross",
    "unmapped_domes",
    "unmapped_buildings",
    "wall",
    "turn",
    "alone",
    "raised",
    "radomes",
    "dark",
    "saved",
    "mistaken",
    "narrow",
    "joined",
    "overgrown",
}


def refresh() -> None:
    """Build and serve each site that the map lacks or shows out of date, and
    take out those that are gone from the list."""
    served = Served()
    if not served.descriptor.exists():
        return
    try:
        sites = served.sites()
    except FileNotFoundError as error:
        log.warning("no sites without GCAT's pads: %s", error)
        return
    served.keep(sites)
    hosts = {site.slug: site for site in sites}
    pictured = {site.slug for site in sites if site.photo}
    for folder in KEPT_DIR.glob("*"):
        if folder.is_dir() and folder.name not in pictured:
            discard(folder)
    for site in sites:
        try:
            if site.host and not served.version(hosts[site.host]):
                log.warning("%s: not built, as %s is not", site.slug, site.host)
                continue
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
            "site": asdict(site, dict_factory=_said),
            "files": self.sources.signature(),
        }
        if site.structures:
            signature["structures"] = _STRUCTURES_RECIPE
            if site.structures.lidar:
                signature["lidar"] = _LIDAR_RECIPE
                signature["relief"] = served.heights.signature
            if site.structures.domed_parts:
                signature["domed_parts"] = _DOMED_PART_RECIPE
            if site.structures.mistaken:
                signature["mistaken"] = _MISTAKEN_RECIPE
            if site.structures.shared_radomes:
                signature["shared_radomes"] = _SHARED_RADOMES_RECIPE
        if site.others:
            signature["gaps"] = _GAPS_RECIPE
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
        heights: dict = {}
        if self.standing:
            # What can fail on a new download or on another machine does so
            # before the hours of work.
            self.sources.check_grid()
            pack.check()
            buildings.check(self.standing)
            files = self.sources.structures
            extra = {
                "attribution": photo_attribution(files, self.site),
                STRUCTURES: {"credits": structure_credits(files, self.site)},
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
            self._seam()
            for quarter in QUARTERS:
                self._join(quarter)
            if self.standing:
                if self.standing.structures.lidar:
                    heights = {GROUND: self._relief(self.standing)}
                extra[STRUCTURES] |= tiles.cut(self.standing, self.out / STRUCTURES)
        self._water()
        wide: Counter[tuple[int, str]] = Counter()
        fine: Counter[tuple[int, str]] = Counter()
        if self.site.photo:
            fine += self._cut_photo(workers)
        for quarter in QUARTERS:
            if not self.site.host:
                wide += self._cut_wide(quarter)
            log.info("%s %s: cut", self.site.slug, quarter)
        site = {
            "pyramid": self.served.info["version"],
            "patches": self._patches(wide, fine, extra),
            **heights,
        }
        done.write_text(json.dumps(site, indent=2))
        shutil.rmtree(self.store.folder)

    def _ground(self, quarter: str) -> np.ndarray:
        def make() -> np.ndarray:
            served = self.served.read(quarter, self.wide.at(9))
            seasons = {name: self.sources.sentinel(name) for name in QUARTERS}
            log.info("%s %s: ground", self.site.slug, quarter)
            return ground.ground(
                seasons,
                quarter,
                self.sources.sea,
                served,
                self.wide,
                cliffs=self.site.cliffs,
                beside=self.sources.plan.beside,
            )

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
        """The photo at the work level, moved onto Sentinel-2, and under it the
        one that fills its gaps."""
        if self._has_gaps:
            self._moved_photo(self.sources.shore, "older-")
        self._moved_photo(self.sources, "")
        name = "older-shift" if self._has_gaps else "shift"
        self.store.keep("shore-shift", self.store.get(name))

    @property
    def _has_gaps(self) -> bool:
        """Whether another photo shows where the first has no data."""
        return self.sources.shore != self.sources

    def _moved_photo(self, sources: Sources, kind: str) -> None:
        """Keep the photo of ``sources`` under names that start with ``kind``."""
        if self.store.path(f"{kind}photo").exists():
            return
        box = self.sources.blocks.box
        # The photo as it was taken says how far: a changed building must not
        # move the whole photo.
        colours, seen = _shrunk_photo(replace(sources, upright=None))
        moves = []
        for quarter in QUARTERS:
            base = enlarged(self._ground(quarter), self.wide, box)
            move = photo.offset(colours, seen > 0, base, box)
            if move is None:
                log.info("%s %s: not like the photo", self.site.slug, quarter)
                continue
            moves.append(move)
            log.info(
                "%s %s: photo off by %.1f m east, %.1f m south",
                self.site.slug,
                quarter,
                move[0] * box.metres * box.shrink,
                move[1] * box.metres,
            )
        if not moves:
            raise ValueError("no part of the photo is like the ground of any quarter")
        # One move for the year, in whole pixels of the photo.
        scale = self._scale(box.level)
        shift = np.rint(np.median(moves, 0) * scale).astype(np.int32)
        self.store.keep(f"{kind}shift", shift)
        east, south = (float(v) / scale for v in shift)
        if sources.upright:
            del colours
            colours, _ = _shrunk_photo(sources)
        colours = moved(colours, east, south, cv2.INTER_CUBIC)
        seen = moved(seen, east, south, cv2.INTER_NEAREST)
        if self._has_gaps:
            # One pixel without data is no gap, but the photo would soften over
            # hundreds of metres around it.
            seen = cv2.morphologyEx(seen, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        self.store.keep(f"{kind}seen", cv2.erode(seen, np.ones((5, 5))) > 0)
        self.store.keep(f"{kind}photo", np.clip(colours, 0, 255).astype(np.float16))

    def _scale(self, level: int) -> int:
        """Pixels of the photo for one of ``level``."""
        return 1 << (self.sources.photo.level - level)

    def _relief(self, standing: Site) -> dict:
        """Build the ground of the lidar under the photo, for the meshes to stand
        on, and return its patch of the height pyramid."""
        blocks = sorted(standing.surveyed)
        box, metres = relief.raster(
            self.wide, blocks, (standing.cells(block)[1] for block in blocks)
        )
        east, south = self.store.get("shift")
        step = self.wide.at(self.sources.photo.level).step
        heights, out = self.served.heights, self.out / GROUND
        patch = {
            "id": self.site.slug,
            "name": self.site.name,
            **ground_credit(self.sources.structures),
            "version": self.version,
            "blocks": blocks,
            **heights.build(
                self.site.slug,
                metres,
                box,
                (east * step, -south * step),
                out,
            ),
        }
        drawn, metres = heights.drawn(out, patch)
        self.store.keep("relief", metres)
        self.store.keep(
            "relief-box",
            np.array([drawn.level, drawn.x0, drawn.y0, drawn.x1, drawn.y1]),
        )
        log.info("%s: ground of the lidar", self.site.slug)
        return patch

    def _photo(self, quarter: str) -> None:
        """The photo in the colours of ``quarter``, and what it costs to cut it."""
        if self.store.path(f"cut-{quarter}").exists():
            return
        box = self.sources.blocks.box
        base = enlarged(self._ground(quarter), self.wide, box)
        colours, seen = self._matched("", base)
        if self._has_gaps:
            older, _ = self._matched("older-", base)
            # Not by a seam: around it a photo softens into Sentinel-2, and these
            # two are as sharp.
            sharp = np.ones(box.shape, np.float32)
            colours = photo.join(colours, older, seen, sharp, box)
        self.store.keep(f"matched-{quarter}", colours.astype(np.float16))
        wet = ground.is_water(
            self.sources.sentinel(quarter), self.sources.sentinel(quarter, INFRARED)
        )
        wet = enlarged(wet.astype(np.float32), self.wide, box) > 0.5
        self.store.keep(
            f"cut-{quarter}", photo.cut_cost(colours, base, wet, box.metres)
        )
        log.info("%s %s: photo matched", self.site.slug, quarter)

    def _seam(self) -> None:
        """Find the edge of the photo: one for the year, as the trees and the buildings
        end there too."""

        def make() -> np.ndarray:
            box = self.sources.blocks.box
            may, must = (
                enlarged(mask.astype(np.float32), self.wide.at(9), box) > 0.5
                for mask in self.sources.plan.footprint(self.sources.sea)
            )
            seen = np.asarray(self.store.get("seen"))
            if self._has_gaps:
                seen = seen | self.store.get("older-seen")
            costs = np.mean([self.store.get(f"cut-{q}") for q in QUARTERS], 0)
            return photo.seam(costs, must, may & seen, box).astype(np.float16)

        self.store.made("depth", make)

    def _join(self, quarter: str) -> None:
        """The photo over the ground of ``quarter``."""

        def make() -> np.ndarray:
            box = self.sources.blocks.box
            base = enlarged(self._ground(quarter), self.wide, box)
            colours = np.asarray(self.store.get(f"matched-{quarter}"), np.float32)
            depth = np.asarray(self.store.get("depth"), np.float32)
            joined = photo.join(colours, base, depth > 0, depth, box)
            return joined.astype(np.float16)

        self.store.made(f"joined-{quarter}", make)
        log.info("%s %s: photo joined", self.site.slug, quarter)

    def _matched(self, kind: str, base: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """A photo of `_moved_photo` in the colours of ``base``, and where it has
        data."""
        box = self.sources.blocks.box
        seen = np.asarray(self.store.get(f"{kind}seen"))
        loose = enlarged(self._loose(), self.wide, box).clip(0, 1)
        picture = np.asarray(self.store.get(f"{kind}photo"), np.float32)
        return photo.match(picture, seen, base, loose, box), seen

    def _water(self) -> None:
        if not all(self.store.path(f"water-{q}").exists() for q in QUARTERS):
            masks = water.season_masks(
                {q: self.sources.sentinel(q) for q in QUARTERS},
                {q: self.sources.sentinel(q, INFRARED) for q in QUARTERS},
                self._year(),
                self.sources.sea,
                {q: self.served.read(q, self.wide.at(9))[..., 3] for q in QUARTERS},
                self.wide,
                lava=self.site.lava,
                beside=self.sources.plan.beside,
            )
            for quarter, mask in masks.items():
                self.store.keep(f"water-{quarter}", mask)
        if self.site.photo:
            self.store.made("levels", self._infrared_levels)
        log.info("%s: water masks", self.site.slug)

    def _infrared_levels(self) -> np.ndarray:
        # The photo as it was taken. Each level is a mean over kilometres, so a
        # changed building would change the tiles of every block.
        sources = replace(self.sources, upright=None)
        blocks = self.sources.blocks
        box = blocks.box.at(self.wide.level)
        infrared = np.zeros(box.shape, np.float32)
        seen = np.zeros(box.shape, bool)
        east, south = self.store.get("shore-shift")
        for column, row in blocks.all:
            tile = box.of_tiles(BLOCK_LEVEL, column, row, column, row)
            part = tile.at(box.level)
            values, has = sources.read_moved_infrared(
                tile.at(sources.photo.edge_level), east, south
            )
            infrared[part.within(box)] = shrunk(values, part.shape)
            seen[part.within(box)] = shrunk(has, part.shape) > 0.99
        masks = [
            self.store.get(f"water-{quarter}")[box.within(self.wide)]
            for quarter in QUARTERS
            if quarter.endswith(sources.shore.photo.seasons)
        ]
        mask = np.mean(masks, 0)
        return water.infrared_levels(infrared, seen, mask / 255, box).astype(np.float16)

    def _cut_photo(self, workers: int) -> Counter[tuple[int, str]]:
        box = self.sources.blocks.box
        for quarter in QUARTERS:
            # Each block writes its part, and the levels above read it whole.
            mask = np.lib.format.open_memmap(
                self.store.path(f"fine-water-{quarter}"), "w+", np.uint8, box.shape
            )
            wide = self.store.get(f"water-{quarter}")
            mask[:] = enlarged(wide, self.wide, box).clip(0, 255)
            mask.flush()
        kept = KEPT_DIR / self.site.slug
        kept.mkdir(parents=True, exist_ok=True)
        before = {folder.name for folder in kept.iterdir()}
        cut = Cutter(self.sources, self.store, self.out, kept, _RECIPE)
        counts: Counter[tuple[int, str]] = Counter()
        used: Counter[str] = Counter()
        # A fork takes a copy of the locks of OpenCV's threads, and waits on them.
        with ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            for part, names in pool.map(cut, self.sources.blocks.all):
                counts += part
                used.update(names)
        # Listed again: a cut can have used up what a stopped one left.
        for folder in list(kept.iterdir()):
            if folder.name not in used:
                discard(folder)
        log.info(
            "%s: %d of %d blocks, one for each quarter, were cut before",
            self.site.slug,
            sum(count for name, count in used.items() if name in before),
            used.total(),
        )
        for quarter in QUARTERS:
            counts += self._cut_coarse(quarter)
        return counts

    def _cut_coarse(self, quarter: str) -> Counter[tuple[int, str]]:
        """The levels of the photo that are coarser than a block."""
        box = self.sources.blocks.box
        picture = np.dstack(
            [
                np.asarray(self.store.get(name), np.float32)
                for name in (f"joined-{quarter}", f"fine-water-{quarter}")
            ]
        )
        counts: Counter[tuple[int, str]] = Counter()
        spans = self.sources.blocks.spans
        root = frame(self.out, quarter, box.chart)
        for level in range(WORK_LEVEL, self.site.first_level - 1, -1):
            spans = coarser(spans)
            own = box.at(level)
            for y, (first, last) in spans.items():
                for x in range(first, last + 1):
                    tile = picture[own.of_tiles(level, x, y, x, y).within(own)]
                    counts += _saved(root, level, x, y, tile)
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
            own, up = self.wide.at(level), level - first
            for row, (left, right) in self.sources.plan.rows.items():
                for y, x in itertools.product(
                    range(row << up, (row + 1) << up),
                    range(left << up, (right + 1) << up),
                ):
                    tile = picture[own.of_tiles(level, x, y, x, y).within(own)]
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

        def around(level: int, spans: dict[int, tuple[int, int]]) -> tuple[Box, dict]:
            """The rectangle of a patch that does not fill it, and its rows."""
            left, right = zip(*spans.values(), strict=True)
            box = self.wide.of_tiles(
                level, min(left), min(spans), max(right), max(spans)
            )
            rows = {"level": level, "x": [list(span) for span in spans.values()]}
            return box, {"rows": rows}

        def patch(box: Box, level: int, counts: Counter, metres: float) -> dict:
            x0, y0, x1, y1 = box.at(level).tiles()
            edges = zip(("west", "south", "east", "north"), box.edges, strict=True)
            return {
                "version": self.version,
                **({"cap": box.chart} if box.chart else {}),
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
        patches = []
        if not self.site.host:
            box, rows = self.wide, {}
            if self.site.beside:
                box, rows = around(WIDE_LEVELS[0], self.sources.plan.rows)
            patches.append(
                {
                    "id": self.site.wide_id,
                    "name": self.site.name,
                    "source": info["source"],
                    "organisation": info["organisation"],
                    "attribution": "Contains modified Copernicus Sentinel data "
                    f"{'–'.join(years)}.",
                    "map_levels": MAP_LEVELS,
                    **patch(box, WIDE_LEVELS[1], wide, _SENTINEL_M),
                    **rows,
                }
            )
        picture = self.site.photo
        if picture:
            box, rows = around(BLOCK_LEVEL, self.sources.blocks.spans)
            patches.append(
                {
                    "id": self.site.slug,
                    "name": self.site.name,
                    "source": picture.source,
                    "organisation": picture.organisation,
                    "license": picture.license,
                    "attribution": picture.attribution,
                    "min_level": self.site.first_level,
                    **patch(box, picture.level, fine, picture.metres),
                    **rows,
                    **extra,
                }
            )
        return patches


def _said(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """The fields of a configuration, without those of ``_LATER`` that are
    empty."""
    return {name: value for name, value in pairs if value or name not in _LATER}


def _shrunk_photo(sources: Sources) -> tuple[np.ndarray, np.ndarray]:
    """The colours of the photo at the work level, and where it has data."""
    box = sources.blocks.box
    colours = np.zeros((*box.shape, 3), np.float32)
    seen = np.zeros(box.shape, np.uint8)
    for column, row in sources.blocks.all:
        values = sources.block(column, row)
        block = box.of_tiles(BLOCK_LEVEL, column, row, column, row).at(box.level)
        part = block.within(box)
        has = values[..., 3] > 0
        colours[part] = to_srgb(shrunk(to_linear(values[..., :3]), block.shape))
        seen[part] = shrunk(has, block.shape) > 0.99
    return colours, seen


def _saved(
    root: Path, level: int, x: int, y: int, pixels: np.ndarray
) -> Counter[tuple[int, str]]:
    size = save_tile(root, level, x, y, pixels)
    return Counter({(level, "tiles"): 1, (level, "size_bytes"): size})
