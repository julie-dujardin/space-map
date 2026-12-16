"""Tests for the star-cluster catalogues and their passes."""

import csv
import gzip
import io
import zipfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.export.extrasolar import build
from space_map_data.extrasolar.clusters import hunt_reffert, mocadb
from space_map_data.extrasolar.clusters import ingest as cluster_ingest
from space_map_data.extrasolar.clusters.baumgardt import Baumgardt
from space_map_data.extrasolar.clusters.harris import Harris
from space_map_data.extrasolar.clusters.hunt_reffert import HuntReffert
from space_map_data.extrasolar.clusters.lvdb_gc import LvdbClusters
from space_map_data.extrasolar.clusters.match import MIN_RADIUS, ClusterMatcher
from space_map_data.extrasolar.clusters.mocadb import Mocadb
from space_map_data.extrasolar.clusters.ob_associations import Quintana, Wright
from space_map_data.extrasolar.clusters.rows import (
    CLOUDS_MIN_RADIUS,
    GALAXY_MIN_RADIUS,
    GLOBULAR,
    LMC,
    MOVING_GROUP,
    OB_ASSOCIATION,
    OPEN,
    STAR_CLUSTER,
    Staged,
    limits,
)
from space_map_data.extrasolar.clusters.ucc import Ucc
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import CLUSTER_SOURCES, POPULATION_TABLE
from space_map_data.skycultures import licences
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_cluster_members import write_vasiliev_baumgardt
from tests.extrasolar.test_distances import cds_file, readme


def column(table: pa.Table, name: str) -> list:
    return table[name].to_pylist()


def numbers(*values: float) -> str:
    return " ".join(f"{v:g}" for v in values)


def staged_ucc(directory: Path, rows: list[dict[str, str]]) -> Staged:
    """The UCC staged from `rows` over a row of "nan" with the Pleiades' place,
    and two members of `pleiades`."""
    path = directory / "UCC_cat.csv"
    names = "Name(s) name N_membs r_50 r_core RA_ICRS DE_ICRS Plx pmRA pmDE Rv"
    names += " Dist_[kpc] Dist_STDDEV Av_[mag] Av_STDDEV Age_[Myr] Age_STDDEV"
    names += " FeH_[dex] FeH_STDDEV Mass_[Msun] Mass_STDDEV bad_oc"
    fields = names.split()
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter[str](handle, fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {f: "nan" for f in fields}
                | {"Name(s)": row["name"], "RA_ICRS": "56.6", "DE_ICRS": "24.1"}
                | {"r_50": "95.5", "Dist_[kpc]": "0.14", "Dist_STDDEV": "0.01"}
                | {"N_membs": "1678"}
                | row
            )
    members = directory / "UCC_members.parquet"
    pq.write_table(
        pa.table(
            {
                "name": ["pleiades", "pleiades"],
                "Source": pa.array([1, 2], pa.int64()),
                "probs": [0.9, 0.4],
                "Gmag": [5.0, 1.0],
            }
        ),
        members,
    )
    return Ucc(path=path, members_path=members).staged()


def write_baumgardt(directory: Path) -> None:
    """NGC 104 and Pal 1: combined and orbit tables, a few fields set."""
    combined = ["# Cluster RA DEC ...", "# Name [deg] ..."]
    for name, ra, dec, dist, rh in (
        ("NGC_104", 6.02379, -72.08131, 4.52, 4.03),
        ("Pal_1", 53.33350, 79.58106, 11.18, 1.43),
    ):
        fields = [ra, dec, dist, 0.03, 7.5, 0.01, 100, 200, 8.53e5, 5.35e3, 4.08]
        fields += [0.05, 1.87, 0.09, 0.61, rh, 6.44, 124.63]
        fields += [0.0] * (33 - len(fields))
        combined.append(f"{name:<16} {numbers(*fields)}")
    (directory / "combined_table.txt").write_text("\n".join(combined) + "\n")
    orbits = ["# Cluster RA DEC ..."]
    for name in ("NGC_104", "Pal_1"):
        fields = [6.0, -72.0, 305.9, -44.9, 4.52, 0.03, 7.52, -17.45, 0.16]
        fields += [5.253, 0.008, -2.557, 0.008] + [0.0] * 17
        orbits.append(f"{name:<16} {numbers(*fields)}")
    (directory / "orbits_table.txt").write_text("\n".join(orbits) + "\n")


def harris_line(fields: dict[slice, str]) -> str:
    line = [" "] * 100
    for span, text in fields.items():
        line[span.stop - len(text) : span.stop] = text
    return "".join(line).rstrip()


def write_harris(path: Path) -> None:
    """Two clusters in the catalogue's three parts."""
    part1 = [
        {slice(1, 9): "NGC 104", slice(18, 24): "47 Tuc"},
        {slice(1, 6): "Pal 1"},
    ]
    positions = [
        ("00 24 05.67", "-72 04 52.6", "4.5"),
        ("03 33 20.04", "+79 34 51.8", "11.1"),
    ]
    lines = ["CATALOG", "", "   ID        Name           RA   (2000)   DEC", ""]
    for given, (ra, dec, dist) in zip(part1, positions):
        given |= {slice(25, 36): ra, slice(37, 49): dec, slice(66, 73): dist}
        lines.append(harris_line(given))
    lines += ["", "   ID       [Fe/H] wt  E(B-V) V_HB (m-M)V V_t", ""]
    for name, feh, ebv, vt in (("NGC 104", "-0.72", "0.04", "3.95"),):
        lines.append(
            harris_line(
                {
                    slice(1, 1 + len(name)): name,
                    slice(12, 18): feh,
                    slice(23, 28): ebv,
                    slice(40, 46): vt,
                }
            )
        )
    lines += ["", "    ID         v_r   +/-    v_LSR", ""]
    for name, vr, error, rc, rh in (("NGC 104", "-18.0", "0.1", "0.36", "3.17"),):
        lines.append(
            harris_line(
                {
                    slice(1, 1 + len(name)): name,
                    slice(12, 19): vr,
                    slice(20, 25): error,
                    slice(59, 64): rc,
                    slice(65, 70): rh,
                }
            )
        )
    path.write_text("\n".join(lines) + "\n\n")


LVDB_FIELDS = [
    "key",
    "name",
    "ra",
    "dec",
    "host",
    "table",
    "confirmed_star_cluster",
    "confirmed_galaxy",
    "distance_modulus",
    "distance_modulus_em",
    "distance_modulus_ep",
    "distance_measurement_method",
    "ref_distance",
    "rhalf",
    "pmra",
    "pmra_em",
    "pmra_ep",
    "pmdec",
    "pmdec_em",
    "pmdec_ep",
    "vlos_systemic",
    "vlos_systemic_em",
    "vlos_systemic_ep",
    "age",
    "age_em",
    "age_ep",
    "metallicity",
    "metallicity_em",
    "metallicity_ep",
    "apparent_magnitude_v",
]


def write_lvdb(path: Path) -> None:
    rows = [
        {"key": "sagittarius_1", "host": "mw", "table": "dwarf_mw", "galaxy": "1"},
        {"key": "lmc", "host": "mw", "table": "dwarf_mw", "galaxy": "1"},
        {"key": "dw1", "host": "mw", "table": "dwarf_mw", "galaxy": "0"},
        {
            "key": "ngc_0104",
            "name": "NGC 104",
            "host": "mw",
            "table": "gc_harris",
            "distance_modulus": "13.276",
            "distance_modulus_em": "0.02",
            "distance_modulus_ep": "0.04",
            "ref_distance": "Baumgardt2021MNRAS.505.5957B",
            "age": "11.5",
            "age_em": "0.4",
            "age_ep": "0.6",
        },
        {"key": "ngc_6715", "name": "NGC 6715", "host": "sagittarius_1"},
        {"key": "bh_140", "name": "BH 140", "host": "mw", "table": "gc_mw_new"},
        {"key": "lmc-gc1", "name": "LMC GC 1", "host": "lmc"},
        {"key": "dw1-gc1", "name": "Dw1 GC 1", "host": "dw1"},
        {"key": "fake-gc", "name": "Fake", "host": "mw", "confirmed": "0"},
    ]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, LVDB_FIELDS)
        writer.writeheader()
        for at, row in enumerate(rows):
            confirmed = row.pop("confirmed", "1")
            galaxy = row.pop("galaxy", "")
            cluster = row.get("table", "gc_harris").startswith("gc_")
            if row["key"] in ("lmc-gc1", "dw1-gc1"):
                row["table"] = "gc_dwarf_hosted"
            writer.writerow(
                {name: "" for name in LVDB_FIELDS}
                | {"ra": str(10.0 + at), "dec": "-20.0", "table": "gc_harris"}
                | {"confirmed_star_cluster": confirmed if cluster else "0"}
                | {"confirmed_galaxy": galaxy}
                | row
            )


HUNT_REFFERT_FIELDS = [
    ("Name", "A20"),
    ("ID", "I4"),
    ("AllNames", "A60"),
    ("Type", "A1"),
    ("N", "I6"),
    *(
        (label, "F13.6")
        for label in [
            "RAdeg",
            "DEdeg",
            "r50",
            "r50pc",
            "rcpc",
            "rtpc",
            "pmRA",
            "e_pmRA",
            "pmDE",
            "e_pmDE",
            "Plx",
            "e_Plx",
            "dist16",
            "dist50",
            "dist84",
            "RV",
            "e_RV",
            "logAge16",
            "logAge50",
            "logAge84",
            "AV16",
            "AV50",
            "AV84",
            "MassTot",
            "e_MassTot",
        ]
    ),
]
PLEIADES = {
    "Name": "Melotte_22",
    "ID": 4423,
    "AllNames": "Melotte_22,Pleiades,M45",
    "Type": "o",
    "N": 1721,
    "RAdeg": 56.68,
    "DEdeg": 24.11,
    "r50": 1.15,
    "r50pc": 2.8,
    "pmRA": 19.955,
    "e_pmRA": 0.031,
    "pmDE": -45.44,
    "e_pmDE": 0.03,
    "Plx": 7.36,
    "e_Plx": 0.01,
    "dist16": 134.0,
    "dist50": 135.0,
    "dist84": 136.0,
    "logAge16": 8.0,
    "logAge50": 8.1,
    "logAge84": 8.2,
    "AV50": 0.1,
    "MassTot": 800.0,
}


def write_hunt_reffert(directory: Path) -> None:
    clusters = cds_file(
        directory,
        hunt_reffert.CLUSTERS_FILE,
        HUNT_REFFERT_FIELDS,
        [
            PLEIADES,
            {**PLEIADES, "Name": "HSC_1288", "ID": 1288, "Type": "m"},
            {**PLEIADES, "Name": "Far_1", "ID": 9, "Type": "d", "AllNames": ""},
            {**PLEIADES, "Name": "Bad_1", "ID": 10, "Type": "r", "AllNames": ""},
        ],
    )
    crossmatch = cds_file(
        directory,
        hunt_reffert.CROSSMATCH_FILE,
        [("ID", "I4"), ("NameLit", "A21")],
        [{"ID": 4423, "NameLit": "Theia_369"}, {"NameLit": "Lost_1"}],
    )
    found = cds_file(
        directory,
        "members.dat.gz",
        [("Name", "A20"), ("GaiaDR3", "I19"), ("Prob", "F6.4"), ("Gmag", "F7.4")],
        [
            {"Name": "Melotte_22", "GaiaDR3": 1, "Prob": 0.9, "Gmag": 3.0},
            {"Name": "Melotte_22", "GaiaDR3": 2, "Prob": 0.9, "Gmag": 3.0},
            {"Name": "HSC_1288", "GaiaDR3": 3, "Prob": 0.9},
        ],
    )
    readme(directory, clusters, crossmatch, found)


def zipped(path: Path, member: str, rows: list[dict]) -> None:
    text = io.StringIO()
    writer = csv.DictWriter(text, list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, gzip.compress(text.getvalue().encode()))


def write_mocadb(
    directory: Path, extra: dict[str, tuple[dict, str]] | None = None
) -> None:
    """MOCAdb's summary and association tables; `extra` adds summary fields
    and a nature by id."""
    extra = extra or {}
    summary = {
        "moca_aid": "",
        "name": "",
        "other_names": "",
        "is_real": "1",
        "all_children": "NULL",
        "avg_ra": "56.0",
        "avg_dec": "24.0",
        "ra_stddev_deg": "1.0",
        "dec_stddev_deg": "1.0",
        "avg_dist": "136.0",
        "avg_pmra": "20.0",
        "avg_pmdec": "-45.0",
        "avg_rv": "5.0",
        "age_string_myr": "127",
        "age_myr": "127",
        "age_myr_unc": "6",
        "age_myr_unc_pos": "NULL",
        "age_myr_unc_neg": "NULL",
        "feh": "NULL",
        "feh_unc": "NULL",
    }
    rows = [
        {
            "moca_aid": "PLE",
            "name": "Pleiades association",
            "other_names": "Pleiades open cluster,"
            "Hunt and Reffert (2023) open cluster ID 4423,M45 open cluster",
            "all_children": "OH0,THEIA369",
        },
        {"moca_aid": "OH0", "name": "Oh 0"},
        {"moca_aid": "BPMG", "name": "beta Pictoris moving group", "avg_ra": "NULL"},
        {"moca_aid": "ABDMG", "name": "AB Doradus moving group", "avg_ra": "80"},
        {"moca_aid": "TAU", "name": "Taurus", "is_real": "1"},
        {"moca_aid": "X", "name": "X", "is_real": "?"},
        *({"moca_aid": key, **fields} for key, (fields, _) in extra.items()),
    ]
    zipped(
        directory / mocadb.SUMMARY[0],
        mocadb.SUMMARY[1],
        [summary | row for row in rows],
    )
    natures = {
        "PLE": ("open cluster", "Cl Melotte 22"),
        "OH0": ("open cluster", "NULL"),
        "BPMG": ("moving group", "NULL"),
        "ABDMG": ("moving group", "NULL"),
        "TAU": ("star-forming region", "NULL"),
        "X": ("open cluster", "NULL"),
        **{key: (nature, "NULL") for key, (_, nature) in extra.items()},
    }
    zipped(
        directory / mocadb.ASSOCIATIONS[0],
        mocadb.ASSOCIATIONS[1],
        [
            {"moca_aid": key, "physical_nature": nature, "simbad_id": simbad}
            for key, (nature, simbad) in natures.items()
        ],
    )


class TestGlobulars:
    """Baumgardt, the Local Volume Database and Harris."""

    def test_baumgardt(self, tmp_path):
        write_baumgardt(tmp_path)
        staged = Baumgardt(directory=tmp_path).staged()
        rows = staged.rows
        assert column(rows, "catalogue_id") == ["NGC_104", "Pal_1"]
        assert column(rows, "own_name") == ["NGC 104", "Pal 1"]
        assert column(rows, "class") == [GLOBULAR] * 2
        assert column(rows, "distance")[0] == pytest.approx(4520.0)
        assert column(rows, "distance_error")[0] == pytest.approx(30.0)
        assert column(rows, "radius_half_light")[0] == pytest.approx(4.03, abs=1e-6)
        assert column(rows, "pmra")[0] == pytest.approx(5.253)
        assert column(rows, "radial_velocity")[0] == pytest.approx(-17.45)
        assert column(rows, "integrated_v_mag")[0] == pytest.approx(4.08)
        # 4.03 pc at 4.52 kpc.
        assert staged.astrometry.radius[0] == pytest.approx(0.0511, abs=1e-4)
        assert staged.hosts == [None, None]

    def test_harris(self, tmp_path):
        path = tmp_path / "mwgc.dat"
        write_harris(path)
        rows = Harris(path=path).staged().rows
        assert column(rows, "catalogue_id") == ["NGC 104", "Pal 1"]
        assert column(rows, "names")[0] == ["NGC 104", "47 Tuc"]
        assert column(rows, "ra")[0] == pytest.approx(6.0236, abs=1e-4)
        assert column(rows, "dec")[0] == pytest.approx(-72.0813, abs=1e-4)
        assert column(rows, "dec")[1] == pytest.approx(79.5811, abs=1e-4)
        assert column(rows, "distance") == pytest.approx([4500.0, 11100.0])
        assert column(rows, "extinction")[0] == pytest.approx(0.124)
        assert column(rows, "metallicity")[0] == pytest.approx(-0.72)
        assert column(rows, "radial_velocity_error")[0] == pytest.approx(0.1)
        # 3.17′ at 4.5 kpc.
        assert column(rows, "radius_half_light")[0] == pytest.approx(4.15, abs=0.01)
        assert column(rows, "metallicity")[1] is None

    def test_lvdb_takes_the_clusters_of_confirmed_hosts(self, tmp_path):
        path = tmp_path / "comb_all.csv"
        write_lvdb(path)
        staged = LvdbClusters(path=path).staged()
        ids = column(staged.rows, "catalogue_id")
        assert ids == ["ngc_0104", "ngc_6715", "bh_140", "lmc-gc1"]
        sagittarius = ("lvdb", "key", "sagittarius_1")
        assert staged.hosts == [None, sagittarius, None, LMC]
        # The Magellanic Clouds take a smaller match radius.
        assert staged.astrometry.min_radius.tolist() == pytest.approx(
            [MIN_RADIUS, GALAXY_MIN_RADIUS, MIN_RADIUS, CLOUDS_MIN_RADIUS]
        )
        distance = column(staged.rows, "distance")[0]
        assert distance == pytest.approx(10 ** (13.276 / 5 + 1))
        error = column(staged.rows, "distance_error")[0]
        assert error == pytest.approx(distance * np.log(10) / 5 * 0.03, rel=1e-5)
        # A row with no distance has no method.
        assert column(staged.rows, "distance_method") == ["measured", None, None, None]
        assert column(staged.rows, "age")[0] == pytest.approx(11500.0)
        assert column(staged.rows, "age_error")[0] == pytest.approx(500.0)


class TestOpenClusters:
    """Hunt & Reffert, UCC and MOCAdb."""

    def test_hunt_reffert(self, tmp_path):
        write_hunt_reffert(tmp_path)
        rows = HuntReffert(directory=tmp_path).staged().rows
        assert column(rows, "catalogue_id") == ["Melotte_22", "HSC_1288", "Far_1"]
        assert column(rows, "class") == [OPEN, MOVING_GROUP, STAR_CLUSTER]
        assert column(rows, "names")[0] == [
            "Melotte_22",
            "Pleiades",
            "M45",
            "Theia_369",
        ]
        assert column(rows, "distance")[0] == pytest.approx(135.0)
        # 1 pc from the percentiles, with the parallax systematic of 0.011 mas.
        assert column(rows, "distance_error")[0] == pytest.approx(
            np.hypot(1.0, 135.0**2 * 0.011e-3)
        )
        assert column(rows, "distance_method")[0] == "parallax"
        assert column(rows, "age")[0] == pytest.approx(10**8.1 / 1e6, rel=1e-5)
        assert column(rows, "age_error")[0] == pytest.approx(
            (10**8.2 - 10**8.0) / 2e6, rel=1e-5
        )
        assert column(rows, "member_count")[0] == 1721
        # Two members of G 3, and none with a G.
        assert column(rows, "integrated_g_mag")[:2] == pytest.approx(
            [3.0 - 2.5 * np.log10(2), None]
        )
        assert hunt_reffert.names_by_id(tmp_path)[4423] == "Melotte_22"

    def test_ucc_leaves_out_the_flagged_rows(self, tmp_path):
        staged = staged_ucc(
            tmp_path,
            [
                {"Name(s)": "Pleiades;Melotte 22", "name": "pleiades", "bad_oc": "n"},
                {"Name(s)": "Asterism 1", "name": "asterism1", "bad_oc": "y"},
            ],
        )
        assert column(staged.rows, "catalogue_id") == ["pleiades"]
        # The member under the cut adds no light.
        assert column(staged.rows, "integrated_g_mag") == pytest.approx([5.0])
        assert column(staged.rows, "names") == [["Pleiades", "Melotte 22"]]
        assert column(staged.rows, "distance") == pytest.approx([140.0])
        assert column(staged.rows, "distance_error") == pytest.approx([10.0])
        assert column(staged.rows, "member_count") == [1678]
        assert column(staged.rows, "pmra") == [None]
        assert staged.astrometry.radius == pytest.approx([95.5 / 60])

    def test_a_ucc_age_of_0_is_an_upper_limit(self, tmp_path):
        ages = {
            "cwwdl1627": ("0.0", "nan"),
            "a": ("1.0", "nan"),
            "b": ("120.0", "30.0"),
        }
        staged = staged_ucc(
            tmp_path,
            [
                {"name": key, "Age_[Myr]": age, "Age_STDDEV": error, "bad_oc": "n"}
                for key, (age, error) in ages.items()
            ],
        )
        assert column(staged.rows, "age") == pytest.approx([None, 1.0, 120.0])
        assert column(staged.rows, "age_error") == pytest.approx([None, None, 30.0])
        assert column(staged.rows, "age_upper") == pytest.approx([0.5, None, None])
        assert column(staged.rows, "age_lower") == [None, None, None]

    def test_mocadb_keeps_the_confirmed_clusters_and_groups(self, tmp_path):
        clusters = tmp_path / "hunt-reffert"
        clusters.mkdir()
        write_hunt_reffert(clusters)
        write_mocadb(tmp_path)
        staged = Mocadb(directory=tmp_path, hunt_reffert=clusters).staged()
        # OH0 is a part of PLE, BPMG has no position, TAU's nature is left out,
        # X is not confirmed.
        assert column(staged.rows, "catalogue_id") == ["PLE", "ABDMG"]
        assert column(staged.rows, "class") == [OPEN, MOVING_GROUP]
        assert column(staged.rows, "names")[0] == [
            "Pleiades",
            "M45",
            "Cl Melotte 22",
        ]
        assert column(staged.rows, "own_name")[0] == "Pleiades"
        assert staged.claims == [
            (hunt_reffert.SOURCE.catalogue, hunt_reffert.SOURCE.release, "Melotte_22"),
            None,
        ]
        assert column(staged.rows, "age_error") == pytest.approx([6.0, 6.0])
        # The typical error of a MOCAdb model distance.
        assert column(staged.rows, "distance_error") == pytest.approx([10.88] * 2)
        assert column(staged.rows, "distance_method") == ["kinematic-model"] * 2
        spread = np.hypot(np.cos(np.radians(24.0)), 1.0) / np.sqrt(2)
        assert column(staged.rows, "radius_50")[0] == pytest.approx(
            np.radians(1.1774 * spread) * 136.0, rel=1e-4
        )

    def test_mocadb_ages_printed_as_a_range_or_a_limit(self, tmp_path):
        # [PDS2022] 567: "10-100" stored as 31.6 Myr with errors to both ends.
        clusters = tmp_path / "hunt-reffert"
        clusters.mkdir()
        write_hunt_reffert(clusters)
        printed = {
            "R": "10-100",
            "A": "~500-600",
            "L": "< 2",
            "M": "79 -2/+7",
            "N": "~ 60",
        }
        write_mocadb(
            tmp_path,
            {
                key: (
                    {
                        "name": f"Cluster {key}",
                        "age_string_myr": text,
                        "age_myr_unc_neg": "21.6",
                        "age_myr_unc_pos": "68.4",
                    },
                    "association",
                )
                for key, text in printed.items()
            },
        )
        staged = Mocadb(directory=tmp_path, hunt_reffert=clusters).staged()
        rows = {row["catalogue_id"]: row for row in staged.rows.to_pylist()}
        bounds = {
            key: (rows[key]["age_lower"], rows[key]["age_upper"]) for key in printed
        }
        assert bounds == {
            "R": (10.0, 100.0),
            "A": (500.0, 600.0),
            "L": (None, 2.0),
            "M": (None, None),
            "N": (None, None),
        }
        for key in "RAL":
            assert (rows[key]["age"], rows[key]["age_error"]) == (None, None)
        assert rows["M"]["age"] == pytest.approx(127.0)
        assert rows["M"]["age_error"] == pytest.approx(45.0)

    def test_mocadb_names_that_cite_their_paper(self, tmp_path, caplog):
        clusters = tmp_path / "hunt-reffert"
        clusters.mkdir()
        write_hunt_reffert(clusters)
        cited = {
            # Ratzenböck et al. 2023's name beats MOCAdb's spelling of it.
            "RATZSCO2": (
                "Sco-Cen subregion 2 from Ratzenboeck et al. 2023",
                "nu Sco",
                "ν Sco",
            ),
            "RATZSCO13": (
                "Sco-Cen subregion 13 from Ratzenboeck et al. 2023",
                "",
                "Lupus 1-4",
            ),
            "PRIS1": ("Cluster 1 from Prisinzano et al. 2022", "", "[PDS2022] 1"),
            "TAUMGLIU9": (
                "Taurus Moving Group Jiaming Liu 9",
                "Taurus Moving Group Jiaming Liu 9,V1362 Tau group",
                "V1362 Tau group",
            ),
            "TAUMGLIU1": ("Taurus Moving Group Jiaming Liu 1", "", "[LFT2021] 1"),
            "CFN1": (
                "Cepheus Far North Subgroup 1 from SPYGLASS II",
                "",
                "Cepheus Far North Subgroup 1",
            ),
            # A cited Hunt & Reffert cluster: its name there.
            "HURE4423": (
                "Hunt and Reffert (2023) open cluster ID 4423 open cluster",
                "",
                "Melotte 22",
            ),
            # A citation that no rule reads stays, with a warning.
            "SMITH3": (
                "Group 3 from Smith et al. 2020",
                "",
                "Group 3 from Smith et al. 2020",
            ),
        }
        write_mocadb(
            tmp_path,
            {
                key: ({"name": name, "other_names": others}, "moving group")
                for key, (name, others, _) in cited.items()
            },
        )
        staged = Mocadb(directory=tmp_path, hunt_reffert=clusters).staged()
        shown = dict(
            zip(column(staged.rows, "catalogue_id"), column(staged.rows, "own_name"))
        )
        assert shown == {
            "PLE": "Pleiades",
            "ABDMG": "AB Doradus",
            **{key: name for key, (_, _, name) in cited.items()},
        }
        # The matcher still reads the names that MOCAdb gives.
        names = dict(
            zip(column(staged.rows, "catalogue_id"), column(staged.rows, "names"))
        )
        assert names["PRIS1"] == ["Cluster 1 from Prisinzano et al. 2022"]
        assert "1 names still cite their paper" in caplog.text


class TestOBAssociations:
    """Quintana et al. 2026 and Wright 2020."""

    @staticmethod
    def plain(directory: Path, section: str) -> None:
        packed = directory / "table1.dat.gz"
        (directory / "table1.dat").write_bytes(gzip.decompress(packed.read_bytes()))
        packed.unlink()
        readme(directory, section)

    def test_quintana(self, tmp_path):
        fields = [
            ("Name", "A13"),
            ("AName", "A9"),
            ("N", "I3"),
            *(
                (label, "F8.2")
                for label in [
                    "RAdeg",
                    "DEdeg",
                    "AV",
                    "d",
                    "s_X",
                    "s_Y",
                    "s_Z",
                    "Agekinl",
                    "e_Agekinl",
                    "Agekinb",
                    "e_Agekinb",
                    "Mtot",
                    "e_Mtot",
                    "E_Mtot",
                ]
            ),
        ]
        row = {"Name": "Sco-Cen 1", "AName": "Sco OB2a", "N": 87, "RAdeg": 223.2}
        row |= {"DEdeg": -42.5, "AV": 0.1, "d": 137.2, "s_X": 36.9, "s_Y": 35.1}
        row |= {"s_Z": 32.3, "Agekinb": 9.1, "e_Agekinb": 6.0, "Mtot": 4568.0}
        row |= {"e_Mtot": 3229.0, "E_Mtot": 4635.0}
        section = cds_file(tmp_path, "table1.dat.gz", fields, [row])
        self.plain(tmp_path, section)
        rows = Quintana(directory=tmp_path).staged().rows
        assert column(rows, "names") == [["Sco-Cen 1", "Sco OB2a"]]
        assert column(rows, "class") == [OB_ASSOCIATION]
        assert column(rows, "distance_method") == ["sed-fitting"]
        assert column(rows, "age") == pytest.approx([9.1])
        assert column(rows, "age_error") == pytest.approx([6.0])
        assert column(rows, "mass_error") == pytest.approx([703.0])

    def test_wright_leaves_out_the_uncertain_ones_and_keeps_limits(self, tmp_path):
        fields = [
            ("Name", "A13"),
            ("Code", "A1"),
            ("GLON", "F5.1"),
            ("GLAT", "F5.1"),
            ("Dist", "I4"),
            ("e_Dist", "I3"),
            ("l_Age", "A1"),
            ("Age", "F4.1"),
            ("e_Age", "F4.1"),
        ]
        rows = [
            {"Name": "Ara OB1", "Code": "A", "GLON": 338.0, "GLAT": 0.0, "Dist": 1100},
            {"Name": "Aql OB1", "Code": "C", "GLON": 37.3, "GLAT": -0.6, "Dist": 2750},
            {"Name": "Cep OB2", "Code": "A", "GLON": 102.0, "GLAT": 4.6, "Dist": 900}
            | {"l_Age": "<", "Age": 10.0},
        ]
        section = cds_file(tmp_path, "table1.dat.gz", fields, rows)
        self.plain(tmp_path, section)
        staged = Wright(directory=tmp_path).staged().rows
        assert column(staged, "catalogue_id") == ["Ara OB1", "Cep OB2"]
        # Ara OB1 is at 16h40m, −46.8°.
        assert column(staged, "ra")[0] == pytest.approx(249.85, abs=0.01)
        assert column(staged, "dec")[0] == pytest.approx(-46.75, abs=0.01)
        # Cep OB2's "< 10" is an upper limit with no age.
        assert column(staged, "age") == [None, None]
        assert column(staged, "age_error") == [None, None]
        assert column(staged, "age_upper") == pytest.approx([None, 10.0])
        assert column(staged, "age_lower") == [None, None]


def cluster_idents() -> Idents:
    """SIMBAD's NGC 104, also named 47 Tuc."""
    names = ["NGC 104", "47 Tuc"]
    basic = pa.table(
        {
            "oid": pa.array([104], pa.int64()),
            "main_id": ["NGC   104"],
            "otype": ["GlC"],
            "ra": [6.0238],
            "dec": [-72.0813],
        }
    )
    return Idents.of(
        spelling(pa.array(names)),
        np.array([104, 104]),
        np.zeros(0, np.int64),
        np.zeros(0, np.int64),
        basic,
        np.zeros(0, np.int64),
    )


class TestPasses:
    """The cluster passes, matched, minted under the Milky Way."""

    @pytest.fixture
    def catalogues(self, tmp_path):
        write_baumgardt(tmp_path)
        write_harris(tmp_path / "mwgc.dat")
        members = tmp_path / "clusters.zip"
        write_vasiliev_baumgardt(members, {"NGC_104_47Tuc": [(77, 0.9)]})
        matcher = ClusterMatcher()
        return (
            Baumgardt(matcher=matcher, directory=tmp_path, members_path=members),
            Harris(matcher=matcher, path=tmp_path / "mwgc.dat"),
        )

    def test_a_later_row_claims_the_first_id(self, catalogues):
        baumgardt, harris = catalogues
        idents = cluster_idents()
        baumgardt.match(idents)
        harris.match(idents)
        (first,) = baumgardt.batches(idents)
        (second,) = harris.batches(idents)
        assert column(first, "name") == ["NGC 104", "Pal 1"]
        assert column(second, "claims")[0] == [
            {"catalogue": "baumgardt", "release": "4", "catalogue_id": "NGC_104"}
        ]
        assert harris.matched is not None
        assert harris.matched.how.tolist() == ["name", "name"]
        assert column(first, "links")[0] == [
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "104"}
        ]

    def test_one_id_under_the_milky_way(self, catalogues, root, backup):
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            galaxy_ingest.add_passes(
                run,
                True,
                galaxy_ingest.prepare(
                    catalogues,
                    [],
                    lambda families, names: cluster_idents(),
                    galaxies={},
                ),
            )
            result = run.commit()
        baumgardt, harris = catalogues
        ngc_104 = id_of(root, baumgardt.source, "NGC_104")
        assert ngc_104 and id_of(root, harris.source, "NGC 104") == ngc_104
        milky_way = id_of(root, galaxies_list.GALAXY_LIST, MILKY_WAY)
        meta = table_rows(root, "metadata")
        parents = dict(zip(column(meta, "id"), column(meta, "parent")))
        assert parents[ngc_104] == milky_way
        classes = dict(zip(column(meta, "id"), column(meta, "class")))
        assert classes[ngc_104] == GLOBULAR
        population = table_rows(root, "population")
        row = population.filter(pc.equal(population["id"], ngc_104))
        assert column(row, "distance") == pytest.approx([4520.0])
        assert column(row, "distance_source") == ["baumgardt"]
        assert column(row, "metallicity_source") == ["harris"]
        assert column(row, "adopted_distance") == pytest.approx([4520.0])
        assert Registry(root).lookup("simbad", "oid", ["104"])[0] == ngc_104
        # The member of Vasiliev & Baumgardt has no star in this registry.
        assert "cluster members: 1 links, child without ID 1" in result.report
        assert "\ncatalogue rows: " in Registry(root).report(result.ingest, events=True)


def test_a_limit_flag_makes_a_bound():
    value, lower, upper = limits(["", "<", None, " >"], np.array([1.0, 2, 3, 4]))
    assert value == pytest.approx([1, np.nan, 3, np.nan], nan_ok=True)
    assert lower == pytest.approx([np.nan, np.nan, np.nan, 4], nan_ok=True)
    assert upper == pytest.approx([np.nan, 2, np.nan, np.nan], nan_ok=True)
    with pytest.raises(ValueError, match="~"):
        limits(["~"], np.array([1.0]))


def test_mocadb_distances_do_not_count_for_globular_clusters(tmp_path):
    write_baumgardt(tmp_path)
    clusters = tmp_path / "hunt-reffert"
    clusters.mkdir()
    write_hunt_reffert(clusters)
    write_mocadb(
        tmp_path,
        {
            # Pal 1 as MOCAdb's moving group, at a model distance of 2 kpc.
            "PAL1": (
                {
                    "name": "Palomar 1 moving group",
                    "other_names": "Pal 1",
                    "avg_ra": "53.3335",
                    "avg_dec": "79.581",
                    "avg_pmra": "5.253",
                    "avg_pmdec": "-2.557",
                    "avg_dist": "2000",
                },
                "moving group",
            ),
            "GC1": ({"name": "GC 1", "avg_ra": "200"}, "globular cluster"),
        },
    )
    matcher = ClusterMatcher()
    baumgardt = Baumgardt(
        matcher=matcher, directory=tmp_path, members_path=tmp_path / "none.zip"
    )
    moca = Mocadb(matcher=matcher, directory=tmp_path, hunt_reffert=clusters)
    idents = cluster_idents()
    baumgardt.match(idents)
    moca.match(idents)
    (rows,) = moca.batches(idents)
    by_id = {row["catalogue_id"]: row for row in rows.to_pylist()}
    assert by_id["PAL1"]["claims"] == [
        {"catalogue": "baumgardt", "release": "4", "catalogue_id": "Pal_1"}
    ]
    for key in ("PAL1", "GC1"):
        assert by_id[key]["distance"] is None
        assert by_id[key]["distance_method"] is None
        assert by_id[key]["radius_50"] is None
    assert by_id["ABDMG"]["distance"] == pytest.approx(136.0)


def test_only_the_globular_cluster_catalogues_place_globular_clusters():
    open_catalogues = {
        c.source.name for c in cluster_ingest.catalogues() if not c.globular_distances
    }
    assert open_catalogues == {"hunt-reffert-clusters", "mocadb", "ucc"}


def test_the_passes_follow_the_source_order_and_have_tiers():
    found = cluster_ingest.catalogues()
    assert [c.source.name for c in found] == list(CLUSTER_SOURCES)
    assert {c.source.home for c in found} == {POPULATION_TABLE}
    for catalogue in found:
        key = build.GALAXY_SOURCE_CATALOGUES[catalogue.source.name]
        assert build.GALAXY_CATALOGUE_TIERS[key] in (
            licences.OPEN,
            licences.NON_COMMERCIAL,
        )
