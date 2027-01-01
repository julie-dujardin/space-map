"""The heights of buildings that the lidar lacks, from their shadows."""

from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING, Self

import cv2
import numpy as np
import shapely
from rasterio.features import rasterize
from scipy import ndimage

from ..grid import Box, blur, grey, shrunk
from .shade import LEAST_M, covered, log_light

if TYPE_CHECKING:
    from .survey import Survey

# Metres of the tallest building to look for, and the step of the heights.
_MOST_M, _STEP_M = 80, 0.5
# Metres under which the end of a shadow is not looked for, and those of height
# whose ground past the end must be lighter. Then those that an outline is off,
# to each side, and how many of the nine places must show a shadow.
_LEAST_M, _PAST_M, _OFF_M, _TRACES = 3, 4, 0.6, 3
# The cells on either side of the end that say something, and how dark a shadow
# is at least, and over the ground past it.
_CELLS, _DARK, _DARKER = 40, 0.5, 0.3
# The share of the ground in the shadow of a building this high that must show.
_CLEAR, _NEAR_M = 0.3, 10
# The share of the best trace that a lower height may have: what is dark behind
# a shadow makes it long.
_NEARLY = 0.95
# Square metres, or metres of height on the map, from which a shadow is looked
# for: that of a hut is too small to find.
_WIDE_M2, _TALL_M = 600, 6
# Under tall trees, a house is no higher than the first, and gets the second.
_CROWN_M, _STOREY_M = 8, 4
# Metres of a tree or a car, and of ground that says how light the sun is.
_GROWN_M, _SUN_M = 1, 40
# How dark a shadow is where few are known, and the cells of them that say.
_USUAL, _KNOWN_CELLS = 0.45, 2000
# The share of an outline across which the light changes that shows something
# there, the least change, as a share of the usual darkness, and the metres to
# each side that are compared.
SHOWN, _CHANGE, _ASIDE_M = 0.3, 0.35, 2
# That share under which a small outline without lidar is gone or overgrown. Up
# to SHOWN about half are roofs as dark as what is around them.
_FAINT = 0.2
# The share of an outline on which the lidar has something that says how high
# it is.
_PARTLY = 0.25
# Metres of height from which a building without a shadow is gone, whatever
# lies on its outline.
PLAIN_M = 40
# Metres of height that a roof is looked for at, and their step.
RIM_M, _RIM_STEP_M = 12, 0.5


@dataclass(frozen=True)
class Shadows:
    """How dark the ground of a picture is."""

    box: Box
    # From 0 for sunlit ground to 1 for a shadow.
    dark: np.ndarray
    # The ground that nothing known stands on, hides or puts in shadow.
    clear: np.ndarray
    # Metres east and north that each building leans for a metre of height, and
    # that its shadow falls.
    lean: np.ndarray
    shadow: np.ndarray

    @classmethod
    def of(cls, survey: Survey) -> Self:
        """Those of the photo, by what the lidar has of ``survey``."""
        site = survey.site
        flight = site.structures.flights[0]
        frames = site.frames(flight)
        lean = frames.lean(*site.places).astype(np.float32)
        # The way that the frame was flown is not known yet: at most some minutes.
        shadow = frames.shadow(*site.places, np.zeros(len(frames.days)))
        shadow = shadow.astype(np.float32)
        box, owner, solid = survey.box, survey.owner, survey.measured
        photo = survey.sources.flight(flight.year)
        light = log_light(grey(shrunk(photo.read_photo(survey.area)[0], box.shape)))
        _, there = photo.read_photo(box)
        falls, hides = (
            covered(solid, owner, way, box, survey.relief)[0] for way in (shadow, lean)
        )
        # Of what the lidar has, the trees may be gone.
        bare = (survey.heights < _GROWN_M) | ~survey.leaves
        ground = there & (owner < 0) & bare & (hides == 0)
        lit = ground & (cv2.dilate(falls, np.ones((9, 9))) == 0)
        sigma = _SUN_M / box.metres
        share = blur(lit.astype(np.float32), sigma)
        dark = blur(light * lit, sigma) / np.maximum(share, 1e-3) - light
        ground &= share > 0.02
        inner = cv2.erode((falls > 0).astype(np.uint8), np.ones((9, 9))) > 0
        known = dark[ground & inner]
        usual = float(np.median(known)) if len(known) > _KNOWN_CELLS else _USUAL
        dark /= max(usual, 0.2)
        return cls(box, dark, ground & (falls == 0), lean, shadow)

    def rim(self, number: int, outline: shapely.Geometry, high: float) -> float:
        """The share of ``outline`` across which the light changes, at the
        height up to ``high`` that shows it best. ``number`` is that of the
        building."""
        west, _, _, north = self.box.bounds
        # A cell in metres to the right and up.
        cell = np.array((self.box.metres * self.box.shrink, -self.box.metres))
        middles, normals = [], []
        lines = shapely.segmentize(shapely.boundary(outline), self.box.step)
        for line in shapely.get_parts(lines):
            points = shapely.get_coordinates(line) - (west, north)
            points *= (1 / self.box.step, -1 / self.box.step)
            right, up = ((points[1:] - points[:-1]) * cell).T
            middles.append((points[1:] + points[:-1]) / 2 - 0.5)
            normals.append(
                np.stack([up, -right], 1) / np.hypot(right, up).clip(1e-6)[:, None]
            )
        middle, normal = np.concatenate(middles), np.concatenate(normals)
        dark, lean = blur(self.dark, 1), self.box.to_chart(self.lean[number])

        def beside(height: float, metres: float) -> np.ndarray:
            moved = lean * height + normal * metres
            columns, rows = (middle + moved / cell).astype(np.float32).T
            return cv2.remap(
                dark,
                columns[None],
                rows[None],
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )[0]

        return max(
            float(
                np.mean(
                    np.abs(beside(height, _ASIDE_M) - beside(height, -_ASIDE_M))
                    > _CHANGE
                )
            )
            for height in np.arange(0, high + _RIM_STEP_M, _RIM_STEP_M)
        )

    def height(self, number: int, outline: shapely.Geometry) -> float | None:
        """Metres of the building ``number`` on ``outline``: 0 where it throws
        no shadow, and None where too little ground is clear to say."""
        lean, shadow = self.lean[number], self.shadow[number]
        reach = _MOST_M * max(np.hypot(*lean), np.hypot(*shadow))
        reach /= self.box.metres * self.box.shrink
        around = self.box.over(self.box.level, *outline.bounds).grown(1 + int(reach))
        around = around.overlap(self.box)
        foot = rasterize([outline], around.shape, transform=around.transform) > 0
        part = around.within(self.box)
        clear, dark = self.clear[part], self.dark[part]
        found = []
        for down, right in product((-_OFF_M, 0, _OFF_M), repeat=2):
            moved = np.roll(foot, self._cells(right, down), (0, 1))
            trace, darker = self._traces(
                self._least(moved, shadow), self._least(moved, lean), clear, dark
            )
            if not np.isfinite(trace).all():
                return None
            if trace.any() and darker[trace.argmax()] >= _DARKER:
                step = np.argmax(trace >= _NEARLY * trace.max())
                found.append(int(step) * _STEP_M)
        return float(np.median(found)) if len(found) >= _TRACES else 0

    def _traces(
        self, falls: np.ndarray, hides: np.ndarray, clear: np.ndarray, dark: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """How clearly a shadow ends at each step of height, and how much darker
        it is than the ground past its end. Infinite where nothing can say.
        ``falls`` and ``hides`` are those of `_least` for the shadow and the
        lean."""
        steps = round(_MOST_M / _STEP_M)
        fallen = clear & (falls > 0)
        # The roof leans over the ground from ``hides`` up.
        there = (falls > 0) & (falls < hides)
        shown = there & clear
        dark = np.clip(dark, -0.5, 1.5)

        def up_to(at: np.ndarray, there: np.ndarray) -> np.ndarray:
            """The cells below each height, and the sum of their darkness."""
            cells = np.bincount(at[there], None, steps + 2)
            sums = np.bincount(at[there], dark[there], steps + 2)
            return np.cumsum(np.stack([cells, sums]), 1)[:, : steps + 1]

        inside = up_to(falls, shown) - up_to(hides, shown)
        past = up_to(falls, fallen)
        width = round(_PAST_M / _STEP_M)
        past = np.pad(past, ((0, 0), (0, width)), "edge")[:, width:] - past
        (cells, sums), (more, light) = inside[:, :steps], past[:, :steps]
        near = there & (falls <= round(_NEAR_M / _STEP_M))
        # Too little ground.
        if cells.max() < _CELLS or (shown & near).sum() < _CLEAR * near.sum():
            return np.full(steps, np.inf), np.zeros(steps)
        mean = sums / np.maximum(cells, 1)
        darker = mean - light / np.maximum(more, 1)
        there = (cells >= _CELLS) & (more >= _CELLS) & (mean > _DARK) & (darker > 0)
        there[: round(_LEAST_M / _STEP_M)] = False
        weight = np.sqrt(cells * more / np.maximum(cells + more, 1))
        trace = np.where(there, darker * weight, 0)
        # A shadow can go on past the last height.
        last, dim = np.array((cells, sums))[:, [-width, -1]] @ (-1, 1)
        if last >= _CELLS and dim > _DARK * last:
            clear = darker[trace.argmax()] >= _DARKER and mean[-1] < _DARK
            trace = trace if clear else np.full(steps, np.inf)
        return trace, darker

    def _cells(self, right: float, down: float) -> tuple[int, int]:
        """The nearest rows and columns to some metres."""
        return round(down / self.box.metres), round(
            right / (self.box.metres * self.box.shrink)
        )

    def _least(self, foot: np.ndarray, way: np.ndarray) -> np.ndarray:
        """The steps of height from which what stands on ``foot`` reaches each
        cell, ``way`` metres east and north for each metre."""
        steps, way = round(_MOST_M / _STEP_M), self.box.to_chart(way)
        out = np.full(foot.shape, steps + 1)
        rows, columns = np.nonzero(foot)
        for step in range(steps, -1, -1):
            down, right = self._cells(*(way * (step * _STEP_M) * (1, -1)))
            down, right = rows + down, columns + right
            in_it = (down >= 0) & (down < foot.shape[0])
            in_it &= (right >= 0) & (right < foot.shape[1])
            out[down[in_it], right[in_it]] = step
        return out


def raised(survey: Survey, seen: Shadows) -> np.ndarray:
    """Metres of each of the site's buildings that stands on the window and that
    the lidar lacks: 0 where nothing says, and -1 where the photo shows none."""
    site, owner = survey.site, survey.owner
    out = np.zeros(len(site.buildings), np.float32)
    cells = np.bincount(owner[survey.known & (owner >= 0)], minlength=len(out))
    has = np.bincount(owner[survey.measured > 0], minlength=len(out))
    # The lidar has gaps in a tower.
    has[[number for number, tower in site.towers.items() if tower.height]] = 0
    area = cells * survey.box.metres**2 * survey.box.shrink
    high = ndimage.maximum(survey.measured, owner, np.arange(len(out)))
    wooded = site.wooded & (area < _WIDE_M2) & (high > _CROWN_M)
    by_eye = dict(site.structures.by_eye)
    for number in np.flatnonzero(cells):
        row = site.buildings[number]
        if row["id"] in site.structures.bare:
            out[number] = -1
            continue
        if has[number]:
            # What the lidar has there made way for one that was read by eye.
            out[number] = by_eye.get(row["id"], _STOREY_M * wooded[number])
            continue
        mapped, tower = row["height"] or 0, site.towers.get(number)
        # The lidar takes the earth on one for the ground.
        buried = row["class"] == "bunker"
        if tower:
            out[number] = tower.height or mapped
        elif site.structures.flights[0].orbit:
            out[number] = mapped
            continue
        elif area[number] < _WIDE_M2 and mapped < _TALL_M and not buried:
            if not (site.structures.lidar or mapped or row["num_floors"]):
                rim = seen.rim(number, row["geometry"], RIM_M)
                out[number] = -1 if rim < _FAINT else 0
            continue
        # Of a frame of steel the shadow is faint, but it is there.
        if tower and not site.newer[number]:
            continue
        height = seen.height(number, row["geometry"])
        if height is None and buried:
            out[number] = -1
        elif height == 0 and row["id"] not in site.structures.given:
            tall = survey.heights[owner == number]
            part = tall > LEAST_M
            shown = seen.rim(number, row["geometry"], RIM_M) >= SHOWN
            if buried or tower or not shown:
                out[number] = -1
            elif part.mean() > _PARTLY:
                out[number] = np.median(tall[part])
        elif not tower:
            out[number] = mapped or height or 0
            # It was not ready yet.
            if height and mapped and site.newer[number]:
                out[number] = min(height, mapped)
    return out
