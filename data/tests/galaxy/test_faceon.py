"""The scattered light of the face-on maps: J as the volume glow reads it, over each
column's dust layer."""

import numpy as np
import pytest

from space_map_data.galaxy import faceon
from space_map_data.galaxy.volumes import Box

BOX = Box((24_000.0, 24_000.0, 3_000.0), (4, 4, 2), 150.0)
SHIELD = {
    "log10_density_nodes": np.arange(-5.0, 0.01, 0.5).tolist(),
    "factor": np.linspace(1.0, 0.5, 11).tolist(),
}
J = 2.0


def _layer(column: float, mean: float = 0.0, spread: float = 50.0) -> np.ndarray:
    dust = np.empty((4, 4, 3))
    dust[...] = (column, mean, spread)
    return dust


def _scatter(dust: np.ndarray) -> np.ndarray:
    return faceon.scatter_map(dust, np.full(BOX.size, J, np.float32), BOX, SHIELD)


class TestScatterMap:
    def test_thin_dust_sees_all_of_j(self):
        assert _scatter(_layer(1e-6)) == pytest.approx(np.full((4, 4), J))

    def test_dense_dust_sees_j_through_its_shield_by_height(self):
        column, spread = 30.0, 50.0
        z = np.linspace(-6 * spread, 6 * spread, 20_001)
        profile = np.exp(-0.5 * (z / spread) ** 2) / (np.sqrt(2 * np.pi) * spread)
        shield = np.interp(
            np.log10(column * profile), SHIELD["log10_density_nodes"], SHIELD["factor"]
        )
        wanted = J * np.trapezoid(profile * shield, z)
        got = _scatter(_layer(column, spread=spread))
        assert got == pytest.approx(np.full((4, 4), wanted), rel=0.03)
        assert got.max() < J

    def test_a_layer_out_of_the_grid_sees_none(self):
        assert _scatter(_layer(1e-6, mean=5_000.0)) == pytest.approx(np.zeros((4, 4)))
