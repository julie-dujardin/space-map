"""Sentinel-2 quarterly albedo with shallow water and polar fills."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import tiles
from .earth_ocean import Bathymetry, LandMask
from .earth_rasters import (
    Raster,
    SentinelIndex,
    projection,
    raster_pixels,
    release_rasters,
)

QUARTERS = ("2026-Q1", "2026-Q2", "2026-Q3", "2025-Q4")
OCEAN = (24, 53, 78)
_ICE = np.array([231, 243, 250], dtype=np.float32)
_SAMPLE = 512
# Water whose green exceeds its red by this many sRGB levels is lit by
# sediment or the seafloor. Haze and deep water stay below the lower bound.
_SEAFLOOR_GAP = (8, 18)
# Water absorbs red within metres, so over the seafloor green or blue exceeds
# red by these fractions of it; sediment scatters red back and stays below.
_RED_EXCESS = (0.4, 0.65)
# Sand under a metre or two of water keeps some red, but is brighter in mean
# sRGB than murky water.
_SHOAL = (75, 100)
# Water no brighter in mean sRGB than the open ocean shows nothing of the
# floor. Dark slopes would otherwise rim the coasts.
_DARK = (28, 40)
# Ice, white sand and surf are grey, but bright in every band.
_BRIGHT = (90, 150)
# Where the ice grids see ice, thin grey ice down to this brightness is too.
_GREY_ICE = (40, 80)
_SOME_ICE = (0, 0.15)
# Averages out waves before the seafloor test.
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


def _water_light(rgba: np.ndarray, water: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How surely each pixel of an RGBA grid shows the seafloor, from colours
    averaged over ``water`` so land does not tint the coast, and the averaged
    darkest band, which ice and sand keep high."""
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
    red = colour[..., 0]
    excess = (colour[..., 1:].max(axis=-1) - red) / np.maximum(red, 1)
    brightness = colour.mean(axis=-1)
    seafloor = (
        _smoothstep(colour[..., 1] - red, _SEAFLOOR_GAP)
        * _smoothstep(brightness, _DARK)
        * np.maximum(_smoothstep(excess, _RED_EXCESS), _smoothstep(brightness, _SHOAL))
    )
    return seafloor, least


def _smoothstep(value: np.ndarray, bounds: tuple[float, float] = (0, 1)) -> np.ndarray:
    low, high = bounds
    t = ((value - low) / (high - low)).clip(0, 1)
    return t * t * (3 - 2 * t)


@dataclass(frozen=True)
class IceField:
    grid: Raster
    concentration: np.ndarray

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
        for path in paths:
            samples = raster_pixels(path)
            valid = samples <= 100
            total[valid] += samples[valid]
            count[valid] += 1
        concentration = np.divide(
            total,
            count.astype(np.uint16) * 100,
            out=np.zeros(total.shape, dtype=np.float32),
            where=count > 0,
        )
        if grid.epsg == 3413:
            x = grid.west + (np.arange(grid.width) + 0.5) * grid.dx
            y = grid.north - (np.arange(grid.height) + 0.5) * grid.dy
            hole = (x[None, :] ** 2 + y[:, None] ** 2 < 95000**2) & (count == 0)
            concentration[hole] = 1
            count[hole] = 1
        # Coastal land cells take the nearest sea's ice, so interpolation does
        # not fade ice towards the coast. Inland lakes stay clear.
        if (count == 0).any() and count.any():
            distance, (rows, cols) = ndimage.distance_transform_edt(
                count == 0, return_indices=True
            )
            coast = (count == 0) & (distance <= 2)
            concentration[coast] = concentration[rows[coast], cols[coast]]
        return cls(grid, concentration)

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """Bilinear, so the 3 km cells leave no steps."""
        result = np.zeros(lon.shape, dtype=np.float32)
        if not lon.size:
            return result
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
        ice = self.concentration
        result[inside] = (ice[r, c] * (1 - a) + ice[r, c + 1] * a) * (1 - b) + (
            ice[r + 1, c] * (1 - a) + ice[r + 1, c + 1] * a
        ) * b
        return result


@dataclass
class QuarterlyEarth:
    sentinel: tuple[SentinelIndex, ...]
    bathymetry: Bathymetry
    land: LandMask
    antarctica: AntarcticFill
    ice: tuple[IceField, IceField]
    placement = tiles.Placement(lat_top=90, lat_bottom=-90)
    width = 1000000

    @property
    def dimensions(self) -> list[int]:
        return [self.width, self.width // 2]

    def _sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """RGBA inside a margin of ``_MARGIN`` pixels of the ``lon``/``lat``
        grid. Sea water shows only where the seafloor lights it, or as ice."""
        inner = (slice(_MARGIN, -_MARGIN), slice(_MARGIN, -_MARGIN))
        reach, shallow = (
            part.reshape(lon.shape)
            for part in self.bathymetry.water(lon.ravel(), lat.ravel())
        )
        ice = np.zeros(lon.shape, dtype=np.float32)
        for north, field in zip((True, False), self.ice):
            region = lat >= _ICE_NORTH if north else lat <= _ICE_SOUTH
            ice[region] = field.sample(lon[region], lat[region])
        # Ice shows over any depth.
        tested = (reach > 0) & ((shallow > 0) | (ice > 0))
        if not tested.any():
            lon, lat, reach, shallow, ice = (
                a[inner] for a in (lon, lat, reach, shallow, ice)
            )
        shape = lon.shape
        lon, lat, reach, shallow, ice = (
            a.ravel() for a in (lon, lat, reach, shallow, ice)
        )
        rgba = np.zeros((lon.size, 4), dtype=np.uint8)
        # Land fades over a mask pixel on its water side, so a dropped sea
        # meets the coast without the mask's steps.
        coast = np.ones(lon.shape)
        water = reach > 0
        if water.any():
            coast[water] = _smoothstep(2 * self.land.share(lon[water], lat[water]))
        eligible = (
            ((reach * (1 - shallow) < 1) | (coast > 0) | (ice > 0))
            & (lat >= -80)
            & (lat < 84)
        )
        for quarter in self.sentinel:
            quarter.fill(lon, lat, eligible, rgba)
        light = None
        if tested.any():
            if rgba[:, 3].any():
                light = tuple(
                    part[inner].ravel()
                    for part in _water_light(
                        rgba.reshape(*shape, 4), (1 - coast).reshape(shape)
                    )
                )
            rgba = rgba.reshape(*shape, 4)[inner].reshape(-1, 4)
            lon, lat, reach, shallow, coast, ice = (
                a.reshape(shape)[inner].ravel()
                for a in (lon, lat, reach, shallow, coast, ice)
            )
            shape = shape[0] - 2 * _MARGIN, shape[1] - 2 * _MARGIN
        seafloor, least = light or (np.zeros(lon.shape, dtype=np.float32),) * 2
        icy = ice > 0
        if icy.any():
            ice[icy] = np.where(self.land.share(lon[icy], lat[icy]) >= 0.5, 0, ice[icy])
        bright = np.maximum(
            _smoothstep(least, _BRIGHT),
            _smoothstep(least, _GREY_ICE) * _smoothstep(ice, _SOME_ICE),
        )
        keep = np.maximum(
            np.maximum(coast, bright), 1 - reach * (1 - shallow * seafloor)
        )
        self.antarctica.fill(lon, lat, rgba)
        base = rgba[:, 3] / 255.0 * keep
        colour_weight = (1 - ice) * base
        alpha = colour_weight + ice
        mixed = rgba[:, :3] * colour_weight[:, None] + _ICE * ice[:, None]
        rgba[:, :3] = np.rint(
            np.divide(
                mixed,
                alpha[:, None],
                out=np.zeros_like(mixed),
                where=alpha[:, None] > 0,
            )
        ).astype(np.uint8)
        rgba[:, 3] = np.rint(alpha * 255).astype(np.uint8)
        return rgba.reshape(*shape, 4)

    def _window(
        self,
        height: int,
        width: int,
        grid: Callable[[int, int, int, int], tuple[np.ndarray, np.ndarray]],
    ) -> np.ndarray:
        out = np.empty((height, width, 4), dtype=np.uint8)
        for top in range(0, height, _SAMPLE):
            for left in range(0, width, _SAMPLE):
                bottom, right = min(top + _SAMPLE, height), min(left + _SAMPLE, width)
                out[top:bottom, left:right] = self._sample(
                    *grid(
                        top - _MARGIN, bottom + _MARGIN, left - _MARGIN, right + _MARGIN
                    )
                )
        return out

    def window(self, out_w: int, lat_edges: np.ndarray, x0: int, x1: int) -> np.ndarray:
        step = 360 / out_w

        def grid(top: int, bottom: int, left: int, right: int):
            rows = np.clip(
                lat_edges[0] - (np.arange(top, bottom) + 0.5) * step, -90, 90
            )
            cols = ((np.arange(x0 + left, x0 + right) + 0.5) * step) % 360 - 180
            return np.meshgrid(cols, rows)

        return self._window(lat_edges.size - 1, x1 - x0, grid)

    def cap(self, cap: tiles.Cap, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        def grid(top: int, bottom: int, left: int, right: int):
            x, y = cap.plane(y0 + top, y0 + bottom, x0 + left, x0 + right)
            lon = np.degrees(np.arctan2(y[:, None], x[None, :]))
            lat = cap.latitudes(y0 + top, y0 + bottom, x0 + left, x0 + right)
            return lon if cap.north else -lon, lat

        return self._window(y1 - y0, x1 - x0, grid)

    def release(self) -> None:
        release_rasters()
