"""The HI tilted rings of THINGS and LITTLE THINGS as galaxy sources."""

import io
import logging
import tarfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import kinematics
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import DE_BLOK_2008, OH_2015, REDSHIFT
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
from tests.extrasolar.test_galaxy_salo import vizier

# Rows as in the paper's LaTeX: M 81, a negative declination, and a galaxy
# that SIMBAD does not know.
DE_BLOK_ROWS = r"""\begin{deluxetable*}{llrrrrrr}
\tablecaption{Tilted-ring model parameters of the THINGS galaxies}
\startdata
NGC 3031 & 09 55 33.1 & +69 03 54.7   & 3.6 &6.0 & --39.8 & 59.0  & 330.2  \\
NGC 3521 & 11 05 48.6 & --00 02 09.2  & 10.7 & 6.0 & 803.5 & 72.7 & 339.8 \\
NGC 9999 & 01 00 00.0 & +10 00 00.0  & 1.0 & 6.0 & 1.0 & 50.0 & 10.0 \\
\enddata
\end{deluxetable*}
"""
# SIMBAD objects: oid, main id, ra, dec, names, PGC numbers.
OBJECTS = [
    (21, "M  81", 148.88821, 69.06529, ["M 81", "NGC 3031"], [28630]),
    (22, "NGC  3521", 166.45242, -0.03589, ["NGC 3521"], [33550]),
    (23, "DDO  43", 112.07375, 40.76897, ["DDO 43"], [21073]),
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


def write_de_blok(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "arxiv-0810.2100.tar.gz"
    body = ("Text before.\n" + DE_BLOK_ROWS).encode("latin-1")
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("deblok_astroph.tex")
        info.size = len(body)
        archive.addfile(info, io.BytesIO(body))
    return path


def write_little_things(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "galaxies.tsv"
    vizier(
        path,
        ["Name", "RAJ2000", "DEJ2000", "Dist", "PA", "e_PA", "i"],
        [["DDO_43  ", "07 28 17.7", "+40 46 08.3", " 7.8", "294.1", " 0.1", "40.6"]],
    )
    return path


class TestTables:
    """The rows of each table."""

    def test_de_blok(self, tmp_path):
        discs = kinematics.de_blok_discs(write_de_blok(tmp_path))
        assert [d.name for d in discs] == ["NGC 3031", "NGC 3521", "NGC 9999"]
        m81 = discs[0]
        assert (m81.inclination, m81.position_angle) == (59.0, 330.2)
        assert m81.ra == pytest.approx(148.88792, abs=1e-5)
        assert m81.dec == pytest.approx(69.06519, abs=1e-5)
        assert discs[1].dec == pytest.approx(-0.03589, abs=1e-5)

    def test_little_things(self, tmp_path):
        (ddo43,) = kinematics.little_things_discs(write_little_things(tmp_path))
        assert ddo43.name == "DDO 43"
        assert (ddo43.inclination, ddo43.position_angle) == (40.6, 294.1)
        assert ddo43.dec == pytest.approx(40.76897, abs=1e-5)


class TestRows:
    """A row claims the galaxy of its name and never mints."""

    def test_claims_and_values(self, tmp_path, caplog):
        reader = kinematics.NamedValues(
            kinematics.named_source(DE_BLOK_2008),
            write_de_blok(tmp_path),
            kinematics.de_blok_discs,
        )
        with caplog.at_level(logging.WARNING):
            (table,) = reader.batches(idents())
        assert "NGC 9999" in caplog.text
        assert table["catalogue_id"].to_pylist() == ["NGC 3031", "NGC 3521"]
        assert not any(table["mint"].to_pylist())
        assert table["claims"][0].as_py() == [
            {"catalogue": "pgc", "release": "leda", "catalogue_id": "28630"},
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "21"},
        ]
        assert table["kinematic_inclination"].to_pylist() == pytest.approx([59.0, 72.7])
        assert table["kinematic_position_angle"].to_pylist() == pytest.approx(
            [330.2, 339.8]
        )

    def test_a_galaxy_that_a_catalogue_puts_elsewhere_adds_nothing(
        self, tmp_path, caplog
    ):
        # HECATE puts NGC 3521's PGC 33550 0.5° from its rings, M 81's 1″ off.
        hecate = Positions(
            "HECATE",
            np.array([28630, 33550]),
            np.array([148.88821, 166.95242]),
            np.array([69.06529, -0.03589]),
        )
        reader = kinematics.NamedValues(
            kinematics.named_source(DE_BLOK_2008),
            write_de_blok(tmp_path),
            kinematics.de_blok_discs,
            places=Places((lambda: hecate,)),
        )
        with caplog.at_level(logging.WARNING):
            (table,) = reader.batches(idents())
        assert table["catalogue_id"].to_pylist() == ["NGC 3031"]
        assert "NGC 3521 1800″" in caplog.text


class TestIngest:
    """A row adds its rings to the galaxy that a catalogue placed."""

    def test_the_rings_of_m81_and_ddo43(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [
                hecate_line(28630, 148.88821, 69.06529, -34.0, ned="NGC3031"),
                hecate_line(21073, 112.07375, 40.76897, 355.0, ned="DDO043"),
            ],
        )
        catalogues = (
            Hecate(hecate_dir),
            kinematics.NamedValues(
                kinematics.named_source(DE_BLOK_2008),
                write_de_blok(tmp_path / "de-blok"),
                kinematics.de_blok_discs,
            ),
            kinematics.NamedValues(
                kinematics.named_source(OH_2015),
                write_little_things(tmp_path / "oh"),
                kinematics.little_things_discs,
            ),
        )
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
        m81 = redshift[id_of(root, catalogues[0].source, 28630)]
        assert m81["kinematics_source"] == DE_BLOK_2008
        assert m81["kinematic_inclination"] == pytest.approx(59.0)
        assert m81["kinematic_position_angle"] == pytest.approx(330.2)
        ddo43 = redshift[id_of(root, catalogues[0].source, 21073)]
        assert ddo43["kinematics_source"] == OH_2015
        assert ddo43["kinematic_inclination"] == pytest.approx(40.6)
        # NGC 3521 has no catalogue row, so it makes nothing.
        rings = [r for r in redshift.values() if r["kinematics_source"] is not None]
        assert len(rings) == 2
