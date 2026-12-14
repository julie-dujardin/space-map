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
_SAMPLE = 256
_FEATHER = 8
# Northern winter ice reaches below 40°N. The Bremen grids end near 31°N and
# 39°S.
_ICE_NORTH = 30
_ICE_SOUTH = -50


class AntarcticFill:
    def __init__(self, folder: Path) -> None:
        self.ring = [
            Raster.open(p) for p in sorted((folder / "lima-ring").glob("*.tif"))
        ]
        self.pole = [
            Raster.open(p) for p in sorted((folder / "moa-pole").glob("*.tif"))
        ]

    def fill(self, lon: np.ndarray, lat: np.ndarray, rgba: np.ndarray) -> None:
        wanted = np.flatnonzero((rgba[:, 3] == 0) & (lat < -80.0))
        if not wanted.size:
            return
        x, y = projection(4326, 3031).transform(lon[wanted], lat[wanted])
        for files, use in (
            (self.ring, lat[wanted] >= -82.5),
            (self.pole, lat[wanted] < -82.5),
        ):
            if not use.any():
                continue
            for raster in files:
                rows, cols, inside = raster.coordinates(x, y)
                take = inside & use & (rgba[wanted, 3] == 0)
                if not take.any():
                    continue
                pixels = raster_pixels(raster.path)[rows[take], cols[take]]
                valid = pixels[:, -1] > 0
                destination = wanted[take][valid]
                if pixels.shape[1] == 2:
                    rgb = pixels[valid, :1] * np.array([0.97, 1.0, 1.02])
                else:
                    rgb = pixels[valid, :3]
                rgba[destination, :3] = np.rint(rgb).clip(0, 255).astype(np.uint8)
                rgba[destination, 3] = pixels[valid, -1]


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
        return cls(grid, concentration)

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        if not lon.size:
            return np.zeros(lon.shape, dtype=np.float32)
        x, y = projection(4326, self.grid.epsg).transform(lon, lat)
        rows, cols, inside = self.grid.coordinates(x, y)
        result = np.zeros(lon.shape, dtype=np.float32)
        result[inside] = self.concentration[rows[inside], cols[inside]]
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

    def _sample(self, lon: np.ndarray, lat: np.ndarray, keep: np.ndarray) -> np.ndarray:
        shape = lon.shape
        lon, lat = lon.ravel(), lat.ravel()
        rgba = np.zeros((lon.size, 4), dtype=np.uint8)
        keep = keep.ravel()
        relevant = keep < 1
        if relevant.any():
            keep[relevant] = np.where(
                self.land.land(lon[relevant], lat[relevant]), 1, keep[relevant]
            )
        eligible = (keep > 0) & (lat >= -80) & (lat < 84)
        for quarter in self.sentinel:
            quarter.fill(lon, lat, eligible, rgba)
        self.antarctica.fill(lon, lat, rgba)
        base = rgba[:, 3] / 255.0 * keep
        ice = np.zeros(lon.shape, dtype=np.float32)
        for north, field in zip((True, False), self.ice):
            region = lat >= _ICE_NORTH if north else lat <= _ICE_SOUTH
            ice[region] = field.sample(lon[region], lat[region])
        icy = ice > 0
        if icy.any():
            ice[icy] = np.where(self.land.land(lon[icy], lat[icy]), 0, ice[icy])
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
        inner = (slice(_FEATHER, -_FEATHER), slice(_FEATHER, -_FEATHER))
        for top in range(0, height, _SAMPLE):
            for left in range(0, width, _SAMPLE):
                bottom, right = min(top + _SAMPLE, height), min(left + _SAMPLE, width)
                lon, lat = grid(
                    top - _FEATHER, bottom + _FEATHER, left - _FEATHER, right + _FEATHER
                )
                keep = self.bathymetry.keep(lon.ravel(), lat.ravel()).reshape(lon.shape)
                if keep.min() != keep.max():
                    keep = ndimage.gaussian_filter(
                        keep, sigma=_FEATHER / 3, radius=_FEATHER
                    )
                out[top:bottom, left:right] = self._sample(
                    lon[inner], lat[inner], keep[inner]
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
