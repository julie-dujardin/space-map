"""The clusters of galaxies (Abell, MCXC-II, PSZ2, eRASS1), the
superclusters (MSCC, SSCC, Einasto 2001) and Kourkchi & Tully's
associations."""

from functools import partial
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.cluster_match import (
    CLAIM,
    NAME,
    NEW,
    POSITION,
    GalaxyClusterMatcher,
    Rows,
    cluster_name,
    radius,
)
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import clusters, superclusters, tully
from space_map_data.extrasolar.galaxies.sources.groups import (
    GROUP_KEY,
    Group,
    GroupCatalogue,
    Listing,
    Membership,
)
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    ABELL,
    ERASS1,
    GALAXY_GROUP,
    METADATA,
    MSCC_CLUSTERS,
)
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, listing, write_gz
from tests.extrasolar.test_galaxy_sources import put
from tests.extrasolar.test_lg_clusters import no_idents

COMA_Z = 0.0231


def abell_line(number: int, ra: str, dec: str, z: float | None, count: int) -> str:
    """A line of table 3; `ra` is `12 59.8`, `dec` `+27 58`."""
    fields = {
        0: f"{number:>4}",
        52: f"{count:>3}",
        86: ra,
        94: dec,
        140: "2",
    }
    if z is not None:
        fields[133] = f"{z:.4f}"[1:]
    return put(148, fields)


def component_line(cluster: str, letter: str, z: float, share: int) -> str:
    return put(27, {0: cluster, 5: letter, 7: f"{z:6.4f}", 24: f"{share:>2}"})


def mcxc_line(
    name: str, other: str, aliases: str, ra: float, dec: float, z: float
) -> str:
    return put(
        1264,
        {
            0: "   1",
            5: name,
            23: other,
            42: aliases,
            119: f"{ra:8.4f}",
            128: f"{dec:8.4f}",
            181: f"{z:8.6f}",
            190: "S",
            329: f"{1.1319:6.4f}",
            336: f"{4.2179:7.4f}",
            344: f"{0.324:9.2e}",
            354: f"{0.309:9.2e}",
        },
    )


def psz2_line(name: str, ra: float, dec: float, z: float, z_id: str, mcxc: str) -> str:
    return put(
        360,
        {
            5: name,
            48: f"{ra:11.7f}",
            60: f"{dec:11.7f}",
            141: z_id,
            167: f"{z:9.6f}",
            177: f"{7.165297:9.6f}",
            187: f"{0.067439:8.6f}",
            196: f"{0.107314:8.6f}",
            205: mcxc,
        },
    )


def erass1_line(
    name: str,
    ra: float,
    dec: float,
    z: float,
    matches: str,
    pcont: float = 0.1,
    mass: tuple[float, float, float] = (42.0, 38.0, 46.0),
) -> str:
    """A row of `emain.dat` with the mass PDF grid from 1e12 to 1e16 M☉."""
    grid = " ".join(f"{m:12.6E}" for m in np.geomspace(1e12, 1e16, 200))
    return put(
        6227,
        {
            33: name,
            57: f"{ra:15.11f}",
            73: f"{dec:15.11f}",
            140: f"{z:6.4f}",
            147: f"{0.005:7.4f}",
            167: f"{pcont:5.3f}",
            724: f"{mass[0]:7.2f}",
            732: f"{mass[1]:7.2f}",
            740: f"{mass[2]:7.2f}",
            769: f"{1100:>5}",
            787: matches,
            3627: grid,
        },
    )


def mscc_line(
    number: int,
    members: str,
    ra: float,
    dec: float,
    z: float,
    dmax: float | None = None,
) -> str:
    count = len(members.split(","))
    fields = {
        0: f"{number:>3}",
        23: f"{count:>2}",
        26: f"{ra:6.2f}",
        33: f"{dec:+06.2f}",
        40: f"{z:5.3f}",
        52: members,
    }
    if dmax is not None:
        fields[46] = f"{dmax:5.1f}"
    return put(324, fields)


def einasto_line(number: int, members: list[int], name: str = "") -> str:
    fields = {
        0: f"{number:>3}",
        6: f"{len(members):>2}",
        9: f"{194.4:5.1f}",
        15: f"{28.2:5.1f}",
        21: f"{70:>4}",
        26: name,
    }
    for at, member in enumerate(members):
        fields[47 + 6 * at] = f"{member:>4}"
    return put(287, fields)


def xray_line(number: int, members: list[tuple[int, str]]) -> str:
    """A line of Einasto 2001 table B1 or B2: each member with its reference."""
    fields = {
        0: f"{number:>3}",
        6: f"{len(members):>2}",
        9: f"{194.4:6.2f}",
        16: f"{28.2:6.2f}",
        23: f"{70:>4}",
    }
    for at, (member, reference) in enumerate(members):
        fields[49 + 7 * at] = f"{member:>4}{reference}"
    return put(147, fields)


@pytest.fixture
def directories(tmp_path: Path) -> dict[str, Path]:
    found = {}
    for name in ("abell", "mscc", "mcxc", "psz2", "erass1", "einasto"):
        found[name] = tmp_path / name
        found[name].mkdir()
    write_gz(
        found["abell"] / "table3.dat.gz",
        [
            abell_line(1656, "12 59.8", "+27 58", 0.0232, 106),
            abell_line(1367, "11 44.5", "+19 50", 0.0220, 117),
            # No redshift anywhere: it mints nothing.
            abell_line(5, "00 03.3", "+12 03", None, 40),
        ],
    )
    write_gz(found["abell"] / "table4.dat.gz", [])
    write_gz(found["abell"] / "table5.dat.gz", [])
    (found["mscc"] / "cat.dat").write_text(
        "\n".join(
            [
                component_line("A1656", " ", COMA_Z, 99),
                component_line("A1367", "A", 0.0220, 90),
                component_line("A1367", "B", 0.0900, 10),
            ]
        )
        + "\n"
    )
    (found["mscc"] / "mscc.dat").write_text(
        mscc_line(310, "A1367A,A1656", 186.3, 23.6, 0.022) + "\n"
    )
    (found["mscc"] / "sscc.dat").write_text("")
    write_gz(
        found["mcxc"] / "mcxcii.dat.gz",
        [
            mcxc_line(
                "MCXC J1259.7+2756",
                "RXC J1259.7+2756",
                "Coma",
                194.9294,
                27.9386,
                0.0231,
            )
        ],
    )
    (found["psz2"] / "psz2.dat").write_text(
        psz2_line(
            "PSZ2 G057.80+88.00",
            194.9117967,
            27.953679,
            0.0231,
            "RXC J1259.7+2756",
            "J1259.7+2756",
        )
        + "\n"
    )
    write_gz(
        found["erass1"] / "emain.dat.gz",
        [
            erass1_line(
                "1eRASS J125942.0+275700",
                194.925,
                27.95,
                0.0235,
                "ABELL_A1656,MCXC_J1259.7+2756,PSZ2_PSZ2 G057.80+88.00",
            ),
            # Likely a contaminant, alone: it mints nothing.
            erass1_line("1eRASS J000000.0-300000", 0.0, -30.0, 0.3, "", pcont=0.9),
        ],
    )
    # A second row with the number of a larger supercluster is left out.
    # SCl 118 is a piece of MSCC 310, which SCl 117 is.
    (found["einasto"] / "tablea1.dat").write_text(
        einasto_line(117, [1367, 1656], "Coma")
        + "\n"
        + einasto_line(117, [1656])
        + "\n"
        + einasto_line(118, [1656])
        + "\n"
    )
    for name in ("tableb1.dat", "tableb2.dat"):
        (found["einasto"] / name).write_text("")
    return found


def coma_group(members: int = 2) -> Group:
    return Group(44715, members, 194.9, 27.96, COMA_Z * C, HELIOCENTRIC)


def catalogues(directories: dict[str, Path], groups: list[Group]):
    galaxies = np.array([44715, 44628], np.int64)
    membership = Membership(
        (
            lambda: Listing(
                "groups",
                galaxies,
                np.array([44715, 44715], np.int64),
                np.array([194.95, 194.90]),
                np.array([27.98, 27.96]),
            ),
        )
    )
    group_catalogue = GroupCatalogue(
        membership, "groups", tully.KT17_SOURCE, lambda: groups
    )
    readers = (
        (clusters.ABELL_SOURCE, partial(clusters.read_abell, directories["abell"])),
        (
            clusters.MSCC_CLUSTERS_SOURCE,
            partial(clusters.read_mscc_clusters, directory=directories["mscc"]),
        ),
        (clusters.MCXC_SOURCE, partial(clusters.read_mcxc, directories["mcxc"])),
        (clusters.PSZ2_SOURCE, partial(clusters.read_psz2, directories["psz2"])),
        (clusters.ERASS1_SOURCE, partial(clusters.read_erass1, directories["erass1"])),
    )
    found = clusters.GalaxyClusters(membership, (group_catalogue,), readers)
    mscc = directories["mscc"]
    supers = superclusters.Superclusters(
        (
            (
                superclusters.MSCC_SOURCE,
                partial(superclusters.read_chow_martinez, "mscc.dat", "MSCC", mscc),
            ),
            (
                superclusters.SSCC_SOURCE,
                partial(superclusters.read_chow_martinez, "sscc.dat", "SSCC", mscc),
            ),
            (
                superclusters.EINASTO_SOURCE,
                partial(superclusters.read_einasto, directories["einasto"]),
            ),
        ),
        partial(clusters.read_components, mscc),
        partial(superclusters.abell_places, directories["abell"]),
    )
    return (group_catalogue, *found.catalogues(), *supers.catalogues())


def ingest(root: Path, backup: Path, given) -> None:
    with IngestRun.start(root, backup) as run:
        run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
        tree = galaxy_ingest.add_passes(
            run,
            True,
            galaxy_ingest.prepare(
                given, [], lambda families, names: no_idents(), galaxies={}
            ),
        )
        tree.flow = lambda: NO_FLOW
        run.commit()


class TestNames:
    """The names that the cluster catalogues share."""

    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            ("A1656", "ACO 1656"),
            ("A0007", "ACO 7"),
            ("ABELL 1656", "ACO 1656"),
            ("Abell 2683A", "ACO 2683 A"),
            ("S0373", "ACO S 373"),
            ("ACO S 373", "ACO S 373"),
            ("AS1063", "ACO S 1063"),
            ("SH518", "SH518"),
            ("RXC J1259.7+2756", "RXC J1259.7+2756"),
        ],
    )
    def test_spellings(self, given, expected):
        assert cluster_name(given) == expected

    def test_erass1_counterparts(self):
        assert clusters.erass1_name("ABELL_A2717") == "A2717"
        assert clusters.erass1_name("MCXC_J0003.2-3555") == "MCXC J0003.2-3555"
        assert clusters.erass1_name("PSZ2_PSZ2 G352.28-77.66") == "PSZ2 G352.28-77.66"
        assert clusters.erass1_name("RXGCC_3") == "RXGCC 3"
        assert (
            clusters.erass1_name("ACTDR5_ACT-CL J0000.0-3837") == "ACT-CL J0000.0-3837"
        )


class TestComa:
    """Coma is one ID across Abell, MCXC-II, PSZ2 and eRASS1 (spec Testing
    7), and that ID is the Tully group inside it."""

    @pytest.fixture
    def ingested(self, root, backup, directories):
        given = catalogues(directories, [coma_group()])
        ingest(root, backup, given)
        meta = {row["id"]: row for row in table_rows(root, METADATA.slug).to_pylist()}
        groups = {
            row["id"]: row for row in table_rows(root, GALAXY_GROUP.slug).to_pylist()
        }
        return meta, groups

    def test_one_id(self, root, ingested):
        meta, groups = ingested
        coma = id_of(root, tully.KT17_SOURCE, 44715)
        for source, catalogue_id in (
            (clusters.ABELL_SOURCE, "ACO 1656"),
            (clusters.MSCC_CLUSTERS_SOURCE, "A1656"),
            (clusters.MCXC_SOURCE, "MCXC J1259.7+2756"),
            (clusters.PSZ2_SOURCE, "PSZ2 G057.80+88.00"),
            (clusters.ERASS1_SOURCE, "1eRASS J125942.0+275700"),
        ):
            assert id_of(root, source, catalogue_id) == coma
        row = groups[coma]
        assert meta[coma]["class"] == clusters.CLUSTER_CLASS
        # eRASS1's X-ray centre and mass, the group's redshift, Abell's richness.
        assert row["centre_source"] == ERASS1
        assert (row["ra"], row["dec"]) == (pytest.approx(194.925), pytest.approx(27.95))
        assert row["z"] == pytest.approx(COMA_Z)
        assert row["mass"] == pytest.approx(4.2e14)
        assert row["mass_definition"] == clusters.M500
        assert row["r500"] == pytest.approx(1.1e6)
        assert (row["richness"], row["richness_source"]) == (106, ABELL)

    def test_the_other_component_is_its_own_cluster(self, root, ingested):
        _, groups = ingested
        abell = id_of(root, clusters.ABELL_SOURCE, "ACO 1367")
        assert id_of(root, clusters.MSCC_CLUSTERS_SOURCE, "A1367A") == abell
        behind = id_of(root, clusters.MSCC_CLUSTERS_SOURCE, "A1367B")
        assert behind not in (0, abell)
        # It sits at Abell's centre, at its own redshift.
        assert (groups[behind]["ra"], groups[behind]["dec"]) == (
            pytest.approx(groups[abell]["ra"]),
            pytest.approx(groups[abell]["dec"]),
        )
        assert groups[behind]["z"] == pytest.approx(0.09)

    def test_a_cluster_with_no_redshift_mints_nothing(self, root, ingested):
        assert id_of(root, clusters.ABELL_SOURCE, "ACO 5") == 0
        assert id_of(root, clusters.ERASS1_SOURCE, "1eRASS J000000.0-300000") == 0

    def test_the_supercluster_comes_from_the_abell_list(self, root, ingested):
        meta, groups = ingested
        mscc = id_of(root, superclusters.MSCC_SOURCE, "MSCC 310")
        # Einasto's Coma supercluster shares both clusters: one ID.
        assert id_of(root, superclusters.EINASTO_SOURCE, "SCl 117") == mscc
        assert meta[mscc]["class"] == superclusters.SUPERCLUSTER_CLASS
        coma = id_of(root, tully.KT17_SOURCE, 44715)
        a1367 = id_of(root, clusters.ABELL_SOURCE, "ACO 1367")
        piece = id_of(root, superclusters.EINASTO_SOURCE, "SCl 118")
        assert meta[coma]["parent"] == mscc
        assert meta[a1367]["parent"] == mscc
        assert meta[piece]["parent"] == mscc
        assert meta[piece]["class"] == superclusters.SUPERCLUSTER_CLASS
        assert sorted(groups[mscc]["members"]) == sorted([coma, a1367, piece])


class TestErass1Mass:
    """An eRASS1 mass at the edge of its grid or with no spread is left out,
    with its R500."""

    def test_edge(self, tmp_path):
        write_gz(
            tmp_path / "emain.dat.gz",
            [
                erass1_line("1eRASS A", 10.0, 0.0, 0.1, ""),
                erass1_line("1eRASS B", 20.0, 0.0, 0.1, "", mass=(1000, 1000, 1000)),
                erass1_line("1eRASS C", 30.0, 0.0, 0.1, "", mass=(50, 50, 50)),
            ],
        )
        staged = clusters.read_erass1(tmp_path)
        mass = staged.rows["mass"].to_numpy(zero_copy_only=False)
        r500 = staged.rows["r500"].to_numpy(zero_copy_only=False)
        assert mass[0] == pytest.approx(4.2e14)
        assert r500[0] == pytest.approx(1.1e6)
        assert np.isnan(mass[1:]).all()
        assert np.isnan(r500[1:]).all()
        assert np.isnan(staged.matcher.r500[1:]).all()


class TestEstimatedRedshift:
    """An estimated redshift matches, but it mints nothing and gives no `z`."""

    def test_component(self, tmp_path, directories):
        (tmp_path / "cat.dat").write_text(component_line("A1656", "e", 0.05, 0) + "\n")
        abell = clusters.read_abell(directories["abell"])
        staged = clusters.read_mscc_clusters(abell, tmp_path)
        (row,) = staged.rows.to_pylist()
        assert (row["z"], row["z_frame"]) == (None, None)
        assert staged.matcher.z.tolist() == [0.05]
        assert staged.mints.tolist() == [False]


def cluster_idents() -> Idents:
    """SIMBAD's ACO 1367, whose name the background component A1367B also
    reaches, and ACO 1656 with a PGC number."""
    basic = pa.table(
        {
            "oid": pa.array([2, 3], pa.int64()),
            "main_id": pa.array(["ACO 1367", "ACO 1656"], pa.string()),
            "otype": pa.array(["ClG", "ClG"], pa.string()),
            "ra": pa.array([176.125, 194.95], pa.float64()),
            "dec": pa.array([19.83, 27.97], pa.float64()),
        }
    )
    return Idents.of(
        spelling(pa.array(["ACO 1367", "ACO 1367 B", "ACO 1656"], pa.string())),
        np.array([2, 2, 3], np.int64),
        np.array([3], np.int64),
        np.array([4242], np.int64),
        basic,
        np.zeros(0, np.int64),
    )


class TestSimbadLinks:
    """A cluster row links only the oid of its SIMBAD object. A row whose
    object another cluster that mints links keeps no link and its own name."""

    def test_links_and_names(self, directories):
        given = catalogues(directories, [])
        idents = cluster_idents()
        tables = {
            c.source.name: {
                r["catalogue_id"]: r for r in c.batches(idents)[0].to_pylist()
            }
            for c in given
            if c.source.name in (ABELL, MSCC_CLUSTERS)
        }
        coma = tables[ABELL]["ACO 1656"]
        assert coma["links"] == [
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "3"}
        ]
        assert coma["name"] == "ACO 1656"
        for source, catalogue_id, name in (
            (ABELL, "ACO 1367", "Abell 1367"),
            (MSCC_CLUSTERS, "A1367A", "ACO 1367 A"),
            (MSCC_CLUSTERS, "A1367B", "ACO 1367 B"),
        ):
            row = tables[source][catalogue_id]
            assert (row["links"], row["name"]) == (None, name)


class TestEinasto:
    """Einasto 2001: the Abell clusters of tables B1 and B2 are members."""

    def test_xray_members(self, tmp_path):
        (tmp_path / "tablea1.dat").write_text(
            einasto_line(117, [1367, 1656], "Coma") + "\n"
        )
        (tmp_path / "tableb1.dat").write_text(
            xray_line(117, [(2199, ""), (12, "RR")]) + "\n"
        )
        (tmp_path / "tableb2.dat").write_text(
            xray_line(4, [(194, ""), (400, "G"), (26, "GG")]) + "\n"
        )
        found = {s.id: s for s in superclusters.read_einasto(tmp_path)}
        assert [m[2] for m in found["SCl 117"].members] == [
            "ACO 1367",
            "ACO 1656",
            "ACO 2199",
        ]
        assert [m[2] for m in found["SCl X4"].members] == ["ACO 194", "ACO 400"]


def rows_of(ids, ra, dec, z, r500=None, names=None) -> Rows:
    n = len(ids)
    return Rows(
        list(ids),
        names or [[] for _ in ids],
        np.zeros(n, np.int64),
        [None] * n,
        np.array(ra, float),
        np.array(dec, float),
        np.array(z, float),
        np.full(n, np.nan),
        np.full(n, np.nan) if r500 is None else np.array(r500, float),
    )


class TestR500:
    """A row joins a cluster by position within F_R500 R500 at the same
    redshift."""

    def test_position(self):
        matcher = GalaxyClusterMatcher()
        z = 0.05
        known = rows_of(
            ["a", "b", "c"], [10.0, 50.0, 90.0], [0.0] * 3, [z] * 3, [1.0] * 3
        )
        matcher.match("first", ("first", "1"), known)
        theta = float(
            radius(
                np.array([1.0]),
                cosmology.cmb_redshift(
                    np.array([z]), np.array([10.0]), np.array([0.0])
                ),
            )[0]
        )
        dz = 3000 / C * (1 + z)
        given = rows_of(
            ["inside", "outside", "behind"],
            [10.0 + 0.9 * theta, 50.0 + 1.1 * theta, 90.0],
            [0.0] * 3,
            [z, z, z + dz],
        )
        found = matcher.match("second", ("second", "1"), given)
        assert found.how.tolist() == [POSITION, NEW, NEW]
        assert found.cluster[0] == 0

    def test_a_name_at_another_redshift_is_a_conflict(self):
        matcher = GalaxyClusterMatcher()
        matcher.match(
            "first",
            ("first", "1"),
            rows_of(["a"], [10.0], [0.0], [0.05], names=[["A1"]]),
        )
        found = matcher.match(
            "second",
            ("second", "1"),
            rows_of(
                ["b", "c"],
                [10.0, 10.05],
                [0.0, 0.0],
                [0.20, 0.05],
                names=[["ACO 1"], ["ACO 1"]],
            ),
        )
        assert found.how.tolist() == [NEW, NAME]
        assert found.conflict.tolist() == [True, False]

    def test_a_claim_wins(self):
        matcher = GalaxyClusterMatcher()
        matcher.match("first", ("first", "1"), rows_of(["a"], [10.0], [0.0], [0.05]))
        given = rows_of(["b"], [80.0], [0.0], [0.3])._replace(
            claims=[("first", "1", "a")]
        )
        assert matcher.match("second", ("second", "1"), given).how.tolist() == [CLAIM]

    def test_the_group_with_the_most_galaxies_is_the_cluster(self):
        matcher = GalaxyClusterMatcher()
        matcher.match(
            "first", ("first", "1"), rows_of(["a"], [10.0], [0.0], [0.02], [1.0])
        )
        found = matcher.groups(
            np.array([1, 2, 3]),
            np.array([10.01, 10.2, 10.0]),
            np.array([0.0, 0.0, 0.0]),
            np.array([0.02, 0.0201, 0.04]),
            np.array([3, 40, 90]),
        )
        assert found.tolist() == [2]

    def test_a_cluster_that_holds_a_group_takes_the_others_inside_it(self):
        matcher = GalaxyClusterMatcher()
        matcher.match(
            "first",
            ("first", "1"),
            rows_of(["a", "b"], [10.0, 50.0], [0.0, 0.0], [0.02, 0.02], [1.0, np.nan]),
        )
        # Inside a; at a's place but another redshift; at b, which holds no
        # group; beyond a's R500; inside b's group radius were b to hold one.
        found = matcher.more_groups(
            np.array([True, False]),
            np.array([1.0, 2.0]),
            np.array([10.01, 10.01, 50.01, 12.0]),
            np.zeros(4),
            np.array([0.02, 0.04, 0.02, 0.02]),
        )
        assert found.tolist() == [0, -1, -1, -1]
        # A cluster with no R500 reaches as far as its group's radius.
        found = matcher.more_groups(
            np.array([False, True]),
            np.array([np.nan, 2.0]),
            np.array([51.0]),
            np.zeros(1),
            np.array([0.02]),
        )
        assert found.tolist() == [1]


class TestSuperclusters:
    """A later supercluster is an earlier one when a row names it or when
    more than half of the members of one are in the other. One that is part
    of an earlier one but loses mints as a piece of it; the others mint on
    their own."""

    @staticmethod
    def supercluster(
        id_: str,
        members: list[str],
        einasto: tuple[str, ...] = (),
        key: tuple[str, str] = superclusters.COMPONENT_KEY,
        ra: float = 0.0,
        size: float = np.nan,
    ) -> superclusters.Supercluster:
        return superclusters.Supercluster(
            id_,
            None,
            ra,
            0.0,
            0.02,
            len(members),
            tuple((key[0], key[1], m) for m in members),
            einasto,
            size,
        )

    def placed(self, earlier, later, components=(), places=None):
        return superclusters.Superclusters(
            (
                (superclusters.MSCC_SOURCE, lambda: earlier),
                (superclusters.EINASTO_SOURCE, lambda: later),
            ),
            lambda: list(components),
            lambda: places or {},
        ).placed(superclusters.EINASTO_2001)

    def test_joins(self):
        found = self.placed(
            [self.supercluster("MSCC 1", ["A0001", "A0002", "A0003"])],
            [
                self.supercluster("SCl 1", ["A0001", "A0002"]),
                # Part of MSCC 1, which SCl 1 took.
                self.supercluster("SCl 2", ["A0003"]),
                self.supercluster("SCl 3", ["A0009"]),
                # One of three members shared: another supercluster.
                self.supercluster("SCl 4", ["A0001", "A0007", "A0008"]),
            ],
        )
        assert found[0].claim == ("mscc", "2014", "MSCC 1")
        assert [(p.claim, p.parent) for p in found[1:]] == [
            (None, ("mscc", "2014", "MSCC 1")),
            (None, None),
            (None, None),
        ]

    def test_another_component_is_no_shared_member(self):
        found = self.placed(
            [self.supercluster("MSCC 1", ["A0001A", "A0002"])],
            [self.supercluster("SCl 1", ["A0001B", "A0003"])],
        )
        assert (found[0].claim, found[0].parent) == (None, None)

    def test_an_einasto_member_is_the_main_component(self):
        found = self.placed(
            [self.supercluster("MSCC 1", ["A0001B", "A0002"])],
            [
                self.supercluster(
                    "SCl 1", ["ACO 1", "ACO 2"], key=superclusters.ABELL_KEY
                )
            ],
            [
                clusters.Component("A0001", "A", 0.02, False, 20.0),
                clusters.Component("A0001", "B", 0.05, False, 80.0),
                clusters.Component("A0002", "", 0.05, False, 100.0),
            ],
        )
        assert found[0].claim == ("mscc", "2014", "MSCC 1")

    def test_a_name_wins_and_names_the_part(self):
        found = self.placed(
            [
                self.supercluster("MSCC 1", ["A0001", "A0002"], ("SCl 2", "SCl 3")),
                self.supercluster("MSCC 2", ["A0005", "A0006"]),
            ],
            [
                self.supercluster("SCl 1", ["A0005", "A0006"]),
                self.supercluster("SCl 2", ["A0001"]),
                # Named by MSCC 1, which SCl 2 took: part of it.
                self.supercluster("SCl 3", ["A0009"]),
            ],
        )
        assert [(p.claim, p.parent) for p in found] == [
            (("mscc", "2014", "MSCC 2"), None),
            (("mscc", "2014", "MSCC 1"), None),
            (None, ("mscc", "2014", "MSCC 1")),
        ]

    def test_a_piece_is_under_the_one_that_holds_most_of_it(self):
        found = self.placed(
            [
                self.supercluster("MSCC 1", [f"A000{n}" for n in range(1, 7)]),
                self.supercluster("MSCC 2", ["A0007", "A0008", "A0009"]),
            ],
            [
                self.supercluster("SCl 1", ["A0001", "A0002", "A0003", "A0004"]),
                # Two members in MSCC 1, which SCl 1 took, and one in MSCC 2.
                self.supercluster("SCl 2", ["A0005", "A0006", "A0007"]),
            ],
        )
        assert [(p.claim, p.parent) for p in found] == [
            (("mscc", "2014", "MSCC 1"), None),
            (None, ("mscc", "2014", "MSCC 1")),
        ]

    def test_extent(self):
        places = {"ACO 1": (2.0, 0.0), "ACO 2": (0.0, 3.0)}
        found = self.placed(
            [self.supercluster("MSCC 1", ["A0001", "A0002"], size=1.5)],
            [
                # Joins MSCC 1 and stages there, 1° from its own centre.
                self.supercluster("SCl 1", ["A0001", "A0002"], ra=1.0),
                # Its members have no centre.
                self.supercluster("SCl 2", ["A0009"]),
            ],
            places=places,
        )
        assert found[0].claim == ("mscc", "2014", "MSCC 1")
        assert found[0].size == pytest.approx(np.hypot(1.0, 3.0) + 1.0, rel=1e-3)
        assert np.isnan(found[1].size)

    def test_a_stray_member_is_no_extent(self):
        given = self.supercluster(
            "SCl 1", ["ACO 1", "ACO 2", "ACO 3", "ACO 4"], key=superclusters.ABELL_KEY
        )
        places = {
            "ACO 1": (2.0, 0.0),
            "ACO 2": (0.0, 3.0),
            "ACO 3": (0.0, -4.0),
            "ACO 4": (90.0, 0.0),
        }
        assert given.extent(places) == pytest.approx(4.0, rel=1e-3)

    def test_a_common_name_beats_a_simbad_designation(self):
        main_ids = ["NAME Coma Supercluster", "NAME SUPERCL UMA", "SCl 3", "SCl 4"]
        basic = pa.table(
            {
                "oid": pa.array([1, 2, 3, 4], pa.int64()),
                "main_id": main_ids,
                "otype": ["SCG"] * 4,
                "ra": [0.0] * 4,
                "dec": [0.0] * 4,
            }
        )
        idents = Idents.of(
            spelling(pa.array(["SCl 1", "SCl 2", "SCl 3", "SCl 4"])),
            np.array([1, 2, 3, 4], np.int64),
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            basic,
            np.zeros(0, np.int64),
        )
        given = [
            self.supercluster(f"SCl {n}", [f"A000{n}"])._replace(name=name)
            for n, name in ((1, "Coma"), (2, "Ursa Majoris"), (3, "Leo"), (4, None))
        ]
        (catalogue,) = superclusters.Superclusters(
            ((superclusters.EINASTO_SOURCE, lambda: given),),
            list,
            dict,
        ).catalogues()
        (table,) = catalogue.batches(idents)
        assert table["name"].to_pylist() == [
            "Coma Supercluster",
            "Ursa Majoris Supercluster",
            "Leo Supercluster",
            "SCl 4",
        ]

    def test_extent_of_mscc(self, tmp_path):
        (tmp_path / "mscc.dat").write_text(
            mscc_line(1, "A0001,A0002", 78.0, 0.0, 0.020, dmax=20.0) + "\n"
        )
        (found,) = superclusters.read_chow_martinez("mscc.dat", "MSCC", tmp_path)
        # Half of 20 h_70^-1 Mpc at cz/H0 ≈ 80 Mpc, 90° from the CMB apex.
        expected = np.degrees(10.0 * 70.0 / 74.6 / (0.020 * C / 74.6))
        assert found.size == pytest.approx(expected, rel=0.03)
        assert found.radius == pytest.approx(10.0 * 70.0 / 74.6)

    def test_radius(self, tmp_path):
        (tmp_path / "mscc.dat").write_text(
            mscc_line(1, "A0001,A0002", 78.0, 0.0, 0.020, dmax=20.0)
            + "\n"
            + mscc_line(2, "A0003,A0004", 90.0, 0.0, 0.030)
            + "\n"
        )
        mscc, einasto = superclusters.Superclusters(
            (
                (
                    superclusters.MSCC_SOURCE,
                    partial(
                        superclusters.read_chow_martinez, "mscc.dat", "MSCC", tmp_path
                    ),
                ),
                (
                    superclusters.EINASTO_SOURCE,
                    lambda: [
                        self.supercluster(
                            "SCl 9", ["ACO 9"], key=superclusters.ABELL_KEY
                        )
                    ],
                ),
            ),
            list,
            dict,
        ).catalogues()
        (table,) = mscc.batches(no_idents())
        assert table["radius"].to_pylist() == pytest.approx([10e6 * 70.0 / 74.6, None])
        assert table["radius_definition"].to_pylist() == [
            superclusters.HALF_LARGEST_SEPARATION,
            None,
        ]
        # Einasto 2001 gives no size.
        (table,) = einasto.batches(no_idents())
        assert "radius" not in table.column_names


class TestAssociations:
    """Kourkchi & Tully's associations of groups."""

    def test_velocity_and_mint(self, tmp_path):
        def group(pgc, association, members):
            return put(
                124, {0: f"{pgc:>7}", 8: f"{association:>7}", 16: f"{members:>3}"}
            )

        write_gz(
            tmp_path / "table2.dat.gz",
            [
                group(41220, 41220, 714),
                group(42407, 41220, 17),
                group(2557, 2557, 38),
                group(tully.KT17_MILKY_WAY_GROUP, 2557, 16),
            ],
        )
        (tmp_path / "table4.dat").write_text(
            put(
                58,
                {
                    0: "  41220",
                    8: "104.2597",
                    17: " -3.4399",
                    32: "1130",
                    37: "15.67",
                    43: " 3",
                    46: "2.345",
                    52: "14.816",
                },
            )
            + "\n"
            + put(
                58,
                {0: "   2557", 8: "  0.0000", 17: "  0.0000", 32: "   0", 52: "12.000"},
            )
            + "\n"
        )
        membership = Membership(
            (
                lambda: listing(
                    "groups",
                    {
                        41220: 41220,
                        41221: 41220,
                        42407: 42407,
                        42408: 42407,
                        2557: 2557,
                        2558: 2557,
                    },
                ),
            )
        )
        catalogue = tully.AssociationCatalogue(membership, tmp_path)
        (table,) = catalogue.batches(no_idents())
        # Association 2557 holds one group once the Milky Way's joins it: no row.
        (virgo,) = table.to_pylist()
        assert virgo["catalogue_id"] == "41220"
        assert virgo["member_count"] == 731
        # The Sun moves 101 km/s from Virgo in the Local Sheet frame.
        assert virgo["z"] * C == pytest.approx(1231, abs=1)
        assert virgo["radius"] == pytest.approx(2.345e6)
        assert virgo["radius_definition"] == tully.FIRST_TURNAROUND
        # Table 4's 15.67 Mpc with 3%. No object has PGC 41220.
        assert virgo["distance_modulus"] == pytest.approx(30.975, abs=1e-3)
        assert virgo["distance_modulus_error"] == pytest.approx(0.0651, abs=1e-4)
        assert virgo["name"] == "LEDA 41220 Association"
        (parents,) = catalogue.parents()
        links = {r["child"]["catalogue_id"]: r for r in parents.links.to_pylist()}
        assert set(links) == {"41220", "42407"}
        child, parent = links["41220"]["child"], links["41220"]["parent"]
        assert (child["catalogue"], child["release"]) == GROUP_KEY
        assert (parent["catalogue"], parent["release"]) == tully.ASSOCIATION_KEY
        assert parent["catalogue_id"] == "41220"
