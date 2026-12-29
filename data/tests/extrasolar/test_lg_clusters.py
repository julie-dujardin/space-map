"""Tests for the star clusters of other Local Group galaxies: Baumgardt's
Local Group table, Bica 2008 and 2020, the Revised Bologna Catalogue, and
their hosts."""

import csv
import io
import tarfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.extrasolar.clusters import bica
from space_map_data.extrasolar.clusters.baumgardt_lg import BaumgardtLocalGroup
from space_map_data.extrasolar.clusters.bica import Bica2008, Bica2020
from space_map_data.extrasolar.clusters.bologna import Bologna
from space_map_data.extrasolar.clusters.huxor import Huxor
from space_map_data.extrasolar.clusters.lvdb_gc import LvdbClusters
from space_map_data.extrasolar.clusters.match import ClusterMatcher
from space_map_data.extrasolar.clusters.rows import (
    ASSOCIATION,
    CLOUDS_MIN_RADIUS,
    GALAXY_MIN_RADIUS,
    GLOBULAR,
    LMC,
    M31,
    SMC,
    STAR_CLUSTER,
)
from space_map_data.extrasolar.clusters.ucc import Ucc
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import depth, distance
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources.lvdb import Lvdb
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.sources.magellanic import SURFACE
from space_map_data.extrasolar.tables import METADATA, POPULATION, REDSHIFT
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_magellanic import stubs


def column(table: pa.Table, name: str) -> list:
    return table[name].to_pylist()


def fixed(fields: dict[slice | None, str]) -> str:
    """A fixed-width line with each text at the start of its span. A span of
    None is a field that the table lacks."""
    line = [" "] * 180
    for span, text in fields.items():
        if span is not None:
            line[span.start : span.start + len(text)] = text
    return "".join(line).rstrip()


def baumgardt_line(name: str, galaxy: str, ra: float, dec: float, kpc: float) -> str:
    """A row of 33 fields: RV unknown, V 12.5, rc 1.0 and rh 2.0 pc."""
    fields = [ra, dec, kpc, 1.0, 999.99, 99.99, 1.8, 0.03, 0.3, 0.03, 8.0]
    fields += [1.0e4, 1.0e3, 12.5, 0.1, 0.2, 0.05, 1.0, 2.0]
    fields += [0.0] * (31 - len(fields))
    return " ".join([f"{name:<12}", f"{galaxy:<8}", *(f"{v:g}" for v in fields)])


def write_baumgardt_lg(path: Path) -> None:
    """Three LMC clusters, two at the galaxy's distance, and G 1 of M 31."""
    lines = ["##Cluster Galaxy RA DEC ...", "## (1) (2) ..."]
    lines += [
        baumgardt_line("NGC_1866", "LMC", 78.4125, -65.4650, 50.10),
        baumgardt_line("NGC_2004", "LMC", 82.6700, -67.2900, 50.10),
        baumgardt_line("NGC_1754", "LMC", 73.5700, -70.4400, 48.00),
        baumgardt_line("Fornax__3", "Fornax", 39.9507, -34.2579, 140.0),
        baumgardt_line("G_1", "M31", 8.19375, 39.57769, 761.0),
    ]
    path.write_text("\n".join(lines) + "\n")


def bica_2008_line(
    names: str,
    ra: str,
    dec: str,
    kind: str,
    size: str,
    comments: str = "",
    minor: str | None = None,
    angle: str = "-",
) -> str:
    layout = bica.LAYOUT_2008
    h, m, s = ra.split()
    d, dm, ds = dec[1:].split()
    return fixed(
        {
            layout.names: names,
            layout.ra[0]: h,
            layout.ra[1]: m,
            layout.ra[2]: s,
            layout.sign: dec[0],
            layout.dec[0]: d,
            layout.dec[1]: dm,
            layout.dec[2]: ds,
            layout.type: kind,
            layout.major: size,
            layout.minor: size if minor is None else minor,
            layout.position_angle: angle,
            layout.comments: comments,
        }
    )


def write_bica_2008(directory: Path) -> None:
    """NGC 1866 (its names go on after the `&`), NGC 1785, an SMC cluster,
    and ICA77 of the Bridge, nearer the LMC on the sky."""
    (directory / "table3.dat").write_text(
        bica_2008_line("BS1", "00 18 57", "-73 24 52", "C", "0.90")
        + "\n"
        + bica_2008_line(
            "NGC1866,SL319,", "05 13 39", "-65 27 54", "C", "4.60", "mP & KMHK547"
        )
        + "\n"
        + bica_2008_line("NGC1785,SL173", "04 58 40", "-68 50 30", "C", "1.20")
        + "\n"
    )
    (directory / "table4.dat").write_text(
        bica_2008_line("ICA77", "04 21 11", "-73 43 11", "A", "5.00") + "\n"
    )


def bica_2020_line(
    names: str,
    ra: str,
    dec: str,
    kind: str,
    log_age: str = "",
    limit: str = "",
    notes: str = "",
) -> str:
    layout = bica.LAYOUT_2020
    h, m, s = ra.split()
    d, dm, ds = dec[1:].split()
    return fixed(
        {
            layout.names: names,
            layout.ra[0]: h,
            layout.ra[1]: m,
            layout.ra[2]: s,
            layout.sign: dec[0],
            layout.dec[0]: d,
            layout.dec[1]: dm,
            layout.dec[2]: ds,
            layout.type: kind,
            layout.major: "1.00",
            layout.minor: "0.50",
            bica.LIMIT_2020: limit,
            bica.LOG_AGE_2020: log_age,
            bica.METALLICITY_2020: "-0.80" if log_age else "",
            layout.comments: notes,
        }
    )


def write_bica_2020(path: Path) -> None:
    """NGC 330 (its names go on in the notes), ICA77 with an upper limit on
    its age, two rows named WG17, the first with a lower limit, a nebula and a
    candidate."""
    rows = [
        bica_2020_line(
            "NGC330,K35,", "00 56 18.6", "-72 27 47", "C", "7.50", notes="BUS484 in HA"
        ),
        bica_2020_line("ICA77", "04 21 11.0", "-73 43 11", "A", "9.00", limit="<"),
        bica_2020_line("WG17,BS229", "02 07 48.2", "-74 26 31", "C", "9.00", limit=">"),
        bica_2020_line("WG17", "02 08 12.5", "-74 32 39", "A"),
        bica_2020_line("N1", "00 30 00.0", "-73 00 00", "NA"),
        bica_2020_line("CC1", "00 31 00.0", "-73 00 00", "CC"),
    ]
    path.write_text("\n".join(rows) + "\n")


def rbc_line(name: str, full: str, kind: int, ra: float, dec: float, **given) -> str:
    """A row of 52 fields; `given` sets v, vr, evr, fe and efe."""
    fields = ["0"] * 52
    fields[0], fields[1], fields[2], fields[3] = "00001", name, full, str(kind)
    fields[9], fields[10] = f"{ra}", f"{dec}"
    for key, at in (("v", 15), ("vr", 33), ("evr", 34), ("fe", 41), ("efe", 42)):
        fields[at] = str(given.get(key, 9999))
    return "\t".join(fields)


def write_rbc(path: Path) -> None:
    rows = [
        "#f classification (1=globular cluster; 2=candidate ...)",
        rbc_line("G001", "G001-MII", 1, 8.1939, 39.57796, v=13.81, vr=-332, evr=3),
        rbc_line(
            "B035", "B035", 1, 10.3858, 41.6424, v=0.0, vr=-514, fe=-0.67, efe=0.38
        ),
        rbc_line("B007", "B007-G059", 4, 10.1137, 41.4861, v=17.84),
        rbc_line("SK001A", "SK001A", 2, 10.2, 41.1, v=19.0),
    ]
    path.write_text("\n".join(rows) + "\n")


LVDB_FIELDS = [
    "key",
    "name",
    "ra",
    "dec",
    "host",
    "table",
    "confirmed_galaxy",
    "confirmed_star_cluster",
    "rhalf",
    "ellipticity",
    "position_angle",
    "distance_modulus",
    "distance_modulus_em",
    "distance_modulus_ep",
    "distance_measurement_method",
    "ref_distance",
    "vlos_systemic",
    "vlos_systemic_em",
    "vlos_systemic_ep",
    "apparent_magnitude_v",
    "apparent_magnitude_v_em",
    "apparent_magnitude_v_ep",
    "M_V",
    "pmra",
    "pmra_em",
    "pmra_ep",
    "pmdec",
    "pmdec_em",
    "pmdec_ep",
    "age",
    "age_em",
    "age_ep",
    "metallicity",
    "metallicity_em",
    "metallicity_ep",
]


def write_lvdb(path: Path) -> None:
    """The LMC, the SMC, M 31 and Fornax, and NGC 1866 as an LMC globular."""
    galaxy = {"table": "dwarf_mw", "confirmed_galaxy": "1", "rhalf": "60"}
    rows = [
        galaxy
        | {"key": "lmc", "name": "LMC", "ra": "78.76", "dec": "-69.19"}
        | {"host": "mw", "distance_modulus": "18.477", "distance_modulus_em": "0.026"},
        galaxy
        | {"key": "smc", "name": "SMC", "ra": "16.25", "dec": "-72.42"}
        | {"host": "lmc", "distance_modulus": "18.99", "distance_modulus_em": "0.05"},
        galaxy
        | {"key": "fornax_1", "name": "Fornax", "ra": "39.96", "dec": "-34.5"}
        | {"host": "mw", "distance_modulus": "20.77", "distance_modulus_em": "0.05"},
        galaxy
        | {"key": "m_031", "name": "M 31", "ra": "10.6839", "dec": "41.2657"}
        | {"host": "", "distance_modulus": "24.45", "distance_modulus_em": "0.05"},
        {"key": "lmc_gc-ngc_1866", "name": "NGC 1866", "ra": "78.4126"}
        | {"dec": "-65.4651", "host": "lmc", "table": "gc_dwarf_hosted"}
        | {"confirmed_star_cluster": "1"},
        {"key": "lmc_gc-ngc_2004", "name": "NGC 2004", "ra": "82.6701"}
        | {"dec": "-67.2901", "host": "lmc", "table": "gc_dwarf_hosted"}
        | {"confirmed_star_cluster": "1", "age": "0.02"},
    ]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, LVDB_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(dict.fromkeys(LVDB_FIELDS, "") | row)


class TestBaumgardtLocalGroup:
    """Baumgardt's clusters of the Clouds, Fornax and M 31."""

    def test_rows(self, tmp_path):
        path = tmp_path / "lg.txt"
        write_baumgardt_lg(path)
        staged = BaumgardtLocalGroup(path=path).staged()
        rows = staged.rows
        assert column(rows, "own_name") == [
            "NGC 1866",
            "NGC 2004",
            "NGC 1754",
            "Fornax 3",
            "G 1",
        ]
        assert staged.hosts == [LMC, LMC, LMC, ("lvdb", "key", "fornax_1"), M31]
        assert column(rows, "class") == [STAR_CLUSTER] * 5
        # The galaxy's most common distance is the galaxy's, no cluster's own.
        assert column(rows, "distance")[:3] == [None, None, 48_000.0]
        assert column(rows, "distance_method")[:3] == [None, None, "measured"]
        # 99.99 and 999.99 mark an unknown value and its error.
        assert column(rows, "radial_velocity") == [None] * 5
        assert column(rows, "radial_velocity_error") == [None] * 5
        assert column(rows, "pmra")[0] == pytest.approx(1.8)
        assert column(rows, "radius_core")[0] == pytest.approx(1.0)
        assert column(rows, "radius_half_light")[0] == pytest.approx(2.0)
        assert column(rows, "integrated_v_mag")[0] == pytest.approx(12.5)
        assert column(rows, "age")[0] == pytest.approx(100.0)
        assert staged.astrometry.min_radius.tolist() == pytest.approx(
            [CLOUDS_MIN_RADIUS] * 3 + [GALAXY_MIN_RADIUS] * 2
        )

    def test_an_unknown_galaxy_fails(self, tmp_path):
        path = tmp_path / "lg.txt"
        path.write_text(baumgardt_line("X_1", "Sculptor", 15.0, -33.7, 86.0) + "\n")
        with pytest.raises(ValueError, match="Sculptor"):
            BaumgardtLocalGroup(path=path).staged()


class TestBica:
    """Bica et al. 2008 and 2020: clusters and associations of the Clouds."""

    def test_2008(self, tmp_path):
        write_bica_2008(tmp_path)
        staged = Bica2008(directory=tmp_path, updated_by=None).staged()
        rows = staged.rows
        assert column(rows, "catalogue_id") == ["BS1", "NGC1866", "NGC1785", "ICA77"]
        assert column(rows, "names")[1] == ["NGC1866", "SL319", "KMHK547"]
        assert column(rows, "own_name") == ["BS 1", "NGC 1866", "NGC 1785", "ICA 77"]
        assert column(rows, "class") == [*[STAR_CLUSTER] * 3, ASSOCIATION]
        assert staged.hosts == [SMC, LMC, LMC, LMC]
        assert column(rows, "ra")[1] == pytest.approx(78.4125)
        assert column(rows, "dec")[1] == pytest.approx(-65.465)
        assert column(rows, "diameter")[1] == pytest.approx(4.6)
        assert column(rows, "distance") == [None] * 4
        # The match radius is half the major axis, at least the Clouds' floor.
        assert staged.astrometry.radius[1] == pytest.approx(2.3 / 60)
        assert staged.astrometry.min_radius[1] == pytest.approx(CLOUDS_MIN_RADIUS)

    def test_2020(self, tmp_path):
        path = tmp_path / "table2.dat"
        write_bica_2020(path)
        staged = Bica2020(path=path, supersedes=()).staged()
        rows = staged.rows
        assert column(rows, "catalogue_id") == [
            "NGC330",
            "ICA77",
            "WG17 (table2.dat:3)",
            "WG17 (table2.dat:4)",
        ]
        assert column(rows, "names")[0] == ["NGC330", "K35", "BUS484"]
        assert staged.hosts == [SMC] * 4
        assert column(rows, "age")[0] == pytest.approx(10**7.5 / 1e6)
        # An age given as a limit is that bound, with no age.
        assert column(rows, "age")[1:3] == [None, None]
        assert column(rows, "age_upper")[:3] == pytest.approx([None, 1000.0, None])
        assert column(rows, "age_lower")[:3] == pytest.approx([None, None, 1000.0])
        assert column(rows, "metallicity")[0] == pytest.approx(-0.8)
        assert column(rows, "axis_ratio")[0] == pytest.approx(0.5)

    def test_a_superseded_2008_row_gives_2020_the_names_it_lacks(self, tmp_path):
        path = tmp_path / "table2.dat"
        write_bica_2020(path)
        old = [tmp_path / f"table{n}.dat" for n in (3, 4, 5)]
        tables = (
            [
                # Its names reach two 2020 rows: it gives none.
                bica_2008_line("WG17,BS229,XX1", "02 07 48", "-74 26 31", "C", "1.0"),
                # BS-229 is 2020's BS229.
                bica_2008_line("BS-229,YY1", "02 07 48", "-74 26 31", "C", "1.0"),
                # Two rows give ZZ1 to two 2020 rows: neither takes it.
                bica_2008_line("NGC330,ZZ1", "00 56 18", "-72 27 47", "C", "1.0"),
            ],
            [
                bica_2008_line("IDK2w,ICA77", "04 21 11", "-73 43 11", "A", "1.0"),
                bica_2008_line("ICA77,ZZ1", "04 21 11", "-73 43 11", "A", "1.0"),
            ],
            [bica_2008_line("SNR1,ICA77", "04 21 11", "-73 43 11", "SNR", "1.0")],
        )
        for table, lines in zip(old, tables, strict=True):
            table.write_text("\n".join(lines) + "\n")
        staged = Bica2020(path=path, supersedes=old).staged()
        assert column(staged.rows, "names") == [
            ["NGC330", "K35", "BUS484"],
            ["ICA77", "IDK2w"],
            ["WG17", "BS229", "YY1"],
            ["WG17"],
        ]
        assert column(staged.rows, "catalogue_id")[1] == "ICA77"
        assert Bica2008(directory=tmp_path, updated_by=path).staged().rows.num_rows == 0


class TestBologna:
    """The confirmed globular clusters of M 31."""

    def test_rows(self, tmp_path):
        path = tmp_path / "m31rbcV5.dat"
        write_rbc(path)
        staged = Bologna(path=path).staged()
        rows = staged.rows
        assert column(rows, "catalogue_id") == ["G001", "B035"]
        assert column(rows, "names") == [["G001-MII", "MII"], ["B035"]]
        assert column(rows, "class") == [GLOBULAR] * 2
        assert staged.hosts == [M31, M31]
        assert column(rows, "integrated_v_mag")[0] == pytest.approx(13.81)
        # A V of 0 marks none, as 9999 does.
        assert column(rows, "integrated_v_mag")[1] is None
        assert column(rows, "radial_velocity") == [-332.0, -514.0]
        # An error of 9999 marks none, also beside a known value.
        assert column(rows, "radial_velocity_error") == [3.0, None]
        assert column(rows, "metallicity") == pytest.approx([None, -0.67])
        assert column(rows, "distance") == [None, None]


# Table 1 of Huxor et al. 2014 and a table of another caption that lists a
# cluster too.
HUXOR_TEX = r"""
\begin{table}
 \caption{Locations of newly-discovered PAndAS GCs.}\label{tab:locations}
\begin{tabular}{@{}lccr@{}}
 ID &  \multicolumn{2}{c}{Position (J2000.0)} & $R_{\rm proj}$ \\
\hline
PAndAS-01 & 23 57 12.03 & +43 33 08.28 &       118.92 \\
PAndAS-48 & 00 59 28.26 & +31 29 10.64 &       141.34 \\
PAndAS-Cand-02 & 01 07 53.88 & +48 22 41.79 &       114.60 \\
\hline
\end{tabular}
\end{table}
\begin{table}
\caption{Updated globular cluster classifications in the Revised Bologna Catalogue V5.}
\hline
PAndAS-59 & $00\,36\,29.35$ & $+40\,38\,16.7$ & $18.29$ & $-$ & $1$ \\
\hline
\end{table}
"""


def write_huxor(path: Path, text: str = HUXOR_TEX) -> None:
    """An arXiv source with the paper's Table 1."""
    data = text.encode()
    member = tarfile.TarInfo("Huxoretal_M31GCs_final.tex")
    member.size = len(data)
    with tarfile.open(path, "w:gz") as archive:
        archive.addfile(member, io.BytesIO(data))


class TestHuxor:
    """The outer halo globular clusters of M 31."""

    def test_rows(self, tmp_path):
        path = tmp_path / "arxiv-1404.5807v2.tar.gz"
        write_huxor(path)
        staged = Huxor(path=path).staged()
        rows = staged.rows
        # A candidate is left out.
        assert column(rows, "catalogue_id") == ["PAndAS-01", "PAndAS-48"]
        assert column(rows, "names") == [["PAndAS-01"], ["PAndAS-48"]]
        assert column(rows, "class") == [GLOBULAR] * 2
        assert staged.hosts == [M31, M31]
        assert column(rows, "ra") == pytest.approx(
            [15 * (23 + 57 / 60 + 12.03 / 3600), 15 * (59 / 60 + 28.26 / 3600)]
        )
        assert column(rows, "dec") == pytest.approx(
            [43 + 33 / 60 + 8.28 / 3600, 31 + 29 / 60 + 10.64 / 3600]
        )
        assert staged.astrometry.globular.tolist() == [True, True]
        assert staged.astrometry.min_radius[0] == pytest.approx(GALAXY_MIN_RADIUS)

    def test_a_row_that_does_not_parse(self, tmp_path):
        path = tmp_path / "arxiv-1404.5807v2.tar.gz"
        write_huxor(path, HUXOR_TEX.replace("00 59 28.26", "00:59:28.26"))
        with pytest.raises(ValueError, match="PAndAS-48 & 00:59:28.26"):
            Huxor(path=path).staged()


def write_ucc(directory: Path) -> tuple[Path, Path]:
    """NGC 1754 and NGC 1785 of the LMC as foreground open clusters at 3 ±
    0.1 kpc. Only Bica, a later pass, places NGC 1785 in the LMC."""
    fields = "Name(s) name N_membs r_50 r_core RA_ICRS DE_ICRS Plx pmRA pmDE Rv"
    fields += " Dist_[kpc] Dist_STDDEV Av_[mag] Av_STDDEV Age_[Myr] Age_STDDEV"
    fields += " FeH_[dex] FeH_STDDEV Mass_[Msun] Mass_STDDEV bad_oc"
    path = directory / "UCC_cat.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter[str](handle, fields.split())
        writer.writeheader()
        for name, ra, dec in (
            ("NGC 1754", "73.57", "-70.44"),
            ("NGC 1785", "74.6667", "-68.8417"),
        ):
            writer.writerow(
                {f: "nan" for f in fields.split()}
                | {"Name(s)": name, "name": name.lower().replace(" ", "")}
                | {"bad_oc": "n", "RA_ICRS": ra, "DE_ICRS": dec, "r_50": "30"}
                | {"Dist_[kpc]": "3.0", "Dist_STDDEV": "0.1"}
            )
    members = directory / "UCC_members.parquet"
    pq.write_table(
        pa.table(
            {
                "name": pa.array([], pa.string()),
                "Source": pa.array([], pa.int64()),
                "probs": pa.array([], pa.float64()),
                "Gmag": pa.array([], pa.float64()),
            }
        ),
        members,
    )
    return path, members


def no_idents() -> Idents:
    empty = np.zeros(0, np.int64)
    basic = pa.table(
        {
            "oid": pa.array([], pa.int64()),
            "main_id": pa.array([], pa.string()),
            "otype": pa.array([], pa.string()),
            "ra": pa.array([], pa.float64()),
            "dec": pa.array([], pa.float64()),
        }
    )
    return Idents.of(
        spelling(pa.array([], pa.string())), empty, empty, empty, basic, empty
    )


class TestHosts:
    """A cluster keeps its own distance when its galaxy has a depth model."""

    @pytest.fixture
    def ingested(self, tmp_path, root, backup):
        for name in ("lvdb", "bica-2008", "rbc"):
            (tmp_path / name).mkdir()
        write_lvdb(tmp_path / "lvdb" / "comb_all.csv")
        write_baumgardt_lg(tmp_path / "lg.txt")
        write_bica_2020(tmp_path / "table2.dat")
        write_bica_2008(tmp_path / "bica-2008")
        write_rbc(tmp_path / "rbc" / "m31rbcV5.dat")
        ucc, members = write_ucc(tmp_path)
        matcher = ClusterMatcher()
        catalogues = (
            Lvdb(tmp_path / "lvdb" / "comb_all.csv"),
            BaumgardtLocalGroup(matcher=matcher, path=tmp_path / "lg.txt"),
            LvdbClusters(matcher=matcher, path=tmp_path / "lvdb" / "comb_all.csv"),
            Ucc(matcher=matcher, path=ucc, members_path=members),
            Bica2020(matcher=matcher, path=tmp_path / "table2.dat", supersedes=()),
            Bica2008(
                matcher=matcher,
                directory=tmp_path / "bica-2008",
                updated_by=tmp_path / "table2.dat",
            ),
            Bologna(matcher=matcher, path=tmp_path / "rbc" / "m31rbcV5.dat"),
        )
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues, [], lambda families, names: no_idents(), galaxies={}
                ),
            )
            tree.load_surfaces = stubs
            run.commit()
        meta = table_rows(root, METADATA.slug).to_pylist()
        population = table_rows(root, POPULATION.slug).to_pylist()
        redshift = table_rows(root, REDSHIFT.slug).to_pylist()
        return (
            catalogues,
            {row["id"]: row for row in meta},
            {row["id"]: row for row in population},
            {row["id"]: row for row in redshift},
        )

    def test_the_host_is_the_galaxy_s_id(self, root, ingested):
        catalogues, meta, _, _ = ingested
        galaxy, baumgardt, clusters, _, bica_2020, bica_2008, rbc = catalogues
        lmc, smc, m31 = (
            id_of(root, galaxy.source, key) for key in ("lmc", "smc", "m_031")
        )
        ngc_1866 = id_of(root, baumgardt.source, "NGC_1866")
        assert meta[ngc_1866]["parent"] == lmc
        # One ID across the catalogues, by name.
        assert id_of(root, clusters.source, "lmc_gc-ngc_1866") == ngc_1866
        assert id_of(root, bica_2008.source, "NGC1866") == ngc_1866
        # A globular cluster of the LVDB beats the generic star cluster.
        assert meta[ngc_1866]["class"] == GLOBULAR
        assert meta[id_of(root, bica_2008.source, "BS1")]["parent"] == smc
        assert meta[id_of(root, rbc.source, "B035")]["parent"] == m31
        # Bica 2020 supersedes 2008 for ICA77 and names the SMC, where 2008's
        # nearer Cloud is the LMC.
        assert "ICA77" not in column(bica_2008.staged().rows, "catalogue_id")
        assert meta[id_of(root, bica_2020.source, "ICA77")]["parent"] == smc

    def test_host_depth_unless_measured(self, root, ingested):
        catalogues, _, population, redshift = ingested
        galaxy, baumgardt, *_ = catalogues
        m31 = redshift[id_of(root, galaxy.source, "m_031")]
        b035 = population[id_of(root, catalogues[-1].source, "B035")]
        assert b035["adopted_method"] == depth.HALO
        assert b035["adopted_distance"] != m31["adopted_distance"]
        ngc_1866 = population[id_of(root, baumgardt.source, "NGC_1866")]
        assert ngc_1866["adopted_method"] == SURFACE
        assert ngc_1866["adopted_distance"] == pytest.approx(49_000.0)
        # UCC's 3 kpc, a foreground fit, does not count in the LMC.
        ngc_1754 = population[id_of(root, baumgardt.source, "NGC_1754")]
        assert ngc_1754["adopted_method"] == distance.MEASURED
        assert ngc_1754["adopted_distance"] == pytest.approx(48_000.0)

    def test_a_milky_way_catalogue_gives_no_class_in_another_galaxy(
        self, root, ingested
    ):
        catalogues, meta, _, _ = ingested
        _, baumgardt, _, ucc, *_ = catalogues
        ngc_1754 = id_of(root, baumgardt.source, "NGC_1754")
        assert id_of(root, ucc.source, "ngc1754") == ngc_1754
        assert meta[ngc_1754]["class"] == STAR_CLUSTER

    def test_also_when_a_later_catalogue_places_it(self, root, ingested):
        catalogues, meta, population, _ = ingested
        *_, ucc, _, bica_2008, _ = catalogues
        ngc_1785 = id_of(root, ucc.source, "ngc1785")
        assert id_of(root, bica_2008.source, "NGC1785") == ngc_1785
        assert meta[ngc_1785]["class"] == STAR_CLUSTER
        found = population[ngc_1785]
        assert found["distance"] is None
        assert found["radius_50"] is None
        assert found["adopted_method"] == SURFACE

    def test_a_young_lvdb_cluster_is_no_globular_cluster(self, root, ingested):
        catalogues, meta, _, _ = ingested
        ngc_2004 = id_of(root, catalogues[1].source, "NGC_2004")
        assert id_of(root, catalogues[2].source, "lmc_gc-ngc_2004") == ngc_2004
        assert meta[ngc_2004]["class"] == STAR_CLUSTER
