from dataclasses import dataclass, replace

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars.compact_masses import WATCHDOG_CATALOGUE
from space_map_data.extrasolar.clusters.rows import cloud_links
from space_map_data.extrasolar.engine import ExtensionResult, IngestRun, Source
from space_map_data.extrasolar.galaxies import cosmology, distance
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.flow import FlowModel
from space_map_data.extrasolar.galaxies.tree import (
    HELIOCENTRIC,
    GalaxyTreeExtension,
    Parents,
    parent_links,
    place_children,
)
from space_map_data.extrasolar.pulsars.ingest import ATNF
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    GALAXY_GROUP,
    GALAXY_GROUP_TABLE,
    METADATA,
    POPULATION,
    POPULATION_TABLE,
    REDSHIFT,
    REDSHIFT_TABLE,
    TableDef,
)
from tests.extrasolar.conftest import (
    CLAIMS,
    GAIA,
    META,
    POINT,
    centre,
    claim,
    gaia_rows,
    id_of,
    offset,
    table_rows,
)
from tests.extrasolar.test_galaxy_sources import fake_idents

GAL = Source("gal", "gal", "1", home=REDSHIFT_TABLE)
GRP = Source("grp", "pgc-group", "1pgc", home=GALAXY_GROUP_TABLE)
CL = Source("cl", "cl", "1", home=POPULATION_TABLE)
NO_FLOW = FlowModel(np.zeros((3, 5, 5, 5)), 10.0)
RA, DEC = centre(4_000_123)
# The galaxy of the Sun in these tests.
HOME = (GAL.catalogue, GAL.release, "mw")


def fed(table: TableDef, sources: tuple[str, ...], groups: tuple[str, ...]) -> TableDef:
    """`table` with `sources` feeding `groups` and no other source."""
    return replace(
        table,
        groups=tuple(
            replace(g, sources=sources if g.name in groups else (), demoted=())
            for g in table.groups
        ),
    )


T_REDSHIFT = fed(
    REDSHIFT, ("gal",), ("position", "redshift", "measured_distance", "w1", "v")
)
T_POPULATION = fed(
    POPULATION,
    ("cl", "ucc"),
    ("position", "distance", "brightness", "member_brightness"),
)
T_GROUP = fed(
    GALAXY_GROUP, ("grp",), ("centre", "redshift", "group_distance", "member_count")
)
TABLES = (POINT, T_REDSHIFT, T_POPULATION, T_GROUP)


def modulus(mpc: float) -> float:
    return 5 * np.log10(mpc) + 25


def place(at: int) -> tuple[float, float]:
    """A place 10′ apart for each number."""
    return offset(RA, DEC, 600.0 * at, 90.0)


def galaxies(rows: list[dict]) -> pa.Table:
    """Galaxy rows: id; optional z (heliocentric), modulus, error, method,
    claims, W1 and V."""
    places = [place(i) for i in range(len(rows))]
    return pa.table(
        {
            "catalogue_id": [r["id"] for r in rows],
            "mint": [True] * len(rows),
            "match_ra": [p[0] for p in places],
            "match_dec": [p[1] for p in places],
            "claims": pa.array([r.get("claims") for r in rows], CLAIMS),
            "ra": [p[0] for p in places],
            "dec": [p[1] for p in places],
            "z": pa.array([r.get("z") for r in rows], pa.float64()),
            "z_error": pa.array([r.get("z") and 1e-5 for r in rows], pa.float32()),
            "z_frame": [r.get("frame", "heliocentric") for r in rows],
            "z_technique": ["spectroscopic"] * len(rows),
            "distance_modulus": pa.array(
                [r.get("modulus") for r in rows], pa.float32()
            ),
            "distance_modulus_error": pa.array(
                [r.get("error") for r in rows], pa.float32()
            ),
            "measured_distance_method": [r.get("method") for r in rows],
            "measured_distance_reference": pa.nulls(len(rows), pa.string()),
            "w1_mag": pa.array([r.get("w1") for r in rows], pa.float32()),
            "w1_mag_error": pa.nulls(len(rows), pa.float32()),
            "w1_partial": pa.array([False] * len(rows)),
            "v_mag": pa.array([r.get("v") for r in rows], pa.float32()),
            "v_mag_error": pa.nulls(len(rows), pa.float32()),
        }
    )


def groups(rows: list[dict]) -> pa.Table:
    """Group rows: id; optional modulus, error, z, member count."""
    places = [place(20 + i) for i in range(len(rows))]
    return pa.table(
        {
            "catalogue_id": [r["id"] for r in rows],
            "mint": [True] * len(rows),
            "match_ra": [p[0] for p in places],
            "match_dec": [p[1] for p in places],
            "ra": [p[0] for p in places],
            "dec": [p[1] for p in places],
            "z": pa.array([r.get("z") for r in rows], pa.float64()),
            "z_error": pa.array([None] * len(rows), pa.float32()),
            "z_frame": ["cmb"] * len(rows),
            "distance_modulus": pa.array(
                [r.get("modulus") for r in rows], pa.float32()
            ),
            "distance_modulus_error": pa.array(
                [r.get("error") for r in rows], pa.float32()
            ),
            "member_count": pa.array([r.get("count") for r in rows], pa.int32()),
        }
    )


def clusters(rows: list[dict]) -> pa.Table:
    """Star cluster rows: id; optional distance and error in pc, integrated
    V and G."""
    places = [place(40 + i) for i in range(len(rows))]
    return pa.table(
        {
            "catalogue_id": [r["id"] for r in rows],
            "mint": [True] * len(rows),
            "match_ra": [p[0] for p in places],
            "match_dec": [p[1] for p in places],
            "ra": [p[0] for p in places],
            "dec": [p[1] for p in places],
            "distance": pa.array([r.get("distance") for r in rows], pa.float64()),
            "distance_error": pa.array([r.get("error") for r in rows], pa.float64()),
            "distance_method": [r.get("method", "isochrone") for r in rows],
            "integrated_v_mag": pa.array([r.get("v") for r in rows], pa.float32()),
            "integrated_g_mag": pa.array([r.get("g") for r in rows], pa.float32()),
        }
    )


def links(child: Source, parent: Source, pairs: list[tuple[str, str]]) -> pa.Table:
    return parent_links(
        (child.catalogue, child.release),
        [c for c, _ in pairs],
        (parent.catalogue, parent.release),
        [p for _, p in pairs],
    )


@dataclass
class FakeSystems:
    roots: dict[int, int]

    def root(self, id_: int) -> int:
        return self.roots.get(id_, 0)

    def rows(self, roots: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        ids = np.array([i for i, r in self.roots.items() if r in roots], np.int64)
        return ids, np.array([self.roots[i] for i in ids.tolist()], np.int64)


@dataclass
class SystemPatch:
    """An extension that sets Metadata `system`, as the star systems do."""

    systems: dict[int, int]
    name: str = "systems"
    sources: tuple[str, ...] = ("gaia",)

    def build(self, registry, ids, ingest, complete) -> ExtensionResult:
        rows = pa.table(
            {
                "id": pa.array(list(self.systems), pa.int64()),
                "system": pa.array(list(self.systems.values()), pa.int64()),
            }
        )
        return ExtensionResult({}, {}, "id", {}, "", patches={METADATA.slug: rows})


@pytest.fixture
def run_tree(root, backup):
    def run(
        passes: list[tuple[Source, pa.Table]],
        parents: list[Parents],
        systems: FakeSystems | None = None,
        before: tuple = (),
    ):
        with IngestRun.start(root, backup, TABLES, META) as current:
            for source, table in passes:
                current.add(source, [table])
            for extension in before:
                current.extend(extension)
            tree = GalaxyTreeExtension(
                tuple(source for source, _ in passes if source.catalogue != "gaia"),
                parents,
                systems,
                HOME,
                {"dropped": 3, "kept as stars": 5},
                flow=lambda: NO_FLOW,
            )
            current.extend(tree)
            return current.commit()

    return run


def row_of(root, slug: str, id_: int) -> dict:
    rows = table_rows(root, slug).to_pylist()
    (found,) = [r for r in rows if r["id"] == id_]
    return found


def parent_of(root, id_: int) -> int | None:
    return row_of(root, METADATA.slug, id_)["parent"]


class TestParents:
    """Satellite → host → group, members and the group's distance."""

    @pytest.fixture
    def built(self, root, run_tree):
        gal = galaxies(
            [
                {"id": "host", "z": 0.002},
                {"id": "satellite", "z": 0.0021},
                {
                    "id": "member",
                    "modulus": modulus(10.2),
                    "error": 0.02,
                    "method": "trgb",
                },
                {"id": "field", "z": 0.01},
            ]
        )
        grp = groups([{"id": "1", "modulus": modulus(10.0), "error": 0.05}])
        result = run_tree(
            [(GAL, gal), (GRP, grp)],
            [
                Parents("hosts", links(GAL, GAL, [("satellite", "host")])),
                Parents("groups", links(GAL, GRP, [("host", "1"), ("member", "1")])),
            ],
        )
        ids = {
            name: id_of(root, GAL, name)
            for name in ("host", "satellite", "member", "field")
        }
        return result, ids, id_of(root, GRP, "1")

    def test_parents(self, root, built):
        _, ids, group = built
        assert parent_of(root, ids["satellite"]) == ids["host"]
        assert parent_of(root, ids["host"]) == group
        assert parent_of(root, ids["member"]) == group
        assert parent_of(root, ids["field"]) is None
        assert parent_of(root, group) is None

    def test_a_group_lists_the_satellites_of_its_members(self, root, built):
        _, ids, group = built
        found = row_of(root, GALAXY_GROUP.slug, group)["members"]
        assert found == sorted([ids["host"], ids["member"], ids["satellite"]])
        host = row_of(root, REDSHIFT.slug, ids["host"])
        assert host["members"] == [ids["satellite"]]
        assert row_of(root, REDSHIFT.slug, ids["member"])["members"] is None

    def test_the_group_distance_goes_down_to_its_galaxies(self, root, built):
        _, ids, group = built
        g = row_of(root, GALAXY_GROUP.slug, group)
        assert g["adopted_method"] == distance.GROUP
        assert g["adopted_distance"] == pytest.approx(10e6, rel=0.01)
        assert "light_travel_time" not in g
        for name in ("host", "satellite"):
            row = row_of(root, REDSHIFT.slug, ids[name])
            assert row["adopted_method"] == distance.GROUP
            assert row["adopted_distance"] == g["adopted_distance"]
        member = row_of(root, REDSHIFT.slug, ids["member"])
        assert member["adopted_method"] == "trgb"
        assert member["adopted_distance"] == pytest.approx(10.2e6, rel=0.01)

    def test_a_field_galaxy_takes_its_redshift(self, root, built):
        _, ids, _ = built
        row = row_of(root, REDSHIFT.slug, ids["field"])
        assert row["adopted_method"] == distance.REDSHIFT
        ra, dec = place(3)
        z_cmb = cosmology.cmb_redshift(
            np.array([0.01]), np.array([ra]), np.array([dec])
        )
        expected = cosmology.comoving(z_cmb)[0] * 1e6
        assert row["adopted_distance"] == pytest.approx(expected, rel=1e-3)
        assert row["light_travel_time"] > 0

    def test_report(self, built):
        result, _, _ = built
        assert "Gaia rows at galaxy centres" in result.report
        tree = result.entry["extensions"]["galaxy tree"]
        assert tree["parent links"] == 3
        assert tree["nuclei dropped"] == 3


class TestSmallGroup:
    def test_a_group_of_one_gives_no_candidate(self, root, run_tree):
        gal = galaxies([{"id": "a", "z": 0.01}])
        grp = groups([{"id": "1", "modulus": modulus(30.0), "error": 0.05}])
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [Parents("groups", links(GAL, GRP, [("a", "1")]))],
        )
        row = row_of(root, REDSHIFT.slug, id_of(root, GAL, "a"))
        assert row["adopted_method"] == distance.REDSHIFT

    def test_the_catalogue_count_makes_a_group(self, root, run_tree):
        gal = galaxies([{"id": "a", "z": 0.01}])
        grp = groups([{"id": "1", "modulus": modulus(30.0), "error": 0.05, "count": 5}])
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [Parents("groups", links(GAL, GRP, [("a", "1")]))],
        )
        row = row_of(root, REDSHIFT.slug, id_of(root, GAL, "a"))
        assert row["adopted_method"] == distance.GROUP


class TestHomeGroup:
    """The group above the galaxy of the Sun gives its members no distance."""

    def test_a_satellite_keeps_its_own_distance(self, root, run_tree):
        gal = galaxies(
            [
                {"id": "mw"},
                {
                    "id": "m31",
                    "modulus": modulus(0.78),
                    "error": 0.05,
                    "method": "trgb",
                },
                {"id": "sat", "modulus": modulus(0.8), "error": 0.2, "method": "trgb"},
            ]
        )
        grp = groups([{"id": "lg", "modulus": modulus(0.6), "error": 0.01}])
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [
                Parents("hosts", links(GAL, GAL, [("sat", "m31")])),
                Parents("groups", links(GAL, GRP, [("mw", "lg"), ("m31", "lg")])),
            ],
        )
        sat = row_of(root, REDSHIFT.slug, id_of(root, GAL, "sat"))
        assert sat["adopted_method"] == "trgb"
        assert parent_of(root, id_of(root, GAL, "m31")) == id_of(root, GRP, "lg")

    def test_the_group_is_at_the_centre_of_its_galaxies(self, root, run_tree):
        # 100 times farther and 10 mag fainter: the two have one luminosity.
        gal = galaxies(
            [
                {"id": "mw", "modulus": modulus(0.01), "error": 0.1, "w1": -5.0},
                {"id": "m31", "modulus": modulus(1.0), "error": 0.1, "w1": 5.0},
                # No magnitude: no weight.
                {"id": "sat", "modulus": modulus(3.0), "error": 0.1},
                {"id": "far", "modulus": modulus(9.0), "error": 0.1, "w1": 5.0},
            ]
        )
        grp = groups(
            [
                {"id": "lg", "modulus": modulus(0.9), "error": 0.01},
                {"id": "other", "modulus": modulus(9.0), "error": 0.01},
            ]
        )
        result = run_tree(
            [(GAL, gal), (GRP, grp)],
            [
                Parents("hosts", links(GAL, GAL, [("sat", "m31")])),
                Parents(
                    "groups",
                    links(GAL, GRP, [("mw", "lg"), ("m31", "lg"), ("far", "other")]),
                ),
            ],
        )
        group = row_of(root, GALAXY_GROUP.slug, id_of(root, GRP, "lg"))
        assert group["adopted_method"] == distance.MEMBERS
        # The two are 10′ apart on the sky.
        assert group["adopted_distance"] == pytest.approx(0.505e6, rel=1e-3)
        one = 1e6 * np.log(10) / 5 * 0.1
        assert group["adopted_distance_error"] == pytest.approx(
            np.hypot(0.5 * one, 0.5 * 0.01 * one), rel=1e-3
        )
        other = row_of(root, GALAXY_GROUP.slug, id_of(root, GRP, "other"))
        assert other["adopted_method"] == distance.GROUP
        assert "holds the Sun" in result.report

    def test_the_group_has_no_distance_when_no_galaxy_has_a_weight(
        self, root, run_tree
    ):
        # No galaxy has a magnitude. The catalogue's distance is not a fallback.
        gal = galaxies(
            [{"id": "mw"}, {"id": "m31", "modulus": modulus(0.78), "error": 0.05}]
        )
        grp = groups([{"id": "lg", "modulus": modulus(0.6), "error": 0.01}])
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [Parents("groups", links(GAL, GRP, [("mw", "lg"), ("m31", "lg")]))],
        )
        group = row_of(root, GALAXY_GROUP.slug, id_of(root, GRP, "lg"))
        assert group["adopted_distance"] is None
        assert group["adopted_method"] is None

    def test_a_group_with_no_member_is_counted(self, root, run_tree):
        gal = galaxies([{"id": "a", "z": 0.01}])
        grp = groups([{"id": "full"}, {"id": "empty"}])
        result = run_tree(
            [(GAL, gal), (GRP, grp)],
            [Parents("groups", links(GAL, GRP, [("a", "full")]))],
        )
        counts = result.entry["extensions"]["galaxy tree"]
        assert counts["galaxy-group rows without members"] == 1


class TestClusters:
    """A star cluster with no distance of its own takes its host's, unless the
    host holds the Sun."""

    def test_host_distance(self, root, run_tree):
        gal = galaxies(
            [{"id": "lmc", "modulus": modulus(0.05), "error": 0.02}, {"id": "mw"}]
        )
        cl = clusters(
            [
                {"id": "in-lmc"},
                {"id": "in-mw", "distance": 2_000.0, "error": 100.0},
                {"id": "own", "distance": 52_000.0, "error": 5_000.0},
            ]
        )
        run_tree(
            [(GAL, gal), (CL, cl)],
            [
                Parents(
                    "hosts",
                    links(
                        CL, GAL, [("in-lmc", "lmc"), ("in-mw", "mw"), ("own", "lmc")]
                    ),
                )
            ],
        )
        lmc = row_of(root, REDSHIFT.slug, id_of(root, GAL, "lmc"))
        found = row_of(root, POPULATION.slug, id_of(root, CL, "in-lmc"))
        assert found["adopted_method"] == distance.HOST
        assert found["adopted_distance"] == lmc["adopted_distance"]
        assert "light_travel_time" not in found
        mw = row_of(root, POPULATION.slug, id_of(root, CL, "in-mw"))
        assert (mw["adopted_method"], mw["adopted_distance"]) == ("isochrone", 2000)
        # Its own distance wins over the host's, which has the smaller error.
        own = row_of(root, POPULATION.slug, id_of(root, CL, "own"))
        assert (own["adopted_method"], own["adopted_distance"]) == ("isochrone", 52_000)
        members = row_of(root, POPULATION.slug, id_of(root, CL, "in-lmc"))["members"]
        assert members is None
        assert lmc["members"] == sorted(
            [id_of(root, CL, "in-lmc"), id_of(root, CL, "own")]
        )


class TestStars:
    """A star of a system gives its cluster to the system's root."""

    def test_a_system_root_gets_the_cluster(self, root, run_tree):
        a, b, c = (offset(RA, DEC, 60.0 * i, 0.0) for i in (1, 2, 3))
        stars = gaia_rows(
            [{"id": i, "ra": p[0], "dec": p[1]} for i, p in zip((1, 2, 3), (a, b, c))]
        )
        cl = clusters([{"id": "k", "distance": 100.0, "error": 1.0}])
        # The first ingest mints the stars, so their IDs are known.
        run_tree([(GAIA, stars), (CL, cl)], [])
        s1, s2, s3 = (id_of(root, GAIA, i) for i in (1, 2, 3))
        members = links(GAIA, CL, [("1", "k"), ("2", "k"), ("3", "k")])
        result = run_tree(
            [(GAIA, stars), (CL, cl)],
            [Parents("members", members)],
            FakeSystems({s1: s2, s2: s2}),
            before=(SystemPatch({s1: s2}),),
        )
        k = id_of(root, CL, "k")
        assert parent_of(root, s1) is None
        assert parent_of(root, s2) == k
        assert parent_of(root, s3) == k
        assert row_of(root, POPULATION.slug, k)["members"] == sorted([s2, s3])
        # The other extension's Metadata column stays.
        assert row_of(root, METADATA.slug, s1)["system"] == s2
        # Two stars of one system give one link, which nothing overrules.
        assert result.entry["extensions"]["galaxy tree"]["links overruled"] == 0


class TestMemberOrder:
    """`members` lists are brightest first: a galaxy by its W1, else V less
    the typical V − W1; a cluster by its integrated V, else G; a star by the
    G of its link. A member with no magnitude comes last, ties by ID."""

    def test_galaxies(self, root, run_tree):
        gal = galaxies(
            [
                {"id": "faint", "w1": 12.0},
                {"id": "none-b"},
                {"id": "by-v", "v": 10.0},
                {"id": "bright", "w1": 9.0},
                {"id": "none-a"},
            ]
        )
        grp = groups([{"id": "1"}])
        names = ("faint", "none-b", "by-v", "bright", "none-a")
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [Parents("groups", links(GAL, GRP, [(n, "1") for n in names]))],
        )
        ids = {n: id_of(root, GAL, n) for n in names}
        found = row_of(root, GALAXY_GROUP.slug, id_of(root, GRP, "1"))["members"]
        # V 10 is W1 7.64 with the untyped V − W1.
        last = sorted([ids["none-a"], ids["none-b"]])
        assert found == [ids["by-v"], ids["bright"], ids["faint"], *last]

    def test_clusters_of_a_galaxy(self, root, run_tree):
        gal = galaxies([{"id": "lmc", "modulus": modulus(0.05), "error": 0.02}])
        cl = clusters(
            [{"id": "x", "v": 9.0, "g": 7.0}, {"id": "y", "g": 8.0}, {"id": "z"}]
        )
        run_tree(
            [(GAL, gal), (CL, cl)],
            [Parents("hosts", links(CL, GAL, [(n, "lmc") for n in "xyz"]))],
        )
        found = row_of(root, REDSHIFT.slug, id_of(root, GAL, "lmc"))["members"]
        assert found == [id_of(root, CL, n) for n in "yxz"]

    def test_stars_by_the_g_of_their_link(self, root, run_tree):
        places = [offset(RA, DEC, 60.0 * i, 0.0) for i in (1, 2, 3)]
        stars = gaia_rows(
            [{"id": i, "ra": p[0], "dec": p[1]} for i, p in zip((1, 2, 3), places)]
        )
        cl = clusters([{"id": "k", "distance": 100.0, "error": 1.0}])
        run_tree([(GAIA, stars), (CL, cl)], [])
        members = links(GAIA, CL, [("1", "k"), ("2", "k"), ("3", "k")])
        run_tree(
            [(GAIA, stars), (CL, cl)],
            [Parents("members", members, mags=np.array([15.0, 12.0, np.nan]))],
        )
        found = row_of(root, POPULATION.slug, id_of(root, CL, "k"))["members"]
        assert found == [id_of(root, GAIA, i) for i in (2, 1, 3)]


class TestLinks:
    def test_the_first_parents_win(self, root, run_tree):
        gal = galaxies([{"id": "a"}, {"id": "b"}, {"id": "c"}])
        result = run_tree(
            [(GAL, gal)],
            [
                Parents("first", links(GAL, GAL, [("a", "b")])),
                Parents("second", links(GAL, GAL, [("a", "c"), ("x", "c")])),
            ],
        )
        assert parent_of(root, id_of(root, GAL, "a")) == id_of(root, GAL, "b")
        counts = result.entry["extensions"]["galaxy tree"]
        assert counts["links overruled"] == 1
        assert "child without ID 1" in result.report

    def test_a_loop_is_dropped(self, root, run_tree):
        gal = galaxies([{"id": "a"}, {"id": "b"}, {"id": "c"}])
        result = run_tree(
            [(GAL, gal)],
            [Parents("loop", links(GAL, GAL, [("a", "b"), ("b", "a"), ("c", "a")]))],
        )
        assert parent_of(root, id_of(root, GAL, "a")) is None
        assert parent_of(root, id_of(root, GAL, "b")) is None
        assert parent_of(root, id_of(root, GAL, "c")) is None
        assert result.entry["extensions"]["galaxy tree"]["links in a loop"] == 3

    def test_a_later_parent_replaces_a_loop(self, root, run_tree):
        gal = galaxies([{"id": "a"}, {"id": "b"}])
        grp = groups([{"id": "1"}])
        run_tree(
            [(GAL, gal), (GRP, grp)],
            [
                Parents("hosts", links(GAL, GAL, [("a", "b"), ("b", "a")])),
                Parents("groups", links(GAL, GRP, [("a", "1"), ("b", "1")])),
            ],
        )
        group = id_of(root, GRP, "1")
        assert parent_of(root, id_of(root, GAL, "a")) == group
        assert parent_of(root, id_of(root, GAL, "b")) == group

    def test_an_earlier_link_wins_over_a_loop(self, root, run_tree):
        gal = galaxies([{"id": "a"}, {"id": "b"}])
        run_tree(
            [(GAL, gal)],
            [
                Parents("first", links(GAL, GAL, [("a", "b")])),
                Parents("second", links(GAL, GAL, [("b", "a")])),
            ],
        )
        assert parent_of(root, id_of(root, GAL, "a")) == id_of(root, GAL, "b")
        assert parent_of(root, id_of(root, GAL, "b")) is None

    def test_a_claimed_id_reaches_its_object(self, root, run_tree):
        gal = galaxies([{"id": "a", "claims": [claim("pgc", "leda", 5)]}, {"id": "b"}])
        child = parent_links(
            ("pgc", "leda"), ["5"], (GAL.catalogue, GAL.release), ["b"]
        )
        run_tree([(GAL, gal)], [Parents("by pgc", child)])
        assert Registry(root).lookup("pgc", "leda", ["5"])[0] == id_of(root, GAL, "a")
        assert parent_of(root, id_of(root, GAL, "a")) == id_of(root, GAL, "b")

    def test_a_cloud_member_hangs_under_its_galaxy(self, root, run_tree):
        """A Cloud pulsar and a Cloud X-ray binary under LVDB's LMC and SMC."""
        lvdb = Source("gal", "lvdb", "key", home=REDSHIFT_TABLE)
        atnf, watchdog = (ATNF.catalogue, ATNF.release), WATCHDOG_CATALOGUE
        stars = gaia_rows(
            [
                {"id": 1, "ra": RA, "dec": DEC, "claims": [claim(*atnf, "J0045")]},
                {"id": 2, "ra": RA, "dec": DEC + 0.1, "claims": [claim(*watchdog, "X-3")]},
            ]
        )  # fmt: skip # one star per line
        run_tree(
            [(GAIA, stars), (lvdb, galaxies([{"id": "lmc"}, {"id": "smc"}]))],
            [
                Parents("pulsars", cloud_links(atnf, ["J0045"], ["SMC"])),
                Parents("binaries", cloud_links(watchdog, ["X-3"], ["LMC"])),
            ],
        )
        assert parent_of(root, id_of(root, GAIA, 1)) == id_of(root, lvdb, "smc")
        assert parent_of(root, id_of(root, GAIA, 2)) == id_of(root, lvdb, "lmc")

    def test_an_unknown_frame_fails(self, run_tree):
        gal = galaxies([{"id": "a", "z": 0.01, "frame": "lsr"}])
        with pytest.raises(ValueError, match="lsr"):
            run_tree([(GAL, gal)], [])


class TestPlaces:
    """A listed child that no ID holds is the galaxy at its place."""

    @pytest.fixture
    def built(self, root, run_tree):
        gal = galaxies(
            [
                {"id": "held", "z": 0.01, "claims": [claim("pgc", "leda", 5)]},
                {"id": "free", "z": 0.01},
                {"id": "behind", "z": 0.02},
                {"id": "far", "z": 0.01},
                {"id": "no z"},
            ]
        )
        grp = groups([{"id": "1"}])
        given = [
            ("5", place(0), 0.01),
            # 1″ off, 30 km/s: the galaxy there.
            ("7", offset(*place(1), 1.0, 45.0), 0.0101),
            # At the centre of a galaxy 3,000 km/s behind.
            ("8", place(2), 0.01),
            # 10″ off.
            ("9", offset(*place(3), 10.0, 0.0), 0.01),
            # At a galaxy that holds another PGC number.
            ("10", offset(*place(0), 0.5, 0.0), 0.01),
            # No velocity: the place alone.
            ("11", place(4), None),
        ]
        child = parent_links(
            ("pgc", "leda"),
            [c for c, *_ in given],
            (GRP.catalogue, GRP.release),
            ["1"] * len(given),
        )
        places = pa.table(
            {
                "ra": [p[0] for _, p, _ in given],
                "dec": [p[1] for _, p, _ in given],
                "z": pa.array([z for *_, z in given], pa.float64()),
            }
        )
        result = run_tree(
            [(GAL, gal), (GRP, grp)], [Parents("T15", child, places=places)]
        )
        return result, id_of(root, GRP, "1")

    def test_parents(self, root, built):
        _, group = built
        parents = {
            name: parent_of(root, id_of(root, GAL, name))
            for name in ("held", "free", "behind", "far", "no z")
        }
        assert parents == {
            "held": group,
            "free": group,
            "behind": None,
            "far": None,
            "no z": group,
        }

    def test_counts(self, built):
        result, _ = built
        tree = result.entry["extensions"]["galaxy tree"]
        assert tree["T15 children by place"] == 2

    def test_a_place_without_a_position_finds_nothing(self):
        found = pa.table(
            {
                "id": pa.array([11], pa.int64()),
                "ra": [RA],
                "dec": [DEC],
                "z": [0.01],
                "z_frame": [HELIOCENTRIC],
            }
        )
        places = pa.table(
            {"ra": [np.nan, RA], "dec": [np.nan, DEC], "z": [np.nan, 0.01]}
        )
        given = place_children(places, found, np.zeros(0, np.int64))
        assert given.tolist() == [0, 11]


class TestAddPasses:
    @staticmethod
    def catalogue(found, rows):
        @dataclass
        class Catalogue:
            source: Source = GAL
            families: frozenset[str] = frozenset({"G"})

            def names(self):
                return pa.array(["A 1"])

            def batches(self, idents):
                assert idents is found
                return [rows]

            def parents(self):
                return [Parents("hosts", links(GAL, GAL, [("a", "b")]))]

        return Catalogue()

    def test_catalogues_pass_and_extend(self, root, backup):
        found, asked = fake_idents(), []
        catalogues = (self.catalogue(found, galaxies([{"id": "a"}, {"id": "b"}])),)
        prepared = galaxy_ingest.prepare(
            catalogues,
            [],
            lambda families, names: (
                asked.append((families, names.to_pylist())) or found
            ),
            galaxies={},
        )
        nuclei = prepared.nuclei
        assert list(zip(nuclei.ra, nuclei.dec)) == [place(0), place(1)]
        assert prepared.items.num_rows == 0
        assert asked == [(frozenset({"G"}), ["A 1"])]
        with IngestRun.start(root, backup, TABLES, META) as current:
            current.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(current, True, prepared)
            assert current.extensions == [tree]
            assert tree.home == ("galaxy", "key", "milky-way")
            current.commit()
        assert parent_of(root, id_of(root, GAL, "a")) == id_of(root, GAL, "b")

    def test_a_row_that_the_catalogue_drops_is_no_nucleus(self):
        # `rows.finish` and `places` leave out stars and misplaced rows.
        found = fake_idents()
        catalogues = (self.catalogue(found, galaxies([{"id": "a"}])),)
        prepared = galaxy_ingest.prepare(
            catalogues, [], lambda f, n: found, galaxies={}
        )
        assert prepared.nuclei.near(np.array([RA]), np.array([DEC])).tolist() == [True]
        catalogues = (self.catalogue(found, galaxies([])),)
        prepared = galaxy_ingest.prepare(
            catalogues, [], lambda f, n: found, galaxies={}
        )
        assert prepared.nuclei.near(np.array([RA]), np.array([DEC])).tolist() == [False]

    def test_the_galaxy_list_gives_the_milky_way_its_group(self):
        given = galaxy_ingest.list_parents()
        assert given.links.to_pylist() == [
            {
                "child": {
                    "catalogue": "galaxy",
                    "release": "key",
                    "catalogue_id": "milky-way",
                },
                "parent": {
                    "catalogue": "pgc-group",
                    "release": "1pgc",
                    "catalogue_id": "2557",
                },
            }
        ]
