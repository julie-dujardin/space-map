"""Tests for the white-dwarf catalogues and the White-dwarf fit table."""

import gzip
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars.white_dwarfs import alone
from space_map_data.download.providers.stars.wikidata_stars import (
    GAIA_PIXEL_LEVEL,
    GAIA_PIXEL_SHIFT,
)
from space_map_data.extrasolar import families, placement, sky
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.ids import CELL_MASK, table_of
from space_map_data.extrasolar.interiors import table as interiors
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.sources import white_dwarfs
from space_map_data.extrasolar.sources.gaia import GAIA_DR4
from space_map_data.extrasolar.sources.white_dwarfs import (
    DESI,
    GENTILE_FUSILLO,
    OBRIEN,
    VINCENT,
)
from space_map_data.extrasolar.tables import (
    METADATA,
    WHITE_DWARF_FIT,
    WHITE_DWARF_FIT_TABLE,
)
from tests.extrasolar.conftest import table_rows
from tests.extrasolar.test_distances import cds_file, readme, stored_gaia
from tests.extrasolar.test_simbad import NO_BEST
from tests.extrasolar.test_stars import (
    at,
    dr4_rows,
    failing,
    gaia_star,
    gaia_stars,
)

MAIN_FIELDS = [
    ("GaiaEDR3", "I19"),
    ("Pwd", "F8.6"),
    *(
        (f"{prefix}{name}{atmosphere}", form)
        for atmosphere in ("H", "He")
        for name, form in (("Teff", "F9.2"), ("logg", "F8.6"), ("Mass", "F8.6"))
        for prefix in ("", "e_")
    ),
]
SPECTRA_FIELDS = [("GaiaEDR3", "I19"), ("S/N", "I3"), ("specClass", "A6")]
VINCENT_FIELDS = [("GaiaDR3", "I19"), ("SpType", "A3")]


def fit(source_id: int, pwd: float) -> dict:
    """A main-catalogue row with both fits."""
    return {
        "GaiaEDR3": source_id,
        "Pwd": pwd,
        "TeffH": 12000.0,
        "e_TeffH": 150.0,
        "loggH": 8.0,
        "e_loggH": 0.05,
        "MassH": 0.6,
        "e_MassH": 0.03,
        "TeffHe": 11500.0,
        "e_TeffHe": 140.0,
        "loggHe": 7.9,
        "e_loggHe": 0.05,
        "MassHe": 0.55,
        "e_MassHe": 0.03,
    }


def write_catalogues(
    directory: Path,
    fits: list[dict],
    sdss: list[tuple[int, int, str | None]],
    obrien: list[tuple[int, str]],
    desi: list[tuple[str, str, bool]],
    vincent: list[tuple[int, str]],
    neighbours: dict[int, int] | None = None,
) -> dict[str, Path]:
    """The four downloads, as `white_dwarfs.engine_rows` takes them. `sdss`
    holds (id, S/N, class), None for a blank class, and `desi` (designation,
    class, primary). `neighbours` maps a Gaia DR2 id to its nearest DR3 id."""
    gf = directory / "gentile-fusillo-2021"
    gf.mkdir(parents=True)
    readme(
        gf,
        cds_file(gf, white_dwarfs.MAIN_FILE, MAIN_FIELDS, fits),
        cds_file(
            gf,
            white_dwarfs.SPECTRA_FILE,
            SPECTRA_FIELDS,
            [{"GaiaEDR3": i, "S/N": snr, "specClass": kind} for i, snr, kind in sdss],
        ),
    )
    obrien_file = directory / "table_a1.csv"
    obrien_file.write_text(
        "WDJ_Name,DR3_source_id,SpT,gaia_teff\n"
        + "".join(f"WDJ{i},{i},{kind},5000\n" for i, kind in obrien)
    )
    desi_file = directory / "desi.csv.gz"
    desi_file.write_bytes(
        gzip.compress(
            (
                "WDJname,designation,specType,TEFF,primary\n"
                + "".join(f"WDJ,{d},{kind},9000,{p}\n" for d, kind, p in desi)
            ).encode()
        )
    )
    neighbourhood = directory / "dr2_neighbourhood.csv"
    neighbourhood.write_text(
        "dr2_source_id,dr3_source_id,angular_distance,magnitude_difference\n"
        + "".join(f"{dr2},{dr3},1.0,0.0\n" for dr2, dr3 in (neighbours or {}).items())
    )
    vin = directory / "vincent-2024"
    vin.mkdir()
    readme(
        vin,
        cds_file(
            vin,
            white_dwarfs.VINCENT_FILE,
            VINCENT_FIELDS,
            [{"GaiaDR3": i, "SpType": kind} for i, kind in vincent],
        ),
    )
    return {
        "gentile_fusillo": gf,
        "obrien": obrien_file,
        "desi": desi_file,
        "desi_neighbourhood": neighbourhood,
        "vincent": vin,
    }


def by_star(rows: pa.Table, *names: str) -> dict[int, tuple]:
    """`names` of each row, by the Gaia DR3 id that it claims."""
    ids = [int(c[0]["catalogue_id"]) for c in rows["claims"].to_pylist()]
    values = zip(*(rows[name].to_pylist() for name in names), strict=True)
    return dict(zip(ids, values, strict=True))


class TestAlone:
    """Which spectral classes name a white dwarf alone."""

    def test_classes(self):
        classes = pa.array(
            ["DA", "DAH:", "hotDQ", "PG1159", "MWD", "DA_MS", "WD+MS", "CV", "STAR"]
            + ["EXGAL", "Unreli", None]
        )
        assert alone(classes).tolist() == [True] * 5 + [False] * 7


class TestReadFits:
    """The main catalogue of Gentile Fusillo et al. 2021."""

    def test_dashes_are_no_value(self, tmp_path):
        paths = write_catalogues(tmp_path, [fit(1, 0.9)], [], [], [], [])
        main = paths["gentile_fusillo"] / white_dwarfs.MAIN_FILE
        text = gzip.decompress(main.read_bytes()).decode()
        main.write_bytes(gzip.compress(text.replace(" 11500.00", "      ---").encode()))
        rows = white_dwarfs.read_fits(paths["gentile_fusillo"])
        assert rows["teff_he"].to_pylist() == [None]
        assert rows["teff_h"].to_pylist() == [pytest.approx(12000.0)]


class TestCheckInputs:
    """The ingest fails fast on a missing download."""

    def test_missing(self, tmp_path):
        white_dwarfs.check_inputs([])
        with pytest.raises(FileNotFoundError, match="stellar_remnant_catalogues"):
            white_dwarfs.check_inputs([tmp_path / "absent.csv"])


class TestDesiDr2Ids:
    """The Gaia DR2 ids that the download sends to the Gaia archive."""

    def test_primary_spectra_only(self, tmp_path):
        paths = write_catalogues(
            tmp_path,
            [],
            [],
            [],
            [
                ("Gaia DR2 7", "DA", True),
                ("Gaia DR2 5", "DA", False),
                ("Gaia DR3 9", "DA", True),
                ("Gaia DR2 3", "STAR", True),
            ],
            [],
        )
        assert white_dwarfs.desi_dr2_ids(paths["desi"]) == [3, 7]


class TestEngineRows:
    """The pass rows of each catalogue, and where the class basis goes."""

    @pytest.fixture
    def passes(self, tmp_path) -> dict[str, pa.Table]:
        paths = write_catalogues(
            tmp_path,
            fits=[
                fit(1, 0.95),
                fit(2, 0.90),
                fit(3, 0.30),
                fit(4, 0.99),
                fit(5, 0.95),
                fit(6, 0.98),
                fit(7, 0.99),
                fit(10, 0.50),
                fit(11, 0.20),
            ],
            sdss=[
                # The spectrum with the best S/N among those that classify.
                (1, 50, "Unreli"),
                (1, 10, "DA"),
                (1, 5, "DB"),
                (4, 20, "STAR"),
                (5, 20, "DA_MS"),
                (6, 20, "DA"),
                (8, 20, "DC"),
                # A blank class classifies nothing, whatever its S/N.
                (11, 40, None),
                (11, 10, "DB"),
            ],
            obrien=[(6, "DAH")],
            desi=[
                ("Gaia DR3 3", "DA", True),
                ("Gaia DR3 3", "DC", False),
                ("Gaia DR3 9", "UNCLASS", True),
                # DR2 12 is DR3 13; DR2 14 has no DR3 neighbour.
                ("Gaia DR2 12", "DB", True),
                ("Gaia DR2 14", "DA", True),
            ],
            vincent=[(1, "DB"), (2, "DB:"), (10, "DC")],
            neighbours={12: 13},
        )
        # 7 is not stored.
        stored = stored_gaia(
            {n: False for n in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14)}
        )
        found = white_dwarfs.engine_rows(stored, **paths)
        assert [source for source, _ in found] == [
            OBRIEN,
            GENTILE_FUSILLO,
            DESI,
            VINCENT,
        ]
        return {source.name: rows for source, rows in found}

    def test_gentile_fusillo(self, passes):
        rows = passes[GENTILE_FUSILLO.name]
        assert by_star(rows, "spectral_class", "class_basis", "class") == {
            1: ("DA", "confirmed", "white dwarf"),
            2: (None, "candidate", "white dwarf"),
            # DESI confirms it.
            3: (None, None, None),
            # The 40 pc sample's type comes first.
            6: ("DA", None, None),
            # A star of the extension: a class, no fit.
            8: ("DC", "confirmed", "white dwarf"),
            11: ("DB", "confirmed", "white dwarf"),
        }
        pwd = by_star(rows, "pwd")
        assert pwd[1] == (pytest.approx(0.95),)
        assert pwd[8] == (None,)
        assert set(rows.column_names) >= set(white_dwarfs.FIT_COLUMNS)
        # The rows that confirm a white dwarf mint, with their id as a label.
        assert by_star(rows, "mint", "catalogue_id") == {
            1: (True, "1"),
            2: (False, None),
            3: (False, None),
            6: (False, None),
            8: (True, "8"),
            11: (True, "11"),
        }

    def test_only_white_dwarfs_and_candidates_have_rows(self, passes):
        # 4 and 5: a spectrum that shows no white dwarf alone, whatever the
        # `pwd`. 9: no class. 10: `pwd` too low, and Vincent's class confirms
        # nothing. 12 and 14: Gaia DR2 ids.
        for rows in passes.values():
            assert not {4, 5, 9, 10, 12, 14} & set(by_star(rows, "spectral_class"))

    def test_the_other_catalogues(self, passes):
        names = ("spectral_class", "class_basis", "class")
        assert by_star(passes[OBRIEN.name], *names) == {
            6: ("DAH", "confirmed", "white dwarf")
        }
        # The primary spectrum; a class that classifies nothing and a Gaia
        # DR2 id with no DR3 neighbour are left out.
        assert by_star(passes[DESI.name], *names) == {
            3: ("DA", "confirmed", "white dwarf"),
            13: ("DB", "confirmed", "white dwarf"),
        }
        assert by_star(passes[OBRIEN.name], "mint") == {6: (True,)}
        rows = passes[VINCENT.name]
        assert by_star(rows, "spectral_class") == {1: ("DB",), 2: ("DB:",)}
        assert "class_basis" not in rows.column_names
        assert not any(rows["mint"].to_pylist())

    def test_positions_are_the_gaia_pixels(self, passes):
        rows = passes[GENTILE_FUSILLO.name]
        # Ids under 2^35 are in pixel 0.
        pixel = sky.cells(
            rows["match_ra"].to_numpy(), rows["match_dec"].to_numpy(), GAIA_PIXEL_LEVEL
        )
        assert set(pixel.tolist()) == {0}


def gaia_id(ra: float, dec: float, n: int) -> int:
    """A Gaia id whose pixel holds (ra, dec)."""
    pixel = int(sky.cells(np.array([ra]), np.array([dec]), GAIA_PIXEL_LEVEL)[0])
    return (pixel << GAIA_PIXEL_SHIFT) + n


class TestWhiteDwarfPasses:
    """The White-dwarf fit table through the engine."""

    def test_ingest(self, tmp_path):
        root = tmp_path / "root"
        p = {n: at(120 * n) for n in (1, 2, 3)}
        ids = {n: gaia_id(*p[n], n) for n in p}
        stars = gaia_stars([gaia_star(ids[n], *p[n], 15.0) for n in p])
        paths = write_catalogues(
            tmp_path / "downloads",
            fits=[fit(ids[1], 0.95), fit(ids[2], 0.9), fit(ids[3], 0.1)],
            sdss=[(ids[1], 30, "DA")],
            obrien=[(ids[1], "DAZ")],
            desi=[],
            vincent=[(ids[2], "DC")],
        )
        stored = stored_gaia({ids[n]: False for n in p})
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [dr4_rows(stars, NO_BEST)])
            for source, rows in white_dwarfs.engine_rows(stored, **paths):
                run.add(source, [rows])
            result = run.commit()
        # The white-dwarf rows mint no star of their own.
        assert result.entry["counts"]["minted"] == 3
        meta = {r["id"]: r for r in table_rows(root, METADATA.slug).to_pylist()}
        of = {
            int(x["catalogue_id"]): r
            for r in meta.values()
            for x in r["cross_ids"]
            if (x["catalogue"], x["release"]) == ("gaia", "dr3")
        }
        assert set(of) == set(ids.values())
        fits = {r["id"]: r for r in table_rows(root, WHITE_DWARF_FIT.slug).to_pylist()}
        # 3 is no white dwarf: no row.
        assert set(fits) == {of[ids[n]]["id"] for n in (1, 2)}
        assert all(table_of(id_) == 1 for id_ in fits)
        one, two = (fits[of[ids[n]]["id"]] for n in (1, 2))
        # The 40 pc sample's type comes before the SDSS class.
        assert (one["spectral_class"], one["spectral_class_source"]) == (
            "DAZ",
            OBRIEN.name,
        )
        assert (one["class_basis"], one["class_basis_source"]) == (
            "confirmed",
            OBRIEN.name,
        )
        assert one["fit_source"] == GENTILE_FUSILLO.name
        assert one["teff_h"] == pytest.approx(12000.0)
        assert (two["spectral_class"], two["spectral_class_source"]) == (
            "DC",
            VINCENT.name,
        )
        assert (two["class_basis"], two["class_basis_source"]) == (
            "candidate",
            GENTILE_FUSILLO.name,
        )
        # The confirmed white dwarf and the candidate take the class.
        classes = {n: (of[ids[n]]["class"], of[ids[n]]["class_source"]) for n in p}
        assert classes == {
            1: ("white dwarf", OBRIEN.name),
            2: ("white dwarf", GENTILE_FUSILLO.name),
            3: ("star", GAIA_DR4.name),
        }
        bit = 1 << WHITE_DWARF_FIT_TABLE
        assert [bool(of[ids[n]]["mask"] & bit) for n in p] == [True, True, False]
        # The confirmed white dwarf's family is published, the candidate's
        # estimated.
        registry = Registry(root)
        column, white_dwarf = families.column_bit("white-dwarf")
        found = {}
        for region in sorted(
            {region_of(of[i]["id"] & CELL_MASK) for i in ids.values()}
        ):
            _, masks = interiors._read(registry, region)
            for row in masks.to_pylist():
                found[row["id"]] = (
                    bool(row[column] & white_dwarf),
                    bool(row[f"{column}_estimated"] & white_dwarf),
                )
        assert [found[of[ids[n]]["id"]] for n in p] == [
            (True, False),
            (False, True),
            (False, False),
        ]

    def test_a_confirmed_white_dwarf_whose_dr4_row_never_mints(self, tmp_path):
        """A spectrum gives the star an ID; a candidate's star stays without
        one. Both DR4 rows fail the cut against spurious stars."""
        root = tmp_path / "root"
        p = {n: at(120 * n) for n in (1, 2)}
        ids = {n: gaia_id(*p[n], n) for n in p}
        stars = failing(
            gaia_stars([gaia_star(ids[n], *p[n], 15.0) for n in p]), list(ids.values())
        )
        paths = write_catalogues(
            tmp_path / "downloads",
            fits=[fit(ids[1], 0.95), fit(ids[2], 0.9)],
            sdss=[(ids[1], 30, "DA")],
            obrien=[],
            desi=[],
            vincent=[],
        )
        stored = stored_gaia({ids[n]: True for n in p})
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [dr4_rows(stars, NO_BEST)])
            for source, rows in white_dwarfs.engine_rows(stored, **paths):
                run.add(source, [rows])
            result = run.commit()
        assert result.entry["counts"]["minted"] == 1
        registry = Registry(root)
        found = registry.lookup("gaia", "dr3", [str(ids[n]) for n in p]).tolist()
        assert found[0] != 0 and found[1] == 0
        assert table_of(found[0]) == 1
        (row,) = table_rows(root, WHITE_DWARF_FIT.slug).to_pylist()
        assert (row["id"], row["class_basis"]) == (found[0], "confirmed")
        # The label names the row in the run only.
        assert registry.lookup("gentile-fusillo", "2021", [str(ids[1])]).tolist() == [0]
        # The spectrum makes the star real, so its flagged parallax places it.
        columns = ["id", *placement.COLUMNS]
        point = placement.read_region(
            registry, region_of(found[0] & CELL_MASK), columns
        )
        point = point.filter(pa.array(point["id"].to_numpy() == found[0]))
        assert point["white_dwarf_spectrum_source"].to_pylist() == [
            "gentile-fusillo-2021"
        ]
        where = placement.placement(point)
        assert where.flagged.tolist() == where.by_suspect.tolist() == [True]
