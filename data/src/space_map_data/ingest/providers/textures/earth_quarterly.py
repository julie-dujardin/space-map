"""Sentinel-2 quarterly albedo with shallow water and polar fills."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import tiles
from .earth_ocean import Bathymetry, LandMask
from .earth_rasters import (
    REFLECTANCE_SRGB,
    Raster,
    SentinelIndex,
    projection,
    raster_pixels,
    release_rasters,
)

QUARTERS = ("2026-Q1", "2026-Q2", "2026-Q3", "2025-Q4")
# Sentinel-2's own deep water by the coasts, in its quarters with the least
# glint and haze, so the water it shows meets the painted ocean without a step.
OCEAN = (13, 25, 38)
_ICE = np.array([231, 243, 250], dtype=np.float32)
_SAMPLE = 512
# Over water, Sentinel-2 fades out across this distance to its coverage edge,
# so the ice grid or the ocean beyond takes over without a straight seam.
_S2_FEATHER_M = 8000.0
# The fade's coverage comes from a coarse grid, sampled every this many pixels
# on whole multiples of it so that neighbouring blocks agree.
_CONTEXT_STEP = 8
# Gaps in Sentinel-2 smaller than _GAP_M2 are ignored, and the fade toward a
# gap is at least _GAP_FEATHER_M wide. The coarse grid samples points, so
# speckled cloud masking, which the builder fills from data a few pixels away,
# reads as gaps there: gaps narrower than twice _GAP_OPEN_M are ignored too.
_GAP_M2 = 4e6
_GAP_FEATHER_M = 1000.0
_GAP_OPEN_M = 1000.0
# Ice grid cells this many cells from land are offshore. They back the ice
# within the first of _ICE_BACKING_CELLS around them, fading out by the
# second: a round reach, with no straight edge to cut across the ice.
_OFFSHORE_CELLS = 4
_ICE_BACKING_CELLS = (9.0, 12.0)
# Offshore values back the ice in this many steps of their strength.
_BACKING_LEVELS = 8
# Land cells of the ice grids take the nearest sea's ice: the grids' coarse
# land covers fjords and coastal sea. Water out of the sea's reach, lakes,
# takes it only this close to the sea. Antarctica's land cells also cover ice
# shelves that have since broken up.
_NORTH_ICE_FILL_CELLS = 2
_SOUTH_ICE_FILL_CELLS = 32
# Shallow sea shows as the painted ocean unless its colour is strong: the sun
# angle changes from one pass to the next, so mid-tone shelf water bands.
# Strong is silt (red over blue by _SILT_LEAD, red above _SILT_RED), pale
# turbid water (green over blue by _TURBID_GREEN, red no further below blue
# than _TURBID_LEAD, red above _TURBID_RED), bright seafloor (green above
# _FLOOR_BRIGHT_GREEN or blue above _FLOOR_BRIGHT_BLUE, and not grey:
# _FLOOR_CHROMA), or dark seafloor (green over red by _FLOOR_LEAD, green above
# _FLOOR_GREEN, and blue over green by less than open ocean: _OCEAN_BLUE).
# Dimmer seagrass, as on the Bahama banks' edges, is dark seafloor too when
# green leads red by _DIM_FLOOR_LEAD above _DIM_FLOOR_GREEN: mid-shelf water
# that dim, as in the North Sea, leads by 24 at most.
_SILT_LEAD = (2, 12)
_SILT_RED = (44, 64)
_TURBID_GREEN = (6, 12)
_TURBID_LEAD = (-6, 0)
_TURBID_RED = (72, 84)
_FLOOR_BRIGHT_GREEN = (79, 93)
_FLOOR_BRIGHT_BLUE = (104, 118)
_FLOOR_CHROMA = (10, 20)
_FLOOR_LEAD = (16, 32)
_FLOOR_GREEN = (48, 64)
_DIM_FLOOR_LEAD = (24, 34)
_DIM_FLOOR_GREEN = (40, 56)
_OCEAN_BLUE = (12, 24)
# Sun glint and haze tint the water grey-blue: blue at or above red, but by
# less than _CLEAR_BLUE, and green either near red (_GLINT_GREEN) or below
# blue (_GLINT_PEAK).
_GLINT_BLUE = (-2, 4)
_CLEAR_BLUE = (20, 30)
_GLINT_GREEN = (9, 13)
_GLINT_PEAK = (0, 4)
# Ice, white sand and surf are grey, but bright in every band.
_BRIGHT = (90, 150)
# Where the ice grids see ice, thin grey ice down to this brightness is too.
_GREY_ICE = (40, 80)
_SOME_ICE = (0, 0.15)
# Over sea, pack ice that offshore ice backs shows only as painted ice: a
# Sentinel-2 scene there is one day's leads and floes, cut off at its edges.
_PACK = (0.15, 0.4)
# Sea ice is at least _ICE_EDGE of a grid cell. Where offshore cells see it in
# _ICE_SEEN of the quarter's grids, bright Sentinel-2 over sea is not ice to
# keep.
_ICE_EDGE = 0.15
_ICE_SEEN = (0.03, 0.1)
# Averages out waves before the water tests.
_SEAFLOOR_SIGMA = 6
_MARGIN = 2 * _SEAFLOOR_SIGMA
# Northern winter ice reaches below 40°N. The Bremen grids end near 31°N and
# 39°S.
_ICE_NORTH = 30
_ICE_SOUTH = -50
# LIMA's Landsat scenes differ in tint, and MOA is grey, so both keep only
# their brightness and take Sentinel-2's snow colour, its median over 79.5-80°S
# relative to its mean. The scales match their medians to Sentinel-2's there,
# MOA through LIMA over 82-83°S.
_SNOW_TINT = np.array([0.994, 0.990, 1.015], dtype=np.float32)
_LIMA_SCALE = 1.012
_MOA_SCALE = 1.236 * _LIMA_SCALE
# Sentinel-2 hands over to LIMA, and LIMA to MOA, across these bands.
_S2_BLEND = (-80.0, -79.5)
_POLE_BLEND = (-82.75, -82.25)
# Sentinel-2 reaches 82.8°N. MODIS takes the land beyond, across Sentinel-2's
# coverage fade (_S2_FEATHER_M).
_ARCTIC_SOUTH = 80.0
_NODATA = -32768
# Each MODIS composite's bands (reflectance ×10 000) as gain and offset onto
# Sentinel-2's of the same quarter: a line through their 10th to 90th
# percentiles, short of the clouds and shadows, over land both see at
# 82.3-82.75°N beside the handover. 2025-Q4 has no MODIS data: the sun is down.
_MODIS_MATCH = {
    "2026-Q1": ((0.437, 0.581, 0.681), (4213, 2596, 2945)),
    "2026-Q2": ((0.749, 0.583, 0.673), (1751, 2731, 2586)),
    "2026-Q3": ((0.998, 0.945, 0.989), (-79, 40, 137)),
}
# MODIS leaves cells along the coasts empty that the water masks count as
# land: they take the nearest cell's colour up to this many cells away.
_MODIS_GAP_CELLS = 3


class AntarcticFill:
    def __init__(self, folder: Path) -> None:
        self.ring = [
            Raster.open(p) for p in sorted((folder / "lima-ring").glob("*.tif"))
        ]
        self.pole = [
            Raster.open(p) for p in sorted((folder / "moa-pole").glob("*.tif"))
        ]

    def fill(self, lon: np.ndarray, lat: np.ndarray, rgba: np.ndarray) -> None:
        """Hand the Sentinel-2 colour in ``rgba`` over to LIMA, and LIMA to
        MOA, across the bands where both cover."""
        wanted = np.flatnonzero(lat < _S2_BLEND[1])
        if not wanted.size:
            return
        x, y = projection(4326, 3031).transform(lon[wanted], lat[wanted])
        near = lat[wanted]
        south, north = _POLE_BLEND
        ring_rgb, ring_alpha = _polar_samples(
            self.ring, x, y, near >= south, _LIMA_SCALE
        )
        pole_rgb, pole_alpha = _polar_samples(self.pole, x, y, near < north, _MOA_SCALE)
        ring = _smoothstep(near, _POLE_BLEND) * (ring_alpha > 0)
        pole = (1 - ring) * (pole_alpha > 0)
        total = ring + pole
        polar = total > 0
        total = np.where(polar, total, 1)
        polar_rgb = (ring_rgb * ring[:, None] + pole_rgb * pole[:, None]) / total[
            :, None
        ]
        polar_alpha = (ring_alpha * ring + pole_alpha * pole) / total
        own = rgba[wanted].astype(np.float32)
        seen = own[:, 3] > 0
        sentinel = np.where(polar, _smoothstep(near, _S2_BLEND) * seen, 1.0)
        shown = seen | polar
        sentinel = sentinel[shown, None]
        mixed = own[shown] * sentinel + np.column_stack(
            (polar_rgb[shown], polar_alpha[shown])
        ) * (1 - sentinel)
        rgba[wanted[shown]] = np.rint(mixed).clip(0, 255).astype(np.uint8)


def _polar_samples(
    files: list[Raster],
    x: np.ndarray,
    y: np.ndarray,
    use: np.ndarray,
    scale: float,
) -> tuple[np.ndarray, np.ndarray]:
    """RGB and alpha from the first of ``files`` with data at each point."""
    rgb = np.zeros((x.size, 3), dtype=np.float32)
    alpha = np.zeros(x.size, dtype=np.float32)
    if not use.any():
        return rgb, alpha
    for raster in files:
        rows, cols, inside = raster.coordinates(x, y)
        take = inside & use & (alpha == 0)
        if not take.any():
            continue
        pixels = raster_pixels(raster.path)[rows[take], cols[take]]
        valid = pixels[:, -1] > 0
        destination = np.flatnonzero(take)[valid]
        grey = pixels[valid, : pixels.shape[1] - 1].mean(axis=1) * scale
        rgb[destination] = grey[:, None] * _SNOW_TINT
        alpha[destination] = pixels[valid, -1]
    return rgb, alpha


class ArcticFill:
    """MODIS colour of the land beyond Sentinel-2's northern reach, one
    composite per quarter in the order the frame reads Sentinel-2's."""

    def __init__(self, folder: Path, quarters: Sequence[str]) -> None:
        self.rasters = [Raster.open(folder / f"{quarter}.tif") for quarter in quarters]
        self.pixels = [
            _matched(raster, quarter)
            for raster, quarter in zip(self.rasters, quarters, strict=True)
        ]

    def fill(
        self, lon: np.ndarray, lat: np.ndarray, rgba: np.ndarray, weight: np.ndarray
    ) -> None:
        """Mix MODIS into ``rgba`` at ``weight`` where it has data, from the
        first quarter that has it at each point."""
        wanted = np.flatnonzero((weight > 0) & (lat >= _ARCTIC_SOUTH))
        if not wanted.size or not self.rasters:
            return
        x, y = projection(4326, self.rasters[0].epsg).transform(
            lon[wanted], lat[wanted]
        )
        colour = np.zeros((wanted.size, 3), dtype=np.float32)
        have = np.zeros(wanted.size, dtype=bool)
        for raster, pixels in zip(self.rasters, self.pixels, strict=True):
            todo = np.flatnonzero(~have)
            if not todo.size:
                break
            found, values = _bilinear(raster, pixels, x[todo], y[todo])
            colour[todo[found]] = values
            have[todo[found]] = True
        if not have.any():
            return
        at = wanted[have]
        share = weight[at, None]
        own = rgba[at].astype(np.float32)
        seen = own[:, 3:] / 255 * (1 - share)
        alpha = seen + share
        mixed = (
            own[:, :3] * seen + REFLECTANCE_SRGB[colour[have].astype(np.int32)] * share
        ) / alpha
        rgba[at, :3] = np.rint(mixed).clip(0, 255).astype(np.uint8)
        rgba[at, 3] = np.rint(alpha[:, 0] * 255).astype(np.uint8)


def _matched(raster: Raster, quarter: str) -> np.ndarray:
    """``raster``'s MODIS bands in Sentinel-2's colour, small gaps filled."""
    pixels = raster_pixels(raster.path)
    gap = (pixels == _NODATA).any(axis=-1)
    out = pixels.astype(np.float32)
    if gap.any() and not gap.all():
        distance, (rows, cols) = ndimage.distance_transform_edt(
            gap, return_indices=True
        )
        near = gap & (distance <= _MODIS_GAP_CELLS)
        out[near] = out[rows[near], cols[near]]
        gap &= ~near
    gain, offset = _MODIS_MATCH.get(quarter, ((1, 1, 1), (0, 0, 0)))
    out = (out * np.array(gain, np.float32) + np.array(offset, np.float32)).clip(
        0, 10000
    )
    out[gap] = _NODATA
    return out


def _bilinear(
    raster: Raster, pixels: np.ndarray, x: np.ndarray, y: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Which points ``raster`` has data around, and its ``pixels`` there,
    from the four cells around each, weighted among those that have data."""
    fx = (x - raster.west) / raster.dx - 0.5
    fy = (raster.north - y) / raster.dy - 0.5
    c, r = np.floor(fx).astype(np.int32), np.floor(fy).astype(np.int32)
    a, b = fx - c, fy - r
    total = np.zeros(x.size, dtype=np.float32)
    values = np.zeros((x.size, pixels.shape[-1]), dtype=np.float32)
    for dr, dc, w in (
        (0, 0, (1 - a) * (1 - b)),
        (0, 1, a * (1 - b)),
        (1, 0, (1 - a) * b),
        (1, 1, a * b),
    ):
        rows, cols = r + dr, c + dc
        inside = (
            (rows >= 0) & (rows < raster.height) & (cols >= 0) & (cols < raster.width)
        )
        cell = pixels[rows.clip(0, raster.height - 1), cols.clip(0, raster.width - 1)]
        use = inside & (cell != _NODATA).all(axis=1)
        total += w * use
        values += (w * use)[:, None] * cell
    found = total > 0
    return found, (values[found] / total[found, None]).clip(0, 10000)


def _water_light(rgba: np.ndarray, water: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How surely each pixel of an RGBA grid shows silt or seafloor rather
    than open ocean, glint or haze, from colours averaged over ``water`` so
    land does not tint the coast, and the averaged darkest band, which ice
    and sand keep high."""
    pixels = rgba[..., :3].astype(np.float32)
    blur = {"sigma": _SEAFLOOR_SIGMA, "radius": _MARGIN, "mode": "nearest"}

    def mean(weight: np.ndarray) -> np.ndarray:
        total = ndimage.gaussian_filter(weight, **blur)[..., None]
        return np.divide(
            np.stack(
                [
                    ndimage.gaussian_filter(pixels[..., i] * weight, **blur)
                    for i in range(3)
                ],
                axis=-1,
            ),
            total,
            out=np.zeros_like(pixels),
            where=total > 0,
        )

    seen = (rgba[..., 3] == 255).astype(np.float32)
    least = mean(seen).min(axis=-1)
    colour = mean(seen * water)
    red, green, blue = np.moveaxis(colour, -1, 0)
    glint = (
        _smoothstep(blue - red, _GLINT_BLUE)
        * (1 - _smoothstep(blue - red, _CLEAR_BLUE))
        * np.maximum(
            1 - _smoothstep(green - red, _GLINT_GREEN),
            _smoothstep(blue - green, _GLINT_PEAK),
        )
    )
    silt = _smoothstep(red - blue, _SILT_LEAD) * _smoothstep(red, _SILT_RED)
    turbid = (
        _smoothstep(green - blue, _TURBID_GREEN)
        * _smoothstep(red - blue, _TURBID_LEAD)
        * _smoothstep(red, _TURBID_RED)
    )
    bright_floor = np.maximum(
        _smoothstep(green, _FLOOR_BRIGHT_GREEN), _smoothstep(blue, _FLOOR_BRIGHT_BLUE)
    ) * _smoothstep(colour.max(axis=-1) - colour.min(axis=-1), _FLOOR_CHROMA)
    not_ocean = 1 - _smoothstep(blue - green, _OCEAN_BLUE)
    dark_floor = (
        np.maximum(
            _smoothstep(green - red, _FLOOR_LEAD) * _smoothstep(green, _FLOOR_GREEN),
            _smoothstep(green - red, _DIM_FLOOR_LEAD)
            * _smoothstep(green, _DIM_FLOOR_GREEN),
        )
        * not_ocean
    )
    strong = np.maximum.reduce([silt, turbid, bright_floor, dark_floor])
    return strong * (1 - glint), least


def _metres(lon: np.ndarray, lat: np.ndarray, axis: int) -> float:
    """Spacing along ``axis`` of a lon/lat grid, at its first point."""
    near = (1, 0) if axis == 0 else (0, 1)
    a, b = np.radians(lat[0, 0]), np.radians(lat[near])
    dlon = np.radians(lon[near] - lon[0, 0])
    cosine = np.sin(a) * np.sin(b) + np.cos(a) * np.cos(b) * np.cos(dlon)
    return float(6371000 * np.arccos(np.clip(cosine, -1, 1)))


def _fade(covered: np.ndarray, sampling: tuple[float, float]) -> np.ndarray:
    """0 to 1 from the gaps in ``covered`` across up to _S2_FEATHER_M. A gap a
    few kilometres across fades over about its own size, so it does not eat
    far into the imagery around it."""
    core = ndimage.distance_transform_edt(~covered, sampling=sampling) > _GAP_OPEN_M
    if not core.any():
        return np.ones(covered.shape, dtype=np.float32)
    gap = ndimage.distance_transform_edt(~core, sampling=sampling) <= _GAP_OPEN_M
    labels, count = ndimage.label(gap)
    sizes = np.bincount(labels.ravel()) * sampling[0] * sampling[1]
    sizes[0] = 0
    gap = sizes[labels] >= _GAP_M2
    if not gap.any():
        return np.ones(covered.shape, dtype=np.float32)
    labels, count = ndimage.label(gap)
    edge, nearest = ndimage.distance_transform_edt(
        ~gap, sampling=sampling, return_indices=True
    )
    depth = ndimage.distance_transform_edt(gap, sampling=sampling)
    deepest = np.zeros(count + 1)
    deepest[1:] = ndimage.maximum(depth, labels, np.arange(1, count + 1))
    width = deepest[labels[nearest[0], nearest[1]]]
    width = np.clip(2 * width, _GAP_FEATHER_M, _S2_FEATHER_M)
    return _smoothstep(edge / width).astype(np.float32)


def _backed(
    values: np.ndarray, offshore: np.ndarray, bounds: tuple[float, float]
) -> np.ndarray:
    """How surely an ``offshore`` cell near each cell has ``values`` above
    ``bounds`` (a smoothstep), faded out with distance across
    _ICE_BACKING_CELLS."""
    strength = np.where(offshore, _smoothstep(values, bounds), 0)
    out = np.zeros(values.shape, dtype=np.float32)
    for level in np.arange(1, _BACKING_LEVELS + 1) / _BACKING_LEVELS:
        source = strength >= level - 1e-6
        if not source.any():
            break
        distance = ndimage.distance_transform_edt(~source)
        np.maximum(
            out, level * (1 - _smoothstep(distance, _ICE_BACKING_CELLS)), out=out
        )
    return out


def _smoothstep(value: np.ndarray, bounds: tuple[float, float] = (0, 1)) -> np.ndarray:
    low, high = bounds
    t = ((value - low) / (high - low)).clip(0, 1)
    return t * t * (3 - 2 * t)


@dataclass(frozen=True)
class IceField:
    grid: Raster
    concentration: np.ndarray
    # How little offshore ice backs each cell's ice, 0 to 1.
    lone: np.ndarray
    # How surely the quarter's grids saw sea ice (_ICE_EDGE) come and go in
    # each cell (_ICE_SEEN), as far as offshore cells saw it too, 0 to 1.
    seen: np.ndarray
    # 1 on land cells further from the sea than the lakes' fill.
    inland: np.ndarray

    @classmethod
    def from_quarter(cls, folder: Path, quarter: str) -> IceField:
        year, number = int(quarter[:4]), int(quarter[-1])
        first_month = 1 + (number - 1) * 3
        paths = sorted(
            path
            for month in range(first_month, first_month + 3)
            for path in folder.glob(f"asi-AMSR2-*-{year}{month:02d}*-v5.4.tif")
        )
        if not paths:
            raise ValueError(f"No {quarter} Bremen sea ice in {folder}")
        grid = Raster.open(paths[0])
        total = np.zeros((grid.height, grid.width), dtype=np.uint16)
        count = np.zeros_like(total, dtype=np.uint8)
        iced = np.zeros_like(count)
        for path in paths:
            samples = raster_pixels(path)
            valid = samples <= 100
            total[valid] += samples[valid]
            count[valid] += 1
            iced[valid & (samples >= 100 * _ICE_EDGE)] += 1
        concentration, seen = (
            np.divide(
                part,
                count.astype(np.uint16) * scale,
                out=np.zeros(total.shape, dtype=np.float32),
                where=count > 0,
            )
            for part, scale in ((total, 100), (iced, 1))
        )
        if grid.epsg == 3413:
            x = grid.west + (np.arange(grid.width) + 0.5) * grid.dx
            y = grid.north - (np.arange(grid.height) + 0.5) * grid.dy
            hole = (x[None, :] ** 2 + y[:, None] ** 2 < 95000**2) & (count == 0)
            concentration[hole] = 1
            seen[hole] = 1
            count[hole] = 1
        # Coastal land cells take the nearest sea's ice, so interpolation does
        # not fade ice towards the coast. Inland lakes stay clear.
        cells = _NORTH_ICE_FILL_CELLS if grid.epsg == 3413 else _SOUTH_ICE_FILL_CELLS
        offshore = ndimage.distance_transform_edt(count > 0) >= _OFFSHORE_CELLS
        lone = 1 - _backed(concentration, offshore, _SOME_ICE)
        seen = np.minimum(
            _smoothstep(seen, _ICE_SEEN), _backed(seen, offshore, _ICE_SEEN)
        ).astype(np.float32)
        inland = np.zeros(lone.shape, dtype=np.float32)
        land = count == 0
        if land.any() and count.any():
            distance, (rows, cols) = ndimage.distance_transform_edt(
                land, return_indices=True
            )
            for values in (concentration, seen):
                values[land] = values[rows[land], cols[land]]
            inland[distance > cells] = 1
            # No grid saw the ice this far inland: Sentinel-2 can deny it.
            lone = np.maximum(lone, inland)
        return cls(grid, concentration, lone.astype(np.float32), seen, inland)

    def sample(
        self, lon: np.ndarray, lat: np.ndarray, sea: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Concentration, ``lone`` and ``seen``, bilinear so the 3 km cells
        leave no steps. ``sea`` is how much the sea rule applies: off it,
        concentration fades out inland."""
        ice = np.zeros(lon.shape, dtype=np.float32)
        lone = np.ones(lon.shape, dtype=np.float32)
        seen = np.zeros(lon.shape, dtype=np.float32)
        inland = np.zeros(lon.shape, dtype=np.float32)
        if not lon.size:
            return ice, lone, seen
        x, y = projection(4326, self.grid.epsg).transform(lon, lat)
        _, _, inside = self.grid.coordinates(x, y)
        fx = ((x[inside] - self.grid.west) / self.grid.dx - 0.5).clip(
            0, self.grid.width - 1
        )
        fy = ((self.grid.north - y[inside]) / self.grid.dy - 0.5).clip(
            0, self.grid.height - 1
        )
        c = np.minimum(fx.astype(np.int32), self.grid.width - 2)
        r = np.minimum(fy.astype(np.int32), self.grid.height - 2)
        a, b = fx - c, fy - r
        p, q = 1 - a, 1 - b
        at = r * self.grid.width + c
        right, below = at + 1, at + self.grid.width
        corner = below + 1
        for out, cells in (
            (ice, self.concentration),
            (lone, self.lone),
            (seen, self.seen),
            (inland, self.inland),
        ):
            flat = cells.ravel()
            out[inside] = (flat[at] * p + flat[right] * a) * q + (
                flat[below] * p + flat[corner] * a
            ) * b
        ice *= 1 - (1 - sea) * inland
        return ice, lone, seen


@dataclass
class QuarterlyEarth:
    sentinel: tuple[SentinelIndex, ...]
    bathymetry: Bathymetry
    land: LandMask
    antarctica: AntarcticFill
    arctic: ArcticFill
    ice: tuple[IceField, IceField]
    placement = tiles.Placement(lat_top=90, lat_bottom=-90)
    width = 1000000

    @property
    def dimensions(self) -> list[int]:
        return [self.width, self.width // 2]

    def _sample(
        self, lon: np.ndarray, lat: np.ndarray, feather: np.ndarray
    ) -> np.ndarray:
        """RGBA and matte (see ``tiles.Source``) inside a margin of
        ``_MARGIN`` pixels of the ``lon``/``lat`` grid. Sea water shows only
        as silt, seafloor or ice. ``feather`` is Sentinel-2's coverage fade on
        the same grid."""
        inner = (slice(_MARGIN, -_MARGIN), slice(_MARGIN, -_MARGIN))
        reach, shallow = (
            part.reshape(lon.shape)
            for part in self.bathymetry.water(lon.ravel(), lat.ravel())
        )
        ice = np.zeros(lon.shape, dtype=np.float32)
        lone = np.ones(lon.shape, dtype=np.float32)
        seen = np.zeros(lon.shape, dtype=np.float32)
        for north, field in zip((True, False), self.ice):
            region = lat >= _ICE_NORTH if north else lat <= _ICE_SOUTH
            ice[region], lone[region], seen[region] = field.sample(
                lon[region], lat[region], reach[region]
            )
        # Ice shows over any depth, and is checked against Sentinel-2 on rivers
        # and lakes too.
        tested = ((reach > 0) & (shallow > 0)) | (ice > 0)
        grids = (lon, lat, reach, shallow, ice, lone, seen, feather)
        if not tested.any():
            grids = tuple(a[inner] for a in grids)
        shape = grids[0].shape
        lon, lat, reach, shallow, ice, lone, seen, feather = (a.ravel() for a in grids)
        rgba = np.zeros((lon.size, 4), dtype=np.uint8)
        # Land fades over a mask pixel on its water side, so a dropped sea
        # meets the coast without the mask's steps. Water takes the sea rule
        # only as far as the sea reaches it, without a switch that would draw
        # the reach's coarse cells.
        coast = np.ones(lon.shape)
        water = reach > 0
        # The land share of the water here and of the ice below.
        share = np.zeros(lon.shape)
        wanted = water | (ice > 0)
        if wanted.any():
            share[wanted] = self.land.share(lon[wanted], lat[wanted])
        if water.any():
            coast[water] = 1 - reach[water] * (1 - _smoothstep(2 * share[water]))
        eligible = (
            ((reach * (1 - shallow) < 1) | (coast > 0) | (ice > 0))
            & (lat >= -80)
            & (lat < 84)
        )
        own = np.zeros(lon.shape, dtype=bool)
        # Every test below reads the colour as Sentinel-2 has it; only the
        # colour shown is evened out across its seams.
        debanded = np.zeros((lon.size, 3), dtype=np.uint8)
        for i, quarter in enumerate(self.sentinel):
            quarter.fill(lon, lat, eligible, rgba, debanded, coast)
            if not i:
                own = rgba[:, 3] > 0
        light = None
        open_water = 0.0
        if tested.any():
            if rgba[:, 3].any():
                light = tuple(
                    part[inner].ravel()
                    for part in _water_light(
                        rgba.reshape(*shape, 4), (1 - coast).reshape(shape)
                    )
                )
            if own.any() and (ice > 0).any():
                # Ice with no offshore ice to back it is often land in its
                # cells, so it gives way where the frame's own quarter does not
                # see it bright.
                darkest = rgba[:, :3].min(axis=1).astype(np.float32)
                dark = own * lone * (1 - _smoothstep(darkest, _BRIGHT))
                open_water = ndimage.gaussian_filter(
                    dark.reshape(shape),
                    sigma=_SEAFLOOR_SIGMA,
                    radius=_MARGIN,
                    mode="nearest",
                )[inner].ravel()
            rgba = rgba.reshape(*shape, 4)[inner].reshape(-1, 4)
            debanded = debanded.reshape(*shape, 3)[inner].reshape(-1, 3)
            lon, lat, reach, shallow, coast, share, ice, lone, seen, feather = (
                a.reshape(shape)[inner].ravel()
                for a in (
                    lon,
                    lat,
                    reach,
                    shallow,
                    coast,
                    share,
                    ice,
                    lone,
                    seen,
                    feather,
                )
            )
            shape = shape[0] - 2 * _MARGIN, shape[1] - 2 * _MARGIN
        lit, least = light or (np.zeros(lon.shape, dtype=np.float32),) * 2
        # Over land Sentinel-2 does not fade out: past its reach, MODIS takes
        # over across the same fade.
        beyond = (1 - feather) * coast
        feather = 1 - (1 - feather) * (1 - coast)
        icy = ice > 0
        if icy.any():
            ice[icy] = np.where(
                share[icy] >= 0.5,
                0,
                ice[icy] * (1 - (open_water * feather)[icy]),
            )
        # Sentinel-2's ice over sea is one day's: where the grids saw sea ice
        # come and go in the quarter, only the painted ice shows it.
        bright = np.maximum(
            _smoothstep(least, _BRIGHT),
            _smoothstep(least, _GREY_ICE) * _smoothstep(ice, _SOME_ICE),
        ) * (1 - seen)
        keep = np.maximum(np.maximum(coast, bright), 1 - reach * (1 - shallow * lit))
        shown = np.column_stack((debanded, rgba[:, 3]))
        for colours in (rgba, shown):
            self.antarctica.fill(lon, lat, colours)
            self.arctic.fill(lon, lat, colours, beyond)
        pack = _smoothstep(ice, _PACK) * (1 - lone) * (1 - coast)
        base = rgba[:, 3] / 255.0 * keep * feather * (1 - pack)
        colour_weight = (1 - ice) * base
        alpha = colour_weight + ice
        # Ice is no mirror: matte is the share of the colour that shows it,
        # painted or in Sentinel-2 pixels as bright as the ice ``bright`` keeps.
        darkest = rgba[:, :3].min(axis=1).astype(np.float32)
        frozen = np.maximum(
            _smoothstep(darkest, _BRIGHT),
            _smoothstep(darkest, _GREY_ICE) * _smoothstep(ice, _SOME_ICE),
        )
        mixed = np.column_stack(
            (
                shown[:, :3] * colour_weight[:, None] + _ICE * ice[:, None],
                255 * (colour_weight * frozen + ice),
            )
        )
        out = np.empty((lon.size, 5), dtype=np.uint8)
        out[:, [0, 1, 2, 4]] = np.rint(
            np.divide(
                mixed,
                alpha[:, None],
                out=np.zeros_like(mixed),
                where=alpha[:, None] > 0,
            )
        ).astype(np.uint8)
        out[:, 3] = np.rint(alpha * 255).astype(np.uint8)
        return out.reshape(*shape, 5)

    def _feather(
        self,
        height: int,
        width: int,
        grid: Callable[..., tuple[np.ndarray, np.ndarray]],
        origin: tuple[int, int],
    ) -> Callable[[int, int, int, int], np.ndarray]:
        """Sentinel-2's coverage fade, from a coarse grid reaching far enough
        past the window, as a function of a box of the window's pixels."""
        step = _CONTEXT_STEP
        middle = grid(height // 2, height // 2 + 2, width // 2, width // 2 + 2)
        dy, dx = (_metres(*middle, axis) for axis in (0, 1))
        # A gap's fade depends on its depth as well as its edge, so the grid
        # reaches twice the feather out, and a fifth more: pixels shrink away
        # from the middle, in longitude and on the caps.
        rows, cols = (math.ceil(1.2 * 2 * _S2_FEATHER_M / d) for d in (dy, dx))
        top = (origin[0] - rows) // step * step - origin[0]
        left = (origin[1] - cols) // step * step - origin[1]
        lon, lat = grid(top, height + rows, left, width + cols, step)
        shape = lon.shape
        lon, lat = lon.ravel(), lat.ravel()
        rgba = np.zeros((lon.size, 4), dtype=np.uint8)
        for quarter in self.sentinel:
            quarter.fill(lon, lat, (lat >= -80) & (lat < 84), rgba)
        fade = _fade(rgba[:, 3].reshape(shape) > 0, (dy * step, dx * step))

        def around(top_: int, bottom: int, left_: int, right: int) -> np.ndarray:
            at = np.meshgrid(
                (np.arange(top_, bottom) - top) / step,
                (np.arange(left_, right) - left) / step,
                indexing="ij",
            )
            return ndimage.map_coordinates(fade, at, order=1, mode="nearest")

        return around

    def _window(
        self,
        height: int,
        width: int,
        grid: Callable[..., tuple[np.ndarray, np.ndarray]],
        origin: tuple[int, int],
    ) -> np.ndarray:
        """``grid`` takes pixel bounds relative to ``origin``, the window's
        first pixel in the level, and a step."""
        out = np.empty((height, width, 5), dtype=np.uint8)
        feather = self._feather(height, width, grid, origin)
        for top in range(0, height, _SAMPLE):
            for left in range(0, width, _SAMPLE):
                bottom, right = min(top + _SAMPLE, height), min(left + _SAMPLE, width)
                box = (top - _MARGIN, bottom + _MARGIN, left - _MARGIN, right + _MARGIN)
                out[top:bottom, left:right] = self._sample(*grid(*box), feather(*box))
        return out

    def window(self, out_w: int, lat_edges: np.ndarray, x0: int, x1: int) -> np.ndarray:
        degrees = 360 / out_w

        def grid(top: int, bottom: int, left: int, right: int, step: int = 1):
            rows = np.clip(
                lat_edges[0] - (np.arange(top, bottom, step) + 0.5) * degrees, -90, 90
            )
            cols = (
                (np.arange(x0 + left, x0 + right, step) + 0.5) * degrees
            ) % 360 - 180
            return np.meshgrid(cols, rows)

        y0 = round((90 - lat_edges[0]) / degrees)
        return self._window(lat_edges.size - 1, x1 - x0, grid, (y0, x0))

    def cap(self, cap: tiles.Cap, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        def grid(top: int, bottom: int, left: int, right: int, step: int = 1):
            box = (y0 + top, y0 + bottom, x0 + left, x0 + right, step)
            x, y = cap.plane(*box)
            lon = np.degrees(np.arctan2(y[:, None], x[None, :]))
            return lon if cap.north else -lon, cap.latitudes(*box)

        return self._window(y1 - y0, x1 - x0, grid, (y0, x0))

    def release(self) -> None:
        release_rasters()
