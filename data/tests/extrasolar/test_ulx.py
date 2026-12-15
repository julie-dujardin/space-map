"""The ULX candidates of Walton et al. 2022: the master table, their hosts,
and one object with a binary of the papers or a SIMBAD object."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars.class_basis import CANDIDATE
from space_map_data.extrasolar import families
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents
from space_map_data.extrasolar.galaxies.sources import ulx
from space_map_data.extrasolar.galaxies.sources.centres import Centres
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.galaxies.sources.ulx import Candidate, Ulxs
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import METADATA, REDSHIFT, ULX
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz

# The master table's fields that the reader reads: label, format, width.
FIELDS = (
    ("PGC", "I7", 7),
    ("Name", "A12", 12),
    ("RAdeg", "F10.6", 10),
    ("DEdeg", "F10.6", 10),
    ("Dist", "F9.5", 9),
    ("r_Dist", "A11", 11),
    ("2SXPSNAME", "A22", 22),
    ("ePosS", "F6.3", 6),
    ("Lpeak2SXPS", "E10.3", 10),
    ("Fpeak2SXPS", "E10.3", 10),
    ("4XMMName", "A22", 22),
    ("ePosX", "F6.3", 6),
    ("Lpeak4XMM", "E10.3", 10),
    ("Fpeak4XMM", "E10.3", 10),
    ("CSC2Name", "A22", 22),
    ("ePosC", "F6.3", 6),
    ("LpeakCSC2", "E10.3", 10),
    ("FpeakCSC2", "E10.3", 10),
    ("NMissWULXObs", "I1", 1),
    ("RABdeg", "F11.7", 11),
    ("DEBdeg", "F11.7", 11),
    ("FRDetMJD", "F11.4", 11),
    ("S-XResCode", "I1", 1),
    ("S-CResCode", "I1", 1),
    ("X-CResCode", "I1", 1),
    *((f"FLAG{flag}", "I1", 1) for flag in ulx.ARCHIVAL),
)


def master(tmp_path, rows: list[dict]) -> None:
    """A ReadMe and a master table of `rows`, by label, blank where absent."""
    lines = [
        "Byte-by-byte Description of file: master.dat",
        "-" * 80,
        " Bytes Format Units Label Explanations",
        "-" * 80,
    ]
    start = 1
    for label, kind, width in FIELDS:
        lines.append(f"{start:4d}-{start + width - 1:4d}  {kind:6} ---  {label}  x")
        start += width + 1
    lines.append("-" * 80)
    (tmp_path / "ReadMe").write_text("\n".join(lines) + "\n", encoding="latin-1")
    data = []
    for row in rows:
        cells = []
        for label, kind, width in FIELDS:
            value = row.get(label)
            if value is None:
                cells.append(" " * width)
            elif kind.startswith("A"):
                cells.append(f"{value:<{width}}")
            elif kind.startswith("E"):
                cells.append(f"{value:>{width}.3e}")
            elif kind.startswith("F"):
                decimals = int(kind.split(".")[1])
                cells.append(f"{value:>{width}.{decimals}f}")
            else:
                cells.append(f"{value:>{width}d}")
        data.append(" ".join(cells))
    write_gz(tmp_path / "master.dat.gz", data)


def master_row(pgc=50063, **given) -> dict:
    return {
        "PGC": pgc,
        "Name": "NGC5457",
        "RAdeg": 210.802,
        "DEdeg": 54.349,
        "Dist": 6.95024,
        "r_Dist": "CosmicFlows",
        "NMissWULXObs": 1,
        "FRDetMJD": 51000.5,
        **{f"FLAG{flag}": 0 for flag in ulx.ARCHIVAL},
        **given,
    }


class TestMaster:
    """A row's id and position are those of its best catalogue: Chandra,
    else XMM-Newton, else Swift, with the paper's match radius. Its position
    error is 1σ on each axis, and its fluxes are in W m⁻²."""

    def test_rows(self, tmp_path):
        master(
            tmp_path,
            [
                master_row(
                    **{
                        "CSC2Name": "2CXO J140332.3+542102",
                        "ePosC": 0.5,
                        "LpeakCSC2": 3.2e39,
                        "FpeakCSC2": 5.5e-13,
                        "2SXPSNAME": "2SXPS J140332.6+542103",
                        "ePosS": 3.5,
                        "Lpeak2SXPS": 2.1e39,
                        "RABdeg": 210.8849655,
                        "DEBdeg": 54.3507897,
                        "NMissWULXObs": 2,
                        "S-CResCode": 0,
                        "FLAGS04": 1,
                        "FLAGK20": 1,
                    }
                ),
                master_row(
                    **{
                        "2SXPSNAME": "2SXPS J140400.0+542000",
                        "ePosS": 4.1,
                        "Lpeak2SXPS": 1.5e39,
                        "RABdeg": 211.0,
                        "DEBdeg": 54.33,
                    }
                ),
                master_row(
                    **{
                        "4XMMName": "4XMM J140410.0+542100",
                        "ePosX": 1.0,
                        "2SXPSNAME": "2SXPS J140410.1+542101",
                        "ePosS": 3.0,
                        "RABdeg": 211.04,
                        "DEBdeg": 54.35,
                    }
                ),
            ],
        )
        chandra, swift, xmm = ulx.read_master(tmp_path)
        assert (chandra.id, chandra.pgc, chandra.radius) == (
            "2CXO J140332.3+542102",
            50063,
            3.0,
        )
        assert (chandra.ra, chandra.dec) == (210.8849655, 54.3507897)
        values = chandra.values
        assert values["class_basis"] == CANDIDATE
        assert values["position_catalogue"] == ulx.CSC2
        assert values["position_error"] == 0.5
        assert values["swift_name"] == "2SXPS J140332.6+542103"
        assert values["xmm_name"] is None
        assert values["peak_luminosity_csc2"] == pytest.approx(3.2e39)
        assert values["peak_luminosity_4xmm"] is None
        assert values["peak_flux_csc2"] == pytest.approx(5.5e-16)
        assert values["peak_flux_2sxps"] is None
        assert values["paper_distance"] == pytest.approx(6.95024e6)
        assert values["distance_origin"] == "CosmicFlows"
        assert values["ulx_missions"] == 2
        assert values["swift_chandra_match"] == 0
        assert values["xmm_chandra_match"] is None
        assert values["archival_catalogues"] == ["S04", "K20"]
        assert (swift.id, swift.radius) == ("2SXPS J140400.0+542000", 10.0)
        assert swift.values["position_catalogue"] == ulx.SWIFT
        assert swift.values["position_error"] == pytest.approx(
            4.1 * 1.6449 / 2.146, 1e-3
        )
        assert xmm.values["position_catalogue"] == ulx.XMM
        assert xmm.values["position_error"] == pytest.approx(1 / 2**0.5)


def candidate(id_, pgc, ra, dec, radius=3.0, host_ra=0.0, host_dec=0.0) -> Candidate:
    return Candidate(
        id_,
        pgc,
        f"PGC{pgc}",
        host_ra,
        host_dec,
        ra,
        dec,
        radius,
        {"class_basis": CANDIDATE, "ra": ra, "dec": dec, "paper_distance": 7e6},
    )


class TestNearest:
    """A candidate is the nearest place within its radius. A place is the
    nearest candidate's only."""

    def test_nearest(self):
        arcsec = 1 / 3600
        found = ulx.nearest(
            [
                candidate("a", 1, 10.0, 20.0),
                candidate("b", 1, 10.0, 20.0 + 2 * arcsec),
                candidate("c", 1, 30.0, 20.0, radius=10.0),
                candidate("d", 1, 50.0, 20.0),
            ],
            [
                (("simbad", "oid", "1"), 10.0, 20.0 + 0.5 * arcsec, False),
                (("simbad", "oid", "2"), 30.0, 20.0 + 8 * arcsec, True),
                (("simbad", "oid", "3"), 50.0, 20.0 + 4 * arcsec, False),
            ],
        )
        assert found == {
            0: ulx.Near(("simbad", "oid", "1")),
            2: ulx.Near(("simbad", "oid", "2"), contaminant=True),
        }


# M101's PGC number and centre, and the position of M101 ULX-1.
M101 = (50063, 210.802429, 54.348950)
M101_ULX1 = (210.88458, 54.35083)
# A galaxy far from M101, and a host that no catalogue has.
OTHER = (80001, 150.0, 10.0)
LOST = 99999


def idents() -> Idents:
    """SIMBAD knows no name of the rows."""
    basic = pa.table(
        {
            "oid": pa.array([], pa.int64()),
            "main_id": pa.array([], pa.string()),
            "otype": pa.array([], pa.string()),
            "ra": pa.array([], pa.float64()),
            "dec": pa.array([], pa.float64()),
        }
    )
    empty = np.zeros(0, np.int64)
    return Idents.of(pa.array([], pa.string()), empty, empty, empty, basic, empty)


class TestIngest:
    """A candidate is under its host and at its host's distance. A candidate
    at a binary of the papers or at a SIMBAD object claims it. One at a
    Milky Way object of SIMBAD, or whose host the run lacks, gives no row."""

    def test_candidates(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        galaxies_in = [(*M101, 241.0), (*OTHER, 1200.0)]
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [hecate_line(*galaxy) for galaxy in galaxies_in],
        )
        places = Positions(
            "HECATE",
            np.array([g[0] for g in galaxies_in]),
            np.array([g[1] for g in galaxies_in]),
            np.array([g[2] for g in galaxies_in]),
        )
        placed = Centres(Places((lambda: places,)), ())
        arcsec = 1 / 3600
        _, m101_ra, m101_dec = M101
        _, other_ra, other_dec = OTHER
        hosted = {"host_ra": m101_ra, "host_dec": m101_dec}
        candidates = [
            candidate("ulx-1", M101[0], *M101_ULX1, **hosted),
            candidate("at-xrb", M101[0], 210.9, 54.3, **hosted),
            candidate("at-pulsar", M101[0], 210.7, 54.4, **hosted),
            candidate("plain", OTHER[0], other_ra, other_dec + 0.01),
            candidate("lost", LOST, 300.0, -40.0),
        ]
        candidates[3] = candidates[3]._replace(host_ra=other_ra, host_dec=other_dec)
        simbad = [
            (("simbad", "oid", "11"), 210.9, 54.3 + arcsec, False),
            (("simbad", "oid", "12"), 210.7, 54.4, True),
        ]
        ulxs = Ulxs(placed, read=lambda: candidates, simbad=lambda: simbad)
        catalogues = (Hecate(hecate_dir), ulxs)
        prepared = galaxy_ingest.prepare(
            catalogues, [], lambda families, names: idents(), galaxies={}
        )
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(run, True, prepared)
            tree.flow = lambda: NO_FLOW
            run.commit()
        meta = {r["id"]: r for r in table_rows(root, METADATA.slug).to_pylist()}
        galaxies = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}
        found = {
            meta[r["id"]]["name"]: r for r in table_rows(root, ULX.slug).to_pylist()
        }
        assert set(found) == {"ulx-1", "at-xrb", "plain"}
        hecate = catalogues[0].source
        m101, other = (id_of(root, hecate, p) for p in (M101[0], OTHER[0]))
        for name, host in (("ulx-1", m101), ("at-xrb", m101), ("plain", other)):
            row = found[name]
            assert meta[row["id"]]["parent"] == host
            assert meta[row["id"]]["class"] == ulx.CLASS
            assert row["class_basis"] == CANDIDATE
            assert row["adopted_distance"] == galaxies[host]["adopted_distance"]
            assert row["adopted_method"] == "galaxy"
        cross_ids = {
            name: {tuple(x.values()) for x in meta[row["id"]]["cross_ids"]}
            for name, row in found.items()
        }
        assert ("xrb-papers", "2026", "M101 ULX-1") in cross_ids["ulx-1"]
        assert ("simbad", "oid", "11") in cross_ids["at-xrb"]
        assert not any(x[0] == "simbad" for x in cross_ids["plain"])
        counts = ulxs.counts
        assert counts["left out: host not in the run"] == 1
        assert counts["left out: a Milky Way object of SIMBAD"] == 1
        assert counts["one object with a binary of the papers"] == 1
        assert counts["one object with a SIMBAD object"] == 1
        assert counts["rows"] == 3


def test_every_candidate_is_a_ulx():
    rows = pa.table({"class_basis": [CANDIDATE] * 2})
    published, estimated = families.of_rows(ULX.slug, rows)
    bit = families.BIT["ultraluminous-x-ray-source"]
    assert families.has(published, bit).all()
    assert not estimated.any()
