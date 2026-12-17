"""Tests for the galaxies, star clusters and groups of the extrasolar export:
the galaxy render tree `gx`, the star clusters of `mw`, the Population and
Galaxy group tiles, the Metadata `parent` and the galaxy families."""

import dataclasses
import json
import math
from unittest.mock import MagicMock

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies import families as rules
from space_map_data.export.extrasolar import (
    build,
    container,
    galaxy_tree,
    population,
    render,
    tiles,
)
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.extrasolar.clusters.rows import GLOBULAR
from space_map_data.extrasolar.galaxies import (
    appearance,
    brightness,
    cosmology,
    images,
    kinds,
    structure,
)
from space_map_data.extrasolar.tables import GALAXY_ZOO_DESI, REDSHIFT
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
    # 2: a far galaxy with g and r and no magnitude, a DESI shape and a
    # merger vote.
    galaxy(
        150.0,
        2.0,
        FAR_DISTANCE,
        name="Far",
        morphology="E",
        g_r=(15.3, 14.6),
        shape={
            "diameter": 0.5,
            "shape_source": "desi-dr1",
            "axis_ratio": 0.7,
            "position_angle": 100.0,
        },
    )
    | {"interacting": True, "interaction_source": GALAXY_ZOO_DESI},
    # 3: a satellite of M 31 with no type and no magnitude, and an inclination.
    galaxy(
        10.0,
        40.0,
        780_000.0,
        name="Dwarf",
        morphology=None,
        parent=("galaxy", 1),
        shape={
            "diameter": 2.0,
            "shape_source": "lvdb",
            "axis_ratio": 0.5,
            "position_angle": 30.0,
            "inclination": 60.0,
        },
    ),
    # 4: an irregular with no magnitude and no position angle.
    galaxy(
        200.0,
        -20.0,
        3e6,
        name="Irregular",
        morphology="Ir",
        shape={"diameter": 5.0, "shape_source": "hecate", "axis_ratio": 0.6},
    ),
]
CLUSTERS = [
    # 0: a globular cluster of M 31.
    cluster(10.8, 41.2, M31_DISTANCE, v=15.0, parent=1, class_=GLOBULAR),
    # 1: a globular cluster of the Milky Way.
    cluster(250.0, 36.5, 7_400.0, v=5.8, parent=0, half_light=3.0, class_=GLOBULAR),
    # 2: an open cluster with no parent, of the Milky Way.
    cluster(56.75, 24.1, 136.0, r50=2.0, half_light=9.0, class_="open cluster"),
    # 3: a globular cluster of the dwarf with no V.
    cluster(10.01, 40.01, 780_000.0, parent=3, r50=10.0, class_=GLOBULAR),
    # 4: an association of the Milky Way with no V and no radius.
    cluster(80.0, -5.0, 400.0, parent=0),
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
    values = {
        c: node.numpy(c)[at] for c in ("x", "y", "z", "range", "mag", "colour", "size")
    }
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
        assert entry["range_limit_mag"] == render.RANGE_LIMIT_MAG
        assert entry["classes"] == {"galaxy": 2, "star_cluster": 3}
        # Five galaxies and the two clusters of M 31 and of its dwarf.
        assert entry["rows"] == 7
        assert entry["distribution"] == "non-commercial"
        assert report["galaxy_tree"]["render"]["rendered: galaxy"] == 5
        assert report["galaxy_tree"]["render"]["rendered: star_cluster"] == 2
        shapes = report["galaxy_tree"]["shapes"]
        assert shapes["files"] >= 1 and shapes["p95_bytes"] >= shapes["median_bytes"]
        assert reader.metadata["trees"]["mw"]["units"] == "pc"

    def test_a_galaxy_takes_its_v_from_g_and_r_then_w1_then_the_placeholder(
        self, exported
    ):
        built, reader, _ = exported
        rows = [reader.row("redshift", id_) for id_ in built.galaxies]
        drawn = [
            _drawn(reader, id_, row)
            for id_, row in zip(built.galaxies, rows, strict=True)
        ]
        assert all(d["class"] == render.CLASS_GALAXY for d in drawn)
        z = float(cosmology.redshift_of_comoving(FAR_DISTANCE / 1e6))
        rest = float(appearance.rest_colour(0.7, z))
        g = 15.3 - float(appearance.k_g(rest, 0.7, z))
        typical = appearance.typical_rest_colour()
        placeholder = galaxy_tree.GALAXY_PLACEHOLDER_MAG
        expected = [
            # The Milky Way's W1 by the colour of an SBbc.
            _absolute(-8.0 + 2.46 + 1.44 * 0.52, MW_DISTANCE),
            # M 31's V as it is.
            _absolute(3.4, M31_DISTANCE),
            _absolute(float(appearance.v_from_g(g, rest)), FAR_DISTANCE),
            placeholder + 2.46 + 1.44 * typical,
            placeholder + 2.46 + 1.44 * 0.20,
        ]
        assert [d["mag"] for d in drawn] == pytest.approx(expected, abs=2e-3)
        for d in drawn:
            assert d["range"] == pytest.approx(
                galaxy_tree.visibility_range(np.array([d["mag"]]))[0], rel=1e-6
            )

    def test_the_colour_is_the_rest_g_minus_r_then_the_type(self, exported):
        built, reader, _ = exported
        colours = [
            _drawn(reader, id_, reader.row("redshift", id_))["colour"]
            for id_ in built.galaxies
        ]
        z = float(cosmology.redshift_of_comoving(FAR_DISTANCE / 1e6))
        # SBbc, M 31's SBbc, the rest g − r of the far E, no type, Ir.
        expected = [0.52, 0.52, float(appearance.rest_colour(0.7, z))]
        assert colours[:3] == pytest.approx(expected, abs=1e-3)
        assert expected[2] < 0.7
        assert np.isnan(colours[3])
        assert colours[4] == pytest.approx(0.20, abs=1e-3)

    def test_the_clusters_of_other_galaxies_draw(self, exported):
        built, reader, _ = exported
        ids = _gx_ids(reader)
        m31_cluster, mw_cluster, open_cluster, dwarf_cluster, _ = built.clusters
        assert {m31_cluster, dwarf_cluster} <= ids
        assert not {mw_cluster, open_cluster} & ids
        drawn = _drawn(reader, m31_cluster, reader.row("population", m31_cluster))
        assert drawn["class"] == render.CLASS_STAR_CLUSTER
        assert drawn["mag"] == pytest.approx(_absolute(15.0, M31_DISTANCE), abs=2e-3)
        assert np.isnan(drawn["colour"])
        dwarf = _drawn(reader, dwarf_cluster, reader.row("population", dwarf_cluster))
        # No V: the magnitude comes from the globular clusters' size fit, as in
        # `mw`, and the range from the limit of `mw`.
        a, b = population.SIZE_FITS[GLOBULAR]
        assert dwarf["mag"] == pytest.approx(a + b, abs=2e-3)
        mag = np.array([dwarf["mag"]])
        assert dwarf["range"] == pytest.approx(
            render.visibility_range(mag)[0] / 1e6, rel=1e-6
        )
        assert dwarf["size"] == pytest.approx(10.0 / 1e6)
        # The galaxy list's diameter has no half-light radius.
        galaxy_row = reader.row("redshift", built.galaxies[1])
        assert np.isnan(_drawn(reader, built.galaxies[1], galaxy_row)["size"])

    def test_a_group_draws_no_point(self, exported):
        built, reader, _ = exported
        assert not set(built.groups) & _gx_ids(reader)

    def test_no_galaxy_and_no_cluster_of_another_galaxy_is_in_mw(self, exported):
        built, reader, _ = exported
        m31_cluster, _, _, dwarf_cluster, _ = built.clusters
        assert not {*built.galaxies, m31_cluster, dwarf_cluster} & reader_ids(reader)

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
        assert set(trees) == {"mw", "mw/label"}


def _in_mw(reader: ExportReader, id_: int) -> dict:
    """The render row of a star cluster in `mw`."""
    row = reader.row("population", id_)
    assert row is not None
    position = _position(row) * 1e6
    hit = reader.find_render(id_, tuple(position))
    assert hit is not None
    node = reader.node(hit[0])
    return {
        c: node.numpy(c)[hit[1]] for c in ("range", "mag", "colour", "class", "size")
    }


class TestGalaxyShapes:
    """A node of `gx` has a shape file, row for row, with the node's shape
    range in its header."""

    def _walk(self, reader: ExportReader) -> dict[int, dict]:
        """The shape row and node shape range of each row of `gx`, by ID."""
        out: dict[int, dict] = {}
        names = ["r"]
        while names:
            name = names.pop()
            info = NodeInfo.of(reader.node(name, GX))
            ids = reader.node_ids(name, GX).tolist()
            shapes = reader.node_shapes(name, GX)
            assert (shapes is None) == (info.shape_range == 0)
            for at, id_ in enumerate(ids):
                row = {"node": info.shape_range}
                if shapes is not None:
                    assert shapes.rows == len(ids)
                    row |= {c: shapes.numpy(c)[at] for c, _ in GX.shape_columns}
                out[id_] = row
            for k in range(8):
                if info.child_mask >> k & 1:
                    child = NodeInfo.of(reader.node(f"{name}{k}", GX))
                    assert info.child_shape_range[k] == child.shape_range
                    names.append(f"{name}{k}")
        return out

    def test_the_tree_entry(self, exported):
        _, reader, _ = exported
        entry = reader.metadata["trees"]["gx"]
        assert entry["shape"] == "gx/shape/{name}.bin.gz"
        assert entry["shape_columns"][0] == {"name": "radius", "type": "float16"}
        assert entry["shape_pixel"] == pytest.approx(math.pi / 3 / 1080)
        assert "shape" not in reader.metadata["trees"]["mw"]

    def test_the_rows(self, exported):
        built, reader, _ = exported
        rows = self._walk(reader)
        far, dwarf, irregular = (rows[built.galaxies[k]] for k in (2, 3, 4))
        # The Milky Way and M 31 have no half-light radius, nor the clusters.
        for id_ in [*built.galaxies[:2], built.clusters[0], built.clusters[3]]:
            assert "radius" not in rows[id_] or np.isnan(rows[id_]["radius"])
        dwarf_row = reader.row("redshift", built.galaxies[3])
        size = _drawn(reader, built.galaxies[3], dwarf_row)["size"]
        z = float(cosmology.redshift_of_comoving(0.78))
        assert float(dwarf["radius"]) == pytest.approx(size * (1 + z) * 1e3, rel=1e-3)
        assert dwarf["node"] >= 2 * size / structure.REFERENCE_PIXEL_RAD * 0.999
        assert (dwarf["type"], dwarf["flags"]) == (0, structure.TYPE_UNKNOWN)
        normal = structure.from_octahedral(
            np.array([dwarf["normal_u"]]), np.array([dwarf["normal_v"]])
        )[0]
        sight = structure.sky_axes(np.array([10.0]), np.array([40.0]))[0][0]
        assert math.degrees(math.acos(-normal @ sight)) == pytest.approx(60, abs=0.05)
        assert (far["type"], far["bulge"], far["thickness"]) == (1, 255, 178)
        guessed = structure.TILT_GUESSED | structure.INCLINATION_FROM_AXIS_RATIO
        assert irregular["flags"] == guessed

    def test_a_node_info_of_another_size_is_refused(self, exported):
        _, reader, _ = exported
        node = reader.node("r", GX)
        for info in (node.info[:-8], node.info + bytes(8)):
            with pytest.raises(container.FormatError, match="node info"):
                NodeInfo.of(dataclasses.replace(node, info=info))


class TestMilkyWayClusters:
    """The clusters of the Milky Way, or of no galaxy, draw in `mw`."""

    def test_the_tree_holds_them(self, exported):
        built, reader, report = exported
        _, globular, open_cluster, _, association = built.clusters
        assert {globular, open_cluster, association} <= reader_ids(reader)
        entry = reader.metadata["trees"]["mw"]
        assert entry["classes"] == {"star": 1, "star_cluster": 3}
        assert {"name": "size", "type": "float32"} in entry["columns"]
        assert report["render"]["rendered: star_cluster"] == 3
        assert report["render"]["star cluster magnitude: V"] == 1
        assert report["render"]["star cluster magnitude: size"] == 1
        assert report["render"]["star cluster magnitude: placeholder"] == 1

    def test_the_magnitude_comes_from_v_then_the_size(self, exported):
        built, reader, _ = exported
        _, globular, open_cluster, _, association = built.clusters
        drawn = _in_mw(reader, globular)
        assert drawn["class"] == render.CLASS_STAR_CLUSTER
        assert drawn["mag"] == pytest.approx(5.8 - 5 * math.log10(740.0), abs=2e-3)
        assert drawn["size"] == pytest.approx(3.0)
        assert np.isnan(drawn["colour"])
        # The radius that holds half the members comes before half the light.
        drawn = _in_mw(reader, open_cluster)
        assert drawn["size"] == pytest.approx(2.0)
        a, b = population.SIZE_FITS[population.OTHER]
        assert drawn["mag"] == pytest.approx(a + b * math.log10(2.0), abs=2e-3)
        drawn = _in_mw(reader, association)
        assert drawn["mag"] == population.PLACEHOLDER_MAG
        assert np.isnan(drawn["size"])

    def test_a_star_has_no_size(self, exported):
        _, reader, _ = exported
        node = reader.node("r")
        stars = node.numpy("class") == render.CLASS_STAR
        assert stars.any() and np.isnan(node.numpy("size")[stars]).all()


class TestClusterMagnitude:
    """V first, then the members' G, then the size, then the placeholder."""

    def test_the_order(self):
        nan = float("nan")
        table = pa.table(
            {
                "integrated_v_mag": [5.0, nan, nan, nan],
                "integrated_g_mag": [4.0, 6.0, nan, nan],
                "radius_50": [nan, 1.0, 1.0, nan],
                "radius_half_light": [nan] * 4,
                "diameter": [nan] * 4,
                "adopted_distance": [100.0] * 4,
                "class": [GLOBULAR] * 4,
            }
        )
        mag, how = population.magnitude(table, np.full(4, 100.0))
        assert how.tolist() == ["V", "members", "size", "placeholder"]
        assert mag[:3].tolist() == pytest.approx([0.0, 1.0, -4.80])
        assert mag[3] == population.PLACEHOLDER_MAG

    def test_the_size_fit_goes_by_class(self):
        nan = float("nan")
        table = pa.table(
            {
                "integrated_v_mag": [nan] * 5,
                "integrated_g_mag": [nan] * 5,
                "radius_50": [10.0, 10.0, 10.0, nan, nan],
                "radius_half_light": [nan] * 5,
                # 1.375′ at 50 kpc is 20 pc across, so its size is 10 pc.
                "diameter": [nan, nan, nan, 1.375, 1.375],
                "adopted_distance": [50_000.0] * 5,
                "class": [GLOBULAR, "open cluster", None, "star cluster", GLOBULAR],
            }
        )
        mag, _ = population.magnitude(table, np.full(5, 50_000.0))
        expected = [-6.08, -1.35, -1.35, -2.94 - 3.05, -6.08]
        assert mag.tolist() == pytest.approx(expected, abs=0.01)

    def test_the_size_falls_back_on_the_diameter_on_the_sky(self):
        nan = float("nan")
        table = pa.table(
            {
                "radius_50": [2.0, nan, nan],
                "radius_half_light": [nan, 3.0, nan],
                "diameter": [1.0, 1.0, 2.0],
                "adopted_distance": [50_000.0] * 3,
            }
        )
        # 1′ at 50 kpc is 14.5 pc.
        assert population.size(table) == pytest.approx([2.0, 3.0, 14.544], rel=1e-4)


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
        assert (tables["population"]["number"], tables["population"]["rows"]) == (5, 5)
        assert tables["galaxy-group"]["number"] == 6
        assert tables["galaxy-group"]["rows"] == 1

    def test_each_table_takes_the_tier_of_its_sources(self, exported):
        _, reader, _ = exported
        tiers = {
            slug: entry["distribution"]
            for slug, entry in reader.metadata["tables"].items()
        }
        # The LVG is non-commercial. It reaches a cluster through its galaxy,
        # and a group through the distance of its galaxies.
        assert tiers["redshift"] == "non-commercial"
        assert tiers["population"] == "non-commercial"
        assert tiers["galaxy-group"] == "non-commercial"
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
        assert (counts["galaxy"], counts["star_cluster"]) == (5, 5)
        assert counts["galaxy_group"] == 1


def _names(mask: int) -> set[str]:
    return {f for f in rules.FAMILIES if mask & int(kinds.BIT[f])}


class TestGalaxyFamilies:
    """The Metadata row of a galaxy holds its galaxy family masks, and
    metadata.json and galaxy-families.json list the families."""

    def _families(self, reader: ExportReader, id_: int) -> tuple[set[str], ...]:
        row = reader.row("metadata", id_)
        assert row is not None
        return tuple(_names(row[field.name]) for field in kinds.FIELDS)

    def test_the_masks(self, exported):
        built, reader, _ = exported
        galaxies = built.galaxies
        # The galaxy list's SBbc is a barred spiral.
        barred = {"spiral", "barred-spiral"}
        assert self._families(reader, galaxies[0]) == (barred, set())
        assert self._families(reader, galaxies[1]) == (barred, set())
        assert self._families(reader, galaxies[2]) == ({"elliptical"}, {"interacting"})
        assert self._families(reader, galaxies[3]) == ({"satellite"}, set())
        assert self._families(reader, galaxies[4]) == ({"irregular"}, set())
        assert self._families(reader, built.clusters[0]) == (set(), set())
        assert self._families(reader, built.ids[0]) == (set(), set())
        types = {
            column["name"]: column["type"]
            for column in reader.metadata["tables"]["metadata"]["columns"]
        }
        assert types["galaxy_families"] == "uint64"
        assert types["galaxy_families_estimated"] == "uint64"

    def test_metadata_lists_the_families(self, exported):
        _, reader, report = exported
        listed = reader.metadata["galaxy_families"]
        assert [entry["slug"] for entry in listed] == list(rules.FAMILIES)
        by_slug = {entry["slug"]: entry for entry in listed}
        assert by_slug["barred-spiral"] == {
            "slug": "barred-spiral",
            "wikidata": ["Q2490"],
            "parents": ["spiral"],
            "published": 2,
            "estimated": 0,
            "page": True,
        }
        assert (
            by_slug["interacting"]["published"],
            by_slug["interacting"]["estimated"],
        ) == (0, 1)
        assert by_slug["ultra-faint-dwarf"]["wikidata"] == []
        assert by_slug["ultra-faint-dwarf"]["page"] is False
        assert report["galaxy_families"]["spiral"] == [2, 0]

    def test_the_brightest_galaxies(self, exported):
        built, reader, _ = exported
        galaxies = built.galaxies
        lists = json.loads((reader.root / build.GALAXY_FAMILIES_FILE).read_text())
        brightest = lists["brightest"]
        # The Milky Way's W1 is the brightest. M 31's W1 comes from its V.
        assert brightest["spiral"] == [
            {"id": galaxies[0], "name": "Milky Way"},
            {"id": galaxies[1], "name": "M 31"},
        ]
        assert brightest["satellite"] == [{"id": galaxies[3], "name": "Dwarf"}]
        # Only a published family lists its galaxies.
        assert set(brightest) == {
            "elliptical",
            "spiral",
            "barred-spiral",
            "irregular",
            "satellite",
        }


class TestGalaxyLists:
    """The brightest galaxies of each family, by W1."""

    BIT = list(rules.FAMILIES).index("spiral")

    def _galaxies(self):
        spiral = kinds.BIT["spiral"]
        ids = np.array([5, 4, 3, 2, 1])
        names = pa.array(["e", "d", "c", "b", "a"])
        published = np.array([spiral, spiral, spiral, kinds.NONE, spiral], np.uint64)
        w1 = np.array([9.0, np.nan, 7.0, 1.0, 7.0])
        return ids, names, published, w1

    def test_the_order(self):
        found = tiles.brightest_galaxies(*self._galaxies())
        assert list(found) == [self.BIT]
        assert [id_ for _, id_, _ in found[self.BIT]] == [1, 3, 5, 4]

    def test_a_row_kind_has_no_list(self):
        fsrq = kinds.BIT["flat-spectrum-radio-quasar"]
        found = tiles.brightest_galaxies(
            np.array([1]), pa.array(["a"]), np.array([fsrq]), np.array([5.0])
        )
        assert found == {}

    def test_merged_jobs_give_the_galaxies_of_one_job(self, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_GALAXIES", 3)
        ids, names, published, w1 = self._galaxies()

        def part(at: slice) -> tiles.GalaxyKinds:
            counts = np.stack([kinds.counts(published[at])] * 2)
            found = tiles.brightest_galaxies(ids[at], names[at], published[at], w1[at])
            return tiles.GalaxyKinds(counts, found)

        merged = part(slice(0, 2)).merge(part(slice(2, 4))).merge(part(slice(4, 5)))
        whole = part(slice(0, 5))
        assert merged.brightest == whole.brightest
        assert (merged.counts == whole.counts).all()

    def test_a_galaxy_without_w1_ranks_by_its_v(self, monkeypatch):
        given = {
            "id": [1, 2],
            "morphological_type": ["Sbc", "Sbc"],
            "morphology_source": ["hecate", "hecate"],
            "w1_mag": [5.0, None],
            "v_mag": [None, 6.0],
        }
        galaxies = pa.table(
            {
                name: pa.array(
                    given.get(name, [None, None]), REDSHIFT.schema.field(name).type
                )
                for name in tiles.GALAXY_KIND_COLUMNS
            }
        )
        monkeypatch.setattr(tiles, "_read", lambda *_: galaxies)
        rows = pa.table(
            {
                "id": pa.array([1, 2], pa.int64()),
                "parent": pa.array([0, 0], pa.int64()),
                "name": ["W1", "V"],
            }
        )
        _, found = tiles.with_galaxy_kinds(MagicMock(), (), rows)
        # V − W1 of an Sbc is 2.97, so the V of 6.0 is a W1 of 3.03.
        assert [name for _, _, name in found.brightest[self.BIT]] == ["V", "W1"]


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
        assert brightness.broad_type(text) == expected

    def test_type_colour_keeps_nulls(self):
        colours = brightness.by_type(
            pa.array(["E", None, "Tr", "E"]), galaxy_tree.TYPE_G_R, np.nan
        )
        assert colours[[0, 3]] == pytest.approx([0.77, 0.77])
        assert np.isnan(colours[[1, 2]]).all()


def _galaxy_table(**columns) -> pa.Table:
    """Redshift rows at 10 pc, with no band but those given."""
    n = len(next(iter(columns.values())))
    nan = [math.nan] * n
    base = {
        "id": pa.array(range(n), pa.int64()),
        "ra": [0.0] * n,
        "dec": [0.0] * n,
        "adopted_distance": [10.0] * n,
        "w1_mag": nan,
        "w1_partial": pa.array([None] * n, pa.bool_()),
        "ks_mag": nan,
        "ks_estimated": pa.array([None] * n, pa.bool_()),
        "v_mag": nan,
        "g_mag": nan,
        "r_mag": nan,
        "diameter": nan,
        "shape_source": pa.array([None] * n, pa.string()),
        "axis_ratio": nan,
        "position_angle": nan,
        "inclination": nan,
        "morphological_type": ["E"] * n,
        "disc_axis_ratio": nan,
        "disc_position_angle": nan,
        "moment_axis_ratio": nan,
        "moment_position_angle": nan,
        "kinematic_inclination": nan,
        "kinematic_position_angle": nan,
        "near_side": nan,
        "bulge_share": nan,
        "bulge_sersic_index": nan,
        "bulge_radius_ratio": nan,
        "bulge_fit_quality": pa.nulls(n, pa.int8()),
    }
    return pa.table(base | columns)


class TestGalaxyMagnitude:
    """The brighter of the V from the galaxy's own g and r and the V of the
    chain: its W1 (W1, measured Ks, V, Ks estimated from B, a partial W1; V
    wins when brighter) by the rest colour, or its V as it is. Else the
    placeholder W1."""

    def test_the_bands_in_order(self):
        nan = math.nan
        table = _galaxy_table(
            w1_mag=[1.0, nan, 1.0, 2.0, nan, nan, 4.0, nan],
            w1_partial=[False, None, True, False, None, None, True, None],
            ks_mag=[5.0, 2.0, 2.0, nan, 2.0, 2.0, nan, nan],
            ks_estimated=[False, False, False, None, True, True, None, None],
            v_mag=[9.0, nan, nan, 3.0, 3.0, nan, nan, nan],
            morphological_type=["E", "Im", None, "E", "E", "E", "E", "E"],
        )
        rows, counts = galaxy_tree.galaxy_rows(table)
        ks_w1 = brightness.KS_W1
        rest = np.array([0.77, 0.20, appearance.typical_rest_colour(), *[0.77] * 5])
        w1 = np.array(
            [
                1.0,
                2.0 - ks_w1["Im"],
                2.0 - brightness.KS_W1_UNTYPED,
                nan,
                nan,
                2.0 - ks_w1["E"],
                4.0,
                galaxy_tree.GALAXY_PLACEHOLDER_MAG,
            ]
        )
        expected = np.where(np.isnan(w1), 3.0, w1 + 2.46 + 1.44 * rest)
        assert rows["mag"] == pytest.approx(expected, abs=1e-3)
        assert {k: v for k, v in counts.items() if k.startswith("magnitude")} == {
            "magnitude: g and r": 0,
            "magnitude: W1 chain": 7,
            "magnitude: W1": 1,
            "magnitude: Ks": 2,
            "magnitude: V": 2,
            "magnitude: Ks from B": 1,
            "magnitude: partial W1": 1,
            "magnitude: placeholder": 1,
        }

    def test_own_g_and_r_win_when_brighter(self):
        table = _galaxy_table(w1_mag=[12.0], g_mag=[12.0], r_mag=[11.4])
        rows, counts = galaxy_tree.galaxy_rows(table)
        assert rows["mag"][0] == pytest.approx(12.0 + 0.045 - 0.629 * 0.6, abs=1e-3)
        assert rows["colour"][0] == pytest.approx(0.6, abs=1e-3)
        assert counts["magnitude: g and r"] == 1

    def test_a_shredded_dwarf_takes_the_brighter_chain(self):
        # WLM: the survey g and r catch a fraction of its light, 5.8 mag less
        # than the LVDB V.
        table = _galaxy_table(
            v_mag=[10.6], g_mag=[16.6], r_mag=[16.3], morphological_type=["IB(s)m"]
        )
        rows, counts = galaxy_tree.galaxy_rows(table)
        assert rows["mag"][0] == pytest.approx(10.6, abs=1e-3)
        assert rows["colour"][0] == pytest.approx(0.3, abs=1e-3)
        assert (counts["magnitude: W1 chain"], counts["magnitude: V"]) == (1, 1)
        assert counts["magnitude: g and r"] == 0

    def test_an_imaged_galaxy_takes_its_maps_colour(self, tmp_path):
        # Row 1 has a map, its colour 0.71 by its light; row 0 has none.
        _write_map(tmp_path, 1, 0.71, "shape row (Redshift)")
        found = images.summaries(tmp_path)
        assert found["id"].tolist() == [1]
        assert found["rest_gr"] == pytest.approx([0.71])
        assert np.isnan(found["position_angle"]).all()
        table = _galaxy_table(w1_mag=[12.0, 12.0], g_mag=[12.0] * 2, r_mag=[11.4] * 2)
        rows, counts = galaxy_tree.galaxy_rows(table, found)
        assert rows["colour"] == pytest.approx([0.6, 0.71], abs=1e-3)
        assert (counts["colour: image"], counts["colour: g - r"]) == (1, 1)


def _write_map(
    root, id_: int, rest_gr: float, source: str, geometry=(50.0, 0.5, 62.0)
) -> None:
    """A map of two texels with its metadata, as the bake writes it."""
    light = np.array([[3.0, 1.0], [0.0, 0.0]])
    colour = np.full(light.shape, rest_gr)
    meta = {
        "id": id_,
        "token": "t",
        "distribution": "open",
        "zero_point": 22.5,
        "size": [2, 2],
        "texel_arcsec": 0.6,
        "rest_gr": rest_gr,
        "geometry_source": source,
        "position_angle": geometry[0],
        "axis_ratio": geometry[1],
        "inclination": geometry[2],
    }
    images.write_images(images.Baked(light, colour, meta), root)


class TestGalaxyMaps:
    """The export reads the maps of the image tree beside the one it
    replaces: a galaxy takes its map's colour, a row whose tilt is from the
    hash takes the geometry that the bake measured, and the galaxy tree
    names the images and their token."""

    def test_the_irregular_takes_its_maps_colour_and_tilt(self, tmp_path, monkeypatch):
        built = write_registry(
            tmp_path / "reg", random_stars(4, seed=4), galaxies=GALAXIES, groups=GROUPS
        )
        monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
        out = tmp_path / "out"
        irregular = built.galaxies[4]
        _write_map(out / "v1" / build.IMAGE_TREE, irregular, 0.33, "measured")
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert reader.metadata["trees"][galaxy_tree.TREE.name]["image"] == {
            "tree": "gximg",
            "card": "card/{id}.webp",
            "map": "map/{id}.webp",
            "token": "t",
            "distribution": "open",
            "tiers": {},
            "texels": {},
            "dust": {},
        }
        assert (out / "v1" / build.IMAGE_TREE / f"card/{irregular}.webp").exists()
        redshift = reader.row("redshift", irregular)
        assert redshift is not None
        drawn = _drawn(reader, irregular, redshift)
        assert drawn["colour"] == pytest.approx(0.33, abs=1e-3)
        assert report["galaxy_tree"]["render"]["colour: image"] == 1
        row = TestGalaxyShapes()._walk(reader)[irregular]
        assert (
            row["flags"] == structure.INCLINATION_FROM_AXIS_RATIO | structure.HAS_IMAGE
        )
        normal = structure.from_octahedral(
            np.array([row["normal_u"]]), np.array([row["normal_v"]])
        )
        angle, tilt = structure.sky_geometry(
            np.array([200.0]), np.array([-20.0]), normal, np.array([False])
        )
        assert (angle[0], tilt[0]) == pytest.approx((50.0, 62.0), abs=0.05)

    def test_the_entry_gives_each_galaxys_tier_coarse_texel_and_view(self):
        # Galaxy 3's images are non-commercial; 2's finest texel is coarser
        # than the bake's own; 1 and 3 have view tables.
        view = np.empty(3, object)
        view[:] = [[[0], [5]], None, [[0, 1], [2, 3]]]
        maps = {
            "id": np.array([1, 2, 3]),
            "distribution": np.array(["open", "open", "non-commercial"]),
            "texel_arcsec": np.array([0.6, 7.736001, 0.6]),
            "view": view,
            "token": np.array(["t"]),
        }
        entry = build._image_entry(maps)["image"]
        assert entry["distribution"] == "non-commercial"
        assert entry["tiers"] == {"3": "non-commercial"}
        assert entry["texels"] == {"2": 7.736}
        assert entry["dust"] == {"1": [[0], [5]], "3": [[0, 1], [2, 3]]}

    def test_the_export_lists_only_the_cards_of_the_served_tier(self):
        # Galaxy 1's card is non-commercial; 2 and 3 have view tables.
        view = np.empty(3, object)
        view[:] = [[[0], [5]], [[0], [7]], [[0, 1], [2, 3]]]
        maps = {
            "id": np.array([1, 2, 3]),
            "distribution": np.array(["non-commercial", "open", "open"]),
            "texel_arcsec": np.array([7.0, 0.6, 0.6]),
            "view": view,
            "dust_view": np.array([1.0, 2.0, 3.0]),
            "token": np.array(["t"]),
        }
        served = build.served_maps(maps)
        assert served["id"].tolist() == [2, 3]
        assert served["dust_view"].tolist() == [1.0, 2.0]
        assert served["token"].tolist() == ["t"]
        entry = build._image_entry(served)["image"]
        assert entry["distribution"] == "open"
        assert entry["tiers"] == {}
        assert entry["dust"] == {"2": [[0], [7]], "3": [[0, 1], [2, 3]]}


class TestHalfLightRadius:
    """A galaxy's `size` is its proper half-light radius in Mpc, from its
    diameter by the diameter's source."""

    def test_by_source(self):
        n = 6
        table = _galaxy_table(
            adopted_distance=[10e6] * n,
            diameter=[2.0, 2.0, 2.0, 2.0, 2.0, math.nan],
            shape_source=[
                "hecate",
                "ned-lvs",
                "lvg",
                "lvdb",
                "galaxy-literature",
                "lvdb",
            ],
        )
        rows, counts = galaxy_tree.galaxy_rows(table)
        z = float(cosmology.redshift_of_comoving(10.0))
        # 1′ in radians at the angular-diameter distance, in Mpc.
        arcmin = math.radians(1 / 60) * 10.0 / (1 + z)
        expected = [arcmin / 1.84, arcmin / 1.84, arcmin / 2.66, arcmin]
        assert rows["size"][:4] == pytest.approx(expected, rel=1e-5)
        assert np.isnan(rows["size"][4:]).all()
        assert counts["size: half-light radius"] == 4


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
