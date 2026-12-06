"""Tests for the age catalogues: APOKASC-3, Xiang & Rix 2022, David &
Hillenbrand 2015, Mamajek & Hillenbrand 2008, Stock et al. 2018 and
Casagrande et al. 2011."""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.export.extrasolar import census
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import (
    apokasc,
    casagrande,
    david_hillenbrand,
    gaia,
    hipparcos,
    mamajek_hillenbrand,
    stock,
    xiang_rix,
)
from space_map_data.extrasolar.sources.gaia import (
    GAIA_DR4,
    BestNeighbours,
    SourceTable,
)
from space_map_data.extrasolar.sources.hipparcos import HIPPARCOS
from space_map_data.extrasolar.stars import HIP_AGE_CATALOGUES
from space_map_data.extrasolar.tables import POINT_SOURCE
from tests.extrasolar.conftest import table_rows
from tests.extrasolar.test_stars import (
    at,
    dr4_reader,
    dr4_star,
    hip_stars,
    write_dr4,
)

# A chunk name that covers every level-8 pixel.
ALL_SKY = "GaiaSource_000000-786431.parquet"
ARCSEC = 1 / 3600


def write_tsv(path: Path, labels: list[str], rows: list[list[str]]) -> Path:
    """A VizieR ASU TSV file: headlines, labels, units, dashes, then rows."""
    lines = [
        "#",
        "#   VizieR Astronomical Server",
        "\t".join(labels),
        "\t".join("unit" for _ in labels),
        "\t".join("----" for _ in labels),
        *("\t".join(row) for row in rows),
        "",
    ]
    path.write_text("\n".join(lines))
    return path


def by(rows: pa.Table, key: str) -> dict:
    return {row[key]: row for row in rows.to_pylist()}


class TestGroups:
    """Each catalogue fills the group of its name."""

    def test_the_sources_fill_their_groups(self):
        for name, source in (
            ("apokasc3", apokasc),
            ("xiang_rix", xiang_rix),
            ("david_hillenbrand", david_hillenbrand),
            ("mamajek_hillenbrand", mamajek_hillenbrand),
            ("stock", stock),
            ("casagrande", casagrande),
        ):
            group = POINT_SOURCE.group(name)
            assert group.names == list(source.COLUMNS)
            assert name in gaia.JOINED_GROUPS
            assert census.source_key(group.sources[0], name) is not None
            assert census.source_key(group.sources[0], name) != group.sources[0]

    def test_a_catalogue_of_bright_stars_joins_only_the_hipparcos_rows(self):
        for source in HIP_AGE_CATALOGUES:
            name = source.COLUMNS[0].removeprefix("age_")
            assert POINT_SOURCE.group(name).sources == (
                hipparcos.HIPPARCOS.name,
                hipparcos.HIPPARCOS_1997.name,
            )
            assert set(source.COLUMNS) <= set(hipparcos.HIP_JOINED_COLUMNS)
            assert not set(source.COLUMNS) & set(gaia.JOINED_COLUMNS)

    def test_a_gaia_catalogue_joins_only_the_gaia_rows(self):
        for source in (apokasc, xiang_rix):
            assert set(source.COLUMNS) <= set(gaia.JOINED_COLUMNS)
            assert not set(source.COLUMNS) & set(hipparcos.HIP_JOINED_COLUMNS)


class TestJoins:
    """The ages reach the star of their Gaia DR3 id or HIP number."""

    def test_the_ages_reach_the_stars_and_mint_nothing(self, tmp_path):
        first, second = at(60), at(120)
        # HIP 10 is DR3 star 1. HIP 40 has no Gaia source.
        best = BestNeighbours(np.array([1]), np.array([10]))
        seismic = pa.table(
            {
                "source_id": pa.array([1, 999], pa.int64()),
                "apokasc3_id": pa.array([893214, 5], pa.int32()),
                "age_apokasc3": pa.array([2.9, 1.0], pa.float32()),
                "age_apokasc3_lower": pa.array([2.6, 0.9], pa.float32()),
                "age_apokasc3_upper": pa.array([3.2, None], pa.float32()),
                "state_apokasc3": ["RGB", "RC"],
                "category_apokasc3": ["Gold", "Silver"],
                "numax_apokasc3": pa.array([40.6, 30.0], pa.float32()),
            }
        )
        # DR4 star 101 is the certain match of DR3 star 1.
        write_dr4(tmp_path, [dr4_star(101, *first, 6.0)], {101: 1})
        reader = dr4_reader(
            tmp_path, best=best, joined=(SourceTable.of(seismic, apokasc.COLUMNS),)
        )
        gaia_rows = list(reader.batches(reader.regions()))
        hip, _ = hipparcos.engine_rows(
            hip_stars(
                [
                    {"hip": 10, "ra": first[0], "dec": first[1], "v_mag": 6.0},
                    {"hip": 40, "ra": second[0], "dec": second[1], "v_mag": 7.0},
                ]
            ),
            best,
        )
        isochrone = pa.table(
            {
                "hip": pa.array([10, 40, 77], pa.int64()),
                "age_casagrande": pa.array([5.25, 2.0, 1.0], pa.float32()),
                "age_casagrande_lower": pa.array([4.49, 1.5, 0.9], pa.float32()),
                "age_casagrande_upper": pa.array([6.01, 2.5, 1.1], pa.float32()),
            }
        )
        hip = hipparcos.join_by_hip(hip, isochrone, casagrande.COLUMNS)
        root = tmp_path / "root"
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, gaia_rows)
            run.add(HIPPARCOS, [hip])
            result = run.commit()
        assert result.entry["counts"]["minted"] == 2
        registry = Registry(root)
        point = {r["id"]: r for r in table_rows(root, "point-source").to_pylist()}
        both = point[int(registry.lookup("gaia", "dr3", ["1"])[0])]
        assert both["apokasc3_id"] == 893214
        assert both["age_apokasc3"] == pytest.approx(2.9)
        assert both["age_apokasc3_upper"] == pytest.approx(3.2)
        assert both["state_apokasc3"] == "RGB"
        assert both["apokasc3_source"] == GAIA_DR4.name
        assert both["age_casagrande"] == pytest.approx(5.25)
        assert both["age_casagrande_lower"] == pytest.approx(4.49)
        assert both["casagrande_source"] == HIPPARCOS.name
        assert both["age_stock"] is None
        assert both["stock_source"] is None
        alone = point[int(registry.lookup("hip", "2007", ["40"])[0])]
        assert alone["age_casagrande"] == pytest.approx(2.0)
        assert alone["casagrande_source"] == HIPPARCOS.name
        assert alone["age_apokasc3"] is None
        assert alone["apokasc3_source"] is None


class TestOneRowPerHip:
    """Two rows with one HIP number are both left out."""

    def test_shared_numbers_go(self, caplog):
        rows = pa.table({"hip": [7751, 544, 7751, 1599], "age": [1.0, 2.0, 3.0, 4.0]})
        with caplog.at_level(logging.INFO):
            kept = hipparcos.one_row_per_hip(rows, "A catalogue")
        assert kept["hip"].to_pylist() == [544, 1599]
        assert "2 rows left out" in caplog.text
        assert "7751" in caplog.text

    def test_nothing_is_logged_without_a_shared_number(self, caplog):
        rows = pa.table({"hip": [544, 1599]})
        with caplog.at_level(logging.INFO):
            assert hipparcos.one_row_per_hip(rows, "A catalogue").num_rows == 2
        assert not caplog.text


APOKASC_LABELS = [
    "KIC",
    "CatTab",
    "Numax",
    "AgeCat",
    "AgeRGB",
    "E_AgeRGB",
    "e_AgeRGB",
    "AgeRC",
    "E_AgeRC",
    "e_AgeRC",
    "GaiaDR3",
]


def apokasc_row(kic: int, age_class: str, rgb: str = "", rc: str = "", **more) -> list:
    """A row of table 4. `rgb` and `rc` are "age upper lower" or blank."""
    values = {
        "KIC": str(kic),
        "CatTab": "Gold",
        "Numax": "  40.5841",
        "AgeCat": age_class,
        "GaiaDR3": str(2050237616959273000 + kic),
    }
    for state, text in (("RGB", rgb), ("RC", rc)):
        age, upper, lower = text.split() if text else ("", "", "")
        values |= {f"Age{state}": age, f"E_Age{state}": upper, f"e_Age{state}": lower}
    values |= more
    return [values[label] for label in APOKASC_LABELS]


class TestApokasc:
    """The recommended age of a giant of one known state."""

    def read(self, tmp_path, rows: list[list[str]]) -> dict:
        path = write_tsv(tmp_path / "table4.tsv", APOKASC_LABELS, rows)
        return by(apokasc.read_stars(path), "apokasc3_id")

    def test_the_age_is_that_of_the_recommended_state(self, tmp_path):
        stars = self.read(
            tmp_path,
            [
                # A red giant also has an age in the clump columns.
                apokasc_row(1, "RGB", "2.8815 0.2980 -0.2639", "9.0 1.0 -1.0"),
                apokasc_row(2, "RC", "", "3.1325 0.2754 -0.1905", CatTab="Silver"),
            ],
        )
        assert stars[1]["source_id"] == 2050237616959273001
        assert stars[1]["age_apokasc3"] == pytest.approx(2.8815)
        assert stars[1]["age_apokasc3_lower"] == pytest.approx(2.6176)
        assert stars[1]["age_apokasc3_upper"] == pytest.approx(3.1795)
        assert stars[1]["state_apokasc3"] == "RGB"
        assert stars[1]["category_apokasc3"] == "Gold"
        assert stars[1]["numax_apokasc3"] == pytest.approx(40.5841)
        assert stars[2]["age_apokasc3"] == pytest.approx(3.1325)
        assert stars[2]["age_apokasc3_upper"] == pytest.approx(3.4079)
        assert stars[2]["state_apokasc3"] == "RC"
        assert stars[2]["category_apokasc3"] == "Silver"

    def test_the_fill_value_gives_no_upper_bound(self, tmp_path):
        stars = self.read(
            tmp_path, [apokasc_row(1, "RC", "", "12.6809 99.0000 -5.7712")]
        )
        assert stars[1]["age_apokasc3"] == pytest.approx(12.6809)
        assert stars[1]["age_apokasc3_lower"] == pytest.approx(6.9097)
        assert stars[1]["age_apokasc3_upper"] is None

    def test_a_star_with_no_single_age_is_left_out(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            stars = self.read(
                tmp_path,
                [
                    apokasc_row(1, "RGB", "2.0 0.2 -0.2"),
                    apokasc_row(2, "NONE", CatTab="LowNmax", Numax="0.5"),
                    apokasc_row(3, "RGB_AGB", "0.5842 0.1 -0.1", "0.7082 0.1 -0.1"),
                    apokasc_row(4, "RC/RGB", "1.0 0.1 -0.1", "2.0 0.1 -0.1"),
                    # The state is known and the table gives it no age.
                    apokasc_row(5, "RC"),
                    apokasc_row(6, "RGB", "2.0 0.2 -0.2", GaiaDR3=""),
                ],
            )
        assert list(stars) == [1]
        assert (
            "6 rows, 1 with an age of one state and a Gaia DR3 id; left out: 1"
            " with no recommended age, 2 with an age for each of two states, 1"
            " of one state with no age, 1 with no Gaia DR3 id" in caplog.text
        )


XIANG_RIX_LABELS = ["RAJ2000", "DEJ2000", "Age", "e_Age", "X", "Y", "Z", "LAMOST"]


def gaia_chunk(directory: Path, sources: list[tuple]) -> list[Path]:
    """A chunk of Gaia DR3 sources: (source_id, ra, dec, parallax) with an
    optional pmra and pmdec in mas/yr, at J2016.0."""
    rows = [(*source, 0.0, 0.0)[:6] for source in sources]
    names = ("source_id", "ra", "dec", "parallax", "pmra", "pmdec")
    table = pa.table(
        {
            name: pa.array(
                [row[at] for row in rows],
                pa.int64() if name == "source_id" else pa.float64(),
            )
            for at, name in enumerate(names)
        }
    )
    path = directory / ALL_SKY
    pq.write_table(table, path)
    return [path]


class TestXiangRix:
    """A row takes the one Gaia source at its place and distance."""

    # Four positions, each 2 kpc from the Sun.
    RA = np.array([10.0, 20.0, 30.0, 40.0])
    DEC = np.array([5.0, 5.0, 5.0, 5.0])
    KPC = np.full(4, 2.0)

    def match(self, tmp_path, sources: list[tuple], rows: int = 4) -> list[int]:
        chunks = gaia_chunk(tmp_path, sources)
        found = xiang_rix.match(
            self.RA[:rows], self.DEC[:rows], self.KPC[:rows], chunks, workers=1
        )
        return found.tolist()

    def test_the_distance_is_from_the_sun(self):
        x, y, z = np.array([8.178, 9.178]), np.array([0.0, 2.0]), np.array([0.01, 2.01])
        assert xiang_rix.distance(x, y, z) == pytest.approx([0.0, 3.0])

    def test_a_row_takes_the_source_at_its_place_and_distance(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            found = self.match(
                tmp_path,
                [
                    (101, 10.0, 5.0 + 0.3 * ARCSEC, 0.48),
                    # Too far from the second position.
                    (102, 20.0, 5.0 + 1.5 * ARCSEC, 0.5),
                    # At the third position, at a third of its distance.
                    (103, 30.0, 5.0, 1.5),
                    # Two sources of the distance of the fourth position.
                    (104, 40.0, 5.0 + 0.2 * ARCSEC, 0.5),
                    (105, 40.0, 5.0 - 0.4 * ARCSEC, 0.52),
                ],
            )
        assert found == [101, 0, 0, 0]
        assert (
            "4 rows, 1 with one Gaia DR3 source; left out: 1 with no source"
            " within 1.0 arcsec, 1 whose sources have another parallax, 1 with"
            " several sources of that parallax, 0 that share a source" in caplog.text
        )

    def test_the_parallax_tells_two_sources_apart(self, tmp_path):
        found = self.match(
            tmp_path,
            [
                (101, 10.0, 5.0 + 0.2 * ARCSEC, 2.0),
                (102, 10.0, 5.0 - 0.6 * ARCSEC, 0.5),
            ],
            rows=1,
        )
        assert found == [102]

    def test_the_parallax_window_has_open_ends(self, tmp_path):
        low, high = xiang_rix.MIN_PARALLAX_RATIO, xiang_rix.MAX_PARALLAX_RATIO
        found = self.match(
            tmp_path,
            [
                (101, 10.0, 5.0, low / 2.0),
                (102, 20.0, 5.0, high / 2.0),
                (103, 30.0, 5.0, (low + 0.01) / 2.0),
                (104, 40.0, 5.0, (high - 0.01) / 2.0),
            ],
        )
        assert found == [0, 0, 103, 104]

    def test_a_source_moves_to_j2000(self, tmp_path):
        # 100 mas/yr north for 16 years is 1.6 arcsec.
        moved = 5.0 + 1.6 * ARCSEC
        found = self.match(
            tmp_path,
            [(101, 10.0, moved, 0.5, 0.0, 100.0), (102, 20.0, moved, 0.5)],
            rows=2,
        )
        assert found == [101, 0]

    def test_two_rows_that_take_one_source_are_left_out(self, tmp_path, caplog):
        chunks = gaia_chunk(tmp_path, [(101, 10.0, 5.0, 0.5), (102, 20.0, 5.0, 0.5)])
        ra = np.array([10.0, 10.0, 20.0])
        dec = np.array([5.0 + 0.3 * ARCSEC, 5.0 - 0.3 * ARCSEC, 5.0])
        with caplog.at_level(logging.INFO):
            found = xiang_rix.match(ra, dec, np.full(3, 2.0), chunks, workers=1)
        assert found.tolist() == [0, 0, 102]
        assert "2 that share a source with another row" in caplog.text

    def test_read_stars(self, tmp_path):
        # 2 kpc from the Sun along X.
        place = ["10.178", "0.000", "0.010"]
        path = write_tsv(
            tmp_path / "table1.tsv",
            XIANG_RIX_LABELS,
            [
                [
                    "10.000000",
                    "+05.000000",
                    "10.735",
                    " 1.264",
                    *place,
                    "20111110-A-01-173",
                ],
                [
                    "20.000000",
                    "+05.000000",
                    "17.800",
                    " 2.000",
                    *place,
                    "20111110-A-02-171",
                ],
                [
                    "30.000000",
                    "-05.000000",
                    " 4.000",
                    " 0.300",
                    *place,
                    "20111110-A-03-001",
                ],
            ],
        )
        chunks = gaia_chunk(tmp_path, [(101, 10.0, 5.0, 0.48), (102, 20.0, 5.0, 0.5)])
        stars = by(xiang_rix.read_stars(chunks, workers=1, path=path), "source_id")
        assert list(stars) == [101, 102]
        assert stars[101]["xiang_rix_id"] == "20111110-A-01-173"
        assert stars[101]["age_xiang_rix"] == pytest.approx(10.735)
        assert stars[101]["age_xiang_rix_lower"] == pytest.approx(9.471)
        assert stars[101]["age_xiang_rix_upper"] == pytest.approx(11.999)
        # An age over the age of the universe stays.
        assert stars[102]["age_xiang_rix"] == pytest.approx(17.8)


DAVID_LABELS = ["HIP", "Agemed", "Age68lo", "Age68up", "Age68t", "Age2D"]


class TestDavidHillenbrand:
    """The median age in Gyr, or the interpolated age below the main
    sequence."""

    def read(self, tmp_path, rows: list[list[str]]) -> dict:
        path = write_tsv(tmp_path / "table5.tsv", DAVID_LABELS, rows)
        return by(david_hillenbrand.read_stars(path), "hip")

    def test_the_median_with_its_interval(self, tmp_path):
        stars = self.read(
            tmp_path,
            [
                ["    23", "1913", "1122", "4097", "68", "1835"],
                ["    39", " 833", " 487", "1679", "61", " 513"],
            ],
        )
        assert stars[23]["age_david_hillenbrand"] == pytest.approx(1.913)
        assert stars[23]["age_david_hillenbrand_lower"] == pytest.approx(1.122)
        assert stars[23]["age_david_hillenbrand_upper"] == pytest.approx(4.097)
        assert stars[23]["age_david_hillenbrand_interval"] == 68
        assert stars[23]["age_david_hillenbrand_interpolated"] is False
        # The bounds that hold less than 68% stay, with what they hold.
        assert stars[39]["age_david_hillenbrand_lower"] == pytest.approx(0.487)
        assert stars[39]["age_david_hillenbrand_interval"] == 61

    def test_a_star_below_the_main_sequence(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            stars = self.read(
                tmp_path,
                [
                    # β Pic: 524 Myr against 20 Myr is over 1 dex.
                    ["27321", " 524", " 349", " 917", "68", "  20"],
                    # Exactly 1 dex is not below.
                    ["   100", "1000", " 500", "2000", "68", " 100"],
                    # No interpolated age above zero: the test cannot be made.
                    ["61585", "   7", "   4", "  18", "68", "   0"],
                    ["  3277", " 101", "  48", " 270", "68", ""],
                    ["  8016", "", "", "", "", ""],
                ],
            )
        assert stars[27321]["age_david_hillenbrand"] == pytest.approx(0.020)
        assert stars[27321]["age_david_hillenbrand_lower"] is None
        assert stars[27321]["age_david_hillenbrand_upper"] is None
        assert stars[27321]["age_david_hillenbrand_interval"] is None
        assert stars[27321]["age_david_hillenbrand_interpolated"] is True
        for hip, age in ((100, 1.0), (61585, 0.007), (3277, 0.101)):
            assert stars[hip]["age_david_hillenbrand"] == pytest.approx(age)
            assert stars[hip]["age_david_hillenbrand_interpolated"] is False
        assert 8016 not in stars
        assert (
            "5 rows, 4 with an age; left out: 1 with no solution. 1 below the"
            " main sequence take the interpolated age; 0 bounds hold less than"
            " 68%" in caplog.text
        )


MAMAJEK_LABELS = ["HD", "HIP", "B-V", "logR'HK", "l_tau2", "tau2"]


class TestMamajekHillenbrand:
    """The activity age of a quiet F7-K2 dwarf."""

    def read(self, tmp_path, rows: list[list[str]]) -> dict:
        path = write_tsv(tmp_path / "table13.tsv", MAMAJEK_LABELS, rows)
        return by(mamajek_hillenbrand.read_stars(path), "hip")

    def test_the_age_with_the_typical_error(self, tmp_path):
        stars = self.read(
            tmp_path, [["  1581", "  1599", " 0.572", "-4.839", "", " 2.1"]]
        )
        star = stars[1599]
        assert star["age_mamajek_hillenbrand"] == pytest.approx(2.1)
        assert "age_mamajek_hillenbrand_lower" not in star
        assert star["bv_mamajek_hillenbrand"] == pytest.approx(0.572)
        assert star["rhk_mamajek_hillenbrand"] == pytest.approx(-4.839)

    def test_the_cuts(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            stars = self.read(
                tmp_path,
                [
                    ["     1", "     1", " 0.650", "-4.900", "", " 4.0"],
                    # AB Dor: very active, and its age is a limit.
                    [" 36705", " 25647", " 0.830", "-3.880", "<", " 0.1"],
                    # The ends of both ranges are outside.
                    ["     3", "     3", " 0.500", "-4.900", "", " 4.0"],
                    ["     4", "     4", " 0.900", "-4.900", "", " 4.0"],
                    ["     5", "     5", " 0.650", "-4.300", "", " 0.3"],
                    ["     6", "     6", " 0.650", "-4.900", "<", " 0.3"],
                    ["     7", "     7", " 0.650", "-4.900", "", ""],
                    ["     8", "", " 0.650", "-4.900", "", " 4.0"],
                    # The two stars of a pair with one HIP number.
                    [" 10360", "  7751", " 0.880", "-4.899", "", " 5.0"],
                    [" 10361", "  7751", " 0.850", "-4.839", "", " 4.5"],
                ],
            )
        assert list(stars) == [1]
        assert (
            "10 rows, 3 kept; left out: 2 outside 0.5 < B-V < 0.9, 2 with log"
            " R'HK >= -4.3, 1 with an age limit, 1 with no age, 1 with no HIP"
            " number" in caplog.text
        )
        assert "2 rows left out, components that share the HIP numbers [7751]" in (
            caplog.text
        )


STOCK_LABELS = ["HIP", "Stage", "P", "logAmode", "e_logA", "E_logA", "Flag"]


class TestStock:
    """The age of the more probable stage of a giant."""

    def read(self, tmp_path, rows: list[list[str]]) -> dict:
        path = write_tsv(tmp_path / "giants.tsv", STOCK_LABELS, rows)
        return by(stock.read_stars(path), "hip")

    def test_the_more_probable_stage(self, tmp_path):
        stars = self.read(
            tmp_path,
            [
                ["   379", "RGB", " 0.01", " 9.34", " 9.26", " 9.45", "MM"],
                ["   379", "HB ", " 0.99", " 9.78", " 9.67", " 9.95", "MM,TM"],
                # The less probable stage has no values.
                ["   476", "RGB", " 1.00", " 8.00", " 7.90", " 8.30", ""],
                ["   476", "HB ", " 0.00", "", "", "", "P"],
            ],
        )
        assert stars[379]["age_stock"] == pytest.approx(10**0.78)
        assert stars[379]["age_stock_lower"] == pytest.approx(10**0.67)
        assert stars[379]["age_stock_upper"] == pytest.approx(10**0.95)
        assert stars[379]["stage_stock"] == "HB"
        assert stars[379]["stage_probability_stock"] == pytest.approx(0.99)
        assert stars[476]["age_stock"] == pytest.approx(0.1)
        assert stars[476]["stage_stock"] == "RGB"

    def test_the_cuts(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            stars = self.read(
                tmp_path,
                [
                    ["     1", "RGB", " 0.30", " 9.00", " 8.90", " 9.10", "AM"],
                    ["     1", "HB ", " 0.70", " 9.50", " 9.40", " 9.60", "MM"],
                    # Two equally probable stages.
                    ["     2", "RGB", " 0.50", " 9.00", " 8.90", " 9.10", ""],
                    ["     2", "HB ", " 0.50", " 9.50", " 9.40", " 9.60", ""],
                    # The age posterior of the more probable stage is flagged.
                    ["     3", "RGB", " 0.20", " 9.00", " 8.90", " 9.10", ""],
                    [
                        "     3",
                        "HB ",
                        " 0.80",
                        " 9.50",
                        " 9.40",
                        " 9.60",
                        "MM,TM,AM,GM",
                    ],
                    ["     4", "RGB", " 0.90", " 9.00", " 8.90", " 9.10", "MC,AC,..."],
                    ["     4", "HB ", " 0.10", " 9.50", " 9.40", " 9.60", ""],
                    # No age in the more probable stage.
                    ["     5", "RGB", " 0.90", "", "", "", "L"],
                    ["     5", "HB ", " 0.10", " 9.50", " 9.40", " 9.60", ""],
                ],
            )
        # The flag of the less probable stage does not count.
        assert list(stars) == [1]
        assert (
            "10 rows of 5 stars, 1 kept; left out: 1 with two equally probable"
            " stages, 2 with an age flag (AM or AC), 1 with no age" in caplog.text
        )


CASAGRANDE_LABELS = ["HIP", "Name", "ageEB", "age16B", "age84B"]


class TestCasagrande:
    """The BaSTI expectation age, where the paper calls it good."""

    def read(self, tmp_path, rows: list[list[str]]) -> dict:
        path = write_tsv(tmp_path / "catalog.tsv", CASAGRANDE_LABELS, rows)
        return by(casagrande.read_stars(path), "hip")

    def test_a_good_age(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO):
            stars = self.read(
                tmp_path,
                [
                    # sigma 0.76 Gyr.
                    ["   530", "HD 142", " 5.25", " 4.49", " 6.01"],
                    # sigma 2 Gyr, 20% of the age.
                    ["   531", "HD 143", "10.00", " 8.00", "12.00"],
                    # sigma 1 Gyr, 25% of the age: neither rule holds.
                    ["   532", "HD 144", " 4.00", " 3.00", " 5.00"],
                    # sigma 1.5 Gyr, 50% of the age.
                    ["   533", "HD 145", " 3.00", " 1.50", " 4.50"],
                    ["   534", "HD 146", "", "", ""],
                    ["", "HD 156291", " 2.00", " 1.90", " 2.10"],
                    # The two stars of a pair with one HIP number.
                    [" 56809", "HD 101177 A", " 2.00", " 1.90", " 2.10"],
                    [" 56809", "HD 101177 B", " 6.39", " 6.00", " 6.80"],
                ],
            )
        assert list(stars) == [530, 531]
        assert stars[530]["age_casagrande"] == pytest.approx(5.25)
        assert stars[530]["age_casagrande_lower"] == pytest.approx(4.49)
        assert stars[530]["age_casagrande_upper"] == pytest.approx(6.01)
        assert (
            "8 rows, 4 with a good age and a HIP number; left out: 1 with no"
            " age, 2 whose age is not good, 1 with no HIP number" in caplog.text
        )
        assert "2 rows left out, components that share the HIP numbers [56809]" in (
            caplog.text
        )
