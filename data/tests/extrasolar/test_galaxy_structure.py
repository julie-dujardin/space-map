"""Tests for the level-1 shapes of galaxies (`galaxies/structure.py`)."""

import math

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.export.extrasolar import galaxy_tree, render
from space_map_data.extrasolar.galaxies import structure
from tests.extrasolar.test_galaxy_bake import _script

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
        "shape_source": ["hecate"] * n,
        "morphological_type": ["Sbc"] * n,
        "disc_axis_ratio": nan,
        "disc_position_angle": nan,
        "moment_axis_ratio": nan,
        "moment_position_angle": nan,
        "kinematic_inclination": nan,
        "kinematic_position_angle": nan,
        "near_side": nan,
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

    def test_the_outer_disc_of_salo_wins(self):
        # M 51: HECATE's PA 163° and inclination 22°, Salo's PA 39.1° and b/a
        # 0.84; a second row with Salo's PA only (an uncertain inclination).
        table = _table(
            ra=[202.4696, 202.4696],
            dec=[47.1952, 47.1952],
            position_angle=[163.0, 163.0],
            inclination=[22.0, 22.0],
            disc_axis_ratio=[0.84, math.nan],
            disc_position_angle=[39.1, 39.1],
        )
        rows, counted = structure.shape_rows(table, np.full(2, 0.01), np.zeros(2))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        angle, tilt = structure.sky_geometry(
            np.array([202.4696] * 2),
            np.array([47.1952] * 2),
            normals,
            np.zeros(2, bool),
        )
        q0 = rows["thickness"] / 255
        own = structure.hubble_inclination(np.array([0.84]), q0[:1])[0]
        assert angle == pytest.approx([39.1, 39.1], abs=0.05)
        assert tilt == pytest.approx([own, 22.0], abs=0.05)
        assert rows["flags"][0] & structure.INCLINATION_FROM_AXIS_RATIO
        assert not rows["flags"][1] & structure.INCLINATION_FROM_AXIS_RATIO
        assert counted["disc position angle of salo-2015"].tolist() == [True, True]
        assert counted["disc inclination of salo-2015"].tolist() == [True, False]

    def test_the_tilted_rings_win(self):
        # M 81: THINGS i 59.0° and receding side 330.2°, over Salo's outer
        # disc (PA 156.3°, b/a 0.543) and HECATE's.
        table = _table(
            ra=[148.8882],
            dec=[69.0653],
            position_angle=[157.0],
            inclination=[62.0],
            disc_axis_ratio=[0.543],
            disc_position_angle=[156.3],
            kinematic_inclination=[59.0],
            kinematic_position_angle=[330.2],
        )
        rows, counted = structure.shape_rows(table, np.full(1, 0.01), np.zeros(1))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        angle, tilt = structure.sky_geometry(
            np.array([148.8882]), np.array([69.0653]), normals, np.zeros(1, bool)
        )
        assert angle == pytest.approx([150.2], abs=0.05)
        assert tilt == pytest.approx([59.0], abs=0.05)
        assert not rows["flags"][0] & structure.INCLINATION_FROM_AXIS_RATIO
        assert counted["kinematic inclination"].tolist() == [True]
        assert counted["disc inclination of salo-2015"].tolist() == [False]
        assert counted["disc position angle of salo-2015"].tolist() == [False]

    def test_the_moments_of_sga_follow_salo(self):
        # NGC 4565: HECATE's PA 135.5° and i 86°, SGA-2020's moments PA 134.7°
        # and b/a 0.169. Then Salo's PA with no reliable b/a over the moments,
        # and Salo's PA and b/a over them.
        table = _table(
            ra=[189.0866] * 3,
            dec=[25.9876] * 3,
            position_angle=[135.5] * 3,
            inclination=[86.0] * 3,
            moment_axis_ratio=[0.169] * 3,
            moment_position_angle=[134.7] * 3,
            disc_axis_ratio=[math.nan, math.nan, 0.3],
            disc_position_angle=[math.nan, 136.0, 136.0],
        )
        rows, counted = structure.shape_rows(table, np.full(3, 0.01), np.zeros(3))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        angle, tilt = structure.sky_geometry(
            np.array([189.0866] * 3),
            np.array([25.9876] * 3),
            normals,
            np.zeros(3, bool),
        )
        q0 = rows["thickness"] / 255
        moments = structure.hubble_inclination(np.full(2, 0.169), q0[:2])
        salo = structure.hubble_inclination(0.3, q0[2])
        assert angle == pytest.approx([134.7, 136.0, 136.0], abs=0.05)
        assert tilt == pytest.approx([*moments, salo], abs=0.05)
        assert (rows["flags"] == structure.INCLINATION_FROM_AXIS_RATIO).all()
        assert counted["moment position angle of sga-2020"].tolist() == [
            True,
            False,
            False,
        ]
        assert counted["moment inclination of sga-2020"].tolist() == [
            True,
            True,
            False,
        ]

    def test_sga_and_hyperleda_agreeing_over_a_low_salo_take_its_place(self):
        # NGC 1300: Salo b/a 0.835, PA 106.1°; SGA-2020 b/a 0.558, PA 98.7°;
        # HyperLEDA (HECATE) b/a 0.514. NGC 4314: Salo 0.937, PA 51.6°;
        # SGA-2020 0.760, PA 139.6°; HyperLEDA 0.964. NGC 1672: Salo 0.894,
        # PA 148.5°; SGA-2020 0.602, PA 90.7°; HyperLEDA 0.883. Salo is under
        # the mean of the two by over 10° only for NGC 1672, where they
        # disagree. Row 3 is NGC 1300 with the shape group of another catalogue.
        table = _table(
            axis_ratio=[0.514, 0.964, 0.883, 0.514],
            position_angle=[104.6, 0.0, 154.9, 104.6],
            shape_source=["hecate", "hecate", "hecate", "lvg"],
            disc_axis_ratio=[0.835, 0.937, 0.894, 0.835],
            disc_position_angle=[106.1, 51.6, 148.5, 106.1],
            moment_axis_ratio=[0.558, 0.760, 0.602, 0.558],
            moment_position_angle=[98.7, 139.6, 90.7, 98.7],
        )
        rows, counted = structure.shape_rows(table, np.full(4, 0.01), np.zeros(4))
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        angle, tilt = structure.sky_geometry(
            np.zeros(4), np.zeros(4), normals, np.zeros(4, bool)
        )
        q0 = rows["thickness"] / 255
        moments = structure.hubble_inclination(0.558, q0[0])
        salo = structure.hubble_inclination(np.array([0.937, 0.894, 0.835]), q0[1:])
        assert angle == pytest.approx([98.7, 51.6, 148.5, 106.1], abs=0.05)
        assert tilt == pytest.approx([moments, *salo], abs=0.05)
        assert counted[
            "disc geometry of salo-2015 under sga-2020 and hyperleda"
        ].tolist() == [True, False, False, False]
        assert counted["moment inclination of sga-2020"].tolist() == [
            True,
            False,
            False,
            False,
        ]

    def test_the_moments_outrank_a_measured_map(self):
        # Row 0 has moments, row 1 none: the map's geometry fills row 1 only.
        # Row 1's card has the third view table.
        table = _table(
            moment_axis_ratio=[0.5, math.nan], moment_position_angle=[30.0, math.nan]
        )
        imaged = {
            "rest_gr": np.array([0.6, 0.6]),
            "position_angle": np.array([80.0, 80.0]),
            "axis_ratio": np.array([0.7, 0.7]),
            "inclination": np.array([46.0, 46.0]),
            "dust_view": np.array([np.nan, 3.0]),
        }
        rows, counted = structure.shape_rows(
            table, np.full(2, 0.01), np.zeros(2), imaged
        )
        assert (rows["flags"] & structure.HAS_IMAGE).all()
        assert rows["dust_view"].tolist() == [0, 3]
        normals = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        angle, tilt = structure.sky_geometry(
            np.zeros(2), np.zeros(2), normals, np.zeros(2, bool)
        )
        own = structure.hubble_inclination(0.5, rows["thickness"][0] / 255)
        assert angle == pytest.approx([30.0, 80.0], abs=0.05)
        assert tilt == pytest.approx([own, 46.0], abs=0.05)
        assert not (rows["flags"] & structure.TILT_GUESSED).any()
        assert counted["geometry of the image"].tolist() == [False, True]
        assert counted["geometry of the image outranked (rebake)"].tolist() == [
            True,
            False,
        ]

    def test_an_ellipticals_axis_ratio_from_the_moments(self):
        table = _table(
            morphological_type=["E3", "E3"],
            axis_ratio=[0.7, 0.7],
            position_angle=[45.0, 45.0],
            moment_axis_ratio=[0.62, math.nan],
            moment_position_angle=[50.0, math.nan],
        )
        rows, _ = structure.shape_rows(table, np.full(2, 0.01), np.zeros(2))
        majors = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        assert _sky_angle(majors[0], 0.0, 0.0) == pytest.approx(50, abs=0.01)
        assert rows["thickness"].tolist() == [round(0.62 * 255), round(0.7 * 255)]

    def test_sky_geometry_reads_back_the_orientation(self):
        rng = np.random.default_rng(3)
        n = 500
        ra, dec = rng.uniform(0, 360, n), rng.uniform(-89, 89, n)
        angle, tilt = rng.uniform(0, 180, n), rng.uniform(0, 90, n)
        near = rng.choice([-1.0, 1.0], n)
        normal, major = structure.orientation(ra, dec, tilt, angle, near)
        found = structure.sky_geometry(ra, dec, normal, np.zeros(n, bool))
        apart = (found[0] - angle + 90) % 180 - 90
        # A face-on disc has no position angle.
        assert np.abs(apart[tilt > 1]).max() < 1e-6
        np.testing.assert_allclose(found[1], tilt, atol=1e-6)
        found = structure.sky_geometry(ra, dec, major, np.ones(n, bool))
        assert np.abs((found[0] - angle + 90) % 180 - 90).max() < 1e-6
        assert np.isnan(found[1]).all()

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

    def test_a_measured_near_side_is_nearer(self):
        # M 31 and two discs at PA 120: near side NW, SW, and NE.
        table = _table(
            ra=[10.68, 150.0, 150.0],
            dec=[41.27, -30.0, -30.0],
            position_angle=[35.0, 120.0, 120.0],
            inclination=[72.0, 50.0, 50.0],
            near_side=[315.0, 225.0, 45.0],
        )
        rows, counted = structure.shape_rows(table, np.full(3, 0.01), np.zeros(3))
        sight, north, east = structure.sky_axes(
            table["ra"].to_numpy(), table["dec"].to_numpy()
        )
        normal = structure.from_octahedral(rows["normal_u"], rows["normal_v"])
        side = np.radians(table["near_side"].to_numpy())[:, None]
        toward = np.cos(side) * north + np.sin(side) * east
        # The disc's own direction toward that side comes nearer than its centre.
        in_disc = toward - np.einsum("ij,ij->i", toward, normal)[:, None] * normal
        assert (np.einsum("ij,ij->i", in_disc, sight) < 0).all()
        assert (rows["flags"] & structure.NEAR_SIDE_MEASURED).all()
        assert counted["near side"].sum() == 3

    def test_a_near_side_along_the_major_axis_is_no_side(self):
        table = _table(
            position_angle=[45.0, 45.0],
            inclination=[60.0, 60.0],
            near_side=[45.0, 90.0],
        )
        rows, counted = structure.shape_rows(table, np.full(2, 0.01), np.zeros(2))
        assert list(rows["flags"] & structure.NEAR_SIDE_MEASURED) == [0, 1]
        assert counted["near side along the major axis"].tolist() == [True, False]

    def test_a_near_side_needs_a_position_angle_not_from_the_hash(self):
        n = 20
        table = _table(inclination=[50.0] * n, near_side=[90.0] * n)
        rows, counted = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n))
        assert not (rows["flags"] & structure.NEAR_SIDE_MEASURED).any()
        assert counted["near side of a position angle from the hash"].all()
        assert not counted["near side along the major axis"].any()
        # The position angle that the bake measured is not the hash's.
        imaged = {
            "rest_gr": np.full(n, 0.6),
            "position_angle": np.zeros(n),
            "axis_ratio": np.full(n, 0.6),
            "inclination": np.full(n, 50.0),
            "dust_view": np.full(n, np.nan),
        }
        rows, _ = structure.shape_rows(table, np.full(n, 0.01), np.zeros(n), imaged)
        assert (rows["flags"] & structure.NEAR_SIDE_MEASURED).all()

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


class TestContainerFixtures:
    """The shape rows of the frontend's container fixtures
    (`scripts/generate_extrasolar_container_fixtures.py`) build from the
    columns that `shape_rows` reads."""

    def test_the_fixture_rows_build(self):
        rows = _script("generate_extrasolar_container_fixtures").shape_rows()
        assert len(rows["normal_u"]) == 5
