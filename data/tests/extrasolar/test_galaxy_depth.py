"""Modelled depths of galaxy members."""

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.extrasolar.galaxies import cosmology, depth, distance, images, tree
from space_map_data.extrasolar.nebulae import distances
from space_map_data.extrasolar.registry import Registry, ingest_name
from space_map_data.extrasolar.sources.magellanic import CloudHosts
from space_map_data.extrasolar.store import region_file
from tests.extrasolar.test_galaxy_structure import _table


def host(**columns):
    return _table(
        **{
            "diameter": [120.0],
            "position_angle": [0.0],
            "inclination": [60.0],
            "near_side": [90.0],
            "near_side_source": ["iye-2019"],
            "kinematics_source": [None],
            "disc_source": [None],
            "moments_source": [None],
            **columns,
        }
    )


def test_minor_axis_and_rim():
    rays = cosmology.unit_vectors(np.array([0.25, -0.25, 0.6, 180]), np.zeros(4))
    scale, sources = depth.disc(host(), rays, None)
    assert scale[0] < 1 < scale[1]
    assert np.isnan(scale[2:]).all()
    assert sources == {
        "depth_pa": "hecate",
        "depth_tilt": "hecate",
        "depth_side": "iye-2019",
    }
    assert np.isnan(depth.disc(host(morphological_type=["E"]), rays, None)[0]).all()


def test_card_measurement_fills_missing_angles():
    row = host(position_angle=[np.nan], inclination=[np.nan])
    card = {
        "frame": "disc",
        "half_arcsec": [3600, 3600],
        "geometry_source": images.MEASURED,
        "position_angle": 0.0,
        "inclination": 60.0,
        "axis_ratio": 0.5,
        "credit": "Survey",
    }
    rays = cosmology.unit_vectors(np.array([0.25, 2.0]), np.zeros(2))
    scale, sources = depth.disc(row, rays, card)
    assert scale[0] < 1 and np.isnan(scale[1])
    assert sources["depth_pa"] == sources["depth_tilt"] == "Survey"


def test_hash_side_and_kinematics():
    row = host(
        near_side=[np.nan], kinematic_inclination=[45.0], kinematics_source=["oh-2015"]
    )
    rays = cosmology.unit_vectors(np.array([0.2, -0.2]), np.zeros(2))
    scale, sources = depth.disc(row, rays, None)
    assert sources == {"depth_pa": "hecate", "depth_tilt": "oh-2015"}
    assert abs(scale[0] - 1) == pytest.approx(np.radians(0.2), rel=0.01)
    np.testing.assert_allclose(
        scale, depth.disc(row, rays[::-1], None)[0][::-1], rtol=1e-14
    )


@pytest.mark.parametrize("near", [1, -1])
def test_warp_round_trip(near):
    rings = np.array([[0, 0, 60], [900, 0, 60], [3000, 6, 56]])
    card = {
        "frame": "disc",
        "format": 2,
        "geometry_source": "shape row",
        "rings": rings.tolist(),
        "half_arcsec": [3000, 3000],
        "position_angle": 0,
        "rings_credit": {"credit": "Example"},
    }
    x, y = np.array([100.0, 1600.0, 200.0]), np.array([500.0, -1600.0, 2800.0])
    east, north, *_ = images.ring_map(rings, x, y)
    tilt = np.interp(np.hypot(x, y), rings[:, 0], rings[:, 2])
    points = (
        np.stack([-near * y * np.sin(np.radians(tilt)), east, north], axis=1)
        * depth.ARCSEC
    )
    points[:, 0] += 1
    lengths = np.linalg.norm(points, axis=1)
    scale, sources = depth.disc(
        host(near_side=[90.0 * near]), points / lengths[:, None], card
    )
    assert scale == pytest.approx(lengths, abs=1e-12)
    assert sources["depth_rings"] == "Example"
    distant = cosmology.unit_vectors(np.array([0.0]), np.array([3.0]))
    assert np.isnan(depth.disc(host(), distant, card)[0][0])


def test_halo_is_stable_and_scales_with_projected_radius():
    ids = np.arange(10000)
    sight = np.array([1.0, 0.0, 0.0])

    def draw(ra, keys):
        rays = cosmology.unit_vectors(np.full(len(keys), ra), np.zeros(len(keys)))
        return (depth.halo(keys, rays, sight) - np.cos(np.radians(ra))) / np.sin(
            np.radians(ra)
        )

    z = draw(0.1, ids)
    np.testing.assert_allclose(z, draw(1.0, ids[::-1])[::-1], atol=1e-12)
    assert abs(np.median(z)) < 0.03
    assert np.mean(np.abs(z) <= 1) == pytest.approx(0.5 + 1 / np.pi, abs=0.015)


def test_catalogue_host_is_inherited_and_own_wins(tmp_path, monkeypatch):
    registry = Registry(tmp_path)
    monkeypatch.setattr(depth, "CARD_ROOT", tmp_path)
    ids = np.arange(2, 6)
    for slug, rows in [
        ("redshift", host()),
        (
            "metadata",
            pa.table(
                {"id": ids, "class": ["globular cluster"] * 2 + ["star cluster"] * 2}
            ),
        ),
    ]:
        directory = registry.tables_dir / slug / ingest_name(1)
        directory.mkdir(parents=True)
        pq.write_table(rows, region_file(directory, 0))
    galaxies = distance.Adopted(np.array([1.0]), np.array([0.01]), pa.array(["trgb"]))
    clouds = CloudHosts({}, dict)
    rows = pa.table(
        {
            "id": ids,
            "ra": [0.2, 0.2, 0.1, 3.0],
            "dec": [0.0] * 4,
            "distance": [900000.0, 950000.0, None, None],
            "distance_error": [100.0] * 4,
            "distance_method": ["host", "cmd", None, None],
            "age": [np.nan] * 4,
        }
    )
    adopted, credits = tree._cluster_distances(
        registry, 1, rows, ids, np.ones(4, int), np.array([1]), galaxies, 0, clouds
    )
    assert adopted.method.to_pylist() == ["halo", "cmd", "disc", "host"]
    assert adopted.distance[1:] == pytest.approx(
        [
            0.95,
            1 / (np.cos(np.radians(0.1)) + np.sqrt(3) * np.sin(np.radians(0.1))),
            1.0,
        ]
    )
    assert credits["depth_side"].to_pylist() == [None, None, "iye-2019", None]
    nebula = rows.slice(2).drop(["age"])
    for column in distances.EXTENDED_COLUMNS:
        if column not in nebula.column_names:
            nebula = nebula.append_column(
                column,
                pa.nulls(
                    2, pa.bool_() if column == "distance_low_accuracy" else pa.string()
                ),
            )
    result, _ = distances.columns(
        registry, 1, nebula, {}, np.ones(2, int), np.array([1]), galaxies, 0, clouds
    )
    assert result["adopted_method"].to_pylist() == ["disc", "host"]
    assert result["adopted_low_accuracy"].to_pylist() == [True, False]
    assert result["depth_pa"].to_pylist() == ["hecate", None]


def test_sky_card():
    rays = cosmology.unit_vectors(np.array([0.05]), np.zeros(1))
    scale, sources = depth.disc(
        host(inclination=[85.0]), rays, {"frame": "sky", "geometry_source": "shape row"}
    )
    assert scale[0] == pytest.approx(1 / np.cos(np.radians(0.05)))
    assert not sources


def test_cloud_nebula(tmp_path):
    from tests.extrasolar.test_magellanic import stubs

    registry = Registry(tmp_path)
    directory = registry.tables_dir / "metadata" / ingest_name(1)
    directory.mkdir(parents=True)
    pq.write_table(
        pa.table(
            {
                "id": [1, 2, 3, 4],
                "class": [
                    "planetary nebula",
                    "H II region",
                    "protoplanetary nebula",
                    "symbiotic nebula",
                ],
            }
        ),
        region_file(directory, 0),
    )
    rows = pa.table(
        {
            "id": [1, 2, 3, 4],
            "ra": [80.0] * 4,
            "dec": [-70.0] * 4,
            "distance": [np.nan] * 4,
            "distance_error": [np.nan] * 4,
        }
    )
    for col in distances.EXTENDED_COLUMNS:
        if col not in rows.column_names:
            rows = rows.append_column(
                col,
                pa.nulls(
                    4, pa.bool_() if col == "distance_low_accuracy" else pa.string()
                ),
            )
    galaxies = distance.Adopted(
        np.array([0.049]), np.array([0.001]), pa.array(["trgb"])
    )
    out, _ = distances.columns(
        registry,
        1,
        rows,
        {},
        np.ones(4, int),
        np.array([1]),
        galaxies,
        0,
        CloudHosts({1: "lmc"}, stubs),
    )
    assert out["adopted_low_accuracy"].to_pylist() == [True] * 4
    # The nebulae of evolved stars are old, an H II region young.
    assert out["magellanic_population"].to_pylist() == ["old", "young", "old", "old"]
    assert out["magellanic_warp"].to_pylist() == pytest.approx([0, 0.4, 0, 0])
    assert out["magellanic_floored"].to_pylist() == [True] * 4
