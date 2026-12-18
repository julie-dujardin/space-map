"""Tests for the one placement rule of the export and the ingest report."""

from collections.abc import Sequence

import pyarrow as pa

from space_map_data.extrasolar.placement import (
    COLUMNS,
    TIMING_COLUMNS,
    placement,
    star_distance,
    with_distance_group,
    with_orbit_parallax,
)

GAIA, ARCHIVE = "gaia-dr4", "nasa-exoplanet-archive"
HIPPARCOS, SIMBAD = "hipparcos-2007", "simbad"
NUMBERS = {
    "parallax",
    "parallax_error",
    "ruwe",
    "distance",
    "distance_lower",
    "distance_upper",
    "host_distance",
}


def table(**columns: Sequence) -> pa.Table:
    """The columns that `placement` reads, null where not given."""
    n = len(next(iter(columns.values())))
    return pa.table(
        {
            name: pa.array(
                columns.get(name, [None] * n),
                pa.float32()
                if name in NUMBERS
                else pa.bool_()
                if name == "unreliable_astrometry"
                else pa.string(),
            )
            for name in COLUMNS
        }
    )


def test_the_steps_in_order():
    rows = [
        # (astrometry, parallax, error, RUWE, Hipparcos, SIMBAD, host distance,
        #  distance, distance source)
        (GAIA, 10.0, 0.1, 1.0, None, None, None, None, None),
        # A flagged host at its catalogue distance.
        (GAIA, 10.0, 0.1, 2.0, None, None, 50.0, None, None),
        # A flagged star that Hipparcos saw, at its suspect parallax.
        (GAIA, 10.0, 0.1, 2.0, "hipparcos-2007", None, None, None, None),
        (ARCHIVE, 1.0, 1.0, None, None, None, 300.0, None, None),
        (None, None, None, None, None, None, 4000.0, None, None),
        # A DR4 star that fails the DR4 cut, with a weak parallax.
        (GAIA, 1.0, 1.0, 2.0, None, None, None, None, None),
        # A flagged star that no other catalogue saw.
        (GAIA, 10.0, 0.1, 2.0, None, None, None, None, None),
        # A weak DR4 row in a cluster.
        (GAIA, 1.0, 1.0, 1.0, None, None, None, 200.0, "hunt-reffert-2024"),
        # A distance from a paper comes before a good parallax.
        (GAIA, 10.0, 0.1, 1.0, None, None, None, 300.0, "literature"),
        # The distance group comes before the catalogue distance.
        (GAIA, 10.0, 0.1, 2.0, None, "simbad", 50.0, 400.0, "reyle-2021"),
    ]
    columns = list(zip(*rows, strict=True))
    found = placement(
        table(
            astrometry_source=columns[0],
            parallax=columns[1],
            parallax_error=columns[2],
            ruwe=columns[3],
            unreliable_astrometry=[False if a == GAIA else None for a in columns[0]],
            hipparcos_photometry_source=columns[4],
            simbad_photometry_source=columns[5],
            host_distance=columns[6],
            host_star_source=[ARCHIVE if d else None for d in columns[6]],
            distance=columns[7],
            distance_source=columns[8],
        )
    )
    assert found.positioned.tolist() == [
        True,
        True,
        True,
        False,
        False,
        False,
        True,
        False,
        True,
        True,
    ]
    assert found.flagged.tolist() == [
        False,
        True,
        True,
        False,
        False,
        True,
        True,
        False,
        False,
        True,
    ]
    assert found.by_parallax.nonzero()[0].tolist() == [0]
    assert found.by_group.nonzero()[0].tolist() == [7, 8, 9]
    assert found.by_catalogue.nonzero()[0].tolist() == [1, 3, 4]
    assert found.by_suspect.nonzero()[0].tolist() == [2]
    assert (~found.placed).nonzero()[0].tolist() == [5, 6]


def test_a_more_precise_measured_parallax_in_the_group_wins():
    rows = [
        # (astrometry, parallax, error, distance, lower, upper, source, method)
        # α Cen B: Hipparcos 2007 ±3%, the 10 pc sample ±0.2%.
        (HIPPARCOS, 796.92, 25.9, 1.3459, 1.3435, 1.3483, "reyle-2021", "parallax"),
        (HIPPARCOS, 10.0, 0.1, 100.0, 95.0, 105.0, "reyle-2021", "parallax"),
        # Against Gaia astrometry, the group must be twice as precise.
        (GAIA, 10.0, 0.5, 100.0, 99.0, 101.0, "reyle-2021", "parallax"),
        (GAIA, 10.0, 0.15, 100.0, 99.0, 101.0, "ultracoolsheet", "parallax"),
        (SIMBAD, 10.0, 0.15, 100.0, 99.0, 101.0, "ultracoolsheet", "parallax"),
        # SIMBAD's parallax is Gaia DR2's.
        (HIPPARCOS, 10.0, 0.5, 100.0, 99.0, 101.0, "simbad-parallax", "parallax"),
        # A distance from photometry or from a cluster stays below the parallax.
        (GAIA, 10.0, 0.5, 100.0, 99.0, 101.0, "ultracoolsheet", "photometric"),
        (GAIA, 10.0, 0.5, 100.0, 99.0, 101.0, "hunt-reffert-2024", "cluster"),
        # Without both bounds, the group's error is unknown.
        (GAIA, 10.0, 0.5, 100.0, None, 101.0, "ultracoolsheet", "parallax"),
    ]
    columns = list(zip(*rows, strict=True))
    found = placement(
        table(
            astrometry_source=columns[0],
            parallax=columns[1],
            parallax_error=columns[2],
            distance=columns[3],
            distance_lower=columns[4],
            distance_upper=columns[5],
            distance_source=columns[6],
            distance_method=columns[7],
        )
    )
    assert found.by_group.nonzero()[0].tolist() == [0, 2, 4]
    assert found.by_parallax.nonzero()[0].tolist() == [1, 3, 5, 6, 7, 8]


def test_an_x_ray_binary_parallax_competes_and_its_cluster_outranks():
    """A radio parallax competes with the 5% Gaia parallax on its relative
    error, with no GAIA_MARGIN: 4% wins, 6% loses. The cluster's distance
    wins, as its point is in the cluster. A paper's or a catalogue's distance
    stays below a 5σ parallax, however precise."""
    methods = ["parallax", "parallax", "independent", "cluster", None]
    found = placement(
        table(
            astrometry_source=[GAIA] * 5,
            parallax=[10.0] * 5,
            parallax_error=[0.5] * 5,
            distance=[100.0] * 5,
            distance_lower=[96.0, 94.0, 99.9, 80.0, 99.9],
            distance_upper=[104.0, 106.0, 100.1, 120.0, 100.1],
            distance_source=["fortin-lmxb"] * 5,
            distance_method=methods,
        )
    )
    assert found.by_group.tolist() == [True, False, False, True, False]
    assert found.by_parallax.tolist() == [False, True, True, False, True]


def test_a_pulsar_parallax_competes_with_no_margin():
    """A pulsar's own parallax (4%) beats a 5% Gaia parallax. A catalogue's
    copy of Gaia must be twice as precise. A pulsar's cluster stays below."""
    found = placement(
        table(
            astrometry_source=[GAIA] * 3,
            parallax=[10.0] * 3,
            parallax_error=[0.5] * 3,
            distance=[100.0] * 3,
            distance_lower=[96.0, 96.0, 99.0],
            distance_upper=[104.0, 104.0, 101.0],
            distance_source=["atnf-psrcat", "reyle-2021", "atnf-psrcat"],
            distance_method=["parallax", "parallax", "cluster"],
        )
    )
    assert found.by_group.tolist() == [True, False, False]


def test_a_gaia_or_cloud_distance_of_an_x_ray_binary_stays_below_the_parallax():
    """Fortin's Gaia distance comes from a prior, and a Cloud's distance from
    its galaxy. A 5σ parallax outranks either, however precise, and either
    places a row with no 5σ parallax."""
    for method in ("geometric", "galaxy"):
        found = placement(
            table(
                astrometry_source=[GAIA] * 2,
                parallax=[10.0, 1.0],
                parallax_error=[0.5, 0.5],
                distance=[100.0, 1000.0],
                distance_lower=[99.0, 990.0],
                distance_upper=[101.0, 1010.0],
                distance_source=["watchdog"] * 2,
                distance_method=[method] * 2,
            )
        )
        assert found.by_parallax.tolist() == [True, False]
        assert found.by_group.tolist() == [False, True]


def test_an_x_ray_binary_distance_places_a_flagged_star():
    """A flagged Gaia star that only an X-ray binary reaches renders at the
    binary's distance. A good 5σ parallax still outranks a Gaia distance."""
    found = placement(
        table(
            astrometry_source=[GAIA] * 2,
            parallax=[10.0, 10.0],
            parallax_error=[0.5, 0.5],
            ruwe=[2.0, 1.0],
            unreliable_astrometry=[False] * 2,
            distance=[100.0, 100.0],
            distance_lower=[99.0, 99.0],
            distance_upper=[101.0, 101.0],
            distance_source=["fortin-lmxb"] * 2,
            distance_method=["geometric"] * 2,
        )
    )
    assert found.flagged.tolist() == [True, False]
    assert found.by_group.tolist() == [True, False]
    assert found.by_parallax.tolist() == [False, True]
    assert not found.by_suspect.any()


def test_a_pulsar_takes_its_timing_distance():
    """A row with no distance group takes its timing row's distance, method
    and source, and that places it. A row with a group keeps it, and a timing
    row with no distance gives nothing."""
    rows = table(
        astrometry_source=[GAIA] * 4,
        parallax=[0.1] * 4,
        parallax_error=[0.5] * 4,
        distance=[None, 400.0, None, None],
        distance_source=[None, "reyle-2021", None, None],
    ).add_column(0, "id", pa.array([1, 2, 3, 4], pa.int64()))
    timing = pa.table(
        {
            "id": pa.array([3, 2, 1], pa.int64()),
            "distance": pa.array([None, 900.0, 2500.0], pa.float32()),
            "distance_lower": pa.array([1000.0, None, None], pa.float32()),
            "distance_upper": pa.array([9000.0, None, None], pa.float32()),
            "distance_method": ["bounds", "ymw16", "ymw16"],
            "distance_source": ["atnf-psrcat"] * 3,
        }
    )
    assert timing.column_names == list(TIMING_COLUMNS)
    found = with_distance_group(rows, timing)
    assert found["distance"].to_pylist() == [2500.0, 400.0, None, None]
    assert found["distance_method"].to_pylist() == ["ymw16", None, None, None]
    assert found["distance_source"].to_pylist() == [
        "atnf-psrcat",
        "reyle-2021",
        None,
        None,
    ]
    assert found["distance_lower"].to_pylist() == [None, None, None, None]
    where = placement(found)
    assert where.by_group.tolist() == [True, True, False, False]
    assert star_distance(with_orbit_parallax(found, None), where)[0][0] == 2500.0


def test_poor_cloud_astrometry_still_renders():
    result = placement(
        table(
            astrometry_source=[GAIA],
            parallax=[1.0],
            parallax_error=[0.1],
            ruwe=[2.0],
            unreliable_astrometry=[False],
            distance=[50000.0],
            distance_lower=[49000.0],
            distance_upper=[51000.0],
            distance_source=["magellanic-clouds"],
            distance_method=["surface"],
        )
    )
    assert result.by_group.tolist() == [True]
