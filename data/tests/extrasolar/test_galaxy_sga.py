"""The g, r and light moments of the Siena Galaxy Atlas 2020 as a galaxy source."""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest
from astropy.io import fits

from space_map_data.export.extrasolar import galaxy_tree
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    PGC,
    Idents,
    spelling,
)
from space_map_data.extrasolar.galaxies.sources import hecate, rows, sga
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    CROSS_ID,
    HECATE,
    NED_LVS,
    REDSHIFT,
    REDSHIFT_TABLE,
    SGA_2020,
)
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
from tests.extrasolar.test_lg_clusters import no_idents

# Rows of SGA-2020.fits as the file gives them, in the columns that the reader
# takes. A column not listed is −1 here.
M51 = {
    "SGA_ID": 1073844,
    "PGC": 47404,
    "RA": 202.4694977818217,
    "DEC": 47.19537588340987,
    "D26": 13.527034759521484,
    "ELLIPSEBIT": 0,
    "G_MAG_SB26": 9.098570823669434,
    "R_MAG_SB26": 8.428415298461914,
    "G_MAG_SB26_ERR": 0.0005387493292801082,
    "R_MAG_SB26_ERR": 0.0003577189054340124,
    "G_MAG_SB22": 9.48005485534668,
    "R_MAG_SB22": 8.764151573181152,
    "G_MAG_SB22_ERR": 0.0007413639104925096,
    "R_MAG_SB22_ERR": 0.000455417059129104,
    # SATUR_G, SATUR_R, ALLMASK_G, ALLMASK_R and others: its nucleus.
    "BA": 0.860693633556366,
    "PA": 28.385700225830078,
    "SMA_MOMENT": 379.55303955078125,
    "MASKBITS": 4604,
    "FRACMASKED_G": 0.04014623165130615,
    "FRACMASKED_R": 0.047206103801727295,
}
# Its profile was not measured; its moments were (HyperLEDA: b/a 0.173, PA
# 135.2).
NGC4565 = {
    "SGA_ID": 52700,
    "PGC": 42038,
    "RA": 189.0849143912835,
    "DEC": 25.98670081208845,
    "D26": 20.936784744262695,
    "ELLIPSEBIT": 0,
    "BA": 0.16870051622390747,
    "PA": 134.72186279296875,
    "SMA_MOMENT": 280.6407470703125,
    "MASKBITS": 4864,
    "FRACMASKED_G": 0.0330289825797081,
    "FRACMASKED_R": 0.03301394358277321,
}
NGC3184 = {
    "SGA_ID": 1253132,
    "PGC": 30087,
    "RA": 154.57113492343842,
    "DEC": 41.42430138139496,
    "D26": 7.8581342697143555,
    "ELLIPSEBIT": 0,
    "G_MAG_SB26": 10.540407180786133,
    "R_MAG_SB26": 9.864188194274902,
    "G_MAG_SB26_ERR": 0.0002738101175054908,
    "R_MAG_SB26_ERR": 0.00020405913528520614,
    "BA": 0.9358534216880798,
    "PA": 23.574325561523438,
    "SMA_MOMENT": 226.19699096679688,
    "MASKBITS": 4096,
    "FRACMASKED_G": 0.05960686877369881,
    "FRACMASKED_R": 0.05949397012591362,
}
# Its profile reaches only the isophote of 22 mag/arcsec².
NGC5055 = {
    "SGA_ID": 126782,
    "PGC": 46153,
    "RA": 198.9551076488511,
    "DEC": 42.03037081113764,
    "D26": 14.788018226623535,
    "ELLIPSEBIT": 0,
    "G_MAG_SB22": 9.578675270080566,
    "R_MAG_SB22": 8.814748764038086,
    "G_MAG_SB22_ERR": 0.001368304481729865,
    "R_MAG_SB22_ERR": 0.0008662601467221975,
    "BA": 0.5746951103210449,
    "PA": 98.08662414550781,
    "SMA_MOMENT": 152.31488037109375,
    "MASKBITS": 4604,
    "FRACMASKED_G": 0.01810498908162117,
    "FRACMASKED_R": 0.021577971056103706,
}
# A bright star on its centre (MASKBITS BRIGHT): g − r 0.33, the Tractor
# model's 0.64; b/a 0.243, HyperLEDA's 0.395.
NGC988 = {
    "SGA_ID": 605869,
    "PGC": 9843,
    "RA": 38.86570638402319,
    "DEC": -9.356177736363586,
    "D26": 10.11655044555664,
    "ELLIPSEBIT": 0,
    "G_MAG_SB26": 11.091299057006836,
    "R_MAG_SB26": 10.757381439208984,
    "G_MAG_SB26_ERR": 0.006553171668201685,
    "R_MAG_SB26_ERR": 0.0011920244432985783,
    "BA": 0.24326789379119873,
    "PA": 125.70919036865234,
    "SMA_MOMENT": 231.63075256347656,
    "MASKBITS": 6914,
    "FRACMASKED_G": 0.0896771103143692,
    "FRACMASKED_R": 0.076137013733387,
}
REAL = (M51, NGC4565, NGC3184, NGC5055, NGC988)
# g − r within the outermost isophote.
GR = {47404: 0.6702, 30087: 0.6762, 46153: 0.7639}
# b/a and position angle of the light moments.
MOMENTS = {
    42038: (0.1687, 134.72),
    46153: (0.5747, 98.09),
    47404: (0.8607, 28.39),
    30087: (0.9359, 23.57),
}
ELLIPSE = {
    "SGA_ID": "K",
    "PGC": "K",
    "RA": "D",
    "DEC": "D",
    "D26": "E",
    "ELLIPSEBIT": "J",
    "BA": "E",
    "PA": "E",
    "SMA_MOMENT": "E",
    **{
        f"{band}_MAG_SB{level}{end}": "E"
        for level in sga.LEVELS
        for band in "GR"
        for end in ("", "_ERR")
    },
}
TRACTOR = {"MASKBITS": "I", "FRACMASKED_G": "E", "FRACMASKED_R": "E"}


def made(sga_id: int, pgc: int, ra: float, dec: float, d26: float) -> dict:
    """A row with g 15 and r 14.5 within SB26."""
    return {
        "SGA_ID": sga_id,
        "PGC": pgc,
        "RA": ra,
        "DEC": dec,
        "D26": d26,
        "ELLIPSEBIT": 0,
        "G_MAG_SB26": 15.0,
        "R_MAG_SB26": 14.5,
        "G_MAG_SB26_ERR": 0.01,
        "R_MAG_SB26_ERR": 0.01,
        "MASKBITS": 0,
        "FRACMASKED_G": 0.0,
        "FRACMASKED_R": 0.0,
    }


def write_sga(path: Path, found: tuple[dict, ...] = REAL) -> Path:
    def hdu(name: str, columns: dict[str, str]) -> fits.BinTableHDU:
        return fits.BinTableHDU.from_columns(
            [
                fits.Column(
                    name=column,
                    format=form,
                    array=np.array([row.get(column, -1) for row in found]),
                )
                for column, form in columns.items()
            ],
            name=name,
        )

    fits.HDUList(
        [fits.PrimaryHDU(), hdu("ELLIPSE", ELLIPSE), hdu("TRACTOR", TRACTOR)]
    ).writeto(path)
    return path


def places_of(found: tuple[dict, ...]) -> Places:
    """HECATE puts each PGC number where the row is."""
    positions = Positions(
        "HECATE",
        np.array([row["PGC"] for row in found]),
        np.array([row["RA"] for row in found]),
        np.array([row["DEC"] for row in found]),
    )
    return Places((lambda: positions,))


class TestRows:
    """A row claims the PGC number of its galaxy and never mints."""

    def test_claims_and_values(self, tmp_path, caplog):
        found = (
            *REAL,
            {**made(1, -1, 10.0, 10.0, 1.0)},
            {**made(2, 77, 20.0, 10.0, 1.0)},
        )
        reader = sga.Sga(
            write_sga(tmp_path / "sga.fits", found), places=places_of(found[:-1])
        )
        with caplog.at_level(logging.INFO):
            (table,) = reader.batches(no_idents())
        assert (
            "of 7 rows, 3 give g and r and 4 light moments; the others add nothing:"
            " 0 failed ellipse fit, 1 bright star on the centre, 0 masked over 30%,"
            " 0 saturated centre under 4′, 0 no g or r, 1 no PGC number, 1 a PGC"
            " number that no catalogue nor SIMBAD gives, 0 misplaced"
        ) in caplog.text
        # Largest first. M 51 stays: its saturated centre is the nucleus.
        # NGC 4565 gives its moments only.
        assert table["catalogue_id"].to_pylist() == [
            "52700",
            "126782",
            "1073844",
            "1253132",
        ]
        assert not any(table["mint"].to_pylist())
        assert table["claims"][2].as_py() == [
            {"catalogue": "pgc", "release": "leda", "catalogue_id": "47404"}
        ]
        assert table["g_mag"][0].as_py() is None
        gr = np.array(table["g_mag"][1:]) - np.array(table["r_mag"][1:])
        assert gr == pytest.approx([GR[46153], GR[47404], GR[30087]], abs=1e-3)
        moments = list(MOMENTS.values())
        assert table["moment_axis_ratio"].to_pylist() == pytest.approx(
            [m[0] for m in moments], abs=1e-4
        )
        assert table["moment_position_angle"].to_pylist() == pytest.approx(
            [m[1] for m in moments], abs=0.01
        )

    def test_a_small_galaxy_with_a_saturated_centre_adds_nothing(self, tmp_path):
        found = (
            {**made(1, 11, 10.0, 10.0, 3.9), "MASKBITS": 1 << 3},
            {**made(2, 12, 20.0, 10.0, 2.0), "FRACMASKED_R": 0.31},
            {**made(3, 13, 30.0, 10.0, 2.0), "ELLIPSEBIT": 1 << 5},
            made(4, 14, 40.0, 10.0, 2.0),
        )
        reader = sga.Sga(
            write_sga(tmp_path / "sga.fits", found), places=places_of(found)
        )
        (table,) = reader.batches(no_idents())
        assert table["catalogue_id"].to_pylist() == ["4"]

    def test_moments_only_where_the_atlas_measured_them(self, tmp_path):
        moments = {"BA": 0.5, "PA": 30.0, "SMA_MOMENT": 20.0}
        found = (
            # HyperLEDA's b/a and PA, copied where the atlas has no moments.
            {**made(1, 11, 10.0, 10.0, 2.0), "BA": 0.5, "PA": 30.0},
            {**made(2, 12, 20.0, 10.0, 2.0), **moments, "MASKBITS": 1 << 1},
            {**made(3, 13, 30.0, 10.0, 2.0), **moments, "FRACMASKED_G": 0.31},
            # A small galaxy's saturated centre spoils its g − r, not its moments.
            {**made(4, 14, 40.0, 10.0, 3.9), **moments, "MASKBITS": 1 << 3},
        )
        reader = sga.Sga(
            write_sga(tmp_path / "sga.fits", found), places=places_of(found)
        )
        (table,) = reader.batches(no_idents())
        assert table["catalogue_id"].to_pylist() == ["4", "1"]
        assert table["moment_axis_ratio"].to_pylist() == [0.5, None]
        assert table["moment_position_angle"].to_pylist() == [30.0, None]
        assert table["g_mag"].to_pylist() == [None, 15.0]

    def test_a_row_far_from_its_pgc_number_adds_nothing(self, tmp_path):
        # HECATE and SIMBAD put PGC 47404 1° from the row.
        positions = Positions(
            "HECATE", np.array([47404]), np.array([203.9]), np.array([47.2])
        )
        basic = pa.table(
            {
                "oid": pa.array([11], pa.int64()),
                "main_id": ["M  51"],
                "otype": ["G"],
                "ra": [203.9],
                "dec": [47.2],
            }
        )
        idents = Idents.of(
            spelling(pa.array(["M 51"])),
            np.array([11]),
            np.array([11]),
            np.array([47404]),
            basic,
            np.zeros(0, np.int64),
        )
        reader = sga.Sga(
            write_sga(tmp_path / "sga.fits"), places=Places((lambda: positions,))
        )
        (table,) = reader.batches(idents)
        assert table.num_rows == 0


def run_ingest(root, backup, catalogues) -> dict:
    with IngestRun.start(root, backup) as run:
        run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
        tree = galaxy_ingest.add_passes(
            run,
            True,
            galaxy_ingest.prepare(
                catalogues, [], lambda families, names: no_idents(), galaxies={}
            ),
        )
        tree.flow = lambda: NO_FLOW
        result = run.commit()
    return result.entry


class TestIngest:
    """SGA-2020 gives the colour before HECATE's SDSS photometry, and its
    light moments."""

    def test_the_colours_of_m51_ngc4565_and_ngc3184(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(47404, 202.469625, 47.195167, 600.0),
                # HECATE's SDSS g and r are of a part of NGC 4565, and SGA-2020
                # did not measure its profile: they stay.
                hecate_line(42038, 189.086583, 25.987667, 1230.0, g=13.5, r=12.205),
                hecate_line(30087, 154.570942, 41.424296, 592.0),
                # NGC 7331 is not in the atlas: HECATE's g and r stay.
                hecate_line(69327, 339.266708, 34.415528, 816.0, g=10.0, r=9.4),
                # A bright star on NGC 988 flags the atlas row: HECATE's stay.
                hecate_line(9843, 38.865708, -9.356167, 1504.0, g=11.4, r=10.8),
            ],
        )
        places = Places((lambda: hecate.positions(hecate_dir),))
        catalogues = (
            Hecate(hecate_dir, places=places),
            sga.Sga(write_sga(tmp_path / "sga.fits"), places=places),
        )
        run_ingest(root, backup, catalogues)
        table = table_rows(root, REDSHIFT.slug)
        redshift = {r["id"]: r for r in table.to_pylist()}
        source = catalogues[0].source
        for pgc in (47404, 30087):
            row = redshift[id_of(root, source, pgc)]
            assert row["colour_source"] == SGA_2020, pgc
            assert row["g_mag"] - row["r_mag"] == pytest.approx(GR[pgc], abs=1e-3)
        for pgc, gr in ((42038, 1.295), (69327, 0.6), (9843, 0.6)):
            row = redshift[id_of(root, source, pgc)]
            assert row["colour_source"] == HECATE, pgc
            assert row["g_mag"] - row["r_mag"] == pytest.approx(gr, abs=1e-3)
        for pgc in (47404, 42038, 30087):
            row = redshift[id_of(root, source, pgc)]
            assert row["moments_source"] == SGA_2020, pgc
            assert (
                row["moment_axis_ratio"],
                row["moment_position_angle"],
            ) == pytest.approx(MOMENTS[pgc], abs=0.01)
        for pgc in (69327, 9843):
            assert redshift[id_of(root, source, pgc)]["moments_source"] is None
        rows_out, _ = galaxy_tree.galaxy_rows(
            table.select(galaxy_tree.REDSHIFT_COLUMNS)
        )
        colour = dict(zip(rows_out["id"].tolist(), rows_out["colour"].tolist()))
        for pgc in (47404, 30087):
            assert colour[id_of(root, source, pgc)] == pytest.approx(GR[pgc], abs=0.02)

    def test_the_largest_row_of_one_galaxy_adds_its_colour(
        self, root, backup, tmp_path
    ):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(hecate_dir / "hecate.dat.gz", [hecate_line(101, 150.0, 20.0, 900.0)])
        # A second catalogue gives the galaxy of PGC 101 the number 102 too.
        aliases = Source(
            name=NED_LVS,
            catalogue="ned-lvs",
            release="name",
            home=REDSHIFT_TABLE,
        )
        claims = pa.array(
            [
                [
                    {"catalogue": PGC[0], "release": PGC[1], "catalogue_id": n}
                    for n in ("101", "102")
                ]
            ],
            pa.list_(CROSS_ID),
        )

        class Aliases:
            source = aliases
            families = GALAXY_FAMILIES

            def names(self) -> pa.Array:
                return pa.array([], pa.string())

            def batches(self, idents: Idents) -> list[pa.Table]:
                return [
                    rows.staged(
                        aliases,
                        {
                            "catalogue_id": ["A"],
                            "mint": [False],
                            "match_ra": [150.0],
                            "match_dec": [20.0],
                            "claims": claims,
                        },
                        None,
                        None,
                    )
                ]

            def parents(self) -> list:
                return []

        # The smaller row comes first in the file.
        found = (
            {**made(1, 102, 150.0, 20.0, 0.5), "G_MAG_SB26": 16.0},
            made(2, 101, 150.0, 20.0, 1.5),
        )
        places = Places((lambda: hecate.positions(hecate_dir),))
        catalogues = (
            Hecate(hecate_dir, places=places),
            Aliases(),
            sga.Sga(write_sga(tmp_path / "sga.fits", found), places=places_of(found)),
        )
        entry = run_ingest(root, backup, catalogues)
        (atlas,) = [s for s in entry["sources"] if s["catalogue"] == "sga-2020"]
        assert atlas["outranked"] == 1
        row = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}[
            id_of(root, catalogues[0].source, 101)
        ]
        assert row["g_mag"] - row["r_mag"] == pytest.approx(0.5)
