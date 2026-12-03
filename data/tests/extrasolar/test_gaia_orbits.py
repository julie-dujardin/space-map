"""Tests for the Gaia DR4 orbit solutions and masses of table 2."""

from collections.abc import Sequence

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.sources import gaia_orbits
from space_map_data.extrasolar.sources.gaia_orbits import (
    SOLUTION_ORDER,
    Orbits,
    parse_vectors,
)
from space_map_data.extrasolar.tables import (
    BINARY_ORBIT,
    METADATA,
    NSS_ASTROMETRY,
    POINT_SOURCE,
)

# The published types of nss_two_body_orbit and nss_masses that are not a
# float, as the downloads keep them.
PUBLISHED_TYPES = {
    "solution_id": pa.int64(),
    "source_id": pa.int64(),
    "solution_type": pa.string(),
    "original_solution_types": pa.list_(pa.string()),
    "subtype": pa.string(),
    "bit_index": pa.int64(),
    "correlations": pa.list_(pa.float32()),
    "flags": pa.int64(),
    "temperature_ratio_definition": pa.int16(),
    "rv_used": pa.int16(),
    "tuwe_uncertainty_rescaled": pa.bool_(),
    **{
        name: pa.list_(pa.field("element", item, nullable=False))
        for name, item in (
            ("mass_function", pa.float32()),
            ("highest_peaks_ratio", pa.float32()),
            ("n_significant_periods", pa.int32()),
        )
    },
}


def _published(fields: Sequence[pa.Field], rows: list[dict]) -> dict[str, pa.Array]:
    columns = {}
    for field in fields:
        name = gaia_orbits.PUBLISHED.get(field.name, field.name)
        kind = PUBLISHED_TYPES.get(name)
        if kind is None:
            kind = pa.float64() if pa.types.is_floating(field.type) else field.type
        columns[name] = pa.array([row.get(name) for row in rows], kind)
    return columns


def solutions(rows: list[dict]) -> pa.Table:
    """nss_two_body_orbit rows with every published column; the rest null."""
    columns = {"source_id": pa.array([r["source_id"] for r in rows], pa.int64())}
    columns |= _published(gaia_orbits.ORBIT_GROUP.columns, rows)
    return pa.table(columns)


def solution(source_id: int, kind: str, **values) -> dict:
    """A solution, by published names."""
    return {
        "source_id": source_id,
        "solution_type": kind,
        "solution_id": 6917528997577384320,
        "correlations": [0.5, float("nan"), -0.25],
        "period": 200.0 + source_id,
    } | values


# A mass row: source_id, combination method, m1 and optionally m1_ref.
MassRow = tuple[int, str, float] | tuple[int, str, float, str]


def masses(rows: list[MassRow]) -> pa.Table:
    """nss_masses rows."""
    columns = {"source_id": pa.array([r[0] for r in rows], pa.int64())}
    columns |= _published(
        gaia_orbits.MASS_GROUP.columns,
        [
            {"combination_method": r[1], "m1": r[2], "m1_ref": (*r, None)[3]}
            for r in rows
        ],
    )
    return pa.table(columns)


def build(rows: list[dict], mass_rows: Sequence[MassRow] = ()) -> Orbits:
    return Orbits.build(solutions(rows).column, masses(list(mass_rows)))


class TestTable:
    """The columns of table 2 against the published tables."""

    def test_every_published_column_is_stored(self):
        published = set(solutions([]).column_names) - {"source_id"}
        # The live data model: 114 columns, source_id among them.
        assert len(published) == 113
        names = {
            v: k for k, v in gaia_orbits.PUBLISHED.items() if k != "mass_correlations"
        }
        stored = {names.get(name, name) for name in published}
        assert stored == {f.name for f in gaia_orbits.ORBIT_GROUP.columns}
        assert {
            "m1",
            "m2_upper",
            "fluxratio",
            "combination_method",
            "flag",
            "exoplanet_candidate_hrd_proba",
            "mass_correlations",
        } <= set(BINARY_ORBIT.schema.names)

    def test_no_column_of_dr3_only(self):
        names = set(BINARY_ORBIT.schema.names)
        assert not names & {"orbit_release", "c_thiele_innes", "input_period_error"}
        assert {group.sources for group in BINARY_ORBIT.groups} == {("gaia-dr4",)}

    def test_the_astrometry_does_not_clash_with_point_source(self):
        names = {f.name for f in BINARY_ORBIT.group_fields}
        others = {f.name for t in (POINT_SOURCE, METADATA) for f in t.group_fields}
        assert not names & others
        assert NSS_ASTROMETRY["pmra_error"] == "pmra_nss_error"

    def test_every_solution_type_names_its_mass_terms(self):
        assert set(gaia_orbits.METHOD_TERMS) == set(SOLUTION_ORDER)
        assert len(set(SOLUTION_ORDER)) == 14

    def test_every_published_combination_method_names_a_type(self):
        # doc_nss/ssec_dm_nss_masses: the methods of two-body solutions.
        published = (
            "ASTROSPECTROSB2",
            "ORBITAL_SB2",
            "ECLIPSINGSPECTROSB2",
            "ECLIPSING_SB2",
            "ASTROSPECTROSB1_M1",
            "ORBITAL_SB1_M1",
            "ECLIPSINGSPECTROSB1_M1",
            "ECLIPSING_SB1_M1",
            "SB2_M1",
            "VIMO_M2",
            "VIMO_M1",
            "ORBITAL_M1",
            "SB1_M1",
        )
        keys, _ = gaia_orbits._method_ranks(pa.array(published))
        assert {key.split("|")[0] for key in keys} == set(published)

    def test_families(self):
        assert gaia_orbits.ASTROMETRIC == {
            "AstroSpectroSB2",
            "AstroSpectroSB1",
            "Orbital",
            "VIMO",
            "OrbitalAlternative",
        }
        assert "OrbitalPoorlyConstrained" in gaia_orbits.WITHHELD
        assert {"EclipsingSpectroSB1", "EclipsingSpectroSB2"} <= gaia_orbits.ECLIPSING
        assert gaia_orbits.family("SB1ScanAngleK12") == "spectroscopic"

    def test_reference_epoch(self):
        # J2017.5 as JD.
        assert gaia_orbits.REFERENCE_JD == 2_451_545.0 + 17.5 * 365.25


class TestVectors:
    """The published correlation vectors as float32 lists."""

    def test_nan_entries_stay_and_an_empty_vector_is_empty(self):
        parsed = parse_vectors(pa.array(["[1.5,NaN,-0.25]", "[]", None, "[3]"]))
        values = parsed.to_pylist()
        assert values[0][0] == 1.5 and np.isnan(values[0][1]) and values[0][2] == -0.25
        assert values[1:] == [[], None, [3.0]]
        assert parsed.type == pa.list_(pa.float32())

    def test_text_arrays_of_names(self):
        text = pa.chunked_array([pa.array(['["EclipsingBinary", "SB1"]', "[]", None])])
        parsed = gaia_orbits._lists(text, pa.list_(pa.string()))
        assert parsed.to_pylist() == [["EclipsingBinary", "SB1"], [], None]

    def test_a_column_that_is_no_array_fails(self):
        with pytest.raises(TypeError, match="cannot read a int64 column"):
            gaia_orbits._lists(pa.chunked_array([[1]]), pa.list_(pa.string()))


class TestSelection:
    """One solution per source, by the priority of the solution types."""

    def test_the_astrometric_solution_wins_and_the_others_are_listed(self):
        orbits = build(
            [
                solution(9, "SB1"),
                solution(5, "SB1"),
                solution(5, "Orbital", ra=10.0, parallax=2.5),
                solution(7, "EclipsingBinary"),
                solution(7, "SB2ScanAngleK1"),
                solution(7, "OrbitalAlternative"),
                solution(8, "AstroSpectroSB1"),
                solution(8, "OrbitalAlternative"),
            ]
        )
        rows = orbits.rows
        assert rows["source_id"].to_pylist() == [5, 7, 8, 9]
        assert rows["nss_solution_type"].to_pylist() == [
            "Orbital",
            "OrbitalAlternative",
            "AstroSpectroSB1",
            "SB1",
        ]
        assert rows["left_out"].to_pylist() == [
            ["SB1"],
            ["SB2ScanAngleK1", "EclipsingBinary"],
            ["OrbitalAlternative"],
            [],
        ]
        assert rows["ra_nss"][0].as_py() == 10.0
        assert rows["parallax_nss"][0].as_py() == 2.5
        assert rows["period"].to_pylist()[0] == 205.0
        assert orbits.counts["solutions"] == 8 and orbits.counts["sources"] == 4

    def test_pulsations_and_poor_orbits_are_left_out(self):
        orbits = build(
            [
                solution(1, "Pulsation"),
                solution(2, "PulsationScanAngleK1"),
                solution(2, "SB1", subtype="Circular"),
                solution(3, "SB2ScanAngleK1"),
                solution(3, "AstroSpectroSB2", pos_ascending_node=200.0),
                solution(4, "VIMO"),
                solution(4, "OrbitalPoorlyConstrained"),
            ]
        )
        rows = orbits.rows
        assert rows["source_id"].to_pylist() == [2, 3, 4]
        assert rows["nss_solution_type"].to_pylist() == [
            "SB1",
            "AstroSpectroSB2",
            "VIMO",
        ]
        assert rows["left_out"].to_pylist() == [[], ["SB2ScanAngleK1"], []]
        assert rows["subtype"].to_pylist() == ["Circular", None, None]
        assert rows["pos_ascending_node"].to_pylist()[1] == 200.0
        assert orbits.counts["not_binary"] == 2
        assert orbits.counts["poorly_constrained"] == 1
        assert orbits.counts["solutions"] == 7

    def test_a_star_with_only_a_poor_orbit_has_no_orbit_row(self):
        orbits = build(
            [solution(5, "OrbitalPoorlyConstrained", parallax=8.0)],
            [(5, "ORBITAL_M1", 1.0)],
        )
        assert orbits.rows.num_rows == 0
        assert orbits.counts["mass_rows_without_solution"] == 1

    def test_renamed_and_list_columns(self):
        rows = build(
            [
                solution(
                    1,
                    "EclipsingSpectroSB1",
                    original_solution_types=["EclipsingBinary", "SB1"],
                    gof=1.5,
                    eclipse_time_primary=0.25,
                    r_sphere_sum=0.5,
                )
            ]
        ).rows
        assert rows["original_solution_types"].to_pylist() == [
            ["EclipsingBinary", "SB1"]
        ]
        assert rows["goodness_of_fit"].to_pylist() == [1.5]
        assert rows["ecl_time_primary"].to_pylist() == [0.25]
        assert rows["r_spher_sum"].to_pylist() == [0.5]
        vector = rows["corr_vec"].to_pylist()[0]
        assert vector[0] == 0.5 and np.isnan(vector[1])

    def test_two_value_arrays(self):
        rows = build(
            [
                solution(
                    1,
                    "SB1",
                    mass_function=[0.125, float("nan")],
                    highest_peaks_ratio=[float("nan"), 1.5],
                    n_significant_periods=[12, 1],
                )
            ]
        ).rows
        mass_function = rows["mass_function"].to_pylist()[0]
        assert mass_function[0] == 0.125 and np.isnan(mass_function[1])
        ratio = rows["highest_peaks_ratio"].to_pylist()[0]
        assert np.isnan(ratio[0]) and ratio[1] == 1.5
        assert rows["n_significant_periods"].to_pylist() == [[12, 1]]
        assert rows.schema.field("n_significant_periods").type == pa.list_(pa.int32())

    def test_large_integers_are_kept_exactly(self):
        flags = (1 << 57) | (1 << 6)
        rows = build([solution(1, "SB1", flags=flags, bit_index=127)]).rows
        assert rows["solution_id"].to_pylist() == [6917528997577384320]
        assert rows["flags"].to_pylist() == [flags]
        assert rows.schema.field("flags").type == pa.uint64()
        assert rows["bit_index"].to_pylist() == [127]

    def test_an_unknown_solution_type_stops_the_build(self):
        with pytest.raises(ValueError, match="no rank: \\['Triple'\\]"):
            build([solution(1, "Triple")])

    def test_a_dr3_type_has_no_rank(self):
        with pytest.raises(ValueError, match="no rank: \\['SB1C'\\]"):
            build([solution(1, "SB1C")])

    def test_no_solutions(self):
        orbits = build([])
        assert orbits.rows.num_rows == 0
        assert orbits.rows.schema.field("corr_vec").type == pa.list_(pa.float32())


class TestMasses:
    """The mass rows join by source; a second row names the kept solution."""

    def test_join(self):
        orbits = build(
            [
                solution(1, "Orbital"),
                solution(1, "SB2"),
                solution(2, "Orbital"),
                solution(2, "SB1"),
                solution(3, "AstroSpectroSB1"),
                solution(4, "SB1"),
            ],
            [
                (1, "SB2_M1", 0.5),
                (1, "ORBITAL_M1", 1.5),
                (2, "SB1_M1", 2.0),
                (3, "ASTROSPECTROSB1_M1", 3.0),
            ],
        )
        assert orbits.rows["m1"].to_pylist() == [1.5, 2.0, 3.0, None]
        assert orbits.rows["combination_method"].to_pylist() == [
            "ORBITAL_M1",
            "SB1_M1",
            "ASTROSPECTROSB1_M1",
            None,
        ]
        assert orbits.counts["mass_rows_left_out"] == 1
        # Source 2 keeps the Orbital solution and the SB1 masses.
        assert orbits.counts["masses_from_another_solution"] == 1

    def test_a_mass_row_without_a_solution_is_left_out(self):
        orbits = build([solution(1, "SB1")], [(1, "SB1_M1", 1.0), (2, "SB1_M1", 2.0)])
        assert orbits.rows["m1"].to_pylist() == [1.0]
        assert orbits.counts["mass_rows_without_solution"] == 1

    def test_the_closest_method_wins(self):
        orbits = build(
            [
                solution(1, "AstroSpectroSB1"),
                solution(2, "AstroSpectroSB1"),
                solution(3, "EclipsingSpectroSB2"),
            ],
            [
                (1, "ORBITAL_M1", 0.5),
                (1, "ASTROSPECTROSB1_M1", 1.0),
                (2, "ASTROSPECTROSB1_M1", 2.0),
                (2, "ORBITAL_M1", 0.5),
                (3, "ECLIPSING_SB2", 0.5),
                (3, "ECLIPSINGSPECTROSB2", 3.0),
            ],
        )
        assert orbits.rows["m1"].to_pylist() == [1.0, 2.0, 3.0]
        assert orbits.counts["mass_rows_left_out"] == 3

    def test_masses_of_no_two_body_solution_are_not_used(self):
        orbits = build(
            [
                solution(1, "SB1"),
                solution(2, "SB1"),
                solution(3, "SB1"),
                solution(4, "Orbital"),
                solution(5, "SB1"),
            ],
            [
                # A resolved pair, an RVS orbit and an outer orbit.
                (1, "PAIR_M1", 1.0),
                (2, "ORBITAL_LIA_M1", 2.0),
                (3, "SB1_M1", 3.0, "Multiple"),
                # Named, so kept with its RVS orbit.
                (4, "ORBITAL_LIA_M1", 4.0),
                # Another two-body solution of the source.
                (5, "ORBITAL_M1", 5.0),
            ],
        )
        assert orbits.rows["m1"].to_pylist() == [None, None, None, 4.0, 5.0]
        assert orbits.counts["mass_rows_not_two_body"] == 3
        assert orbits.counts["masses_from_another_solution"] == 1


class TestRegion:
    """The solutions of one region file."""

    def test_a_region_logs_no_mass_warnings(self, caplog):
        orbits = Orbits.region(
            solutions([solution(1, "SB1")]),
            masses([(1, "SB1_M1", 1.0), (9, "SB1_M1", 2.0)]),
        )
        assert orbits.counts["mass_rows_without_solution"] == 1
        assert not caplog.records

    def test_region_without_files(self):
        assert Orbits.region(None, None).rows.num_rows == 0
        orbits = Orbits.region(solutions([solution(1, "SB1")]), None)
        assert orbits.rows["m1"].to_pylist() == [None]


class TestJoin:
    """The columns of table 2 on the stars, and the report of a pass."""

    def test_stars_without_an_orbit_get_nulls(self):
        orbits = build([solution(5, "Orbital"), solution(9, "SB1")])
        stars = pa.table(
            {
                "source_id": pa.array([9, 4, 5], pa.int64()),
                # A DR3 match gives no orbit.
                "dr3_source_id": pa.array([None, 9, None], pa.int64()),
            }
        )
        joined = orbits.join(stars)
        assert joined["nss_solution_type"].to_pylist() == ["SB1", None, "Orbital"]
        assert joined["corr_vec"].to_pylist()[1] is None
        assert set(gaia_orbits.COLUMNS) <= set(joined.column_names)
        assert "left_out" not in joined.column_names

    def test_report_counts_rows_left_out_and_outside(self):
        orbits = build(
            [
                solution(1, "Orbital"),
                solution(1, "SB1"),
                solution(2, "SB1"),
                solution(3, "EclipsingBinary"),
            ]
        )
        report = orbits.report(np.array([1, 2]))
        assert report["joined"] == 2
        assert report["joined_by_family"] == {"astrometric": 1, "spectroscopic": 1}
        assert report["left_out_by_pair"] == {"Orbital over SB1": 1}
        assert report["outside"] == 1
        assert report["outside_by_family"] == {"eclipsing": 1}
