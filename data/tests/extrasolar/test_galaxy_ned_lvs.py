"""NED-LVS as a galaxy source: selection, columns and SIMBAD links."""

import logging
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest
from astropy.io import fits

from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import ned_lvs
from space_map_data.extrasolar.galaxies.sources.ned_lvs import NedLvs
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC
from space_map_data.extrasolar.ids import encode
from space_map_data.extrasolar.tables import (
    DESI_DR1,
    GALAXY_LITERATURE,
    HECATE,
    LVDB,
    LVG,
    NED_LVS,
    REDSHIFT,
    merge_by_source_order,
)
from tests.extrasolar.test_galaxy_sources import fake_idents

TEXT = {
    "objname": "30A",
    "objtype": "6A",
    "z_tech": "4A",
    "z_refcode": "19A",
    "ziDist_method": "30A",
    "ziDist_indicator": "1A",
    "ziDist_refcode": "19A",
    "WISEphot": "5A",
    "tMASSphot": "5A",
    "Diam_survey": "5A",
}
FLAGS = ("z_qual", "Diam_qual")
DESI = ned_lvs.DESI_REFCODES[0].decode()
DEFAULTS = {
    "objtype": "G",
    "z_tech": "SPEC",
    "z": 0.01,
    "z_unc": 1e-5,
    "ra": 150.0,
    "dec": 2.0,
    "Diam": 30.0,
    "Diam_ba": 0.5,
    "Diam_pa": 40.0,
    "Diam_survey": "SDSS",
    "m_W1": 14.0,
    "m_W1_unc": 0.02,
    "WISEphot": "APER",
    "m_Ks": 14.3,
    "m_Ks_unc": 0.05,
    "tMASSphot": "XSC",
}


def write_fits(path: Path, found: list[dict]) -> Path:
    """A NED-LVS file of the rows, each given over DEFAULTS."""
    full = [DEFAULTS | row for row in found]
    columns = []
    for name in ned_lvs.COLUMNS:
        if name in TEXT:
            values = np.array([row.get(name, "") for row in full])
            columns.append(fits.Column(name=name, format=TEXT[name], array=values))
        elif name in FLAGS:
            values = np.array([row.get(name, False) for row in full])
            columns.append(fits.Column(name=name, format="L", array=values))
        else:
            values = np.array([row.get(name, math.nan) for row in full], float)
            columns.append(fits.Column(name=name, format="D", array=values))
    fits.BinTableHDU.from_columns(columns).writeto(path)
    return path


class TestSelection:
    """Galaxies with a spectroscopic redshift or a measured distance."""

    @pytest.fixture
    def table(self, tmp_path: Path) -> pa.Table:
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {"objname": "spectrum"},
                {"objname": "flagged", "z_qual": True},
                {"objname": "photometric", "z_tech": "PHOT"},
                {
                    "objname": "measured",
                    "z_tech": "PHOT",
                    "ziDist": 20.0,
                    "ziDist_unc": 1.0,
                    "ziDist_method": "TRGB",
                    "ziDist_indicator": "P",
                    "ziDist_refcode": "2021ApJ...906..125A",
                },
                {"objname": "pair", "objtype": "GPair"},
                {"objname": "source", "objtype": "IrS"},
                {"objname": "placeholder", "z": 0.0, "z_unc": math.nan},
                {"objname": "at rest", "z": 0.0},
                {"objname": "desi star", "z": 0.0005, "z_refcode": DESI},
                {"objname": "desi", "z": 0.0015, "z_refcode": DESI},
                {"objname": "slow", "z": 0.0005, "z_refcode": "2016SDSSD.C...0000:"},
                {
                    "objname": "desi star, measured",
                    "z": -0.0002,
                    "z_refcode": DESI,
                    "ziDist": 0.8,
                    "ziDist_unc": 0.04,
                    "ziDist_method": "TRGB",
                    "ziDist_indicator": "P",
                },
                {
                    "objname": "model",
                    "z_tech": "UNKN",
                    "ziDist": 5.0,
                    "ziDist_unc": 1.8,
                    "ziDist_method": "Tully est",
                    "ziDist_indicator": "S",
                },
            ],
        )
        return NedLvs(path=path, places=Places()).staged()

    def test_kept_rows(self, table):
        assert table["catalogue_id"].to_pylist() == [
            "spectrum",
            "measured",
            "at rest",
            "desi",
            "slow",
            "desi star, measured",
        ]

    def test_a_slow_desi_redshift_is_left_out(self, table):
        row = table.to_pylist()[-1]
        assert (row["z"], row["z_frame"], row["match_z"]) == (None, None, None)
        assert row["distance_modulus"] == pytest.approx(5 * math.log10(0.8e6 / 10))

    def test_a_spectroscopic_redshift(self, table):
        row = table.to_pylist()[0]
        assert row["z"] == pytest.approx(0.01)
        assert row["match_z"] == pytest.approx(0.01)
        assert (row["z_frame"], row["z_technique"]) == (HELIOCENTRIC, "SPEC")
        assert row["distance_modulus"] is None

    def test_a_measured_distance_with_no_spectrum(self, table):
        row = table.to_pylist()[1]
        assert (row["z"], row["z_frame"], row["match_z"]) == (None, None, None)
        assert row["distance_modulus"] == pytest.approx(5 * math.log10(20e6 / 10))
        # The stated 5% is under the 10% of a primary indicator.
        error = 5 / math.log(10) * 0.10
        assert row["distance_modulus_error"] == pytest.approx(error)
        assert row["measured_distance_method"] == distance.TRGB
        assert row["measured_distance_reference"] == "2021ApJ...906..125A"


class TestColumns:
    """Distance methods and errors, W1, Ks and the shape."""

    def staged(self, tmp_path: Path, found: list[dict]) -> list[dict]:
        path = write_fits(tmp_path / "NEDLVS.fits", found)
        return NedLvs(path=path, places=Places()).staged().to_pylist()

    def test_a_weighted_average_names_its_indicator(self, tmp_path):
        given = {"ziDist": 30.0, "ziDist_unc": 3.0, "ziDist_method": "Wavg"}
        primary, secondary = self.staged(
            tmp_path,
            [given | {"ziDist_indicator": "P"}, given | {"ziDist_indicator": "S"}],
        )
        assert primary["measured_distance_method"] == "primary-average"
        assert secondary["measured_distance_method"] == "secondary-average"
        assert primary["measured_distance_reference"] is None

    def test_the_error_is_at_least_that_of_the_indicator(self, tmp_path):
        given = {"ziDist": 30.0, "ziDist_unc": 0.3, "ziDist_method": "Wavg"}
        secondary, primary, larger, unknown = self.staged(
            tmp_path,
            [
                given | {"ziDist_indicator": "S"},
                given | {"ziDist_indicator": "P", "ziDist_method": "TRGB"},
                given | {"ziDist_indicator": "S", "ziDist_unc": 9.0},
                given | {"ziDist_indicator": "", "ziDist_method": "SNIa"},
            ],
        )
        per_fraction = 5 / math.log(10)
        assert secondary["distance_modulus_error"] == pytest.approx(per_fraction * 0.25)
        assert primary["distance_modulus_error"] == pytest.approx(per_fraction * 0.10)
        assert larger["distance_modulus_error"] == pytest.approx(per_fraction * 0.3)
        assert unknown["distance_modulus_error"] == pytest.approx(per_fraction * 0.01)

    def test_an_error_of_zero_takes_the_typical_error(self, tmp_path):
        (row,) = self.staged(
            tmp_path,
            [
                {
                    "ziDist": 30.0,
                    "ziDist_unc": 0.0,
                    "ziDist_method": "Tully-Fisher",
                    "ziDist_indicator": "S",
                }
            ],
        )
        assert row["measured_distance_method"] == distance.TULLY_FISHER
        assert row["distance_modulus_error"] == pytest.approx(
            distance.typical_modulus_error(distance.TULLY_FISHER)
        )

    def test_a_large_galaxy_has_a_partial_aperture_w1(self, tmp_path):
        large = 60 * ned_lvs.PARTIAL_W1
        small, big, uncertain, total, none = self.staged(
            tmp_path,
            [
                {"Diam": large - 1},
                {"Diam": large},
                {"Diam": large, "Diam_qual": True},
                {"Diam": large, "WISEphot": "z0MGS"},
                {"m_W1": math.nan, "WISEphot": ""},
            ],
        )
        assert [r["w1_partial"] for r in (small, big, uncertain, total, none)] == [
            False,
            True,
            True,
            False,
            None,
        ]

    def test_a_dropped_model_distance_has_no_error(self, tmp_path):
        (row,) = self.staged(
            tmp_path,
            [
                {
                    "ziDist": 5.0,
                    "ziDist_unc": 1.8,
                    "ziDist_method": "Tully est",
                    "ziDist_indicator": "S",
                }
            ],
        )
        assert row["z"] == pytest.approx(0.01)
        assert (row["distance_modulus"], row["distance_modulus_error"]) == (None, None)

    def test_a_point_source_ks_is_left_out(self, tmp_path):
        extended, point = self.staged(tmp_path, [{}, {"tMASSphot": "PSC"}])
        assert extended["ks_mag"] == pytest.approx(14.3)
        assert point["ks_mag"] is None

    def test_the_shape(self, tmp_path):
        shaped, uncertain = self.staged(tmp_path, [{}, {"Diam_qual": True}])
        assert shaped["diameter"] == pytest.approx(0.5)
        assert shaped["match_size"] == pytest.approx(15.0)
        assert (shaped["axis_ratio"], shaped["position_angle"]) == (0.5, 40.0)
        assert uncertain["diameter"] is None
        assert uncertain["match_size"] is None
        assert shaped["diameter_definition"] == "d25-r"
        assert uncertain["diameter_definition"] is None

    def test_each_survey_names_its_definition(self, tmp_path):
        found = self.staged(
            tmp_path,
            [{"Diam_survey": s} for s in ("SGA", "SDSS", "2MASS", "PLATE")]
            + [{"Diam": np.nan, "Diam_survey": ""}],
        )
        assert [row["diameter_definition"] for row in found] == [
            "d25-r",
            "d25-r",
            "total-ks",
            "d25",
            None,
        ]

    def test_a_diameter_of_an_unknown_survey_fails(self, tmp_path):
        with pytest.raises(ValueError, match="unknown surveys"):
            self.staged(tmp_path, [{"Diam_survey": "HST"}])

    def test_rows_are_read_in_steps(self, tmp_path):
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {"objname": f"g{i}", "objtype": "G" if i % 2 else "IrS"}
                for i in range(7)
            ],
        )
        found = ned_lvs.read(path, step=3)
        assert [name.decode() for name in found["objname"]] == ["g1", "g3", "g5"]


class TestBatches:
    """SIMBAD links and misplaced rows."""

    @pytest.mark.parametrize("cited_first", [True, False])
    def test_the_file_is_read_once(self, tmp_path, monkeypatch, cited_first):
        """HECATE takes the cited redshifts before or after the pass rows."""
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "WISEA J100000.00+020000.0",
                    "z_refcode": "2004SDSS3.C...0000:",
                }
            ],
        )
        reads = []
        read = ned_lvs.read
        monkeypatch.setattr(
            ned_lvs, "read", lambda *given: reads.append(1) or read(*given)
        )
        reader = NedLvs(path=path, places=Places())
        if cited_first:
            reader.cited()
        list(reader.batches(fake_idents()))
        assert reader.cited().z.size == 1
        assert len(reads) == 1

    def test_a_name_links_through_simbad(self, tmp_path):
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {"objname": "MESSIER 031", "ra": 10.68, "dec": 41.27},
                {"objname": "WISEA J100000.00+020000.0"},
            ],
        )
        (table,) = NedLvs(path=path, places=Places()).batches(fake_idents())
        m31, other = table.to_pylist()
        assert m31["name"] == "M 31"
        assert {"catalogue": "pgc", "release": "leda", "catalogue_id": "2557"} in m31[
            "links"
        ]
        assert other["name"] == "WISEA J100000.00+020000.0"
        assert other["links"] is None

    def test_one_galaxy_listed_twice_is_one_row(self, tmp_path, caplog):
        arcsec = 1 / 3600
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [
                # 2″ apart at one redshift: the row with a distance stays.
                {"objname": "WISEA J1", "Diam": np.nan},
                {"objname": "SDSS J1", "dec": 2 + 2 * arcsec, "ziDist": 40.0},
                # At another redshift, and 6″ away.
                {"objname": "SDSS J2", "dec": 2 + 3 * arcsec, "z": 0.05},
                {"objname": "SDSS J3", "dec": 2 + 8 * arcsec},
                # A row that SIMBAD links stays, and the other row of its
                # object goes.
                {"objname": "MESSIER 031", "ra": 10.68, "dec": 41.27},
                {"objname": "WISEA J4", "ra": 10.68, "dec": 41.27, "ziDist": 0.8},
                {"objname": "PGC 2557", "ra": 10.68, "dec": 41.27 + arcsec},
            ],
        )
        with caplog.at_level(logging.INFO):
            (table,) = NedLvs(path=path, places=Places()).batches(fake_idents())
        twins = dict(zip(table["catalogue_id"].to_pylist(), table["twins"].to_pylist()))
        assert twins == {
            "MESSIER 031": ["WISEA J4", "PGC 2557"],
            "SDSS J1": ["WISEA J1"],
            "SDSS J2": None,
            "SDSS J3": None,
        }
        assert "3 rows are twins of another row within 4″" in caplog.text

    def test_a_row_far_from_its_pgc_number_mints_nothing(self, tmp_path):
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [{"objname": "MESSIER 101", "ra": 10.68, "dec": 41.27}],
        )
        # HECATE and SIMBAD put M 101 (PGC 50063) at 210.80, 54.35.
        places = Places(
            (
                lambda: Positions(
                    "HECATE", np.array([50063]), np.array([210.8]), np.array([54.35])
                ),
            )
        )
        found = list(NedLvs(path=path, places=places).batches(fake_idents()))
        assert sum(t.num_rows for t in found) == 0

    def test_a_link_to_a_pgc_number_placed_far_away_is_dropped(self, tmp_path):
        path = write_fits(
            tmp_path / "NEDLVS.fits",
            [{"objname": "MESSIER 031", "ra": 10.68, "dec": 41.27}],
        )
        # HECATE puts PGC 2557 elsewhere, SIMBAD does not: the row stays.
        places = Places(
            (
                lambda: Positions(
                    "HECATE", np.array([2557]), np.array([200.0]), np.array([0.0])
                ),
            )
        )
        (table,) = NedLvs(path=path, places=places).batches(fake_idents())
        assert table["links"].to_pylist() == [
            [{"catalogue": "simbad", "release": "oid", "catalogue_id": "1"}]
        ]

    def test_a_second_pgc_number_placed_far_away_keeps_the_row(self, tmp_path):
        path = write_fits(tmp_path / "NEDLVS.fits", [{"objname": "MCG X"}])
        # SIMBAD gives the row's object (oid 3) PGC 100 too, which oid 2 holds
        # far away. HECATE puts PGC 100 there, and PGC 200 at the row.
        idents = Idents.of(
            spelling(pa.array(["FAR", "MCG X"])),
            np.array([2, 3]),
            np.array([2, 3, 3]),
            np.array([100, 100, 200]),
            pa.table(
                {
                    "oid": pa.array([2, 3], pa.int64()),
                    "main_id": ["FAR", "MCG X"],
                    "otype": ["G", "G"],
                    "ra": [200.0, 150.0],
                    "dec": [0.0, 2.0],
                }
            ),
            np.zeros(0, np.int64),
        )
        places = Places(
            (
                lambda: Positions(
                    "HECATE",
                    np.array([100, 200]),
                    np.array([200.0, 150.0]),
                    np.array([0.0, 2.0]),
                ),
            )
        )
        (table,) = NedLvs(path=path, places=places).batches(idents)
        assert [link["catalogue_id"] for link in table["links"][0].as_py()] == [
            "200",
            "3",
        ]


def merged(sources: list[str], columns: dict[str, pa.Array]) -> dict:
    """The Redshift row that the rows of one galaxy from `sources`, with
    these columns, merge into."""
    rows = pa.table({"id": [encode(0, 4, 1)] * len(sources), "source": sources})
    for name in (n for g in REDSHIFT.groups for n in g.names):
        field = REDSHIFT.schema.field(name)
        rows = rows.append_column(
            field, columns.get(name, pa.nulls(len(sources), field.type))
        )
    return merge_by_source_order(REDSHIFT, rows).to_pylist()[0]


class TestW1Order:
    """A W1 that is not partial wins before the source order."""

    def merged(self, given: list[tuple[str, float, bool | None]]) -> dict:
        row = merged(
            [source for source, *_ in given],
            {
                "w1_mag": pa.array([w1 for _, w1, _ in given], pa.float32()),
                "w1_partial": pa.array([p for *_, p in given], pa.bool_()),
            },
        )
        return {k: row[k] for k in ("w1_mag", "w1_source")}

    def test_hecate_before_ned_lvs(self):
        assert self.merged([(NED_LVS, 12.0, False), (HECATE, 11.0, False)]) == {
            "w1_mag": 11.0,
            "w1_source": HECATE,
        }

    def test_a_partial_w1_loses_to_one_that_is_not(self):
        assert self.merged([(HECATE, 13.0, True), (NED_LVS, 11.0, False)]) == {
            "w1_mag": 11.0,
            "w1_source": NED_LVS,
        }

    def test_two_partial_w1_take_the_source_order(self):
        assert self.merged([(NED_LVS, 12.0, True), (HECATE, 13.0, True)]) == {
            "w1_mag": 13.0,
            "w1_source": HECATE,
        }

    def test_the_galaxy_list_comes_first(self):
        assert self.merged(
            [(HECATE, 11.0, False), (GALAXY_LITERATURE, 3.0, False)]
        ) == {"w1_mag": 3.0, "w1_source": GALAXY_LITERATURE}


class TestShapeOrder:
    """An isophotal diameter wins over a half-light one."""

    def merged(self, given: list[tuple[str, float, str]]) -> dict:
        row = merged(
            [source for source, *_ in given],
            {
                "diameter": pa.array([d for _, d, _ in given], pa.float32()),
                "diameter_definition": pa.array([d for *_, d in given], pa.string()),
            },
        )
        return {k: row[k] for k in ("diameter", "diameter_definition", "shape_source")}

    def test_ned_lvs_before_the_lvdb_and_desi(self):
        assert self.merged(
            [
                (DESI_DR1, 0.2, "half-light"),
                (LVDB, 0.3, "half-light"),
                (NED_LVS, 1.0, "d25-r"),
            ]
        ) == {"diameter": 1.0, "diameter_definition": "d25-r", "shape_source": NED_LVS}

    def test_the_lvdb_before_an_lvg_size_below_the_holmberg_isophote(self):
        assert self.merged(
            [(LVG, 2.0, "below-holmberg"), (LVDB, 2.5, "half-light")]
        ) == {
            "diameter": 2.5,
            "diameter_definition": "half-light",
            "shape_source": LVDB,
        }

    def test_an_lvg_holmberg_diameter_before_the_lvdb(self):
        assert self.merged([(LVDB, 2.5, "half-light"), (LVG, 2.0, "holmberg")]) == {
            "diameter": 2.0,
            "diameter_definition": "holmberg",
            "shape_source": LVG,
        }

    def test_an_lvg_size_below_the_holmberg_isophote_before_desi(self):
        assert self.merged(
            [(DESI_DR1, 0.5, "half-light"), (LVG, 2.0, "below-holmberg")]
        ) == {
            "diameter": 2.0,
            "diameter_definition": "below-holmberg",
            "shape_source": LVG,
        }

    def test_hecate_first(self):
        assert self.merged([(NED_LVS, 1.2, "total-ks"), (HECATE, 1.0, "d25")]) == {
            "diameter": 1.0,
            "diameter_definition": "d25",
            "shape_source": HECATE,
        }
