"""Tests for the level-1 shapes of galaxies (`galaxies/structure.py`)."""

import math

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.export.extrasolar import galaxy_tree, render
from space_map_data.extrasolar.galaxies import structure

# Position, position angle, inclination and type of known galaxies (HECATE
# and the RC3).
KNOWN = {
    "M 51": (202.4696, 47.1952, 163.0, 22.0, "SAbc"),
    "NGC 891": (35.6392, 42.3491, 22.0, 89.0, "SAb"),
    "NGC 4565": (189.0866, 25.9876, 135.5, 86.0, "SAb"),
    "M 31": (10.6847, 41.2690, 38.0, 77.0, "SAb"),
}


def _table(**columns) -> pa.Table:
    n = len(next(iter(columns.values())))
    nan = [math.nan] * n
    base = {
        "id": pa.array(range(1, n + 1), pa.int64()),
        "ra": [0.0] * n,
        "dec": [0.0] * n,
        "axis_ratio": nan,
        "position_angle": nan,
        "inclination": nan,
        "morphological_type": ["Sbc"] * n,
        "bulge_share": nan,
        "bulge_sersic_index": nan,
        "bulge_radius_ratio": nan,
        "bulge_fit_quality": pa.nulls(n, pa.int8()),
    }
    return pa.table(base | columns)


def _known() -> tuple[pa.Table, dict[str, np.ndarray]]:
    ra, dec, pa_, inc, kind = zip(*KNOWN.values(), strict=True)
    table = _table(
        ra=list(ra),
        dec=list(dec),
        position_angle=list(pa_),
        inclination=list(inc),
        morphological_type=list(kind),
    )
    n = len(KNOWN)
    return table, structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))[0]


def _sky_angle(vector: np.ndarray, ra: float, dec: float) -> float:
    """The position angle (deg, east of north, 0 to 180) of a vector's part
    on the sky."""
    _, north, east = structure.sky_axes(np.array([ra]), np.array([dec]))
    return math.degrees(math.atan2(vector @ east[0], vector @ north[0])) % 180


class TestOctahedral:
    """Unit vectors pack into two int16."""

    def test_round_trip(self):
        rng = np.random.default_rng(1)
        v = rng.normal(size=(20_000, 3))
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        v = np.r_[v, np.eye(3), -np.eye(3)]
        back = structure.from_octahedral(*structure.octahedral(v))
        error = np.degrees(np.arccos(np.clip((v * back).sum(axis=1), -1, 1)))
        assert error.max() < 0.01


class TestRows:
    """The side-file columns of Redshift rows."""

    def test_the_radius_is_float16_kpc_comoving(self):
        table = _table(ra=[0.0, 0.0])
        rows, _ = structure.shape_rows(
            table, np.array([0.0123, math.nan]), np.array([0.1, 0.0])
        )
        assert rows["radius"].dtype == np.float16
        assert float(rows["radius"][0]) == pytest.approx(12.3 * 1.1, rel=1e-3)
        assert np.isnan(rows["radius"][1])
        assert rows["reach"][1] == 0
        reach = 2 * 0.0123 * 1.1 / structure.REFERENCE_PIXEL_RAD
        assert rows["reach"][0] == pytest.approx(reach, rel=1e-6)

    def test_known_galaxies(self):
        table, rows = _known()
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        sight = structure.sky_axes(
            np.array(table["ra"].to_pylist()), np.array(table["dec"].to_pylist())
        )[0]
        for k, (name, (ra, dec, pa_, inc, _)) in enumerate(KNOWN.items()):
            # The normal points to the barycentre's side, at i from the sight.
            tilt = math.degrees(math.acos(-normals[k] @ sight[k]))
            assert tilt == pytest.approx(inc, abs=0.05), name
            # Its part on the sky is across the major axis.
            assert _sky_angle(normals[k], ra, dec) == pytest.approx(
                (pa_ + 90) % 180, abs=0.05
            ), name
        assert (rows["flags"] & structure.TILT_GUESSED == 0).all()
        # Sb and Sbc are one broad type (`brightness.broad_type`).
        assert rows["type"].tolist() == [4, 4, 4, 4]

    def test_the_inclination_from_the_axis_ratio(self):
        # An Sbc disc at b/a 0.5, and one thinner than its own thickness.
        table = _table(axis_ratio=[0.5, 0.01], position_angle=[30.0, 30.0])
        rows, _ = structure.shape_rows(table, np.full(2, 0.01), np.zeros(2))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        sight = structure.sky_axes(np.zeros(2), np.zeros(2))[0]
        q0 = rows["thickness"][0] / 255
        cos_i = math.sqrt((0.25 - q0**2) / (1 - q0**2))
        assert -normals[0] @ sight[0] == pytest.approx(cos_i, abs=3e-3)
        assert -normals[1] @ sight[1] == pytest.approx(0, abs=1e-4)
        assert (rows["flags"] == structure.INCLINATION_FROM_AXIS_RATIO).all()

    def test_with_no_orientation_the_hash_picks_one(self):
        n = 4000
        table = _table(ra=[0.0] * n)
        rows, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        assert (rows["flags"] & structure.TILT_GUESSED).all()
        again, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        assert np.array_equal(rows["normal_u"], again["normal_u"])
        # Even over the sphere: |cos i| even in [0, 1].
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        cos_i = np.abs(normals[:, 0])
        assert np.mean(cos_i) == pytest.approx(0.5, abs=0.02)
        assert np.mean(cos_i < 0.1) == pytest.approx(0.1, abs=0.02)

    def test_with_no_position_angle_the_inclination_stays(self):
        n = 200
        table = _table(ra=[0.0] * n, axis_ratio=[0.5] * n)
        rows, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        guessed = structure.TILT_GUESSED | structure.INCLINATION_FROM_AXIS_RATIO
        assert (rows["flags"] == guessed).all()
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        q0 = rows["thickness"] / 255
        cos_i = np.sqrt((0.25 - q0**2) / (1 - q0**2))
        assert np.abs(normals[:, 0]) == pytest.approx(cos_i, abs=3e-3)

    def test_the_near_side_is_either(self):
        n = 2000
        table = _table(ra=[0.0] * n, position_angle=[0.0] * n, inclination=[60.0] * n)
        rows, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        # PA 0 at RA 0, Dec 0: the sky minor axis is east, +y.
        assert np.mean(normals[:, 1] > 0) == pytest.approx(0.5, abs=0.05)

    def test_an_elliptical_stores_its_major_axis_and_axis_ratio(self):
        table = _table(
            morphological_type=["E3"],
            axis_ratio=[0.7],
            position_angle=[45.0],
        )
        rows, _ = structure.shape_rows(table, np.array([0.01]), np.zeros(1))
        major = structure.from_octahedral(rows["normal_u"], rows["normal_v"])[0]
        assert _sky_angle(major, 0.0, 0.0) == pytest.approx(45, abs=0.01)
        assert major[0] == pytest.approx(0, abs=1e-4)
        assert rows["thickness"][0] == round(0.7 * 255)
        assert rows["bulge"][0] == 255
        assert rows["type"][0] == 1

    def test_by_type(self):
        table = _table(
            morphological_type=pa.array(["S0", "Sc", "Im", None]),
            inclination=[50.0] * 4,
            position_angle=[10.0] * 4,
        )
        rows, _ = structure.shape_rows(table, np.full(4, 0.01), np.zeros(4))
        assert rows["type"].tolist() == [2, 5, 6, 0]
        assert rows["flags"].tolist() == [0, 0, 0, structure.TYPE_UNKNOWN]

    def test_each_galaxy_draws_within_the_scatter_of_its_type(self):
        n = 4000
        table = _table(
            ra=[0.0] * n,
            morphological_type=pa.array(["Sc"] * n),
            inclination=[50.0] * n,
            position_angle=[10.0] * n,
        )
        rows, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        h_per_z0 = 0.5 / (rows["thickness"] / 255)
        bulge = rows["bulge"] / 255
        for values, (median, low, high), tolerance in (
            (h_per_z0, structure.H_PER_Z0["Scd"], 0.06),
            (bulge, structure.BULGE_SHARE["Scd"], 0.006),
        ):
            assert np.median(values) == pytest.approx(median, abs=tolerance)
            assert np.percentile(values, 16) == pytest.approx(low, abs=2 * tolerance)
            assert np.percentile(values, 84) == pytest.approx(high, abs=2 * tolerance)
        again, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        assert np.array_equal(rows["thickness"], again["thickness"])


class TestSaloBulges:
    """A galaxy with a model of Salo et al. 2015 takes its own B/T and n at
    quality 4 or 5, and its own Re / h at 5; any other value is its type's."""

    @staticmethod
    def _rows(types, share, index, ratio, quality):
        n = len(types)
        table = _table(
            morphological_type=pa.array(types),
            inclination=[50.0] * n,
            position_angle=[10.0] * n,
            bulge_share=share,
            bulge_sersic_index=index,
            bulge_radius_ratio=ratio,
            bulge_fit_quality=pa.array(quality, pa.int8()),
        )
        return structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))

    @staticmethod
    def _index(rows) -> np.ndarray:
        return structure.from_log_byte(rows["bulge_index"], structure.INDEX_LOW)

    @staticmethod
    def _ratio(rows) -> np.ndarray:
        return structure.from_log_byte(rows["bulge_ratio"], structure.RATIO_LOW)

    @staticmethod
    def _flags(rows, bit) -> list[bool]:
        return [bool(f & bit) for f in rows["flags"]]

    def test_m51_carries_its_own(self):
        rows, _ = self._rows(["SAbc"], [0.128], [0.995], [21.62 / 84.2], [5])
        assert rows["bulge"][0] == round(0.128 * 255)
        assert self._index(rows)[0] == pytest.approx(0.995, rel=0.011)
        assert self._ratio(rows)[0] == pytest.approx(21.62 / 84.2, rel=0.011)
        both = structure.BULGE_SHARE_MEASURED | structure.BULGE_SHAPE_MEASURED
        assert rows["flags"][0] & both == both

    def test_quality_4_takes_b_t_and_n_and_3_nothing(self):
        # NGC 7814 (Q 4, table 7: B/T 0.898, n 4.909, Re 51.30″ over h 47.41″),
        # and the same model at Q 3.
        rows, counted = self._rows(
            ["SAab", "SAab"], [0.898] * 2, [4.909] * 2, [51.30 / 47.41] * 2, [4, 3]
        )
        assert rows["bulge"][0] == round(0.898 * 255)
        assert self._index(rows) == pytest.approx(
            [4.909, structure.BULGE_INDEX["Sab"]], rel=0.011
        )
        assert self._ratio(rows) == pytest.approx(
            [structure.BULGE_RATIO["Sab"]] * 2, rel=0.011
        )
        assert self._flags(rows, structure.BULGE_SHARE_MEASURED) == [True, False]
        assert self._flags(rows, structure.BULGE_SHAPE_MEASURED) == [False, False]
        assert counted["bulge Re/h of quality 4"].tolist() == [True, False]

    def test_a_fit_at_its_limit_or_with_no_radius_is_no_measure(self):
        # Table 7: ESO 79-3 (Q 4) n 20.000, NGC 4050 n 19.109, NGC 4051 n 0.017,
        # NGC 2780 Re 0.00″; NGC 4682 n 0.052 is below the byte.
        rows, counted = self._rows(
            ["SBa", "SBab", "SABbc", "SBb", "SAa"],
            [0.264, 0.137, 0.149, 0.017, 0.009],
            [20.0, 19.109, 0.017, 2.366, 0.052],
            [295.79 / 14.73, 172.09 / 32.79, 2.26 / 44.75, 0.0, 1.60 / 21.82],
            [4, 5, 5, 5, 5],
        )
        assert rows["bulge"].tolist() == [
            round(v * 255) for v in (0.264, 0.137, 0.149, 0.017, 0.009)
        ]
        index = self._index(rows)
        assert index[:3] == pytest.approx(
            [structure.BULGE_INDEX[t] for t in ("Sab", "Sab", "Sbc")], rel=0.011
        )
        assert index[3] == pytest.approx(2.366, rel=0.011)
        assert index[4] == structure.from_log_byte(0, structure.INDEX_LOW)
        # NGC 4050's Re / h (5.2) is of the same failed fit.
        assert self._ratio(rows)[1:4] == pytest.approx(
            [structure.BULGE_RATIO[t] for t in ("Sab", "Sbc", "Sbc")], rel=0.011
        )
        assert counted["bulge n at a fit limit"].tolist() == [1, 1, 1, 0, 0]
        assert counted["bulge Re/h of radius 0"].tolist() == [0, 0, 0, 1, 0]
        assert counted["bulge n clipped"].tolist() == [0, 0, 0, 0, 1]
        assert self._flags(rows, structure.BULGE_SHAPE_MEASURED) == [
            False,
            False,
            False,
            False,
            True,
        ]

    def test_a_model_with_no_bulge_has_none(self):
        rows, _ = self._rows(["Sc"], [0.0], [math.nan], [math.nan], [5])
        assert rows["bulge"][0] == 0
        assert self._index(rows)[0] == pytest.approx(
            structure.BULGE_INDEX["Scd"], rel=0.011
        )
        assert rows["flags"][0] & structure.BULGE_SHARE_MEASURED
        assert not rows["flags"][0] & structure.BULGE_SHAPE_MEASURED

    def test_a_model_that_is_all_bulge(self):
        # A spiral's bulge takes the galaxy's half-light radius; an
        # elliptical takes the n, and one of a bulge and a disc does not.
        rows, _ = self._rows(
            ["S0", "E1", "E1"],
            [1.0, 1.0, 0.6],
            [5.5, 5.5, 2.0],
            [math.nan] * 3,
            [5] * 3,
        )
        assert rows["bulge"].tolist() == [255, 255, 255]
        assert self._ratio(rows)[0] == pytest.approx(
            structure.EXPONENTIAL_HALF_LIGHT, rel=0.011
        )
        assert self._index(rows) == pytest.approx([5.5, 5.5, 4.0], rel=0.011)
        assert self._flags(rows, structure.BULGE_SHAPE_MEASURED) == [
            True,
            True,
            False,
        ]

    def test_the_log_bytes(self):
        values = np.geomspace(0.13, 31, 50)
        back = structure.from_log_byte(
            structure.log_byte(values, structure.INDEX_LOW), structure.INDEX_LOW
        )
        assert np.abs(back / values - 1).max() < 2 ** (0.5 / structure.LOG_STEPS) - 1
        # Past the ends the byte holds the end.
        assert structure.log_byte(np.array([1e-3, 1e3]), 3).tolist() == [0, 255]


class TestShapeRange:
    """A node's shape range is the largest reach of its rows, in its parent's
    header too."""

    def test_assign(self, monkeypatch):
        positions = np.array(
            [[1.0, 1.0, 1.0], [-3000.0, 2000.0, 100.0], [-3000.1, 2000.0, 100.0]]
        )
        keys = render.morton_keys(galaxy_tree.TREE, *positions.T)
        ranges = np.array([5e4, 10.0, 1.0], np.float32)
        reach = np.array([0.0, 2.0, 7.0], np.float32)
        monkeypatch.setattr(render, "NODE_ROWS", 1)
        _, nodes = render.assign(galaxy_tree.TREE, keys, ranges, reach)
        by_name = {node.name: node for node in nodes}
        root = by_name["r"]
        assert root.shape_range == 0
        for node in nodes:
            for k in range(8):
                child = by_name.get(node.name + str(k))
                expected = 0.0 if child is None else child.shape_range
                assert node.child_shape_range[k] == expected
        assert sorted(node.shape_range for node in nodes) == [0.0, 2.0, 7.0]
        info = root.info(shapes=True)
        assert len(info) == render.NODE_INFO.size + render.SHAPE_INFO.size
        assert len(root.info(shapes=False)) == render.NODE_INFO.size
