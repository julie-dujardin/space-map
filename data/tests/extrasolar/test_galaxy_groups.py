"""HECATE and the group catalogues: Kourkchi & Tully 2017, Tully 2015 and
the groups of Cosmicflows-4."""

import gzip
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.constants.galaxies.literature import LOCAL_GROUP
from space_map_data.download.providers.catalogues.wikidata_simbad import SimbadItem
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.flow import FlowModel
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import cosmicflows, rows, tully
from space_map_data.extrasolar.galaxies.sources.cosmicflows import Cosmicflows4
from space_map_data.extrasolar.galaxies.sources.groups import (
    GROUP_KEY,
    SECOND_TURNAROUND,
    Listing,
    Membership,
)
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.tree import CMB, HELIOCENTRIC
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    COSMICFLOWS_4_GROUPS,
    CROSS_ID,
    GALAXY_GROUP,
    KOURKCHI_TULLY_2017,
    METADATA,
    REDSHIFT,
    TULLY_2015,
)
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_sources import cf4_galaxy, fake_idents, put
from tests.extrasolar.test_lg_clusters import no_idents

NO_FLOW = FlowModel(np.zeros((3, 5, 5, 5)), 10.0)


def hecate_line(
    pgc, ra, dec, velocity, *, flag=1, ned="", astrometry=0, point=0, method="", **given
) -> str:
    fields = {
        0: f"{pgc:>7}",
        8: f"PGC{pgc:06d}",
        176: f"{ra:10.6f}",
        187: f"{dec:10.6f}",
        198: f"{astrometry:>2}",
        542: str(point),
        227: str(flag),
        244: f"{velocity:7.1f}",
        252: f"{5.0:8.1f}",
    }
    if ned:
        fields[39] = ned
    if method:
        fields[339] = method
    places = {
        "distance": (285, "8.4f"),
        "distance_error": (294, "8.4f"),
        "major": (201, "7.3f"),
        "minor": (209, "7.3f"),
        "angle": (217, "5.1f"),
        "t": (229, "4.1f"),
        "inclination": (238, "5.2f"),
        "b": (349, "6.3f"),
        "w1": (458, "9.6f"),
        "w1_error": (498, "9.6f"),
        "ks": (558, "6.3f"),
        "g": (592, "6.3f"),
        "r": (599, "6.3f"),
    }
    for name, value in given.items():
        start, form = places[name]
        fields[start] = format(value, form)
    return put(798, fields).ljust(798)


def write_gz(path: Path, lines: list[str]) -> None:
    with gzip.open(path, "wt") as handle:
        handle.write("\n".join(lines) + "\n")


def kt17_group(
    pgc: int,
    members: int,
    glon: float,
    glat: float,
    hrv: int,
    log_k: float = 10.0,
    mpc: float = 1.0,
) -> str:
    return put(
        124,
        {
            0: f"{pgc:>7}",
            8: f"{pgc:>7}",
            16: f"{members:>3}",
            20: f"{glon:8.4f}",
            29: f"{glat:8.4f}",
            62: f"{log_k:5.2f}",
            68: f"{hrv:>4}",
            82: f"{mpc:5.2f}",
            95: f"{120:>3}",
            99: f"{0.512:5.3f}",
            111: f"{12.5:6.3f}",
        },
    )


def kt17_galaxy(pgc: int, group: int, ra: float = 0.0, dec: float = 5.0) -> str:
    return put(
        141,
        {
            0: f"{pgc:>7}",
            8: f"G{pgc}",
            37: f"{ra:8.4f}",
            46: f"{dec:8.4f}",
            134: f"{group:>7}",
        },
    )


def t15_group(
    pgc: int, nest: int, members: int, sgl: float, sgb: float, velocity: int = 6500
) -> str:
    """A group of T15 table 3 at an adjusted CMB velocity in km/s."""
    return put(
        90,
        {
            0: " 1",
            3: f"{nest:>6}",
            10: f"{members:>3}",
            14: f"{pgc:>7}",
            22: f"{sgl:8.4f}",
            31: f"{sgb:8.4f}",
            46: f"{velocity:>5}",
            58: f"{300:>4}",
            63: f"{0.271:5.3f}",
            74: "0.171E+14",
        },
    )


def t15_galaxy(pgc: int, nest: int, group: int, velocity: int) -> str:
    """A galaxy at Galactic longitude `pgc` / 10 deg, latitude 30 deg."""
    return put(
        269,
        {
            0: f"{pgc:>7}",
            8: f"{pgc / 10:8.4f}",
            17: f"{30.0:8.4f}",
            49: f"{velocity:>5}",
            99: f"{nest:>6}",
            110: f"{group:>7}",
        },
    )


def cf4_group_line(pgc, modulus, error, velocity, ra, dec) -> str:
    return put(
        157,
        {
            0: f"{pgc:>7}",
            8: f"{modulus:6.3f}",
            15: f"{error:5.3f}",
            39: f"{velocity:>5}",
            83: f"{ra:8.4f}",
            92: f"{dec:8.4f}",
        },
    )


class TestHecate:
    """HECATE rows: PGC claims, magnitudes, ellipse and type."""

    @pytest.fixture
    def directory(self, tmp_path: Path) -> Path:
        write_gz(
            tmp_path / "hecate.dat.gz",
            [
                hecate_line(
                    2557,
                    10.684684,
                    41.268978,
                    -290.0,
                    ned="MESSIER 031",
                    major=88.914,
                    minor=34.831,
                    angle=35.0,
                    t=3.0,
                    inclination=72.17,
                    b=4.36,
                    ks=0.984,
                ),
                hecate_line(
                    4,
                    0.014292,
                    23.087596,
                    4461.7,
                    flag=2,
                    major=0.5,
                    minor=0.5,
                    angle=0.0,
                    t=-4.4,
                    w1=13.256657,
                    w1_error=0.00742,
                    g=16.388,
                    r=15.87,
                ),
            ],
        )
        return tmp_path

    def test_rows(self, directory):
        reader = Hecate(directory)
        (table,) = reader.batches(fake_idents())
        m31, other = table.to_pylist()
        assert m31["claims"] == [
            {"catalogue": "pgc", "release": "leda", "catalogue_id": "2557"}
        ]
        assert m31["name"] == "M 31"
        assert m31["z"] == pytest.approx(-290.0 / C)
        assert m31["z_frame"] == HELIOCENTRIC
        assert m31["diameter"] == pytest.approx(2 * 88.914)
        assert m31["diameter_definition"] == "d25"
        assert m31["axis_ratio"] == pytest.approx(34.831 / 88.914)
        assert m31["position_angle"] == 35.0
        assert m31["inclination"] == pytest.approx(72.17)
        assert m31["morphological_type"] == "Sb"
        assert m31["match_size"] == pytest.approx(60 * 88.914)
        assert (m31["ks_mag"], m31["b_mag"], m31["w1_mag"]) == (
            pytest.approx(0.984),
            pytest.approx(4.36),
            None,
        )
        assert other["name"] == "PGC 4"
        assert other["w1_mag"] == pytest.approx(13.256657)
        assert other["w1_mag_error"] == pytest.approx(0.00742)
        assert (other["g_mag"], other["r_mag"]) == (
            pytest.approx(16.388),
            pytest.approx(15.87),
        )
        assert other["morphological_type"] == "E+"

    def test_a_circular_ellipse_gives_no_ratio_or_angle(self, directory):
        other = Hecate(directory).staged().to_pylist()[1]
        assert other["diameter"] == pytest.approx(1.0)
        assert other["axis_ratio"] is None
        assert other["position_angle"] is None

    def test_a_half_type_rounds_up(self, tmp_path):
        write_gz(
            tmp_path / "hecate.dat.gz",
            [
                hecate_line(5, 1.0, 2.0, 1000.0, t=2.5),
                hecate_line(6, 3.0, 2.0, 1000.0, t=-3.5),
            ],
        )
        types = Hecate(tmp_path).staged()["morphological_type"].to_pylist()
        assert types == ["Sb", "S0-"]

    def test_a_virgo_member_takes_the_distance_of_the_cluster(self, tmp_path):
        given = {"distance": 16.5, "distance_error": 2.8}
        write_gz(
            tmp_path / "hecate.dat.gz",
            [
                hecate_line(5, 187.0, 12.0, 378.6, method="Zv", **given),
                hecate_line(6, 187.5, 12.0, 378.6, method="Z", **given),
                hecate_line(7, 188.0, 12.0, 378.6, method="N", **given),
            ],
        )
        member, hubble, ned = Hecate(tmp_path).staged().to_pylist()
        assert member["distance_modulus"] == pytest.approx(5 * math.log10(16.5e5))
        error = 5 / math.log(10) * 2.8 / 16.5
        assert member["distance_modulus_error"] == pytest.approx(error)
        assert member["measured_distance_method"] == distance.MEMBERSHIP
        assert member["z"] == pytest.approx(378.6 / C)
        for row in (hubble, ned):
            assert row["distance_modulus"] is None
            assert row["measured_distance_method"] is None

    def test_names(self, directory):
        reader = Hecate(directory)
        assert reader.names().to_pylist() == [
            "PGC 2557",
            "PGC002557",
            "MESSIER 031",
            "PGC 4",
            "PGC000004",
        ]

    def test_a_row_matches_to_its_astrometric_precision(self, tmp_path):
        write_gz(
            tmp_path / "hecate.dat.gz",
            [
                hecate_line(5, 1.0, 2.0, 1000.0, astrometry=-1),
                hecate_line(6, 3.0, 2.0, 1000.0, astrometry=1),
                hecate_line(7, 5.0, 2.0, 1000.0, astrometry=3),
            ],
        )
        errors = Hecate(tmp_path).staged()["match_error"].to_pylist()
        assert errors == [10.0, 10.0, 1000.0]

    def test_a_large_or_point_like_galaxy_has_a_partial_w1(self, tmp_path):
        write_gz(
            tmp_path / "hecate.dat.gz",
            [
                hecate_line(5, 1.0, 2.0, 1000.0, major=0.9, w1=12.0),
                hecate_line(6, 3.0, 2.0, 1000.0, major=1.0, w1=12.0),
                hecate_line(7, 5.0, 2.0, 1000.0, major=0.2, w1=12.0, point=1),
                hecate_line(8, 7.0, 2.0, 1000.0, major=2.0),
            ],
        )
        partial = Hecate(tmp_path).staged()["w1_partial"].to_pylist()
        assert partial == [False, True, True, None]


def listing(name: str, pairs: dict[int, int], dec: float = 0.0) -> Listing:
    """Galaxy `pgc` at ra = pgc deg."""
    galaxies = np.array(list(pairs), np.int64)
    return Listing(
        name,
        galaxies,
        np.array(list(pairs.values()), np.int64),
        galaxies.astype(float),
        np.full(galaxies.size, dec),
    )


def links_of(membership: Membership, name: str) -> dict[str, str]:
    (given,) = membership.parents(name)
    return {
        row["child"]["catalogue_id"]: row["parent"]["catalogue_id"]
        for row in given.links.to_pylist()
    }


class TestMembership:
    """A galaxy takes the group of the first catalogue that lists it."""

    @pytest.fixture
    def membership(self) -> Membership:
        return Membership(
            (
                lambda: listing("a", {1: 1, 2: 1, 3: 3}),
                lambda: listing("b", {1: 9, 3: 7, 4: 7, 5: 5}, dec=10.0),
                lambda: listing("c", {6: 1, 8: 8, 22: 20, 21: 20}),
            )
        )

    def test_the_first_listing_wins(self, membership):
        assert links_of(membership, "a") == {"1": "1", "2": "1"}
        assert links_of(membership, "c") == {"6": "1", "21": "20", "22": "20"}

    def test_a_galaxy_alone_in_the_first_listing_stays_alone(self, membership):
        # "a" has 3 alone, so group 7 of "b" holds only galaxy 4.
        assert links_of(membership, "b") == {}
        assert membership.minted().tolist() == [1, 20]

    def test_a_group_stages_at_its_dominant_galaxy(self, membership):
        ra, dec = membership.staging(np.array([1, 20, 7]))
        # Group 1 at galaxy 1, group 20 at its smallest member; 7 does not mint.
        assert ra[:2].tolist() == [1.0, 21.0]
        assert dec[:2].tolist() == [0.0, 0.0]
        assert np.isnan(ra[2])

    def test_the_child_is_a_pgc_number(self, membership):
        (given,) = membership.parents("a")
        row = given.links.to_pylist()[0]
        assert (row["child"]["catalogue"], row["child"]["release"]) == ("pgc", "leda")
        assert (row["parent"]["catalogue"], row["parent"]["release"]) == GROUP_KEY

    def test_each_link_has_its_child_s_place(self):
        speeds = listing("b", {1: 1, 2: 1})._replace(velocity=np.array([3000.0, 0.0]))
        membership = Membership((lambda: listing("a", {1: 1, 3: 1}), lambda: speeds))
        (given,) = membership.parents("b")
        assert given.places is not None
        assert given.places["ra"].to_pylist() == [2.0]
        assert given.places["z"].to_pylist() == [0.0]
        (first,) = membership.parents("a")
        assert first.places is not None
        assert first.places["ra"].to_pylist() == [1.0, 3.0]
        assert np.isnan(first.places["z"].to_numpy()).all()

    def test_the_milky_way_s_group_is_the_local_group(self, tmp_path):
        write_gz(
            tmp_path / "table3.dat.gz",
            [kt17_galaxy(17223, tully.KT17_MILKY_WAY_GROUP), kt17_galaxy(2557, 2557)],
        )
        found = tully.kt17_listing(tmp_path)
        assert found.groups.tolist() == [int(LOCAL_GROUP[2])] * 2

    def test_the_local_group_counts_the_milky_way_s_group(self, tmp_path):
        write_gz(
            tmp_path / "table2.dat.gz",
            [
                kt17_group(2557, 30, 121.2, -21.6, -122),
                kt17_group(tully.KT17_MILKY_WAY_GROUP, 16, 0.0, 0.0, 0),
            ],
        )
        (group,) = tully.read_kt17_groups(tmp_path)
        assert (group.pgc, group.members) == (2557, 46)

    def test_the_local_group_is_at_the_centre_of_its_two_groups(self, tmp_path):
        # Two parts of equal luminosity, 0.9 and 0.1 Mpc away, 90° apart.
        write_gz(
            tmp_path / "table2.dat.gz",
            [
                kt17_group(2557, 30, 90.0, 0.0, -122, mpc=0.9),
                kt17_group(tully.KT17_MILKY_WAY_GROUP, 16, 0.0, 0.0, 0, mpc=0.1),
            ],
        )
        (group,) = tully.read_kt17_groups(tmp_path)
        lon = math.degrees(math.atan2(0.9, 0.1))
        ra, dec = tully.icrs(np.array([lon]), np.array([0.0]), "galactic")
        assert (group.ra, group.dec) == (pytest.approx(ra[0]), pytest.approx(dec[0]))


# Galaxy n is SIMBAD object 1000 + n; galaxy 4 has no object.
SIMBAD_GROUPS = {
    1: [1, 2, 3, 4],
    10: [10, 11, 12, 13],
    20: [20, 21],
    30: [30, 31, 32],
    40: [40, 41],
}
SIMBAD_HIERARCHY = (
    (1001, 50),
    (1002, 50),
    # Half of group 10 is no majority.
    (1010, 60),
    (1011, 60),
    # Object 70 holds groups 20 and 30: it is group 30's.
    (1020, 70),
    (1021, 70),
    (1030, 70),
    (1031, 70),
    (1032, 70),
    # Two objects tie for group 40.
    (1040, 80),
    (1041, 80),
    (1040, 81),
    (1041, 81),
)


class TestSimbadGroups:
    """A group takes the SIMBAD group that holds most of its galaxies and
    whose galaxies are mostly the group's."""

    def test_simbad_groups(self):
        pairs = {pgc: group for group, pgcs in SIMBAD_GROUPS.items() for pgc in pgcs}
        hierarchy = np.array(SIMBAD_HIERARCHY)
        asked = []

        def parents(oids):
            asked.append(oids)
            found = hierarchy[np.isin(hierarchy[:, 0], oids)]
            return found[:, 0], found[:, 1]

        pgc = np.array([n for n in pairs if n != 4])
        idents = Idents.of(
            spelling(pa.array([], pa.string())),
            np.zeros(0, np.int64),
            pgc + 1000,
            pgc,
            no_idents().basic,
            np.zeros(0, np.int64),
        )
        membership = Membership((lambda: listing("a", pairs),), parents)
        found = membership.simbad_groups(idents, np.array([1, 10, 20, 30, 40, 99]))
        assert found.tolist() == [50, 0, 0, 70, 0, 0]
        # The hierarchy is read once.
        membership.simbad_groups(idents, np.array([1]))
        assert len(asked) == 1

    def test_no_hierarchy(self):
        membership = Membership((lambda: listing("a", {1: 1, 2: 1}),))
        assert membership.simbad_groups(fake_idents(), np.array([1])).tolist() == [0]

    def test_names(self):
        membership = Membership(())
        # No object has PGC 4 or 5. The galaxy catalogues name PGC 5 and 2555.
        membership.set_names(np.array([5, 2555]), ["UGC 6767", "PGC 2555"])
        keys = np.array([2557, 4, 5, 2555])
        assert membership.names(fake_idents(), keys, rows.GROUP) == [
            "M 31 Group",
            "LEDA 4 Group",
            "UGC 6767 Group",
            "NGC 221 Group",
        ]
        assert membership.names(fake_idents(), keys[:2], rows.ASSOCIATION) == [
            "M 31 Association",
            "LEDA 4 Association",
        ]

    @pytest.mark.parametrize(
        ("identifier", "expected"),
        [
            ("M  81", "M 81 Group"),
            ("NGC 4697", "NGC 4697 Group"),
            ("IC 342", "IC 342 Group"),
            ("UGC 12345", "UGC 12345 Group"),
            ("ESO 123-45", "ESO 123-45 Group"),
            ("MCG+01-02-003", "MCG+01-02-003 Group"),
            ("CGCG 123-456", "CGCG 123-456 Group"),
            ("Z 389-67", "Z 389-67 Group"),
            ("PGC 4", "LEDA 4 Group"),
            ("PGC0001234", "LEDA 1234 Group"),
            ("LEDA 1254694", "LEDA 1254694 Group"),
            ("NAME Leo Triplet", "Leo Triplet Group"),
            ("2MASX J03102955+0421564", None),
            ("SDSS J090033.86+004536.5", None),
            ("WISEA J101112.12+101112.1", None),
            ("NVSS J130919-013720", None),
            ("GALEXASC J000001.00+000001.0", None),
            ("6dF J0000010-000001", None),
            ("UGCA 86", "UGCA 86 Group"),
            ("Mrk 421", "Mrk 421 Group"),
            ("MRSS 123-456789", None),
            (None, None),
        ],
    )
    def test_only_a_common_or_major_catalogue_name_names_a_group(
        self, identifier, expected
    ):
        assert rows.group_name([identifier]) == expected

    def test_a_major_catalogue_name_comes_before_the_pgc_number(self):
        names = ["LEDA 36796", "2MASX J11500000+0000000", "UGC 6767"]
        assert rows.group_name(names) == "UGC 6767 Group"
        assert rows.group_name(names[:2]) == "LEDA 36796 Group"
        assert rows.group_name(names[1:2]) is None


class TestGroupReaders:
    """The groups of Kourkchi & Tully 2017 and Tully 2015."""

    def test_kourkchi_tully_2017(self, tmp_path):
        write_gz(
            tmp_path / "table2.dat.gz",
            [kt17_group(41220, 714, 283.7778, 74.4911, 1336)],
        )
        (group,) = tully.read_kt17_groups(tmp_path)
        assert group.members == 714
        # The Galactic centre of the Virgo cluster is near M 87.
        assert (group.ra, group.dec) == (
            pytest.approx(187.7, abs=0.1),
            pytest.approx(12.4, abs=0.1),
        )
        assert group.velocity == 1336
        assert group.dispersion == 120
        assert group.mass == pytest.approx(10**12.5)
        assert group.radius == pytest.approx(0.512)

    def test_tully_2015_takes_its_galaxies_median_redshift(self, tmp_path):
        # A member's heliocentric velocity far off, as NGC 6051's, moves nothing.
        write_gz(
            tmp_path / "table3.dat.gz",
            [
                t15_group(44715, 100001, 3, 89.6, 8.1),
                t15_group(500, 100002, 2, 60.0, 10.0),
            ],
        )
        write_gz(
            tmp_path / "table5.dat.gz",
            [
                t15_galaxy(44715, 100001, 44715, 37670),
                t15_galaxy(44628, 100001, 44715, 7000),
                t15_galaxy(44700, 100001, 44715, 7100),
                t15_galaxy(500, 100002, 500, 9000),
                t15_galaxy(501, 100002, 500, 9100),
            ],
        )
        given = {44715: 0.02, 44628: 0.03, 44700: 0.025}

        def redshift_of(pgc):
            return np.array([given.get(p, np.nan) for p in pgc.tolist()])

        first, second = tully.read_t15_groups(redshift_of, tmp_path)
        assert first.frame == CMB
        assert first.velocity == pytest.approx(0.025 * C)
        assert first.mass == pytest.approx(1.71e13)
        assert first.radius == pytest.approx(0.271)
        # No galaxy has a redshift: table 3's velocity, unadjusted.
        assert second.frame == CMB
        assert second.velocity == pytest.approx(tully.unadjusted(np.array([6500.0]))[0])
        found = tully.t15_listing(tmp_path)
        assert found.groups.tolist() == [44715, 44715, 44715, 500, 500]
        assert found.velocity is not None
        assert found.velocity.tolist() == [37670, 7000, 7100, 9000, 9100]

    def test_a_group_of_one_galaxy_has_no_dispersion(self, tmp_path):
        # KT17 lists one galaxy of group 100, another catalogue a second.
        write_gz(tmp_path / "table2.dat.gz", [kt17_group(100, 1, 100.0, 40.0, 3050)])
        membership = Membership(
            (lambda: listing(tully.KT17_NAME, {100: 100, 101: 100}),)
        )
        catalogue = tully.kourkchi_tully_2017(membership, tmp_path)
        (table,) = catalogue.batches(fake_idents())
        assert table["member_count"].to_pylist() == [1]
        assert table["velocity_dispersion"].to_pylist() == [None]
        assert table["radius"].to_pylist() == pytest.approx([5.12e5])
        assert table["radius_definition"].to_pylist() == [SECOND_TURNAROUND]


def test_a_galaxy_row_takes_the_pgc_number_it_claims_else_its_link_gives():
    idents = Idents.of(
        spelling(pa.array([], pa.string())),
        np.zeros(0, np.int64),
        np.array([1100, 1101, 1300]),
        np.array([100, 101, 300]),
        pa.table(
            {
                "oid": pa.array([], pa.int64()),
                "main_id": pa.array([], pa.string()),
                "otype": pa.array([], pa.string()),
                "ra": pa.array([], pa.float64()),
                "dec": pa.array([], pa.float64()),
            }
        ),
        np.zeros(0, np.int64),
    )

    def ids(*given):
        return [
            dict(zip(CROSS_ID.names, (catalogue, release, str(value))))
            for catalogue, release, value in given
        ] or None

    oid, pgc = ("simbad", "oid"), ("pgc", "leda")
    table = pa.table(
        {
            "claims": pa.array(
                [ids((*pgc, 7)), None, None, None, None], pa.list_(CROSS_ID)
            ),
            "links": pa.array(
                [
                    ids((*oid, 1100)),
                    ids((*oid, 1101)),
                    ids((*oid, 1100), (*oid, 1300)),
                    ids((*oid, 9999)),
                    None,
                ],
                pa.list_(CROSS_ID),
            ),
        }
    )
    # Two objects, or an object with no PGC number, give none.
    assert galaxy_ingest._pgc_numbers(table, idents).tolist() == [7, 101, 0, 0, 0]


def test_a_galaxy_s_name_is_that_of_the_first_catalogue_that_names_it(tmp_path):
    for name, ned in (("first", "UGC 06767"), ("second", "NGC 0001")):
        (tmp_path / name).mkdir()
        write_gz(
            tmp_path / name / "hecate.dat.gz",
            [
                hecate_line(300, 1.0, 2.0, 1000.0, ned=ned),
                hecate_line(301, 3.0, 2.0, 1000.0),
            ],
        )
    found = [Hecate(tmp_path / "first"), Hecate(tmp_path / "second")]
    idents = no_idents()
    pgc, names = galaxy_ingest.galaxy_names(
        found,
        [c.batches(idents) for c in found],
        {c.families: idents for c in found},
    )
    assert (pgc.tolist(), names) == ([300, 301], ["UGC 6767", "PGC 301"])


def ingest_groups(
    root, backup, directories, idents, items=(), simbad_parents=None
) -> tuple:
    """Ingest the catalogues of `directories` (`TestOneGroupId`). Gives the
    catalogues, the rows by ID of Metadata, Galaxy group and Redshift, and the
    rows of the Wikidata items."""
    membership = Membership(
        (
            lambda: tully.kt17_listing(directories["kt17"]),
            lambda: tully.t15_listing(directories["t15"]),
            lambda: cosmicflows.listing(directories["cf4"]),
        ),
        simbad_parents,
    )
    catalogues = (
        Hecate(directories["hecate"]),
        Cosmicflows4(directories["cf4"]),
        tully.kourkchi_tully_2017(membership, directories["kt17"]),
        tully.tully_2015(membership, directories["t15"]),
        cosmicflows.cosmicflows_4_groups(membership, directories["cf4"]),
    )
    prepared = galaxy_ingest.prepare(
        catalogues, list(items), lambda families, names: idents, galaxies={}
    )
    with IngestRun.start(root, backup) as run:
        run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
        tree = galaxy_ingest.add_passes(run, True, prepared)
        tree.flow = lambda: NO_FLOW
        run.commit()
    meta = {row["id"]: row for row in table_rows(root, METADATA.slug).to_pylist()}
    groups = {row["id"]: row for row in table_rows(root, GALAXY_GROUP.slug).to_pylist()}
    redshift = {row["id"]: row for row in table_rows(root, REDSHIFT.slug).to_pylist()}
    return catalogues, meta, groups, redshift, prepared.items


class TestOneGroupId:
    """One key in the three catalogues gives one group, and each galaxy takes
    the group of the first catalogue that lists it."""

    @pytest.fixture
    def directories(self, tmp_path: Path) -> dict[str, Path]:
        found = {}
        for name in ("hecate", "kt17", "t15", "cf4"):
            found[name] = tmp_path / name
            found[name].mkdir()
        galaxies = {100: 3000, 101: 3100, 102: 3200, 300: 9000, 301: 9100, 500: 20000}
        write_gz(
            found["hecate"] / "hecate.dat.gz",
            [
                # HECATE names PGC 300.
                hecate_line(
                    pgc, 10.0 * at, 5.0, velocity, ned="UGC 06767" if pgc == 300 else ""
                )
                for at, (pgc, velocity) in enumerate(galaxies.items())
            ],
        )
        write_gz(
            found["kt17"] / "table2.dat.gz",
            [
                kt17_group(100, 2, 100.0, 40.0, 3050),
                kt17_group(102, 1, 110.0, 40.0, 3200),
            ],
        )
        write_gz(
            found["kt17"] / "table3.dat.gz",
            [
                kt17_galaxy(100, 100, 0.0),
                kt17_galaxy(101, 100, 10.0),
                kt17_galaxy(102, 102, 20.0),
            ],
        )
        write_gz(
            found["t15"] / "table3.dat.gz",
            [
                t15_group(100, 100001, 2, 50.0, 10.0),
                t15_group(300, 100002, 3, 60.0, 10.0),
            ],
        )
        write_gz(
            found["t15"] / "table5.dat.gz",
            [
                t15_galaxy(100, 100001, 100, 3000),
                t15_galaxy(101, 100001, 100, 3100),
                t15_galaxy(102, 100002, 300, 3200),
                t15_galaxy(300, 100002, 300, 9000),
                t15_galaxy(301, 100002, 300, 9100),
            ],
        )
        write_gz(
            found["cf4"] / "table2.dat.gz",
            [
                cf4_galaxy(100, 100, 3200, 33.0, 0.4, {}, (0.0, 5.0)),
                cf4_galaxy(401, 400, 20500, 36.0, 0.4, {}, (70.0, 5.0)),
                cf4_galaxy(500, 400, 20100, 36.1, 0.4, {}, (50.0, 5.0)),
            ],
        )
        write_gz(
            found["cf4"] / "table4.dat.gz",
            [
                cf4_group_line(100, 33.0, 0.05, 3200, 1.0, 5.0),
                cf4_group_line(400, 36.05, 0.3, 20300, 60.0, 5.0),
            ],
        )
        return found

    @pytest.fixture
    def ingested(self, root, backup, directories):
        return ingest_groups(root, backup, directories, no_idents())

    def test_one_key_is_one_group(self, root, ingested):
        catalogues, _, groups, *_ = ingested
        kt17, t15, cf4 = (c.source for c in catalogues[2:])
        group = id_of(root, kt17, 100)
        assert id_of(root, t15, 100) == group
        assert id_of(root, cf4, 100) == group
        row = groups[group]
        # KT17 gives the centre, velocity and count; Cosmicflows-4 the distance.
        assert row["centre_source"] == KOURKCHI_TULLY_2017
        assert row["member_count"] == 2
        assert row["z"] == pytest.approx(3050 / C)
        assert row["group_distance_source"] == COSMICFLOWS_4_GROUPS
        assert row["distance_modulus"] == pytest.approx(33.0)
        assert sorted(groups) == sorted(
            {group, id_of(root, t15, 300), id_of(root, cf4, 400)}
        )
        assert groups[id_of(root, t15, 300)]["centre_source"] == TULLY_2015
        # T15 group 300 is at the median CMB z of its table 5 galaxies, as
        # HECATE gives them.
        cmb = cosmology.cmb_redshift(
            np.array([3200, 9000, 9100]) / C,
            np.array([20.0, 30.0, 40.0]),
            np.array([5.0, 5.0, 5.0]),
        )
        assert groups[id_of(root, t15, 300)]["z"] == pytest.approx(np.median(cmb))
        assert groups[id_of(root, t15, 300)]["z_frame"] == CMB

    def test_members_follow_the_first_catalogue(self, root, ingested):
        catalogues, meta, groups, *_ = ingested
        hecate = catalogues[0].source
        kt17, t15, cf4 = (c.source for c in catalogues[2:])
        galaxy = {pgc: id_of(root, hecate, pgc) for pgc in (100, 101, 102, 300, 301)}
        assert meta[galaxy[100]]["parent"] == id_of(root, kt17, 100)
        assert meta[galaxy[101]]["parent"] == id_of(root, kt17, 100)
        # KT17 has 102 alone, so it takes no group of T15.
        assert meta[galaxy[102]]["parent"] is None
        assert meta[galaxy[300]]["parent"] == id_of(root, t15, 300)
        # 401 is a galaxy of Cosmicflows-4 only.
        cf4_galaxy_id = id_of(root, catalogues[1].source, 401)
        assert meta[cf4_galaxy_id]["parent"] == id_of(root, cf4, 400)
        assert sorted(groups[id_of(root, kt17, 100)]["members"]) == sorted(
            [galaxy[100], galaxy[101]]
        )

    def test_a_group_is_named_after_its_dominant_galaxy(self, root, ingested):
        catalogues, meta, *_ = ingested
        kt17, t15 = (c.source for c in catalogues[2:4])
        # No SIMBAD object has these PGC numbers.
        assert meta[id_of(root, kt17, 100)]["name"] == "LEDA 100 Group"
        assert meta[id_of(root, t15, 300)]["name"] == "UGC 6767 Group"

    def test_a_group_takes_its_simbad_object_and_item(self, root, backup, directories):
        idents = Idents.of(
            spelling(pa.array(["NAME Test Group", "NGC 1"])),
            np.array([5000, 1100]),
            np.array([1100, 1101, 1300, 1301]),
            np.array([100, 101, 300, 301]),
            pa.table(
                {
                    "oid": pa.array([1100, 5000], pa.int64()),
                    "main_id": ["NGC 1", "NAME Test Group"],
                    "otype": ["G", "GrG"],
                    "ra": pa.array([None, None], pa.float64()),
                    "dec": pa.array([None, None], pa.float64()),
                }
            ),
            np.zeros(0, np.int64),
        )
        hierarchy = np.array([[1100, 5000], [1101, 5000]])

        def parents(oids):
            found = hierarchy[np.isin(hierarchy[:, 0], oids)]
            return found[:, 0], found[:, 1]

        catalogues, meta, _, _, items = ingest_groups(
            root,
            backup,
            directories,
            idents,
            [SimbadItem("Q1", "NAME Test Group", "Test Group", None, 3)],
            parents,
        )
        kt17, t15 = (c.source for c in catalogues[2:4])
        group = meta[id_of(root, kt17, 100)]
        assert group["name"] == "NGC 1 Group"
        held = {(x["catalogue"], x["catalogue_id"]) for x in group["cross_ids"]}
        assert ("simbad", "5000") in held
        # SIMBAD gives its group no place, so the item stages at the group's
        # row, at its dominant galaxy.
        (item,) = items.to_pylist()
        assert item["claims"][0]["catalogue_id"] == "5000"
        assert (item["match_ra"], item["name"]) == (0.0, "Test Group")
        # SIMBAD's group holds no galaxy of group 300.
        assert meta[id_of(root, t15, 300)]["name"] == "UGC 6767 Group"

    def test_a_member_takes_the_group_distance(self, root, ingested):
        catalogues, _, groups, redshift, _ = ingested
        galaxy = redshift[id_of(root, catalogues[0].source, 101)]
        group = groups[id_of(root, catalogues[2].source, 100)]
        assert galaxy["adopted_method"] == "group"
        assert galaxy["adopted_distance"] == pytest.approx(group["adopted_distance"])
        assert not math.isnan(galaxy["adopted_distance_error"])
