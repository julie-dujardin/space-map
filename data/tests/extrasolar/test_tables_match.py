import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.ids import encode
from space_map_data.extrasolar.match import Pairs, PositionMatcher, assign
from space_map_data.extrasolar.tables import (
    BAUMGARDT,
    BICA_2020,
    COSMICFLOWS_4,
    EXTENDED,
    GALAXY_GROUP,
    HECATE,
    HUNT_REFFERT_CLUSTERS,
    LVG,
    METADATA,
    MOCADB,
    NED_LVS,
    POINT_SOURCE,
    POPULATION,
    REDSHIFT,
    SHEN_2025,
    TABLES,
    UCC,
    WISE_HII,
    WRIGHT,
    ColumnGroup,
    Ranking,
    TableDef,
    merge_by_source_order,
    method_rank,
    source_rank,
)
from tests.extrasolar.conftest import POINT


class TestMerge:
    """One row per ID, each group from the first source that has it."""

    def test_source_order(self):
        a, b, c = (encode(0, 1, cell) for cell in (500, 20, 7))
        rows = pa.table(
            {
                "id": [a, a, b, c],
                "source": ["hip", "gaia", "hip", "gaia"],
                "ra": [1.0, 2.0, 3.0, None],
                "dec": [1.0, 2.0, 3.0, None],
                "parallax": pa.array([1, 2, 3, None], pa.float32()),
                "g": pa.array([None, None, None, None], pa.float32()),
                "hp": pa.array([9, None, 8, None], pa.float32()),
            }
        )
        merged = merge_by_source_order(POINT, rows)
        # c has no value in any group, so it has no row; rows sort by cell.
        assert merged["id"].to_pylist() == [b, a]
        assert merged["ra"].to_pylist() == [3.0, 2.0]
        assert merged["astrometry_source"].to_pylist() == ["hip", "gaia"]
        assert merged["photometry_source"].to_pylist() == [None, None]
        assert merged["hp"].to_pylist() == [8.0, 9.0]
        assert merged["hip_photometry_source"].to_pylist() == ["hip", "hip"]
        assert merged.schema.names == POINT.schema.names

    @pytest.mark.parametrize(
        ("dr4_parallax", "hipparcos", "expected"),
        [
            (10.0, True, "gaia-dr4"),
            (2.0, True, "hipparcos-2007"),
            (None, True, "hipparcos-2007"),
            (2.0, False, "gaia-dr4"),
        ],
    )
    def test_a_weak_dr4_parallax_ranks_below_hipparcos(
        self, dr4_parallax, hipparcos, expected
    ):
        star = encode(0, 1, 5)
        found = [
            {"source": "gaia-dr4", "parallax": dr4_parallax, "parallax_error": 1.0},
            {"source": "hipparcos-2007", "parallax": 8.0, "parallax_error": 0.5},
        ][: 2 if hipparcos else 1]
        columns = {"id": [star] * len(found), "source": [r["source"] for r in found]}
        for group in POINT_SOURCE.groups:
            for field in group.columns:
                values = [
                    r.get(field.name, 1.0 if field.name in ("ra", "dec") else None)
                    for r in found
                ]
                columns[field.name] = pa.array(values, field.type)
        merged = merge_by_source_order(POINT_SOURCE, pa.table(columns))
        assert merged["astrometry_source"].to_pylist() == [expected]

    def test_a_source_outside_the_order_is_ignored(self):
        rows = pa.table(
            {
                "id": [encode(0, 1, 3)],
                "source": ["other"],
                "ra": [1.0],
                "dec": [1.0],
                "parallax": pa.array([1], pa.float32()),
                "g": pa.array([1], pa.float32()),
                "hp": pa.array([1], pa.float32()),
            }
        )
        assert merge_by_source_order(POINT, rows).num_rows == 0

    def test_definition_checks(self):
        group = ColumnGroup("a", (pa.field("x", pa.float32()),), ("s",))
        with pytest.raises(ValueError):
            TableDef(31, "bad", (group,))
        with pytest.raises(ValueError):
            TableDef(2, "twice", (group, ColumnGroup("b", group.columns, ("s",))))

    def test_the_smallest_best_by_wins_before_the_source_order(self):
        group = ColumnGroup(
            "d",
            (pa.field("d", pa.float32()), pa.field("d_error", pa.float32())),
            ("first", "second", "third"),
            best_by="d_error",
        )
        table = TableDef(5, "t", (group,))
        a, b = encode(0, 5, 1), encode(0, 5, 2)
        rows = pa.table(
            {
                "id": [a, a, a, b, b, b],
                "source": ["first", "second", "third"] * 2,
                "d": pa.array([10, 11, 12, 20, 21, 22], pa.float32()),
                "d_error": pa.array([2, 1, 1, None, None, 3], pa.float32()),
            }
        )
        merged = merge_by_source_order(table, rows)
        # A tie goes to the source order, and a value with no error ranks last.
        assert merged["d_source"].to_pylist() == ["second", "third"]
        assert merged["d"].to_pylist() == [11.0, 22.0]

    def test_a_ranking_takes_the_rank_then_the_relative_error(self):
        group = ColumnGroup(
            "d",
            (
                pa.field("d", pa.float32()),
                pa.field("d_error", pa.float32()),
                pa.field("method", pa.string()),
            ),
            ("first", "second", "third"),
            ranking=Ranking(method_rank("method"), "d_error", "d"),
        )
        table = TableDef(5, "t", (group,))
        a, b, c, d = (encode(0, 5, i) for i in range(1, 5))
        rows = pa.table(
            {
                "id": [a, a, b, b, c, c, d, d],
                "source": ["first", "second"] * 2
                + ["first", "third"]
                + ["first", "second"],
                "d": pa.array([10, 11, 10, 40, 10, 12, 10, 12], pa.float32()),
                "d_error": pa.array([0.1, 2, 1, 2, 1, None, 1, 4], pa.float32()),
                "method": ["tully-fisher", "trgb", "tully-fisher", "fundamental-plane"]
                + ["sn-ia", "cepheid", "sn-ia", "trgb"],
            }
        )
        merged = merge_by_source_order(table, rows)
        # A: TRGB outranks Tully-Fisher. B: 2 of 40 beats 1 of 10. C: a
        # Cepheid with no error and D: a TRGB at 33% rank BROAD.
        assert merged["d_source"].to_pylist() == ["second", "second", "first", "first"]

    def test_a_modulus_error_past_a_quarter_of_the_distance_is_weak(self):
        # NGC 6684: the LVG's TRGB at ±1.50 mag, Cosmicflows-4's SBF at ±0.24.
        merged = _ranked(
            REDSHIFT,
            "measured_distance",
            {
                "id": [1, 1, 2, 2],
                "source": [LVG, COSMICFLOWS_4] * 2,
                "distance_modulus": [30.05, 30.69, 30.05, 30.69],
                "distance_modulus_error": [1.5, 0.24, 0.5, 0.1],
                "measured_distance_method": ["trgb", "sbf"] * 2,
            },
        )
        # 0.5 mag is 23%.
        assert merged["measured_distance_source"].to_pylist() == [COSMICFLOWS_4, LVG]

    def test_a_mocadb_model_distance_ranks_as_having_no_error(self):
        merged = _ranked(
            POPULATION,
            "distance",
            {
                "id": [1, 1, 2, 2, 3, 3, 3, 4, 4],
                "source": [HUNT_REFFERT_CLUSTERS, MOCADB] * 2
                + [HUNT_REFFERT_CLUSTERS, MOCADB, BAUMGARDT]
                + [HUNT_REFFERT_CLUSTERS, MOCADB],
                "distance": [2000, 1900, 30000, 2000, 32568, 1521, 94840, 178000, 2804],
                "distance_error": [100, 152, 15000, 160, 52961, 122, 3230, 514000, 224],
                "distance_method": ["parallax", "kinematic-model"] * 3
                + ["measured", "parallax", "kinematic-model"],
            },
        )
        # B: MOCAdb's error is a typical one, not its own. C: Palomar 3. D:
        # HSC 500, a parallax distance not larger than its error.
        assert merged["distance_source"].to_pylist() == [
            HUNT_REFFERT_CLUSTERS,
            HUNT_REFFERT_CLUSTERS,
            BAUMGARDT,
            MOCADB,
        ]

    def test_a_value_not_larger_than_its_error_comes_last(self):
        # UGC 10310: NED-LVS's secondary average 17.34 ± 411.8 mag. 2.17 mag
        # is an error of 100%.
        merged = _ranked(
            REDSHIFT,
            "measured_distance",
            {
                "id": [1, 2, 2, 3, 3],
                "source": [NED_LVS, NED_LVS, HECATE, NED_LVS, HECATE],
                "distance_modulus": [17.34, 30.0, 30.5, 30.0, 30.5],
                "distance_modulus_error": [411.8, 2.18, 0.5, 2.16, 0.5],
                "measured_distance_method": ["secondary-average"] * 3
                + ["secondary-average", "membership"],
            },
        )
        # It stands alone, and after a source of last resort.
        assert merged["measured_distance_source"].to_pylist() == [
            NED_LVS,
            HECATE,
            NED_LVS,
        ]
        assert merged["distance_modulus_error"].to_pylist() == pytest.approx(
            [411.8, 0.5, 2.16]
        )

    def test_an_age_not_larger_than_its_error_still_ranks(self):
        # Hunt & Reffert's 4 Myr from its 1.6 and 10 Myr percentiles, against
        # Bica 2020's 20 Myr with no error; MOCAdb's 31.6 ± 45 Myr.
        merged = _ranked(
            POPULATION,
            "age",
            {
                "id": [1, 1, 2],
                "source": [HUNT_REFFERT_CLUSTERS, BICA_2020, MOCADB],
                "age": [4, 20, 31.6],
                "age_error": [4.2, None, 45],
            },
        )
        assert merged["age_source"].to_pylist() == [HUNT_REFFERT_CLUSTERS, MOCADB]
        assert merged["age"].to_pylist() == pytest.approx([4, 31.6])

    def test_a_cluster_distance_not_larger_than_its_error_stays_only_alone(self):
        # NGC 6885: the UCC's isochrone 600 ± 1,213 pc.
        merged = _ranked(
            POPULATION,
            "distance",
            {
                "id": [1, 2, 2],
                "source": [UCC, UCC, MOCADB],
                "distance": [600, 600, 590],
                "distance_error": [1213, 1213, None],
                "distance_method": ["isochrone", "isochrone", "kinematic-model"],
            },
        )
        assert merged["distance_source"].to_pylist() == [UCC, MOCADB]
        assert merged["distance_error"].to_pylist()[0] == pytest.approx(1213)

    def test_a_tie_goes_to_the_better_method(self):
        # [PDS2022] 118: the UCC's isochrone 3.2 kpc ± 0 and MOCAdb's model
        # 753 pc both count as having no error.
        merged = _ranked(
            POPULATION,
            "distance",
            {
                "id": [1, 1],
                "source": [MOCADB, UCC],
                "distance": [753.2, 3200],
                "distance_error": [60.3, 0],
                "distance_method": ["kinematic-model", "isochrone"],
            },
        )
        assert merged["distance_source"].to_pylist() == [UCC]

    def test_an_error_of_zero_counts_as_none(self):
        # HSC 1894: the UCC's isochrone 2240 pc ± 0, MOCAdb's model 1900 pc.
        merged = _ranked(
            POPULATION,
            "distance",
            {
                "id": [1, 1, 1],
                "source": [UCC, MOCADB, HUNT_REFFERT_CLUSTERS],
                "distance": [2240, 1900, 802],
                "distance_error": [0, 152, 300],
                "distance_method": ["isochrone", "kinematic-model", "parallax"],
            },
        )
        # The parallax at 37% ranks BROAD and beats two values with none.
        assert merged["distance_source"].to_pylist() == [HUNT_REFFERT_CLUSTERS]

    def test_a_range_or_a_limit_stands_only_where_no_source_gives_an_age(self):
        # A paper's limit loses to a survey's age with no error; MOCAdb's
        # printed "1-10" stands alone, with no age and no error.
        merged = _ranked(
            POPULATION,
            "age",
            {
                "id": [1, 1, 2],
                "source": [WRIGHT, UCC, MOCADB],
                "age": [None, 12, None],
                "age_error": [None, None, None],
                "age_lower": [None, None, 1],
                "age_upper": [10, None, 10],
            },
        )
        assert merged["age_source"].to_pylist() == [UCC, MOCADB]
        assert merged["age"].to_pylist() == pytest.approx([12, None])
        assert merged["age_error"].to_pylist() == [None, None]
        assert merged["age_lower"].to_pylist() == pytest.approx([None, 1])
        assert merged["age_upper"].to_pylist() == pytest.approx([None, 10])

    def test_the_narrowest_range_wins_then_a_limit_then_the_source_order(self):
        merged = _ranked(
            POPULATION,
            "age",
            {
                "id": [1, 1, 2, 2, 3, 3],
                "source": [HUNT_REFFERT_CLUSTERS, MOCADB, WRIGHT, MOCADB]
                + [WRIGHT, BICA_2020],
                "age_lower": [1, 10, None, 10, None, 1000],
                "age_upper": [100, 20, 10, 100, 10, None],
            },
        )
        assert merged["age_source"].to_pylist() == [MOCADB, MOCADB, WRIGHT]

    def test_a_weak_paper_age_ranks_with_the_surveys(self):
        merged = _ranked(
            POPULATION,
            "age",
            {
                "id": [1, 1, 2, 2, 3, 3],
                "source": [WRIGHT, HUNT_REFFERT_CLUSTERS] * 3,
                "age": [10, 12, 10, 12, 10, 12],
                "age_error": [6, 5, None, 5, 4, 1],
            },
        )
        assert merged["age_source"].to_pylist() == [
            HUNT_REFFERT_CLUSTERS,
            HUNT_REFFERT_CLUSTERS,
            WRIGHT,
        ]

    def test_a_nebula_parallax_without_error_ranks_broad(self):
        # [ABB2014] WISE G020.966-00.455: Shen 2025 gives 220 pc and no error.
        merged = _ranked(
            EXTENDED,
            "distance",
            {
                "id": [1, 1],
                "source": [SHEN_2025, WISE_HII],
                "distance": [220.0, 12480.0],
                "distance_error": [None, 254.0],
                "distance_method": ["parallax", "kinematic"],
                "distance_low_accuracy": [False, True],
            },
        )
        assert merged["distance_source"].to_pylist() == [WISE_HII]

    def test_a_nebula_distance_not_larger_than_its_error_comes_last(self):
        merged = _ranked(
            EXTENDED,
            "distance",
            {
                "id": [1, 1, 2],
                "source": [SHEN_2025, WISE_HII, WISE_HII],
                "distance": [220.0, 12480.0, 12480.0],
                "distance_error": [None, 13000.0, 13000.0],
                "distance_method": ["parallax", "kinematic", "kinematic"],
                "distance_low_accuracy": [False, True, True],
            },
        )
        assert merged["distance_source"].to_pylist() == [SHEN_2025, WISE_HII]

    def test_a_ranking_by_source(self):
        group = ColumnGroup(
            "d",
            (pa.field("d", pa.float32()), pa.field("d_error", pa.float32())),
            ("first", "second"),
            ranking=Ranking(source_rank({"second": 0, "first": 1}), "d_error", "d"),
        )
        table = TableDef(5, "t", (group,))
        a = encode(0, 5, 1)
        rows = pa.table(
            {
                "id": [a, a],
                "source": ["first", "second"],
                "d": pa.array([10, 10], pa.float32()),
                "d_error": pa.array([0.1, 2], pa.float32()),
            }
        )
        assert merge_by_source_order(table, rows)["d_source"].to_pylist() == ["second"]

    def test_a_ranking_names_columns_of_its_group(self):
        with pytest.raises(ValueError):
            ColumnGroup(
                "a",
                (pa.field("x", pa.float32()),),
                ("s",),
                ranking=Ranking(source_rank({}), "x_error"),
            )

    def test_a_source_of_last_resort_fills_only_gaps(self):
        group = ColumnGroup(
            "w",
            (pa.field("w", pa.float32()), pa.field("partial", pa.bool_())),
            ("first", "last"),
            best_by="partial",
            last_resort=("last",),
        )
        table = TableDef(5, "t", (group,))
        a, b = encode(0, 5, 1), encode(0, 5, 2)
        rows = pa.table(
            {
                "id": [a, a, b, b],
                "source": ["first", "last"] * 2,
                "w": pa.array([10, 11, None, 21], pa.float32()),
                "partial": [True, False, None, False],
            }
        )
        merged = merge_by_source_order(table, rows)
        # A partial value of another source beats a complete one of last resort.
        assert merged["w_source"].to_pylist() == ["first", "last"]
        assert merged["w"].to_pylist() == [10.0, 21.0]

    def test_best_by_is_a_column_of_its_group(self):
        with pytest.raises(ValueError):
            ColumnGroup("a", (pa.field("x", pa.float32()),), ("s",), best_by="y")


def _ranked(table: TableDef, name: str, rows: dict) -> pa.Table:
    """The merge of the group `name` of `table` on `rows`: the IDs as
    serials, the sources and some of the group's columns, the others null."""
    group = table.group(name)
    ids = [encode(0, table.number or 1, serial) for serial in rows["id"]]
    columns = {"id": ids, "source": rows["source"]}
    for field in group.columns:
        columns[field.name] = pa.array(
            rows.get(field.name, [None] * len(ids)), field.type
        )
    return merge_by_source_order(
        TableDef(table.number, table.slug, (group,)), pa.table(columns)
    )


class TestGalaxyTables:
    """The tables of galaxies, star clusters and groups of galaxies."""

    def test_numbers(self):
        numbers = {t.slug: t.number for t in TABLES}
        assert numbers == {
            "point-source": 1,
            "binary-orbit": 2,
            "system": 3,
            "redshift": 4,
            "population": 5,
            "galaxy-group": 6,
            "pulsar-timing": 7,
            "x-ray-binary": 8,
            "white-dwarf-fit": 9,
            "extended": 10,
            "black-hole-mass": 11,
            "ulx": 12,
        }

    def test_adopted_distance_columns(self):
        adopted = ["adopted_distance", "adopted_distance_error", "adopted_method"]
        for table in (REDSHIFT, POPULATION, GALAXY_GROUP):
            computed = [field.name for field in table.computed]
            assert computed[:3] == adopted
        assert "light_travel_time" in REDSHIFT.schema.names
        assert POPULATION.schema.field("members").type == pa.list_(pa.int64())
        assert GALAXY_GROUP.schema.field("members").type == pa.list_(pa.int64())

    def test_metadata_has_a_parent(self):
        assert METADATA.schema.field("parent").type == pa.int64()

    def test_a_column_has_one_type_in_the_galaxy_tables(self):
        types: dict[str, pa.DataType] = {}
        for table in (REDSHIFT, POPULATION, GALAXY_GROUP):
            for field in table.group_fields:
                assert types.setdefault(field.name, field.type) == field.type


def _pairs(separation, row_mag=np.nan, key_mag=np.nan, row_kind=None, key_kind=None):
    n = len(separation)
    return Pairs(
        separation=np.asarray(separation, float),
        row_error=np.full(n, 0.3),
        row_size=np.full(n, np.nan),
        row_mag=np.full(n, row_mag),
        row_kind=pa.array([row_kind] * n, pa.string()),
        key_error=np.full(n, 0.4),
        key_size=np.full(n, np.nan),
        key_mag=np.full(n, key_mag),
        key_kind=pa.array([key_kind] * n, pa.string()),
    )


class TestMatcher:
    """Position scores and the mutual best assignment."""

    def test_radius_grows_with_error_and_size(self):
        matcher = PositionMatcher(reach=0.0)
        small, large = matcher.radius(np.array([0.5, 0.5]), np.array([np.nan, 30.0]))
        assert small == pytest.approx(2.5)
        assert large > 150

    def test_score(self):
        matcher = PositionMatcher()
        # Combined error 0.5″: 1″ is 2σ, 2″ is 4σ, 3″ is 6σ.
        near, far, beyond = matcher.score(_pairs([1.0, 2.0, 3.0]))
        assert np.isfinite(near) and np.isnan(far) and np.isnan(beyond)
        far_with_mags = matcher.score(_pairs([2.0], 10.0, 10.2))[0]
        assert np.isfinite(far_with_mags) and far_with_mags > near
        assert np.isnan(matcher.score(_pairs([0.1], 10.0, 12.0))[0])

    def test_a_close_pair_needs_no_magnitudes(self):
        matcher = PositionMatcher(near_sigma=0.0, near_arcsec=0.3)
        close, far = matcher.score(_pairs([0.2, 0.4]))
        assert np.isfinite(close) and np.isnan(far)
        assert np.isfinite(matcher.score(_pairs([0.4], 10.0, 10.2))[0])

    def test_kinds(self):
        matcher = PositionMatcher(kinds=frozenset({("quasar", "star")}))
        assert np.isnan(
            matcher.score(_pairs([0.1], row_kind="galaxy", key_kind="star"))
        )
        assert np.isfinite(
            matcher.score(_pairs([0.1], row_kind="quasar", key_kind="star"))
        )
        assert np.isfinite(matcher.score(_pairs([0.1], row_kind=None, key_kind="star")))

    def test_assign_is_mutual(self):
        row = np.array([1, 2, 2, 3])
        key = np.array([10, 10, 20, 20])
        score = np.array([1.0, 0.5, 2.0, 3.0])
        kept = assign(row, key, score)
        # Row 2 takes key 10 (best for both); row 3 then takes key 20.
        assert sorted(zip(row[kept].tolist(), key[kept].tolist())) == [(2, 10), (3, 20)]

    def test_assign_equals_greedy(self):
        rng = np.random.default_rng(3)
        row = rng.integers(0, 40, 400)
        key = rng.integers(0, 40, 400)
        score = rng.uniform(0, 1, 400)
        score[rng.uniform(size=400) < 0.1] = np.nan
        order = np.lexsort((key, row, score))
        used_rows, used_keys, greedy = set(), set(), set()
        for at in order:
            if np.isnan(score[at]) or row[at] in used_rows or key[at] in used_keys:
                continue
            used_rows.add(row[at])
            used_keys.add(key[at])
            greedy.add(at)
        assert set(assign(row, key, score).tolist()) == greedy
