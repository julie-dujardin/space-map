"""Comoving distances from CMB-frame redshifts through the 2M++ flow model.

Along the line of sight n̂, a galaxy sits at the comoving distance r where
expansion and the predicted peculiar velocity v give the observed redshift:

    1 + z_cmb = (1 + z_cos(r)) * (1 + v(r n̂)·n̂ / c)

v is the 2M++ field of Carrick et al. 2015 in the CMB frame, with its
external dipole. It is read by trilinear interpolation inside a sphere of
200 Mpc/h and is zero outside it. It falls linearly to zero over the last
TAPER Mpc, so the redshift is a continuous function of r at the edge. Near a
cluster, several r give the same redshift. The galaxy then sits at the middle
root, and the solution keeps the nearest and the farthest root.
"""

from functools import cached_property
from pathlib import Path
from typing import NamedTuple

import numpy as np
from scipy.ndimage import map_coordinates

from space_map_data.constants.galaxies.cosmology import (
    TWOMPP_CELLS,
    TWOMPP_H,
    TWOMPP_HALF_SIZE,
    C,
)
from space_map_data.dust.nest import galactic_to_icrs
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

TWOMPP_FILE = SOURCES_CATALOGUES_DIR / "galaxies" / "2mpp" / "twompp_velocity.npy"
# Mpc. The field is smooth on 4 Mpc/h, so two roots never fall between two
# samples.
STEP = 0.5
# Mpc over which v falls to zero at the edge of the sphere.
TAPER = 10.0
# Galaxies per block of the root search. A block holds about 300 MB.
BLOCK = 4096


class Solution(NamedTuple):
    """Comoving distances in Mpc: the middle root, the nearest and the
    farthest root, and the number of roots. With no root, `roots` is 0 and the
    distance is where the model comes nearest to the observed redshift.
    `farthest` then adds the distance that the missed velocity spans, so the
    error grows with the miss."""

    distance: np.ndarray
    nearest: np.ndarray
    farthest: np.ndarray
    roots: np.ndarray


class FlowModel:
    """A peculiar velocity field on a cube of cells.

    `velocity` has the shape (3, n, n, n): km/s along the Galactic x, y and
    z axes, indexed [component, x, y, z]. The cell centres run from -`extent`
    to `extent` Mpc on each axis, with the observer at the centre. A field of
    zeros gives the plain expansion."""

    def __init__(self, velocity: np.ndarray, extent: float) -> None:
        if velocity.shape[0] != 3 or len(set(velocity.shape[1:])) != 1:
            raise ValueError(f"velocity grid of shape {velocity.shape}")
        self.velocity = np.ascontiguousarray(velocity, np.float32)
        self.extent = float(extent)
        self.spacing = 2.0 * self.extent / (velocity.shape[1] - 1)
        self.to_galactic = galactic_to_icrs().T

    @classmethod
    def load(cls, path: Path = TWOMPP_FILE) -> FlowModel:
        velocity = np.load(path, mmap_mode="r")
        if velocity.shape != (3, *(TWOMPP_CELLS,) * 3):
            raise ValueError(f"{path}: shape {velocity.shape}")
        return cls(velocity, TWOMPP_HALF_SIZE / TWOMPP_H)

    @cached_property
    def max_speed(self) -> float:
        """The largest speed of any cell, in km/s."""
        return float(np.linalg.norm(self.velocity, axis=0).max())

    def radial(self, directions: np.ndarray, distances: np.ndarray) -> np.ndarray:
        """v·n̂ in km/s at each of `distances` (n, m) in Mpc along each of the
        Galactic unit vectors `directions` (n, 3)."""
        points = directions[:, None, :] * distances[..., None]
        coords = ((points + self.extent) / self.spacing).reshape(-1, 3).T
        speed = np.zeros(distances.shape)
        for axis in range(3):
            along = map_coordinates(
                self.velocity[axis], coords, order=1, mode="nearest"
            )
            speed += directions[:, axis, None] * along.reshape(distances.shape)
        return speed * np.clip((self.extent - distances) / TAPER, 0.0, 1.0)

    def solve(self, ra: np.ndarray, dec: np.ndarray, z_cmb: np.ndarray) -> Solution:
        """The comoving distance of each CMB-frame redshift at ICRS ra and dec
        in deg. A row with no position stays NaN unless its redshift is past
        the flow."""
        z_cmb = np.asarray(z_cmb, float)
        out = Solution(
            *(np.full(z_cmb.shape, np.nan) for _ in range(3)),
            roots=np.zeros(z_cmb.shape, np.int8),
        )
        edge = self.extent
        # A redshift past what any speed inside the sphere reaches has its
        # one root outside it.
        far = (1.0 + z_cmb) > (1.0 + cosmology.redshift_of_comoving(edge)) * (
            1.0 + self.max_speed / C
        )
        plain = cosmology.comoving(z_cmb[far])
        for array in out[:3]:
            array[far] = plain
        out.roots[far] = 1
        directions = cosmology.unit_vectors(ra, dec) @ self.to_galactic.T
        near = np.flatnonzero(
            ~far & np.isfinite(z_cmb) & np.isfinite(directions).all(axis=-1)
        )
        grid = np.linspace(0.0, edge, int(np.ceil(edge / STEP)) + 1)
        z_grid = cosmology.redshift_of_comoving(grid)
        for start in range(0, near.size, BLOCK):
            rows = near[start : start + BLOCK]
            self._solve_block(rows, directions[rows], z_cmb[rows], grid, z_grid, out)
        return out

    def _solve_block(
        self,
        rows: np.ndarray,
        directions: np.ndarray,
        z_cmb: np.ndarray,
        grid: np.ndarray,
        z_grid: np.ndarray,
        out: Solution,
    ) -> None:
        distances = np.broadcast_to(grid, (rows.size, grid.size))
        speed = self.radial(directions, distances)
        gap = (1.0 + z_grid) * (1.0 + speed / C) - (1.0 + z_cmb[:, None])
        above = gap > 0
        crossing = above[:, 1:] != above[:, :-1]
        left, right = gap[:, :-1], gap[:, 1:]
        with np.errstate(invalid="ignore", divide="ignore"):
            root_at = grid[:-1] + np.diff(grid) * left / (left - right)
        inner = crossing.sum(1)
        # Past the sphere the gap only grows, so a negative gap at its edge
        # gives one more root there.
        outer = gap[:, -1] < 0
        count = inner + outer
        # A positive gap at r = 0 puts one more root at r <= 0, which counts
        # for the middle and places the nearest root at 0.
        below_zero = above[:, 0].astype(int)
        middle = (count + below_zero - 1) // 2 - below_zero
        rank = np.cumsum(crossing, axis=1) - 1
        beyond = cosmology.comoving(z_cmb)

        def root(index: np.ndarray) -> np.ndarray:
            pick = crossing & (rank == index[:, None])
            found = np.take_along_axis(root_at, pick.argmax(1)[:, None], 1)[:, 0]
            return np.where(index < 0, 0.0, np.where(index < inner, found, beyond))

        has = count > 0
        at = np.abs(gap).argmin(1)
        closest = grid[at]
        miss = C * np.abs(gap[np.arange(at.size), at]) / cosmology.hubble(z_grid[at])
        nearest = np.where(below_zero, -1, 0)
        out.distance[rows] = np.where(has, root(middle), closest)
        out.nearest[rows] = np.where(has, root(nearest), closest)
        out.farthest[rows] = np.where(has, root(count - 1), closest + miss)
        out.roots[rows] = count
