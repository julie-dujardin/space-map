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
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.idents import Idents
from space_map_data.extrasolar.galaxies.sources import desi, rows, sdss, surveys
from space_map_data.extrasolar.galaxies.sources.desi import Desi
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.ned_lvs import NedLvs
from space_map_data.extrasolar.galaxies.sources.sdss import Sdss
from space_map_data.extrasolar.galaxies.sources.surveys import FitsTable, Index
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC
from space_map_data.extrasolar.ids import encode
from space_map_data.extrasolar.tables import (
    COSMICFLOWS_4,
    HECATE,
    REDSHIFT,
    REDSHIFT_TABLE,
    merge_by_source_order,
)
from tests.extrasolar import test_galaxy_ned_lvs
from tests.extrasolar.conftest import centre, id_of, offset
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
        stars = Sdss(path, scratch=tmp_path).stars()
        assert stars.ra.tolist() == [RA]
        assert stars.dec.tolist() == pytest.approx([DEC + 1 / 360])
        assert stars.z.tolist() == pytest.approx([Z])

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
        (table,) = Hecate(tmp_path, stars=lambda: stars).batches(given)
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
        found = NedLvs(path=path, stars=lambda: stars).batches(fake_idents())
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
