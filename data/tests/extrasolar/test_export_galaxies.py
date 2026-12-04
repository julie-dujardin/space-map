"""Tests for the galaxies, star clusters and groups of the extrasolar export:
the galaxy render tree `gx`, the Population and Galaxy group tiles and the
Metadata `parent`."""

import math

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.export.extrasolar import build, galaxy_tree, render
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.extrasolar.galaxies import cosmology
from tests.extrasolar.export_registry import (
    cluster,
    galaxy,
    group,
    random_stars,
    write_registry,
)
from tests.extrasolar.test_export import reader_ids

GX = galaxy_tree.TREE
MW_DISTANCE = 8277.0
M31_DISTANCE = 760_000.0
FAR_DISTANCE = 20e6
GALAXIES = [
    # 0: the Milky Way, with its W1 at the distance of its point.
    galaxy(266.4, -29.0, MW_DISTANCE, key="milky-way", name="Milky Way", w1=-8.0),
    # 1: M 31 with a V, in the group.
    galaxy(10.7, 41.3, M31_DISTANCE, name="M 31", v=3.4, parent=("group", 0)),
    # 2: a far galaxy with g and r and no magnitude.
    galaxy(150.0, 2.0, FAR_DISTANCE, name="Far", morphology="E", g_r=(15.3, 14.6)),
    # 3: a satellite of M 31 with no type and no magnitude.
    galaxy(10.0, 40.0, 780_000.0, name="Dwarf", morphology=None, parent=("galaxy", 1)),
    # 4: an irregular with no magnitude.
    galaxy(200.0, -20.0, 3e6, name="Irregular", morphology="Ir"),
]
CLUSTERS = [
    # 0: a globular cluster of M 31.
    cluster(10.8, 41.2, M31_DISTANCE, v=15.0, parent=1),
    # 1: a globular cluster of the Milky Way.
    cluster(250.0, 36.5, 7_400.0, v=5.8, parent=0),
    # 2: an open cluster with no parent, of the Milky Way.
    cluster(56.75, 24.1, 136.0),
    # 3: a cluster of the dwarf with no V.
    cluster(10.01, 40.01, 780_000.0, parent=3),
]
GROUPS = [group(11.0, 41.0, M31_DISTANCE)]


@pytest.fixture
def exported(tmp_path, monkeypatch):
    built = write_registry(
        tmp_path / "reg",
        random_stars(10, seed=4),
        galaxies=GALAXIES,
        clusters=CLUSTERS,
        groups=GROUPS,
    )
    # The test registry has no catalogue ids to find the Milky Way by.
    monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
    out = tmp_path / "out"
    report = export_extrasolar(built.root, out, workers=1)
    return built, ExportReader(out / "v1" / "x"), report


def _position(row: dict) -> np.ndarray:
    ra, dec = math.radians(row["ra"]), math.radians(row["dec"])
    unit = np.array(
        [math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)]
    )
    return row["adopted_distance"] / 1e6 * unit


def _drawn(reader: ExportReader, id_: int, row: dict) -> dict:
    """The render row of `id_` in the galaxy tree, with its position in Mpc."""
    position = _position(row)
    hit = reader.find_render(id_, tuple(position), GX)
    assert hit is not None
    name, at = hit
    node = reader.node(name, GX)
    info = NodeInfo.of(node)
    values = {c: node.numpy(c)[at] for c in ("x", "y", "z", "range", "mag", "colour")}
    values["class"] = int(node.numpy("class")[at])
    origin = render.offsets_origin(GX, info.centre, info.half)
    values["position"] = np.array([values[a] for a in "xyz"]) + origin
    # An offset is at most twice the distance, so float32 keeps 2^-23 of it.
    error = np.linalg.norm(values["position"] - position)
    assert error <= np.linalg.norm(position) * 2**-22
    return values


def _absolute(apparent: float, distance_pc: float) -> float:
    z = float(cosmology.redshift_of_comoving(distance_pc / 1e6))
    return apparent - 5 * math.log10(distance_pc * (1 + z) / 10)


def _gx_ids(reader: ExportReader) -> set[int]:
    found: set[int] = set()
    names = ["r"]
    while names:
        name = names.pop()
        found.update(reader.node_ids(name, GX).tolist())
        mask = NodeInfo.of(reader.node(name, GX)).child_mask
        names += [f"{name}{k}" for k in range(8) if mask >> k & 1]
    return found


class TestGalaxyTree:
    """The galaxies and the clusters of other galaxies draw in `gx`, in Mpc."""

    def test_the_tree_is_served(self, exported):
        _, reader, report = exported
        entry = reader.metadata["trees"]["gx"]
        assert (entry["units"], entry["half_size"]) == ("Mpc", 2.0**13)
        assert entry["centre"] == list(GX.centre)
        assert entry["offsets"] == "nearest-to-origin"
        assert entry["root"] == "gx/node/r.bin.gz"
        assert entry["range_limit_mag"] == galaxy_tree.RANGE_LIMIT_MAG
        assert entry["classes"] == {"galaxy": 2, "star_cluster": 3}
        # Five galaxies and the two clusters of M 31 and of its dwarf.
        assert entry["rows"] == 7
        assert entry["distribution"] == "non-commercial"
        assert report["galaxy_tree"]["render"]["rendered: galaxy"] == 5
        assert report["galaxy_tree"]["render"]["rendered: star_cluster"] == 2
        assert reader.metadata["trees"]["mw"]["units"] == "pc"

    def test_a_galaxy_takes_w1_then_v_then_the_placeholder(self, exported):
        built, reader, _ = exported
        rows = [reader.row("redshift", id_) for id_ in built.galaxies]
        drawn = [
            _drawn(reader, id_, row)
            for id_, row in zip(built.galaxies, rows, strict=True)
        ]
        assert all(d["class"] == render.CLASS_GALAXY for d in drawn)
        expected = [
            _absolute(-8.0, MW_DISTANCE),
            _absolute(3.4, M31_DISTANCE),
            *[galaxy_tree.GALAXY_PLACEHOLDER_MAG] * 3,
        ]
        assert [d["mag"] for d in drawn] == pytest.approx(expected, abs=2e-3)
        for d in drawn:
            assert d["range"] == pytest.approx(
                galaxy_tree.visibility_range(np.array([d["mag"]]))[0], rel=1e-6
            )

    def test_the_colour_is_g_minus_r_then_the_type(self, exported):
        built, reader, _ = exported
        colours = [
            _drawn(reader, id_, reader.row("redshift", id_))["colour"]
            for id_ in built.galaxies
        ]
        # SBbc, M 31's SBbc, g − r of an E, no type, Ir.
        assert colours[:3] == pytest.approx([0.52, 0.52, 0.7], abs=1e-3)
        assert np.isnan(colours[3])
        assert colours[4] == pytest.approx(0.20, abs=1e-3)

    def test_the_clusters_of_other_galaxies_draw(self, exported):
        built, reader, _ = exported
        ids = _gx_ids(reader)
        m31_cluster, mw_cluster, open_cluster, dwarf_cluster = built.clusters
        assert {m31_cluster, dwarf_cluster} <= ids
        assert not {mw_cluster, open_cluster} & ids
        drawn = _drawn(reader, m31_cluster, reader.row("population", m31_cluster))
        assert drawn["class"] == render.CLASS_STAR_CLUSTER
        assert drawn["mag"] == pytest.approx(_absolute(15.0, M31_DISTANCE), abs=2e-3)
        assert np.isnan(drawn["colour"])
        dwarf = _drawn(reader, dwarf_cluster, reader.row("population", dwarf_cluster))
        assert dwarf["mag"] == galaxy_tree.CLUSTER_PLACEHOLDER_MAG

    def test_a_group_draws_no_point(self, exported):
        built, reader, _ = exported
        assert not set(built.groups) & _gx_ids(reader)

    def test_no_galaxy_is_in_the_milky_way_tree(self, exported):
        built, reader, _ = exported
        assert not {*built.galaxies, *built.clusters} & reader_ids(reader)

    def test_a_galaxy_with_no_adopted_distance_is_left_out(self, tmp_path):
        lost = galaxy(10.0, 10.0) | {"adopted_distance": None}
        built = write_registry(
            tmp_path / "reg",
            random_stars(3),
            galaxies=[galaxy(20.0, 10.0, 1e6), lost],
        )
        report = export_extrasolar(built.root, tmp_path / "out", workers=1)
        counts = report["galaxy_tree"]["render"]
        assert (counts["rendered: galaxy"], counts["dropped: no distance"]) == (1, 1)

    def test_a_registry_with_no_galaxy_has_no_tree(self, tmp_path):
        built = write_registry(tmp_path / "reg", random_stars(5))
        export_extrasolar(built.root, tmp_path / "out", workers=1)
        trees = ExportReader(tmp_path / "out" / "v1" / "x").metadata["trees"]
        assert set(trees) == {"mw"}


class TestDeepTables:
    """Population and Galaxy group have tiles, and Metadata names the parent."""

    def test_a_client_finds_a_cluster_and_a_group(self, exported):
        built, reader, _ = exported
        found = reader.lookup(str(built.clusters[0]))
        assert found is not None and set(found.rows) == {"population"}
        assert found.metadata["parent"] == built.galaxies[1]
        assert found.rows["population"]["integrated_v_mag"] == 15.0
        found = reader.lookup(str(built.groups[0]))
        assert found is not None and set(found.rows) == {"galaxy-group"}
        assert found.metadata["class"] == "galaxy group"

    def test_metadata_parent(self, exported):
        built, reader, _ = exported
        parents = {
            id_: reader.row("metadata", id_)["parent"]
            for id_ in (*built.galaxies, *built.clusters)
        }
        galaxies, clusters = built.galaxies, built.clusters
        assert parents[galaxies[1]] == built.groups[0]
        assert parents[galaxies[3]] == galaxies[1]
        assert parents[galaxies[0]] is None
        assert parents[clusters[1]] == galaxies[0]
        assert parents[clusters[2]] is None
        types = {
            column["name"]: column["type"]
            for column in reader.metadata["tables"]["metadata"]["columns"]
        }
        assert types["parent"] == "id"

    def test_the_tables_are_served(self, exported):
        _, reader, _ = exported
        tables = reader.metadata["tables"]
        assert (tables["population"]["number"], tables["population"]["rows"]) == (5, 4)
        assert tables["galaxy-group"]["number"] == 6
        assert tables["galaxy-group"]["rows"] == 1

    def test_each_table_takes_the_tier_of_its_sources(self, exported):
        _, reader, _ = exported
        tiers = {
            slug: entry["distribution"]
            for slug, entry in reader.metadata["tables"].items()
        }
        # The LVG is non-commercial. It reaches a cluster through its galaxy.
        assert tiers["redshift"] == "non-commercial"
        assert tiers["population"] == "non-commercial"
        assert tiers["galaxy-group"] == "open"
        assert tiers["metadata"] == "non-commercial"

    def test_a_new_galaxy_source_needs_a_manifest_entry(self, monkeypatch):
        monkeypatch.delitem(build.GALAXY_SOURCE_CATALOGUES, "lvg")
        with pytest.raises(KeyError, match="lvg"):
            build.source_tier(build.REDSHIFT)

    def test_an_undecided_source_is_refused(self, monkeypatch):
        monkeypatch.setitem(build.GALAXY_CATALOGUE_TIERS, "2mpp", "undecided")
        with pytest.raises(ValueError, match="2mpp"):
            build.source_tier(build.GALAXY_GROUP)

    def test_a_site_only_group_source_reaches_the_galaxies(self, monkeypatch):
        monkeypatch.setitem(build.GALAXY_CATALOGUE_TIERS, "cosmicflows-4", "site-only")
        assert build.source_tier(build.REDSHIFT) == "site-only"

    def test_the_census_counts_the_clusters_and_groups(self, exported):
        _, reader, _ = exported
        objects = reader.metadata["objects"]
        counts = {kind: entry["count"] for kind, entry in objects.items()}
        assert (counts["galaxy"], counts["star_cluster"]) == (5, 4)
        assert counts["galaxy_group"] == 1


class TestBroadType:
    """The broad type of a revised Hubble type or an LVG dwarf class."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("E", "E"),
            ("dE", "E"),
            ("dEem", "E"),
            ("Sph", "E"),
            ("dSph", "E"),
            ("S0", "S0"),
            ("S0/a", "S0"),
            ("S0+", "S0"),
            ("dS0em", "S0"),
            ("SB(s)0", "S0"),
            ("Sa", "Sab"),
            ("Sab", "Sab"),
            ("Sb", "Sbc"),
            ("SAB(rs)bc", "Sbc"),
            ("Sc", "Scd"),
            ("Sd", "Scd"),
            ("Sdm", "Im"),
            ("(Sm)", "Im"),
            ("Im", "Im"),
            ("Ir", "Im"),
            ("Irr", "Im"),
            ("BCD", "Im"),
            ("I", "Im"),
            ("Tr", None),
            ("HIclo", None),
            ("", None),
        ],
    )
    def test_types(self, text, expected):
        assert galaxy_tree.broad_type(text) == expected

    def test_type_colour_keeps_nulls(self):
        colours = galaxy_tree.type_colour(pa.array(["E", None, "Tr", "E"]))
        assert colours[[0, 3]] == pytest.approx([0.77, 0.77])
        assert np.isnan(colours[[1, 2]]).all()


class TestRoot:
    """The root of `gx` holds the farthest galaxies."""

    def test_it_holds_4_5_gpc(self):
        centre, half = np.array(GX.centre), GX.half_size
        assert np.abs(centre).max() + 4_500 < half


class TestOffsetsOrigin:
    """`gx` offsets start from the point of a node nearest the barycentre."""

    def test_a_node_that_holds_the_barycentre_starts_there(self):
        assert render.offsets_origin(GX, GX.centre, GX.half_size) == (0.0, 0.0, 0.0)

    def test_a_far_node_starts_at_its_nearest_point(self):
        origin = render.offsets_origin(GX, (100.0, -3.0, -50.0), 8.0)
        assert origin == (92.0, 0.0, -42.0)

    def test_mw_starts_at_the_centre(self):
        centre = (100.0, -3.0, -50.0)
        assert render.offsets_origin(render.MW, centre, 8.0) == centre
