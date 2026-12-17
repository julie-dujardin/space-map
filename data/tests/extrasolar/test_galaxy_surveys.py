"""DESI DR1 and SDSS DR17 as galaxy sources: selection, columns, the region
index and the matching of survey rows."""

import gzip
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest
from astropy.io import fits

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.idents import PGC, SIMBAD_OID, Idents, spelling
from space_map_data.extrasolar.galaxies.sources import desi, rows, sdss, surveys
from space_map_data.extrasolar.galaxies.sources.cosmicflows import Cosmicflows4
from space_map_data.extrasolar.galaxies.sources.desi import Desi
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.lvg import Lvg
from space_map_data.extrasolar.galaxies.sources.ned_lvs import NedLvs
from space_map_data.extrasolar.galaxies.sources.sdss import Sdss
from space_map_data.extrasolar.galaxies.sources.surveys import FitsTable, Index
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC
from space_map_data.extrasolar.ids import encode
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import (
    COSMICFLOWS_4,
    CROSS_ID,
    DESI_DR1,
    HECATE,
    LVG,
    NED_LVS,
    REDSHIFT,
    REDSHIFT_TABLE,
    SDSS_DR17,
    merge_by_source_order,
    merge_rank,
)
from tests.extrasolar import test_galaxy_ned_lvs
from tests.extrasolar.conftest import CLAIMS, centre, claim, id_of, offset
from tests.extrasolar.test_galaxy_groups import hecate_line
from tests.extrasolar.test_galaxy_sources import fake_idents

RA, DEC = centre(6_000_321)
OTHER_RA, OTHER_DEC = centre(9_000_000)
Z = 0.02

DESI_FORMATS = {
    "TARGETID": "K",
    "SPECTYPE": "6A",
    "ZWARN": "K",
    "ZCAT_PRIMARY": "L",
    "OBJTYPE": "3A",
    "Z": "D",
    "ZERR": "D",
    "DELTACHI2": "D",
    **dict.fromkeys(desi.TARGETS, "K"),
    "TARGET_RA": "D",
    "TARGET_DEC": "D",
    **dict.fromkeys(
        (
            "FLUX_G",
            "FLUX_R",
            "FLUX_W1",
            "FLUX_IVAR_G",
            "FLUX_IVAR_R",
            "FLUX_IVAR_W1",
            "SHAPE_R",
            "SHAPE_E1",
            "SHAPE_E2",
        ),
        "E",
    ),
    "MORPHTYPE": "4A",
    "DESINAME": "22A",
}
DESI_DEFAULTS = {
    "SPECTYPE": "GALAXY",
    "ZWARN": 0,
    "ZCAT_PRIMARY": True,
    "OBJTYPE": "TGT",
    "Z": Z,
    "ZERR": 1e-5,
    "DELTACHI2": 100.0,
    "DESI_TARGET": desi.BGS,
    "TARGET_RA": RA,
    "TARGET_DEC": DEC,
    "FLUX_G": 100.0,
    "FLUX_R": 200.0,
    "FLUX_W1": 300.0,
    "FLUX_IVAR_G": 1.0,
    "FLUX_IVAR_R": 1.0,
    "FLUX_IVAR_W1": 1.0,
    "SHAPE_R": 2.0,
    "SHAPE_E1": 0.2,
    "SHAPE_E2": 0.0,
    "MORPHTYPE": "EXP",
    "DESINAME": "DESI J000.0000+00.0000",
}
SDSS_FORMATS = {
    "SPECOBJID": "22A",
    "CLASS": "6A",
    "ZWARNING": "J",
    "SPECPRIMARY": "B",
    "Z": "E",
    "Z_ERR": "E",
    "PLUG_RA": "D",
    "PLUG_DEC": "D",
    "SN_MEDIAN_ALL": "E",
}
SDSS_DEFAULTS = {
    "CLASS": "GALAXY",
    "ZWARNING": 0,
    "SPECPRIMARY": 1,
    "Z": Z,
    "Z_ERR": 2e-5,
    "PLUG_RA": RA,
    "PLUG_DEC": DEC,
    "SN_MEDIAN_ALL": 10.0,
}


def write_fits(
    path: Path, formats: dict[str, str], defaults: dict, found: list[dict]
) -> Path:
    full = [defaults | row for row in found]
    columns = [
        fits.Column(
            name=name, format=form, array=np.array([r.get(name, 0) for r in full])
        )
        for name, form in formats.items()
    ]
    fits.BinTableHDU.from_columns(columns).writeto(path)
    return path


def desi_file(path: Path, found: list[dict]) -> Path:
    """Rows 10″ apart in dec, unless placed."""
    given = [
        {"TARGETID": 1000 + i, "TARGET_DEC": DEC + i / 360} | row
        for i, row in enumerate(found)
    ]
    return write_fits(path, DESI_FORMATS, DESI_DEFAULTS, given)


def sdss_file(path: Path, found: list[dict]) -> Path:
    given = [
        {"SPECOBJID": f"{(5000 + i) << 24:>22}", "PLUG_DEC": DEC + i / 360} | row
        for i, row in enumerate(found)
    ]
    return write_fits(path, SDSS_FORMATS, SDSS_DEFAULTS, given)


def staged(reader: Desi | Sdss) -> pa.Table:
    return pa.concat_tables(list(reader.batches(fake_idents())))


class TestFitsTable:
    """Columns read from the mapped rows, in native order."""

    def test_columns(self, tmp_path):
        path = desi_file(
            tmp_path / "z.fits",
            [{"ZCAT_PRIMARY": False, "Z": 0.5}, {"OBJTYPE": "SKY"}],
        )
        table = FitsTable.open(path)
        assert len(table) == 2
        primary = table.read("ZCAT_PRIMARY", slice(0, 2))
        assert primary.dtype == bool
        assert primary.tolist() == [False, True]
        assert table.read("Z", np.array([0])).tolist() == [0.5]
        assert table.read("TARGETID", slice(0, 2)).tolist() == [1000, 1001]
        assert table.read("OBJTYPE", slice(0, 2)).tolist() == [b"TGT", b"SKY"]

    def test_raw_columns_are_refused_or_read_as_values(self, tmp_path):
        path = tmp_path / "t.fits"
        fits.BinTableHDU.from_columns(
            [
                fits.Column(name="P", format="1L", array=np.array([True, False])),
                fits.Column(
                    name="U", format="K", bzero=2**63, array=np.array([1, 2], np.uint64)
                ),
            ]
        ).writeto(path)
        table = FitsTable.open(path)
        assert table.read("P", slice(0, 2)).tolist() == [True, False]
        with pytest.raises(ValueError, match="scaled"):
            table.read("U", slice(0, 2))


class TestDesiSelection:
    """Galaxies with no warning, the best spectrum of a target, over the Δχ²
    floor of one of their classes."""

    @pytest.fixture
    def table(self, tmp_path: Path) -> pa.Table:
        path = desi_file(
            tmp_path / "zall.fits",
            [
                {"DESINAME": "bgs"},
                {"DESINAME": "bgs, low", "DELTACHI2": 30.0},
                {"DESINAME": "lrg", "DESI_TARGET": desi.LRG, "DELTACHI2": 20.0},
                {
                    "DESINAME": "lrg, far",
                    "DESI_TARGET": desi.LRG,
                    "DELTACHI2": 20.0,
                    "Z": desi.LRG_MAX_Z + 0.1,
                },
                {
                    "DESINAME": "sv3 lrg and bgs",
                    "DESI_TARGET": 0,
                    "SV3_DESI_TARGET": desi.LRG | desi.BGS,
                    "DELTACHI2": 20.0,
                },
                {
                    "DESINAME": "elg, low",
                    "DESI_TARGET": 1 << 1,
                    "DELTACHI2": desi.OTHER_FLOOR - 1,
                },
                {"DESINAME": "star", "SPECTYPE": "STAR"},
                {"DESINAME": "qso", "SPECTYPE": "QSO"},
                {"DESINAME": "warning", "ZWARN": 4},
                {"DESINAME": "repeat", "ZCAT_PRIMARY": False},
                {"DESINAME": "sky", "OBJTYPE": "SKY"},
                {"DESINAME": "slow", "Z": 0.0005},
                {"DESINAME": "near", "Z": 0.0015},
                {"DESINAME": "near point", "Z": 0.0015, "MORPHTYPE": "PSF"},
                {
                    "DESINAME": "near, no profile",
                    "Z": 0.0015,
                    "MORPHTYPE": "",
                    "SHAPE_R": 0.0,
                },
                {"DESINAME": "point", "MORPHTYPE": "PSF", "SHAPE_R": 0.0},
            ],
        )
        return staged(Desi(path, scratch=tmp_path / "scratch"))

    def test_kept_rows(self, table):
        assert sorted(table["name"].to_pylist()) == [
            "bgs",
            "lrg",
            "near",
            "point",
            "sv3 lrg and bgs",
        ]

    def test_columns(self, table):
        row = next(r for r in table.to_pylist() if r["name"] == "bgs")
        assert row["catalogue_id"] == "1000"
        assert (row["z"], row["match_z"]) == (pytest.approx(Z), pytest.approx(Z))
        assert (row["z_frame"], row["z_technique"]) == (HELIOCENTRIC, "SPEC")
        assert row["w1_mag"] == pytest.approx(22.5 - 2.5 * math.log10(300) - 2.699)
        assert row["w1_mag_error"] == pytest.approx(2.5 / math.log(10) / 300)
        assert row["w1_partial"] is False
        assert row["g_mag"] == pytest.approx(22.5 - 2.5 * math.log10(100))
        assert row["r_mag"] == pytest.approx(22.5 - 2.5 * math.log10(200))
        assert row["diameter"] == pytest.approx(4 / 60)
        assert row["diameter_definition"] == "half-light"
        assert row["match_size"] == pytest.approx(2.0)
        assert row["axis_ratio"] == pytest.approx(0.8 / 1.2)
        assert row["position_angle"] == pytest.approx(0.0)
        assert row["match_error"] == desi.MATCH_ERROR
        assert row["links"] is None


class TestDesiColumns:
    """Magnitudes under the signal-to-noise floor and shapes of points."""

    def rows(self, tmp_path: Path, found: list[dict]) -> list[dict]:
        path = desi_file(tmp_path / "zall.fits", found)
        return staged(Desi(path, scratch=tmp_path)).to_pylist()

    def test_a_faint_band_gives_no_magnitude(self, tmp_path):
        (row,) = self.rows(tmp_path, [{"FLUX_W1": 2.0, "FLUX_G": -1.0}])
        assert row["w1_mag"] is None
        assert row["w1_partial"] is None
        assert row["g_mag"] is None
        assert row["r_mag"] is not None

    def test_a_point_has_no_shape(self, tmp_path):
        (row,) = self.rows(tmp_path, [{"MORPHTYPE": "PSF", "SHAPE_R": 0.0}])
        assert (row["diameter"], row["axis_ratio"], row["match_size"]) == (
            None,
            None,
            None,
        )
        assert row["diameter_definition"] is None

    def test_the_angle_is_east_of_north(self, tmp_path):
        (row,) = self.rows(tmp_path, [{"SHAPE_E1": 0.0, "SHAPE_E2": 0.3}])
        assert row["position_angle"] == pytest.approx(45.0)


class TestSdss:
    """Primary galaxy spectra with no warning, their ids and names, and the
    spectra of stars."""

    @pytest.fixture
    def path(self, tmp_path: Path) -> Path:
        return sdss_file(
            tmp_path / "specObj.fits",
            [
                {"PLUG_RA": 10.684684, "PLUG_DEC": 41.268978},
                {"CLASS": "STAR"},
                {"CLASS": "QSO"},
                {"ZWARNING": 4},
                {"SPECPRIMARY": 0},
                {"CLASS": "STAR", "ZWARNING": 4},
                {"Z": -0.0001},
                {"Z_ERR": -1.0},
            ],
        )

    def test_rows(self, tmp_path, path):
        (row,) = staged(Sdss(path, scratch=tmp_path)).to_pylist()
        assert row["catalogue_id"] == str(5000 << 24)
        assert row["name"] == "SDSS J004244.32+411608.3"
        assert (row["z_frame"], row["z_technique"]) == (HELIOCENTRIC, "SPEC")
        assert row["z_error"] == pytest.approx(2e-5)
        assert row["match_size"] is None

    def test_stars(self, tmp_path, path):
        stars = Sdss(path, scratch=tmp_path).dr17().stars
        assert stars.ra.tolist() == [RA]
        assert stars.dec.tolist() == pytest.approx([DEC + 1 / 360])
        assert stars.z.tolist() == pytest.approx([Z])

    def test_the_galaxies_are_those_of_the_pass(self, tmp_path, path):
        dr17 = Sdss(path, scratch=tmp_path).dr17()
        assert dr17.galaxies.ra.tolist() == [10.684684]
        assert dr17.specobjids.tolist() == [5000 << 24]
        # Every spectrum with a redshift larger than its error but the
        # galaxy of the pass: neither the blueshift nor the failed fit.
        assert dr17.others.z.size == 5

    def test_a_redshift_not_larger_than_its_error_is_left_out(self, tmp_path):
        path = sdss_file(
            tmp_path / "specObj.fits",
            [
                {"Z": 0.5, "Z_ERR": 0.5},
                {"CLASS": "QSO", "Z": 0.5, "Z_ERR": 3.0},
                {"CLASS": "QSO", "Z": 0.5, "Z_ERR": -1.0},
            ],
        )
        dr17 = Sdss(path, scratch=tmp_path).dr17()
        assert dr17.galaxies.z.size == dr17.specobjids.size == 0
        assert dr17.others.z.size == 0

    def test_names_truncate(self):
        assert sdss.names(np.array([0.0099]), np.array([-0.00002])) == [
            "SDSS J000002.37-000000.0"
        ]


class TestStarRedshifts:
    """A slow HECATE or NED-LVS row with the velocity of a star spectrum on its
    centre loses that redshift. It mints when SIMBAD types it as a galaxy,
    and else mints nothing."""

    # SIMBAD's NGC 221 (PGC 2555) and M 31 (`fake_idents`).
    NGC_221 = (10.67, 40.87)
    M_31 = (10.68, 41.27)
    FAST = offset(RA, DEC, 600.0, 0.0)

    @staticmethod
    def stars(places: list[tuple[float, float]], velocity: np.ndarray, shift: float):
        """A star spectrum 1″ off each place, at its velocity + `shift`."""
        on = [offset(ra, dec, 1.0, 90.0) for ra, dec in places]
        return sdss.Spectra(
            np.array([p[0] for p in on]),
            np.array([p[1] for p in on]),
            (velocity + shift) / C,
        )

    def hecate(
        self, tmp_path: Path, shift: float = 50.0, idents: Idents | None = None
    ) -> pa.Table:
        """The rows of a slow galaxy that SIMBAD lacks, a slow NGC 221 and a
        fast galaxy, each on a star."""
        places = [(RA, DEC), self.NGC_221, self.FAST]
        velocity = np.array([100.0, -100.0, 400.0])
        lines = [
            hecate_line(pgc, ra, dec, v, major=0.5)
            for pgc, (ra, dec), v in zip((1, 2555, 3), places, velocity)
        ]
        with gzip.open(tmp_path / "hecate.dat.gz", "wt") as handle:
            handle.write("\n".join(lines) + "\n")
        stars = self.stars(places, velocity, shift)
        given = fake_idents() if idents is None else idents
        (table,) = Hecate(tmp_path, dr17=lambda: sdss.Dr17(stars=stars)).batches(given)
        return table

    def test_a_row_that_simbad_lacks_is_dropped(self, tmp_path):
        assert self.hecate(tmp_path)["catalogue_id"].to_pylist() == ["2555", "3"]

    def test_the_report_lists_the_rows(self, tmp_path):
        idents = fake_idents()
        self.hecate(tmp_path, idents=idents)
        kind = "  hecate: rows with the redshift of a star spectrum on their centre"
        assert idents.events.lines(None)[1:] == [
            f"{kind} mint without it: 1",
            "    2555",
            f"{kind} mint nothing: 1",
            "    1",
        ]

    def test_a_simbad_galaxy_mints_without_the_redshift(self, tmp_path):
        ngc_221, fast = self.hecate(tmp_path).to_pylist()
        assert [ngc_221[c] for c in rows.REDSHIFT_COLUMNS] == [None] * 5
        assert (ngc_221["match_error"], fast["match_error"]) == (1.5, 10.0)
        assert ngc_221["w1_mag"] is None and ngc_221["diameter"] == 1.0
        assert fast["z"] == pytest.approx(400 / C)

    def test_a_star_at_another_velocity_changes_nothing(self, tmp_path):
        table = self.hecate(tmp_path, shift=400.0)
        assert table["catalogue_id"].to_pylist() == ["1", "2555", "3"]
        assert table["z"].null_count == 0

    def test_ned_lvs_rows(self, tmp_path):
        ra, dec = self.M_31
        path = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {"objname": "MESSIER 031", "ra": ra, "dec": dec, "z": 1e-4},
                {"objname": "WISEA J100000.00+020000.0", "z": 1e-4},
            ],
        )
        given = [self.M_31, (150.0, 2.0)]
        stars = self.stars(given, np.full(2, 1e-4 * C), 0.0)
        found = NedLvs(path=path, dr17=lambda: sdss.Dr17(stars=stars)).batches(
            fake_idents()
        )
        (m31,) = pa.concat_tables(list(found)).to_pylist()
        assert m31["name"] == "M 31"
        assert (m31["z"], m31["z_frame"], m31["match_z"]) == (None, None, None)
        assert m31["w1_mag"] == pytest.approx(14.0)

    def test_redshift_takes_another_source(self, tmp_path):
        ngc_221 = self.hecate(tmp_path).slice(0, 1).to_pylist()[0]
        given = [ngc_221 | {"source": HECATE}, {"source": COSMICFLOWS_4, "z": 0.003}]
        merged = pa.table(
            {
                "id": [encode(0, REDSHIFT_TABLE, 1)] * 2,
                "source": [row["source"] for row in given],
                **{
                    f.name: pa.array([row.get(f.name) for row in given], f.type)
                    for g in REDSHIFT.groups
                    for f in g.columns
                },
            }
        )
        (row,) = merge_by_source_order(REDSHIFT, merged).to_pylist()
        assert (row["z"], row["redshift_source"]) == (0.003, COSMICFLOWS_4)
        assert row["position_source"] == HECATE


def redshift_columns(given: list[dict]) -> dict[str, pa.Array]:
    """The columns of Redshift's groups of the rows given."""
    return {
        f.name: pa.array([row.get(f.name) for row in given], f.type)
        for g in REDSHIFT.groups
        for f in g.columns
    }


def merged_redshifts(given: list[dict]) -> list[dict]:
    """The Redshift rows of the rows given as id number, source and values."""
    table = pa.table(
        {
            "id": [encode(0, REDSHIFT_TABLE, row["id"]) for row in given],
            "source": [row["source"] for row in given],
            **redshift_columns(given),
        }
    )
    return merge_by_source_order(REDSHIFT, table).to_pylist()


# dw1258+2329: LVG's SBF 6.07 ± 0.91 Mpc, DESI's spectrum at z 1.469.
SBF_DWARF = {
    "distance_modulus": 28.92,
    "distance_modulus_error": 0.33,
    "measured_distance_method": "sbf",
}


class TestRedshiftBound:
    """A redshift above the one that the measured distance allows is of
    another galaxy, so the next source's redshift is taken."""

    def test_a_background_redshift_is_left_out(self):
        (row,) = merged_redshifts(
            [
                {"id": 1, "source": LVG, **SBF_DWARF},
                {"id": 1, "source": DESI_DR1, "z": 1.469},
                {"id": 1, "source": "sdss-dr17", "z": 0.002},
            ]
        )
        assert (row["z"], row["redshift_source"]) == (0.002, "sdss-dr17")
        assert row["measured_distance_source"] == LVG

    def test_without_another_the_galaxy_has_no_redshift(self):
        (row,) = merged_redshifts(
            [
                {"id": 1, "source": LVG, **SBF_DWARF},
                {"id": 1, "source": DESI_DR1, "z": 1.469},
            ]
        )
        assert (row["z"], row["redshift_source"]) == (None, None)

    def test_a_redshift_below_it_and_a_broad_distance_change_nothing(self):
        broad = SBF_DWARF | {"measured_distance_method": "tully-fisher"}
        found = merged_redshifts(
            [
                {"id": 1, "source": LVG, **SBF_DWARF},
                {"id": 1, "source": DESI_DR1, "z": 0.002},
                {"id": 2, "source": LVG, **broad},
                {"id": 2, "source": DESI_DR1, "z": 1.469},
            ]
        )
        assert [row["z"] for row in found] == [0.002, 1.469]

    def test_the_rank_of_a_distance_orders_as_the_merge(self):
        """LVG's SN Ia at 20 Mpc, NED's TRGB at 30 Mpc and HECATE's TRGB,
        a source of last resort, with the smallest error."""
        distances = {
            LVG: (31.51, 0.1, "sn-ia"),
            NED_LVS: (32.39, 0.1, "trgb"),
            HECATE: (32.0, 0.01, "trgb"),
        }
        given = {
            source: {
                "distance_modulus": modulus,
                "distance_modulus_error": error,
                "measured_distance_method": method,
            }
            for source, (modulus, error, method) in distances.items()
        }
        ranks = [
            float(
                merge_rank(
                    REDSHIFT,
                    "measured_distance",
                    source,
                    pa.table(redshift_columns([row])),
                )[0]
            )
            for source, row in given.items()
        ]
        (merged,) = merged_redshifts(
            [{"id": 1, "source": source, **row} for source, row in given.items()]
        )
        assert merged["measured_distance_source"] == NED_LVS
        assert np.argsort(ranks).tolist() == [1, 0, 2]

    def test_a_group_takes_no_redshift_above_the_distance(self):
        """A dwarf at SBF 6 Mpc whose NED z is 0.1048 gives its group no z, so
        T15 does not place the group at 220 Mpc. Another galaxy's z and one
        below its limit count."""

        def catalogue(name: str) -> Hecate:
            return Hecate(source=Source(name, name, "1", home=REDSHIFT_TABLE))

        def table(given: list[dict]) -> pa.Table:
            return pa.table(
                {
                    "ra": [RA] * len(given),
                    "dec": [DEC] * len(given),
                    "claims": pa.array(
                        [[claim(*PGC, row["pgc"])] for row in given], CLAIMS
                    ),
                    "z": pa.array([row.get("z") for row in given], pa.float64()),
                    "z_frame": ["cmb" if "z" in row else None for row in given],
                    "match_z": pa.array([row.get("z") for row in given], pa.float32()),
                    **{
                        column: pa.array([row.get(key) for row in given], pa.float32())
                        for column, key in (
                            ("match_z_limit", "limit"),
                            ("match_z_limit_rank", "rank"),
                        )
                    },
                }
            )

        sbf = {"limit": 0.013, "rank": 2.1}
        lvg = table([{"pgc": 100} | sbf, {"pgc": 300} | sbf])
        ned = table(
            [
                {"pgc": 100, "z": 0.1048},
                {"pgc": 200, "z": 0.02},
                {"pgc": 300, "z": 0.002},
            ]
        )
        numbers, z = galaxy_ingest.galaxy_redshifts(
            [catalogue(LVG), catalogue(NED_LVS)],
            [[lvg], [ned]],
            {Hecate().families: fake_idents()},
        )
        assert numbers.tolist() == [200, 300]
        assert z.tolist() == pytest.approx([0.02, 0.002])

    @pytest.mark.parametrize("cf4_z", [None, 0.02])
    def test_a_redshift_that_gave_way_gives_the_spectrum_s(self, cf4_z):
        """`Dr17.supersede` leaves the spectrum's redshift in `match_z` only:
        it is the galaxy's in Redshift, so the groups take it, last in pass
        order, as the SDSS row brings it: after Cosmicflows-4's."""

        def table(z: float | None, match_z: float) -> pa.Table:
            return pa.table(
                {
                    "ra": [RA],
                    "dec": [DEC],
                    "claims": pa.array([[claim(*PGC, 100)]], CLAIMS),
                    "z": pa.array([z], pa.float64()),
                    "z_frame": pa.array([z and HELIOCENTRIC], pa.string()),
                    "match_z": pa.array([match_z], pa.float32()),
                }
            )

        numbers, z = galaxy_ingest.galaxy_redshifts(
            [Hecate(), Cosmicflows4()],
            [[table(None, 0.05)], [table(cf4_z, cf4_z or np.nan)]],
            {Hecate().families: fake_idents(), Cosmicflows4().families: fake_idents()},
        )
        assert numbers.tolist() == [100]
        assert z[0] == pytest.approx(
            cosmology.cmb_redshift(
                np.array([np.float32(cf4_z or 0.05)]), np.array([RA]), np.array([DEC])
            )[0]
        )

    def test_another_catalogue_s_limit_keeps_a_redshift_from_giving_way(self, tmp_path):
        """A dwarf that HECATE gives an SDSS redshift, with a background
        galaxy's spectrum on its centre: an SBF distance of another catalogue
        keeps HECATE's redshift and leaves the spectrum to its own galaxy."""
        velocity = 1500.0
        with gzip.open(tmp_path / "hecate.dat.gz", "wt") as handle:
            handle.write(hecate_line(3, RA, DEC, velocity, major=0.5) + "\n")
        on = offset(RA, DEC, 0.1, 30.0)
        dr17 = sdss.Dr17(
            galaxies=sdss.Spectra(
                np.array([on[0]]), np.array([on[1]]), np.array([0.3])
            ),
            specobjids=np.array([7 << 24], np.uint64),
            errors=np.array([2e-5]),
        )
        cited = sdss.Spectra(np.array([RA]), np.array([DEC]), np.array([velocity / C]))

        def row(limits: sdss.Limits) -> dict:
            reader = Hecate(
                tmp_path, dr17=lambda: dr17, cited=lambda: cited, limits=limits
            )
            ((found,),) = [table.to_pylist() for table in reader.batches(fake_idents())]
            return found

        given = row(sdss.Limits())
        assert given["z"] is None and given["match_z"] == pytest.approx(0.3)
        sbf = sdss.Limits(np.array([3]), np.array([0.013]), np.array([2.1]))
        kept = row(sbf)
        assert [kept["z"], kept["match_z"]] == pytest.approx([velocity / C] * 2)
        assert not any(c["catalogue"] == "sdss" for c in kept["claims"] or [])

    def test_a_limit_reaches_a_galaxy_through_its_simbad_object(self):
        """As the engine's limit of an object reaches its rows: an LVG row
        with no PGC number reaches a HECATE row that links its SIMBAD object,
        not one that gives only another PGC number of that object."""
        idents = Idents.of(
            spelling(pa.array(["M 31"])),
            np.array([1]),
            np.array([1, 1]),
            np.array([2557, 9999]),
            pa.table({"oid": pa.array([1], pa.int64()), "main_id": ["M  31"]}),
            np.zeros(0, np.int64),
        )

        def table(given: list[dict]) -> pa.Table:
            return pa.table(
                {
                    **{
                        column: pa.array(
                            [
                                [claim(*release, row[column])]
                                if column in row
                                else None
                                for row in given
                            ],
                            CLAIMS,
                        )
                        for column, release in (("claims", PGC), ("links", SIMBAD_OID))
                    },
                    **{
                        column: pa.array([row.get(key) for row in given], pa.float32())
                        for column, key in (
                            ("match_z_limit", "limit"),
                            ("match_z_limit_rank", "rank"),
                        )
                    },
                }
            )

        sbf = {"limit": 0.013, "rank": 2.1}
        lvg = table([{"links": 1} | sbf, {"claims": 9999, "limit": 0.02, "rank": 3.0}])
        limits = galaxy_ingest.galaxy_limits([Lvg()], [[lvg]], {Lvg().families: idents})
        hecate = table(
            [
                {"claims": 2557, "links": 1},
                {"links": 1},
                {"claims": 9999},
                {"claims": 2557},
            ]
        )
        found = limits.of(hecate, *idents.galaxy_keys(hecate))
        assert found[:3].tolist() == pytest.approx([0.013, 0.013, 0.02])
        assert np.isnan(found[3])

    def test_a_catalogue_whose_redshifts_give_way_is_read_after_the_others(self):
        """So HECATE takes the limits of Cosmicflows-4 and NED-LVS, which come
        after it in pass order."""
        found = [Lvg(), Hecate(), Cosmicflows4(), NedLvs(), Desi()]
        assert galaxy_ingest._read_order(found) == [0, 2, 4, 3, 1]


class TestDr17:
    """A catalogue's redshift that is SDSS's gives way to the DR17 galaxy
    spectrum on its centre when the two differ, and claims that spectrum: so
    the galaxy that the old redshift kept apart joins."""

    # VPC 0555: NED-LVS cites z 0.003441 from DR3, DR17's spectrum 0.1″ away
    # has z 0.08921.
    SDSS_REFCODE = "2004SDSS3.C...0000:"
    OLD_Z, DR17_Z = 0.003441, 0.08921
    # The galaxy elsewhere, with a redshift from another work.
    ELSEWHERE = offset(RA, DEC, 600.0, 90.0)

    def files(self, tmp_path: Path) -> tuple[Path, Path]:
        on = offset(RA, DEC, 0.1, 30.0)
        ned = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "VPC 0555",
                    "ra": RA,
                    "dec": DEC,
                    "z": self.OLD_Z,
                    "z_refcode": self.SDSS_REFCODE,
                },
                {
                    "objname": "WISEA J000000.00+000000.0",
                    "ra": self.ELSEWHERE[0],
                    "dec": self.ELSEWHERE[1],
                    "z": self.OLD_Z,
                    "z_refcode": "1999ApJ...000..000X",
                },
            ],
        )
        spectra = sdss_file(
            tmp_path / "specObj.fits",
            [
                {"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": self.DR17_Z},
                {
                    "PLUG_RA": self.ELSEWHERE[0],
                    "PLUG_DEC": self.ELSEWHERE[1],
                    "Z": self.DR17_Z,
                },
            ],
        )
        return ned, spectra

    def test_a_redshift_cited_from_sdss_gives_way(self, tmp_path):
        ned, spectra = self.files(tmp_path)
        dr17 = Sdss(spectra, scratch=tmp_path).dr17
        found = pa.concat_tables(
            list(NedLvs(path=ned, dr17=dr17).batches(fake_idents()))
        )
        vpc, elsewhere = sorted(found.to_pylist(), key=lambda row: row["match_ra"])
        assert [vpc[c] for c in rows.REDSHIFT_COLUMNS[1:]] == [None] * 4
        assert vpc["match_z"] == pytest.approx(self.DR17_Z)
        assert {"catalogue": "sdss", "release": "specobjid"} | {
            "catalogue_id": str(5000 << 24)
        } in vpc["claims"]
        assert elsewhere["z"] == pytest.approx(self.OLD_Z)
        assert elsewhere["match_z"] == pytest.approx(self.OLD_Z)

    def test_a_spectrum_with_an_error_past_its_redshift_changes_nothing(self, tmp_path):
        ned, _ = self.files(tmp_path)
        on = offset(RA, DEC, 0.1, 30.0)
        spectra = sdss_file(
            tmp_path / "broken.fits",
            [{"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": self.DR17_Z, "Z_ERR": 21.7}],
        )
        dr17 = Sdss(spectra, scratch=tmp_path).dr17
        found = pa.concat_tables(
            list(NedLvs(path=ned, dr17=dr17).batches(fake_idents()))
        )
        vpc = min(found.to_pylist(), key=lambda row: row["match_ra"])
        assert [vpc["z"], vpc["match_z"]] == pytest.approx([self.OLD_Z] * 2)
        assert not vpc["claims"]

    @pytest.mark.parametrize(("error", "keeps"), [(0.51077, True), (0.0025, False)])
    def test_a_vague_spectrum_joins_but_leaves_the_redshift(
        self, tmp_path, root, backup, error, keeps
    ):
        """VCC 0461: NED cites 0.004659 ± 0.00037 from SDSS, where DR17's fit
        at S/N 1 gives 0.56082 ± 0.51077, 1.3σ away: it does not disprove
        NED's. An error of 480 km/s does, however large."""
        on = offset(RA, DEC, 0.1, 30.0)
        ned = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "VCC 0461",
                    "ra": RA,
                    "dec": DEC,
                    "z": 0.004659,
                    "z_unc": 0.00037,
                    "z_refcode": "2006SDSS4.C...0000:",
                }
            ],
        )
        spectra = sdss_file(
            tmp_path / "specObj.fits",
            [{"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": 0.56082, "Z_ERR": error}],
        )
        sdss_reader = Sdss(spectra, scratch=tmp_path)
        ned_reader = NedLvs(path=ned, dr17=sdss_reader.dr17)
        with IngestRun.start(root, backup) as run:
            (table,) = list(ned_reader.batches(fake_idents()))
            run.add(ned_reader.source, [table])
            run.add(sdss_reader.source, sdss_reader.batches(fake_idents()))
            run.commit()
        galaxy = id_of(root, ned_reader.source, "VCC 0461")
        assert galaxy != 0 and id_of(root, sdss_reader.source, 5000 << 24) == galaxy
        (row,) = table.to_pylist()
        assert (row["z"] is not None) == keeps
        assert row["match_z"] == pytest.approx(0.004659 if keeps else 0.56082)
        if keeps:
            (merged,) = merged_redshifts(
                [
                    {"id": 1, "source": SDSS_DR17, "z": 0.56082, "z_error": error},
                    {"id": 1, "source": NED_LVS, "z": 0.004659, "z_error": 0.00037},
                ]
            )
            assert merged["z"] == pytest.approx(0.004659)

    def test_the_twin_joins_and_the_older_id_stays(self, tmp_path, root, backup):
        ned, spectra = self.files(tmp_path)
        sdss_reader = Sdss(spectra, scratch=tmp_path)

        def ingest(ned_reader: NedLvs) -> None:
            with IngestRun.start(root, backup) as run:
                for reader in (ned_reader, sdss_reader):
                    run.add(reader.source, reader.batches(fake_idents()))
                run.commit()

        ingest(NedLvs(path=ned))
        galaxy = id_of(root, NedLvs().source, "VPC 0555")
        twin = id_of(root, sdss_reader.source, 5000 << 24)
        assert 0 not in (galaxy, twin) and galaxy != twin
        ingest(NedLvs(path=ned, dr17=sdss_reader.dr17))
        registry = Registry(root)
        assert registry.lookup("sdss", "specobjid", [str(5000 << 24)])[0] == galaxy
        assert id_of(root, NedLvs().source, "VPC 0555") == galaxy
        assert registry.aliases()[twin] == galaxy

    def test_hecate_s_velocity_is_sdss_s_where_a_spectrum_has_it(self, tmp_path):
        old_v, on = self.OLD_Z * C, offset(RA, DEC, 0.1, 30.0)
        with gzip.open(tmp_path / "hecate.dat.gz", "wt") as handle:
            for pgc, (ra, dec) in enumerate(((RA, DEC), self.ELSEWHERE), 1):
                handle.write(hecate_line(pgc, ra, dec, old_v, major=0.5) + "\n")
        spectra = sdss_file(
            tmp_path / "specObj.fits",
            [
                {"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": self.DR17_Z},
                # A repeat spectrum of a failed fit, at HECATE's velocity.
                {
                    "PLUG_RA": on[0],
                    "PLUG_DEC": on[1],
                    "Z": self.OLD_Z,
                    "SPECPRIMARY": 0,
                },
                {
                    "PLUG_RA": self.ELSEWHERE[0],
                    "PLUG_DEC": self.ELSEWHERE[1],
                    "Z": self.DR17_Z,
                },
            ],
        )
        dr17 = Sdss(spectra, scratch=tmp_path).dr17
        (table,) = Hecate(tmp_path, dr17=dr17).batches(fake_idents())
        given_way, elsewhere = table.to_pylist()
        assert given_way["z"] is None
        assert given_way["match_z"] == pytest.approx(self.DR17_Z)
        assert elsewhere["z"] == pytest.approx(self.OLD_Z, rel=1e-3)

    def ned_rows(self, tmp_path: Path, ned: list[dict], dr17: list[dict]) -> list:
        """The NED-LVS pass rows of `ned`, with SDSS-cited redshifts, against
        the DR17 spectra `dr17`, by catalogue id."""
        path = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [{"z_refcode": self.SDSS_REFCODE} | row for row in ned],
        )
        spectra = Sdss(sdss_file(tmp_path / "specObj.fits", dr17), scratch=tmp_path)
        found = NedLvs(path=path, dr17=spectra.dr17).batches(fake_idents())
        return sorted(pa.concat_tables(list(found)).to_pylist(), key=str)

    def hecate_rows(self, tmp_path: Path, velocity: float, dr17: list[dict]) -> list:
        """The HECATE pass rows of one galaxy at RA, DEC against `dr17`."""
        with gzip.open(tmp_path / "hecate.dat.gz", "wt") as handle:
            handle.write(hecate_line(1, RA, DEC, velocity, major=0.5) + "\n")
        spectra = Sdss(sdss_file(tmp_path / "specObj.fits", dr17), scratch=tmp_path)
        (table,) = Hecate(tmp_path, dr17=spectra.dr17).batches(fake_idents())
        return table.to_pylist()

    def test_a_redshift_that_the_distance_allows_stays(self, tmp_path):
        """A near dwarf with SBF 6 Mpc and its own SDSS z keeps that z
        against a background galaxy's spectrum on its centre."""
        on = offset(RA, DEC, 0.3, 30.0)
        (dwarf,) = self.ned_rows(
            tmp_path,
            [
                {
                    "objname": "dwarf",
                    "ra": RA,
                    "dec": DEC,
                    "z": 0.0015,
                    "ziDist": 6.0,
                    "ziDist_unc": 0.6,
                    "ziDist_method": "SBF",
                    "ziDist_indicator": "S",
                }
            ],
            [{"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": 0.3}],
        )
        assert dwarf["z"] == pytest.approx(0.0015)
        assert dwarf["match_z"] == pytest.approx(0.0015)
        assert not any(c["catalogue"] == "sdss" for c in dwarf["claims"] or [])

    def test_a_twin_off_the_spectrum_gives_way_with_its_twin(self, tmp_path):
        """Two NED rows of one galaxy at one z: only the twin that is left
        out lies within 1″ of the DR17 spectrum. The row that stays takes its
        spectrum, so the galaxy stays one."""
        spectrum = offset(RA, DEC, 1.5, 90.0)
        near = offset(RA, DEC, 1.4, 90.0)
        (galaxy,) = self.ned_rows(
            tmp_path,
            [
                {"objname": "VPC 0555", "ra": RA, "dec": DEC, "z": self.OLD_Z},
                {
                    "objname": "WISEA J000000.00+000000.0",
                    "ra": near[0],
                    "dec": near[1],
                    "z": self.OLD_Z,
                },
            ],
            [{"PLUG_RA": spectrum[0], "PLUG_DEC": spectrum[1], "Z": self.DR17_Z}],
        )
        assert galaxy["catalogue_id"] == "VPC 0555"
        assert galaxy["twins"] == ["WISEA J000000.00+000000.0"]
        assert galaxy["match_z"] == pytest.approx(self.DR17_Z)
        assert str(5000 << 24) in {c["catalogue_id"] for c in galaxy["claims"]}

    def test_twins_on_one_spectrum_give_way_together(self, tmp_path):
        """Both twins lie within 1″ of the DR17 spectrum, and only the twin
        left out cites SDSS: the partner's own spectrum is the twin's, so it
        takes it."""
        spectrum = offset(RA, DEC, 0.3, 90.0)
        near = offset(RA, DEC, 0.2, 90.0)
        (galaxy,) = self.ned_rows(
            tmp_path,
            [
                {
                    "objname": "VPC 0555",
                    "ra": RA,
                    "dec": DEC,
                    "z": self.OLD_Z,
                    "z_refcode": "1999ApJ...000..000X",
                },
                {
                    "objname": "WISEA J000000.00+000000.0",
                    "ra": near[0],
                    "dec": near[1],
                    "z": self.OLD_Z,
                },
            ],
            [{"PLUG_RA": spectrum[0], "PLUG_DEC": spectrum[1], "Z": self.DR17_Z}],
        )
        assert galaxy["twins"] == ["WISEA J000000.00+000000.0"]
        assert galaxy["match_z"] == pytest.approx(self.DR17_Z)
        assert str(5000 << 24) in {c["catalogue_id"] for c in galaxy["claims"]}

    def test_a_twin_with_a_spectrum_of_its_own_keeps_its_redshift(self, tmp_path):
        """As above, but the row that stays cites another work and has a
        galaxy spectrum of its own on its centre, at another z: the left-out
        twin's spectrum is not its galaxy's."""
        spectrum = offset(RA, DEC, 1.5, 90.0)
        near = offset(RA, DEC, 1.4, 90.0)
        own = offset(RA, DEC, 0.2, 0.0)
        (galaxy,) = self.ned_rows(
            tmp_path,
            [
                {
                    "objname": "VPC 0555",
                    "ra": RA,
                    "dec": DEC,
                    "z": self.OLD_Z,
                    "z_refcode": "1999ApJ...000..000X",
                },
                {
                    "objname": "WISEA J000000.00+000000.0",
                    "ra": near[0],
                    "dec": near[1],
                    "z": self.OLD_Z,
                },
            ],
            [
                {"PLUG_RA": spectrum[0], "PLUG_DEC": spectrum[1], "Z": self.DR17_Z},
                {"PLUG_RA": own[0], "PLUG_DEC": own[1], "Z": 0.2},
            ],
        )
        assert galaxy["twins"] == ["WISEA J000000.00+000000.0"]
        assert galaxy["z"] == pytest.approx(self.OLD_Z)
        assert not any(c["catalogue"] == "sdss" for c in galaxy["claims"] or [])

    def test_a_row_that_gives_way_joins_the_row_of_the_galaxy(
        self, tmp_path, root, backup, caplog
    ):
        """SDSS J115830.07+311301.9: NED lists the galaxy twice, once at the
        SDSS z of another spectrum, once at DR17's. The two rows are twins
        only at DR17's z, so the galaxy that the old z kept apart joins."""
        near = offset(RA, DEC, 0.1, 30.0)
        ned = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "VPC 0555",
                    "ra": RA,
                    "dec": DEC,
                    "z": self.OLD_Z,
                    "z_refcode": self.SDSS_REFCODE,
                },
                {
                    "objname": "2MASX J00000000+0000000",
                    "ra": near[0],
                    "dec": near[1],
                    "z": self.DR17_Z,
                    "z_refcode": "1999ApJ...000..000X",
                },
            ],
        )
        spectra = sdss_file(
            tmp_path / "specObj.fits",
            [{"PLUG_RA": near[0], "PLUG_DEC": near[1], "Z": self.DR17_Z}],
        )
        sdss_reader = Sdss(spectra, scratch=tmp_path)

        def ingest(ned_reader: NedLvs) -> None:
            with IngestRun.start(root, backup) as run:
                for reader in (ned_reader, sdss_reader):
                    run.add(reader.source, reader.batches(fake_idents()))
                run.commit()

        ingest(NedLvs(path=ned))
        ghost = id_of(root, NedLvs().source, "VPC 0555")
        galaxy = id_of(root, NedLvs().source, "2MASX J00000000+0000000")
        assert 0 not in (ghost, galaxy) and ghost != galaxy
        caplog.clear()
        ingest(NedLvs(path=ned, dr17=sdss_reader.dr17))
        assert "holds an id of the row's catalogue" not in caplog.text
        survivor = id_of(root, NedLvs().source, "VPC 0555")
        assert survivor in (ghost, galaxy)
        assert id_of(root, NedLvs().source, "2MASX J00000000+0000000") == survivor
        assert Registry(root).lookup("sdss", "specobjid", [str(5000 << 24)])[0] == (
            survivor
        )

    @pytest.mark.parametrize(
        ("apart", "error", "twins"),
        [(0.5, 2e-5, True), (0.5, 0.04, True), (3.0, 2e-5, False)],
    )
    def test_rows_of_two_simbad_objects_at_the_spectrum_are_twins(
        self, tmp_path, apart, error, twins
    ):
        """2MASX J17034782+3443396: NED puts it 0.1″ from SDSS
        J170349.10+344353.1, at the SDSS z of another galaxy; the spectrum
        there has the other row's z. SIMBAD links each to its own object, yet
        within 1″ the spectrum is the other row's galaxy, also when the
        spectrum alone would not disprove the row's redshift: the other row
        backs it."""
        other = offset(RA, DEC, apart, 90.0)
        on = offset(RA, DEC, 0.1, 30.0)
        path = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "SDSS J1",
                    "ra": RA,
                    "dec": DEC,
                    "z": self.OLD_Z,
                    "z_refcode": self.SDSS_REFCODE,
                },
                {
                    "objname": "SDSS J2",
                    "ra": other[0],
                    "dec": other[1],
                    "z": self.DR17_Z,
                    "z_refcode": "1999ApJ...000..000X",
                },
            ],
        )
        spectra = Sdss(
            sdss_file(
                tmp_path / "specObj.fits",
                [
                    {
                        "PLUG_RA": on[0],
                        "PLUG_DEC": on[1],
                        "Z": self.DR17_Z,
                        "Z_ERR": error,
                    }
                ],
            ),
            scratch=tmp_path,
        )
        idents = Idents.of(
            spelling(pa.array(["SDSS J1", "SDSS J2"])),
            np.array([11, 12]),
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            pa.table(
                {
                    "oid": pa.array([11, 12], pa.int64()),
                    "main_id": ["SDSS J1", "SDSS J2"],
                    "otype": ["G", "G"],
                    "ra": [RA, other[0]],
                    "dec": [DEC, other[1]],
                }
            ),
            np.zeros(0, np.int64),
        )
        found = pa.concat_tables(
            list(NedLvs(path=path, dr17=spectra.dr17).batches(idents))
        )
        listed = dict(
            zip(found["catalogue_id"].to_pylist(), found["twins"].to_pylist())
        )
        if twins:
            assert listed == {"SDSS J1": ["SDSS J2"]}
            assert found["match_z"][0].as_py() == pytest.approx(self.DR17_Z)
        else:
            assert listed == {"SDSS J1": None, "SDSS J2": None}

    @pytest.mark.parametrize("holds", [True, False])
    def test_a_hecate_row_whose_spectrum_another_row_has_keeps_its_redshift(
        self, tmp_path, holds
    ):
        """HECATE lists a galaxy twice, once at an SDSS velocity that the
        spectrum on its centre disproves. With no twin step, its claim would
        reach the other row's object, which holds a HECATE id, so the row
        keeps its velocity."""
        old_v = self.OLD_Z * C
        other_v = self.DR17_Z * C if holds else 3 * old_v
        other = offset(RA, DEC, 0.5, 90.0)
        on = offset(RA, DEC, 0.1, 30.0)
        with gzip.open(tmp_path / "hecate.dat.gz", "wt") as handle:
            handle.write(hecate_line(1, RA, DEC, old_v, major=0.5) + "\n")
            handle.write(hecate_line(2, *other, other_v, major=0.5) + "\n")
        dr17 = sdss.Dr17(
            galaxies=sdss.Spectra(
                np.array([on[0]]), np.array([on[1]]), np.array([self.DR17_Z])
            ),
            specobjids=np.array([7 << 24], np.uint64),
            errors=np.array([2e-5]),
        )
        cited = sdss.Spectra(np.array([RA]), np.array([DEC]), np.array([self.OLD_Z]))
        reader = Hecate(tmp_path, dr17=lambda: dr17, cited=lambda: cited)
        (table,) = reader.batches(fake_idents())
        row = table.to_pylist()[0]
        claimed = any(c["catalogue"] == "sdss" for c in row["claims"] or [])
        if holds:
            assert row["z"] == pytest.approx(self.OLD_Z, rel=1e-4) and not claimed
        else:
            assert row["z"] is None and claimed

    @pytest.mark.parametrize(("own_z", "keeps"), [(0.02225, True), (0.0516, False)])
    def test_a_knot_in_a_galaxy_that_has_both_redshifts_keeps_its_own(
        self, tmp_path, own_z, keeps
    ):
        """SDSS J155107.92+254322.4, 5.6″ from the centre of UGC 10063 at z
        0.02158: DR17's 0.02088 on the knot and NED's SDSS 0.02225 are both
        UGC 10063's, whose object holds the spectrum. A ghost redshift that
        UGC 10063 does not share gives way."""
        knot = offset(RA, DEC, 5.6, 300.0)
        ned = test_galaxy_ned_lvs.write_fits(
            tmp_path / "NEDLVS.fits",
            [
                {
                    "objname": "UGC 10063",
                    "ra": RA,
                    "dec": DEC,
                    "z": 0.02158,
                    "z_refcode": "1990ApJS...72..245S",
                    "Diam": 51.0,
                    "Diam_ba": 0.36,
                    "Diam_pa": 117.0,
                },
                {
                    "objname": "SDSS J155107.92+254322.4",
                    "ra": knot[0],
                    "dec": knot[1],
                    "z": own_z,
                    "z_refcode": "2016SDSSD.C...0000:",
                },
            ],
        )
        spectra = sdss_file(
            tmp_path / "specObj.fits",
            [{"PLUG_RA": knot[0], "PLUG_DEC": knot[1], "Z": 0.02088}],
        )
        dr17 = Sdss(spectra, scratch=tmp_path).dr17
        found = pa.concat_tables(
            list(NedLvs(path=ned, dr17=dr17).batches(fake_idents()))
        )
        row = next(r for r in found.to_pylist() if r["catalogue_id"].startswith("SDSS"))
        claimed = any(c["catalogue"] == "sdss" for c in row["claims"] or [])
        if keeps:
            assert row["z"] == pytest.approx(own_z) and not claimed
        else:
            assert row["z"] is None and claimed

    @pytest.mark.parametrize(
        ("host_gives_way", "host_error", "backed", "partner", "keeps"),
        [
            (False, 2e-5, False, None, True),
            (True, 2e-5, False, None, False),
            (True, 0.012, False, None, True),
            (True, 0.012, True, [-1, -1, -1], False),
            (False, 2e-5, False, [1, -1, -1], False),
        ],
    )
    def test_a_host_that_loses_its_redshift_or_its_row_holds_no_knot(
        self, host_gives_way, host_error, backed, partner, keeps
    ):
        """UGC 10063 holds the knot's spectrum at both redshifts, unless its
        own SDSS redshift gives way to a spectrum on its centre, or it is left
        out as the knot's twin. A spectrum on its centre that does not
        disprove its redshift leaves it that redshift, so it holds the knot,
        unless a second row there has the spectrum's redshift."""
        knot = offset(RA, DEC, 5.6, 300.0)
        second = offset(RA, DEC, 0.5, 90.0)
        z = [0.02158, 0.02225, 0.0516 if backed else math.nan]
        table = pa.table(
            {
                "match_ra": [RA, knot[0], second[0]],
                "match_dec": [DEC, knot[1], second[1]],
                "match_z": z,
                "match_size": [25.5, math.nan, math.nan],
                "match_axis_ratio": [0.36, math.nan, math.nan],
                "match_position_angle": [117.0, math.nan, math.nan],
                "match_z_limit": [math.nan] * 3,
                "z": z,
                "claims": pa.array([None] * 3, pa.list_(CROSS_ID)),
            }
        )
        for name in ("z_error", "z_frame", "z_technique"):
            table = table.append_column(name, pa.nulls(3, pa.string()))
        spectra = [(*knot, 0.02088), *([(RA, DEC, 0.0516)] if host_gives_way else [])]
        ra, dec, spectrum_z = (np.array(values) for values in zip(*spectra))
        dr17 = sdss.Dr17(
            galaxies=sdss.Spectra(ra, dec, spectrum_z),
            specobjids=np.arange(1, len(spectra) + 1, dtype=np.uint64),
            errors=np.array([2e-5, host_error][: len(spectra)]),
        )
        found = dr17.supersede(
            table,
            np.array([host_gives_way, True, False]),
            sdss.no_spectra(),
            None if partner is None else np.array(partner),
        )
        assert (found["z"][1].as_py() is not None) == keeps

    def test_a_blended_pair_keeps_its_redshifts(self, tmp_path):
        """The nearer galaxy spectrum has another z, the farther one HECATE's:
        HECATE's is the redshift of the farther galaxy."""
        old_v = self.OLD_Z * C
        nearer, farther = offset(RA, DEC, 0.2, 30.0), offset(RA, DEC, 0.8, 210.0)
        (row,) = self.hecate_rows(
            tmp_path,
            old_v,
            [
                {"PLUG_RA": nearer[0], "PLUG_DEC": nearer[1], "Z": self.DR17_Z},
                {"PLUG_RA": farther[0], "PLUG_DEC": farther[1], "Z": self.OLD_Z},
            ],
        )
        assert row["z"] == pytest.approx(self.OLD_Z, rel=1e-3)
        assert not any(c["catalogue"] == "sdss" for c in row["claims"] or [])

    def test_the_star_fit_of_a_repeat_spectrum_gives_way(self, tmp_path):
        """PGC 3387903: HECATE's 660 km/s is the star fit of a repeat
        spectrum, the primary spectrum is a galaxy at z 0.2867."""
        on = offset(RA, DEC, 0.03, 30.0)
        star_fit = {"Z": 0.0022, "CLASS": "STAR", "SPECPRIMARY": 0}
        (row,) = self.hecate_rows(
            tmp_path,
            0.0022 * C,
            [
                {"PLUG_RA": on[0], "PLUG_DEC": on[1], "Z": 0.28673},
                {"PLUG_RA": on[0], "PLUG_DEC": on[1], **star_fit},
            ],
        )
        assert row["z"] is None
        assert row["match_z"] == pytest.approx(0.28673)

    def test_a_row_on_a_star_spectrum_mints_nothing(self, tmp_path):
        """A slow row on a star spectrum with a galaxy spectrum within 1″:
        the star rule leaves it out, so it takes neither the galaxy's z nor
        its SPECOBJID."""
        velocity = 100.0
        star, galaxy = offset(RA, DEC, 0.3, 30.0), offset(RA, DEC, 0.2, 210.0)
        assert not self.hecate_rows(
            tmp_path,
            velocity,
            [
                {
                    "PLUG_RA": star[0],
                    "PLUG_DEC": star[1],
                    "Z": velocity / C,
                    "CLASS": "STAR",
                },
                {"PLUG_RA": galaxy[0], "PLUG_DEC": galaxy[1], "Z": self.DR17_Z},
            ],
        )


class TestRegionIndex:
    """The selected rows in sky-region order, read in batches of whole
    regions."""

    PLACES = tuple(
        centre(cell) for cell in (5_000_000, 3_000_000, 5_000_001, 9_000_000)
    )

    @pytest.fixture
    def table(self, tmp_path: Path) -> FitsTable:
        found = [
            {"TARGET_RA": ra, "TARGET_DEC": dec, "SPECTYPE": spectype, "Z": z}
            for ra, dec in self.PLACES
            for spectype, z in (("GALAXY", Z), ("STAR", Z), ("GALAXY", 0.2))
        ]
        return FitsTable.open(desi_file(tmp_path / "zall.fits", found))

    def index(self, table, tmp_path, regions=None) -> Index:
        return Index(
            "test",
            table,
            desi.Selection(),
            desi.LAYOUT,
            regions,
            tmp_path / "scratch",
            step=5,
        )

    def regions(self, ra, dec) -> np.ndarray:
        return sky.region_of(sky.cells(np.asarray(ra), np.asarray(dec)))

    def test_rows_in_region_order(self, table, tmp_path):
        index = self.index(table, tmp_path)
        assert sorted(index.rows.tolist()) == [0, 2, 3, 5, 6, 8, 9, 11]
        assert (np.diff(index.region) >= 0).all()
        assert index.region.tolist() == self.regions(index.ra, index.dec).tolist()
        assert Path(index.rows.filename).is_relative_to(tmp_path / "scratch")
        assert not any((tmp_path / "scratch").iterdir())

    def test_batches_hold_whole_regions(self, table, tmp_path):
        index = self.index(table, tmp_path)

        def take(rows: np.ndarray) -> pa.Table:
            return pa.table({"row": rows})

        found = index.batches(take, max_rows=4)
        assert isinstance(found, RegionBatches)
        assert found.ra.size == 8
        batches = [b["row"].to_numpy() for b in found]
        assert sorted(np.concatenate(batches).tolist()) == sorted(index.rows.tolist())
        assert all((np.diff(batch) > 0).all() and batch.size <= 4 for batch in batches)
        regions = {int(r): set() for r in index.region}
        for at, batch in enumerate(batches):
            for ra, dec in zip(
                table.read("TARGET_RA", batch), table.read("TARGET_DEC", batch)
            ):
                regions[int(self.regions([ra], [dec])[0])].add(at)
        assert all(len(held) == 1 for held in regions.values())

    def test_only_the_regions_asked_for(self, table, tmp_path):
        wanted = int(self.regions(*self.PLACES[3])[0])
        index = self.index(table, tmp_path, {wanted})
        assert index.rows.tolist() == [9, 11]

    def test_the_lower_twin_is_left_out(self, tmp_path):
        near = offset(RA, DEC, 0.5, 30.0)
        far = offset(RA, DEC, 3.0, 30.0)
        path = desi_file(
            tmp_path / "zall.fits",
            [
                {"DELTACHI2": 50.0},
                {"TARGET_RA": near[0], "TARGET_DEC": near[1], "DELTACHI2": 500.0},
                {"TARGET_RA": near[0], "TARGET_DEC": near[1], "Z": 0.2},
                {"TARGET_RA": far[0], "TARGET_DEC": far[1]},
            ],
        )
        index = self.index(FitsTable.open(path), tmp_path)
        assert sorted(index.rows.tolist()) == [1, 2, 3]

    def test_a_twin_of_a_dropped_twin_stays(self):
        dec = DEC + np.array([0.0, 1.0, 2.0]) / 3600
        found = surveys.twins(
            np.full(3, RA), dec, np.full(3, Z), np.array([3.0, 2.0, 1.0])
        )
        assert found.tolist() == [-1, 0, -1]

    def test_a_nan_rank_is_left_out(self):
        found = surveys.twins(
            np.full(2, RA), np.full(2, DEC), np.full(2, Z), np.array([np.nan, 1.0])
        )
        assert found.tolist() == [1, -1]

    def test_a_row_of_a_known_object_is_the_twin_only_of_that_object(self):
        # Three pairs 3″ apart, twins within 4″: of two objects, of one, and
        # one object and none.
        dec = DEC + np.array([0.0, 3.0, 0.0, 3.0, 0.0, 3.0]) / 3600
        ra = RA + np.repeat([0.0, 1.0, 2.0], 2)
        found = surveys.twins(
            ra,
            dec,
            np.full(6, Z),
            np.array([2.0, 1.0, 2.0, 1.0, 2.0, 1.0]),
            radius=4.0,
            objects=np.array([7, 8, 7, 7, 7, 0]),
        )
        assert found.tolist() == [-1, -1, -1, 2, -1, 4]
        assert (surveys.twins(ra, dec, np.full(6, Z), np.ones(6)) < 0).all()

    def test_rows_of_two_objects_within_near_are_twins(self):
        # Two pairs of two objects, 0.5″ and 3″ apart.
        dec = DEC + np.array([0.0, 0.5, 0.0, 3.0]) / 3600
        ra = RA + np.repeat([0.0, 1.0], 2)
        found = surveys.twins(
            ra,
            dec,
            np.full(4, Z),
            np.array([2.0, 1.0, 2.0, 1.0]),
            radius=4.0,
            objects=np.array([7, 8, 7, 8]),
            near=1.0,
        )
        assert found.tolist() == [-1, 0, -1, -1]

    def test_a_pair_without_a_row_among_takes_no_row(self):
        # Three objects 0.8″ apart in a line: the outer pair is 1.6″ apart.
        dec = DEC + np.array([0.0, 0.8, 1.6]) / 3600
        found = [
            surveys.twins(
                np.full(3, RA),
                dec,
                np.full(3, Z),
                np.array([1.0, 2.0, 3.0]),
                radius=4.0,
                objects=np.array([7, 8, 9]),
                near=1.0,
                among=among,
            ).tolist()
            for among in (None, np.array([True, False, False]))
        ]
        assert found == [[-1, 2, -1], [1, -1, -1]]

    def test_prepare_keeps_the_rows_on_disk(self, tmp_path):
        path = desi_file(tmp_path / "zall.fits", [{}, {"TARGET_DEC": OTHER_DEC}])
        prepared = galaxy_ingest.prepare(
            [Desi(path, scratch=tmp_path)],
            [],
            lambda families, names: fake_idents(),
            galaxies={},
        )
        (batches,) = prepared.batches
        assert isinstance(batches, RegionBatches)
        assert prepared.nuclei.ra.size == 2


class TestSurveyMatching:
    """Survey rows join the galaxy of an earlier row at its centre and
    redshift; inside its ellipse and off the centre, they are parts."""

    @pytest.fixture
    def ingested(self, tmp_path, root, backup):
        far = offset(RA, DEC, 40.0, 90.0)
        hecate = tmp_path / "hecate"
        hecate.mkdir()
        with gzip.open(hecate / "hecate.dat.gz", "wt") as handle:
            line = hecate_line(
                1, RA, DEC, Z * 299_792.458, major=1.0, minor=0.5, angle=90.0
            )
            handle.write(line + "\n")
        desi_path = desi_file(
            tmp_path / "zall.fits",
            [
                # At the centre, and its SDSS spectrum.
                {"TARGET_RA": RA, "TARGET_DEC": DEC},
                # 40″ east, inside the ellipse: a part.
                {"TARGET_RA": far[0], "TARGET_DEC": far[1]},
                # The same place far behind: another galaxy.
                {"TARGET_RA": far[0], "TARGET_DEC": far[1], "Z": 0.2},
                # A galaxy of its own, and its SDSS spectrum.
                {"TARGET_RA": OTHER_RA, "TARGET_DEC": OTHER_DEC, "Z": 0.1},
            ],
        )
        near = offset(OTHER_RA, OTHER_DEC, 0.3, 10.0)
        sdss_path = sdss_file(
            tmp_path / "specObj.fits",
            [
                {"PLUG_RA": near[0], "PLUG_DEC": near[1], "Z": 0.1 + 1e-4},
                {"PLUG_RA": RA, "PLUG_DEC": DEC},
            ],
        )
        readers = (
            Hecate(hecate),
            Desi(desi_path, scratch=tmp_path),
            Sdss(sdss_path, scratch=tmp_path),
        )
        with IngestRun.start(root, backup) as run:
            counts = {
                r.source.name: run.add(r.source, r.batches(fake_idents()))
                for r in readers
            }
            run.commit()
        return readers, counts

    def test_desi_and_sdss_spectra_are_one_galaxy(self, root, ingested):
        (hecate, desi_reader, sdss_reader), _ = ingested
        galaxy = id_of(root, desi_reader.source, 1003)
        assert id_of(root, sdss_reader.source, 5000 << 24) == galaxy
        centre_id = id_of(root, hecate.source, 1)
        assert id_of(root, desi_reader.source, 1000) == centre_id
        assert id_of(root, sdss_reader.source, 5001 << 24) == centre_id

    def test_an_off_centre_spectrum_in_the_ellipse_is_a_part(self, root, ingested):
        (_, desi_reader, _), counts = ingested
        assert counts[desi_reader.source.name]["parts"] == 1
        assert id_of(root, desi_reader.source, 1001) == 0
        behind = id_of(root, desi_reader.source, 1002)
        assert behind not in (0, id_of(root, desi_reader.source, 1000))
