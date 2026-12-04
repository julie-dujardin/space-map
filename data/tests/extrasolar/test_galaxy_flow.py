import numpy as np
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.dust.nest import galactic_to_icrs
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.flow import TAPER, FlowModel

EXTENT = 60.0
CELLS = 121


def _toward(lon: float) -> tuple[float, float]:
    """ICRS ra and dec of Galactic longitude `lon` on the Galactic plane."""
    galactic = np.array([np.cos(np.radians(lon)), np.sin(np.radians(lon)), 0.0])
    x, y, z = galactic_to_icrs() @ galactic
    return float(np.degrees(np.arctan2(y, x)) % 360), float(np.degrees(np.arcsin(z)))


def _cube() -> np.ndarray:
    """Galactic x, y, z of each cell, shape (3, n, n, n)."""
    axis = np.linspace(-EXTENT, EXTENT, CELLS)
    return np.stack(np.meshgrid(axis, axis, axis, indexing="ij"))


def _uniform(speed: float) -> FlowModel:
    velocity = np.zeros((3, CELLS, CELLS, CELLS))
    velocity[0] = speed
    return FlowModel(velocity, EXTENT)


def _solve(flow: FlowModel, lon: float, z: float):
    ra, dec = _toward(lon)
    return flow.solve(np.array([ra]), np.array([dec]), np.array([z]))


class TestFlow:
    """Roots of the redshift along a line of sight."""

    def test_no_flow_is_the_plain_expansion(self):
        flow = FlowModel(np.zeros((3, CELLS, CELLS, CELLS)), EXTENT)
        z = np.array([0.001, 0.005, 0.01, 0.05])
        ra, dec = np.full(4, 10.0), np.full(4, 20.0)
        solved = flow.solve(ra, dec, z)
        assert solved.distance == pytest.approx(cosmology.comoving(z), abs=1e-3)
        assert solved.roots.tolist() == [1, 1, 1, 1]

    def test_a_sink_gives_three_roots(self):
        # Infall toward a mass 30 Mpc away along Galactic x, steeper than H0.
        centre = np.array([30.0, 0.0, 0.0])[:, None, None, None]
        offset = _cube() - centre
        width = 4.0
        squared = (offset**2).sum(0)
        velocity = -1500.0 * offset / width * np.exp(-squared / (2 * width**2))
        flow = FlowModel(velocity, EXTENT)
        solved = _solve(flow, 0.0, float(cosmology.redshift_of_comoving(30.0)))
        assert solved.roots[0] == 3
        assert solved.distance[0] == pytest.approx(30.0, abs=0.1)
        assert solved.nearest[0] < 27.0 and solved.farthest[0] > 33.0

    def test_a_uniform_flow_shifts_the_root(self):
        flow = _uniform(500.0)
        expected = 20.0
        z = (1 + cosmology.redshift_of_comoving(expected)) * (1 + 500.0 / C) - 1
        toward = _solve(flow, 0.0, float(z))
        assert toward.distance[0] == pytest.approx(expected, abs=0.01)
        # The other way the flow comes toward us and adds no redshift.
        away = _solve(flow, 180.0, float(z))
        assert away.distance[0] > toward.distance[0] + 500.0 / 74.6 * 1.9

    def test_the_flow_ends_at_the_edge(self):
        flow = _uniform(500.0)
        direction = np.array([[1.0, 0.0, 0.0]])
        distances = np.array([[EXTENT - 2 * TAPER, EXTENT - TAPER / 2, EXTENT, 80.0]])
        assert flow.radial(direction, distances)[0] == pytest.approx(
            [500.0, 250.0, 0.0, 0.0]
        )

    def test_past_the_edge_is_the_plain_expansion(self):
        flow = _uniform(500.0)
        z = float(cosmology.redshift_of_comoving(EXTENT + 30.0))
        solved = _solve(flow, 0.0, z)
        assert solved.roots[0] == 1
        assert solved.distance[0] == pytest.approx(EXTENT + 30.0, abs=1e-3)

    def test_below_the_flow_at_the_observer(self):
        # The observer's own motion already gives more redshift than seen.
        flow = _uniform(500.0)
        solved = _solve(flow, 0.0, 100.0 / C)
        assert solved.distance[0] == 0.0
        assert solved.roots[0] == 0
        # The 400 km/s it misses by spans about 400 / H0 Mpc.
        assert solved.farthest[0] == pytest.approx(400.0 / 74.6, rel=0.01)

    def test_no_position_has_no_distance(self):
        flow = _uniform(500.0)
        nowhere = np.array([np.nan])
        near = flow.solve(nowhere, nowhere, np.array([0.003]))
        assert np.isnan(near.distance[0]) and near.roots[0] == 0
        # Past the flow the line of sight does not matter.
        z = float(cosmology.redshift_of_comoving(EXTENT + 30.0))
        far = flow.solve(nowhere, nowhere, np.array([z]))
        assert far.distance[0] == pytest.approx(EXTENT + 30.0, abs=1e-3)
