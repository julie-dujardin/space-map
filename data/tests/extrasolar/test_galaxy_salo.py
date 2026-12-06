"""The bulges and outer discs of Salo et al. 2015 as a galaxy source."""

import logging
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import salo
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.galaxies.structure import EXPONENTIAL_HALF_LIGHT
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import REDSHIFT, SALO_2015
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz

COMPONENTS = ["Name", "Mod", "Q", "C", "Fn", "f1", "Re", "n", "f2", "hr2", "f3", "hr3"]
# The fractions of the bar and the nucleus functions, blank here.
BLANK = ["f4", "f5"]
GALAXY_COLUMNS = ["Name", "_RA", "_DE", "Rmax", "PA", "Ell", "Flag"]
# Each galaxy's model name and components as in table 7.
MODELS = {
    # M 51: a Sérsic bulge and an exponential disc.
    "NGC5194": (
        "_bd",
        [
            ("5", "B", "sersic", "0.128", "21.62", "0.995", "", "", "", ""),
            ("5", "D", "expdisk", "", "", "", "", "", "0.872", "84.20"),
        ],
    ),
    # No bulge: a disc and a bar.
    "NGC0300": (
        "_dbar",
        [
            ("5", "D", "expdisk", "", "", "", "", "", "0.95", "120.0"),
            ("5", "BAR", "ferrer2", "", "", "", "", "", "", ""),
        ],
    ),
    # An exponential bulge and an edge-on disc.
    "IC0051": (
        "_bz",
        [
            ("4", "B", "expdisk", "", "", "", "", "", "0.2", "3.0"),
            ("4", "Z", "edgedisk", "", "", "", "0.8", "30.0", "", ""),
        ],
    ),
    # All bulge.
    "NGC4486": ("_b", [("5", "B", "sersic", "1.000", "80.0", "5.5", "", "", "", "")]),
    # SIMBAD knows no such galaxy.
    "PGC999999": (
        "_d",
        [("3", "D", "expdisk", "", "", "", "", "", "1.0", "10.0")],
    ),
}
# Real models of table 7 whose `C` labels mislead.
LABELLED = {
    # Two discs; C calls the inner Sérsic disc B.
    "NGC7690": (
        "_dd",
        [
            ("5", "B", "sersic", "0.506", "7.18", "1.371", "", "", "", ""),
            ("5", "D", "expdisk", "", "", "", "", "", "0.495", "14.72"),
        ],
    ),
    # A disc and a bar; C calls the disc B and the bar D.
    "NGC4904": (
        "_dbar",
        [
            ("5", "B", "expdisk", "", "", "", "", "", "0.852", "21.19"),
            ("5", "D", "ferrer2", "", "", "", "", "", "", ""),
        ],
    ),
    # An edge-on disc labelled D, not Z.
    "NGC7814": (
        "_bz",
        [
            ("4", "B", "sersic", "0.898", "51.30", "4.909", "", "", "", ""),
            ("4", "D", "edgedisk", "", "", "", "0.102", "47.41", "", ""),
        ],
    ),
}
# Salo's position (VizieR's, from SIMBAD), outer isophote radius, and its
# position angle, ellipticity and inclination flag (table 1).
PLACES = {
    "NGC5194": (202.46957, 47.19526, 195.0, 39.1, 0.160, "ok"),
    "NGC0300": (13.7229, -37.6844, 600.0, 114.3, 0.312, "u "),
    "IC0051": (11.5, -13.4, 40.0, 20.0, 0.700, "z "),
    "NGC4486": (187.7059, 12.3911, 300.0, 150.0, 0.100, "ok"),
    "PGC999999": (40.0, 10.0, 20.0, 10.0, 0.5, "ok"),
    "NGC5744": (220.98272, -18.48390, 37.0, 80.0, 0.400, "ok"),
}
# SIMBAD objects: oid, main id, ra, dec, names, PGC numbers.
OBJECTS = [
    (11, "M  51", 202.46957, 47.19526, ["M 51", "NGC 5194"], [47404]),
    (12, "NGC   300", 13.7229, -37.6844, ["NGC 300"], [3238]),
    (13, "IC   51", 11.5, -13.4, ["IC 51"], [2793]),
    (14, "M  87", 187.7059, 12.3911, ["M 87", "NGC 4486"], [41361]),
    (15, "NGC  5744", 220.98272, -18.48390, ["NGC 5744"], [52761]),
]


def idents() -> Idents:
    names = [name for *_, given, _ in OBJECTS for name in given]
    oids = [oid for oid, *_, given, _ in OBJECTS for _ in given]
    pgc = [(oid, number) for oid, *_, numbers in OBJECTS for number in numbers]
    basic = pa.table(
        {
            "oid": pa.array([o[0] for o in OBJECTS], pa.int64()),
            "main_id": [o[1] for o in OBJECTS],
            "otype": ["G"] * len(OBJECTS),
            "ra": [o[2] for o in OBJECTS],
            "dec": [o[3] for o in OBJECTS],
        }
    )
    return Idents.of(
        spelling(pa.array(names)),
        np.array(oids),
        np.array([p[0] for p in pgc]),
        np.array([p[1] for p in pgc]),
        basic,
        np.zeros(0, np.int64),
    )


def vizier(path: Path, columns: list[str], rows: list[list[str]]) -> None:
    """A VizieR ASU TSV: comments, the header, units, dashes, the rows."""
    lines = [
        "#",
        "#   VizieR Astronomical Server",
        "",
        "\t".join(["recno", *columns]),
        "\t".join([" "] * (len(columns) + 1)),
        "\t".join(["-" * 4] * (len(columns) + 1)),
        *("\t".join([f"{at:8d}", *row]) for at, row in enumerate(rows, 1)),
    ]
    path.write_text("\n".join(lines) + "\n")


def write_salo(directory: Path, models: dict = MODELS) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    vizier(
        directory / "table7.tsv",
        [*COMPONENTS, *BLANK],
        [
            [f"{name:10s}", f"{model:8s}", *parts, *[""] * len(BLANK)]
            for name, (model, given) in models.items()
            for parts in given
        ],
    )
    vizier(
        directory / "galaxies.tsv",
        GALAXY_COLUMNS,
        [
            [
                f"{name:10s}",
                f"{ra:9.5f}",
                f"{dec:+9.5f}",
                f"{outer:4.0f}",
                f"{angle:5.1f}",
                f"{ellipticity:6.3f}",
                flag,
            ]
            for name, (ra, dec, outer, angle, ellipticity, flag) in PLACES.items()
        ],
    )
    return directory


class TestFits:
    """A galaxy's bulge from its model."""

    def test_the_bulge_of_each_model(self, tmp_path):
        found = salo.fits(write_salo(tmp_path) / "table7.tsv")
        m51 = found["NGC5194"]
        assert (m51.quality, m51.share, m51.index) == (5, 0.128, 0.995)
        assert m51.ratio == pytest.approx(21.62 / 84.20)
        bare = found["NGC0300"]
        assert bare.share == 0
        assert math.isnan(bare.index) and math.isnan(bare.ratio)
        # An exponential bulge is n = 1; the edge-on disc gives h.
        exponential = found["IC0051"]
        assert (exponential.quality, exponential.share, exponential.index) == (
            4,
            0.2,
            1.0,
        )
        assert exponential.ratio == pytest.approx(EXPONENTIAL_HALF_LIGHT * 3.0 / 30.0)
        alone = found["NGC4486"]
        assert (alone.share, alone.index) == (1.0, 5.5)
        assert math.isnan(alone.ratio)

    def test_two_bulges_fail(self, tmp_path):
        bulge = ("5", "B", "sersic", "0.1", "2.0", "1.0", "", "", "", "")
        write_salo(tmp_path, {"NGC0001": ("_bd", [bulge, bulge])})
        with pytest.raises(ValueError, match="2 bulges"):
            salo.fits(tmp_path / "table7.tsv")

    def test_the_model_name_decides_the_bulge(self, tmp_path, caplog):
        with caplog.at_level(logging.WARNING):
            found = salo.fits(write_salo(tmp_path, LABELLED) / "table7.tsv")
        # `_dd` and `_dbar` hold no bulge, whatever C labels B.
        assert found["NGC7690"].share == 0
        assert math.isnan(found["NGC7690"].index)
        assert found["NGC4904"].share == 0
        assert "NGC7690 _dd" in caplog.text and "NGC4904 _dbar" in caplog.text
        assert "NGC7814" not in caplog.text

    def test_an_edge_on_disc_of_any_label_gives_h(self, tmp_path):
        found = salo.fits(write_salo(tmp_path, LABELLED) / "table7.tsv")
        edge_on = found["NGC7814"]
        assert (edge_on.quality, edge_on.share, edge_on.index) == (4, 0.898, 4.909)
        assert edge_on.ratio == pytest.approx(51.30 / 47.41)


class TestRows:
    """A row claims the galaxy of its name and never mints."""

    def test_claims_and_values(self, tmp_path, caplog):
        reader = salo.Salo(write_salo(tmp_path))
        assert "NGC5194" in reader.names().to_pylist()
        with caplog.at_level(logging.WARNING):
            (table,) = reader.batches(idents())
        assert "PGC999999" in caplog.text
        # NGC 5744 has an outer disc and no model.
        assert table["catalogue_id"].to_pylist() == [
            "NGC5194",
            "NGC0300",
            "IC0051",
            "NGC4486",
            "NGC5744",
        ]
        assert not any(table["mint"].to_pylist())
        assert table["claims"][0].as_py() == [
            {"catalogue": "pgc", "release": "leda", "catalogue_id": "47404"},
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "11"},
        ]
        assert table["bulge_share"].to_pylist()[:2] == pytest.approx([0.128, 0.0])
        assert table["bulge_fit_quality"].to_pylist() == [5, 5, 4, 5, None]
        assert table["bulge_radius_ratio"][1].as_py() is None
        assert table["bulge_share"][4].as_py() is None
        assert table["disc_position_angle"].to_pylist() == pytest.approx(
            [39.1, 114.3, 20.0, 150.0, 80.0]
        )
        # The axis ratio only where the inclination is flagged reliable.
        ratios = table["disc_axis_ratio"].to_pylist()
        assert ratios[0] == pytest.approx(0.84)
        assert ratios[1:3] == [None, None]

    def test_a_galaxy_that_a_catalogue_puts_elsewhere_adds_nothing(
        self, tmp_path, caplog
    ):
        # HECATE puts PGC 52761, SIMBAD's NGC 5744, 2,318″ from the row: past
        # its outer isophote of 37″. M 51 is 0.5″ off; NGC 300 has no place.
        models = {name: MODELS[name] for name in ("NGC5194", "NGC0300")}
        models["NGC5744"] = (
            "_d",
            [("5", "D", "expdisk", "", "", "", "", "", "1.0", "10.88")],
        )
        hecate = Positions(
            "HECATE",
            np.array([47404, 52761]),
            np.array([202.46970, 221.661063]),
            np.array([47.19526, -18.513269]),
        )
        reader = salo.Salo(
            write_salo(tmp_path, models), places=Places((lambda: hecate,))
        )
        with caplog.at_level(logging.WARNING):
            (table,) = reader.batches(idents())
        assert table["catalogue_id"].to_pylist() == [
            "NGC5194",
            "NGC0300",
            "IC0051",
            "NGC4486",
        ]
        assert "NGC5744 2318″ (outer 37″)" in caplog.text


class TestIngest:
    """A row adds its bulge to the galaxy that a catalogue placed."""

    def test_the_bulge_of_m51(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(47404, 202.46957, 47.19526, 600.0, ned="NGC5194"),
                hecate_line(3238, 13.7229, -37.6844, 150.0, ned="NGC0300"),
            ],
        )
        catalogues = (Hecate(hecate_dir), salo.Salo(write_salo(tmp_path / "salo")))
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: idents(), galaxies={}
                ),
            )
            tree.flow = lambda: NO_FLOW
            run.commit()
        redshift = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}
        m51 = redshift[id_of(root, catalogues[0].source, 47404)]
        assert m51["bulge_source"] == SALO_2015
        assert m51["bulge_share"] == pytest.approx(0.128)
        assert m51["bulge_sersic_index"] == pytest.approx(0.995)
        assert m51["bulge_radius_ratio"] == pytest.approx(21.62 / 84.20)
        assert m51["bulge_fit_quality"] == 5
        assert m51["disc_source"] == SALO_2015
        assert m51["disc_axis_ratio"] == pytest.approx(0.84)
        assert m51["disc_position_angle"] == pytest.approx(39.1)
        assert m51["z"] == pytest.approx(600.0 / C)
        bare = redshift[id_of(root, catalogues[0].source, 3238)]
        assert (bare["bulge_source"], bare["bulge_share"]) == (SALO_2015, 0.0)
        # The galaxies that HECATE does not list make nothing.
        bulges = [r for r in redshift.values() if r["bulge_source"] is not None]
        assert len(bulges) == 2
